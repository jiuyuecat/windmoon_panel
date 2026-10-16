"""
mc_bridge 的页面与侧边栏注册
============================

侧边栏「MC 服务器」栏目下挂两层：一级是分类，二级是各功能页。面板的侧边栏渲染
要求**每个一级项自己也有一个页面**（`main.permitted()` 在没有 `page` 时直接返回
False，整个条目会消失），所以每个分类都配了一个「分类总览」页 —— 一张卡片网格，
既是分类的落地页，也是那些子页面的入口。

分类与子页的划分照 `需要迁移的功能.txt` 里的清单（那是用户给的验收口径），
顺序也一致。`TREE` 里没写 `_LOADERS` 的一级项自动落到总览页。

页面 key 统一 `mc_page_*` 前缀。新增页面要动两处：`TREE` 里加一条、下面的
`_LOADERS` 里把 key 对上模块的 `get_html`。
"""

from . import (about, bind_query, bind_settings, commands, console, feedback,
               groups, nickname, overview, players, quit_events, social, sync,
               template)  # noqa: F401
from ..page import get_html as servers_html

# page key → 取 HTML 的函数
_LOADERS = {
    "mc_bridge_page": servers_html,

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

    "mc_page_soft_about": about.get_html,
}

# 侧边栏结构：一级 = 分类（自己也有页面），二级 = 功能页
TREE = [
    {
        "name": "MC 服务器", "icon": "fa-server", "page": "mc_bridge_page",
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
        "name": "软件相关", "icon": "fa-info-circle", "page": "mc_page_soft",
        "desc": "各子系统运行状态与数据导入",
        "children": [
            {"name": "软件信息", "icon": "fa-heartbeat", "page": "mc_page_soft_about",
             "desc": "版本、连接状态、数据统计，以及从 EasyBot 导入"},
        ],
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


def register(api_obj) -> None:
    """注册所有页面与侧边栏。init() 里调一次。"""
    for node in _walk():
        api_obj.register_AJAX_webpage(html_of(node), node["page"])

    for top in TREE:
        kids = top.get("children") or []
        api_obj.register_sidebar(
            top["name"], top["icon"], top["page"], group="mc",
            children=[{"name": c["name"], "icon": c["icon"], "page": c["page"]}
                      for c in kids] or None)


def all_pages():
    """给「页面清单是否和 ADMIN_ONLY_PAGES / 布局一致」这类检查用。"""
    return [n["page"] for n in _walk()]
