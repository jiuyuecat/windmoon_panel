"""
CoreAPI - 核心 API
=================

提供底层系统控制、全局配置、事件系统、路由修改等高级功能。
"""

import logging
import os
import platform
import psutil
from typing import Callable, Optional

from .state import AppState, current_plugin
from .qq_api import QQAPI, QQSyncAPI
from .group_control import GroupControlManager
from core.jsonstore import load_json, write_json, ensure_dir
# PRIORITY_* 在这里一并导出，插件可以直接用；PRIORITY_NORMAL 是本模块的默认值
from core.event_bus import (  # noqa: F401
    Event, PRIORITY_NORMAL, PRIORITY_HIGH, PRIORITY_SYSTEM, PRIORITY_LOW,
)
from core.plugin_context import current_plugin_dir


class CoreAPI:
    """核心 API，面向需要底层控制的插件。"""

    def __init__(self, main_app, plugin_log: logging.Logger, state: AppState):
        self.main_app = main_app
        self.log = plugin_log
        self.state = state

        # ---- 事件总线 ----
        # 新接口 on() / emit() 走它；旧的 register_event_listener / trigger_event
        # 保持原样（见下方同名方法），按教程写的第三方插件不受影响。
        self.bus = state.event_bus
        if self.bus.log is None:
            self.bus.log = plugin_log

        # ---- 异步运行时与 QQ 接口 ----
        # 这两个由 main.py 在启动时注入（attach_runtime / attach_qq）。
        # 在此之前调用相关接口会得到明确的报错，而不是静默无效果。
        self.runtime = None
        self.qq = QQAPI(plugin_log)
        self.qq_sync: Optional[QQSyncAPI] = None

        # ---- 界面/权限钩子，同样由 main.py 注入 ----
        # main_api：群聊控制这类系统组件要用它注册页面与侧边栏
        # plugin_permission：fn(username, plugin) -> bool，按用户的插件白名单
        self.main_api = None
        self.plugin_permission = None

        # ---- 系统级图片渲染服务（全插件共用）----
        # 由 main.py 注入。插件**只读不写**：渲染设置属于面板全局设置，
        # 在「系统设置 → 图片渲染」里改。插件需要渲染就调
        # `core_api.render_html_sync(...)`（Flask 请求线程；异步回调里用
        # `await core_api.run_blocking(core_api.render_html_sync, html)` 包一层）。
        self.render = None

        # ---- 群聊控制组件 ----
        self.group_control = GroupControlManager(self, plugin_log)

    # ==================================================================
    # 启动期注入（仅 main.py 调用）
    # ==================================================================

    def attach_runtime(self, runtime) -> None:
        """注入系统级异步运行时，之后 run_task/run_blocking/schedule_* 才可用。"""
        self.runtime = runtime
        self.qq_sync = QQSyncAPI(self.qq, runtime)

    def attach_qq(self, connection) -> None:
        """把 QQ 连接绑定到 core_api.qq / core_api.qq_sync。"""
        self.qq.bind(connection)

    def attach_main_api(self, main_api) -> None:
        """注入 MainAppAPI。群聊控制等系统组件靠它注册页面和侧边栏。"""
        self.main_api = main_api

    def attach_plugin_permission(self, check) -> None:
        """注入「某用户有没有某插件权限」的判断函数 `fn(username, plugin) -> bool`。

        群聊控制是**多个插件共用**的一条路由（`/api/group_control/<feature>`），
        没法在注册时把权限固定到某一个插件上，所以把判断函数交给它，由它按
        请求里的 feature 现查。
        """
        self.plugin_permission = check

    def attach_render(self, service) -> None:
        """注入系统级图片渲染服务（core/render.py 的 RenderService 实例）。

        之后插件就能用 `core_api.render_html_sync(...)` 把 HTML 截成 PNG。
        没注入时那些接口会抛 RuntimeError —— 明确报错好过静默返回空图。
        """
        self.render = service

    # ==================================================================
    # 图片渲染（系统级服务，全插件共用）
    # ==================================================================

    def _need_render(self):
        if self.render is None:
            raise RuntimeError("图片渲染服务不可用（面板未启动渲染服务）")
        return self.render

    def render_html_sync(self, html: str, **kwargs) -> bytes:
        """同步渲染 HTML → PNG 字节。**在 Flask 请求线程里用这个。**

        渲染是同步阻塞的重活（起浏览器、等渲染），异步事件回调里不要直接调 ——
        那会卡住全体插件共享的事件循环，请用
        `await core_api.run_blocking(core_api.render_html_sync, html, ...)`。
        """
        return self._need_render().render(html, **kwargs)

    # ==================================================================
    # 群聊控制
    # ==================================================================

    def register_group_control(self, feature: str, title: str,
                               description: str = "", icon: str = "fa-users",
                               page: bool = True) -> bool:
        """
        注册一个「群聊控制」页面：自动建好 AJAX 页面、侧边栏项和读写接口，
        页面上可以拉取群列表 → 勾选 → 保存。

            api.register_group_control("lottery", "彩票", "选择哪些群启用彩票功能", "fa-ticket")

        **只能在插件的 init() 里调用**（需要知道写进哪份 config.json）。
        白名单存在该插件自己的 config.json 的 `group_control` 段。

        `page=False`：只登记 feature，不建独立页面和侧边栏 —— 插件自己的管理页里
        已经嵌了群勾选 UI 时用这个（那个 UI 照常调 `/api/group_control/<feature>`）。

        判断某群是否启用：

            if core_api.group_control.is_enabled("lottery", gid):
                ...

        语义：**空列表 = 全都不生效**。
        """
        if self.main_api is None:
            raise RuntimeError(
                "register_group_control 不可用：CoreAPI 尚未接上 MainAppAPI"
            )
        return self.group_control.register(feature, title, description, icon, page)

    # ==================================================================
    # 插件自身信息与数据
    # ==================================================================
    # 这几个依赖「当前正在加载的插件」这个上下文，所以**只能在 init() 里调用**。
    # 插件应当在 init 里把结果存下来（存进模块级变量），之后在任何线程、
    # 任何时刻（包括 Flask 请求线程里的后台页面）都用存下来的那份。
    #
    #   _DATA = None
    #   _CFG = {}
    #
    #   def init(api_obj, core_api_obj):
    #       global _DATA, _CFG
    #       _DATA = core_api_obj.plugin_data_dir()
    #       _CFG = core_api_obj.plugin_config()

    def _require_context(self, what: str) -> str:
        directory = current_plugin_dir()
        if not directory:
            raise RuntimeError(
                f"{what} 只能在插件的 init() 里调用 —— "
                f"它依赖「当前正在加载的插件」这个上下文"
            )
        return directory

    def plugin_data_dir(self) -> str:
        """
        当前插件的 `data/` 目录，不存在则创建。插件的数据文件都放这里，
        各插件各用各的，互不干扰。
        """
        directory = self._require_context("plugin_data_dir()")
        return ensure_dir(os.path.join(directory, "data"))

    def plugin_config(self, section: Optional[str] = None) -> dict:
        """
        读当前插件的 `config.json`。传 `section` 就只返回那一段。

        注意：这个文件是插件加载时读一次的。改了配置要**重载插件**才生效。
        """
        directory = self._require_context("plugin_config()")
        data = load_json(os.path.join(directory, "config.json"), {})
        if not isinstance(data, dict):
            return {}
        if section:
            part = data.get(section)
            return part if isinstance(part, dict) else {}
        return data

    # ---- 数据文件读写 ----
    # 原子写（临时文件 + fsync + rename），中途失败不会把原文件截断成半个 JSON。

    def write_json(self, path: str, data) -> None:
        """原子写 JSON，**失败时抛异常**（要区分「没写权限」这类原因时用）。"""
        write_json(path, data)

    def _need_runtime(self, what: str):
        if self.runtime is None:
            raise RuntimeError(f"{what}: 系统级异步运行时尚未启动")
        return self.runtime

    # ==================================================================
    # 事件系统（新）
    # ==================================================================

    def on(self, event_name: str, listener: Optional[Callable] = None,
           priority: int = PRIORITY_NORMAL, owner: Optional[str] = None):
        """
        订阅事件。两种写法都行：

            async def on_group_message(ev):
                if ev.text == ".赞一":
                    await ev.conn.send_group_msg(ev.gid, "赞！")

            core_api.on("qq.group_message", on_group_message)
            core_api.on("qq.group_message", on_group_message, priority=50)

        装饰器写法（推荐，顺带把函数名说清楚）：

            @core_api.on("qq.group_message")
            async def on_group_message(ev):
                ...

        `priority` 数值越小越先执行。系统层用 0，一般插件用默认 100，
        想做「拦截器」（比如违禁词检测命中后 `ev.stop()` 拦掉后面全部）的要
        给小值，例如 `priority=50`。

        `owner` 默认取当前正在加载的插件名，插件卸载时会自动摘除归它的监听器。
        手写 owner 只在框架之外注册时才需要。
        """
        def _register(fn: Callable):
            who = owner if owner is not None else current_plugin()
            self.bus.register(event_name, fn, priority=priority, owner=who)
            return fn

        if listener is None:
            return _register
        return _register(listener)

    async def emit(self, event_name: str, **event_data) -> Event:
        """
        广播事件，返回事件对象。

        **必须在异步上下文里 await** —— 旧接口 `trigger_event` 是同步的，用它
        广播给 async 监听器的话，对方只会拿到一个没被 await 的协程对象，
        函数体根本不执行（这是本次改造要修的核心问题）。
        """
        return await self.bus.emit(event_name, **event_data)

    # ==================================================================
    # 异步任务（供插件发起自己的后台工作）
    # ==================================================================

    def run_task(self, coro, what: str = "插件任务",
                 warn_on_return: bool = False):
        """
        把协程丢进系统循环跑，不等结果。用于常驻循环、一次性后台工作。

            core_api.run_task(my_background_loop())

        默认把「正常返回」当作一次性任务的正常收尾，不记日志；常驻循环如果
        意外退出也想留一条 WARNING，传 `warn_on_return=True`。
        """
        return self._need_runtime("run_task").run_task(
            coro, what=what, warn_on_return=warn_on_return)

    async def run_blocking(self, fn: Callable, *args, **kwargs):
        """
        把**同步阻塞**函数丢到线程池，别卡住事件循环。

            words = await core_api.run_blocking(jieba.lcut, text)

        这是硬性要求，不是优化：所有插件共享同一个循环，任何一个插件在回调里
        做同步重活（jieba 分词、PIL 渲染、数据库查询）都会让**其他所有插件**
        一起排队等。
        """
        runtime = self._need_runtime("run_blocking")
        return await runtime.run_blocking(fn, *args, **kwargs)

    def schedule_daily(self, hour: int, fn: Callable, minute: int = 0,
                       name: str = "插件每日任务"):
        """每天 hour:minute 跑一次 fn。fn 可以是普通函数或协程函数。"""
        return self._need_runtime("schedule_daily").schedule_daily(
            hour, fn, minute=minute, name=name)

    def schedule_every(self, seconds: float, fn: Callable,
                       name: str = "插件周期任务", run_immediately: bool = False):
        """每 seconds 秒跑一次 fn。用于落盘、刷新缓存这类常驻循环。"""
        return self._need_runtime("schedule_every").schedule_every(
            seconds, fn, name=name, run_immediately=run_immediately)

    # ==================================================================
    # 健康检查
    # ==================================================================

    def register_health_check(self, name: str, fn: Callable,
                              label: Optional[str] = None,
                              owner: Optional[str] = None) -> bool:
        """
        注册一项健康检查，显示在仪表盘的「系统状态」卡里。

            def qqbot_health():
                tripped = [f for f in fg.get_all() if f['circuit_open']]
                if tripped:
                    return {"level": "danger",
                            "text": f"{len(tripped)} 个功能已熔断",
                            "page": "qqbot_management"}
                return {"level": "ok", "text": "正常"}

            core_api.register_health_check("qqbot_features", qqbot_health, label="QQBot 功能")

        `fn` 会在 **Flask 请求线程里同步调用**，所以要快 —— 别在里面做网络请求或重活。
        返回值可以是 None（当作 ok），或 {'level': ok|warn|danger|info, 'text': str,
        'page': 出问题时点卡片跳哪一页}。抛异常会被兜住并记成 warn，不会把整张体检表打挂。

        插件卸载时按 owner 自动摘除（见 MainAppAPI.cleanup_plugin）。
        只能在插件的 init() 里调用。
        """
        who = owner if owner is not None else current_plugin()
        self.state.health_checks[name] = {
            "label": label or name,
            "fn": fn,
            "owner": who,
        }
        self.log.debug(f"健康检查已注册: {name}")
        return True

    # ==================================================================
    # 全局配置
    # ==================================================================

    def get_global_config(self, key: str, default=None):
        """获取全局配置项"""
        return self.state.get_global(key, default)

    # 注：这里原有 register_event_listener / trigger_event 一对旧的事件接口，
    # 已被上面的 on() / emit() 取代并删除。它是「有定义、有文档、有示例，
    # 但全代码库零调用」的空壳：从来没有任何地方 trigger 过任何事件。
    # （教程承诺过的 panel_ready 事件现在由 main.py 在面板就绪后广播，
    # 见 MainApplication._notify_panel_ready —— 插件用 core_api.on("panel_ready")
    # 订阅是收得到的。）旧接口留着是负债 —— 它不支持 async 监听器，
    # 照着写会踩「协程被静默丢弃」的坑。

    # ---- 系统资源 ----
    def get_system_resources(self):
        """获取系统资源信息。

        CPU 用 `psutil.cpu_percent(interval=None)`：不阻塞。本方法会被 qqbot
        的异步回调调用，interval=1 会把整个事件循环卡住整整一秒。
        注意 None 模式的语义是「距上次调用以来的平均占用」—— 面板刚启动的
        第一次调用返回 0.0，之后再调就是正常值。
        """
        try:
            cpu_percent = psutil.cpu_percent(interval=None)
            memory = psutil.virtual_memory()
            disk = psutil.disk_usage('/')
            plugins_loaded = len(self.state.plugins_data.get('plugins', []))

            return {
                'platform': platform.system(),
                'platform_version': platform.version(),
                'python_version': platform.python_version(),
                'cpu_percent': cpu_percent,
                'memory_total': memory.total,
                'memory_used': memory.used,
                'memory_percent': memory.percent,
                'disk_total': disk.total,
                'disk_used': disk.used,
                'disk_percent': disk.percent,
                'plugins_loaded': plugins_loaded,
            }
        except Exception as e:
            self.log.error(f"获取系统资源信息失败: {e}")
            return {'error': str(e)}
