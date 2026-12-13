"""
mc_console 的页面与侧边栏
=========================

侧边栏「MC 服务器」栏目下大多是两层：一级是分类，二级是各功能页。分类**没有
自己的页面**：点它只开合子菜单，所以 `TREE` 里那四个
分类只写 `page` 当稳定标识 —— 布局要按它记顺序、记显示/隐藏，但它不对应任何
可加载的页面（`page_html()` 认识不了就返回 None）。一级项也不一定是分类：功能页
自己撑得起一个一级项时就直挂 `TREE` 顶层（「MC 服务器」），没有子项。

本模块不再往插件的 `ajax_webpages` 注册，而是提供两个函数给 `main.py`：
`page_html(name)` 与 `sidebar_items()` —— 面板核心直接调用，不走插件注册接口。

页面 key 统一 `mc_page_*` 前缀，主页是 `mc_home`。新增页面要动两处：`TREE` 里加
一条、下面的 `_LOADERS` 里把 key 对上模块的 `get_html`。
"""

from . import (bind_settings, commands, console, feedback,
               groups, nickname, players, social,
               stats_geo, stats_online, stats_perf, stats_plugins,
               stats_sessions, sync, template)  # noqa: F401
from ..page import get_html as servers_html

# page key → 取 HTML 的函数
_LOADERS = {
    "mc_home": servers_html,

    # 「服务器状况」下的几块拆成了独立页面（原来挤在「玩家数据」页的几个
    # tab 里）。老的书签 / 记住的上次页面还指着这些 key，别让 page_html()
    # 返回 None —— 指到最接近的那个页面去。
    #
    # 3.13.7：「在线活动」页整页并进了「玩家会话」页。2026-11-15 又按
    # 「是否跟着日历变」拆开：跟日历无关的卡（当前玩家数 / 在线玩家峰值 /
    # 近 7 天 / 活跃玩家 / 活跃概况）回到「上线状况」页（stats_online）。
    "mc_page_stats_sessions": stats_sessions.get_html,
    "mc_page_stats_online": stats_online.get_html,
    "mc_page_stats_geo": stats_geo.get_html,
    "mc_page_stats_perf": stats_perf.get_html,
    "mc_page_stats_plugins": stats_plugins.get_html,

    "mc_page_ext_template": template.get_html,
    "mc_page_ext_feedback": feedback.get_html,

    "mc_page_data_social": social.get_html,
    "mc_page_data_players": players.get_html,
    "mc_page_data_groups": groups.get_html,

    "mc_page_bind_config": bind_settings.get_html,

    "mc_page_cmd_custom": commands.get_html,
    "mc_page_cmd_console": console.get_html,

    "mc_page_ext_rename": nickname.get_html,
    "mc_page_ext_sync": sync.get_html,
}

# 历史书签 key 指到最接近的现役页：overview / activity（老「在线活动」页）
# 2026-11-15 起指「上线状况」（那批固定窗口卡回了这一页），players 指玩家会话。
# 它们共享同一份缓存（_PAGE_CACHE 只存正名 key 那一项），别把同一份几万
# 字符的大字符串存三份。
_PAGE_ALIASES = {
    "mc_page_stats_overview": "mc_page_stats_online",
    "mc_page_stats_activity": "mc_page_stats_online",
    "mc_page_stats_players": "mc_page_stats_sessions",
}

# 侧边栏结构：一级 = 分类（只开合）或直接的功能页，二级 = 功能页。
# 分类的 `page` 只是标识符，不是页面 —— 见模块开头的说明。
TREE = [
    # 顶层顺序就是这一栏在侧边栏里的顺序（存过 layout.yaml 的机器按存下来的走）。
    {
        "name": "服务器列表", "icon": "fa-server", "page": "mc_home",
    },
    {
        # 图标用原来「服务器概览」那个（fa-dashboard）：概览和在线活动都并进
        # 玩家数据页之后没自己的项了，图标跟着分类走。原来的 fa-chart-line 在
        # 图标 sprite 里没有，渲染出来是空白，所以这一栏之前看着像「没图标」。
        "name": "服务器状况", "icon": "fa-dashboard", "page": "mc_page_stats",
        "children": [
            # 2026-11-15：「上线状况」从玩家会话页拆出来（跟日历无关的固定
            # 窗口卡）。fa-line-chart 在图标 sprite 里有（老的 fa-chart-line
            # 拼反了，渲染出来是空白）。
            {"name": "上线状况", "icon": "fa-line-chart", "page": "mc_page_stats_online"},
            {"name": "玩家会话", "icon": "fa-clock", "page": "mc_page_stats_sessions"},
            {"name": "地理位置", "icon": "fa-globe", "page": "mc_page_stats_geo"},
            {"name": "性能状态", "icon": "fa-tachometer", "page": "mc_page_stats_perf"},
            {"name": "插件概览", "icon": "fa-puzzle-piece", "page": "mc_page_stats_plugins"},
        ],
    },
    {
        "name": "数据管理", "icon": "fa-database", "page": "mc_page_data",
        "children": [
            {"name": "社交账号", "icon": "fa-user-circle", "page": "mc_page_data_social"},
            {"name": "玩家管理", "icon": "fa-users", "page": "mc_page_data_players"},
            {"name": "群组管理", "icon": "fa-sitemap", "page": "mc_page_data_groups"},
            {"name": "绑定设置", "icon": "fa-key", "page": "mc_page_bind_config"},
        ],
    },
    {
        "name": "命令管理", "icon": "fa-terminal", "page": "mc_page_cmd",
        "children": [
            {"name": "自定义命令", "icon": "fa-magic", "page": "mc_page_cmd_custom"},
            {"name": "远程命令", "icon": "fa-terminal", "page": "mc_page_cmd_console"},
        ],
    },
    {
        "name": "扩展管理", "icon": "fa-puzzle-piece", "page": "mc_page_ext",
        "children": [
            {"name": "玩家反馈", "icon": "fa-ticket", "page": "mc_page_ext_feedback"},
            {"name": "图片模板", "icon": "fa-th-large", "page": "mc_page_ext_template"},
            {"name": "群服互通", "icon": "fa-refresh", "page": "mc_page_ext_sync"},
            {"name": "群名片更改", "icon": "fa-font", "page": "mc_page_ext_rename"},
        ],
    },
]


_PAGE_CACHE = {}


def canonical_page(page_name: str) -> str:
    """把历史书签 key 换成现役页面 key。

    权限守卫要按「真正的页面」判，不能让人用老别名绕过 —— 比如
    `mc_page_stats_overview` 实际打开的是「上线状况」，就该按
    `mc_page_stats_online` 的授权来判。
    """
    return _PAGE_ALIASES.get(page_name, page_name)


def page_html(page_name: str):
    """返回某个页面的 HTML 片段；不认识的页面返回 None。

    页面都是 Python 字符串（`web/pages/*.py` 的 `get_html`），不是 Jinja 模板；
    惰性构建 —— 第一次被请求到才生成并缓存，避免没人访问的页面也在启动时
    白拼几万字符。别名 key（_PAGE_ALIASES）复用正名 key 的那一份缓存。
    """
    key = _PAGE_ALIASES.get(page_name, page_name)
    html = _PAGE_CACHE.get(key)
    if html is None:
        loader = _LOADERS.get(key)
        if loader is None:
            return None
        html = loader()
        _PAGE_CACHE[key] = html
    return html


def sidebar_items() -> list:
    """侧边栏条目（带 group="mc"，不带 owner —— 核心功能不参与插件清理）。

    带子项的父项是纯分组：点它只开合，不加载页面（前端的行为见 windmoon.js 的
    parentNode）。`page` 只是布局用的稳定标识，别拿它去取页面。
    """
    items = []
    for top in TREE:
        kids = top.get("children") or []
        items.append({
            "name": top["name"],
            "icon": top["icon"],
            "page": top["page"],
            "group": "mc",
            "children": [
                {"name": c["name"], "icon": c["icon"], "page": c["page"]}
                for c in kids
            ] or None,
        })
    return items

