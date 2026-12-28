"""
mc_console 的共享上下文
========================

这个核心功能分两层干活，两层的生命周期完全不同：

    路由层（routes/）      Flask 请求线程，同步，一次请求一个上下文
    事件运行时（runtime.py）  系统 asyncio 循环，异步，长期挂着

但它们要碰的东西是同一批：面板的事件总线、异步运行时、QQ 接口、渲染服务、
日志、当前的双向桥、服务器清单。所以集中在这里，由 `service.init()` 调一次
`bind()`。

**`bridge()` / `qq()` 都是每次现取**，不做模块级缓存 —— 桥在停服时会被置空、
重启时还是同一个对象，缓存一份引用迟早会指向已经关掉的实例。

跨线程的规矩（这是本文件存在的主要理由）：

  - 面板的异步循环只有一个。**任何同步阻塞的东西都不能直接调**，否则会卡住
    整个面板。所以在异步上下文里读库要 `await acfg(...)` / `await
    ablocking(...)`，在 Flask 线程里才可以直接 `call(...)`。
  - 发消息有两条路：异步侧 `await asend_group(...)`，同步侧 `send_group(...)`。
    两者不能混用 —— 拿同步门面在循环线程里调等于自己等自己，必然死锁。
"""

import asyncio
import os
import re
import time
from typing import Optional

from . import db
from . import store
from . import settings
from . import protocol as P

_runtime = None
_bus = None
_qq = None
_qq_sync = None
_render = None
_log = None

_dirs = {"package": "", "data": ""}
_panel = {"root": "", "port": 56789, "version": ""}

#: CQ 码。@机器人 之后跟的关键词要能匹配上，取纯文本时得把它剥掉。
_CQ_RE = re.compile(r"\[CQ:[^\]]+\]")


def plain_text(raw: str) -> str:
    """去掉 CQ 码只留纯文本。命令/绑定/模板关键词的匹配入口都用这一份。"""
    return _CQ_RE.sub("", str(raw or "")).strip()


def cq_escape(text) -> str:
    """按 OneBot v11 规则转义动态文本里的 CQ 码起始字符，防止玩家伪造 CQ 段。

    **只用于「来自 MC 或用户输入的动态文本」**（聊天正文、玩家名、工单内容、
    群名片回显等），在拼进 OneBot 消息之前对动态部分单独调用。绝不能对管理员
    配好的模板整段调用 —— 模板里可能有 `[CQ:image,...]`、`#at` 展开出的
    `[CQ:at,qq=...]` 这类**有意**的 CQ 段，整段转义会把功能转坏。
    """
    return (str(text or "")
            .replace("&", "&amp;")
            .replace("[", "&#91;")
            .replace("]", "&#93;"))


def bind(runtime, bus, qq, qq_sync, render, log) -> None:
    """由 `service.init()` 调用，注入面板的底层服务。

    这里拿的是 EventBus / AsyncRuntime / QQAPI / QQSyncAPI / RenderService
    这些核心对象，不是给插件用的 CoreAPI 门面 —— mc_console 是面板的一部分，
    不经过插件框架。
    """
    global _runtime, _bus, _qq, _qq_sync, _render, _log
    _runtime = runtime
    _bus = bus
    _qq = qq
    _qq_sync = qq_sync
    _render = render
    _log = log


def bind_dirs(package_dir: str, data_dir: str) -> None:
    """记下代码目录与数据目录（绝对路径）。

    `data_dir` 是 `<面板根>/data/mc`，模板包、出图产物、数据库都在那里；
    `package_dir` 只用来读随仓库发布的内置模板种子，运行期写入一律不走它。
    """
    _dirs["package"] = os.path.abspath(package_dir) if package_dir else ""
    _dirs["data"] = os.path.abspath(data_dir) if data_dir else ""


def bind_panel(root: str, port: int, version: str) -> None:
    """记下面板根目录、监听端口与版本号，渲染和接口要用。"""
    _panel["root"] = os.path.abspath(root) if root else ""
    try:
        _panel["port"] = int(port or 56789)
    except (TypeError, ValueError):
        _panel["port"] = 56789
    _panel["version"] = str(version or "")


def bridge():
    """当前的双向桥服务端；没启用或已停止时是 None。"""
    from . import service
    return service.bridge_server()


def servers() -> list:
    return list(store.list_servers())


def server_options() -> list:
    """给下拉框用的精简服务器列表。"""
    return [{"id": s.get("id"), "name": s.get("name"),
             "enabled": bool(s.get("enabled", True))} for s in store.list_servers()]


def server_name(sid) -> str:
    s = store.get_server(str(sid or ""))
    return (s or {}).get("name") or ""


def server_label(sid) -> str:
    """取服务器名，取不到就把 id 原样返回 —— 群消息里出现一个空白比出现 id 更糟。"""
    return server_name(sid) or str(sid or "未知服务器")


def group_label(gid, group=None) -> str:
    """日志里标一个群：「群号(群名)」。群名未知就只给群号，不留一个空括号。

    同步函数，只负责拼字符串。要查库就用 `agroup_enabled()` —— 它顺手把群
    记录带回来，别在日志路径上为一个名字再查一遍。
    """
    gid = str(gid or "")
    name = str((group or {}).get("name") or "").strip()
    return f"{gid}({name})" if name else gid


# 群名补全：库里那份群名只在「群组管理 → 从 QQ 刷新」时更新，没刷过的机器
# 日志里就只剩一串数字 —— 那样「群号(群名)」这个格式等于没有。查不到名字时
# 顺手拉一次群列表补进库：后台跑、60 秒最多一次、失败静默，绝不拖慢这条消息。
_GROUP_SYNC_AT = 0.0
_GROUP_SYNC_TASK = None


async def _sync_group_names() -> None:
    api = qq()
    if api is None:
        return
    try:
        groups = await api.get_group_list(timeout=8.0)
    except Exception as e:
        debug(f"补群名失败（拉群列表）: {type(e).__name__}: {e}")
        return
    for g in groups or []:
        if not isinstance(g, dict):
            continue
        gid = g.get("group_id")
        name = str(g.get("group_name") or "").strip()
        if gid is None or not name:
            continue
        try:
            # 和「从 QQ 刷新」同一个写入口：只更新名字/人数，不动 enabled/welcome
            await ablocking(db.upsert_group, gid, name=name,
                            member_count=int(g.get("member_count") or 0),
                            max_member_count=int(g.get("max_member_count") or 0))
        except Exception:
            continue


def _schedule_group_name_sync() -> None:
    global _GROUP_SYNC_AT, _GROUP_SYNC_TASK
    now = time.monotonic()
    if now - _GROUP_SYNC_AT < 60:
        return
    if _GROUP_SYNC_TASK is not None and not _GROUP_SYNC_TASK.done():
        return
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return                      # 没有事件循环（同步调用），这次不补
    _GROUP_SYNC_AT = now
    _GROUP_SYNC_TASK = asyncio.ensure_future(_sync_group_names())


async def agroup_enabled(gid) -> tuple:
    """这个群在「群组管理」里开了没有？返回 `(group, enabled)`。

    `enabled` 就是群组管理每行那个按钮写的 `group_info.enabled`，语义是
    「管理员明确允许面板在这个群工作」。所以它是**白名单**：

      - 新同步进来的群 `enabled=0`，不点启用就不干活；
      - 机器人所在、但从没同步进列表的群（`get_group` 返回 None）同样算没开。

    查库失败按没开处理（fail closed）：宁可管理员发现「群里没反应」去看日志，
    也不要在库挂掉的时候让所有群一起恢复成群发。
    """
    try:
        group = await ablocking(db.get_group, gid)
    except Exception as e:
        debug(f"读群设置失败，按未启用处理: {type(e).__name__}: {e}")
        return None, False
    if not str((group or {}).get("name") or "").strip():
        _schedule_group_name_sync()     # 日志里要「群号(群名)」，名字缺了顺手补
    return group, bool((group or {}).get("enabled"))


def qq():
    """异步 QQAPI（在事件回调里 await 它）。"""
    return _qq


def qq_sync():
    """同步门面（只在 Flask 线程 / 同步代码里用）。"""
    return _qq_sync


def qq_available() -> bool:
    return bool(_qq_sync and _qq_sync.is_connected())


# ======================================================================
# 日志
# ======================================================================

def info(msg: str) -> None:
    if _log:
        _log.info(msg)


def debug(msg: str) -> None:
    """过程明细（名片改了谁、跳过了谁这类）。控制台默认不显示，
    日志级别调成 DEBUG 时才出来 —— 排查问题时用。"""
    if _log:
        _log.debug(msg)


def warn(msg: str) -> None:
    if _log:
        _log.warning(msg)


def error(msg: str) -> None:
    if _log:
        _log.error(msg)


# ======================================================================
# 跨线程调用
# ======================================================================

def call(coro, timeout: float = 10.0, what: str = "异步调用"):
    """在 Flask 线程里同步等一个协程。运行时不在时抛 RuntimeError，由调用方接。"""
    if _runtime is None:
        raise RuntimeError("mc_console 尚未初始化")
    return _runtime.call(coro, timeout=timeout, what=what)


async def ablocking(fn, *args, pool: str = "io", **kwargs):
    """异步上下文里跑一个同步阻塞函数（读库、渲染、写文件）。

    `pool="render"` 走独立的渲染线程池：无头浏览器渲染会独占线程数秒，
    和数据库读写共用 `io` 池会把 QQ 消息/心跳的短 IO 请求一起堵住。
    """
    if _runtime is None:
        raise RuntimeError("mc_console 尚未初始化")
    return await _runtime.run_blocking(fn, *args, pool=pool, **kwargs)


async def acfg(key: str):
    """异步上下文里读一份配置（settings.get 会开 SQLite 连接，属于阻塞操作）。"""
    return await ablocking(settings.get, key)


async def aemit(name: str, **data):
    """异步上下文里广播一个事件。"""
    if _bus is None:
        return None
    return await _bus.emit(name, **data)


# ======================================================================
# 发消息
# ======================================================================

async def asend_group(gid, message: str) -> bool:
    """异步侧发群消息。发失败只记日志，不往外抛 —— 调用方多半在事件回调里，
    抛出去只会让事件总线打一条「监听器出错」，然后什么都没发成。"""
    api = qq()
    if api is None:
        warn(f"发群消息失败（QQ 未就绪）: {message[:40]}")
        return False
    try:
        await api.send_group_msg(int(gid), message)
        return True
    except Exception as e:
        warn(f"发群消息到 {gid} 失败: {type(e).__name__}: {e}")
        return False


async def asend_private(uid, message: str) -> bool:
    api = qq()
    if api is None:
        return False
    try:
        await api.send_private_msg(int(uid), message)
        return True
    except Exception as e:
        warn(f"发私聊给 {uid} 失败: {type(e).__name__}: {e}")
        return False


def send_group(gid, message: str):
    """同步侧发群消息（Flask 线程）。返回 (ok, error)。"""
    api = qq_sync()
    if api is None:
        return False, "QQ 接口不可用"
    try:
        api.send_group_msg(int(gid), message)
        return True, ""
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


# ======================================================================
# 服务器 / 玩家
# ======================================================================

def live_server_ids() -> list:
    """双向桥此刻在线的服务器 id。在线判定、界面徽标都用它。"""
    b = bridge()
    return [s["server_id"] for s in b.sessions()] if b else []


def online_players(server_id: str) -> Optional[list]:
    """问服务器要实时在线玩家名单。不在线/超时返回 None。"""
    b = bridge()
    if b is None or not b.is_online(server_id):
        return None
    try:
        return call(b.player_list(server_id), timeout=12, what="在线玩家")
    except Exception as e:
        warn(f"查在线玩家失败: {type(e).__name__}: {e}")
        return None


async def ato_server(server_id: str, frame: dict) -> bool:
    """异步侧往一台服务器发一帧（单向通知）。不在线返回 False。"""
    b = bridge()
    if b is None or not b.is_online(server_id):
        return False
    return bool(b.send(server_id, frame))


# ======================================================================
# 群聊身份（管理员判定 / 绑定玩家）
# ======================================================================
# 「自定义命令」与「关键词触发出图」共用的一套：谁发的消息、是不是管理员、
# 他绑了哪些玩家。收在这里只为让两处别再各抄一份、语义走样。

#: 消息后面的账号序号（`签到 2` / `我的资历 2`）：只认开头的整数，后面必须
#: 跟空格或直接结束 —— 免得把 `2abc` 这种普通参数当成账号 2。
ACCOUNT_ARG_RE = re.compile(r"^(\d+)(?:\s+(.*))?$", re.S)


async def is_panel_admin(uid: str) -> bool:
    """群里这个人（QQ 号）是不是面板管理员。

    面板的账号体系里管理员是**面板用户名**，跟 QQ 号没有天然对应，所以只能靠
    `command_admin_map` 这份白名单。推不出来就当普通群成员 —— 宁可让管理员
    在群里没有特权（他可以在面板上操作），也不能误放行。
    """
    if not uid:
        return False
    mapping = await acfg("command_admin_map")
    qqs = (mapping or {}).get("qq") or []
    return str(uid) in [str(q) for q in qqs]


async def players_of(uid: str) -> list:
    """这个 QQ 号绑定的玩家，按绑定先后排（最早的账号是 1 号）。

    数据库查询本身没有 ORDER BY，这里按 created_at 再按 id 兜底：EasyBot 的
    「账号序号」就是绑定顺序，不能按游戏名排 —— 改个名就会把 1/2 号对调。
    **这个顺序不能变**：「自定义命令」的多账号和模板出图的账号选择都靠它
    对齐「第 N 个账号」的语义。
    """
    social = await ablocking(db.find_social_account, "qq", uid)
    if not social:
        return []
    rows = await ablocking(db.find_players_of_social, "qq", str(social["uuid"])) or []
    return sorted(rows, key=lambda p: (int(p.get("created_at") or 0),
                                      int(p.get("id") or 0)))


async def arequest(server_id: str, frame: dict, timeout: float = 15.0) -> Optional[dict]:
    """异步侧请求一台服务器并等回帧。"""
    b = bridge()
    if b is None or not b.is_online(server_id):
        return None
    try:
        return await b.request(server_id, frame, timeout=timeout)
    except Exception as e:
        warn(f"向 {server_label(server_id)} 请求失败: {type(e).__name__}: {e}")
        return None


# ======================================================================
# PAPI 变量解析
# ======================================================================

def papi_text(server_id: str, text: str, player_name: str = "") -> Optional[str]:
    """**Flask 线程**里问服务器解析一段 PAPI 文本。服务器不在线/超时返回 None。

    给模板的 `/template/api/placeholder` 用 —— 那条跑在请求线程里，所以是同步的。
    """
    b = bridge()
    if b is None or not b.is_online(server_id):
        return None
    try:
        # `P.papi_query` 造的是协议帧，`b.request` 才是「发出去并等回帧」。
        # 别在这里直接拼帧字段 —— 协议只有 protocol.py 说了算。
        resp = call(b.request(server_id, P.papi_query(text, player_name=player_name),
                              timeout=15),
                    timeout=20, what="PAPI 查询")
    except Exception as e:
        warn(f"解析 PAPI 失败（{server_label(server_id)}）: {type(e).__name__}: {e}")
        return None
    if not resp or resp.get("success") is False:
        return None
    return P.frame_text(resp, ("text", "result"))


# ======================================================================
# 图片渲染（用面板系统级的渲染服务）
# ======================================================================

def render_service():
    """面板的图片渲染服务（`core/render.py` 的 RenderService）。

    没挂上（面板没起来 / 渲染服务没注入）返回 None —— 调用方据此明确报错，
    而不是返回一张空图：那样区分不出「没配渲染器」和「这张图渲染失败」。
    """
    return _render


# ======================================================================
# 路径与面板信息
# ======================================================================

def data_dir() -> str:
    """本模块的运行时数据目录（`<面板根>/data/mc/`，绝对路径）。"""
    return _dirs["data"]


def templates_dir() -> str:
    """图片模板包目录：`<面板根>/data/mc/templates/`。"""
    directory = data_dir()
    return os.path.join(directory, "templates") if directory else ""


def panel_root() -> str:
    return _panel["root"]


def panel_version() -> str:
    return _panel["version"]


def panel_base_url() -> str:
    """面板自己的访问地址，给无头浏览器用。

    模板包必须按真实 URL 加载（相对资源、ES module、回头请求 `/template/api/`
    都要一个真正的 origin），所以这里拼 `http://127.0.0.1:<port>`：

    - **用 127.0.0.1 而不是配置里的 host**：host 通常是 0.0.0.0（监听所有网卡），
      那不是能访问的地址；而且渲染在本机跑，走回环最稳、不经过防火墙。
    - 端口由 `service.init()` 从面板配置里传进来，不再靠目录层级反推。
    """
    return f"http://127.0.0.1:{_panel['port']}"
