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

`/template/*` 那几条挂在**公开前缀**（`PUBLIC_PREFIXES`）下：使用者是无头浏览器里
的模板，没有面板登录 cookie，但 `main.py:_template_route_allowed()` 会先做来源校验
（本机回环且无代理头，或已登录且有模板页权限）；安全边界还有路径穿越检查 + 渲染
上下文 token 兜住，详见 `template_host.py`。
"""

from flask import Blueprint

from . import (about, commands, data, servers, settings_pages, stats,
               template_host, templates_api)

# 给 main.py 的全局守卫用：这些前缀不走登录校验。
PUBLIC_PREFIXES = ("/template/proxy/", "/template/api/", "/template/corsanywhere/")

bp = Blueprint("mc_console", __name__)

# =====================================================================
# 接口 → 页面权限
# =====================================================================
#
# 3.13.17 起「MC 服务器」不再是整组管理员专属：普通用户可以在「用户管理 →
# 系统权限」里按页面授权（服务器列表 / 服务器状况及其子页……）。页面壳由
# main.py 的 /page/<name> 守卫拦，接口必须跟着拦 —— 否则拿到页面权限的人
# 直接敲 /api/mc/admin/... 就能读别的页面（玩家会话、命令回显、服务器密钥）。
#
# 每条规则是 (路径前缀, 允许的页面集合)：
#   · 集合里有任意一个页面权限就放行（共享接口）；
#   · API_ANY_PAGE 表示「任意一个 MC 页面权限」都行 —— 每页都要用的共享接口
#     用的下拉数据；
#   · **没有登记的 /api/mc/admin/* 一律只给管理员**（fail closed），比如
#     about / migrate 这种没有页面对应的接口。
#
# 前缀按列表顺序匹配，先匹配到的生效；更具体的规则要写在更宽的前面
# （players/unbind 在 players 之前）。stats/players 按 tab 区分两个页面，
# 单独在 pages_for_api() 里处理。

API_ANY_PAGE = "*"

API_PAGE_RULES = [
    # ---- 各页共用 ----
    # 服务器列表页自己的 state（含密钥/桥配置），只给拿到「服务器列表」的人
    ("/api/mc/admin/state", {"mc_home"}),
    ("/api/mc/admin/options", {"mc_page_data_players"}),
    # 五个统计页右上角的服务器下拉都走 stats/meta
    ("/api/mc/admin/stats/meta", {"mc_page_stats_online", "mc_page_stats_sessions",
                                  "mc_page_stats_geo", "mc_page_stats_perf",
                                  "mc_page_stats_plugins"}),

    # ---- 服务器列表 ----
    ("/api/mc/admin/live", {"mc_home"}),
    # 「重新生成服务器桥密钥」和 rename/toggle 共用 POST /api/mc/admin/server/update，
    # 靠请求体里的 action=regenerate 区分。这是破坏性操作（旧密钥立刻失效），不能
    # 跟着宽泛的 "/api/mc/admin/server/" 放给拿到 mc_home 的普通用户，所以单独
    # 收紧为管理员专属（allowed=None）。更具体的规则必须排在宽泛前缀之前。
    ("/api/mc/admin/server/update", None, "regenerate"),
    ("/api/mc/admin/server/", {"mc_home"}),

    # ---- 服务器状况 ----
    ("/api/mc/admin/stats/overview", {"mc_page_stats_online"}),
    ("/api/mc/admin/stats/activity", {"mc_page_stats_online"}),
    ("/api/mc/admin/stats/performance", {"mc_page_stats_perf"}),
    ("/api/mc/admin/stats/plugins", {"mc_page_stats_plugins"}),

    # ---- 数据管理 ----
    ("/api/mc/admin/social", {"mc_page_data_social"}),
    ("/api/mc/admin/players/unbind", {"mc_page_data_players", "mc_page_data_social"}),
    ("/api/mc/admin/players", {"mc_page_data_players"}),
    ("/api/mc/admin/groups", {"mc_page_data_groups"}),
    ("/api/mc/admin/quit", {"mc_page_data_groups"}),
    ("/api/mc/admin/bind", {"mc_page_bind_config"}),

    # ---- 命令管理 ----
    ("/api/mc/admin/commands", {"mc_page_cmd_custom"}),
    ("/api/mc/admin/console", {"mc_page_cmd_console"}),
    ("/api/mc/admin/bridge/players", {"mc_page_cmd_console"}),

    # ---- 扩展管理 ----
    ("/api/mc/admin/ticket", {"mc_page_ext_feedback"}),
    ("/api/mc/admin/settings", {"mc_page_ext_feedback"}),
    ("/api/mc/admin/bridge/settings", {"mc_page_ext_feedback"}),
    ("/api/mc/admin/templates", {"mc_page_ext_template"}),
    ("/api/mc/admin/sync", {"mc_page_ext_sync"}),
    ("/api/mc/admin/rename", {"mc_page_ext_rename"}),
]


def _rule_matches(rule: tuple, path: str) -> bool:
    """一条规则是否命中。三元组形式 `(prefix, allowed, action)` 还要求 POST
    请求体里的 `action` 等于指定值 —— 用于同一路径下把高风险动作单独收紧。"""
    if not path.startswith(rule[0]):
        return False
    if len(rule) > 2:
        try:
            from flask import request as _request
            body = _request.get_json(silent=True) if _request else None
        except RuntimeError:
            body = None                 # 没有请求上下文（离线单测等）
        if not isinstance(body, dict) or str(body.get("action") or "") != rule[2]:
            return False
    return True


def pages_for_api(path: str, args=None):
    """这条管理接口需要哪些页面权限。

    返回：
      · 页面 key 的集合 —— 用户有其中任意一个即可；
      · API_ANY_PAGE —— 任意一个 MC 页面权限即可；
      · None —— 只给管理员（未登记接口或管理员专属动作，fail closed）。

    `args` 传 request.args：stats/players 被「玩家会话」和「地理位置」两页共用，
    按 tab 区分（geo / joinaddr 归地理位置，其余归玩家会话）。
    """
    if path == "/api/mc/admin/stats/players":
        tab = (args.get("tab") if args is not None else None) or "sessions"
        if tab in ("geo", "joinaddr"):
            return {"mc_page_stats_geo"}
        return {"mc_page_stats_sessions"}
    for rule in API_PAGE_RULES:
        if _rule_matches(rule, path):
            return rule[1]
    return None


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
