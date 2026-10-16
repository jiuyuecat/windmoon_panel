"""
插件内部的共享上下文
====================

这个插件分两层干活，两层的生命周期完全不同：

    路由层（routes/）   Flask 请求线程，同步，一次请求一个上下文
    事件运行时（handlers/）  系统 asyncio 循环，异步，长期挂着

但它们要碰的东西是同一批：面板 CoreAPI、日志、当前的双向桥、服务器清单、QQ 连接。
所以集中在这里，由 `main.init()` 调一次 `bind()`。

**两个 `bridge()` / `qq()` 都是每次现取**，不做模块级缓存 —— 桥在 unload 时会被
置空、重启时还是同一个对象，缓存一份引用迟早会指向已经关掉的实例。

跨线程的规矩（这是本文件存在的主要理由）：

  - 面板的异步循环只有一个，所有插件共用。**任何同步阻塞的东西都不能直接调**，
    否则会卡住全体插件。所以在异步上下文里读库要 `await acfg(...)` / `await
    ablocking(...)`，在 Flask 线程里才可以直接 `call(...)`。
  - 发消息有两条路：异步侧 `await asend_group(...)`，同步侧 `send_group(...)`。
    两者不能混用 —— 拿同步门面在循环线程里调等于自己等自己，必然死锁。
"""

import os
from typing import Optional

from .. import store
from . import settings
from . import protocol as P

_core = None
_log = None
_dirs = {"plugin": "", "data": ""}


def bind(core_api, log) -> None:
    global _core, _log
    _core = core_api
    _log = log


def bind_dirs(plugin_dir: str, data_dir: str) -> None:
    """记下本插件自己的目录与数据目录（**在 `init()` 里调一次**）。

    面板的 `core_api.plugin_dir()` / `plugin_data_dir()` 依赖一个「当前正在加载
    哪个插件」的线程局部变量，**只有 `init()` 里能拿到** —— 请求线程和异步循环
    里再调会直接抛 RuntimeError。而模板包目录、渲染产物目录这些偏偏是运行期才
    要用到的路径（模板列表接口、出图落盘），所以必须在启动时抄一份存着。

    存绝对路径：面板传进来的是相对路径（`plugins/mc_bridge`），相对的是**进程
    启动时的当前目录**；面板要是从别处启动（systemd / 双击 / 定时任务），
    相对路径会指到别的树上去。`os.path.abspath` 在 init 时锁定一次就够了。
    """
    _dirs["plugin"] = os.path.abspath(plugin_dir) if plugin_dir else ""
    _dirs["data"] = os.path.abspath(data_dir) if data_dir else ""


def core():
    return _core


def logger():
    return _log


def bridge():
    """当前的双向桥服务端；没启用或已卸载时是 None。"""
    from .. import main
    return main.bridge_server()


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


def qq():
    """异步 QQAPI（在事件回调里 await 它）。"""
    c = core()
    return c.qq if c else None


def qq_sync():
    """同步门面（只在 Flask 线程 / 插件同步代码里用）。"""
    c = core()
    return c.qq_sync if c else None


def qq_available() -> bool:
    c = core()
    return bool(c and c.qq_sync and c.qq_sync.is_connected())


# ======================================================================
# 日志
# ======================================================================

def info(msg: str) -> None:
    if _log:
        _log.info(msg)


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
    """在 Flask 线程里同步等一个协程。core 不在时抛 RuntimeError，由调用方接。"""
    c = core()
    if c is None:
        raise RuntimeError("插件尚未初始化")
    return c.call_in_loop(coro, timeout=timeout, what=what)


async def ablocking(fn, *args, **kwargs):
    """异步上下文里跑一个同步阻塞函数（读库、渲染、写文件）。"""
    c = core()
    if c is None:
        raise RuntimeError("插件尚未初始化")
    return await c.run_blocking(fn, *args, **kwargs)


async def acfg(key: str):
    """异步上下文里读一份配置（settings.get 会开 SQLite 连接，属于阻塞操作）。"""
    return await ablocking(settings.get, key)


async def aemit(name: str, **data):
    """异步上下文里广播一个事件。"""
    c = core()
    if c is None:
        return None
    return await c.emit(name, **data)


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
        # 别在这里直接拼帧字段 —— 协议只有 core/protocol.py 说了算。
        resp = call(b.request(server_id, P.papi_query(text, player_name=player_name),
                              timeout=15),
                    timeout=20, what="PAPI 查询")
    except Exception as e:
        warn(f"解析 PAPI 失败（{server_label(server_id)}）: {type(e).__name__}: {e}")
        return None
    if not resp or resp.get("success") is False:
        return None
    for key in ("text", "result"):
        value = resp.get(key)
        if value:
            return str(value)
    return None


async def apapi_text(server_id: str, text: str, player_name: str = "") -> Optional[str]:
    """异步侧问服务器解析 PAPI 文本。"""
    resp = await arequest(server_id, P.papi_query(text, player_name=player_name),
                          timeout=15.0)
    if not resp or resp.get("success") is False:
        return None
    for key in ("text", "result"):
        value = resp.get(key)
        if value:
            return str(value)
    return None


# ======================================================================
# 图片渲染（用面板系统级的渲染服务）
# ======================================================================

def render_service():
    """面板的图片渲染服务（`core/render.py` 的 RenderService）。

    没挂上（面板没起来 / 渲染服务没注入）返回 None —— 调用方据此明确报错，
    而不是返回一张空图：那样区分不出「没配渲染器」和「这张图渲染失败」。
    """
    c = core()
    return getattr(c, "render", None) if c is not None else None


def plugin_dir() -> str:
    """本插件目录的绝对路径（`bind_dirs()` 在 init 时存的）。

    别改成现问面板要 —— `core_api.plugin_dir()` 只在插件加载期间有效，见
    `bind_dirs()` 的说明。
    """
    if _dirs["plugin"]:
        return _dirs["plugin"]
    # 兜底：没调过 bind_dirs（比如测试直接 import 这个模块）时，还是问一次面板。
    c = core()
    if c is None:
        return ""
    try:
        return os.path.abspath(c.plugin_dir())
    except Exception:
        return ""


def data_dir() -> str:
    """本插件的数据目录（`data/`，绝对路径）。"""
    if _dirs["data"]:
        return _dirs["data"]
    directory = plugin_dir()
    return os.path.join(directory, "data") if directory else ""


def panel_base_url() -> str:
    """面板自己的访问地址，给无头浏览器用。

    模板包必须按真实 URL 加载（相对资源、ES module、回头请求 `/template/api/`
    都要一个真正的 origin），所以这里拼 `http://127.0.0.1:<port>`：

    - **用 127.0.0.1 而不是配置里的 host**：host 通常是 0.0.0.0（监听所有网卡），
      那不是能访问的地址；而且渲染在本机跑，走回环最稳、不经过防火墙。
    - 端口从 `config/config.yaml` 的 `server.port` 现读（面板根目录 = 插件目录
      往上三级）。读不到就按面板默认 56789 算 —— 总比整个功能不可用强，
      真撞上了渲染会报连接错误，改配置即可。
    """
    cached = getattr(panel_base_url, "_cache", None)
    if cached:
        return cached
    port = 56789
    try:
        import yaml
        root = os.path.dirname(os.path.dirname(os.path.dirname(plugin_dir())))
        with open(os.path.join(root, "config", "config.yaml"), encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
        port = int((cfg.get("server") or {}).get("port") or 56789)
    except Exception as e:
        warn(f"读面板端口失败，按 {port} 算: {type(e).__name__}: {e}")
    url = f"http://127.0.0.1:{port}"
    panel_base_url._cache = url
    return url

