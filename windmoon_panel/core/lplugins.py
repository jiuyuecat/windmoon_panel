"""
LPlugins Next-Gen
Windmoon Panel 插件控制器（下一代）
2026/05/03 by: xiaoliang

特性:
1. 依赖解析与拓扑排序 - 自动处理插件依赖关系
2. 热重载 - 运行时重新加载插件
3. 单插件加载/卸载 - 独立控制每个插件生命周期
4. 懒加载 - 标记 lazy 的插件只注册模块，不执行初始化与主函数
5. 向后兼容 - 保持 plugins_loads() 等旧接口
"""

import os
import importlib
import inspect
import json
import sys
import time
import traceback
import threading
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Callable, Any
from collections import deque

from core.plugin_context import loading_plugin

# 已经搬进面板核心的功能：mc_console 现在是 core/mc/（不再是插件）。
# 老版本在 plugins/ 里留下的同名目录不能再加载 —— 否则同一个功能会被注册两遍
# （页面、接口、侧边栏、事件监听全冲突）。数据由 update/migrations/3.9.0.py 搬走，
# 目录留着没用，用户可以直接删。
CORE_FEATURE_DIRS = {"mc_bridge", "mc_console"}
CORE_FEATURE_NAMES = {"mc_console", "mc_bridge"}


@dataclass
class PluginConfig:
    """统一插件配置数据类，替代原始字典"""
    name: str
    main_file: str
    init_def: Optional[str] = None
    main_def: Optional[str] = None
    description: str = ""
    load_level: int = 2              # 1=Lib, 2=Plug
    enabled: bool = True
    dependencies: List[str] = field(default_factory=list)
    lazy: bool = False
    priority: int = 0                # 数值越小优先级越高
    version: str = "1.0.0"
    author: str = ""
    plugin_dir_name: str = ""        # 实际目录名


class Plugin:
    """
    插件运行时封装类
    持有插件元数据、加载的模块、运行状态
    """

    def __init__(self, plugin_dir: str, config: PluginConfig):
        self.plugin_dir = plugin_dir
        self.config = config
        self.name = config.name
        self.module = None
        self.loaded = False
        self.initialized = False
        self.main_executed = False
        self.error_info: Optional[str] = None
        self._load_time: Optional[float] = None

    def __str__(self) -> str:
        return (f"Plugin(name={self.name}, version={self.config.version}, "
                f"loaded={self.loaded}, init={self.initialized}, main={self.main_executed})")

    def __repr__(self) -> str:
        return self.__str__()

    def get_status(self) -> Dict[str, Any]:
        """获取插件状态字典"""
        return {
            "name": self.name,
            "version": self.config.version,
            "description": self.config.description,
            "author": self.config.author,
            "loaded": self.loaded,
            "initialized": self.initialized,
            "main_executed": self.main_executed,
            "error": self.error_info,
            "load_time": self._load_time,
            "dependencies": self.config.dependencies,
            "lazy": self.config.lazy,
        }


class PluginController:
    """
    插件控制器（下一代）

    负责插件的扫描、依赖解析、加载、卸载、热重载全生命周期管理。
    """

    def __init__(
        self,
        log,
        main_api=None,
        core_api=None,
        plugin_dir: str = "plugins",
        dep_manager=None,
    ):
        self.plugin_list: List[Plugin] = []
        self.plugin_map: Dict[str, Plugin] = {}
        self.plugin_dir = plugin_dir
        self.main_api = main_api
        self.core_api = core_api
        self.log = log
        # 插件 pip 依赖管理器（core.plugin_deps.PluginDepManager）；
        # 传 None 表示不管理依赖（框架可以脱离面板单独用）。
        self.dep_manager = dep_manager
        self._load_errors: Dict[str, str] = {}

        self._lock = threading.RLock()
        self._scanned_configs: Dict[str, PluginConfig] = {}

    # =====================================================================
    # 1. 扫描与配置解析
    # =====================================================================

    def _parse_config(self, config_path: str, dir_name: str) -> Optional[PluginConfig]:
        """将 config.json 解析为 PluginConfig"""
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            self.log.error(f"读取配置文件 {config_path} 失败: {e}")
            return None

        main = data.get("main")
        if not main or not isinstance(main, dict):
            self.log.error(f"配置文件 {config_path} 缺少 main 节点")
            return None

        # 辅助取值，处理字段缺失或类型错误
        def _get_int(key: str, default: int) -> int:
            try:
                return int(main.get(key, default))
            except (ValueError, TypeError):
                return default

        def _get_bool(key: str, default: bool) -> bool:
            val = main.get(key, default)
            if isinstance(val, bool):
                return val
            return str(val).lower() in ("true", "1", "yes", "on")

        def _get_list(key: str) -> List[str]:
            val = main.get(key)
            if isinstance(val, list):
                return [str(v) for v in val]
            return []

        return PluginConfig(
            name=str(main.get("name", "unknown")),
            main_file=str(main.get("main_file", "main")),
            init_def=main.get("init_def"),
            main_def=main.get("main_def"),
            description=str(main.get("description", "")),
            load_level=_get_int("load_level", 2),
            enabled=_get_bool("use", True),
            dependencies=_get_list("dependencies"),
            lazy=_get_bool("lazy", False),
            priority=_get_int("priority", 0),
            version=str(main.get("version", "1.0.0")),
            author=str(main.get("author", "")),
            plugin_dir_name=dir_name,
        )

    def scan_plugins(self) -> Dict[str, PluginConfig]:
        """
        扫描插件目录，返回 name -> PluginConfig 映射。
        允许多个目录中包含同名插件时后者覆盖前者（警告）。
        """
        configs: Dict[str, PluginConfig] = {}

        if not os.path.exists(self.plugin_dir):
            self.log.info(f"插件目录 {self.plugin_dir} 不存在，将创建")
            os.makedirs(self.plugin_dir)
            return configs

        for dir_name in os.listdir(self.plugin_dir):
            plugin_path = os.path.join(self.plugin_dir, dir_name)
            if not os.path.isdir(plugin_path):
                continue

            config_path = os.path.join(plugin_path, "config.json")
            if not os.path.exists(config_path):
                continue

            config = self._parse_config(config_path, dir_name)
            if not config:
                continue

            if dir_name in CORE_FEATURE_DIRS or config.name in CORE_FEATURE_NAMES:
                self.log.warning(
                    f"跳过插件 {config.name}（{dir_name}）：它已经是面板核心功能"
                    f"（core/mc/），不能再作为插件加载"
                )
                continue

            if config.name in configs:
                self.log.warning(
                    f"发现同名插件 {config.name}，位于 {dir_name}，将覆盖之前的配置"
                )

            configs[config.name] = config
            self.log.debug(
                f"扫描到插件: {config.name} v{config.version} "
                f"(level={config.load_level}, {'懒加载' if config.lazy else '立即加载'})"
            )

        self._scanned_configs = configs
        return configs

    # =====================================================================
    # 2. 依赖解析（拓扑排序 + 循环依赖检测）
    # =====================================================================

    def _resolve_dependencies(self, configs: Dict[str, PluginConfig]) -> List[PluginConfig]:
        """
        对有依赖关系的插件进行拓扑排序。
        返回按加载顺序排列的 PluginConfig 列表。
        若存在循环依赖，无法排序的插件将被记录并跳过。
        """
        graph: Dict[str, List[str]] = {}
        in_degree: Dict[str, int] = {}
        config_map = dict(configs)

        for name in config_map:
            graph[name] = []
            in_degree[name] = 0

        # 构建依赖图（有向边：被依赖者 -> 依赖者）
        for name, cfg in config_map.items():
            for dep in cfg.dependencies:
                if dep in config_map:
                    graph[dep].append(name)
                    in_degree[name] += 1
                else:
                    self.log.warning(
                        f"插件 {name} 依赖 {dep}，但 {dep} 未扫描到，可能出现加载异常"
                    )

        # Kahn 算法拓扑排序，同层按 priority 升序
        queue = deque(
            sorted(
                [n for n, d in in_degree.items() if d == 0],
                key=lambda x: config_map[x].priority,
            )
        )

        sorted_names: List[str] = []
        while queue:
            name = queue.popleft()
            sorted_names.append(name)

            # 对下游节点进行优先级排序后入队
            next_nodes = sorted(graph[name], key=lambda x: config_map[x].priority)
            for dependent in next_nodes:
                in_degree[dependent] -= 1
                if in_degree[dependent] == 0:
                    queue.append(dependent)

        # 循环依赖检测
        unresolved = set(config_map.keys()) - set(sorted_names)
        if unresolved:
            self.log.error(f"检测到循环依赖，以下插件无法加载: {unresolved}")
            for name in unresolved:
                del config_map[name]

        return [config_map[n] for n in sorted_names]

    # =====================================================================
    # 3. 单插件加载 / 卸载
    # =====================================================================

    def _load_module(self, plugin: Plugin) -> bool:
        """导入插件模块"""
        try:
            module_name = (
                f"plugins.{plugin.config.plugin_dir_name}.{plugin.config.main_file}"
            )
            plugin.module = importlib.import_module(module_name)
            plugin.loaded = True
            return True
        except Exception as e:
            self.log.error(f"插件 {plugin.name} 模块导入失败: {e}")
            plugin.error_info = f"模块导入失败: {e}"
            self._load_errors[plugin.name] = plugin.error_info
            return False

    def _call_hook(self, func: Callable, plugin: "Plugin") -> None:
        """
        带插件上下文地调用插件钩子，并兼容新旧两种签名。

        上下文的作用：CoreAPI 用它给插件注册的事件监听器打上归属标记（卸载时
        才能按插件名一次性摘干净），系统组件用它找到该插件自己的 config.json。
        """
        with loading_plugin(plugin.name, plugin.plugin_dir):
            # 用 inspect.signature().bind() 判断签名，绝不用 except TypeError
            # 的错误文本去猜：插件内部自己抛的 TypeError 也可能含
            # "positional argument" / "takes"，那样会把内部异常误判成签名
            # 不匹配，导致 init/main 被重跑一次（重复注册、重复副作用）。
            try:
                sig = inspect.signature(func)
            except (TypeError, ValueError):
                # 少数内建/C 扩展拿不到签名：按新接口直接调，不做二次尝试
                func(self.main_api, self.core_api)
                return
            try:
                sig.bind(self.main_api, self.core_api)
            except TypeError as two_arg_err:
                try:
                    sig.bind(self.main_api)
                except TypeError:
                    # 两种签名都接不住，抛出第一次 bind 的原始 TypeError；
                    # 自始至终没有真正调用过插件函数
                    raise two_arg_err from None
                func(self.main_api)
            else:
                func(self.main_api, self.core_api)

    def _execute_init(self, plugin: Plugin) -> bool:
        """执行插件初始化函数"""
        init_def = plugin.config.init_def
        if not init_def:
            plugin.initialized = True
            return True

        if not hasattr(plugin.module, init_def):
            self.log.warning(f"插件 {plugin.name} 未找到初始化函数 {init_def}")
            plugin.initialized = False
            return False

        try:
            func = getattr(plugin.module, init_def)
            self._call_hook(func, plugin)
            plugin.initialized = True
            return True
        except Exception as e:
            tb = traceback.format_exc()
            self.log.error(f"插件 {plugin.name} 初始化失败: {e}\n{tb}")
            plugin.error_info = f"初始化失败: {e}"
            return False

    def _execute_main(self, plugin: Plugin) -> bool:
        """执行插件主函数"""
        main_def = plugin.config.main_def
        if not main_def:
            plugin.main_executed = True
            return True

        if not hasattr(plugin.module, main_def):
            self.log.warning(f"插件 {plugin.name} 未找到主函数 {main_def}")
            return False

        try:
            func = getattr(plugin.module, main_def)
            self._call_hook(func, plugin)
            plugin.main_executed = True
            return True
        except Exception as e:
            tb = traceback.format_exc()
            self.log.error(f"插件 {plugin.name} 主函数执行失败: {e}\n{tb}")
            plugin.error_info = f"主函数执行失败: {e}"
            return False

    def _check_loadable(self, name: str, quiet: bool = False):
        """在 `_lock` 内校验插件是否可加载，返回 (config, plugin_dir)，否则 None。"""
        if name in self.plugin_map:
            if not quiet:
                self.log.warning(f"插件 {name} 已加载，跳过")
            return None

        if not self._scanned_configs:
            self.scan_plugins()

        config = self._scanned_configs.get(name)
        if not config:
            self.log.error(f"插件 {name} 未在扫描结果中找到，请先执行 scan_plugins()")
            return None

        if not config.enabled:
            self.log.info(f"插件 {name} 已禁用，跳过加载")
            return None

        # 依赖检查
        for dep in config.dependencies:
            dep_plugin = self.plugin_map.get(dep)
            if not dep_plugin or not dep_plugin.loaded:
                self.log.error(f"插件 {name} 的依赖 {dep} 未加载，无法加载 {name}")
                return None

        return config, os.path.join(self.plugin_dir, config.plugin_dir_name)

    def load_plugin(self, name: str) -> bool:
        """
        加载单个插件（全量：模块导入 + init + main）。
        若插件标记为 lazy，则只注册信息，不执行 init/main。
        """
        with self._lock:
            prepared = self._check_loadable(name)
        if prepared is None:
            return False
        config, plugin_dir = prepared

        # pip 依赖检查：插件目录下的 requirements.txt。缺包会在这一步装好；
        # 冲突/装失败只记录并跳过本插件，绝不影响面板和其它插件。
        # 刻意放在 `_lock` 外：ensure_sync 自带 `_install_lock` 做安装串行，
        # 而 pip 动辄几十秒，占着 `_lock` 会把其余插件的卸载/重载/状态查询全冻住。
        if self.dep_manager is not None:
            result = self.dep_manager.ensure_sync(config.plugin_dir_name)
            if not result.ok:
                msg = f"pip 依赖未就绪: {result.message}"
                self.log.error(f"插件 {name} {msg}")
                with self._lock:
                    self._load_errors[name] = msg
                return False

        with self._lock:
            # 装依赖期间状态可能变了（别的线程抢先加载 / 依赖被卸载），重新校验
            if self._check_loadable(name, quiet=True) is None:
                return False

            # 构建 Plugin 实例
            plugin = Plugin(plugin_dir, config)

            # 模块导入
            if not self._load_module(plugin):
                return False

            # 懒加载模式：只记录，不执行
            if config.lazy:
                self.log.info(f"插件 {name} 注册为懒加载模式")
                plugin._load_time = time.time()
                self.plugin_list.append(plugin)
                self.plugin_map[name] = plugin
                self._load_errors.pop(name, None)
                return True

            # 执行生命周期
            init_ok = self._execute_init(plugin)
            main_ok = self._execute_main(plugin)

            level_str = "库类(Lib)" if config.load_level == 1 else "普通(Plug)"
            if init_ok and main_ok:
                self.log.info(f"插件 {{blue}}{name}(v{config.version}){{/}} [{level_str}] 加载成功")
            elif init_ok:
                self.log.warning(f"插件 {name} 初始化成功，但主函数执行失败")
            elif main_ok:
                self.log.warning(f"插件 {name} 初始化失败，但主函数执行成功")
            else:
                self.log.error(f"插件 {name} 初始化和主函数都失败了")

            plugin._load_time = time.time()
            self.plugin_list.append(plugin)
            self.plugin_map[name] = plugin
            self._load_errors.pop(name, None)
            # 返回值反映 init/main 是否真的跑成功。以前这里无条件 return True，
            # 于是 init 抛异常的插件在界面上照样显示「加载成功」—— 页面没注册、
            # 监听器没挂上，用户却以为一切正常。plugin_manager 那个「从来没工作过
            # 但一直显示正常」的坑就是这么埋下的。
            # 注意：插件仍留在 plugin_map 里（可以查看状态、重试），只是如实返回失败。
            return bool(init_ok and main_ok)

    def unload_plugin(self, name: str) -> bool:
        """
        卸载单个插件。
        若其他插件依赖此插件，则拒绝卸载 —— 依赖方手里会留下已被卸载模块的
        函数对象，行为诡异且难查。要重载这种情况请走 `reload_plugin(cascade=True)`，
        它会先把依赖方一起卸干净再按顺序装回来。
        """
        return self._unload_plugin(name, force=False)

    def _unload_plugin(self, name: str, force: bool = False) -> bool:
        """
        卸载实现。`force=True` 跳过反向依赖检查，仅供 `reload_plugin` 的级联
        流程使用 —— 那里是先卸下游再卸上游，检查会误伤自己。
        """
        with self._lock:
            plugin = self.plugin_map.get(name)
            if not plugin:
                self.log.warning(f"插件 {name} 未加载，无需卸载")
                return False

            # 检查反向依赖
            if not force:
                dependents = [
                    p.name for p in self.plugin_list if name in p.config.dependencies
                ]
                if dependents:
                    self.log.error(
                        f"无法卸载插件 {name}，以下插件依赖它: {dependents}"
                    )
                    return False

            # 取消该插件名下全部定时任务。owner 与 event_bus 的 owner 一致，
            # 都是插件名（CoreAPI.schedule_* 默认从加载上下文取它）。
            # 必须在卸载钩子之前做：每日任务可能正睡几个小时、周期落盘可能
            # 和 unload() 里的收尾落盘撞车，cancel_owner 会置 stop 并 cancel
            # Future，让睡着的协程立刻醒来退出，而不必等到下个触发点。
            runtime = getattr(self.core_api, "runtime", None)
            cancel = getattr(runtime, "cancel_owner", None)
            if callable(cancel):
                try:
                    removed = cancel(name)
                    if removed:
                        self.log.info(f"已取消插件 {name} 的 {removed} 个定时任务")
                except Exception as e:
                    self.log.warning(f"取消插件 {name} 的定时任务出错: {e}")

            # 调用插件卸载钩子（如果有）
            if plugin.module and hasattr(plugin.module, "unload"):
                try:
                    with loading_plugin(name, plugin.plugin_dir):
                        getattr(plugin.module, "unload")()
                    self.log.info(f"插件 {name} 卸载钩子已调用")
                except Exception as e:
                    self.log.warning(f"插件 {name} 卸载钩子执行出错: {e}")

            # 摘掉该插件注册过的事件监听器。
            # 不做的话，热重载后旧监听器还挂在总线上，每条消息会被处理两遍 ——
            # 比如 qq_lottery 重载一次，彩票消息计数就翻倍，且不报任何错。
            self._unregister_plugin_listeners(name)

            # 摘掉它注册的页面/侧边栏/路由视图，避免死链接和重复的侧边栏项
            self._cleanup_plugin_ui(name)

            # 从 sys.modules 移除，确保下次 import 重新加载。
            # 必须整段匹配（`plugins.<目录>` 本身 + `plugins.<目录>.` 前缀）：
            # 只用 startswith(prefix) 会把 `plugins.qqbot2` 一起误删 ——
            # 那是另一个插件，模块被摘掉后它的函数对象全部悬空。
            prefix = f"plugins.{plugin.config.plugin_dir_name}"
            to_remove = [m for m in sys.modules
                         if m == prefix or m.startswith(prefix + ".")]
            for m in to_remove:
                del sys.modules[m]

            # 清理状态
            self.plugin_list.remove(plugin)
            del self.plugin_map[name]

            self.log.info(f"插件 {name} 已卸载")
            return True

    def _collect_dependents(self, name: str):
        """
        收集**全部**（含间接）依赖 `name` 的已加载插件，返回 (卸载顺序, 加载顺序)。

        直接依赖和间接依赖都要管：C 依赖 B、B 依赖 A，只重载 A 而不动 C 的话，
        C 手里那份 B 已经是旧模块了。

        卸载顺序：最下游优先（C, B）；加载顺序：最上游优先（B, C）。
        顺序反了会在加载时踩到「依赖未加载」的检查。
        """
        children: Dict[str, List[str]] = {}
        for p in self.plugin_list:
            for dep in p.config.dependencies:
                children.setdefault(dep, []).append(p.name)

        levels: List[List[str]] = []
        frontier = [name]
        seen = {name}
        while frontier:
            nxt: List[str] = []
            for n in frontier:
                for child in children.get(n, []):
                    if child not in seen:
                        seen.add(child)
                        nxt.append(child)
            if not nxt:
                break
            levels.append(nxt)
            frontier = nxt

        unload_order = [x for level in reversed(levels) for x in level]
        load_order = [x for level in levels for x in level]
        return unload_order, load_order

    def _unregister_plugin_listeners(self, name: str) -> int:
        """
        摘掉指定插件注册过的事件监听器。

        core_api 可能根本没接上（框架可以脱离 CoreAPI 单独用），所以这里全部
        做防御性判断，失败也只记日志 —— 清理是「尽力而为」，不该让卸载流程本身
        因为清理失败而中断。
        """
        bus = getattr(self.core_api, "bus", None)
        if bus is None:
            return 0
        try:
            removed = bus.unregister(owner=name)
        except Exception as e:
            self.log.warning(f"清理插件 {name} 的事件监听器出错: {e}")
            return 0
        if removed:
            self.log.info(f"已摘除插件 {name} 的 {removed} 个事件监听器")
        return removed

    def _cleanup_plugin_ui(self, name: str) -> None:
        """
        摘掉插件注册的 AJAX 页面、侧边栏项，并把它的路由置为「已卸载」。

        不做的话有两个后果：
        1. 卸载后侧边栏留着死链接，点进去是一片空白或 500；
        2. 重载时插件重新 register_sidebar，侧边栏项**越堆越多**（重载 3 次
           就有 3 个一模一样的菜单项）。

        同样做防御性判断：main_api 可能没接上，清理是尽力而为，不该中断卸载。
        """
        cleaner = getattr(self.main_api, "cleanup_plugin", None)
        if callable(cleaner):
            try:
                cleaner(name)
            except Exception as e:
                self.log.warning(f"清理插件 {name} 的界面注册物料出错: {e}")

        # 群聊控制组件的注册记录（页面/侧边栏已由上面的 cleanup_plugin 摘掉，
        # 这里清掉 feature 记录，免得卸载后那个 feature 还能被访问到）
        gc = getattr(self.core_api, "group_control", None)
        if gc is not None and hasattr(gc, "unregister_plugin"):
            try:
                removed = gc.unregister_plugin(name)
                if removed:
                    self.log.info(f"已摘除插件 {name} 的 {removed} 个群聊控制注册")
            except Exception as e:
                self.log.warning(f"清理插件 {name} 的群聊控制注册出错: {e}")

    def _snapshot_for_rollback(self, name: str):
        """把插件当前的模块对象和 Plugin 实例留底，供重载失败时挂回。"""
        p = self.plugin_map.get(name)
        if p is None:
            return None
        prefix = f"plugins.{p.config.plugin_dir_name}"
        mods = {m: sys.modules[m] for m in sys.modules
                if m == prefix or m.startswith(prefix + ".")}
        return p, mods

    def _rollback_reload(self, snapshots, original_order, restore_order) -> None:
        """重载失败时把旧版本挂回去，尽量恢复到卸载前的可用状态。

        分两步：先把旧模块对象填回 `sys.modules`（清掉新版本导入留下的同名
        模块），再按上游优先顺序重跑旧版 init/main，重新挂上事件监听器、
        页面、侧边栏和定时任务。若重跑旧版本身也失败，就把该插件从
        plugin_map 摘掉、记下错误，不留一个「显示已加载实则没监听」的壳。
        """
        restored = {}
        for p, old_mods in snapshots:
            prefix = f"plugins.{p.config.plugin_dir_name}"
            for m in [m for m in sys.modules
                      if m == prefix or m.startswith(prefix + ".")]:
                del sys.modules[m]
            sys.modules.update(old_mods)
            restored[p.name] = p

        # 先全部挂回 plugin_map，保证依赖链上的插件互相可见
        self.plugin_list = [p for p in original_order if p.name in restored]
        self.plugin_map.update(restored)

        for pname in restore_order:
            p = restored.get(pname)
            if p is None:
                continue
            ok_init = self._execute_init(p) if p.config.init_def else True
            ok_main = self._execute_main(p) if p.config.main_def else True
            if ok_init and ok_main:
                self._load_errors.pop(pname, None)
            else:
                # 旧代码都跑不起来了，如实标记为卸载，等用户修好再来加载
                self.plugin_list = [x for x in self.plugin_list if x.name != pname]
                self.plugin_map.pop(pname, None)
                self._load_errors[pname] = "热重载失败且旧版本恢复失败"

    # =====================================================================
    # 4. 热重载
    # =====================================================================

    def reload_plugin(self, name: str, cascade: bool = True) -> bool:
        """
        热重载指定插件。

        `cascade=True`（默认）时，连带重载**全部**依赖它的插件（含间接依赖）。
        不级联的话，依赖方手里还攥着已被卸载的旧模块的函数对象，会出现
        「重载了却还是老行为」这种极难排查的问题。

        顺序很关键：先按「最下游优先」把整条依赖链卸掉，再按「最上游优先」
        装回来。早期实现是直接 `unload_plugin(name)`，而卸载在「有插件依赖它」
        时会拒绝 —— 于是级联分支永远执行不到，`cascade=True` 实际是个空操作。
        现在由本方法自己保证顺序，卸载时绕开那道检查（force=True）。

        `cascade=False` 且确实有依赖方时**拒绝执行**，而不是悄悄留下拿着旧模块
        的依赖方。
        """
        with self._lock:
            if name not in self.plugin_map:
                self.log.error(f"插件 {name} 未加载，无法重载")
                return False

            if cascade:
                unload_order, load_order = self._collect_dependents(name)
            else:
                unload_order, load_order = [], []
                dependents = [
                    p.name for p in self.plugin_list if name in p.config.dependencies
                ]
                if dependents:
                    self.log.error(
                        f"插件 {name} 被 {dependents} 依赖，非级联重载会让它们"
                        f"继续持有旧模块。请改用级联重载（cascade=True）"
                    )
                    return False

            self.log.info(
                f"开始热重载插件 {name}..."
                + (f"（级联 {len(load_order)} 个: {load_order}）" if load_order else "")
            )

            # 卸载前留底：新版本导入/init 失败时把旧模块对象和插件记录挂回去，
            # 而不是让面板停在一个「插件已卸载、路由全是 503」的半成品状态。
            original_order = list(self.plugin_list)
            restore_order = [name] + list(reversed(unload_order))
            unload_all = list(unload_order) + [name]
            snapshots = [s for n in unload_all
                         if (s := self._snapshot_for_rollback(n)) is not None]

            def _do_rollback(reason: str) -> None:
                self.log.error(f"{reason}，正在回滚到旧版本")
                try:
                    self._rollback_reload(snapshots, original_order, restore_order)
                except Exception as rb_err:
                    self.log.error(f"回滚插件 {name} 失败: {rb_err}")

            # 卸载：先下游后上游，否则会被「有插件依赖它」挡住
            for dep_name in unload_order:
                self._unload_plugin(dep_name, force=True)
            if not self._unload_plugin(name, force=True):
                self.log.error(f"插件 {name} 卸载失败，热重载中止")
                return False

            # 重新扫描（config 可能已变更）
            self.scan_plugins()

            # 加载：先上游后下游，否则会被「依赖未加载」挡住。
            # load_plugin 对非 lazy 插件本来就会跑完整生命周期（init + main）。
            if not self.load_plugin(name):
                _do_rollback(f"插件 {name} 重新加载失败")
                return False
            for dep_name in load_order:
                if not self.load_plugin(dep_name):
                    _do_rollback(f"级联重载时插件 {dep_name} 加载失败")
                    return False

            self.log.info(f"插件 {name} 热重载完成")
            return True

    # =====================================================================
    # 5. 批量加载（向后兼容）
    # =====================================================================

    def plugins_loads(self):
        """
        加载全部插件（向后兼容接口，行为与旧版一致）。
        按 S(0)->Lib(1)->Plug(2) 顺序，支持依赖解析。
        """
        configs = self.scan_plugins()
        if not configs:
            self.log.info("未扫描到任何插件")
            return

        # 过滤禁用的
        active = {k: v for k, v in configs.items() if v.enabled}

        if not active:
            self.log.info("所有插件均已禁用，无需加载")
            return

        # 拓扑排序
        sorted_configs = self._resolve_dependencies(active)

        # 按 load_level 分批
        scan_list = [c for c in sorted_configs if c.load_level == 0]
        lib_list = [c for c in sorted_configs if c.load_level == 1]
        plug_list = [c for c in sorted_configs if c.load_level == 2]
        unknown_list = [
            c for c in sorted_configs if c.load_level not in (0, 1, 2)
        ]

        # level=0 的插件只扫描不加载，打一句汇总即可（逐个的「扫描到插件」
        # scan_plugins 里已经输出过）
        if scan_list:
            self.log.debug(f"{len(scan_list)} 个 level=0 插件仅扫描不加载")

        # 加载 Lib
        if lib_list:
            self.log.info(f"开始加载库类插件({len(lib_list)}个)...")
            for cfg in lib_list:
                self.load_plugin(cfg.name)

        # 加载 Plug
        if plug_list:
            self.log.debug(f"开始加载普通插件({len(plug_list)}个)...")
            for cfg in plug_list:
                self.load_plugin(cfg.name)

        # 未知级别当作普通插件处理
        if unknown_list:
            self.log.warning(f"发现 {len(unknown_list)} 个未知级别插件，按普通插件处理")
            for cfg in unknown_list:
                self.load_plugin(cfg.name)

        self.log.debug("所有插件加载完成!")

    # =====================================================================
    # 6. 查询接口
    # =====================================================================

    def get_plugin_list(self) -> List[Plugin]:
        """获取所有已加载的插件实例"""
        return self.plugin_list.copy()

    def get_plugin_num(self) -> int:
        """获取已加载插件数量"""
        return len(self.plugin_list)

    def get_plugin_status(self, name: Optional[str] = None):
        """获取插件状态，name=None 返回全部"""
        if name:
            p = self.plugin_map.get(name)
            return p.get_status() if p else None
        return {p.name: p.get_status() for p in self.plugin_list}

    def is_loaded(self, name: str) -> bool:
        """判断插件是否已加载"""
        return name in self.plugin_map

    def get_load_error(self, name: str) -> str:
        """最近一次加载失败的原因（成功加载后会清掉）。"""
        return self._load_errors.get(name, "")
