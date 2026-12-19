"""
Config Loader - 配置文件加载器
===============================

支持 YAML 格式配置，自动创建默认配置。
用法:
    from config.loader import get_config, get_server_config, get_logging_config
    cfg = get_config()
    server = get_server_config()
"""

import re
import yaml
from pathlib import Path

from core.jsonstore import atomic_write_text


CONFIG_DIR = Path(__file__).parent


def _ensure_file(path: Path, default_content: str):
    """如果文件不存在，自动创建默认内容"""
    if not path.exists():
        path.write_text(default_content, encoding="utf-8")


def _load_yaml(path: Path) -> dict:
    """安全加载 YAML，失败返回空字典"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except Exception:
        return {}


# ---- 默认配置内容 ----
# 面板自身、网页监听、日志都在这一个文件里。qqbot / layout / panel 是「每台机器
# 自己的」配置，仍旧各自独立（见下面各节），别合并进来。

_DEFAULT_CONFIG = """# Windmoon Panel 配置
panel:
  name: "windmoon panel"
  # 版本号**唯一真值源就是仓库里的这个文件**，代码里没有第二份。
  # 这里写 0.0.0 只是兜底：config.yaml 缺失或被删时自动生成的模板。
  # 正常部署由 update.py 从仓库同步覆盖成本版真实版本。
  version: "0.0.0"
  author: "xiaoliang"

# 调试模式（开发环境开，生产关）
debug: false

# 账户系统
auth:
  # 关掉后只能由管理员建号
  enable_registration: true
  # 新注册用户的默认角色: user / admin
  default_role: "user"
  # 关掉后注册不需要邀请码
  require_invite: true
  # 登录态空闲超时（小时）。最后一次请求之后超过这个时间就要重新登录；
  # 每次请求都会自动续期，天天在用的人不会掉线。
  session_timeout_hours: 24

# 插件目录
plugin_dir: "plugins"

# 网页监听
server:
  host: "0.0.0.0"
  port: 56789

# 日志
logging:
  # DEBUG / INFO / WARNING / ERROR / CRITICAL
  level: "INFO"
  colored: true
  file_logging: true
  log_dir: "logs"
  rotate_by_date: true
"""

# config.yaml 里少了 server / logging 段时的兜底值，与上面那份模板一致。
_DEFAULT_SERVER = {"host": "0.0.0.0", "port": 56789}

_DEFAULT_LOGGING = {
    "level": "INFO",
    "colored": True,
    "file_logging": True,
    "log_dir": "logs",
    "rotate_by_date": True,
}


def _section(name: str) -> dict:
    """取 config.yaml 里的一个配置段。段不存在、或被人手改成了非字典，都当成
    「没配」返回空字典，由调用方用默认值兜底 —— 一个手滑的配置不该让面板起不来。"""
    value = get_config().get(name)
    return value if isinstance(value, dict) else {}


def get_config() -> dict:
    """获取通用配置（config/config.yaml）"""
    path = CONFIG_DIR / "config.yaml"
    _ensure_file(path, _DEFAULT_CONFIG)
    return _load_yaml(path)


def get_server_config() -> dict:
    """获取网页监听配置（config.yaml 的 server 段）。

    返回形状仍是 {"server": {"host": ..., "port": ...}}，main.py 按这个形状取值；
    文件里没写这一段时退回默认值。
    """
    return {"server": {**_DEFAULT_SERVER, **_section("server")}}


def get_logging_config() -> dict:
    """获取日志配置（config.yaml 的 logging 段），形状仍是 {"logging": {...}}。"""
    return {"logging": {**_DEFAULT_LOGGING, **_section("logging")}}


# =====================================================================
# QQ 连接设置（config/qqbot.yaml）
# =====================================================================
# 单独一个文件，而不是塞进 config.yaml —— 因为面板上的「QQ 连接」卡片要能改它，
# 而 yaml.safe_dump 整体回写会把 config.yaml 里的注释和排版冲掉。
#
# 这里的做法是：注释作为固定头，值由 yaml 序列化。每行注释都是写死的，所以
# 面板上保存多少次都不会丢。

_QQ_FILE = "qqbot.yaml"

_QQ_HEADER = """# =====================================================================
# QQ 机器人连接设置
# =====================================================================
# 由面板「仪表盘 → QQ 连接」卡片读写。也可以直接改这个文件。
# 改完在面板上点「保存并重连」即可生效，不需要重启面板。
#
# 这是**系统层**的连接，不属于任何插件。插件通过下面的接口使用它：
#
#   事件回调里（跑在系统异步循环上）：
#       await core_api.qq.send_group_msg(gid, "你好")
#       @core_api.on("qq.group_message")
#       async def on_msg(ev): ...
#
#   Flask 请求线程 / 插件同步 init() 里：
#       core_api.qq_sync.send_group_msg(gid, "你好")
#
# 两者方法名一致 —— 千万别在事件回调里用 qq_sync，那会同步等待你自己正在跑的
# 那个循环，直接死锁（真用错了会抛错而不是卡住，但还是别用错）。
#
# 启动顺序：面板先完成启动并开始服务，**之后**才尝试连接。连接失败只影响 QQ
# 功能，面板和其余插件照常运行，后台按 reconnect_delay 自动重试。
# =====================================================================

"""

_QQ_DEFAULTS = {
    "enabled": False,
    "url": "ws://localhost:3002",
    "token": "",
    "reconnect_delay": 5,
    "heartbeat": None,
}


def _normalize_qq(raw: dict) -> dict:
    """
    洗一遍 QQ 设置，保证落盘和使用的都是合法值。

    非法输入一律退回默认值而不是抛异常：这份配置是面板上编辑的，宁可存成默认值
    让人一眼看出「我填的没生效」，也不要因为一个手滑的输入让面板起不来。
    """
    raw = raw if isinstance(raw, dict) else {}
    out = dict(_QQ_DEFAULTS)

    out["enabled"] = bool(raw.get("enabled", _QQ_DEFAULTS["enabled"]))

    url = str(raw.get("url") or "").strip()
    out["url"] = url or _QQ_DEFAULTS["url"]

    out["token"] = str(raw.get("token") or "")

    try:
        delay = float(raw.get("reconnect_delay", _QQ_DEFAULTS["reconnect_delay"]))
        delay = max(1.0, delay)
        # 整数就存成整数：配置文件里写 `5` 比 `5.0` 顺眼
        out["reconnect_delay"] = int(delay) if delay.is_integer() else delay
    except (TypeError, ValueError):
        out["reconnect_delay"] = _QQ_DEFAULTS["reconnect_delay"]

    hb = raw.get("heartbeat")
    if hb in (None, "", 0, "0"):
        out["heartbeat"] = None
    else:
        try:
            value = max(1.0, float(hb))
            out["heartbeat"] = int(value) if value.is_integer() else value
        except (TypeError, ValueError):
            out["heartbeat"] = None

    return out


def _dump_qq(data: dict) -> str:
    return yaml.safe_dump({"qqbot": data}, allow_unicode=True,
                          sort_keys=False, default_flow_style=False)


def get_qqbot_config() -> dict:
    """
    获取 QQ 连接设置。文件不存在会自动生成带注释的默认文件。

    缺失的字段一律用默认值补齐 —— 手写的配置文件少写几行也应该能跑。
    """
    path = CONFIG_DIR / _QQ_FILE
    _ensure_file(path, _QQ_HEADER + _dump_qq(_QQ_DEFAULTS))
    section = _load_yaml(path).get("qqbot")
    return _normalize_qq(section if isinstance(section, dict) else {})


def save_qqbot_config(data: dict) -> dict:
    """
    写回 `config/qqbot.yaml`（原子写，注释头保留）。

    返回**规范化之后真正落盘的内容** —— 调用方应该拿这个回显，而不是拿自己
    传进来的那份，否则界面上会显示一个其实没存进去的值。
    """
    clean = _normalize_qq(data)
    atomic_write_text(str(CONFIG_DIR / _QQ_FILE), _QQ_HEADER + _dump_qq(clean))
    return clean


# =====================================================================
# 侧边栏布局（config/layout.yaml）
# =====================================================================
# 和 qqbot.yaml 一样单独一个文件：面板上的「布局管理」要能改它，而整体回写
# config.yaml 会把里面的注释和排版冲掉。
#
# 只存**改过的东西**：
#   - 没出现在 order 里的页面，按插件注册顺序排在它所在分组的后面；
#   - 没出现在 hidden 里的页面，一律显示。
# 这样插件增删、换机器、重置配置都不会让布局错乱。

_LAYOUT_FILE = "layout.yaml"

_LAYOUT_HEADER = """# =====================================================================
# 侧边栏布局
# =====================================================================
# 由面板「布局管理」页读写。也可以直接改这个文件，改完刷新页面即可。
#
# 只记录你**动过**的东西，所以这个文件通常很短：
#
#   sidebar:
#     order:                 # 分组内顺序，按页面名（就是侧边栏链接的那个 page）
#       plugin: [qqbot_management, qq_lottery_page]
#     hidden:                 # 被隐藏的页面
#       - quiz_page
#
# 没写进 order 的页面按默认顺序排在后面；没写进 hidden 的页面都显示。
# 分组本身是固定的（主菜单 / MC 服务器 / 插件与功能），这里只能调组内顺序。
# 键既可以是分组 key，也可以是带子项的父页面名（如 settings），存的是它底下那串子页。
#
# version 由面板自己维护（当前 2）：默认顺序变过一次，老文件靠它一次性对齐，
# 对齐之后你在侧边栏里拖的顺序就一直是你的了。别手动改小它。
# =====================================================================

"""

# 布局版本：默认顺序改了就 +1，并在下面 _LAYOUT_ORDER_V2 那份表里补一条。
# v2（3.13.14）：主菜单与 MC 分组的默认顺序按用户要求重排。
_LAYOUT_VERSION = 2

_LAYOUT_DEFAULTS = {
    "version": _LAYOUT_VERSION,
    "order": {},
    "hidden": [],
}

# 各版本要落成的默认顺序。只影响**已经存过**的键 —— 没存过的键本来就走注册
# 顺序，注册顺序已经是新的，重排只会画蛇添足。列表里没出现的页面（插件页之类）
# 原样追加在后面，不会被这次对齐弄丢。
_LAYOUT_ORDER_V2 = {
    "main": ["dashboard", "admin_users", "settings_system", "plugins", "settings_logs"],
    "mc": ["mc_home", "mc_page_stats", "mc_page_data", "mc_page_cmd", "mc_page_ext"],
    "mc_page_ext": ["mc_page_ext_feedback", "mc_page_ext_template",
                    "mc_page_ext_sync", "mc_page_ext_rename"],
}

# 已经从面板上删掉的页面：布局文件里留着它们只会让新页排到后面去。
_DEAD_PAGES = {"settings_layout"}


# 一次性改名兼容：3.4.1 把「外观」改成了「系统设置」（页面名
# settings_theme → settings_system）。存过布局的人，配置文件里还写着旧名 ——
# 这里顺手翻译过来，免得新页名被当成「没排过序的」、被稳定排序甩到子项末尾，
# 等于偷偷改了人家排好的顺序。下次保存布局时落盘的就是新名字，自己就修好了。
_PAGE_RENAMES = {"settings_theme": "settings_system"}


def _normalize_layout(raw) -> dict:
    """洗一遍布局配置。非法输入一律丢掉而不是抛异常 —— 这份文件是面板上编辑的，
    宁可少存几个页面，也不要因为一个手滑的输入让侧边栏整个渲染不出来。"""
    raw = raw if isinstance(raw, dict) else {}

    order = raw.get("order")
    order = order if isinstance(order, dict) else {}
    clean_order = {}
    for group_key, pages in order.items():
        if not isinstance(pages, (list, tuple)):
            continue
        picked = []
        for page in pages:
            page = str(page or "").strip()
            page = _PAGE_RENAMES.get(page, page)
            if page and page not in picked:
                picked.append(page)
        if picked:
            clean_order[str(group_key)] = picked

    hidden = raw.get("hidden") or []
    if not isinstance(hidden, (list, tuple, set)):
        hidden = [hidden]
    clean_hidden = []
    for page in hidden:
        page = str(page or "").strip()
        page = _PAGE_RENAMES.get(page, page)
        if page and page not in clean_hidden:
            clean_hidden.append(page)

    # 死页面从两个列表里一起清掉，否则它会占着位置把现役页顶到后面
    for pages in clean_order.values():
        pages[:] = [p for p in pages if p not in _DEAD_PAGES]
    clean_order = {k: v for k, v in clean_order.items() if v}
    clean_hidden = [p for p in clean_hidden if p not in _DEAD_PAGES]

    try:
        version = int(raw.get("version") or 0)
    except (TypeError, ValueError):
        version = 0

    return {"version": version, "order": clean_order, "hidden": clean_hidden}


def _reorder(pages, default) -> list:
    """按 default 重排；不在 default 里的（插件页等）保持原相对顺序追加在后面。"""
    kept = [p for p in default if p in pages]
    rest = [p for p in pages if p not in default]
    return kept + rest


def _migrate_layout(clean: dict) -> dict:
    """把低于当前版本的布局对齐到新默认顺序。返回的是新字典，调用方负责落盘。

    只在**存过**的键上重排：没存过的键本来就走注册顺序，注册顺序已经是新的。
    """
    if int(clean.get("version") or 0) >= _LAYOUT_VERSION:
        return clean
    order = dict(clean.get("order") or {})
    for key, pages in _LAYOUT_ORDER_V2.items():
        if key in order:
            order[key] = _reorder(order[key], pages)
    clean = dict(clean)
    clean["order"] = order
    clean["version"] = _LAYOUT_VERSION
    return clean


def _dump_layout(data: dict) -> str:
    return yaml.safe_dump({"sidebar": data}, allow_unicode=True,
                          sort_keys=False, default_flow_style=False)


def get_layout_config() -> dict:
    """读取侧边栏布局。文件不存在会自动生成带注释的默认文件。

    默认顺序改版（见 _LAYOUT_VERSION）后第一次读会顺手对齐并写回，所以老机器
    不用手动改 layout.yaml，也不用跑迁移脚本。
    """
    path = CONFIG_DIR / _LAYOUT_FILE
    _ensure_file(path, _LAYOUT_HEADER + _dump_layout(_LAYOUT_DEFAULTS))
    section = _load_yaml(path).get("sidebar")
    clean = _normalize_layout(section if isinstance(section, dict) else {})
    if int(clean.get("version") or 0) < _LAYOUT_VERSION:
        clean = _migrate_layout(clean)
        try:
            save_layout_config(clean)
        except Exception:
            # 写盘失败不影响这次渲染：返回的已经是排好序的那份
            pass
    return clean


def save_layout_config(data: dict) -> dict:
    """写回 `config/layout.yaml`，返回真正落盘的内容。

    调用方没带 version 时补成当前版本 —— 否则每次保存都会把它清零，
    下次读又触发一遍默认顺序对齐，用户拖的顺序就白拖了。
    """
    data = dict(data or {})
    if not data.get("version"):
        data["version"] = _LAYOUT_VERSION
    clean = _normalize_layout(data)
    atomic_write_text(str(CONFIG_DIR / _LAYOUT_FILE),
                      _LAYOUT_HEADER + _dump_layout(clean))
    return clean


# =====================================================================
# 面板全局设置（config/panel.yaml）
# =====================================================================
# 和 layout.yaml 分开：那一个只装侧边栏布局，以后面板上的零碎开关都往这里放，
# 免得两个东西抢同一个文件、互相把对方的内容冲掉。
#
# 目前四项：
#   dashboard_refresh_seconds —— 仪表盘 CPU/内存/网速的自动刷新间隔。
#                                1~60 秒；0 表示不自动刷新。「布局管理」页改。
#   dashboard_net_interface   —— 仪表盘的网速曲线看哪块网卡。空字符串 = 自动
#                                （挑在线的里头流量最大的那块）。「系统设置」页改。
#   dashboard_charts          —— 三条曲线的顺序 / 开关 / 颜色。「系统设置」页改。
#   dashboard_disks_hidden    —— 磁盘那几行里**不显示**的盘。「系统设置」页改。
# 存在服务端而不是浏览器本地：这几个设置页只有管理员能进，改一次所有人都一样。

_PANEL_FILE = "panel.yaml"

_PANEL_HEADER = """# =====================================================================
# 面板全局设置
# =====================================================================
# 由面板「布局管理 / 系统设置」页读写，也可以直接改这个文件，
# 改完刷新页面即可。
#
#   dashboard_refresh_seconds: 仪表盘 CPU / 内存 / 网速的自动刷新间隔，单位秒。
#                              1~60；填 0 = 关闭自动刷新（只进页面时取一次）。
#                              超出范围会按边界收拢，非数字则回落到默认值 1。
#
#   dashboard_net_interface:   仪表盘网速曲线显示哪块网卡，写网卡名（如 eth0）。
#                              留空 = 自动，挑在线的网卡里流量最大的那块。
#                              填了一个不存在的网卡名不会出错，会自动退回「自动」。
#
#   dashboard_charts:          仪表盘「系统资源」里那三条曲线。列表顺序就是显示
#                              顺序；三条缺哪条会自动补到末尾，认不出的键丢掉。
#                                 key     cpu / mem / net
#                                 enabled 关掉就整条不显示（连数值那一行一起）
#                                 color   曲线颜色，写 #RRGGBB 或 #RGB，
#                                        留空 = 用面板内置的那套配色
#
#   dashboard_disks_hidden:    磁盘那几行里**不显示**的盘，写挂载点 / 盘符
#                              （Windows 上如 "D:\\"，Linux 上如 "/mnt/data"）。
#                              留空 = 全都显示。存的是「藏起来哪些」而不是
#                              「显示哪些」—— 这样新插上的 U 盘默认就会自己
#                              冒出来，不用先来设置页勾一下。
#
#   renderer:                  图片渲染（把 HTML 截成 PNG）的设置。全插件共用，
#                              mc_console 的图片模板、命令回图都走它。
#                              引擎固定是 playwright（只有一个后端，没得选），
#                              装没装由服务自己探测，所以这里没有 engine 项。
#                              浏览器由面板自己下载（系统设置 →「下载浏览器核心」），
#                              探测顺序见 core/render.py 的 find_browser()。
#                                 concurrency   同时渲染几张。无头浏览器吃内存，
#                                               1~8，默认 2
#                                 timeout_ms    单张图的超时，1000~120000
#                                 device_scale  像素倍率，1~4。2 = 二倍图，
#                                               在 QQ 里更清晰
#                                 headless      是否无头运行（服务器上必须是）
#                                 browser_preference  浏览器偏好：auto（默认，
#                                               系统 → 面板内核 → PATH）/ system
#                                               （系统优先）/ panel（面板内核优先）。
#                                               某个启动失败会按排序自动试下一个。
#                                 browser_path  手动指定可执行文件，优先级最高；
#                                               留空自动探测
# =====================================================================

"""

# 三条曲线的出厂顺序与开关。颜色留空是有意的：留空就用 windmoon.css 里的
# --chart-* ，以后调内置配色不用去动用户已经存下来的配置文件。
_PANEL_CHART_KEYS = ("cpu", "mem", "net")

_PANEL_DEFAULTS = {
    "dashboard_refresh_seconds": 1,
    "dashboard_net_interface": "",
    "dashboard_charts": [{"key": k, "enabled": True, "color": ""}
                         for k in _PANEL_CHART_KEYS],
    "dashboard_disks_hidden": [],
    "renderer": {
        "concurrency": 2,
        "timeout_ms": 20000,
        "device_scale": 2,
        "headless": True,
        "browser_preference": "auto",
        "browser_path": "",
    },
}

# 刷新间隔的上限。1 秒已经够密了，再快就是对着 psutil 空转。
_PANEL_REFRESH_MAX = 60

# 网卡名长度上限。纯粹防手滑 —— 正常网卡名不会超过这个数，真写进来一串垃圾
# 也只是让仪表盘退回自动模式，不会把页面搞崩。
_PANEL_IFACE_MAX = 64

# 藏起来的盘最多记这么多条。也是防手滑：正常机器不会超过这个数，
# 而且真被截掉了也只是多显示几块盘，不会丢功能。
_PANEL_DISKS_MAX = 32

# #RRGGBB 或 #RGB，井号可以省。
_COLOR_RE = re.compile(r"^#?(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def _norm_color(value) -> str:
    """把用户填的颜色洗成 `#rrggbb`。认不出来就返回空字符串（= 用内置颜色），
    不抛异常 —— 这个值可能是从配置文件里手改出来的。"""
    text = str(value or "").strip()
    if not _COLOR_RE.match(text):
        return ""
    text = text.lstrip("#").lower()
    if len(text) == 3:                      # #f00 → #ff0000
        text = "".join(c * 2 for c in text)
    return "#" + text


def as_bool(value, default=True) -> bool:
    """YAML 里 `enabled: false` 是布尔，但手改文件时也可能写成 "false" / "0"。
    空的（`enabled:` 或 `enabled: ""`）当成「没说」，用默认值。

    公开给框架层复用（main.py / api 层解析请求里的布尔参数也用它），
    别处不要再手写 `str(x).lower() not in ('false', '0', ...)` 这一套。"""
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if not text:
        return default
    return text not in ("false", "0", "no", "off")


def _normalize_charts(raw) -> list:
    """洗一遍曲线配置。返回的永远是「三条、顺序合法」的列表：
    认不出的 key 丢掉、重复的只留第一次出现的、缺的按默认顺序补到末尾。"""
    items = raw if isinstance(raw, list) else ([] if raw is None else [raw])
    out, seen = [], set()
    for item in items:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "").strip().lower()
        if key not in _PANEL_CHART_KEYS or key in seen:
            continue
        seen.add(key)
        out.append({"key": key,
                    "enabled": as_bool(item.get("enabled"), True),
                    "color": _norm_color(item.get("color"))})
    for key in _PANEL_CHART_KEYS:
        if key not in seen:
            out.append({"key": key, "enabled": True, "color": ""})
    return out


def _normalize_disks_hidden(raw) -> list:
    """洗一遍「藏起来的盘」。名字不跟当前磁盘清单比对 —— 盘是能热插拔的，
    存着一个此刻不在的盘名是正常情况（那块盘插回来时它还是藏着的）。"""
    items = raw if isinstance(raw, list) else ([] if raw is None else [raw])
    out, seen = [], set()
    for item in items:
        name = str(item or "").strip()[:64]
        if not name or name in seen:
            continue
        seen.add(name)
        out.append(name)
    return out[:_PANEL_DISKS_MAX]


def _norm_int(value, default, low, high):
    """把值收拢成 [low, high] 里的整数，收不动就用默认值。

    和别处的清洗一个路子：**不抛异常**。这文件是页面上编辑的，也可能是手改的，
    一个手滑的数字不该让整个面板配置读不出来。
    """
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _normalize_renderer(raw) -> dict:
    """洗一遍渲染设置。

    后端只有 playwright 一个，所以没有 engine 项（装没装由服务自己探测）。
    返回值是按已知键重建的新字典，不认识的键留不下来。
    """
    raw = raw if isinstance(raw, dict) else {}
    default = _PANEL_DEFAULTS["renderer"]
    pref = str(raw.get("browser_preference") or "").strip().lower()

    return {
        "concurrency": _norm_int(raw.get("concurrency"), default["concurrency"], 1, 8),
        "timeout_ms": _norm_int(raw.get("timeout_ms"), default["timeout_ms"],
                                1000, 120000),
        "device_scale": _norm_int(raw.get("device_scale"), default["device_scale"], 1, 4),
        "headless": as_bool(raw.get("headless"), default["headless"]),
        # 浏览器偏好：只认这三档，手改配置写错就收拢回 auto（和别的键一个口径）
        "browser_preference": pref if pref in ("auto", "system", "panel") else "auto",
        # 手动路径不校验是否存在（浏览器可能暂时没插上/U 盘没挂载），只做长度
        # 收拢；指向不存在的文件时渲染层会按偏好顺序回退，不会因此报错。
        "browser_path": str(raw.get("browser_path") or "").strip()[:512],
    }


def _normalize_panel(raw) -> dict:
    """洗一遍面板配置。和布局配置一个原则：非法输入一律收拢，不抛异常 ——
    这文件是面板上编辑的，不能因为一个手滑的输入让仪表盘整个起不来。"""
    raw = raw if isinstance(raw, dict) else {}
    default = _PANEL_DEFAULTS["dashboard_refresh_seconds"]

    value = raw.get("dashboard_refresh_seconds", default)
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        seconds = default
    seconds = max(0, min(_PANEL_REFRESH_MAX, seconds))

    # 网卡名不做白名单校验：网卡是能热插拔的，存下来的名字对不上时
    # main.py 的 _pick_interface() 会自动退回「自动」。
    iface = raw.get("dashboard_net_interface", _PANEL_DEFAULTS["dashboard_net_interface"])
    iface = str(iface or "").strip()[:_PANEL_IFACE_MAX]

    return {
        "dashboard_refresh_seconds": seconds,
        "dashboard_net_interface": iface,
        "dashboard_charts": _normalize_charts(raw.get("dashboard_charts")),
        "dashboard_disks_hidden": _normalize_disks_hidden(raw.get("dashboard_disks_hidden")),
        "renderer": _normalize_renderer(raw.get("renderer")),
    }


def get_renderer_config() -> dict:
    """单独取渲染设置 —— core/render.py 每次渲染都要读一遍，走这个函数比
    `get_panel_config()['renderer']` 少一次字典翻找，意图也更清楚。"""
    cfg = get_panel_config()
    item = cfg.get("renderer")
    return item if isinstance(item, dict) else _normalize_renderer({})


def default_panel_settings() -> dict:
    """出厂设置（已经洗过一遍）。「系统设置」页的「恢复默认」拿它去填表单 /
    提交，省得前端再抄一份默认顺序和默认开关。"""
    return _normalize_panel({})


def _dump_panel(data: dict) -> str:
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False,
                          default_flow_style=False)


def get_panel_config() -> dict:
    """读取面板全局设置。文件不存在会自动生成带注释的默认文件。"""
    path = CONFIG_DIR / _PANEL_FILE
    _ensure_file(path, _PANEL_HEADER + _dump_panel(_PANEL_DEFAULTS))
    return _normalize_panel(_load_yaml(path))


def save_panel_config(data: dict) -> dict:
    """写回 `config/panel.yaml`，返回真正落盘的内容。"""
    clean = _normalize_panel(data)
    atomic_write_text(str(CONFIG_DIR / _PANEL_FILE), _PANEL_HEADER + _dump_panel(clean))
    return clean


# ==== 面板自动更新设置（config/panel_update.yaml）=============================
#
# 单独一个文件，不塞进 panel.yaml：panel.yaml 的 _normalize_panel() 只保留固定
# 几个键（见上面），把面板更新设置放进去会被归一化丢掉。
#
# 更新源只有 Gitee / GitHub 两个公开仓库 —— source 与「是否接收测试版」
# 一起落盘、由 config 接口即时读写。隐私红线：不接受任何自建地址，非法值
# 一律收拢到默认 'gitee'。
_PANEL_UPDATE_FILE = "panel_update.yaml"
_PANEL_UPDATE_SOURCES = ("gitee", "github")
_PANEL_UPDATE_DEFAULT_SOURCE = "gitee"
_PANEL_UPDATE_DEFAULTS = {"source": _PANEL_UPDATE_DEFAULT_SOURCE, "include_dev": False}


def _normalize_panel_update(raw) -> dict:
    """洗一遍自动更新设置。非法输入一律收拢到默认值，不抛异常。

    source 只接受 'gitee' / 'github'（大小写/空白不敏感），其它值（尤其是
    自建地址）一律收拢为默认 'gitee'；include_dev 照旧做布尔归一。
    """
    raw = raw if isinstance(raw, dict) else {}
    source = str(raw.get("source", _PANEL_UPDATE_DEFAULT_SOURCE)).strip().lower()
    if source not in _PANEL_UPDATE_SOURCES:
        source = _PANEL_UPDATE_DEFAULT_SOURCE
    include_dev = raw.get("include_dev", False)
    if isinstance(include_dev, str):
        include_dev = include_dev.strip().lower() in ("1", "true", "yes", "on")
    else:
        include_dev = bool(include_dev)
    return {"source": source, "include_dev": include_dev}


def get_panel_update_config() -> dict:
    """读自动更新设置。文件不存在返回默认值（不在这里自动创建空文件）。"""
    return _normalize_panel_update(_load_yaml(CONFIG_DIR / _PANEL_UPDATE_FILE))


def save_panel_update_config(data: dict) -> dict:
    """原子写回 `config/panel_update.yaml`，返回真正落盘的内容。"""
    clean = _normalize_panel_update(data)
    text = yaml.safe_dump(clean, allow_unicode=True, sort_keys=False,
                          default_flow_style=False)
    atomic_write_text(str(CONFIG_DIR / _PANEL_UPDATE_FILE), text)
    return clean
