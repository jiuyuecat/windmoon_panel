"""
路由注册表（Flask Blueprint）
================================

mc_console 是面板核心功能，不再经过插件框架的 `register_webpage`。每个模块自报
路由，这里统一挂到一个 Blueprint 上，由 `service.init()` 调一次 `register(app)`。

模块两种写法都支持：

    ROUTES = [(视图, 路径, [方法]), …]      # 静态清单
    def routes(): return [...]              # 需要延迟取（比如要 import service）

`servers` 用的是 `routes()` 函数写法：它的视图函数在 `service` 里，模块顶层去
import 会循环导入。其余模块都是静态 ROUTES。

`/template/*` 那几条是**公开路由**：使用者是无头浏览器里的模板，没有面板登录
cookie。`main.py` 的全局守卫按 `PUBLIC_PREFIXES` 放行，安全边界由路径穿越检查
+ 渲染上下文 token 兜住，详见 `template_host.py`。
"""

from flask import Blueprint

from . import (about, commands, data, servers, settings_pages, stats,
               template_host, templates_api)

# 给 main.py 的全局守卫用：这些前缀不走登录校验。
PUBLIC_PREFIXES = ("/template/proxy/", "/template/api/", "/template/corsanywhere/")

bp = Blueprint("mc_console", __name__)


def collect():
    out = []
    for mod in (servers, data, settings_pages, commands, about, templates_api, stats):
        items = getattr(mod, "ROUTES", None)
        if items is None:
            fn = getattr(mod, "routes", None)
            items = fn() if fn else []
        out.extend(items)
    return out


def collect_public():
    return [
        (template_host.proxy_file, "/template/proxy/<pid>/<path:path>", ["GET"]),
        (template_host.api_options, "/template/api/<pid>/options", ["GET", "POST"]),
        (template_host.api_placeholder, "/template/api/<pid>/placeholder", ["POST"]),
        (template_host.api_servers, "/template/api/<pid>/servers", ["GET"]),
        (template_host.api_players, "/template/api/<pid>/players", ["POST"]),
        (template_host.cors_anywhere, "/template/corsanywhere/<pid>/<path:url>", ["GET"]),
    ]


def _endpoint(rule: str) -> str:
    """把 URL 规则变成一个稳定的 endpoint 名（Blueprint 内唯一）。"""
    name = rule.strip("/").replace("/", "__")
    for ch in "<>:":
        name = name.replace(ch, "")
    return "r_" + (name.replace("-", "_") or "root")


def register(app) -> int:
    """把全部路由挂到面板的 Flask app 上，返回条数（重复调用直接跳过）。"""
    if "mc_console" in app.blueprints:
        return 0
    count = 0
    for item in collect():
        view, rule, methods = item[0], item[1], item[2]
        bp.add_url_rule(rule, endpoint=_endpoint(rule),
                        view_func=view, methods=list(methods))
        count += 1
    for view, rule, methods in collect_public():
        bp.add_url_rule(rule, endpoint=_endpoint(rule),
                        view_func=view, methods=list(methods))
        count += 1
    app.register_blueprint(bp)
    return count
