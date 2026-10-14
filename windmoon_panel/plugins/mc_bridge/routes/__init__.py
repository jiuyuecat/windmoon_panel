"""
路由注册表
==========

`main.init()` 里曾经是一长串 `register_webpage(...)`，加页面就得往那段里塞两行。
现在每个模块自报路由，这里汇总注册一次 —— 新增页面只动一个模块。

模块两种写法都支持：

    ROUTES = [(视图, 路径, [方法]), …]      # 静态清单
    def routes(): return [...]              # 需要延迟取（比如要 import main）

每项是 `(视图函数, 路径, 方法列表)`，可选的第四项 `public=True` 表示这条不走面板
登录校验（只有游戏服务器上报那两个入口用得上）。

`servers` 用的是 `routes()` 函数写法：它的视图函数在 `main` 里，模块顶层去
import `main` 就成了循环导入。其余模块都是静态 ROUTES。
"""

from . import (about, commands, data, servers, settings_pages, template_host,
               templates_api)


def collect():
    out = []
    for mod in (servers, data, settings_pages, commands, about, templates_api):
        items = getattr(mod, "ROUTES", None)
        if items is None:
            fn = getattr(mod, "routes", None)
            items = fn() if fn else []
        out.extend(items)
    return out


def collect_public():
    """**不走面板登录校验**的路由。

    目前只有模板宿主那几条（`/template/...`）：它们的使用者是**无头浏览器里的
    模板**，那个浏览器进程没有面板的登录 cookie，走校验的话模板永远加载不出来。
    安全边界由路径穿越检查 + 渲染上下文 token 兜住，详见 routes/template_host.py。
    """
    return [
        (template_host.proxy_file, "/template/proxy/<pid>/<path:path>", ["GET"]),
        (template_host.api_options, "/template/api/<pid>/options", ["GET", "POST"]),
        (template_host.api_placeholder, "/template/api/<pid>/placeholder", ["POST"]),
        (template_host.api_servers, "/template/api/<pid>/servers", ["GET"]),
        (template_host.api_players, "/template/api/<pid>/players", ["POST"]),
    ]


def register_all(api_obj) -> int:
    count = 0
    for item in collect():
        view, rule, methods = item[0], item[1], item[2]
        public = bool(item[3]) if len(item) > 3 else False
        api_obj.register_webpage(view, rule, methods=list(methods), public=public)
        count += 1
    for view, rule, methods in collect_public():
        api_obj.register_webpage(view, rule, methods=list(methods), public=True)
        count += 1
    return count
