import os
import random
import re
import time
import json

from ..core.storage import _ABORT, bottles_lock, load_data, save_data, update_bottles
from ..core.utils import CQ_RE, extract_at_qq, strip_cq
from ..core.recorder import recorder
from ..core import configq as cfg

# OneBot 禁言时长上限（30 天）；不设上限会被恶意输入塞个天文数字，
# 后端要么报错、要么把人封到 epoch 溢出。
MAX_BAN_MINUTES = 43200

# ---- 昵称缓存 ----
_nickname_cache = {}   # "gid_uid" -> (name, timestamp)
_NICKNAME_CACHE_TTL = 300  # 5分钟


async def _get_nickname(client, gid: int, uid: int) -> str:
    """尝试获取群成员昵称，带内存缓存，失败则返回QQ号"""
    cache_key = f"{gid}_{uid}"
    cached = _nickname_cache.get(cache_key)
    now = time.time()
    if cached and now - cached[1] < _NICKNAME_CACHE_TTL:
        return cached[0]
    try:
        # 门面直接返回响应的 data 段（失败/超时是 None）
        data = await client.get_group_member_info(gid, uid, timeout=3.0)
        if data:
            name = data.get("card") or data.get("nickname") or str(uid)
            _nickname_cache[cache_key] = (name, now)
            return name
    except Exception:
        pass
    return str(uid)


# ---------- 群管功能 ----------

async def handle_ban(client, uid: int, gid: int, raw_message: str):
    await recorder(uid, event_type="禁言")
    target = extract_at_qq(raw_message)
    if not target:
        await client.send_group_msg(gid, f"[CQ:at,qq={uid}] 请@要禁言的成员")
        return
    if target == uid:
        await client.send_group_msg(gid, f"[CQ:at,qq={uid}] 你不能禁言自己")
        return

    minutes = 10
    m = re.search(r'(\d+)', raw_message.split(']')[-1] if ']' in raw_message else raw_message)
    if m:
        minutes = int(m.group(1))
    if minutes < 1 or minutes > MAX_BAN_MINUTES:
        await client.send_group_msg(
            gid, f"[CQ:at,qq={uid}] 禁言时长需在 1~{MAX_BAN_MINUTES} 分钟（30 天）之间")
        return
    duration = minutes * 60

    await client.set_group_ban(gid, target, duration)
    await client.send_group_msg(gid, f"[CQ:at,qq={target}] 已被禁言 {minutes} 分钟")


async def handle_unban(client, uid: int, gid: int, raw_message: str):
    await recorder(uid, event_type="解禁")
    target = extract_at_qq(raw_message)
    if not target:
        await client.send_group_msg(gid, f"[CQ:at,qq={uid}] 请@要解禁的成员")
        return
    await client.set_group_ban(gid, target, 0)
    await client.send_group_msg(gid, f"[CQ:at,qq={target}] 已解除禁言")


async def handle_kick(client, uid: int, gid: int, raw_message: str):
    await recorder(uid, event_type="踢人")
    target = extract_at_qq(raw_message)
    if not target:
        await client.send_group_msg(gid, f"[CQ:at,qq={uid}] 请@要踢出的成员")
        return
    if target == uid:
        await client.send_group_msg(gid, f"[CQ:at,qq={uid}] 你不能踢出自己")
        return
    await client.set_group_kick(gid, target)
    await client.send_group_msg(gid, f"[CQ:at,qq={target}] 已被移出本群")


async def handle_whole_ban(client, uid: int, gid: int, enable: bool = True):
    await recorder(uid, event_type="全体禁言" if enable else "解除全体禁言")
    await client.set_group_whole_ban(gid, enable)
    status = "开启" if enable else "关闭"
    await client.send_group_msg(gid, f"[CQ:at,qq={uid}] 已{status}全员禁言")


# ---------- 系统状态 ----------

async def handle_system_status(client, uid: int, gid: int, core_api):
    await recorder(uid, event_type="系统状态")
    try:
        info = core_api.get_system_resources()
        cpu_text = info.get("cpu_percent", "N/A")
        mem_text = info.get("memory_percent", "N/A")
        disk_text = info.get("disk_percent", "N/A")

        msg = f"[CQ:at,qq={uid}] 系统状态:\nCPU: {cpu_text}%\n内存: {mem_text}%\n磁盘: {disk_text}%"
    except Exception as e:
        msg = f"[CQ:at,qq={uid}] 获取系统状态失败: {e}"
    await client.send_group_msg(gid, msg)


def _bottle_limits(bottle_cfg: dict) -> dict:
    """
    算出漂流瓶的冷却与上限（config.json → `qqbot.bottle`），配置写坏了退回默认。

    彩票拆成独立插件后，「中二等奖冷却减半、上限翻倍」的奖励倍率分支一并
    删除（倍率配置段已从 config.json 的 bottle 段移除），所有人走同一套数值。
    """
    def _get(key, default):
        try:
            return max(1, int(bottle_cfg.get(key, default)))
        except (TypeError, ValueError):
            return default

    return {
        "throw_cd": _get("throw_cooldown", 60),
        "pick_cd": _get("pick_cooldown", 30),
        "throw_limit": _get("throw_limit", 5),
        "pick_limit": _get("pick_limit", 10),
    }


def _bottle_hit_forbidden(content: str) -> bool:
    """线程池里跑：读检测档位（data/sf_config.json 的 `bottle_filter_mode`，
    面板「违禁词管理」页写）与违禁词表，比对漂流瓶内容，命中返回 True。
    读不到表 / 文件坏了都按未命中处理（沿用原来的降级口径）。

        bottle_filter_mode = keyword：内容里出现违禁词就算（子串包含）
                             full   ：整条内容完全等于违禁词才算
                             off    ：不检测
    """
    sf_path = os.path.join(cfg.PD, "data", "sf_config.json")
    try:
        with open(sf_path, "r", encoding="utf-8") as f:
            mode = json.load(f).get("bottle_filter_mode", "keyword")
    except Exception:
        mode = "keyword"
    if mode == "off":
        return False
    if mode not in ("keyword", "full"):
        mode = "keyword"

    fw_path = os.path.join(cfg.PD, "data", "forbidden_words.json")
    if not os.path.exists(fw_path):
        return False
    try:
        with open(fw_path, "r", encoding="utf-8") as f:
            fw_data = json.load(f)
    except Exception:
        return False
    haystack = content.upper()
    for w in fw_data.get("words", []):
        if not w:
            continue
        hit = (w.upper() == haystack) if mode == "full" else (w.upper() in haystack)
        if hit:
            return True
    return False


async def handle_throw_bottle(client, uid: int, gid: int, raw_message: str):
    await recorder(uid, event_type="扔漂流瓶")
    parts = raw_message.split(' ', 1)
    content = parts[1].strip() if len(parts) > 1 else ''
    if not content:
        await client.send_group_msg(gid, f"[CQ:at,qq={uid}] 用法: .扔漂流瓶 <内容>")
        return

    # 清洗全部 CQ 段（@、图片、语音、表情、JSON 卡片…），不能只剥 [CQ:at：
    # 漂流瓶内容会被原样重发给捡瓶人，留下任意 CQ 码等于把群消息发送能力
    # 借给扔瓶者。复用 core.utils.CQ_RE，一次剥干净。
    if CQ_RE.search(content):
        content = strip_cq(content)
        await client.send_group_msg(gid, f"[CQ:at,qq={uid}] 漂流瓶不支持 CQ 码（@/图片/语音/表情等），已自动去除")

    if not content:
        await client.send_group_msg(gid, f"[CQ:at,qq={uid}] 去除 CQ 码后内容为空，请重新输入")
        return

    # 违禁词检测（漂流瓶自己一档设置，独立于群消息那档）。档位存
    # data/sf_config.json 的 `bottle_filter_mode`（面板「违禁词管理」页写）：
    #   keyword = 内容里出现违禁词就算（子串包含）
    #   full    = 整条内容完全等于违禁词才算
    #   off     = 不检测
    # 读档位 + 违禁词表 + 比对都是同步文件 IO，整体丢线程池
    # （cfg.core_api 由 main.init 注入）；回包消息仍在这里 await ——
    # 那一步必须回到事件循环上发
    try:
        hit = await cfg.core_api.run_blocking(_bottle_hit_forbidden, content)
    except Exception:
        hit = False
    if hit:
        await client.send_group_msg(gid, f"[CQ:at,qq={uid}] 漂流瓶内容含有违禁词，请修改")
        return

    qqbot_cfg = cfg.config.get("qqbot", {})
    bottle_cfg = qqbot_cfg.get("bottle", {})
    limits = _bottle_limits(bottle_cfg)
    throw_cd = limits["throw_cd"]

    bottles_path = os.path.join(cfg.PD, "data", "bottles.json")
    now = int(time.time())
    char_limit = int(bottle_cfg.get('char_limit', 50))
    throw_limit = limits["throw_limit"]
    pick_times_cfg = int(bottle_cfg.get("pick_times", 1))
    max_bottles = int(bottle_cfg.get("max_bottles", 500))

    # 冷却、上限校验和写入必须在同一把 bottles_lock 内完成：原来
    # load → await 判断 → save 中间隔着 await，两条并发消息会读到同一份
    # last_action，双双通过冷却后互相覆盖，等于冷却失效。
    # 锁内全是同步操作，整个 RMW 丢 run_blocking 到线程池，不跨 await。
    reject = []

    def _do_throw(data):
        last_throw = int(data.get("last_action", {}).get("throw", {}).get(str(uid), 0))
        if now - last_throw < throw_cd:
            reject.append(f"你还需要等待 {throw_cd - (now - last_throw)} 秒后才能扔漂流瓶")
            return _ABORT
        if len(content) > char_limit:
            reject.append(f"漂流瓶内容超出字数限制（{char_limit} 字），请精简后再扔")
            return _ABORT
        user_bottles = [b for b in data.get('bottles', []) if b.get('from') == uid]
        if len(user_bottles) >= throw_limit:
            reject.append(f"你当前在池中的漂流瓶已达上限 ({throw_limit})，请等待或后台删除后再扔")
            return _ABORT

        bottle = {"id": f"{uid}_{now}", "from": uid, "gid": gid,
                  "text": content, "time": now, "remaining_picks": pick_times_cfg}
        bottles = data.get("bottles", [])
        bottles.append(bottle)
        if len(bottles) > max_bottles:
            bottles = bottles[-max_bottles:]
        data["bottles"] = bottles
        data.setdefault("last_action", {}).setdefault("throw", {})[str(uid)] = now

    try:
        await cfg.core_api.run_blocking(update_bottles, bottles_path, _do_throw)
    except Exception as e:
        await client.send_group_msg(gid, f"[CQ:at,qq={uid}] 扔出漂流瓶失败: {e}")
        return

    if reject:
        await client.send_group_msg(gid, f"[CQ:at,qq={uid}] {reject[0]}")
        return

    await client.send_group_msg(gid, f"[CQ:at,qq={uid}] 你的漂流瓶已扔出，祝你好运~")


async def handle_pick_bottle(client, uid: int, gid: int):
    await recorder(uid, event_type="捡漂流瓶")
    qqbot_cfg = cfg.config.get("qqbot", {})
    bottle_cfg = qqbot_cfg.get("bottle", {})
    limits = _bottle_limits(bottle_cfg)
    pick_cd = limits["pick_cd"]

    bottles_path = os.path.join(cfg.PD, "data", "bottles.json")
    now = int(time.time())
    today = time.strftime('%Y-%m-%d')
    pick_limit = limits["pick_limit"]
    reject = []

    def _do_pick(data):
        """同一把锁内校验每日次数/冷却、扣剩余捡取次数、写回。"""
        la = data.setdefault('last_action', {})
        pick_counts = la.setdefault('pick_counts', {})
        pc = pick_counts.get(str(uid), {'date': today, 'count': 0})
        if pc.get('date') != today:
            pc = {'date': today, 'count': 0}
        if pc.get('count', 0) >= pick_limit:
            reject.append(f"你今天的捡取次数已达上限 ({pick_limit})")
            return _ABORT

        last_pick = int(la.get("pick", {}).get(str(uid), 0))
        if now - last_pick < pick_cd:
            reject.append(f"你还需要等待 {pick_cd - (now - last_pick)} 秒后才能捡漂流瓶")
            return _ABORT

        bottles = data.get("bottles", [])
        available = [i for i, b in enumerate(bottles) if b.get("from") != uid]
        if not available:
            reject.append("现在没有漂流瓶可以捡到哦~")
            return _ABORT

        idx = random.choice(available)
        bottle = bottles[idx]
        remaining = int(bottle.get("remaining_picks", 1)) - 1
        bottle["remaining_picks"] = remaining
        if remaining <= 0:
            bottles.pop(idx)
        la.setdefault("pick", {})[str(uid)] = now
        pc['count'] = pc.get('count', 0) + 1
        pick_counts[str(uid)] = pc
        return dict(bottle), remaining

    try:
        picked = await cfg.core_api.run_blocking(update_bottles, bottles_path, _do_pick)
    except Exception as e:
        await client.send_group_msg(gid, f"[CQ:at,qq={uid}] 捡漂流瓶失败: {e}")
        return

    if reject:
        await client.send_group_msg(gid, f"[CQ:at,qq={uid}] {reject[0]}")
        return

    bottle, remaining = picked
    # 兜底清洗历史瓶子里可能残留的 CQ 码（旧版本只剥 [CQ:at）
    text = strip_cq(bottle.get("text", "(空漂流瓶)")) or "(空漂流瓶)"
    sender_id = bottle.get("from")
    if sender_id:
        sender_name = await _get_nickname(client, gid, sender_id)
        sender_part = f"\n—— 来自: {sender_name}"
    else:
        sender_part = "\n—— 匿名"

    await client.send_group_msg(gid, f"[CQ:at,qq={uid}] 你捡到一个漂流瓶：\n{text}{sender_part} (剩余捡取：{remaining})")


async def handle_my_bottles(client, uid: int, gid: int):
    await recorder(uid, event_type="我的漂流瓶")
    qqbot_cfg = cfg.config.get("qqbot", {})
    bottle_cfg = qqbot_cfg.get("bottle", {})
    cd = int(bottle_cfg.get("my_bottles_cooldown", 30))

    bottles_path = os.path.join(cfg.PD, "data", "bottles.json")
    now = int(time.time())
    reject = []

    def _do_my(data):
        last = int(data.get("last_action", {}).get("my_bottles", {}).get(str(uid), 0))
        if now - last < cd:
            reject.append(f"你还需要等待 {cd - (now - last)} 秒后才能查看")
            return _ABORT
        my_bottles = [b for b in data.get("bottles", []) if b.get("from") == uid]
        if not my_bottles:
            reject.append("你还没有在池中的漂流瓶")
            return _ABORT

        lines = [f"[CQ:at,qq={uid}] 你的漂流瓶（共 {len(my_bottles)} 个）：\n"]
        for i, b in enumerate(my_bottles[:10], 1):
            rp = b.get("remaining_picks", 0)
            text = strip_cq(b.get("text", ""))   # 预览也不外放历史 CQ 码
            if len(text) > 20:
                text = text[:20] + "..."
            status = f"剩余{rp}次" if rp > 0 else "已耗尽"
            lines.append(f"{i}. [{status}] {text}")
        if len(my_bottles) > 10:
            lines.append(f"... 还有 {len(my_bottles) - 10} 个")

        data.setdefault("last_action", {}).setdefault("my_bottles", {})[str(uid)] = now
        return lines

    try:
        lines = await cfg.core_api.run_blocking(update_bottles, bottles_path, _do_my)
    except Exception:
        pass

    if reject:
        await client.send_group_msg(gid, f"[CQ:at,qq={uid}] {reject[0]}")
        return
    if lines:
        await client.send_group_msg(gid, "\n".join(lines))


async def handle_delete_bottle(client, uid: int, gid: int, raw_message: str):
    await recorder(uid, event_type="删除漂流瓶")
    parts = raw_message.split(' ', 1)
    idx_str = parts[1].strip() if len(parts) > 1 else ''
    if not idx_str or not idx_str.isdigit():
        await client.send_group_msg(gid, f"[CQ:at,qq={uid}] 用法: .删除漂流瓶 <序号>\n序号可通过 .我的漂流瓶 查看")
        return
    idx = int(idx_str)

    qqbot_cfg = cfg.config.get("qqbot", {})
    bottle_cfg = qqbot_cfg.get("bottle", {})
    cd = int(bottle_cfg.get("delete_cooldown", 10))

    bottles_path = os.path.join(cfg.PD, "data", "bottles.json")
    now = int(time.time())
    reject = []

    def _do_delete(data):
        last = int(data.get("last_action", {}).get("delete_bottle", {}).get(str(uid), 0))
        if now - last < cd:
            reject.append(f"你还需要等待 {cd - (now - last)} 秒后才能删除")
            return _ABORT
        my_bottles = [(i, b) for i, b in enumerate(data.get("bottles", [])) if b.get("from") == uid]
        if not my_bottles:
            reject.append("你没有在池中的漂流瓶")
            return _ABORT
        if idx < 1 or idx > len(my_bottles):
            reject.append(f"序号无效，你的漂流瓶序号为 1~{len(my_bottles)}")
            return _ABORT

        real_idx, bottle = my_bottles[idx - 1]
        text_preview = strip_cq(bottle.get("text", ""))
        if len(text_preview) > 20:
            text_preview = text_preview[:20] + "..."
        data["bottles"].pop(real_idx)
        data.setdefault("last_action", {}).setdefault("delete_bottle", {})[str(uid)] = now
        return text_preview

    try:
        text_preview = await cfg.core_api.run_blocking(update_bottles, bottles_path, _do_delete)
    except Exception as e:
        await client.send_group_msg(gid, f"[CQ:at,qq={uid}] 删除失败: {e}")
        return

    if reject:
        await client.send_group_msg(gid, f"[CQ:at,qq={uid}] {reject[0]}")
        return

    await client.send_group_msg(gid, f"[CQ:at,qq={uid}] 已删除漂流瓶 #{idx}「{text_preview}」")


# ---- 指令包装（适配注册表统一签名） ----

async def _wrap_whole_ban(client, uid, gid, raw):
    await handle_whole_ban(client, uid, gid, enable=True)

async def _wrap_whole_unban(client, uid, gid, raw):
    await handle_whole_ban(client, uid, gid, enable=False)

async def _wrap_system_status(client, uid, gid, raw=None):
    """`.系统状态`。

    注册表里 `raw` 没置位，main.py 就按 `fn(client, uid, gid)` 三个参数调，
    所以这里必须能少收一个 —— 原签名是四个必填参数，那条路径必然 TypeError
    （这个 bug 从抽取前就在，调试时才发现）。直接调四个参数的
    `handle_system_status(client, uid, gid, core_api=...)` 仍然可以。
    """
    await handle_system_status(client, uid, gid, core_api=cfg.core_api)


# ---- 指令注册表 ----

COMMAND_REGISTRY = [
    # -- 基础 --
    {"name": "系统状态", "cmd": ".系统状态",    "desc": "查询服务器资源使用情况",        "fn": _wrap_system_status,   "cat": "基础"},
    {"name": "帮助",     "cmd": ".帮助",       "desc": "显示帮助信息",                 "fn": None,                            "cat": "基础"},
    # -- 漂流瓶 --
    {"name": "扔漂流瓶", "cmd": ".扔漂流瓶",   "desc": "<内容> 扔出一个漂流瓶",        "fn": handle_throw_bottle,   "raw": True,  "cat": "漂流瓶"},
    {"name": "捡漂流瓶", "cmd": ".捡漂流瓶",   "desc": "捡一个漂流瓶",                 "fn": handle_pick_bottle,              "cat": "漂流瓶"},
    {"name": "我的漂流瓶","cmd": ".我的漂流瓶", "desc": "查看你的在池漂流瓶",            "fn": handle_my_bottles,     "exact": True,"cat": "漂流瓶"},
    {"name": "我的漂流瓶","cmd": ".我的瓶子",   "desc": "查看你的在池漂流瓶",            "fn": handle_my_bottles,     "exact": True,"cat": "漂流瓶"},
    {"name": "删除漂流瓶","cmd": ".删除漂流瓶", "desc": "<序号> 删除你的漂流瓶",        "fn": handle_delete_bottle,  "raw": True,  "cat": "漂流瓶"},
    # -- 语录 --
    {"name": "语录",     "cmd": ".语录",       "desc": "随机一条群语录",                "fn": None,                            "cat": "语录"},
    # -- 管理员 --
    {"name": "禁言",     "cmd": ".禁言",       "desc": "[@某人] [分钟] 禁言指定成员",    "fn": handle_ban,            "raw": True,  "admin": True, "cat": "管理员"},
    {"name": "解禁",     "cmd": ".解禁",       "desc": "[@某人] 解除禁言",               "fn": handle_unban,          "raw": True,  "admin": True, "cat": "管理员"},
    {"name": "踢人",     "cmd": ".踢人",       "desc": "[@某人] 踢出群成员",             "fn": handle_kick,           "raw": True,  "admin": True, "cat": "管理员"},
    {"name": "全体禁言", "cmd": ".全体禁言",    "desc": "开启全员禁言",                   "fn": _wrap_whole_ban,       "raw": True,  "admin": True, "cat": "管理员"},
    {"name": "解除全体禁言","cmd": ".解除全体禁言","desc": "关闭全员禁言",                "fn": _wrap_whole_unban,     "raw": True,  "admin": True, "cat": "管理员"},
    {"name": "Dev指令",  "cmd": ".DEV.",       "desc": "调试指令（.Dev.帮助 查看详情）",  "fn": None,                              "admin": True, "cat": "管理员"},
]


def cmd_help_text():
    from collections import OrderedDict
    groups = OrderedDict()
    for e in COMMAND_REGISTRY:
        groups.setdefault(e.get("cat", "其他"), []).append(e)
    lines = ["可用指令："]
    for cat, entries in groups.items():
        lines.append(f"\n【{cat}】")
        for e in entries:
            lines.append(f"  {e['cmd']} - {e['desc']}")
    lines.append("\n⚠️ 违禁词处罚: 第1次警告 → 第2次禁言1分钟 → 之后每次+5分钟")
    lines.append("（处罚计数每1小时自动重置）")
    return "\n".join(lines)
