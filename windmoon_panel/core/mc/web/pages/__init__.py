"""
mc_console 的页面与侧边栏
=========================

侧边栏「MC 服务器」栏目下大多是两层：一级是分类，二级是各功能页。面板的侧边栏
渲染要求**每个一级项自己也有一个页面**（`build_sidebar_items` 在没有 `page` 时
直接丢掉整个条目），所以分类都配了一个「分类总览」页 —— 一张卡片网格，既是分类
的落地页，也是那些子页面的入口。

一级项不一定是分类：功能页自己撑得起一个一级项时就直挂 `TREE` 顶层（「软件信息」），
没有子项；`TREE` 里没写 `_LOADERS` 的一级项才落到总览页。

本模块不再往插件的 `ajax_webpages` 注册，而是提供两个函数给 `main.py`：
`page_html(name)` 与 `sidebar_items()` —— 面板核心直接调用，不走插件注册接口。

页面 key 统一 `mc_page_*` 前缀，主页是 `mc_home`。新增页面要动两处：`TREE` 里加
一条、下面的 `_LOADERS` 里把 key 对上模块的 `get_html`。
"""

from . import (about, bind_query, bind_settings, commands, console, feedback,
               groups, nickname, overview, players, quit_events, social, sync,
               template)  # noqa: F401
from ..page import get_html as servers_html

# page key → 取 HTML 的函数
_LOADERS = {
    "mc_home": servers_html,

    "mc_page_ext_template": template.get_html,
    "mc_page_ext_feedback": feedback.get_html,

    "mc_page_data_social": social.get_html,
    "mc_page_data_players": players.get_html,
    "mc_page_data_groups": groups.get_html,

    "mc_page_bind_config": bind_settings.get_html,
    "mc_page_bind_query": bind_query.get_html,

    "mc_page_cmd_custom": commands.get_html,
    "mc_page_cmd_console": console.get_html,

    "mc_page_ext_quit": quit_events.get_html,
    "mc_page_ext_rename": nickname.get_html,
    "mc_page_ext_sync": sync.get_html,

    "mc_page_about": about.get_html,
}

# 侧边栏结构：一级 = 分类或直接的功能页（自己也有页面），二级 = 功能页
TREE = [
    {
        "name": "MC 服务器", "icon": "fa-server", "page": "mc_home",
        "desc": "服务器清单、密钥、在线状态与玩家工单",
    },
    {
        "name": "扩展管理", "icon": "fa-puzzle-piece", "page": "mc_page_ext",
        "desc": "图片模板、玩家反馈与各项扩展功能（渲染器在面板的「系统设置」里配）",
        "children": [
            {"name": "图片模板", "icon": "fa-th-large", "page": "mc_page_ext_template",
             "desc": "上传模板包、配触发词、试渲染一张看看效果"},
            {"name": "玩家反馈", "icon": "fa-ticket", "page": "mc_page_ext_feedback",
             "desc": "玩家在游戏里提交的反馈，处理与补发都在这"},
            {"name": "退群事件", "icon": "fa-sign-out", "page": "mc_page_ext_quit",
             "desc": "有人退群时发什么消息、要不要顺手解绑"},
            {"name": "群名片更改", "icon": "fa-font", "page": "mc_page_ext_rename",
             "desc": "进服时把群名片改成游戏名，以及谁可以放行"},
            {"name": "群服互通", "icon": "fa-refresh", "page": "mc_page_ext_sync",
             "desc": "游戏与 QQ 群的消息双向转发、跨服广播与违禁词"},
        ],
    },
    {
        "name": "数据管理", "icon": "fa-database", "page": "mc_page_data",
        "desc": "社交账号、玩家档案与群组",
        "children": [
            {"name": "社交账号", "icon": "fa-user-circle", "page": "mc_page_data_social",
             "desc": "已绑定的 QQ 号，以及各自绑了哪些玩家"},
            {"name": "玩家管理", "icon": "fa-users", "page": "mc_page_data_players",
             "desc": "玩家档案、绑定关系、归属服务器与历史记录"},
            {"name": "群组管理", "icon": "fa-sitemap", "page": "mc_page_data_groups",
             "desc": "机器人所在的 QQ 群、入群欢迎语与成员查看"},
        ],
    },
    {
        "name": "绑定管理", "icon": "fa-link", "page": "mc_page_bind",
        "desc": "验证码流程与群内绑定查询",
        "children": [
            {"name": "绑定设置", "icon": "fa-key", "page": "mc_page_bind_config",
             "desc": "验证码规则、绑定上限，以及每条提示消息"},
            {"name": "绑定查询", "icon": "fa-search", "page": "mc_page_bind_query",
             "desc": "在群里查绑定的触发词与可用范围"},
        ],
    },
    {
        "name": "命令相关", "icon": "fa-terminal", "page": "mc_page_cmd",
        "desc": "群内触发的自定义命令，以及面板上的远程命令",
        "children": [
            {"name": "自定义命令", "icon": "fa-magic", "page": "mc_page_cmd_custom",
             "desc": "群里发关键词 → 服务器执行 → 结果（或图片）发回群"},
            {"name": "远程命令", "icon": "fa-terminal", "page": "mc_page_cmd_console",
             "desc": "面板上给服务器下发命令，看回显与历史"},
        ],
    },
    {
        "name": "软件信息", "icon": "fa-heartbeat", "page": "mc_page_about",
        "desc": "版本、连接状态、数据统计，以及从 EasyBot 导入",
    },
]


def _walk(nodes=None):
    for node in (nodes if nodes is not None else TREE):
        yield node
        for child in node.get("children") or []:
            yield child


def html_of(node) -> str:
    loader = _LOADERS.get(node["page"])
    if loader is not None:
        return loader()
    # 没写 loader 的一级项 = 分类总览：把子项渲染成卡片网格
    return overview.get_html(node)


_PAGE_CACHE = None


def page_html(page_name: str):
    """返回某个页面的 HTML 片段；不认识的页面返回 None。

    页面都是 Python 字符串（`web/pages/*.py` 的 get_html），不是 Jinja 模板；
    首次调用时统一生成一次并缓存，避免每次请求都重新拼几万字符。
    """
    global _PAGE_CACHE
    if _PAGE_CACHE is None:
        _PAGE_CACHE = {node["page"]: html_of(node) for node in _walk()}
    return _PAGE_CACHE.get(page_name)


def sidebar_items() -> list:
    """侧边栏条目（带 group="mc"，不带 owner —— 核心功能不参与插件清理）。

    带子项的父项会带上 `overview=True`：它自己也是一个页面（分类总览），点击时
    先跳过去再展开 —— 没有这个标记的话父项只开合、总览页永远点不到。
    """
    items = []
    for top in TREE:
        kids = top.get("children") or []
        items.append({
            "name": top["name"],
            "icon": top["icon"],
            "page": top["page"],
            "group": "mc",
            "overview": bool(kids),
            "children": [
                {"name": c["name"], "icon": c["icon"], "page": c["page"]}
                for c in kids
            ] or None,
        })
    return items


def all_pages():
    """给「页面清单是否和布局一致」这类检查用。"""
    return [n["page"] for n in _walk()]

