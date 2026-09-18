"""
误封反馈
========

`.误封反馈 <玩家名>` 提交误封申诉（会把当前的生效封禁快照一起存下来），
面板上有一个处理页面可以标记「已解决」。

**依赖 `qq_ban_query`** —— 本插件复用它持有的 LibertyBans 集成，不去重复实现
一份数据库查询层。依赖关系写在 config.json 的 `dependencies` 里，框架的拓扑排序
保证 qq_ban_query 先加载；级联重载也会带着本插件一起重载。

服务是通过 `core_api.get_global_config("libertybans_service")` 取的 ——
这是 core_api 自带的全局配置机制，比再引一套服务注册表轻。
"""

import os
import time

_core = None
_log = None
_DATA = None

FEATURE = "ban_feedback"
COMMAND = ".误封反馈"
SERVICE_KEY = "libertybans_service"

# 从 qq_ban_query 取来的 LibertyBans 接口
_query_bans = None
_snapshot_ban = None
_LibertyBansDisabledError = None


def _records_path() -> str:
    return os.path.join(_DATA, "ban_feedback.json")


def _load_records() -> dict:
    data = _core.load_json(_records_path(), {"records": []})
    if not isinstance(data, dict) or not isinstance(data.get("records"), list):
        return {"records": []}
    return data


def _next_id(records) -> int:
    """
    下一个反馈编号。

    原实现用 `len(records) + 1` —— 记录被删过之后会算出已存在的编号，
    而页面是按 id 定位记录的，撞号会导致「解决了一条，另一条也跟着变了」。
    改成取最大值 +1。
    """
    return max((int(r.get("id", 0)) for r in records), default=0) + 1


async def _handle_submit(ev):
    parts = ev.raw.strip().split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await _core.qq.send_group_msg(
            ev.gid, f"[CQ:at,qq={ev.uid}] 用法: .误封反馈 <玩家名>")
        return

    username = parts[1].strip()
    try:
        active = _query_bans(username, active_only=True)
    except _LibertyBansDisabledError:
        await _core.qq.send_group_msg(
            ev.gid, f"[CQ:at,qq={ev.uid}] 误封反馈功能未启用")
        return
    except Exception as e:
        _warn(f"查询当前封禁失败: {type(e).__name__}: {e}")
        await _core.qq.send_group_msg(
            ev.gid, f"[CQ:at,qq={ev.uid}] 查询当前封禁失败: {e}")
        return

    bans_snapshot = [_snapshot_ban(r) for r in active]
    data = _load_records()
    fb_id = _next_id(data["records"])
    data["records"].append({
        "id": fb_id,
        "player_name": username,
        "qq": ev.uid,
        "gid": ev.gid,
        "time": int(time.time()),
        "bans_snapshot": bans_snapshot,
        "resolved": False,
        "resolve_result": "",
        "resolved_at": None,
    })
    if not _core.save_json(_records_path(), data):
        _error("误封反馈写入失败（磁盘/权限问题？）")
        await _core.qq.send_group_msg(
            ev.gid, f"[CQ:at,qq={ev.uid}] 反馈保存失败，请联系管理员检查日志")
        return

    ban_info = ""
    if bans_snapshot:
        ban_info = f"\n当前生效封禁 {len(bans_snapshot)} 条:\n"
        for b in bans_snapshot[:3]:
            ban_info += f"  • {b['type']}: {b['reason'] or '无原因'}\n"

    await _core.qq.send_group_msg(
        ev.gid,
        f"[CQ:at,qq={ev.uid}] ✅ 误封反馈已提交\n"
        f"玩家: {username}\n"
        f"反馈编号: #{fb_id}"
        f"{ban_info}"
        f"管理员将在后台处理您的反馈")


def _register_page(api_obj):
    from flask import request, jsonify
    from .web.page import get_html

    def records_api():
        return jsonify({"records": _load_records().get("records", [])})

    def resolve_api():
        payload = request.get_json(force=True, silent=True) or {}
        try:
            fb_id = int(payload.get("id", 0))
        except (TypeError, ValueError):
            return jsonify({"success": False, "msg": "反馈编号不合法"})
        result_text = str(payload.get("result", "")).strip()
        if not result_text:
            return jsonify({"success": False, "msg": "请输入解决结果"})

        data = _load_records()
        for r in data.get("records", []):
            if r.get("id") == fb_id:
                r["resolved"] = True
                r["resolve_result"] = result_text
                r["resolved_at"] = int(time.time())
                break
        else:
            return jsonify({"success": False, "msg": "未找到该反馈记录"})

        if not _core.save_json(_records_path(), data):
            return jsonify({"success": False, "msg": "保存失败，请检查服务端日志"})
        return jsonify({"success": True, "msg": "已标记为已解决"})

    api_obj.register_webpage(records_api, "/qq_ban_feedback/api/records", methods=["GET"])
    api_obj.register_webpage(resolve_api, "/qq_ban_feedback/api/resolve", methods=["POST"])
    api_obj.register_AJAX_webpage(get_html(), "qq_ban_feedback_page")
    api_obj.register_sidebar("误封反馈", "fa-exclamation-circle", "qq_ban_feedback_page")


def init(api_obj, core_api_obj):
    global _core, _log, _DATA
    global _query_bans, _snapshot_ban, _LibertyBansDisabledError

    _core = core_api_obj
    _log = api_obj.get_Logger()
    _DATA = core_api_obj.plugin_data_dir()

    svc = core_api_obj.get_global_config(SERVICE_KEY)
    if svc is None:
        # 依赖没加载成功。与其带着一堆 None 跑起来、等到用户发命令才 TypeError，
        # 不如现在就把话说清楚。
        raise RuntimeError(
            f"取不到 {SERVICE_KEY} —— 依赖的 qq_ban_query 没有加载成功。"
            f"请先检查 qq_ban_query 是否启用、日志里有没有它的报错。"
        )
    _query_bans = svc.query_bans
    _snapshot_ban = svc.snapshot_ban
    _LibertyBansDisabledError = svc.LibertyBansDisabledError

    # 群聊控制已嵌入误封反馈管理页（web/page.py），不再生成独立页面 ——
    # 但 feature 仍然要登记，页面里那个「启用的群」块调的就是
    # /api/group_control/ban_feedback，不登记就一律 404「未注册的群聊控制功能」。
    core_api_obj.register_group_control(
        FEATURE, "误封反馈", "选择哪些群启用误封反馈", "fa-exclamation-circle", page=False
    )

    _register_page(api_obj)

    @core_api_obj.on("qq.group_message")
    async def on_group_message(ev):
        if not ev.is_command(COMMAND):
            return
        if not core_api_obj.group_control.is_enabled(FEATURE, ev.gid):
            return
        await _handle_submit(ev)


def main(api, core_api):
    pass


def unload():
    pass


def _warn(msg):
    if _log:
        _log.warning(msg)


def _error(msg):
    if _log:
        _log.error(msg)
