import os
import random
import time
import json
import asyncio
import logging
from datetime import datetime, date

# 由插件 init() 注入。本模块只做彩票本身，不去够别人的全局状态 ——
# 原来它直接读 configq（qqbot 的配置）和 utils（发消息 / 点赞）。
_core = None
_config_path = None


def set_core(core_api, config_path: str = None) -> None:
    global _core, _config_path
    _core = core_api
    if config_path:
        _config_path = config_path

logger = logging.getLogger(__name__)

PD = os.path.dirname(os.path.abspath(__file__))  # 插件根目录（本文件就在插件根）
_MSG_COUNT_PATH = os.path.join(PD, "data", "lottery_msgcount.json")
_LOTTERY_PATH = os.path.join(PD, "data", "lottery_state.json")

# ---- 默认配置 ----
_DEFAULT_CFG = {
    "enabled": True,
    "msg_threshold": 30,
    "num_count": 5,
    "num_range": 25,
    "draw_hour": 21,
    "draw_interval_days": 1,
    "max_tickets": 1,
}

def _lc():
    """当前配置。每次都重读文件 —— 面板上的彩票管理页随时会改它。"""
    if _core is None or not _config_path:
        return dict(_DEFAULT_CFG)
    data = _core.load_json(_config_path, {})
    section = data.get("lottery") if isinstance(data, dict) else None
    return {**_DEFAULT_CFG, **(section if isinstance(section, dict) else {})}

def _load_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default

def _save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


# ================================================================
#  消息计数（反刷屏）
# ================================================================
_msg_cache = {}       # {"YYYY-MM-DD": {"uid_str": count}}
_msg_minute = {}      # {"uid_str": {"minute_ts": count}}   每分钟计数
_msg_recent = {}      # {"uid_str": {"text": last_ts}}       去重
_MIN_LEN = 3
_PER_MINUTE_CAP = 5
_DEDUP_WINDOW = 300   # 5分钟

def _ensure_msg_cache():
    today = date.today().isoformat()
    if today not in _msg_cache:
        _msg_cache.clear()
        _msg_cache[today] = {}
        # 换天时一并清理反刷屏字典，避免随历史用户数无界增长（慢泄漏）
        _msg_minute.clear()
        _msg_recent.clear()

def _cleanup_msg_rate(uid_s, now):
    """清理过期的限速状态"""
    entry = _msg_minute.get(uid_s)
    if entry:
        cur_min = int(now // 60)
        if entry.get("minute") != cur_min:
            _msg_minute[uid_s] = {"minute": cur_min, "count": 0}
    recent = _msg_recent.get(uid_s)
    if recent:
        expired = [t for t, ts in recent.items() if now - ts > _DEDUP_WINDOW]
        for t in expired:
            del recent[t]

def count_message(uid: int, text: str = ""):
    """带反刷屏的消息计数，返回是否计入"""
    # 指令消息不计数
    if text.startswith("."):
        return False
    # 短消息不计数
    if len(text.strip()) <= _MIN_LEN:
        return False
    now = int(time.time())
    uid_s = str(uid)
    _ensure_msg_cache()
    _cleanup_msg_rate(uid_s, now)
    # 每分钟上限
    minute_entry = _msg_minute.get(uid_s)
    if not minute_entry:
        minute_entry = {"minute": int(now // 60), "count": 0}
        _msg_minute[uid_s] = minute_entry
    cur_min = int(now // 60)
    if minute_entry.get("minute") != cur_min:
        minute_entry["minute"] = cur_min
        minute_entry["count"] = 0
    if minute_entry["count"] >= _PER_MINUTE_CAP:
        return False
    # 去重
    recent = _msg_recent.get(uid_s, {})
    norm = text.strip().upper()
    if norm in recent and now - recent[norm] < _DEDUP_WINDOW:
        return False
    recent[norm] = now
    _msg_recent[uid_s] = recent
    minute_entry["count"] += 1
    # 计入
    today = date.today().isoformat()
    d = _msg_cache[today]
    d[uid_s] = d.get(uid_s, 0) + 1
    return True

def get_msg_count(uid: int) -> int:
    _ensure_msg_cache()
    today = date.today().isoformat()
    return _msg_cache.get(today, {}).get(str(uid), 0)

def flush_msg_counts():
    today = date.today().isoformat()
    _ensure_msg_cache()
    _save_json(_MSG_COUNT_PATH, {today: _msg_cache.get(today, {})})

def load_msg_counts():
    """启动时回灌当天消息计数，避免重启丢当天进度（跨天的旧数据自动忽略）。"""
    data = _load_json(_MSG_COUNT_PATH, {})
    today = date.today().isoformat()
    if isinstance(data, dict) and isinstance(data.get(today), dict):
        _msg_cache.clear()
        _msg_cache[today] = dict(data[today])
        logger.info(f"已回灌当天彩票消息计数 {len(_msg_cache[today])} 个用户")


# ================================================================
#  彩票状态
# ================================================================
def _load_state():
    return _load_json(_LOTTERY_PATH, {"current_round": 0, "rounds": []})

def _save_state(state):
    _save_json(_LOTTERY_PATH, state)

def _get_round(state, rid=None):
    if rid is None:
        rid = state.get("current_round", 0)
    for r in state.get("rounds", []):
        if r["id"] == rid:
            return r
    return None

def _today_str():
    return date.today().isoformat()


# ================================================================
#  核心逻辑
# ================================================================
def can_buy(uid: int) -> tuple:
    """返回 (can: bool, reason: str)"""
    lc = _lc()
    if not lc["enabled"]:
        return False, "彩票功能未启用"
    if get_msg_count(uid) < lc["msg_threshold"]:
        return False, f"今日消息不足 {lc['msg_threshold']} 条（当前 {get_msg_count(uid)} 条）"
    state = _load_state()
    rnd = _get_round(state)
    if not rnd or rnd.get("drawn"):
        return False, "当前未在售票期，请等待下一期开奖"
    uid_s = str(uid)
    my_tickets = [t for t in rnd.get("tickets", []) if str(t["uid"]) == uid_s]
    if len(my_tickets) >= lc["max_tickets"]:
        return False, f"每人每期限购 {lc['max_tickets']} 张"
    return True, ""

def buy_ticket(uid: int, gid: int) -> dict:
    """购买彩票，返回 {"ok": bool, "msg": str, "ticket": list|None}"""
    ok, reason = can_buy(uid)
    if not ok:
        return {"ok": False, "msg": reason, "ticket": None}
    lc = _lc()
    state = _load_state()
    rnd = _get_round(state)
    nums = sorted(random.sample(range(1, lc["num_range"] + 1), lc["num_count"]))
    ticket = {
        "uid": uid,
        "gid": gid,
        "nums": nums,
        "bought_at": int(time.time()),
        "prize": None,
        "matches": 0,
    }
    rnd.setdefault("tickets", []).append(ticket)
    _save_state(state)
    nums_str = " ".join(f"[{n:02d}]" for n in nums)
    return {"ok": True, "msg": f"🎫 购买成功！你的号码: {nums_str}", "ticket": nums}

def dev_buy_ticket(uid: int, gid: int) -> dict:
    """Dev调试用：跳过消息计数检查直接购买彩票"""
    lc = _lc()
    state = _load_state()
    rnd = _get_round(state)
    if not rnd or rnd.get("drawn"):
        return {"ok": False, "msg": "当前未在售票期，请先执行 .Dev.新一期"}
    nums = sorted(random.sample(range(1, lc["num_range"] + 1), lc["num_count"]))
    ticket = {
        "uid": uid,
        "gid": gid,
        "nums": nums,
        "bought_at": int(time.time()),
        "prize": None,
        "matches": 0,
    }
    rnd.setdefault("tickets", []).append(ticket)
    _save_state(state)
    nums_str = " ".join(f"[{n:02d}]" for n in nums)
    return {"ok": True, "msg": f"🎫 [Dev] 购买成功！号码: {nums_str}", "ticket": nums}


def get_my_tickets(uid: int) -> list:
    state = _load_state()
    rnd = _get_round(state)
    if not rnd:
        return []
    return [t for t in rnd.get("tickets", []) if t["uid"] == uid]

def get_current_info() -> dict:
    state = _load_state()
    rnd = _get_round(state)
    if not rnd:
        return {"round": 0, "drawn": True, "tickets": 0, "draw_date": None}
    return {
        "round": rnd["id"],
        "drawn": rnd.get("drawn", False),
        "tickets": len(rnd.get("tickets", [])),
        "draw_date": rnd.get("draw_date"),
        "drawn_nums": rnd.get("drawn_nums"),
    }

def draw(lc=None) -> dict:
    """执行开奖，返回开奖结果 dict"""
    if lc is None:
        lc = _lc()
    state = _load_state()
    rnd = _get_round(state)
    if not rnd or rnd.get("drawn"):
        return {"ok": False, "msg": "没有可开奖的期数"}
    # 支持管理员预设号码
    if rnd.get("forced_nums"):
        drawn_nums = sorted(rnd.pop("forced_nums"))
    else:
        drawn_nums = sorted(random.sample(range(1, lc["num_range"] + 1), lc["num_count"]))
    rnd["drawn"] = True
    rnd["drawn_at"] = int(time.time())
    rnd["drawn_nums"] = drawn_nums
    rnd["draw_date"] = _today_str()

    results = {"first": [], "second": [], "third": [], "none": []}
    for t in rnd.get("tickets", []):
        matches = len(set(t["nums"]) & set(drawn_nums))
        t["matches"] = matches
        if matches >= 4:
            t["prize"] = "first"
            results["first"].append(t)
        elif matches >= 3:
            t["prize"] = "second"
            results["second"].append(t)
        elif matches >= 2:
            t["prize"] = "third"
            results["third"].append(t)
        else:
            t["prize"] = "none"
            results["none"].append(t)
    _save_state(state)
    return {"ok": True, "drawn_nums": drawn_nums, "results": results, "total_tickets": len(rnd.get("tickets", []))}

def new_round():
    state = _load_state()
    new_id = state.get("current_round", 0) + 1
    state["current_round"] = new_id
    state.setdefault("rounds", []).append({
        "id": new_id,
        "created_at": int(time.time()),
        "drawn": False,
        "tickets": [],
    })
    # 只保留最近 30 期
    if len(state["rounds"]) > 30:
        state["rounds"] = state["rounds"][-30:]
    _save_state(state)
    return new_id

def ensure_round():
    """确保当前有一期在售，没有则创建"""
    state = _load_state()
    rnd = _get_round(state)
    if not rnd or rnd.get("drawn"):
        return new_round()
    return rnd["id"]


# ================================================================
#  奖励查询与兑现
# ================================================================
def _rewards_path():
    return os.path.join(PD, "data", "lottery_rewards.json")

def load_rewards():
    return _load_json(_rewards_path(), {"records": []})

def save_rewards(data):
    _save_json(_rewards_path(), data)

def get_active_rewards(uid: int) -> list:
    """获取用户当前有效的奖励"""
    data = load_rewards()
    now = int(time.time())
    active = []
    for r in data.get("records", []):
        if r["uid"] == uid and r.get("expires_at", 0) > now and not r.get("used_up"):
            active.append(r)
    return active

def has_reward(uid: int, reward_type: str) -> bool:
    return any(r["type"] == reward_type for r in get_active_rewards(uid))

def use_reward(uid: int, reward_type: str) -> bool:
    """消耗一次性的奖励，返回是否成功"""
    data = load_rewards()
    now = int(time.time())
    for r in data.get("records", []):
        if r["uid"] == uid and r["type"] == reward_type and r.get("expires_at", 0) > now and not r.get("used_up"):
            r["used_up"] = True
            save_rewards(data)
            return True
    return False

def grant_prize(uid: int, prize: str):
    """发放奖励"""
    data = load_rewards()
    now = int(time.time())
    if prize == "first":
        data.setdefault("records", []).append({
            "uid": uid, "type": "forbidden_pass",
            "expires_at": now + 7 * 86400,
            "granted_at": now, "uses_left": 1, "used_up": False,
        })
    elif prize == "second":
        data.setdefault("records", []).append({
            "uid": uid, "type": "bottle_vip",
            "expires_at": now + 3 * 86400,
            "granted_at": now, "used_up": False,
        })
    elif prize == "third":
        data.setdefault("records", []).append({
            "uid": uid, "type": "auto_like",
            "expires_at": now + 2 * 86400,
            "granted_at": now, "used_up": False,
        })
    save_rewards(data)

def get_lottery_config() -> dict:
    return _lc()

def _save_config_field(key, value):
    """写入单个配置字段到本插件的 config.json（原子写，别的段原样保留）。"""
    if _core is None or not _config_path:
        return {"ok": False, "msg": "插件尚未初始化"}
    full = _core.load_json(_config_path, {})
    if not isinstance(full, dict):
        full = {}
    lt = full.get("lottery")
    if not isinstance(lt, dict):
        lt = {}
    lt[key] = value
    full["lottery"] = lt
    if not _core.save_json(_config_path, full):
        return {"ok": False, "msg": "写入失败，请检查插件配置文件的属主/权限"}
    return {"ok": True}

def set_enabled(enabled: bool) -> dict:
    result = _save_config_field("enabled", bool(enabled))
    result["msg"] = f"彩票功能已{'开启' if enabled else '关闭'}"
    return result

def set_interval(days: int) -> dict:
    days = max(1, min(30, int(days)))
    result = _save_config_field("draw_interval_days", days)
    result["msg"] = f"开奖间隔已设为每 {days} 天"
    return result


# ================================================================
#  管理面板 API 辅助
# ================================================================
def admin_get_full_state() -> dict:
    """管理面板用：返回当前期 + 最近已开奖期 + 消息计数"""
    state = _load_state()
    lc = _lc()
    current = _get_round(state)
    drawn_rounds = [r for r in state.get("rounds", []) if r.get("drawn")]
    last_drawn = drawn_rounds[-1] if drawn_rounds else None
    # 今天消息计数
    _ensure_msg_cache()
    today = date.today().isoformat()
    msg_counts = _msg_cache.get(today, {})
    return {
        "config": lc,
        "current_round": current,
        "last_drawn": last_drawn,
        "msg_counts": msg_counts,
        "total_users_today": len(msg_counts),
    }

def admin_set_next_nums(nums: list) -> dict:
    """管理面板用：修改当前期的开奖号码（预设）"""
    state = _load_state()
    rnd = _get_round(state)
    if not rnd:
        return {"ok": False, "msg": "没有在售期数"}
    if rnd.get("drawn"):
        return {"ok": False, "msg": "当前期已开奖，无法修改"}
    lc = _lc()
    if len(nums) != lc["num_count"]:
        return {"ok": False, "msg": f"需要 {lc['num_count']} 个号码"}
    for n in nums:
        if not (1 <= n <= lc["num_range"]):
            return {"ok": False, "msg": f"号码 {n} 超出范围 1-{lc['num_range']}"}
    if len(set(nums)) != len(nums):
        return {"ok": False, "msg": "号码不能重复"}
    rnd["forced_nums"] = sorted(nums)
    _save_state(state)
    return {"ok": True, "msg": "预设号码已保存"}

def admin_clear_next_nums() -> dict:
    """清除预设号码，恢复随机开奖"""
    state = _load_state()
    rnd = _get_round(state)
    if not rnd:
        return {"ok": False, "msg": "没有在售期数"}
    rnd.pop("forced_nums", None)
    _save_state(state)
    return {"ok": True, "msg": "已恢复随机开奖"}

def admin_get_all_rewards() -> list:
    data = load_rewards()
    now = int(time.time())
    result = []
    for i, r in enumerate(data.get("records", [])):
        result.append({
            "idx": i,
            "uid": r["uid"],
            "type": r["type"],
            "granted_at": r.get("granted_at"),
            "expires_at": r.get("expires_at"),
            "active": r.get("expires_at", 0) > now and not r.get("used_up"),
            "used_up": r.get("used_up", False),
            "nickname": r.get("nickname", ""),
        })
    return result

def admin_delete_reward(idx: int) -> dict:
    data = load_rewards()
    records = data.get("records", [])
    if idx < 0 or idx >= len(records):
        return {"ok": False, "msg": "索引无效"}
    removed = records.pop(idx)
    save_rewards(data)
    # 只列真实会发放的类型。原本这里还有个 "nickname"（特等奖），
    # 但全代码库没有任何地方 grant 过它，只是块显示用的死映射，已删。
    type_names = {"forbidden_pass": "一等奖", "bottle_vip": "二等奖", "auto_like": "三等奖"}
    return {"ok": True, "msg": f"已撤销 {type_names.get(removed['type'], removed['type'])} (用户 {removed['uid']})"}


# ================================================================
#  指令处理（供 main.py 调用）
# ================================================================
async def handle_buy(uid: int, gid: int):
    result = buy_ticket(uid, gid)
    await _core.qq.send_group_msg(gid, f"[CQ:at,qq={uid}] {result['msg']}")

async def handle_my_tickets(uid: int, gid: int):
    tickets = get_my_tickets(uid)
    lc = _lc()
    rnd_info = get_current_info()
    if not tickets:
        await _core.qq.send_group_msg(gid, f"[CQ:at,qq={uid}] 你本期还没有彩票\n今日消息: {get_msg_count(uid)}/{lc['msg_threshold']} 条")
        return
    lines = [f"[CQ:at,qq={uid}] 🎫 你的彩票（第 {rnd_info['round']} 期）"]
    for i, t in enumerate(tickets, 1):
        nums_str = " ".join(f"[{n:02d}]" for n in t["nums"])
        if t.get("prize") and rnd_info.get("drawn"):
            prize_map = {"first": "🥇一等", "second": "🥈二等", "third": "🥉三等", "none": "未中奖"}
            status = f"  → {prize_map.get(t['prize'], '?')}（中 {t['matches']}/{lc['num_count']}）"
        else:
            status = "  → 待开奖"
        lines.append(f"#{i} {nums_str}{status}")
    if not rnd_info.get("drawn"):
        lines.append(f"\n开奖时间: 今日 {lc['draw_hour']}:00")
    await _core.qq.send_group_msg(gid, "\n".join(lines))

async def handle_lottery_result(uid: int, gid: int):
    state = _load_state()
    # 显示最近一期已开奖的
    drawn_rounds = [r for r in state.get("rounds", []) if r.get("drawn")]
    if not drawn_rounds:
        await _core.qq.send_group_msg(gid, f"[CQ:at,qq={uid}] 暂无开奖记录")
        return
    rnd = drawn_rounds[-1]
    lc = _lc()
    drawn_nums = rnd.get("drawn_nums", [])
    nums_str = " ".join(f"[{n:02d}]" for n in drawn_nums)

    prize_labels = [
        ("🥇 一等奖 (4/5)", "first"),
        ("🥈 二等奖 (3/5)", "second"),
        ("🥉 三等奖 (2/5)", "third"),
    ]

    # rebuild results from tickets
    results = {}
    for t in rnd.get("tickets", []):
        p = t.get("prize", "none")
        results.setdefault(p, []).append(t)

    lines = [
        f"🎰 开奖结果（第 {rnd['id']} 期）",
        f"━━━━━━━━━━━━━━━━",
        f"  {nums_str}",
        f"━━━━━━━━━━━━━━━━",
    ]
    for label, key in prize_labels:
        winners = results.get(key, [])
        if winners:
            w_str = ", ".join(str(w["uid"]) for w in winners)
            lines.append(f"{label}: {w_str}")
        else:
            lines.append(f"{label}: 无人中奖")
    lines.append(f"\n📊 本期参与: {len(rnd.get('tickets', []))} 张")
    await _core.qq.send_group_msg(gid, f"[CQ:at,qq={uid}] " + "\n".join(lines))

async def handle_lottery_help(uid: int, gid: int):
    lc = _lc()
    interval = lc.get("draw_interval_days", 1)
    interval_text = f"每 {interval} 天" if interval > 1 else "每天"
    await _core.qq.send_group_msg(gid,
        f"[CQ:at,qq={uid}] 🎰 群彩票说明\n"
        f"━━━━━━━━━━━━\n"
        f"门槛: 今日发 ≥{lc['msg_threshold']} 条消息\n"
        f"号码: {lc['num_count']} 个数字（1-{lc['num_range']}）\n"
        f"开奖: {interval_text} {lc['draw_hour']}:00\n"
        f"━━━━━━━━━━━━\n"
        f".买彩票 — 购买彩票\n"
        f".我的彩票 — 查看彩票\n"
        f".开奖记录 — 查看最近开奖结果\n"
        f".彩票帮助 — 显示此帮助\n"
        f"━━━━━━━━━━━━\n"
        f"🥇 4/5 一等: 违禁词免死金牌 ×1\n"
        f"🥈 3/5 二等: 漂流瓶 VIP 3 天\n"
        f"🥉 2/5 三等: 自动点赞 2 天")


# ================================================================
#  每日定时任务
# ================================================================
async def _draw_once(scope, day_counter):
    """执行一次开奖检查/开奖流程，返回更新后的 day_counter。异常由调用方兜底。"""
    lc = _lc()
    if not lc["enabled"]:
        return day_counter

    # 按群功能开关：只往开了彩票的群发提醒/通知。这里是每次调用的局部变量，
    # 覆盖掉不会影响 daily_draw_task 里那份 scope（它每轮都重新传进来）。
    scope = _core.group_control.enabled_groups("lottery", scope)

    day_counter += 1
    interval = max(1, int(lc.get("draw_interval_days", 1)))

    # 未到开奖日，只做购票提醒
    if day_counter < interval:
        remaining = interval - day_counter
        for g in (scope or []):
            try:
                await _core.qq.send_group_msg(g, f"🎰 距离下次开奖还有 {remaining} 天，快来 .买彩票 吧！")
            except Exception:
                pass
        return day_counter

    # 到达开奖日
    day_counter = 0

    state = _load_state()
    rnd = _get_round(state)
    if not rnd or not rnd.get("tickets"):
        new_round()
        for g in (scope or []):
            try:
                await _core.qq.send_group_msg(g, "🎰 本期无人购票，彩票已自动开启新一期，快来 .买彩票 吧！")
            except Exception:
                pass
        return day_counter

    result = draw(lc)
    if not result["ok"]:
        return day_counter

    drawn_nums = result["drawn_nums"]
    nums_str = " ".join(f"[{n:02d}]" for n in drawn_nums)

    prize_labels = [
        ("🥇 一等奖", "first"),
        ("🥈 二等奖", "second"),
        ("🥉 三等奖", "third"),
    ]

    notify_groups = set()
    for t in rnd.get("tickets", []):
        notify_groups.add(t.get("gid"))
    if not notify_groups and scope:
        notify_groups = set(scope)
    # 票的来源群可能已经关掉彩票了，这里再筛一遍，否则它会从这条路径继续收到开奖通知
    notify_groups = {g for g in notify_groups if _core.group_control.is_enabled("lottery", g)}

    for gid in notify_groups:
        lines = [
            f"🎰 开奖啦！（第 {rnd['id']} 期）",
            f"━━━━━━━━━━━━━━━━",
            f"  {nums_str}",
            f"━━━━━━━━━━━━━━━━",
        ]
        for label, key in prize_labels:
            winners = result["results"].get(key, [])
            if winners:
                w_str = ", ".join(f"@{w['uid']}" for w in winners)
                lines.append(f"{label}: {w_str}")
            else:
                lines.append(f"{label}: 无人中奖")
        lines.append(f"\n📊 本期 {result['total_tickets']} 张彩票")
        try:
            await _core.qq.send_group_msg(gid, "\n".join(lines))
        except Exception:
            pass

    # 发放奖励
    for prize_key in ["first", "second", "third"]:
        for t in result["results"].get(prize_key, []):
            grant_prize(t["uid"], prize_key)

    # 开新一期
    new_round()
    for gid in (scope or []):
        try:
            await _core.qq.send_group_msg(gid, f"🎫 新一期彩票已开售！.买彩票 参与")
        except Exception:
            pass

    return day_counter


async def auto_like_once():
    """
    跑一次「给有 auto_like 奖励的用户自动点赞」。

    原来调的是 utils.like_user（带降级梯队）—— 那个函数跟着 `.赞我` 插件走了。
    这里用 core_api.qq 直接实现同样的语义：先按 10 个点，后端明确回非 ok 才退到 1 个。
    超时**不重试** —— 那一轮可能其实已经成功，重发只会白占额度。
    """
    data = load_rewards()
    now_ts = int(time.time())
    for r in data.get("records", []):
        if r["type"] != "auto_like":
            continue
        if not (r.get("expires_at", 0) > now_ts and not r.get("used_up")):
            continue
        uid = r.get("uid")
        try:
            for times in (10, 1):
                resp = await _core.qq.send_like(uid, times=times, timeout=5.0)
                if resp is None:
                    break              # 超时，不重试
                if resp.get("status") == "ok":
                    break
                if times == 1:
                    logger.warning(f"自动点赞被后端拒绝 uid={uid}: {resp}")
        except Exception as e:
            logger.warning(f"自动点赞失败 uid={uid}: {e}")


_day_counter = 0          # 自上次开奖经过的天数（常驻状态，跨调用保留）


async def draw_once(scope=None):
    """跑一次开奖检查。供框架的 schedule_daily 调用。"""
    global _day_counter
    try:
        _day_counter = await _draw_once(scope or [], _day_counter)
    except Exception as e:
        logger.error(f"每日开奖任务异常，跳过本轮: {e}", exc_info=True)


async def daily_draw_task(scope, hour=21):
    """自己算时间的常驻循环。插件里改用框架的 schedule_daily，这个留着手动用。"""
    while True:
        now = datetime.now()
        target = now.replace(hour=hour, minute=0, second=0, microsecond=0)
        if now >= target:
            from datetime import timedelta
            target += timedelta(days=1)
        await asyncio.sleep((target - now).total_seconds())
        await draw_once(scope)


async def auto_like_daily_task():
    """自己算时间的常驻循环。插件里改用框架的 schedule_daily。"""
    while True:
        now = datetime.now()
        target = now.replace(hour=10, minute=0, second=0, microsecond=0)
        if now >= target:
            from datetime import timedelta
            target += timedelta(days=1)
        await asyncio.sleep((target - now).total_seconds())
        await auto_like_once()
