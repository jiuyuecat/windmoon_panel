"""
MC 服务器桥（mc_bridge）
========================

接住 Minecraft 服务器通过 WindmoonBridge 插件上报的东西，分两条路：

    状态上报  POST /api/mc/report   —— 在线人数 / TPS / MOTD，只留最新一份
    玩家工单  POST /api/mc/ticket   —— 存进面板，同时转发到 QQ 群

两个入口都用**服务器密钥**鉴权（请求头 X-Windmoon-Key），不走面板登录 ——
因为发请求的是游戏服务器上的插件，不是浏览器。密钥在面板「MC 服务器」页生成，
每台服务器一把，泄露只影响一台，随时可以重新生成。

管理接口挂在 /api/mc/admin/* 下，这些是给面板页面用的，走面板自己的管理员校验
（core_api.admin_guard），和上报接口是两套。

和老插件 WindmoonTicket 的区别：老插件自己直连 OneBot 往群里发，面板完全不经手；
现在先交给面板存档，再转发。好处是工单在面板里能查、能标记已处理，QQ 掉线也不会
把工单弄丢（面板会记下「转发失败」，回头可以手动补发）。
"""

import json
import os
import time
from datetime import datetime

from flask import request, jsonify

from . import store

# ---- 由 init() 注入 ----
_core = None
_log = None
_config_path = None
_active = False

FEATURE = "mc_bridge"
SIDEBAR_NAME = "MC 服务器"
SIDEBAR_ICON = "fa-server"
AJAX_PAGE = "mc_bridge_page"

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


# ======================================================================
# 上报入口（服务器密钥鉴权）
# ======================================================================

def _auth_server():
    key = (request.headers.get("X-Windmoon-Key") or "").strip()
    return store.find_by_key(key)


def _reject_bad_key():
    return jsonify({"success": False, "message": "服务器密钥无效、已停用或未登记"}), 401


def api_report():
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
        servers.append({
            "id": s.get("id"),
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
    })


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

    try:
        _save_bridge_cfg(section)
    except Exception as e:
        return jsonify({"success": False, "message": f"保存失败: {e}"}), 500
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

    try:
        changed = await _core.run_blocking(store.mark_offline, timeout)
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
    global _core, _log, _config_path, _active
    _core = core_api_obj
    _log = api_obj.get_Logger()
    _config_path = os.path.join(core_api_obj.plugin_dir(), "config.json")
    _active = True

    store.bind(core_api_obj.plugin_data_dir(),
               core_api_obj.load_json, core_api_obj.save_json)

    # ---- 上报入口（密钥鉴权） ----
    # public=True：这两条走请求头里的 X-Windmoon-Key，不查面板登录态。
    # 不标的话 panel 的全局守卫会把游戏服务器挡在门外（它可没有面板账号）。
    api_obj.register_webpage(api_report, "/api/mc/report", methods=["POST"], public=True)
    api_obj.register_webpage(api_ticket, "/api/mc/ticket", methods=["POST"], public=True)

    # ---- 管理接口 ----
    # 不再另外挂管理员校验：panel 的全局守卫已经按「这个插件在不在你的名单里」
    # 拦过了。再叠一层 admin_guard 等于要求「既被授予了 mc_bridge、又得是管理员」，
    # 那管理员特意把 mc_bridge 勾给某个人就没意义了（页面能开、按钮全 403）。
    api_obj.register_webpage(api_state, "/api/mc/admin/state", methods=["GET"])
    api_obj.register_webpage(api_server_add, "/api/mc/admin/server/add", methods=["POST"])
    api_obj.register_webpage(api_server_update, "/api/mc/admin/server/update", methods=["POST"])
    api_obj.register_webpage(api_server_delete, "/api/mc/admin/server/delete", methods=["POST"])
    api_obj.register_webpage(api_ticket_update, "/api/mc/admin/ticket/update", methods=["POST"])
    api_obj.register_webpage(api_ticket_delete, "/api/mc/admin/ticket/delete", methods=["POST"])
    api_obj.register_webpage(api_ticket_forward, "/api/mc/admin/ticket/forward", methods=["POST"])
    api_obj.register_webpage(api_tickets_clear, "/api/mc/admin/ticket/clear", methods=["POST"])
    api_obj.register_webpage(api_settings_save, "/api/mc/admin/settings", methods=["POST"])

    # ---- 页面 ----
    from .web.page import get_html
    api_obj.register_AJAX_webpage(get_html(), AJAX_PAGE)
    api_obj.register_sidebar(SIDEBAR_NAME, SIDEBAR_ICON, AJAX_PAGE)

    # ---- 离线检测 ----
    core_api_obj.schedule_every(30, _check_offline, name="MC服务器离线检测")

    _log.info("mc_bridge 已加载")


def main(api, core_api):
    # 一次性启动动作已经全在 init() 里做完了
    pass


def unload():
    global _active
    _active = False
    _info("mc_bridge 已卸载")


def _info(msg):
    if _log:
        _log.info(msg)


def _warn(msg):
    if _log:
        _log.warning(msg)
