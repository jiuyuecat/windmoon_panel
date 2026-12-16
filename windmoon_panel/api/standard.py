"""
StandardAPI - 标准 API
======================

提供插件开发常用功能：页面注册、侧边栏管理、预加载等。
"""

import logging
import threading
from typing import Callable, Optional, List

from werkzeug.routing import Rule

from .state import AppState, current_plugin


# 运行期上传/重载插件时，init 可能发生在面板已经处理过第一个请求之后。
# 这把锁把「查 view_functions → 改 url_map/view_functions」串成原子操作，
# 避免并发上传/重载互相踩踏（典型症状：重复 Rule 或视图被旧插件覆盖）。
_REGISTER_LOCK = threading.RLock()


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
    def register_webpage(self, page: Callable, endpoint: str,
                         methods: Optional[List[str]] = None):
        """
        注册 URL 路由。

        同一个插件重载时会再次调用本方法，此时**替换视图函数**而不是新增路由。
        原因：Flask 不允许重复注册同名 endpoint（抛 AssertionError
        "View function mapping is overwriting an existing endpoint function"），
        而 Werkzeug 3.x 的 url_map 没有可靠的删规则接口 —— `_rules` 是个每次
        现算的 property，`url_map._rules.remove(...)` 是**空操作**。

        换视图函数既让新代码生效，又完全不动路由表，是最稳的做法。

        局限：`methods` 只在首次注册时生效，重载时改了不会更新。

        ⚠️ **一个路径只能对应一个视图。** Flask 的 endpoint 名就是这里传的 `endpoint`
        （也就是 URL 路径），所以对同一路径注册第二次会**顶掉第一次** —— 因为
        「重载替换视图函数」这个机制正是按 endpoint 找的。想让同一路径同时处理
        GET 和 POST，请注册**一个**视图并在里面按 `request.method` 分派，
        而不是注册两个。

        不同插件注册同一个路径时会拒绝后注册的那个并记 error，而不是崩溃。

        运行期加载（上传插件、热重载、后台装完依赖后加载）时，init 可能发生在
        面板已经处理过第一个请求之后。Flask 不允许首请求后再调 `add_url_rule`
        （setupmethod 守卫抛 AssertionError）。此时回退为直接往 url_map 加 Rule
        并写入 view_functions —— Werkzeug 的 `Map.add` 会把 matcher 标脏，后续
        请求照样能匹配到新路由。首请求前仍走原来的 `add_url_rule`，路径不变。
        """
        if methods is None:
            methods = ['GET', 'POST']

        with _REGISTER_LOCK:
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
                try:
                    self.main_app.add_url_rule(
                        endpoint, endpoint, view_func=page, methods=methods
                    )
                    self.log.debug(f"网页已注册: {endpoint}")
                except AssertionError as e:
                    # 只兜「首请求后 setupmethod 被封」这一种断言；其它断言
                    # （如 endpoint 被外部代码重复注册）照原样抛出，别掩盖 bug。
                    if ("can no longer be called" not in str(e)
                            and not getattr(self.main_app, "_got_first_request", False)):
                        raise
                    self.main_app.url_map.add(
                        Rule(endpoint, endpoint=endpoint, methods=methods)
                    )
                    # Rule 匹配到之后 Flask 要按 endpoint 取视图函数，必须显式写入。
                    self.main_app.view_functions[endpoint] = page
                    self.log.info(f"网页已注册（首请求后热加载）: {endpoint}")

            if owner:
                self.state.web_endpoint_owners[endpoint] = owner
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
        result = {'ajax_pages': 0, 'sidebar': 0, 'routes': 0}

        for page_name, owner in list(self.state.ajax_page_owners.items()):
            if owner == name:
                self.state.ajax_webpages.pop(page_name, None)
                self.state.ajax_page_owners.pop(page_name, None)
                result['ajax_pages'] += 1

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
                result['routes'] += 1

        if any(result.values()):
            self.log.info(
                f"已清理插件 {name} 的注册物料: "
                f"{result['ajax_pages']} 个页面 / {result['sidebar']} 个侧边栏项 / "
                f"{result['routes']} 条路由"
            )
        return result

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
