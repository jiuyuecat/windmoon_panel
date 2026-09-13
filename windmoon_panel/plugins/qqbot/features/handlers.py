import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import random
import re
import asyncio
import time
import json
import os
from datetime import datetime, timezone
from storage import load_data, save_data

from utils import (send_msg, like_user_loop, like_failed_reason,
                   set_group_ban, set_group_kick, set_group_whole_ban, get_group_member_info)
from recorder import recorder
import configq as cfg
from libertybans_service import (
    LibertyBansDisabledError,
    punishment_status,
    query_bans,
    snapshot_ban,
    summarize_bans,
)

# ---- 昵称缓存 ----
_nickname_cache = {}   # "gid_uid" -> (name, timestamp)
_NICKNAME_CACHE_TTL = 300  # 5分钟

# ---- 漂流瓶违禁词检测（由 main.py 注入） ----
_bottle_sf_check = None   # fn(text) -> {"hit": bool, ...} or None
_bottle_emb_check = None  # fn(text) -> {"hit": bool, ...} or None

def set_bottle_sf_check(fn):
    global _bottle_sf_check
    _bottle_sf_check = fn

def set_bottle_emb_check(fn):
    global _bottle_emb_check
    _bottle_emb_check = fn


# ---- 面板日志（由 main.py 注入）----
# 不能用 logging.getLogger(__name__)：面板只给它自己的 `__main__` logger 挂了
# handler，模块级 logger 既不是它的子 logger，root 上也没 handler，写了等于扔掉。
_panel_logger = None

def set_logger(lg):
    global _panel_logger
    _panel_logger = lg

def _log(msg: str):
    if _panel_logger is None:
        return
    try:
        _panel_logger.info(msg)
    except Exception:
        pass


# ---- 本地一言库（`.赞我` 的尾巴 + `.一言` 的来源）----
_HITOKOTO_PATH = os.path.join(cfg.PD, "data", "hitokoto_all.json")
_hitokoto_cache = None   # (mtime, [(类别, 出处, 作者, 正文), ...])


def _load_hitokoto():
    """按 mtime 缓存一言库：11021 条 / 约 5MB，只在首次或文件变更时读盘。
    只留 (类别, 出处, 作者, 正文)，省掉 uuid/creator/created_at 等字段的内存。"""
    global _hitokoto_cache
    try:
        mtime = os.path.getmtime(_HITOKOTO_PATH)
    except OSError:
        return []
    if _hitokoto_cache and _hitokoto_cache[0] == mtime:
        return _hitokoto_cache[1]
    items = []
    try:
        with open(_HITOKOTO_PATH, "r", encoding="utf-8") as f:
            raw = json.load(f)
        for it in (raw if isinstance(raw, list) else []):
            text = (it.get("hitokoto") or "").strip()
            if text:
                items.append((
                    it.get("category_name") or "未分类",
                    (it.get("from") or "").strip(),
                    (it.get("from_who") or "").strip(),
                    text,
                ))
        _log(f"一言库已加载 {len(items)} 条")
    except Exception as e:
        _log(f"一言库加载失败: {type(e).__name__}: {e}")
    _hitokoto_cache = (mtime, items)
    return items


def _random_hitokoto_item():
    """随机取一条 (类别, 出处, 作者, 正文)；库空返回 None"""
    items = _load_hitokoto()
    return random.choice(items) if items else None


def random_hitokoto_classic() -> str:
    """`.一言` 用的旧格式：正文 + 换行 + ——作者《出处》。
    库里 from_who（作者）有 4003 条为空、from（出处）有 5 条为空，缺哪个就省哪个，不硬填占位词。"""
    it = _random_hitokoto_item()
    if not it:
        return ""
    _, src, who, text = it
    if who and src:
        return f"{text}\n——{who}《{src}》"
    if src:
        return f"{text}\n——《{src}》"
    if who:
        return f"{text}\n——{who}"
    return text


_CQ_RE = re.compile(r'\[CQ:[^\]]*\]')

def _strip_cq(text: str) -> str:
    return _CQ_RE.sub('', text).strip()

async def _get_nickname(client, gid: int, uid: int) -> str:
    """尝试获取群成员昵称，带内存缓存，失败则返回QQ号"""
    cache_key = f"{gid}_{uid}"
    cached = _nickname_cache.get(cache_key)
    now = time.time()
    if cached and now - cached[1] < _NICKNAME_CACHE_TTL:
        return cached[0]
    try:
        resp = await client.send_and_wait(get_group_member_info(gid, uid, no_cache=False), timeout=3.0)
        if resp and resp.get("status") == "ok":
            data = resp.get("data", {})
            name = data.get("card") or data.get("nickname") or str(uid)
            _nickname_cache[cache_key] = (name, now)
            return name
    except Exception:
        pass
    return str(uid)


async def _like_and_report(client, uid: int, gid: int):
    """在后台连着给对方点赞（每轮 10 次、累计上限 100 次），跑完再回报。

    必须单独开任务：ws_client._recv_loop 是「读一帧 → await on_message → 再读下一帧」的串行结构，
    在 handler 里直接 send_and_wait 会把唯一读帧的协程挡住，API 响应永远读不到 → 必然超时。
    连点要跑十来轮、每轮都可能等满超时，更不能占着接收循环。"""
    try:
        r = await like_user_loop(client, uid, log=_log)
        total = r["total"]
        if r["timed_out"]:
            if total:
                await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 已经点了 {total} 次，但最后一轮没等到后端回应，不确定成没成~"))
            else:
                await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 点赞请求发出去了，但没等到后端回应，不确定成没成~"))
            return
        if r["resp"] is not None and r["resp"].get("status") == "ok":
            await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 赞你{total}次了哦~"))
            return
        # 中途被后端拒了：点上的照实报，一次都没成时沿用原来那句
        if total:
            await client.send(send_msg(
                gid,
                f"[CQ:at,qq={uid}] 点赞中断了喵：{like_failed_reason(r['resp'])}\n"
                f"（这次点上了 {total} 次）"
            ))
        else:
            await client.send(send_msg(
                gid,
                f"[CQ:at,qq={uid}] 点赞失败了喵：{like_failed_reason(r['resp'])}\n"
                f"（可能是今天赞的次数用完了，或者后端点不了非好友~）"
            ))
    except Exception as e:
        # 独立任务里的异常没人接，兜住免得只剩一句 "Task exception was never retrieved"
        try:
            await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 点赞出错了喵：{type(e).__name__}: {str(e)[:40]}"))
        except Exception:
            pass


async def handle_like(client, uid: int, gid: int):
    recorder(uid)
    # 结果由后台任务回报，这里立刻返回，好让接收循环腾出来读后端的响应
    asyncio.create_task(_like_and_report(client, uid, gid))


async def handle_hitokoto(client, uid: int, gid: int):
    recorder(uid, event_type="一言")
    # 改读本地 data/hitokoto_all.json，不再请求 v1.hitokoto.cn（省掉网络超时这一路失败）
    # 按要求：旧格式（正文 + ——作者《出处》），且不 @ 触发者，直接回群
    text = await asyncio.to_thread(random_hitokoto_classic)
    if not text:
        await client.send(send_msg(gid, "一言库读不出来，请管理员检查 data/hitokoto_all.json"))
        return
    await client.send(send_msg(gid, text))


async def handle_random(client, uid: int, gid: int):
    recorder(uid, event_type="随机数")
    num = random.randint(1, 100)
    await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 你抽到了数字: {num}"))


async def handle_help(client, uid: int, gid: int):
    recorder(uid, event_type="帮助")
    help_text = cmd_help_text()
    try:
        import help_image
        b64 = help_image.get_help_image_b64()
        if b64:
            await client.send(send_msg(gid, f"[CQ:image,file=base64://{b64}]"))
            return
    except Exception:
        pass
    await client.send(send_msg(gid, f"[CQ:at,qq={uid}] {help_text}"))


async def handle_wordcloud(client, uid: int, gid: int):
    import wordcloud_gen as wcg
    from datetime import datetime
    today = datetime.now().strftime('%Y-%m-%d')
    img_path = wcg.generate_wordcloud(today, gid)
    if img_path and os.path.exists(img_path):
        abs_path = os.path.abspath(img_path).replace('\\', '/')
        n = wcg.load_msg_count(today, gid)
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 今日词云生成成功，共统计了{n}条消息:"))
        await client.send(send_msg(gid, f"[CQ:image,file=file:///{abs_path}]"))
    else:
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 今日暂无词云数据"))



# ---------- 群管功能 ----------

def _extract_at_qq(raw_message: str) -> int | None:
    match = re.search(r'\[CQ:at,qq=(\d+)\]', raw_message)
    if match:
        return int(match.group(1))
    return None


async def handle_ban(client, uid: int, gid: int, raw_message: str):
    recorder(uid, event_type="禁言")
    target = _extract_at_qq(raw_message)
    if not target:
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 请@要禁言的成员"))
        return
    if target == uid:
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 你不能禁言自己"))
        return

    minutes = 10
    m = re.search(r'(\d+)', raw_message.split(']')[-1] if ']' in raw_message else raw_message)
    if m:
        minutes = int(m.group(1))
    duration = minutes * 60

    await client.send(set_group_ban(gid, target, duration))
    await client.send(send_msg(gid, f"[CQ:at,qq={target}] 已被禁言 {minutes} 分钟"))


async def handle_unban(client, uid: int, gid: int, raw_message: str):
    recorder(uid, event_type="解禁")
    target = _extract_at_qq(raw_message)
    if not target:
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 请@要解禁的成员"))
        return
    await client.send(set_group_ban(gid, target, 0))
    await client.send(send_msg(gid, f"[CQ:at,qq={target}] 已解除禁言"))


async def handle_kick(client, uid: int, gid: int, raw_message: str):
    recorder(uid, event_type="踢人")
    target = _extract_at_qq(raw_message)
    if not target:
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 请@要踢出的成员"))
        return
    if target == uid:
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 你不能踢出自己"))
        return
    await client.send(set_group_kick(gid, target))
    await client.send(send_msg(gid, f"[CQ:at,qq={target}] 已被移出本群"))


async def handle_whole_ban(client, uid: int, gid: int, enable: bool = True):
    recorder(uid, event_type="全体禁言" if enable else "解除全体禁言")
    await client.send(set_group_whole_ban(gid, enable))
    status = "开启" if enable else "关闭"
    await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 已{status}全员禁言"))


# ---------- 系统状态 ----------

async def handle_system_status(client, uid: int, gid: int, core_api):
    recorder(uid, event_type="系统状态")
    try:
        info = core_api.get_system_resources()
        cpu_text = info.get("cpu_percent", "N/A")
        mem_text = info.get("memory_percent", "N/A")
        disk_text = info.get("disk_percent", "N/A")

        msg = f"[CQ:at,qq={uid}] 系统状态:\nCPU: {cpu_text}%\n内存: {mem_text}%\n磁盘: {disk_text}%"
    except Exception as e:
        msg = f"[CQ:at,qq={uid}] 获取系统状态失败: {e}"
    await client.send(send_msg(gid, msg))


async def handle_throw_bottle(client, uid: int, gid: int, raw_message: str):
    recorder(uid, event_type="扔漂流瓶")
    parts = raw_message.split(' ', 1)
    content = parts[1].strip() if len(parts) > 1 else ''
    if not content:
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 用法: .扔漂流瓶 <内容>"))
        return

    # 去除内容中的@信息
    if '[CQ:at' in content:
        content = _strip_cq(content)
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 漂流瓶不支持@他人，已自动去除"))

    if not content:
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 去除@后内容为空，请重新输入"))
        return

    # 违禁词检测（独立模式）
    bottle_cfg_inner = cfg.config.get("qqbot", {}).get("bottle", {})
    filter_mode = bottle_cfg_inner.get("bottle_filter_mode", "in")
    if filter_mode == "sf" and _bottle_sf_check:
        result = _bottle_sf_check(content)
        if result and result.get("hit"):
            await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 漂流瓶内容含有违禁词，请修改"))
            return
    elif filter_mode == "embedding" and _bottle_emb_check:
        result = _bottle_emb_check(content)
        if result and result.get("hit"):
            await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 漂流瓶内容含有违禁词，请修改"))
            return
    elif filter_mode != "off":
        # 默认 in 模式：加载违禁词列表做子串匹配
        fw_path = os.path.join(cfg.PD, "data", "forbidden_words.json")
        if os.path.exists(fw_path):
            try:
                with open(fw_path, "r", encoding="utf-8") as f:
                    fw_data = json.load(f)
                for w in fw_data.get("words", []):
                    if w.upper() in content.upper():
                        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 漂流瓶内容含有违禁词，请修改"))
                        return
            except Exception:
                pass

    qqbot_cfg = cfg.config.get("qqbot", {})
    bottle_cfg = qqbot_cfg.get("bottle", {})
    throw_cd = int(bottle_cfg.get("throw_cooldown", 60))

    bottles_path = os.path.join(cfg.PD, "data", "bottles.json")
    now = int(time.time())

    data = load_data(bottles_path)

    last_throw = int(data.get("last_action", {}).get("throw", {}).get(str(uid), 0))
    if now - last_throw < throw_cd:
        wait = throw_cd - (now - last_throw)
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 你还需要等待 {wait} 秒后才能扔漂流瓶"))
        return

    # enforce character limit
    char_limit = int(bottle_cfg.get('char_limit', 50))
    if len(content) > char_limit:
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 漂流瓶内容超出字数限制（{char_limit} 字），请精简后再扔"))
        return

    # enforce per-user throw limit
    throw_limit = int(bottle_cfg.get('throw_limit', 5))
    user_bottles = [b for b in data.get('bottles', []) if b.get('from') == uid]
    if len(user_bottles) >= throw_limit:
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 你当前在池中的漂流瓶已达上限 ({throw_limit})，请等待或后台删除后再扔"))
        return

    # append bottle
    pick_times_cfg = int(bottle_cfg.get("pick_times", 1))
    bottle_id = f"{uid}_{now}"
    bottle = {"id": bottle_id, "from": uid, "gid": gid, "text": content, "time": now, "remaining_picks": pick_times_cfg}
    bottles = data.get("bottles", [])
    max_bottles = int(bottle_cfg.get("max_bottles", 500))
    bottles.append(bottle)
    # trim if exceed
    if len(bottles) > max_bottles:
        bottles = bottles[-max_bottles:]

    data["bottles"] = bottles
    data.setdefault("last_action", {}).setdefault("throw", {})[str(uid)] = now

    try:
        save_data(bottles_path, data)
    except Exception as e:
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 扔出漂流瓶失败: {e}"))
        return

    await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 你的漂流瓶已扔出，祝你好运~"))


async def handle_pick_bottle(client, uid: int, gid: int):
    recorder(uid, event_type="捡漂流瓶")
    qqbot_cfg = cfg.config.get("qqbot", {})
    bottle_cfg = qqbot_cfg.get("bottle", {})
    pick_cd = int(bottle_cfg.get("pick_cooldown", 30))

    bottles_path = os.path.join(cfg.PD, "data", "bottles.json")
    now = int(time.time())

    data = load_data(bottles_path)

    # pick count limit per day
    la = data.setdefault('last_action', {})
    pick_counts = la.setdefault('pick_counts', {})
    today = time.strftime('%Y-%m-%d')
    pc = pick_counts.get(str(uid), {'date': today, 'count': 0})
    if pc.get('date') != today:
        pc = {'date': today, 'count': 0}
    pick_limit = int(bottle_cfg.get('pick_limit', 10))
    if pc.get('count', 0) >= pick_limit:
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 你今天的捡取次数已达上限 ({pick_limit})"))
        return

    last_pick = int(data.get("last_action", {}).get("pick", {}).get(str(uid), 0))
    if now - last_pick < pick_cd:
        wait = pick_cd - (now - last_pick)
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 你还需要等待 {wait} 秒后才能捡漂流瓶"))
        return

    bottles = data.get("bottles", [])
    # 过滤掉自己的瓶子
    available = [i for i, b in enumerate(bottles) if b.get("from") != uid]
    if not available:
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 现在没有漂流瓶可以捡到哦~"))
        return

    idx = random.choice(available)
    bottle = bottles[idx]
    # decrement remaining_picks, remove if exhausted
    remaining = int(bottle.get("remaining_picks", 1))
    remaining -= 1
    bottle["remaining_picks"] = remaining
    if remaining <= 0:
        bottles.pop(idx)
    # update last pick timestamp + pick count in one write
    data["bottles"] = bottles
    data.setdefault("last_action", {}).setdefault("pick", {})[str(uid)] = now
    pc['count'] = pc.get('count', 0) + 1
    pick_counts[str(uid)] = pc
    la['pick_counts'] = pick_counts
    data['last_action'] = la

    try:
        save_data(bottles_path, data)
    except Exception as e:
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 捡漂流瓶失败: {e}"))
        return

    text = bottle.get("text", "(空漂流瓶)")
    sender_id = bottle.get("from")
    if sender_id:
        sender_name = await _get_nickname(client, gid, sender_id)
        sender_part = f"\n—— 来自: {sender_name}"
    else:
        sender_part = "\n—— 匿名"

    await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 你捡到一个漂流瓶：\n{text}{sender_part} (剩余捡取：{bottle.get('remaining_picks',0)})"))


async def handle_my_bottles(client, uid: int, gid: int):
    recorder(uid, event_type="我的漂流瓶")
    qqbot_cfg = cfg.config.get("qqbot", {})
    bottle_cfg = qqbot_cfg.get("bottle", {})
    cd = int(bottle_cfg.get("my_bottles_cooldown", 30))

    bottles_path = os.path.join(cfg.PD, "data", "bottles.json")
    now = int(time.time())
    data = load_data(bottles_path)

    last = int(data.get("last_action", {}).get("my_bottles", {}).get(str(uid), 0))
    if now - last < cd:
        wait = cd - (now - last)
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 你还需要等待 {wait} 秒后才能查看"))
        return

    my_bottles = [b for b in data.get("bottles", []) if b.get("from") == uid]
    if not my_bottles:
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 你还没有在池中的漂流瓶"))
        return

    lines = [f"[CQ:at,qq={uid}] 你的漂流瓶（共 {len(my_bottles)} 个）：\n"]
    for i, b in enumerate(my_bottles[:10], 1):
        rp = b.get("remaining_picks", 0)
        text = b.get("text", "")
        if len(text) > 20:
            text = text[:20] + "..."
        status = f"剩余{rp}次" if rp > 0 else "已耗尽"
        lines.append(f"{i}. [{status}] {text}")

    if len(my_bottles) > 10:
        lines.append(f"... 还有 {len(my_bottles) - 10} 个")

    # 记录冷却
    data.setdefault("last_action", {}).setdefault("my_bottles", {})[str(uid)] = now
    try:
        save_data(bottles_path, data)
    except Exception:
        pass

    await client.send(send_msg(gid, "\n".join(lines)))


async def handle_delete_bottle(client, uid: int, gid: int, raw_message: str):
    recorder(uid, event_type="删除漂流瓶")
    parts = raw_message.split(' ', 1)
    idx_str = parts[1].strip() if len(parts) > 1 else ''
    if not idx_str or not idx_str.isdigit():
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 用法: .删除漂流瓶 <序号>\n序号可通过 .我的漂流瓶 查看"))
        return
    idx = int(idx_str)

    qqbot_cfg = cfg.config.get("qqbot", {})
    bottle_cfg = qqbot_cfg.get("bottle", {})
    cd = int(bottle_cfg.get("delete_cooldown", 10))

    bottles_path = os.path.join(cfg.PD, "data", "bottles.json")
    now = int(time.time())
    data = load_data(bottles_path)

    last = int(data.get("last_action", {}).get("delete_bottle", {}).get(str(uid), 0))
    if now - last < cd:
        wait = cd - (now - last)
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 你还需要等待 {wait} 秒后才能删除"))
        return

    my_bottles = [(i, b) for i, b in enumerate(data.get("bottles", [])) if b.get("from") == uid]
    if not my_bottles:
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 你没有在池中的漂流瓶"))
        return
    if idx < 1 or idx > len(my_bottles):
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 序号无效，你的漂流瓶序号为 1~{len(my_bottles)}"))
        return

    real_idx, bottle = my_bottles[idx - 1]
    text_preview = bottle.get("text", "")
    if len(text_preview) > 20:
        text_preview = text_preview[:20] + "..."
    data["bottles"].pop(real_idx)
    data.setdefault("last_action", {}).setdefault("delete_bottle", {})[str(uid)] = now

    try:
        save_data(bottles_path, data)
    except Exception as e:
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 删除失败: {e}"))
        return

    await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 已删除漂流瓶 #{idx}「{text_preview}」"))


# ---------- LibertyBans 封禁查询 ----------


def _format_punishment(r):
    """格式化单条处罚记录为可读文本"""
    type_map = {
        "BAN": "🔨封禁", "MUTE": "🔇禁言",
        "WARN": "⚠️警告", "KICK": "👢踢出",
    }
    t = type_map.get(r.type_name, r.type_name)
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


async def handle_ban_query(client, uid: int, gid: int, raw_message: str):
    """处理 .封禁 <玩家名> 命令"""
    recorder(uid, event_type="封禁查询")
    parts = raw_message.strip().split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 用法: .封禁 <玩家名>"))
        return
    username = parts[1].strip()
    try:
        records = query_bans(username)
        active = [r for r in records if punishment_status(r) in ("active", "permanent")]
        stats = summarize_bans(records)
        if not records:
            await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 未找到玩家 {username} 的封禁记录"))
            return
        lines = [f"[CQ:at,qq={uid}] 📋 {username} 的封禁记录 (共{stats['total']}条, 生效{stats['active']}条)"]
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
        await client.send(send_msg(gid, "\n".join(lines)))
    except LibertyBansDisabledError:
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 封禁查询功能未启用"))
    except Exception as e:
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 查询失败: {e}"))


async def handle_ban_feedback_submit(client, uid: int, gid: int, raw_message: str):
    """处理 .误封反馈 <玩家名> 命令 — 提交误封反馈"""
    recorder(uid, event_type="误封反馈")
    parts = raw_message.strip().split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 用法: .误封反馈 <玩家名>"))
        return
    username = parts[1].strip()
    try:
        active = query_bans(username, active_only=True)
    except LibertyBansDisabledError:
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 误封反馈功能未启用"))
        return
    except Exception as e:
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 查询当前封禁失败: {e}"))
        return
    bans_snapshot = [snapshot_ban(r) for r in active]
    # 持久化反馈记录
    fb_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "ban_feedback.json")
    now = int(time.time())
    try:
        if os.path.exists(fb_path):
            with open(fb_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        else:
            data = {"records": []}
    except Exception:
        data = {"records": []}
    fb_id = len(data["records"]) + 1
    record = {
        "id": fb_id,
        "player_name": username,
        "qq": uid,
        "gid": gid,
        "time": now,
        "bans_snapshot": bans_snapshot,
        "resolved": False,
        "resolve_result": "",
        "resolved_at": None,
    }
    data["records"].append(record)
    tmp = fb_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, fb_path)

    ban_info = ""
    if bans_snapshot:
        ban_info = f"\n当前生效封禁 {len(bans_snapshot)} 条:\n"
        for b in bans_snapshot[:3]:
            ban_info += f"  • {b['type']}: {b['reason'] or '无原因'}\n"
    await client.send(send_msg(gid,
        f"[CQ:at,qq={uid}] ✅ 误封反馈已提交\n"
        f"玩家: {username}\n"
        f"反馈编号: #{fb_id}"
        f"{ban_info}"
        f"管理员将在后台处理您的反馈"))


# ---- 指令包装（适配注册表统一签名） ----

async def _wrap_whole_ban(client, uid, gid, raw):
    await handle_whole_ban(client, uid, gid, enable=True)

async def _wrap_whole_unban(client, uid, gid, raw):
    await handle_whole_ban(client, uid, gid, enable=False)

async def _wrap_system_status(client, uid, gid, raw):
    await handle_system_status(client, uid, gid, core_api=cfg.core_api)

async def _wrap_ban_query(client, uid, gid, raw):
    await handle_ban_query(client, uid, gid, raw)

async def _wrap_ban_feedback(client, uid, gid, raw):
    await handle_ban_feedback_submit(client, uid, gid, raw)


# ---- 指令注册表 ----

COMMAND_REGISTRY = [
    # -- 基础 --
    {"name": "赞我",     "cmd": ".赞我",       "desc": "赞你10次",                    "fn": handle_like,           "cat": "基础"},
    {"name": "一言",     "cmd": ".一言",       "desc": "获取一句一言",                 "fn": handle_hitokoto,       "cat": "基础"},
    {"name": "随机数",   "cmd": ".随机数",     "desc": "抽一个1-100的随机数",           "fn": handle_random,         "cat": "基础"},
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
    # -- 彩票 --
    {"name": "买彩票",   "cmd": ".买彩票",     "desc": "购买彩票（需70条消息）",        "fn": None,                            "cat": "彩票"},
    {"name": "我的彩票", "cmd": ".我的彩票",    "desc": "查看彩票号码",                  "fn": None,                            "cat": "彩票"},
    {"name": "开奖记录", "cmd": ".开奖记录",    "desc": "最近开奖结果",                  "fn": None,                            "cat": "彩票"},
    # -- 查询 --
    {"name": "封禁查询", "cmd": ".封禁",       "desc": "<玩家名> 查询MC封禁记录",       "fn": _wrap_ban_query,       "raw": True,  "cat": "查询"},
    {"name": "误封反馈", "cmd": ".误封反馈",    "desc": "<玩家名> 提交误封反馈",         "fn": _wrap_ban_feedback,    "raw": True,  "cat": "查询"},
    # -- 管理员 --
    {"name": "禁言",     "cmd": ".禁言",       "desc": "[@某人] [分钟] 禁言指定成员",    "fn": handle_ban,            "raw": True,  "admin": True, "cat": "管理员"},
    {"name": "解禁",     "cmd": ".解禁",       "desc": "[@某人] 解除禁言",               "fn": handle_unban,          "raw": True,  "admin": True, "cat": "管理员"},
    {"name": "踢人",     "cmd": ".踢人",       "desc": "[@某人] 踢出群成员",             "fn": handle_kick,           "raw": True,  "admin": True, "cat": "管理员"},
    {"name": "全体禁言", "cmd": ".全体禁言",    "desc": "开启全员禁言",                   "fn": _wrap_whole_ban,       "raw": True,  "admin": True, "cat": "管理员"},
    {"name": "解除全体禁言","cmd": ".解除全体禁言","desc": "关闭全员禁言",                "fn": _wrap_whole_unban,     "raw": True,  "admin": True, "cat": "管理员"},
    {"name": "词云",     "cmd": ".词云",       "desc": "查看今日群聊词云",               "fn": handle_wordcloud,                    "admin": True, "gfeature": "wordcloud", "cat": "管理员"},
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
