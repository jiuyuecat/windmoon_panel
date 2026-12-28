"""
mc_console —— 面板内置的 MC 社区管理模块
========================================

**这个模块接管了 EasyBot** —— EasyBot 不再需要运行，它的全部功能（图片模板、
数据管理、绑定、命令、群服互通、退群事件、群名片……）都在这里。
详见 `docs/面板开发文档.md` 第 2 节（逐文件职责）。

它不是一个插件：没有 config.json，不由 `PluginController` 加载，也不存在
“卸载/热重载”。`main.py` 直接 import 本模块，启动时调 `init()`，停服时调
`stop()`。功能逻辑在本目录的各模块里，接口在 `routes/`，页面在 `web/pages/`。

## 跟 MC 服务器的一条路

    双向 WS   ws://<面板>:24770/mc/bridge  —— 状态上报 / 工单提交 / 命令下发 /
                                               PAPI 查询 / 玩家进退事件

面板与 MC 服务器之间**只有这一条**：状态、工单、玩家事件统统从这条 WS 进来，
面板上没有任何 HTTP 上报入口。MC 侧配置里只有一个完整地址，不再有「网页地址 +
桥端口」拼两段这回事。密钥在面板「MC 服务器」页生成，每台服务器一把，泄露只
影响一台，随时可以重新生成。

因此 MC 服务器上的 WindmoonBridge **必须是 2.1.0 或更高**：低于 2.1 的版本只会走
HTTP 上报，而面板已经不收 —— 表现是根本连不上，状态、在线人数、工单都不会有。
服务器在线与否也只看双向桥的会话在不在（`bridge.py` 的 `_mark_offline` 在
会话断开时置 `online=False`）。

管理接口挂在 /api/mc/admin/* 下，由面板的全局守卫按「接口 → 页面」表校验：
普通用户在「用户管理 → 系统权限」里拿到某个页面后，只能调用该页面要用的接口；
没有登记的接口仍然只给管理员（见 routes/__init__.py 的 API_PAGE_RULES）。

## 和老插件 WindmoonTicket 的区别

老插件自己直连 OneBot 往群里发，面板完全不经手；现在先交给面板存档，再转发。
好处是工单在面板里能查、能标记已处理，QQ 掉线也不会把工单弄丢（面板会记下
「转发失败」，回头可以手动补发）。
"""

import inspect
import os
import shutil
import time
from datetime import datetime

from flask import request, jsonify

from . import store
from . import ctx as core_ctx
from . import db, settings
from . import stats, geo
from . import runtime as event_runtime
from .bridge import BridgeServer
from .routes import register as register_routes
from .web import pages

# ---- 由 init() 注入 ----
_runtime = None
_bus = None
_log = None
_bridge = None      # BridgeServer 实例

NAME = "mc_console"
# 工单模板的默认值定义在 settings.py 的 `bridge.ticket_template` 里（那份配置
# 是要落库的），这里取个短名 —— 渲染兜底和页面的「恢复默认」都用它。
DEFAULT_TEMPLATE = settings.defaults("bridge")["ticket_template"]


# ======================================================================
# 桥设置（存在本地库）
# ======================================================================
#
# 这些是「每台服自己的」值：转发群号、监听端口、是否启用桥。它们统一落在
# `data/mc/mc_core.db` 的 config 表里（key = "bridge"）。那个文件在 .gitignore 里，
# update.py 的保护清单（RUNTIME_PATTERNS）也覆盖了 `data/mc/*` —— 既不进 Gitea，
# 也永不被更新覆盖。
#
# `config.json` 从此只剩插件清单（main 段）和一份没人读的说明。

def _bridge_cfg():
    """当前的桥设置。库里有就深合并到默认值上，缺键不会 KeyError。"""
    try:
        return settings.get("bridge") or {}
    except Exception as e:
        # 数据库暂时读不出来（盘满、被别的进程锁住）也不该让整个页面 500 ——
        # 退回默认值，至少桥和页面还能用。
        _warn(f"读取桥设置失败，先用默认值: {e}")
        return settings.defaults("bridge") or {}


def _save_bridge_cfg(section):
    """整段写入桥设置（落本地库，原子写由 db 层负责）。

    `settings.save` 是**顶层浅合并**；这里传进来的本来就是一份完整的 bridge 段
    （上游先 `_bridge_cfg()` 读出来再改），所以效果等同整段替换。
    """
    return settings.save("bridge", section)


def _setting(key, default=None):
    value = _bridge_cfg().get(key, default)
    return default if value is None else value


def _forward_group():
    try:
        return int(_setting("forward_group", 0) or 0)
    except (TypeError, ValueError):
        return 0


def _bridge_host():
    host = str(_setting("ws_host", "") or "").strip()
    return host or "0.0.0.0"


def _bridge_port():
    try:
        return max(1, min(65535, int(_setting("ws_port", 24770) or 24770)))
    except (TypeError, ValueError):
        return 24770


# ======================================================================
# 发 QQ 群消息与工单渲染
# ======================================================================

def _fmt_ts(ts):
    try:
        return datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return "-"


def _render_ticket(t):
    """把工单填进管理员配好的模板。

    `{issue}` 来自玩家在游戏里 `/wm feedback` 的输入，是 CQ 注入源；`{player}` 是
    玩家名/ID，同样不可信。只转义这些动态值，模板本身保持原样（管理员可配 CQ 段）。
    """
    template = str(_setting("ticket_template") or DEFAULT_TEMPLATE)
    return (template
            .replace("{time}", _fmt_ts(t.get("time")))
            .replace("{player}", core_ctx.cq_escape(str(t.get("player") or "-")))
            .replace("{server}", core_ctx.cq_escape(str(t.get("server") or "-")))
            .replace("{issue}", core_ctx.cq_escape(str(t.get("issue") or "")))
            .replace("{reported_by}", core_ctx.cq_escape(str(t.get("reported_by") or "-"))))


def _forward_ticket(t):
    if not _setting("forward_enabled", True):
        return False, "转发功能已关闭"
    gid = _forward_group()
    if not gid:
        return False, "没有配置转发群号"
    # 发送统一走 ctx.send_group（与事件侧同一个门面），不再自留一份
    return core_ctx.send_group(gid, _render_ticket(t))


async def forward_ticket_async(t):
    """异步侧转发工单（桥的处理函数跑在系统 asyncio 循环线程上）。

    和同步的 `_forward_ticket` 逻辑一样，但**必须**走 `core_ctx.asend_group` ——
    同步门面在循环线程里调等于自己等自己。两者共用 `_render_ticket`，模板只维护一份。
    返回 (ok, error)，语义和同步那条一致。
    """
    if not _setting("forward_enabled", True):
        return False, "转发功能已关闭"
    group = _forward_group()
    if not group:
        return False, "没有配置转发群号"
    ok = await core_ctx.asend_group(group, _render_ticket(t))
    if ok:
        return True, ""
    return False, "QQ 发送失败（QQ 未连接或接口报错，详见面板日志）"


# ======================================================================
# 管理接口
# ======================================================================
# 鉴权统一由 panel 的全局守卫负责（见 register_webpage 那段的说明），
# 这里只管业务，不再自己包一层装饰器。


def _body():
    payload = request.get_json(silent=True)
    return payload if isinstance(payload, dict) else {}


# 「历史最高在线」按服缓存。api_state 被仪表盘和「MC 服务器」页高频拉取，
# 每次都扫一遍 server_metric 的 players 峰值太贵；峰值极少变（只有打出
# 新高才变），60 秒缓存足够新鲜。删服攒下的旧 key 攒多了整表清掉 ——
# 跟 routes/stats.py 的 _STATS_CACHE 同一套路。
_PEAK_CACHE: dict = {}
_PEAK_TTL = 60.0


def _peak_cached(sid):
    """(峰值人数, 峰值时刻)。查统计库 server_metric 里 players 最高的一行。"""
    now = time.time()
    hit = _PEAK_CACHE.get(sid)
    if hit and now - hit[0] <= _PEAK_TTL:
        return hit[1], hit[2]
    peak, ts = stats.peak_players(sid)
    if len(_PEAK_CACHE) >= 64:
        _PEAK_CACHE.clear()
    _PEAK_CACHE[sid] = (now, int(peak or 0), int(ts or 0))
    return int(peak or 0), int(ts or 0)


def api_state():
    servers = []
    now = int(time.time())
    for s in store.list_servers():
        status = s.get("status") if isinstance(s.get("status"), dict) else {}
        last_seen = int(s.get("last_seen") or 0)
        sid = s.get("id")
        peak_value, peak_ts = _peak_cached(sid)
        servers.append({
            "id": sid,
            "name": s.get("name"),
            # 服务器密钥原样返回：MC 服务器列表页（web/page.py）直接展示并复制
            # 这个字段，打码会破坏页面功能。因此拿到 mc_home 页面权限的普通用户
            # 也能读到密钥；密钥的「重新生成」动作已在 routes/__init__.py 里收紧
            # 为管理员专属。
            "key": s.get("key"),
            "enabled": bool(s.get("enabled", True)),
            "created_at": s.get("created_at"),
            "online": bool(s.get("online")),
            # None 表示从来没上报过 —— 界面要提示「密钥还没填进插件」
            "ever_reported": s.get("online") is not None,
            "last_seen": last_seen,
            "seen_ago": (now - last_seen) if last_seen else None,
            # 「已连接时长」：本次桥连接的开始时间 + 已持续秒数。
            # 桥会话建立时记（bridge._authorize），断开时清掉（_mark_offline）——
            # 所以 None 表示「现在没连着」或「从来没连上过」。
            "connected_since": s.get("connected_since") or None,
            "connected_ago": (now - int(s["connected_since"]))
                             if s.get("connected_since") else None,
            "status": status,
            # 最近上报的内存占用（MB）。仪表盘「MC 服务器状态」表用；没上报过是 None。
            "memory": db.get_server_memory(sid),
            # 历史最高在线（含时刻）：MC 服务器页的服务器卡片显示。统计库里
            # 还没有这台服的采样行时 value 是 0 —— 界面对 0 不显示这一行。
            "peak": {"value": peak_value, "ts": peak_ts},
        })

    return jsonify({
        "success": True,
        "servers": servers,
        "settings": _bridge_cfg(),
    })


def api_live():
    """每秒轮询的只读实时接口；不含密钥、不读历史指标、不更新 last_seen。

    online 是桥连接状态，available 是本次轻量回帧是否可用；不可用时所有
    读数为 null。available=true 的单项 null 仍然是未知，前端不能转成 0。
    """
    server_ids = [s.get("id") for s in store.list_servers()]
    bridge = _bridge
    if bridge is not None and _runtime is not None:
        coro = bridge.live(server_ids)
        try:
            # AsyncRuntime.call 已内置 gevent 协作等待，不要直接 future.result()。
            rows = _runtime.call(coro, timeout=3.0, what="MC 实时读数")
            if _bridge is bridge:
                response = jsonify({"success": True, "servers": rows})
                response.headers["Cache-Control"] = "no-store"
                return response
        except Exception as exc:
            if inspect.getcoroutinestate(coro) == inspect.CORO_CREATED:
                coro.close()
            _warn(f"查询 MC 实时读数失败: {type(exc).__name__}: {exc}")

    # 桥未启用/运行时失败也保留服务器行，但绝不拿数据库旧值填读数。
    rows = [{"id": sid, "online": bool(_bridge and _bridge.is_online(sid)),
             "available": False,
             "status": {"online": None, "max": None, "tps": None},
             "memory": {"memory_used": None, "max_memory": None}}
            for sid in server_ids]
    response = jsonify({"success": True, "servers": rows})
    response.headers["Cache-Control"] = "no-store"
    return response


def api_bridge_settings():
    """读桥接参数。给「玩家反馈」页的桥接参数卡用 —— 那页不需要服务器清单，
    所以不共用 `api_state`（那个会把服务器和工单全带回来）。"""
    cfg = _bridge_cfg()
    return jsonify({
        "success": True,
        "settings": {
            "ws_host": cfg.get("ws_host") or "0.0.0.0",
            "ws_port": cfg.get("ws_port") or 24770,
            "heartbeat_timeout": cfg.get("heartbeat_timeout") or 180,
            "ticket_template": cfg.get("ticket_template") or "",
        },
        "running": bool(_bridge.status().get("running")) if _bridge else False,
    })


def api_bridge_players():
    """实时在线玩家（直接问服务器，不信缓存）。"""
    if _bridge is None:
        return jsonify({"success": False, "message": "双向桥未启用"}), 400
    sid = str(request.args.get("server_id") or "")
    if not _bridge.is_online(sid):
        return jsonify({"success": False, "message": "这台服务器不在线"}), 400
    try:
        lst = _runtime.call(_bridge.player_list(sid), timeout=15, what="在线玩家")
    except Exception as e:
        return jsonify({"success": False,
                        "message": f"查询失败：{type(e).__name__}: {e}"}), 500
    if lst is None:
        return jsonify({"success": False, "message": "服务器没有响应"}), 504
    return jsonify({"success": True, "players": lst})


def api_server_add():
    body = _body()
    name = str(body.get("name") or "").strip()
    if not name:
        return jsonify({"success": False, "message": "服务器名不能为空"}), 400
    if len(name) > 32:
        return jsonify({"success": False, "message": "服务器名太长（最多 32 个字）"}), 400
    try:
        server = store.add_server(name)
    except ValueError as e:
        return jsonify({"success": False, "message": str(e)}), 400
    return jsonify({"success": True, "message": f"已添加「{name}」", "server": server})


def api_server_update():
    body = _body()
    sid = str(body.get("id") or "")
    action = str(body.get("action") or "")
    server = store.get_server(sid)
    if server is None:
        return jsonify({"success": False, "message": "服务器不存在"}), 404

    if action == "rename":
        name = str(body.get("name") or "").strip()
        if not name:
            return jsonify({"success": False, "message": "名字不能为空"}), 400
        if len(name) > 32:
            return jsonify({"success": False, "message": "名字太长（最多 32 个字）"}), 400
        store.update_server(sid, name=name)
        return jsonify({"success": True, "message": "已重命名"})

    if action == "toggle":
        now_enabled = not bool(server.get("enabled", True))
        store.update_server(sid, enabled=now_enabled)
        return jsonify({"success": True,
                        "message": "已启用" if now_enabled else "已停用（该密钥将无法上报）"})

    if action == "regenerate":
        updated = store.regenerate_key(sid)
        return jsonify({"success": True, "server": updated,
                        "message": "已重新生成密钥，记得去服务器上更新 config.yml"})

    return jsonify({"success": False, "message": "未知操作"}), 400


def api_server_delete():
    body = _body()
    if not store.delete_server(str(body.get("id") or "")):
        return jsonify({"success": False, "message": "服务器不存在"}), 404
    return jsonify({"success": True, "message": "已删除"})


def api_tickets():
    """玩家反馈列表（「扩展管理 → 玩家反馈」页用）。

    参数：`filter` = pending(默认) / done / all，`page`、`limit`。
    返回 `{items, total, page, counts}` —— counts 是两种状态的总数，卡片头那句
    「共 N 条 · 待处理 M 条」用它（所以它不跟着筛选变）。

    这一条是从 `api_state` 里**分出来**的：反馈页只需要反馈，没必要为了它把
    服务器清单、桥状态、转发设置整包拉一遍；而且列表要做服务端筛选与分页。
    """
    args = request.args

    def _int(name, default, low, high):
        try:
            value = int(args.get(name) or default)
        except (TypeError, ValueError):
            return default
        return max(low, min(high, value))

    mode = (args.get("filter") or "pending").strip()
    page = _int("page", 1, 1, 10 ** 6)
    limit = _int("limit", 20, 1, 200)

    tickets = list(reversed(store.list_tickets()))      # 新的在前
    counts = {
        "pending": sum(1 for t in tickets if not t.get("handled")),
        "done": sum(1 for t in tickets if t.get("handled")),
    }
    if mode == "pending":
        tickets = [t for t in tickets if not t.get("handled")]
    elif mode == "done":
        tickets = [t for t in tickets if t.get("handled")]

    start = (page - 1) * limit
    return jsonify({
        "success": True,
        "items": tickets[start:start + limit],
        "total": len(tickets),
        "page": page,
        "counts": counts,
    })


def api_ticket_update():
    body = _body()
    tid = str(body.get("id") or "")
    if store.get_ticket(tid) is None:
        return jsonify({"success": False, "message": "工单不存在"}), 404
    handled = bool(body.get("handled", True))
    store.update_ticket(tid, handled=handled,
                        handled_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S") if handled else None)
    return jsonify({"success": True,
                    "message": "已标记为已处理" if handled else "已标记为未处理"})


def api_ticket_delete():
    body = _body()
    if not store.delete_ticket(str(body.get("id") or "")):
        return jsonify({"success": False, "message": "工单不存在"}), 404
    return jsonify({"success": True, "message": "已删除"})


def api_ticket_forward():
    body = _body()
    ticket = store.get_ticket(str(body.get("id") or ""))
    if ticket is None:
        return jsonify({"success": False, "message": "工单不存在"}), 404
    ok, err = _forward_ticket(ticket)
    store.update_ticket(ticket["id"], forwarded=ok, forward_error=err)
    return jsonify({"success": ok,
                    "message": "已转发到 QQ 群" if ok else f"转发失败：{err}"})


def api_tickets_clear():
    body = _body()
    mode = "all" if str(body.get("mode") or "") == "all" else "handled"
    removed = store.clear_tickets(mode)
    return jsonify({"success": True, "message": f"已清掉 {removed} 条工单"})


def api_settings():
    """/api/mc/admin/settings 的单一入口：GET 读、POST 保存，按 method 分派。

    路由 endpoint 按 URL 生成，同一路径只能挂一个视图函数；拆成 GET/POST 两个
    视图会因 endpoint 重名触发 Flask 的 "View function mapping is overwriting
    an existing endpoint function" 断言。这里合并成一个入口再分派即可。
    """
    if request.method == "POST":
        return api_settings_save()
    return api_settings_get()


def api_settings_get():
    """读桥设置（转发 / 通知 / 桥接参数）。给「玩家反馈」页转发设置卡加载用。

    和保存共用 /api/mc/admin/settings 这个路径：前端 GET 填表单、POST 保存，
    不必再绕道 api_state（那个会把服务器清单和工单一起带回来）。
    """
    return jsonify({"success": True, "settings": _bridge_cfg()})


def api_settings_save():
    body = _body()
    section = _bridge_cfg()

    if "forward_enabled" in body:
        section["forward_enabled"] = bool(body["forward_enabled"])
    if "notify_online" in body:
        section["notify_online"] = bool(body["notify_online"])
    if "notify_offline" in body:
        section["notify_offline"] = bool(body["notify_offline"])

    if "forward_group" in body:
        raw = str(body.get("forward_group") or "").strip()
        if not raw:
            section["forward_group"] = 0
        else:
            try:
                section["forward_group"] = int(raw)
            except (TypeError, ValueError):
                return jsonify({"success": False, "message": "群号必须是数字"}), 400

    if "ticket_template" in body:
        template = str(body.get("ticket_template") or "").strip()
        section["ticket_template"] = template or DEFAULT_TEMPLATE

    if "ws_host" in body:
        host = str(body.get("ws_host") or "").strip()
        section["ws_host"] = host or "0.0.0.0"

    if "ws_port" in body:
        try:
            port = int(body["ws_port"])
        except (TypeError, ValueError):
            return jsonify({"success": False, "message": "端口必须是数字"}), 400
        if not (1 <= port <= 65535):
            return jsonify({"success": False, "message": "端口要在 1-65535 之间"}), 400
        section["ws_port"] = port

    if "heartbeat_timeout" in body:
        try:
            section["heartbeat_timeout"] = max(30, int(body["heartbeat_timeout"]))
        except (TypeError, ValueError):
            return jsonify({"success": False, "message": "心跳超时必须是数字"}), 400

    try:
        _save_bridge_cfg(section)
    except Exception as e:
        return jsonify({"success": False, "message": f"保存失败: {e}"}), 500

    # 桥参数改完要立刻对上，否则「保存了但没生效」会让人以为改坏了。
    # 桥**没有开关**（一直开着），所以只有两种情况：没在跑 → 起；
    # 改了地址端口 → 重启。
    if _bridge is None:
        return jsonify({"success": True, "message": "设置已保存"})

    running = bool(_bridge.status().get("running"))
    host, port = _bridge_host(), _bridge_port()

    def _restart():
        """把重启投回事件循环。投递失败要显式 close 掉协程 —— 不关的话它会以
        「coroutine was never awaited」的形式在日志里冒出来，看着像桥出事了。"""
        coro = _bridge.restart(host=host, port=port)
        try:
            _runtime.call(coro, timeout=15, what="重启 MC 桥")
        except Exception:
            coro.close()
            raise

    try:
        if not running:
            _restart()
            return jsonify({"success": True,
                            "message": f"设置已保存，双向桥已启动（{host}:{port}）"})
        if any(k in body for k in ("ws_host", "ws_port")):
            _restart()
            return jsonify({"success": True,
                            "message": f"设置已保存，双向桥已重启（{host}:{port}）"})
    except Exception as e:
        return jsonify({"success": True,
                        "message": f"设置已保存，但桥没能跟着调整：{e}（稍后重启面板即可）"})

    return jsonify({"success": True, "message": "设置已保存"})


# ======================================================================
# 生命周期
# ======================================================================

def init(app, runtime, bus, qq, qq_sync, render, log,
         panel_root, panel_port, panel_version, package_dir, data_dir):
    """由面板 `main.py` 直接调用：绑定服务、建库、装事件监听、建桥。

    这里没有插件框架：`runtime` / `bus` / `qq` / `qq_sync` / `render` 都是面板的
    核心对象，`data_dir` 是 `<面板根>/data/mc`。启动顺序由 main.py 控制 ——
    `init()` 在插件加载前调，`start_bridge()` 在插件加载后调。
    """
    global _runtime, _bus, _log, _bridge
    _runtime = runtime
    _bus = bus
    _log = log

    core_ctx.bind(runtime, bus, qq, qq_sync, render, log)
    core_ctx.bind_dirs(package_dir, data_dir)
    core_ctx.bind_panel(panel_root, panel_port, panel_version)

    os.makedirs(data_dir, exist_ok=True)

    # ---- 数据库（玩家 / 社交账号 / 群组 / 配置 / 服务器清单 / 工单） ----
    # 数据文件是 <面板根>/data/mc/mc_core.db。从老插件目录搬过来的那次迁移由
    # update/migrations/3.9.0.py 负责，本文件不做迁移。
    db.bind(core_ctx.data_dir(), _log)
    # 远程命令输出追加 → SSE「console-out」信号（core/sse_hub.py）。
    # 回调为 None 时（SSEHub 没建好）不影响任何功能。
    from core import sse_hub
    db.set_console_notify(
        lambda: sse_hub.hub.notify('console-out', {}))

    # ---- 统计库 + 地理库（服务器数据栏目用） ----
    # 统计库 mc_stats.db 与业务库分开的理由见 stats.py 文件头。这里必须接上：
    # 桥事件里的 add_metric / open_session 都依赖 bind()，没接的话
    # 每次写入都报「数据层未初始化」，页面表现为「永远没数据」。
    _init_stats()

    # 内置模板包：首次运行把随仓库发布的几套复制进 data/mc/templates；
    # 用户上传的包本来就在那儿，不会被覆盖。
    _ensure_templates(package_dir, data_dir)

    # ---- 管理接口（Flask Blueprint，见 routes/__init__.py）----
    route_count = register_routes(app)

    # ---- 事件运行时（绑定/互通/命令/退群/群名片）----
    listeners = event_runtime.install(bus)
    _log.debug(f"{NAME} 事件监听已注册（{listeners} 条）")

    # ---- 双向桥服务端（先建好，等插件加载完再 start_bridge）----
    _bridge = BridgeServer(runtime, bus, _log,
                           host=_bridge_host(), port=_bridge_port())
    _log.info(f"{NAME} 已初始化（{route_count} 个接口）")


def start_bridge():
    """启动双向桥。放在插件加载之后调用，保证其他插件的监听器已经挂好。

    桥**没有开关**：它是面板收工单、下发远程命令的唯一通道，一直开着。
    """
    if _bridge is None:
        return
    _bridge.start()


def page_html(page_name):
    """核心页面 HTML（给 main.load_page 用）。找不到返回 None。"""
    return pages.page_html(page_name)


def canonical_page(page_name):
    """历史页面别名 → 现役页面 key（权限守卫用，见 pages.canonical_page）。"""
    return pages.canonical_page(page_name)


def sidebar_items():
    """侧边栏条目（给 main.run 用），已经带好 group="mc"。"""
    return pages.sidebar_items()


# db.stats() 里有 `SELECT COUNT(*) FROM player_record`（历史记录可达几十万行，
# 每次全表计数），而 /api/system 会被仪表盘高频轮询。这里的统计快照缓存 60 秒；
# 在线人数（online_summary）仍每次现查，保证「在线/离线」不滞后。
_dashboard_cache: dict = {}
_DASHBOARD_CACHE_TTL = 60.0


def _cached_db_stats() -> dict:
    now = time.time()
    hit = _dashboard_cache.get("stats")
    if hit and now - hit[0] <= _DASHBOARD_CACHE_TTL:
        return hit[1]
    s = db.stats()
    _dashboard_cache["stats"] = (now, s)
    return s


def dashboard_stats() -> dict:
    """仪表盘「数据简报」用的几个数。面板每次刷 /api/system 都会取，保持轻量。"""
    try:
        s = _cached_db_stats()
    except Exception:
        return {}
    try:
        servers = len(core_ctx.server_options())
    except Exception:
        servers = 0
    out = {"players": int(s.get("players") or 0),
           "players_bound": int(s.get("players_bound") or 0),
           "servers": servers,
           "groups_enabled": int(s.get("groups_enabled") or 0),
           "records": int(s.get("records") or 0)}
    # 在线数（有心跳的服务器及其最新快照里的玩家）。一台都没连过 / 查询出错
    # 就给 0 并保留其余各列 —— 简报不能因为某一列挂掉整块消失。
    try:
        online = db.online_summary()
        out["servers_online"] = online["servers"]
        out["players_online"] = online["players"]
    except Exception:
        pass
    return out


def bridge_server():
    """当前的双向桥实例（没启用或已停止时是 None）。

    routes/ 里也走这个函数，而不是自己 import 一个模块级变量 —— 桥在
    stop 时被置空、重启时是同一个对象，缓存引用迟早会指向已经关掉的实例。
    """
    return _bridge


def stop():
    """停服：摘监听器、停桥。由 main.py 在退出时调用。"""
    global _bridge
    try:
        removed = event_runtime.uninstall(_bus)
        if removed:
            _log.info(f"{NAME} 摘掉 {removed} 条监听器")
    except Exception as e:
        _warn(f"摘监听器失败: {type(e).__name__}: {e}")
    if _bridge is not None:
        _bridge.stop()
        _bridge = None
    # 面板要关了，把还挂在「在线」的会话按当前时间收尾。不做的话，这些会话的
    # end_ts 会落到「下次启动那一刻」，重启间隔长的时候会凭空多出一段游戏时长。
    try:
        closed = db.close_all_stale()
        if closed:
            _info(f"退出前收尾 {closed} 条未结束会话")
    except Exception as e:
        _warn(f"收尾会话失败: {type(e).__name__}: {e}")
    _info(f"{NAME} 已停止")


def _init_stats():
    """接上统计库与地理库，并挂上三个周期任务。

    单独抽出来是为了让 `init()` 的主干保持「一行一件事」——统计这块失败也
    **不能**拖垮面板启动：统计只是图表，业务库、桥、命令都不该跟着挂。
    所以这里每一段各自 try，最后把出问题的部分写进日志。
    """
    try:
        stats.bind(core_ctx.data_dir(), _log)
    except Exception as e:
        _warn(f"统计库初始化失败，服务器数据栏目将没有数据: {type(e).__name__}: {e}")
        return

    # 上次退出时没走完退服流程的会话会一直挂在「在线」，先收尾。
    # 会话表 3.12.6 起在 mc_core.db（业务库）里，不在统计库。
    try:
        closed = db.close_all_stale()
        if closed:
            _info(f"已收尾 {closed} 条上次遗留的未结束会话")
    except Exception as e:
        _warn(f"收尾历史会话失败: {type(e).__name__}: {e}")

    # 地理库：没装就后台下一份，不阻塞启动。
    try:
        geo.bind(core_ctx.data_dir(), _log)
        if not geo.available():
            geo.ensure_download()
    except Exception as e:
        _warn(f"地理库初始化失败: {type(e).__name__}: {e}")

    # 小时/天聚合与清理。清理不 run_immediately —— 它要删 30 天前的分钟数据，
    # 放在启动瞬间跑会和「刚开机的一堆初始化」抢同一把 SQLite 写锁。
    try:
        _runtime.schedule_every(600, stats.aggregate_hours, name="统计小时聚合",
                                run_immediately=True)
        _runtime.schedule_every(3600, stats.aggregate_days, name="统计天聚合",
                                run_immediately=True)
        _runtime.schedule_every(86400, stats.cleanup, name="统计清理",
                                run_immediately=False)
        _info("统计任务已启动（小时聚合 10 分钟 / 天聚合 1 小时 / 清理 1 天）")
    except Exception as e:
        _warn(f"统计定时任务启动失败: {type(e).__name__}: {e}")


def _ensure_templates(package_dir, data_dir):
    """把内置模板包种进 `data/mc/templates`（缺什么补什么，不覆盖已有的）。"""
    seed_root = os.path.join(package_dir, "templates")
    target_root = os.path.join(data_dir, "templates")
    if not os.path.isdir(seed_root):
        return
    os.makedirs(target_root, exist_ok=True)
    for name in sorted(os.listdir(seed_root)):
        src = os.path.join(seed_root, name)
        dst = os.path.join(target_root, name)
        if not os.path.isdir(src) or os.path.exists(dst):
            continue
        try:
            shutil.copytree(src, dst)
            _info(f"内置模板包已就位: {name}")
        except Exception as e:
            _warn(f"复制内置模板包 {name} 失败: {type(e).__name__}: {e}")


def _info(msg):
    if _log:
        _log.info(msg)


def _warn(msg):
    if _log:
        _log.warning(msg)
