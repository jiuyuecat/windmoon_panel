"""
群名片更改（`dp/robot.json` 的改名部分）
======================================

玩家进服时，把他**在群里**的名片改成游戏名 —— 这样群里的闲聊和游戏里的对话才对得上人。

    enableModifyGroupNickName     总开关
    forceModifyGroupNickName      无视他自己设的名片，直接覆盖
                                  关着时只对「还没设过名片」的人生效
    ignoreIfNameExists            群里已经有同名名片就跳过（避免两个人看起来一样）
    renamePassOwner               群主**不改**
    renamePassAdmin               管理员**不改**
    renamePassCustomRoleId        这个自定义角色里的人不改

## 关于「放行」的语义

EasyBot 的主程序不开源，这几个开关的确切行为只能从字段名推断。面板按
「放行 = 不改他的名片」实现，页面上也照这个说法解释（`rename_preview` 接口会把
判定过程逐步列出来，管理员能立刻看出是哪个开关决定了结果）。如果你的预期不同，
改这一个文件就够了 —— 所有判定都收在 `decide()` 里。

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
            ctx.info(f"[名片] 跳过 {name}（{uid}）在群 {gid}：{why}")
            continue
        try:
            # 不等回执：一次进服可能要改十几个群，逐个等会把事件回调堵住
            await api.set_group_card(int(gid), int(uid), name, wait=False)
            ctx.info(f"[名片] 已把 {uid} 在群 {gid} 的名片改成 {name}")
        except Exception as e:
            ctx.warn(f"[名片] 改 {uid} 在群 {gid} 的名片失败: {type(e).__name__}: {e}")


async def decide(cfg: dict, name: str, info: dict, gid: str, uid: str) -> tuple:
    """要不要改这个人的名片？返回 (改不改, 原因)。

    判定顺序就是页面上 `rename_preview` 列出来的那个顺序 —— 两边用同一套逻辑，
    不然「预览说会改、实际没改」这种对不上账最难查。
    """
    role = str(info.get("role") or "member")
    card = str(info.get("card") or "")

    if cfg.get("renamePassOwner") and role == "owner":
        return False, "群主放行"
    if cfg.get("renamePassAdmin") and role == "admin":
        return False, "管理员放行"

    role_id = str(cfg.get("renamePassCustomRoleId") or "").strip()
    if role_id:
        roles = await ctx.ablocking(settings.roles_all) or {}
        members = [str(m) for m in ((roles.get(role_id) or {}).get("members") or [])]
        if uid in members:
            return False, "自定义角色放行"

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
