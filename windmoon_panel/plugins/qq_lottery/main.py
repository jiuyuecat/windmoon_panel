"""
群彩票
======

`.买彩票` / `.我的彩票` / `.开奖记录` / `.彩票帮助`，定时开奖并发放奖励；
面板上有一个管理页面（改开关、间隔、预设号码、撤销奖品）。

三个要注意的地方：

1. **每条消息都要计一次数**（购票门槛）。所以迁移期间不能让 qqbot 和本插件
   同时跑 —— 每条消息会被计两次，门槛提前一半达标。

2. **奖励是跨功能的东西**：一等奖的「免死金牌」被违禁检测消费，二等奖的
   「漂流瓶VIP」被漂流瓶消费。本插件通过 `core_api` 的全局配置把它们暴露出去
   （key = `lottery_rewards`），消费方从那里取。

3. **期数和票存在 data/lottery_state.json**，迁移必须原样搬过来，否则用户
   手里的票就没了。
"""

import os
import sys
import time

from . import lottery

_core = None
_log = None
_CONFIG_PATH = None

FEATURE = "lottery"
REWARDS_KEY = "lottery_rewards"      # 供违禁检测 / 漂流瓶取奖励接口

CMD_BUY = ".买彩票"
CMD_MINE = ".我的彩票"
CMD_RESULT = ".开奖记录"
CMD_HELP = ".彩票帮助"

# 调试指令（管理员）
DEV_BUY = ".DEV.买彩票"
DEV_DRAW = ".DEV.开奖"
DEV_NEW = ".DEV.新一期"


def _is_admin(ev) -> bool:
    sender = ev.data.get("sender") if isinstance(ev.data, dict) else None
    sender = sender if isinstance(sender, dict) else {}
    return sender.get("role") in ("owner", "admin")


async def _on_group_message(ev):
    """每条消息计一次数（购票门槛）。"""
    if not _core.group_control.is_enabled(FEATURE, ev.gid):
        return
    try:
        lottery.count_message(ev.uid, ev.cmd)
    except Exception as e:
        _warn(f"彩票消息计数失败: {type(e).__name__}: {e}")


async def _on_lottery_cmd(ev):
    if not _core.group_control.is_enabled(FEATURE, ev.gid):
        return
    if ev.is_command(CMD_BUY):
        await lottery.handle_buy(ev.uid, ev.gid)
    elif ev.is_command(CMD_MINE):
        await lottery.handle_my_tickets(ev.uid, ev.gid)
    elif ev.is_command(CMD_RESULT):
        await lottery.handle_lottery_result(ev.uid, ev.gid)
    elif ev.is_command(CMD_HELP):
        await lottery.handle_lottery_help(ev.uid, ev.gid)


async def _on_dev_cmd(ev):
    """`.DEV.*` 调试指令（管理员）。原来挂在 qqbot 的调试入口上，跟着彩票走。"""
    if not _is_admin(ev):
        await _core.qq.send_group_msg(ev.gid, f"[CQ:at,qq={ev.uid}] 你没有权限使用该指令")
        return

    if ev.is_command(DEV_BUY):
        result = lottery.dev_buy_ticket(ev.uid, ev.gid)
        await _core.qq.send_group_msg(ev.gid, f"[CQ:at,qq={ev.uid}] {result['msg']}")
        return

    if ev.is_command(DEV_NEW):
        rid = lottery.new_round()
        await _core.qq.send_group_msg(ev.gid, f"[CQ:at,qq={ev.uid}] ✅ 已开启第 {rid} 期彩票")
        return

    if ev.is_command(DEV_DRAW):
        lc = lottery.get_lottery_config()
        result = lottery.draw(lc)
        if not result["ok"]:
            await _core.qq.send_group_msg(ev.gid, f"[CQ:at,qq={ev.uid}] {result['msg']}")
            return
        drawn_nums = result["drawn_nums"]
        nums_str = " ".join(f"[{n:02d}]" for n in drawn_nums)
        prize_map = {"first": "🥇一等", "second": "🥈二等", "third": "🥉三等"}
        lines = [f"[CQ:at,qq={ev.uid}] 🎰 手动开奖\n号码: {nums_str}\n"
                 f"共 {result['total_tickets']} 张彩票"]
        for key, label in prize_map.items():
            winners = result["results"].get(key, [])
            if winners:
                lines.append(f"{label}: " + ", ".join(str(w["uid"]) for w in winners))
            else:
                lines.append(f"{label}: 无人中奖")
        for prize_key in ("first", "second", "third"):
            for t in result["results"].get(prize_key, []):
                lottery.grant_prize(t["uid"], prize_key)
        lottery.new_round()
        await _core.qq.send_group_msg(ev.gid, "\n".join(lines))


def _register_page(api_obj):
    from flask import request, jsonify
    from .web.page import get_html

    def state_api():
        data = lottery.admin_get_full_state()
        data["rewards"] = lottery.admin_get_all_rewards()
        return jsonify(data)

    def toggle_api():
        payload = request.get_json(force=True, silent=True) or {}
        return jsonify(lottery.set_enabled(bool(payload.get("enabled", True))))

    def interval_api():
        payload = request.get_json(force=True, silent=True) or {}
        try:
            return jsonify(lottery.set_interval(int(payload.get("days", 1))))
        except (TypeError, ValueError) as e:
            return jsonify({"ok": False, "msg": str(e)})

    def set_nums_api():
        payload = request.get_json(force=True, silent=True) or {}
        return jsonify(lottery.admin_set_next_nums(payload.get("nums", [])))

    def clear_nums_api():
        return jsonify(lottery.admin_clear_next_nums())

    def draw_api():
        lc = lottery.get_lottery_config()
        result = lottery.draw(lc)
        if result.get("ok"):
            for prize_key in ("first", "second", "third"):
                for t in result["results"].get(prize_key, []):
                    lottery.grant_prize(t["uid"], prize_key)
            lottery.new_round()
        return jsonify(result)

    def del_reward_api():
        payload = request.get_json(force=True, silent=True) or {}
        try:
            return jsonify(lottery.admin_delete_reward(int(payload.get("idx", -1))))
        except (TypeError, ValueError) as e:
            return jsonify({"ok": False, "msg": str(e)})

    routes = [
        (state_api, "/qq_lottery/api/admin", ["GET"]),
        (toggle_api, "/qq_lottery/api/admin/toggle", ["POST"]),
        (interval_api, "/qq_lottery/api/admin/interval", ["POST"]),
        (set_nums_api, "/qq_lottery/api/admin/set_nums", ["POST"]),
        (clear_nums_api, "/qq_lottery/api/admin/clear_nums", ["POST"]),
        (draw_api, "/qq_lottery/api/admin/draw", ["POST"]),
        (del_reward_api, "/qq_lottery/api/admin/delete_reward", ["POST"]),
    ]
    for view, path, methods in routes:
        api_obj.register_webpage(view, path, methods=methods)

    api_obj.register_AJAX_webpage(get_html(), "qq_lottery_page")
    api_obj.register_sidebar("彩票管理", "fa-ticket", "qq_lottery_page")


def init(api_obj, core_api_obj):
    global _core, _log, _CONFIG_PATH
    _core = core_api_obj
    _log = api_obj.get_Logger()
    _CONFIG_PATH = os.path.join(core_api_obj.plugin_dir(), "config.json")

    lottery.set_core(core_api_obj, _CONFIG_PATH)

    # 把奖励接口暴露出去：违禁检测查「免死金牌」、漂流瓶查「漂流瓶VIP」都从这里取
    core_api_obj.set_global_config(REWARDS_KEY, lottery)

    # 群聊控制不再用 register_group_control() 生成独立页面，
    # 而是嵌入了 web/page.py 的彩票管理页里（调 /api/group_control/lottery 这个系统级 API）。
    # 这样侧边栏只有一个「彩票管理」入口，群勾选直接在管理页里操作。
    # 但 feature 仍然要登记 —— 登记的是「有没有 lottery 这个功能」，
    # 不登记的话读写接口一律 404「未注册的群聊控制功能: lottery」。
    core_api_obj.register_group_control(
        FEATURE, "彩票", "选择哪些群启用彩票", "fa-ticket", page=False
    )

    _register_page(api_obj)

    @core_api_obj.on("qq.group_message")
    async def on_group_message(ev):
        await _on_group_message(ev)

    @core_api_obj.on("qq.group_message")
    async def on_lottery_cmd(ev):
        if ev.is_command(CMD_BUY) or ev.is_command(CMD_MINE) \
                or ev.is_command(CMD_RESULT) or ev.is_command(CMD_HELP):
            await _on_lottery_cmd(ev)

    @core_api_obj.on("qq.group_message")
    async def on_dev_cmd(ev):
        if ev.is_command(DEV_BUY) or ev.is_command(DEV_DRAW) or ev.is_command(DEV_NEW):
            await _on_dev_cmd(ev)

    # ---- 启动准备 ----
    # 回灌当天消息计数，避免重启丢进度（与彩票是否启用无关）
    try:
        lottery.load_msg_counts()
    except Exception as e:
        _warn(f"回灌消息计数失败: {e}")

    lc = lottery.get_lottery_config()

    if lc.get("enabled", True):
        try:
            lottery.ensure_round()
        except Exception as e:
            _warn(f"确保期数失败: {e}")
        try:
            draw_hour = int(lc.get("draw_hour", 21))
        except (TypeError, ValueError):
            draw_hour = 21
        core_api_obj.schedule_daily(draw_hour, lottery.draw_once, name="彩票每日开奖")
        _info(f"彩票每日开奖已定在 {draw_hour}:00")

    # 自动点赞是每天固定 10 点，和开奖时间无关，所以单独排
    core_api_obj.schedule_daily(10, lottery.auto_like_once, name="彩票自动点赞")

    # 消息计数定时落盘（无论彩票是否启用都要跑，否则内存里的计数永远丢）
    core_api_obj.schedule_every(300, lottery.flush_msg_counts, name="彩票计数落盘")


def main(api, core_api):
    pass


def unload():
    try:
        lottery.flush_msg_counts()
    except Exception as e:
        _warn(f"卸载时落盘消息计数失败: {e}")


def _info(msg):
    if _log:
        _log.info(msg)


def _warn(msg):
    if _log:
        _log.warning(msg)
