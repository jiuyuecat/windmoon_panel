"""
群名片更改（`dp/robot.json` 的改名部分）
======================================

玩家进服时，把他**在群里**的名片改成游戏名 —— 这样群里的闲聊和游戏里的对话才对得上人。

    enableModifyGroupNickName     进服改名总开关（只控制 mc.player_join）
    forceModifyGroupNickName      无视他自己设的名片，直接覆盖
                                  关着时只对「还没设过名片」的人生效
    ignoreIfNameExists            群里已经有同名名片就跳过（避免两个人看起来一样）
    renamePassOwner               群主**不改**
    renamePassAdmin               管理员**不改**
    checkOnGroupMessage           群聊消息检测开关（独立于进服总开关）：玩家每次在
                                  群里发消息都校验名片，不符合就改成游戏 ID
    groupMessageMatchMode         群聊消息检测的匹配方式：contains=包含游戏 ID；
                                  strict=严格等于游戏 ID（都忽略大小写）

## 关于「放行」的语义

EasyBot 的主程序不开源，这几个开关的确切行为只能从字段名推断。面板按
「放行 = 不改他的名片」实现，页面上每个开关的说明也照这个说法写。如果你的预期
不同，改这一个文件就够了 —— 所有判定都收在 `decide()` 里。

## 为什么挂在 mc.player_join 上而不是让绑定流程顺手做

分成两个监听器、两个优先级：绑定流程先跑（可能把人拦下），名片后跑。
被拦下的玩家**不改名片** —— 他还没绑定，改了他的名片反而让人以为他进来了。
"""

from typing import Optional

from . import ctx, db, settings

#: 群成员列表的短缓存：同一波进服（或者一个人反复重连）不用每个群都重新拉一遍。
#: 只在事件循环线程里读写，不需要锁。
_members_cache: dict = {}
_MEMBERS_TTL = 120      # 秒


async def on_player_join(ev) -> None:
    cfg = await ctx.ablocking(settings.get, "rename_options") or {}
    if not cfg.get("enableModifyGroupNickName"):
        return
    if ev.data.get("kick"):
        return                       # 被绑定流程拦下了，别改
    player = ev.data.get("player") or {}
    social_id = player.get("social_account_id")
    if not social_id:
        return                       # 没绑定的玩家不知道是群里哪个人
    social = await ctx.ablocking(db.get_social_account, int(social_id))
    if not social:
        return

    uid = str(social.get("uuid") or "")
    name = str(player.get("name") or "").strip()
    if not uid or not name:
        return

    groups = await ctx.ablocking(db.list_groups) or []
    api = ctx.qq()
    if api is None:
        return

    for group in groups:
        if not group.get("enabled"):
            continue
        gid = str(group["group_id"])
        info = await _member_info(gid, uid)
        if info is None:
            continue                 # 不在这个群（或查不到），跳过
        ok, why = await decide(cfg, name, info, gid, uid)
        if not ok:
            # 跳过/已改这类过程明细降为 DEBUG：一次进服可能过十几个群，
            # 全打出来会把业务事件行（加入/消息）淹掉。失败仍走 WARN。
            ctx.debug(f"[名片] 跳过 {name}（{uid}）在群 {gid}：{why}")
            continue
        try:
            # 不等回执：一次进服可能要改十几个群，逐个等会把事件回调堵住
            await api.set_group_card(int(gid), int(uid), name, wait=False)
            ctx.debug(f"[名片] 已把 {uid} 在群 {gid} 的名片改成 {name}")
        except Exception as e:
            ctx.warn(f"[名片] 改 {uid} 在群 {gid} 的名片失败: {type(e).__name__}: {e}")


async def on_group_message(ev) -> None:
    """玩家在群里发消息时校验他的群名片（`checkOnGroupMessage` 开关）。

    这是**每条群消息都可能触发**的热路径：先看开关，再查群白名单/绑定玩家，最后
    只在名片确实不匹配时才调改名片 API。整个处理包在 try 里 —— 一条消息处理失败
    不能影响事件总线上排后面的监听器。

    与进服改名（`on_player_join`）的区别：
      - 由 `checkOnGroupMessage` 单独控制，**不依赖** `enableModifyGroupNickName`；
      - 只做「匹配就不改、不匹配就改成游戏 ID」，不看 `forceModifyGroupNickName`
        与 `ignoreIfNameExists`（这两个是进服时「要不要覆盖/重名跳过」的设定）；
      - 群主/管理员放行（`renamePassOwner`/`renamePassAdmin`）与群级白名单沿用；
      - 名片与游戏 ID 的比较走 `_card_matches()`，按 `groupMessageMatchMode` 决定
        包含还是严格相等，均不区分大小写。
    """
    try:
        await _handle_group_message(ev)
    except Exception as e:
        ctx.warn(f"[名片] 处理群消息失败: {type(e).__name__}: {e}")


async def _handle_group_message(ev) -> None:
    cfg = await ctx.ablocking(settings.get, "rename_options") or {}
    if not cfg.get("checkOnGroupMessage"):
        return

    gid = str(getattr(ev, "gid", "") or "")
    uid = str(getattr(ev, "uid", "") or "")
    if not gid or not uid:
        return                       # 非群消息 / 没带 QQ 号
    try:
        gid_int, uid_int = int(gid), int(uid)
    except (TypeError, ValueError):
        return                       # 群号/QQ 号不是数字看不懂的载荷，直接忽略

    # 群级白名单：群组管理里没启用的群不处理（与进服改名/命令/模板一致）
    _group, group_on = await ctx.agroup_enabled(gid)
    if not group_on:
        return

    # 这个 QQ 绑定的玩家（按绑定先后排，第一个是主账号）。一个 QQ 可能绑多个玩家。
    players = await ctx.players_of(uid)
    names = []
    for p in players or []:
        name = str((p or {}).get("name") or "").strip()
        if name and name not in names:
            names.append(name)
    if not names:
        return                       # 没绑玩家 / 游戏名为空，不知道改成什么

    # 群名片优先取消息事件 sender 里的 card（没有则用 nickname），sender 缺了
    # 字段（或 role）再问一次群成员信息 —— 与 commands/template_triggers 的取法
    # 一致，同时避免每条群消息都打一次 QQ API。
    sender = ev.data.get("sender") if isinstance(getattr(ev, "data", None), dict) else {}
    if not isinstance(sender, dict):
        sender = {}
    card = str(sender.get("card") or "")
    nick = str(sender.get("nickname") or "")
    role = str(sender.get("role") or "")
    if (not card and not nick) or not role:
        info = await _member_info(gid, uid)
        if info:
            if not card and not nick:
                card = str(info.get("card") or "")
                nick = str(info.get("nickname") or "")
            if not role:
                role = str(info.get("role") or "")
    if not role:
        role = "member"

    if cfg.get("renamePassOwner") and role == "owner":
        return
    if cfg.get("renamePassAdmin") and role == "admin":
        return

    display = card or nick            # 群名片优先；空名片再看 QQ 昵称
    mode = settings.rename_match_mode(cfg.get("groupMessageMatchMode"))
    if any(_card_matches(display, name, mode) for name in names):
        return                        # 已经匹配：包含/严格相等任一游戏 ID 就放行

    target = names[0]                 # 不匹配：改成最早绑定的那个游戏 ID
    api = ctx.qq()
    if api is None:
        return
    try:
        await api.set_group_card(gid_int, uid_int, target, wait=False)
        _update_member_cache_card(gid, uid, target)
        ctx.debug(f"[名片] 群消息检测（{mode}）：把 {uid} 在群 {gid} 的名片"
                  f"「{display}」改成游戏 ID {target}")
    except Exception as e:
        ctx.warn(f"[名片] 改 {uid} 在群 {gid} 的名片失败: {type(e).__name__}: {e}")


def _card_matches(card: str, game_id: str, mode: str = "contains") -> bool:
    """群名片（显示名）是否已经匹配游戏 ID。两种模式都忽略大小写。

    contains: 名片包含游戏 ID 即可（前后缀随意）
    strict:   名片必须严格等于游戏 ID（不能有多余前后缀）
    """
    card_s = str(card or "").casefold()
    id_s = str(game_id or "").casefold()
    if not card_s or not id_s:
        return False
    if mode == "strict":
        return card_s == id_s
    return id_s in card_s


def _update_member_cache_card(gid: str, uid: str, card: str) -> None:
    """改完名片后同步 `_members_cache` 里这个人的名片，避免同名判断读到旧值。"""
    cached = _members_cache.get(str(gid))
    if not cached:
        return
    rows = cached[1] if isinstance(cached, tuple) and len(cached) > 1 else None
    if not isinstance(rows, list):
        return
    for m in rows:
        if isinstance(m, dict) and str(m.get("user_id") or "") == str(uid):
            m["card"] = card


async def decide(cfg: dict, name: str, info: dict, gid: str, uid: str) -> tuple:
    """要不要改这个人的名片？返回 (改不改, 原因)。

    页面上每个开关的说明就是按这个顺序写的。
    """
    role = str(info.get("role") or "member")
    card = str(info.get("card") or "")

    if cfg.get("renamePassOwner") and role == "owner":
        return False, "群主放行"
    if cfg.get("renamePassAdmin") and role == "admin":
        return False, "管理员放行"

    if card == name:
        # 已经是目标名片。开着「强制」时也再设一遍 —— 有些客户端会因为名片里有
        # 特殊字符而显示成别的样子，强制刷一次能把这种情况抹平。
        return (True, "已经是目标名片，强制刷新") if cfg.get("forceModifyGroupNickName") \
            else (False, "名片已经是游戏名")

    if card and not cfg.get("forceModifyGroupNickName"):
        return False, "他已有自定义名片（未开启强制覆盖）"

    if cfg.get("ignoreIfNameExists") and await _name_taken(gid, name, uid):
        return False, "群里已经有同名名片"

    return True, "改名"


async def _member_info(gid: str, uid: str) -> Optional[dict]:
    """群成员信息（含 role 与当前名片）。不在群里返回 None。"""
    api = ctx.qq()
    if api is None:
        return None
    try:
        info = await api.get_group_member_info(int(gid), int(uid), timeout=6)
    except Exception as e:
        ctx.warn(f"[名片] 查群 {gid} 成员 {uid} 失败: {type(e).__name__}: {e}")
        return None
    return info if isinstance(info, dict) else None


async def _name_taken(gid: str, name: str, uid: str) -> bool:
    """群里是否已经有别人用着这个名片。"""
    members = await _members(gid)
    for m in members:
        if str(m.get("user_id") or "") == uid:
            continue
        if str(m.get("card") or "") == name:
            return True
    return False


async def _members(gid: str) -> list:
    import time
    cached = _members_cache.get(gid)
    if cached and time.time() - cached[0] < _MEMBERS_TTL:
        return cached[1]
    api = ctx.qq()
    if api is None:
        return []
    try:
        rows = await api.get_group_member_list(int(gid), timeout=20)
    except Exception as e:
        ctx.warn(f"[名片] 取群 {gid} 成员列表失败: {type(e).__name__}: {e}")
        rows = []
    rows = rows or []
    _members_cache[gid] = (time.time(), rows)
    return rows


def clear_cache() -> None:
    """群成员缓存清掉（面板上改了群、或者刚发生过成员变动时调）。"""
    _members_cache.clear()


async def on_group_card(ev) -> None:
    """群里有人改了名片。

    必须清缓存：缓存里存的是**名片**，而「群里有没有人叫这个名字」正是靠名片判断的。
    不清的话，别人把名片改成 Steve 之后的两分钟内，另一个人进服仍会被改成 Steve，
    群里就出现两个同名的人 —— 而这正是 `ignoreIfNameExists` 要防的事。
    """
    clear_cache()


async def on_group_admin(ev) -> None:
    """群成员的管理身份变了：`role` 存在缓存里，得跟着作废。"""
    clear_cache()
