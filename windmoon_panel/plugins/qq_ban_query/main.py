"""
封禁查询
========

`.封禁 <玩家名>` 查 LibertyBans 处罚记录，面板上还有一个查询页面。

**本插件持有 LibertyBans 集成**（`libertybans_query.py` + `libertybans_service.py`），
并在 init() 里把它注册成系统级全局配置，供 `qq_ban_feedback`（误封反馈）使用。
误封反馈在自己的 config.json 里声明了 `dependencies: ["qq_ban_query"]`，
框架保证本插件先加载后它才加载。

连接参数在本插件 config.json 的 `libertybans` 段（原来在 qqbot 的 config.json 里）。
"""

from datetime import datetime, timezone

from .libertybans_service import (
    LibertyBansDisabledError,
    query_bans,
    summarize_bans,
    serialize_ban,
    snapshot_ban,
    punishment_status,
    set_config as _lb_set_config,
    _close_cached_db,
)

_core = None
_log = None

FEATURE = "ban_query"
COMMAND = ".封禁"

# 供误封反馈插件通过 core_api.get_global_config 取用
SERVICE_KEY = "libertybans_service"

_TYPE_MAP = {
    "BAN": "🔨封禁", "MUTE": "🔇禁言",
    "WARN": "⚠️警告", "KICK": "👢踢出",
}


def _format_punishment(r) -> str:
    """格式化单条处罚记录为可读文本。"""
    t = _TYPE_MAP.get(r.type_name, r.type_name)
    status_code = punishment_status(r)
    now = datetime.now(timezone.utc)
    if status_code == "removed":
        status = "已撤销"
    elif status_code == "permanent":
        status = "永久"
    elif status_code == "active":
        remaining = r.end_time - now
        hours = int(remaining.total_seconds() // 3600)
        mins = int((remaining.total_seconds() % 3600) // 60)
        status = f"生效中({hours}h{mins}m)"
    else:
        status = "已过期"
    start = r.start_time.strftime("%m-%d %H:%M") if r.start_time else "?"
    end = r.end_time.strftime("%m-%d %H:%M") if r.end_time else "永久"
    op = r.operator_name or "Console"
    reason = r.reason or "无"
    if len(reason) > 30:
        reason = reason[:30] + "..."
    return f"{t} | {status}\n  原因: {reason}\n  操作者: {op} | {start} ~ {end}"


async def _handle_ban_query(ev):
    parts = ev.raw.strip().split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await _core.qq.send_group_msg(ev.gid, f"[CQ:at,qq={ev.uid}] 用法: .封禁 <玩家名>")
        return
    username = parts[1].strip()
    try:
        records = query_bans(username)
        active = [r for r in records if punishment_status(r) in ("active", "permanent")]
        stats = summarize_bans(records)
        if not records:
            await _core.qq.send_group_msg(
                ev.gid, f"[CQ:at,qq={ev.uid}] 未找到玩家 {username} 的封禁记录")
            return
        lines = [f"[CQ:at,qq={ev.uid}] 📋 {username} 的封禁记录 "
                 f"(共{stats['total']}条, 生效{stats['active']}条)"]
        if active:
            lines.append("\n🔴 当前生效:")
            for r in active[:5]:
                lines.append(_format_punishment(r))
        removed = [r for r in records if r.removed]
        if removed:
            lines.append(f"\n⚪ 已撤销: {len(removed)}条")
        expired = [r for r in records if punishment_status(r) == "expired"]
        if expired:
            lines.append(f"\n⚫ 已过期: {len(expired)}条")
        if len(active) > 5:
            lines.append(f"\n(当前生效仅显示前5条，共{len(active)}条)")
        await _core.qq.send_group_msg(ev.gid, "\n".join(lines))
    except LibertyBansDisabledError:
        await _core.qq.send_group_msg(
            ev.gid, f"[CQ:at,qq={ev.uid}] 封禁查询功能未启用")
    except Exception as e:
        _warn(f"封禁查询失败: {type(e).__name__}: {e}")
        await _core.qq.send_group_msg(ev.gid, f"[CQ:at,qq={ev.uid}] 查询失败: {e}")


def _register_page(api_obj):
    from .web.page import get_html

    def query_api():
        from flask import request, jsonify
        name = request.args.get("name", "").strip()
        if not name:
            return jsonify({"success": False, "msg": "请输入玩家名"})
        try:
            records = query_bans(name)
            result = [serialize_ban(r) for r in records[:50]]
            return jsonify({
                "success": True,
                "records": result,
                "stats": summarize_bans(records),
                "truncated": len(records) > len(result),
            })
        except LibertyBansDisabledError:
            return jsonify({"success": False, "msg": "LibertyBans 未启用"})
        except Exception as e:
            return jsonify({"success": False, "msg": f"查询失败: {e}"})

    api_obj.register_webpage(query_api, "/qq_ban_query/api/query", methods=["GET"])
    api_obj.register_AJAX_webpage(get_html(), "qq_ban_query_page")
    api_obj.register_sidebar("封禁查询", "fa-shield", "qq_ban_query_page")


def init(api_obj, core_api_obj):
    global _core, _log
    _core = core_api_obj
    _log = api_obj.get_Logger()

    lb_cfg = core_api_obj.plugin_config("libertybans")
    _lb_set_config(lb_cfg)
    _info(f"LibertyBans 配置已加载: enabled={lb_cfg.get('enabled')}, "
          f"host={lb_cfg.get('host')}")

    # 把 LibertyBans 集成暴露给依赖本插件的插件（目前是 qq_ban_feedback）。
    # 这是 core_api 的全局配置机制 —— 比再引一套服务注册表轻，
    # 而且是「谁依赖谁、加载顺序」由 config.json 的 dependencies 保证的。
    import sys
    core_api_obj.set_global_config(SERVICE_KEY, sys.modules[__name__])

    # 群聊控制已嵌入封禁查询管理页（web/page.py），不再生成独立页面 ——
    # 但 feature 仍然要登记，页面里那个「启用的群」块调的就是
    # /api/group_control/ban_query，不登记就一律 404「未注册的群聊控制功能」。
    core_api_obj.register_group_control(
        FEATURE, "封禁查询", "选择哪些群启用封禁查询", "fa-shield", page=False
    )

    _register_page(api_obj)

    @core_api_obj.on("qq.group_message")
    async def on_group_message(ev):
        if not ev.is_command(COMMAND):
            return
        if not core_api_obj.group_control.is_enabled(FEATURE, ev.gid):
            return
        await _handle_ban_query(ev)


def main(api, core_api):
    pass


def unload():
    # 查询失败不影响使用，但连接对象该还的还
    _close_cached_db()


def _info(msg):
    if _log:
        _log.info(msg)


def _warn(msg):
    if _log:
        _log.warning(msg)
