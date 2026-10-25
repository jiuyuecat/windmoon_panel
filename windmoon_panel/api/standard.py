"""
StandardAPI - 标准 API
======================

提供插件开发常用功能：页面注册、侧边栏管理、预加载等。
"""

import logging
from typing import Callable, Optional, List

from .state import AppState, current_plugin


def _make_unloaded_view(plugin_name: str) -> Callable:
    """
    生成一个「插件已卸载」的占位视图。

    路由删不掉（见 `register_webpage` 的说明），但可以让它明确报出状态，
    而不是继续执行已卸载插件的旧代码 —— 后者会让人以为插件还在跑。
    """
    def _view(*args, **kwargs):
        return (
            f"插件 {plugin_name} 已卸载，该接口不再可用。"
            f"在面板「仪表盘 → 已加载插件」里重新加载它即可恢复。"
        ), 503

    _view.__name__ = f"unloaded_{plugin_name}"
    return _view


class MainAppAPI:
    """标准 API，面向普通插件开发者。"""

    def __init__(self, main_app, plugin_log: logging.Logger, state: AppState):
        self.main_app = main_app
        self.log = plugin_log
        self.state = state

    # ---- 页面注册 ----
    def register_webpage(self, page: Callable, endpoint: str, methods: Optional[List[str]] = None,
                         public: bool = False):
        """
        注册 URL 路由。

        `public=True` 表示这条路由**自己带鉴权**，不走面板登录态 —— 全局守卫会跳过它。
        只有确实在校验凭据的接口才该这么标（例如 MC 上报的 `X-Windmoon-Key`）；
        标错了就是一个对全网敞开的洞。

        同一个插件重载时会再次调用本方法，此时**替换视图函数**而不是新增路由。
        原因：Flask 不允许重复注册同名 endpoint（抛 AssertionError
        "View function mapping is overwriting an existing endpoint function"），
        而 Werkzeug 3.x 的 url_map 没有可靠的删规则接口 —— `_rules` 是个每次
        现算的 property，`url_map._rules.remove(...)` 是**空操作**（本仓库
        `CoreAPI.modify_routing` 里就有一处这样的无效代码）。

        换视图函数既让新代码生效，又完全不动路由表，是最稳的做法。

        局限：`methods` 只在首次注册时生效，重载时改了不会更新。

        ⚠️ **一个路径只能对应一个视图。** Flask 的 endpoint 名就是这里传的 `endpoint`
        （也就是 URL 路径），所以对同一路径注册第二次会**顶掉第一次** —— 因为
        「重载替换视图函数」这个机制正是按 endpoint 找的。想让同一路径同时处理
        GET 和 POST，请注册**一个**视图并在里面按 `request.method` 分派，
        而不是注册两个。

        不同插件注册同一个路径时会拒绝后注册的那个并记 error，而不是崩溃。
        """
        if methods is None:
            methods = ['GET', 'POST']
        owner = current_plugin()
        existing_owner = self.state.web_endpoint_owners.get(endpoint)

        if existing_owner is not None and owner and existing_owner != owner:
            self.log.error(
                f"路由 {endpoint} 已被插件 {existing_owner} 注册，"
                f"插件 {owner} 的注册被拒绝"
            )
            return False

        if endpoint in self.main_app.view_functions:
            self.main_app.view_functions[endpoint] = page
            self.log.info(f"网页已更新: {endpoint}")
        else:
            self.main_app.add_url_rule(endpoint, endpoint, view_func=page, methods=methods)
            self.log.debug(f"网页已注册: {endpoint}")

        if owner:
            self.state.web_endpoint_owners[endpoint] = owner

        # 自鉴权标记跟着注册一起更新：重载时改了 public 也要立刻生效，
        # 否则一个接口从公开改成需登录（或反过来）要等下次重启面板。
        if public:
            self.state.public_endpoints.add(endpoint)
        else:
            self.state.public_endpoints.discard(endpoint)
        return True

    def register_AJAX_webpage(self, page: str, name: str):
        """注册新的 AJAX 网页"""
        self.state.ajax_webpages[name] = page
        owner = current_plugin()
        if owner:
            self.state.ajax_page_owners[name] = owner
        self.log.debug(f"AJAX 页面已注册: {name}")
        return True

    # ---- 侧边栏管理 ----
    def register_sidebar(self, name: str, icon: str, page_name: str,
                         group: Optional[str] = None,
                         children: Optional[List[dict]] = None):
        """注册新的侧边栏条目。

        `group` 指定这个条目落到哪个分组（如 "mc"）。不传则按页面名走面板的固定
        映射、否则落到「插件与功能」。分组名必须是面板认识的那几个，否则会被忽略。

        `children` 让这个条目变成一个**可展开的父节点**（本身不是页面，点它只开合）。
        每个子项形如 {'name','icon','page'}，同样带 owner 归属，卸载时会被一并摘掉。
        """
        owner = current_plugin()
        entry = {'name': name, 'icon': icon, 'page': page_name}
        if owner:
            entry['owner'] = owner
        if group:
            entry['group'] = group
        if children:
            entry['children'] = [
                {**child, **({'owner': owner} if owner else {})}
                for child in children
            ]
        self.state.sidebar_data['menu'].append(entry)
        self.log.debug(f"侧边栏已注册: {name}")
        return True

    # ---- 插件清理 ----

    def cleanup_plugin(self, name: str) -> dict:
        """
        摘掉指定插件注册的 AJAX 页面、侧边栏项，并把它的路由置为「已卸载」。

        由 `PluginController.unload_plugin()` 调用。重载 = 先卸载再加载，所以
        重载走的也是这条路 —— 这也是为什么重载后侧边栏不会越堆越多。

        路由不删（Werkzeug 3.x 删不掉），而是换成返回 503 的占位视图。比留着一个
        指向已卸载插件旧代码的路由要好：调用方拿到的是明确的「插件已卸载」，
        而不是一个行为诡异的旧响应。
        """
        result = {'ajax_pages': 0, 'sidebar': 0, 'routes': 0, 'health_checks': 0}

        for page_name, owner in list(self.state.ajax_page_owners.items()):
            if owner == name:
                self.state.ajax_webpages.pop(page_name, None)
                self.state.ajax_page_owners.pop(page_name, None)
                result['ajax_pages'] += 1

        # 摘掉它注册的健康检查，否则仪表盘会一直显示一个已经卸载的插件的结论
        for check_name, check in list(self.state.health_checks.items()):
            if check.get('owner') == name:
                self.state.health_checks.pop(check_name, None)
                result['health_checks'] += 1

        menu = self.state.sidebar_data['menu']
        kept = [item for item in menu if item.get('owner') != name]
        result['sidebar'] = len(menu) - len(kept)
        self.state.sidebar_data['menu'] = kept

        stub = _make_unloaded_view(name)
        for endpoint, owner in list(self.state.web_endpoint_owners.items()):
            if owner == name:
                if endpoint in self.main_app.view_functions:
                    self.main_app.view_functions[endpoint] = stub
                self.state.web_endpoint_owners.pop(endpoint, None)
                self.state.public_endpoints.discard(endpoint)
                result['routes'] += 1

        if any(result.values()):
            self.log.info(
                f"已清理插件 {name} 的注册物料: "
                f"{result['ajax_pages']} 个页面 / {result['sidebar']} 个侧边栏项 / "
                f"{result['routes']} 条路由"
            )
        return result

    def set_sidebar_data(self, name: str, icon: Optional[str] = None, page: Optional[str] = None):
        """更改设置侧边栏数据（不改名）"""
        for item in self.state.sidebar_data['menu']:
            if item['name'] == name:
                if icon:
                    item['icon'] = icon
                if page:
                    item['page'] = page
                return True
        self.log.warning(f"侧边栏 {name} 不存在")
        return False

    def rename_sidebar(self, name: str, new_name: str):
        """重命名侧边栏"""
        for item in self.state.sidebar_data['menu']:
            if item['name'] == name:
                item['name'] = new_name
                return True
        self.log.warning(f"侧边栏 {name} 不存在")
        return False

    def remove_sidebar(self, name: str):
        """删除侧边栏"""
        original_len = len(self.state.sidebar_data['menu'])
        self.state.sidebar_data['menu'] = [
            item for item in self.state.sidebar_data['menu'] if item['name'] != name
        ]
        removed = len(self.state.sidebar_data['menu']) < original_len
        if removed:
            self.log.info(f"侧边栏已删除: {name}")
        return removed

    def set_sidebar_position(self, name: str, position: int):
        """设置侧边栏位置"""
        menu = self.state.sidebar_data['menu']
        for item in menu:
            if item['name'] == name:
                menu.remove(item)
                menu.insert(position, item)
                self.log.info(f"侧边栏位置已调整: {name} -> {position}")
                return True
        self.log.warning(f"侧边栏 {name} 不存在")
        return False

    # ---- 日志与信息 ----
    def show_log(self, message: str, message_level: str = "info"):
        """显示消息到主程序界面"""
        valid_levels = ["debug", "info", "warning", "error", "critical"]
        if message_level not in valid_levels:
            message_level = "info"
        level_attr = getattr(logging, message_level.upper(), logging.INFO)
        self.log.log(level_attr, message)
        return True

    def get_Logger(self) -> logging.Logger:
        """获取插件日志对象"""
        return self.log

    def get_app_info(self):
        """获取主程序信息"""
        return {
            "name": "windmoon panel",
            "version": "1.0.0",
            "author": "xiaoliang"
        }

    # ---- 内部状态访问（只读，供主程序使用） ----
    @property
    def sidebar(self):
        return self.state.sidebar_data

    @property
    def ajax_pages(self):
        return self.state.ajax_webpages
