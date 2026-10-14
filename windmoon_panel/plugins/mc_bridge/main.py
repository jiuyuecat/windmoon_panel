"""
MC 服务器桥（mc_bridge）
========================

**这个插件现在接管了 EasyBot** —— EasyBot 不再需要运行，它的全部功能（图片模板、
数据管理、绑定、命令、群服互通、退群事件、群名片、软件信息……）都搬进了面板。
详见 `文件地图.md`（目录导航）与 `更新日志/2026.10.15-2.1.0-mc_bridge.md`（这一版做了什么）。

本文件只干三件事：配置读写、注册页面与路由、起停双向桥。功能逻辑在 `core/`，
接口在 `routes/`，页面在 `web/pages/`。

## 跟 MC 服务器的一条路

    双向 WS   ws://<面板>:24770/mc/bridge  —— 状态上报 / 工单提交 / 命令下发 /
                                               PAPI 查询 / 玩家进退事件

2.1 插件**全部走这一条**（状态、工单都压在 WS 上）—— 插件侧配置里只有一个完整
地址，不再有「网页地址 + 桥端口」拼两段这回事。密钥在面板「MC 服务器」页生成，
每台服务器一把，泄露只影响一台，随时可以重新生成。

另外两条 HTTP 路由是给**没升级到 2.1 的服务器**兜底的，2.1 插件一次都不走：

    POST /api/mc/report   状态（在线人数 / TPS / MOTD），只留最新一份
    POST /api/mc/ticket   存进面板，同时转发到 QQ 群

（1.x 的状态与工单都走它们；2.0 的状态已改走 WS，工单还是走 HTTP。）
它们用**服务器密钥**鉴权（请求头 X-Windmoon-Key），不走面板登录 —— 因为发请求的
是游戏服务器上的插件，不是浏览器。老服务器不升级也不会断线，只是用不了双向功能
（绑定拦截、群服互通、远程命令、图片模板里的 PAPI 变量），那些需要
WindmoonBridge ≥ 2.0.0。

管理接口挂在 /api/mc/admin/* 下，这些是给面板页面用的，走面板自己的管理员校验
（core_api.admin_guard），和上报接口是两套。

## 和老插件 WindmoonTicket 的区别

老插件自己直连 OneBot 往群里发，面板完全不经手；现在先交给面板存档，再转发。
好处是工单在面板里能查、能标记已处理，QQ 掉线也不会把工单弄丢（面板会记下
「转发失败」，回头可以手动补发）。
"""

import json
import os
import time
from datetime import datetime

from flask import request, jsonify

from . import store
from .core import ctx as core_ctx
from .core import db, migrate
from .core import runtime
from .core.bridge import BridgeServer
from .routes import register_all as register_routes
from .web import pages

# ---- 由 init() 注入 ----
_core = None
_log = None
_config_path = None
_active = False
_bridge = None      # BridgeServer 实例

FEATURE = "mc_bridge"
SIDEBAR_NAME = "MC 服务器"
SIDEBAR_ICON = "fa-server"
AJAX_PAGE = "mc_bridge_page"
VERSION = "2.1.0"

DEFAULT_TEMPLATE = (
    "收到服务器内反馈：\n时间：{time}\nID/QQ：{player}\n服务器：{server}\n问题：{issue}"
)


# ======================================================================
# 配置读写（每次现读文件，面板上改了设置不用重载插件）
# ======================================================================

def _read_config():
    try:
        with open(_config_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception as e:
        _warn(f"读取 config.json 失败: {e}")
        return {}


def _bridge_cfg():
    section = _read_config().get("bridge")
    return section if isinstance(section, dict) else {}


def _save_bridge_cfg(section):
    """只替换 bridge 段，保留 main 段（插件管理页要靠它）。原子写。"""
    data = _read_config()
    data["bridge"] = section
    tmp = _config_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, _config_path)


def _setting(key, default=None):
    value = _bridge_cfg().get(key, default)
    return default if value is None else value


def _forward_group():
    try:
        return int(_setting("forward_group", 0) or 0)
    except (TypeError, ValueError):
        return 0


def _offline_after():
    try:
        return max(30, int(_setting("offline_after_seconds", 90) or 90))
    except (TypeError, ValueError):
        return 90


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

def _send_group(gid, message):
    """在 Flask 请求线程里发群消息。返回 (ok, error)。"""
    if not gid:
        return False, "没有配置转发群号"
    if _core is None or _core.qq_sync is None:
        return False, "QQ 接口不可用"
    try:
        _core.qq_sync.send_group_msg(gid, message)
        return True, ""
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def _fmt_ts(ts):
    try:
        return datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return "-"


def _render_ticket(t):
    template = str(_setting("ticket_template") or DEFAULT_TEMPLATE)
    return (template
            .replace("{time}", _fmt_ts(t.get("time")))
            .replace("{player}", str(t.get("player") or "-"))
            .replace("{server}", str(t.get("server") or "-"))
            .replace("{issue}", str(t.get("issue") or ""))
            .replace("{reported_by}", str(t.get("reported_by") or "-")))


def _forward_ticket(t):
    if not _setting("forward_enabled", True):
        return False, "转发功能已关闭"
    return _send_group(_forward_group(), _render_ticket(t))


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
# 上报入口（服务器密钥鉴权）
# ======================================================================

def _auth_server():
    key = (request.headers.get("X-Windmoon-Key") or "").strip()
    return store.find_by_key(key)


def _reject_bad_key():
    return jsonify({"success": False, "message": "服务器密钥无效、已停用或未登记"}), 401


def api_report():
    """1.x 老插件的 HTTP 状态上报入口（保留兜底）。

    2.0 插件的状态改走 WS 的 `SERVER_STATE_CHANGED`（`core/bridge.py` 的
    `_ev_server_state`），和这里的上线通知**互斥** —— 同一台服务器只会走其中
    一条路，不会两条都报。这条只为没升级的服务器留着。
    """
    server = _auth_server()
    if server is None:
        return _reject_bad_key()

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"success": False, "message": "请求体必须是 JSON 对象"}), 400

    updated, was_online = store.update_status(server["id"], payload)
    if updated is None:
        return jsonify({"success": False, "message": "服务器已被删除"}), 404

    # 只在「明确从离线变成在线」时通知，首次上报不算
    if was_online is False and _setting("notify_online", True):
        _send_group(_forward_group(), f"✅ 服务器「{updated['name']}」已上线")

    return jsonify({"success": True, "message": "ok"})


def api_ticket():
    """没升级到 2.1 的服务器的 HTTP 工单入口（保留兜底）。

    2.1 插件的 `/wm feedback` 改走 WS 的 `SUBMIT_TICKET`（`core/bridge.py` 的
    `_ev_submit_ticket`），这条只为老服务器留着。语义一致：转发 QQ 失败
    也算提交成功（工单已存进面板，回头可在页面上手动补发）。
    """
    server = _auth_server()
    if server is None:
        return _reject_bad_key()

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"success": False, "message": "请求体必须是 JSON 对象"}), 400

    issue = str(payload.get("issue") or "").strip()
    if not issue:
        return jsonify({"success": False, "message": "问题描述不能为空"}), 400
    if len(issue) > 500:
        issue = issue[:500] + "…"

    ticket = store.add_ticket(
        player=str(payload.get("player") or "").strip(),
        server=str(payload.get("server") or "").strip(),
        issue=issue,
        reported_by=server["name"],
        time_=payload.get("time"),
    )

    ok, err = _forward_ticket(ticket)
    store.update_ticket(ticket["id"], forwarded=ok, forward_error=err)

    if ok:
        return jsonify({"success": True, "message": "工单已提交并转发到 QQ 群"})
    # 转发失败也算提交成功 —— 工单已经存进面板了，回头可以在页面上手动补发
    return jsonify({
        "success": True,
        "message": f"工单已记录到面板，但转发 QQ 失败：{err}",
    })


# ======================================================================
# 管理接口
# ======================================================================
# 鉴权统一由 panel 的全局守卫负责（见 register_webpage 那段的说明），
# 这里只管业务，不再自己包一层装饰器。


def _body():
    payload = request.get_json(silent=True)
    return payload if isinstance(payload, dict) else {}


def api_state():
    servers = []
    now = int(time.time())
    for s in store.list_servers():
        status = s.get("status") if isinstance(s.get("status"), dict) else {}
        last_seen = int(s.get("last_seen") or 0)
        sid = s.get("id")
        servers.append({
            "id": sid,
            "name": s.get("name"),
            "key": s.get("key"),
            "enabled": bool(s.get("enabled", True)),
            "created_at": s.get("created_at"),
            "online": bool(s.get("online")),
            # None 表示从来没上报过 —— 界面要提示「密钥还没填进插件」
            "ever_reported": s.get("online") is not None,
            "last_seen": last_seen,
            "seen_ago": (now - last_seen) if last_seen else None,
            "status": status,
            # 双向桥的实时会话：有值说明插件 2.0 连上来了，能下发命令
            "bridge": _bridge.session_of(sid) if _bridge else None,
        })

    tickets = list(reversed(store.list_tickets()))   # 新的在前
    qq_connected = bool(_core and _core.qq_sync and _core.qq_sync.is_connected())

    return jsonify({
        "success": True,
        "servers": servers,
        "tickets": tickets,
        "settings": _bridge_cfg(),
        "qq_connected": qq_connected,
        "offline_after": _offline_after(),
        "bridge": _bridge.status() if _bridge else {"running": False, "servers": []},
    })


def api_bridge_restart():
    """改完桥的地址/端口后重启监听。"""
    global _bridge
    if _bridge is None:
        return jsonify({"success": False, "message": "双向桥未启用"}), 400
    host, port = _bridge_host(), _bridge_port()
    try:
        _core.call_in_loop(_bridge.restart(host=host, port=port),
                           timeout=15, what="重启 MC 桥")
    except Exception as e:
        return jsonify({"success": False,
                        "message": f"重启失败：{type(e).__name__}: {e}"}), 500
    return jsonify({"success": True, "message": f"双向桥已重启（{host}:{port}）"})


def api_bridge_players():
    """实时在线玩家（直接问服务器，不信缓存）。"""
    if _bridge is None:
        return jsonify({"success": False, "message": "双向桥未启用"}), 400
    sid = str(request.args.get("server_id") or "")
    if not _bridge.is_online(sid):
        return jsonify({"success": False, "message": "这台服务器不在线"}), 400
    try:
        lst = _core.call_in_loop(_bridge.player_list(sid), timeout=15, what="在线玩家")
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

    if "offline_after_seconds" in body:
        try:
            section["offline_after_seconds"] = max(30, int(body["offline_after_seconds"]))
        except (TypeError, ValueError):
            return jsonify({"success": False, "message": "离线判定秒数必须是数字"}), 400

    if "ticket_template" in body:
        template = str(body.get("ticket_template") or "").strip()
        section["ticket_template"] = template or DEFAULT_TEMPLATE

    if "ws_enabled" in body:
        section["ws_enabled"] = bool(body["ws_enabled"])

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

    # 改了监听地址/端口就顺手重启桥，否则「保存了但没生效」会让人以为改坏了
    if any(k in body for k in ("ws_host", "ws_port")) and _bridge is not None:
        try:
            _core.call_in_loop(_bridge.restart(host=_bridge_host(), port=_bridge_port()),
                               timeout=15, what="重启 MC 桥")
        except Exception as e:
            return jsonify({"success": True,
                            "message": f"设置已保存，但重启桥失败：{e}（可手动重启）"})
        return jsonify({"success": True, "message": "设置已保存，双向桥已按新地址重启"})

    return jsonify({"success": True, "message": "设置已保存"})


# ======================================================================
# 离线检测（跑在系统异步循环上）
# ======================================================================

async def _check_offline():
    # 插件卸载后这个循环还在（框架没有单任务取消），主动空转，别去碰已经换掉的模块
    if not _active:
        return

    timeout = _offline_after()
    notify = bool(_setting("notify_offline", True))
    group = _forward_group()

    # 双向桥连着的服务器不算「靠上报活着」—— 它们的心跳走 WS，不刷新 last_seen。
    # 不排除的话会误判离线（页面显示离线、还反复发离线通知）。
    live_ids = [s["server_id"] for s in (_bridge.sessions() if _bridge else [])]

    try:
        changed = await _core.run_blocking(store.mark_offline, timeout, live_ids)
    except Exception as e:
        _warn(f"离线检测失败: {e}")
        return

    if not changed or not notify or not group:
        return
    for server in changed:
        try:
            await _core.qq.send_group_msg(
                group, f"⚠️ 服务器「{server['name']}」已离线（超过 {timeout} 秒没有上报）")
        except Exception as e:
            _warn(f"离线通知发送失败: {e}")


# ======================================================================
# 生命周期
# ======================================================================

def init(api_obj, core_api_obj):
    global _core, _log, _config_path, _active, _bridge
    _core = core_api_obj
    _log = api_obj.get_Logger()
    _active = True

    # 面板的 `plugin_dir()` / `plugin_data_dir()` **只在 init 里能调**（它们依赖
    # 「当前正在加载的插件」这个线程局部变量）。模板包目录、出图落盘目录这些
    # 却是运行期才用的，所以这里抄一份绝对路径存进 ctx，之后一律走 ctx。
    core_ctx.bind_dirs(core_api_obj.plugin_dir(), core_api_obj.plugin_data_dir())
    _config_path = os.path.join(core_ctx.plugin_dir(), "config.json")

    store.bind(core_ctx.data_dir(),
               core_api_obj.load_json, core_api_obj.save_json)

    # ---- 数据库（玩家 / 社交账号 / 群组 / 配置） ----
    # 和 servers.json 分开：那边是「面板自己也要认的服务器清单」，格式不能动
    # （老插件还按它上报）；这边是我们接管 EasyBot 之后新增的业务数据。
    # 迁移**不自动跑**：那是一次写库上千行的操作，得由人在页面上点。
    db.bind(core_ctx.data_dir(), _log)

    # ---- 上报入口（密钥鉴权） ----
    # public=True：这两条走请求头里的 X-Windmoon-Key，不查面板登录态。
    # 不标的话 panel 的全局守卫会把游戏服务器挡在门外（它可没有面板账号）。
    # 双向桥上来之后这两条**依旧保留**：没升级插件的服务器还能用。
    api_obj.register_webpage(api_report, "/api/mc/report", methods=["POST"], public=True)
    api_obj.register_webpage(api_ticket, "/api/mc/ticket", methods=["POST"], public=True)

    # ---- 管理接口 ----
    # 不再另外挂管理员校验：panel 的全局守卫已经按「这个插件在不在你的名单里」
    # 拦过了。再叠一层 admin_guard 等于要求「既被授予了 mc_bridge、又得是管理员」，
    # 那管理员特意把 mc_bridge 勾给某个人就没意义了（页面能开、按钮全 403）。
    #
    # 老的两条上报入口和这一批管理接口分开注册：前者 public=True 走密钥鉴权，
    # 后者在 routes/ 里按模块自报（见 routes/__init__.py 的 ROUTES）。
    core_ctx.bind(core_api_obj, _log)
    count = register_routes(api_obj)
    route_count = count + 2

    # ---- 事件运行时（绑定/互通/命令/退群/群名片）----
    # 装配点在 core/runtime.py 里，这里只调一次。挂上之后全部行为都由事件驱动。
    listeners = runtime.install(core_api_obj)
    _log.info(f"mc_bridge 事件监听已注册（{listeners} 条）")

    # ---- 页面与侧边栏 ----
    # 页面清单、侧边栏树、"哪个页面用哪份 HTML" 全在 web/pages/__init__.py 里，
    # 这里只负责调一次注册 —— 新增页面不用再改本文件。
    pages.register(api_obj)

    # ---- 双向桥服务端 ----
    _bridge = BridgeServer(core_api_obj, _log,
                           host=_bridge_host(), port=_bridge_port())
    if _setting("ws_enabled", True) is not False:
        _bridge.start()
    else:
        _log.info("双向桥已在设置里关闭（MC 服务器 → 转发设置），只保留 HTTP 上报")

    # ---- 离线检测 ----
    core_api_obj.schedule_every(30, _check_offline, name="MC服务器离线检测")

    _log.info(f"mc_bridge 已加载（{route_count} 个接口）")
def main(api, core_api):
    # 一次性启动动作已经全在 init() 里做完了
    pass


def bridge_server():
    """当前的双向桥实例（没启用或已卸载时是 None）。

    routes/ 里也走这个函数，而不是自己 import 一个模块级变量 —— 桥在
    unload 时被置空、重启时是同一个对象，缓存引用迟早会指向已经关掉的实例。
    """
    return _bridge


def unload():
    global _active, _bridge
    _active = False
    # 监听器由框架按 owner 自动摘（core_api.on 记的就是本插件名），这里再明着
    # 摘一遍是给「热重载」兜底 —— 万一某条注册发生在插件上下文之外，它会活过重载，
    # 表现为同一条消息被处理两次。
    try:
        removed = runtime.uninstall(_core)
        if removed:
            _info(f"mc_bridge 摘掉 {removed} 条残留监听器")
    except Exception as e:
        _warn(f"摘监听器失败: {type(e).__name__}: {e}")
    if _bridge is not None:
        _bridge.stop()
        _bridge = None
    _info("mc_bridge 已卸载")


def _info(msg):
    if _log:
        _log.info(msg)


def _warn(msg):
    if _log:
        _log.warning(msg)
