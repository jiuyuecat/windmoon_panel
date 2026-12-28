"""
绑定流程
========

复刻 EasyBot 的验证码绑定：玩家进服 → 面板拦下并发一个短验证码 → 玩家在群里发
「绑定 <码>」→ 绑定完成，服务器放行。

    MC 插件 ──PLAYER_JOIN──> core/mc/bridge.py 的 _ev_player_join
                                │
                                └─ emit("mc.player_join") ──> 本模块 on_player_join
                                     ├─ 已绑定 / 这台服不要求绑 → 放行（不设 kick）
                                     └─ 要绑 → 生成验证码、写库、拦人（kick=True）

    QQ 群 ──「绑定 1234」──> emit("qq.group_message") ──> on_group_message
                                └─ 校验验证码 → 写绑定关系 → 通知各服务器放行

## 两种模式（`bind_config.basic.mode`）

    0  验证码绑定：进服拦截，把码显示在**踢出提示**里（玩家照抄发到群里），
       玩家在群里发「绑定 <码>」→ 面板拿码认出玩家 → 绑定完成
    1  名字绑定：进服拦截，提示玩家在群里发「绑定 <游戏名>」，
       面板拿名字认出玩家 → 绑定完成

两种模式**都不把验证码发到群里**：验证码是「证明你确实进过服务器」的凭据，
发到群里等于全群都能替别人绑定。EasyBot 的文案里那句「请不要将验证码发送给
其他人」也是这个意思。mode 1 的提示文案 `unbound_social_account_social_mode`
没有 `#code` 占位符，正好印证这条链路不走码。

两条路最终都汇到 `_complete()` —— 落到数据层都是同一件事：把一个 player 和一个
social_account 关联起来。

## 拦截的判据

只有「这台服务器要求必须绑定（`bind_required_servers`）且玩家还没绑」才拦。
不要求绑定的服务器（比如大厅）随便进 —— 迁移过来的配置里 `bind_required_servers`
已经换成了面板的服务器 id。

## 为什么必须当场决定踢不踢

`_ev_player_join` 是个**请求**（带 callback_id），插件那边等着回帧才决定放不放行。
先放进来再踢的话玩家区块都加载完了，等于没拦。代价是这一帧要在插件默认超时
（5 秒，见 MC 插件 `bridge.timeout_seconds`）内回完，所以这里只做快操作：
写一条码记录（毫秒级），不回帧之前等任何网络往返。
"""

import re
import secrets
import time
from typing import Optional

from . import ctx, db, protocol as P, settings

#: 验证码字符集。去掉容易看错的 0/O/1/I/l —— 玩家得在游戏里照着抄。
_DIGITS = "0123456789"
_LOWER = "abcdefghijkmnpqrstuvwxyz"

#: 同一个玩家在这段时间内不会拿到第二张码 —— 掉线重进不该反复作废他手里
#: 那张还没用的码（码只在踢出提示里给本人看，并不发群）。
RESEND_COOLDOWN = 60   # 秒

#: 绑定失败限速：同一「群 + QQ」在 60 秒内连续失败 5 次就暂时不再处理，
#: 防止有人拿群机器人穷举四位验证码（每次失败都要回一条提示）。
_FAIL_LIMIT = 5
_FAIL_WINDOW = 60      # 秒
_FAIL_STATE: dict = {}

#: `#name` 占位符。用正则而不是 `str.replace` 是因为退群消息里有个 `#names`
#: （他名下**所有**游戏名）—— 直接 replace 会把 `#names` 换成 `<玩家名>s`，
#: 群里就会显示「s 将自动解绑」。负向先行断言挡住这种情况。
_NAME_TOKEN = re.compile(r"#name(?!s)")


# ======================================================================
# 生成与查找验证码
# ======================================================================

def make_code(code_length: int, code_mode: int) -> str:
    """按「码长 + 码类型」生成验证码。0 纯数字 / 1 数字+字母 / 2 纯字母。

    字母用**小写**：群里绑定是拿消息文本直接比的，大小写混着来会让「绑定 Ab3d」
    和「绑定 ab3d」变成两张码，平白无故失败。
    """
    length = max(3, min(8, int(code_length or 4)))
    mode = int(code_mode or 0)
    pool = {0: _DIGITS, 2: _LOWER}.get(mode, _DIGITS + _LOWER)
    # 验证码是「进过服」的凭据，必须不可预测；random 的 Mersenne Twister 状态
    # 一旦被推测出来就能枚举出下几张码，改用 secrets（系统 CSPRNG）。
    return "".join(secrets.choice(pool) for _ in range(length))


def _live(row) -> Optional[dict]:
    """一行验证码 → dict；不存在 / 已过期 / 已用返回 None。"""
    if not row:
        return None
    row = dict(row)
    if row.get("used_at") or int(row.get("expire_at") or 0) <= db.now():
        return None
    return row


def find_active_code(player_uuid: str, player_name: str) -> Optional[dict]:
    return _live(db.active_code_of_player(player_uuid, player_name))


def find_by_code(code: str) -> Optional[dict]:
    return _live(db.get_bind_code(str(code or "")))


def _recent(player_uuid: str, player_name: str) -> Optional[dict]:
    return db.latest_code_of_player(player_uuid, player_name, RESEND_COOLDOWN)


# ======================================================================
# 消息模板填充
# ======================================================================

def render_message(template: str, *, name: str = "", user: str = "", why: str = "",
                   code: str = "", deadline: str = "", social: str = "",
                   server: str = "") -> str:
    """填占位符。占位符集合照 EasyBot 的 bind_config.json 抄的，不是猜的：

        #name 进服玩家的名字     #user 绑定的玩家名    #why  失败原因
        #code 验证码             #time 失效时间        <#social_account> 社交账号

    `&` 开头的颜色代码原样保留 —— 游戏里由插件翻译成 §，面板不管。
    """
    out = str(template or "")
    for token, value in (("#user", user), ("#why", why), ("#code", code),
                         ("#time", deadline), ("<#social_account>", social),
                         ("#server_name", server)):
        out = out.replace(token, str(value or ""))
    return _NAME_TOKEN.sub(lambda _m: str(name or ""), out)


def deadline_text(minutes: int) -> str:
    """码的失效时刻（HH:MM:SS）。填 `#time` 占位符用。

    给的是**时刻**不是「还剩几分钟」—— EasyBot 的文案是「请在#time前完成验证」，
    绝对时刻才对得上这句话。
    """
    return time.strftime("%H:%M:%S", time.localtime(db.now() + max(1, int(minutes)) * 60))


# ======================================================================
# 进服拦截（挂在 mc.player_join 上）
# ======================================================================

async def on_player_join(ev) -> None:
    """玩家进服：需要绑定又没绑的，发码 + 拦下。

    **玩家名必须读 `ev.data["name"]`**，不能写 `ev.name` —— `Event` 自己有个同名的
    真实属性存着「事件名」，`ev.name` 拿到的是字符串 `mc.player_join`。
    这个坑不报错、只是把玩家名悄悄换成事件名，踢出提示里就会写着
    「请在群里发：绑定 mc.player_join」。
    """
    name = str(ev.data.get("name") or "")
    uuid = str(ev.data.get("uuid") or "")
    server_id = str(ev.data.get("server_id") or "")
    if not name:
        return

    basic = (await ctx.ablocking(settings.get, "bind_config") or {}).get("basic") or {}
    if server_id not in [str(s) for s in (basic.get("bind_required_servers") or [])]:
        return                      # 这台服不要求绑定，放行

    player = ev.data.get("player") or {}
    if player.get("social_account_id"):
        return                      # 已经绑过了

    messages = await ctx.ablocking(settings.bind_messages, server_id, "")
    if int(basic.get("mode") or 0) == 1:
        # QQ 主动绑定：不在这里发码，拦下并告诉玩家去群里发什么。文案来自
        # `unbound_social_account_social_mode` —— 它和 mode 0 那份的区别是**没有
        # `#code`**，正好对上「群里发名字、由群侧认人」这条链路。
        _set_kick(ev, render_message(
            messages.get("unbound_social_account_social_mode", ""), name=name))
        return

    # ---- 验证码模式 ----
    # 码只出现在踢出提示里（玩家自己看得到），**不发群**。
    row = await ctx.ablocking(find_active_code, uuid, name)
    if row is not None:
        code = str(row.get("code") or "")
    else:
        recent = await ctx.ablocking(_recent, uuid, name)
        if recent is not None:
            code = str(recent.get("code") or "")      # 冷却期内复用刚发的码
        else:
            ttl = max(1, int(basic.get("code_life_time", 5))) * 60
            # 先清掉过期/已用的码腾出码空间，再生成：INSERT OR IGNORE 遇到仍占位
            # 的旧码会插入失败，不能静默覆盖别人那张活跃码。
            await ctx.ablocking(db.purge_bind_codes)
            code = ""
            for _ in range(10):
                candidate = make_code(basic.get("code_length", 4),
                                      basic.get("code_mode", 1))
                # 优先查一下活跃码，绝大多数情况一次就撞不上；真正防并发靠下面
                # create_bind_code(..., overwrite=False) 的原子「冲突不覆盖」。
                if await ctx.ablocking(find_by_code, candidate) is not None:
                    continue
                inserted = await ctx.ablocking(db.create_bind_code, candidate,
                                               name, uuid, server_id, ttl,
                                               overwrite=False)
                if inserted:
                    code = candidate
                    break
            if not code:
                ctx.warn(f"生成绑定验证码连续 10 次冲突，请检查码长/码类型配置")
                return

    _set_kick(ev, render_message(messages.get("unbound_social_account", ""),
                                 name=name, code=code,
                                 deadline=deadline_text(basic.get("code_life_time", 5))))


def _set_kick(ev, text: str) -> None:
    """事件对象上设 kick / kick_message —— bridge._ev_player_join 读的就是这两个。

    `data` 里也放一份：万一将来有别的监听器按字段读（`ev.data["kick"]`），
    两条路都能拿到同一个值，不至于一个设了一个没设。
    """
    try:
        ev.kick = True
        ev.kick_message = text
        ev.data["kick"] = True
        ev.data["kick_message"] = text
    except Exception:
        pass


# ======================================================================
# 群内绑定命令（挂在 qq.group_message 上）
# ======================================================================

def _tail_after(text: str, word: str) -> Optional[str]:
    """消息是不是以 `word` 开头？是则返回后面的部分（去空格），否则 None。

    前缀（`bind_config.basic.general_prefix`）**区分大小写** —— 是用户自己定的，
    自作主张忽略大小写反而让人困惑。
    """
    t = (text or "").strip()
    if not t or not word or not t.startswith(word):
        return None
    return t[len(word):].strip()


def _prune_fails(now: float) -> None:
    """顺手清掉过期/陈旧的失败记录（全在事件循环线程里读写，不需要锁）。"""
    if len(_FAIL_STATE) > 500:
        for key, (_cnt, ts) in list(_FAIL_STATE.items()):
            if now - ts > _FAIL_WINDOW:
                _FAIL_STATE.pop(key, None)
        if len(_FAIL_STATE) > 500:
            _FAIL_STATE.clear()


def _fail_blocked(gid: str, uid: str) -> bool:
    """同一「群 + QQ」在窗口内是否已连续失败到上限。"""
    now = time.monotonic()
    item = _FAIL_STATE.get((gid, uid))
    if not item:
        return False
    cnt, ts = item
    if now - ts > _FAIL_WINDOW:
        _FAIL_STATE.pop((gid, uid), None)
        return False
    return cnt >= _FAIL_LIMIT


def _record_fail(gid: str, uid: str) -> bool:
    """记一次绑定失败。返回 True 表示这次刚好撞到限速阈值 —— 提示语换成限速提示。"""
    now = time.monotonic()
    _prune_fails(now)
    key = (gid, uid)
    cnt, ts = _FAIL_STATE.get(key, (0, now))
    if now - ts > _FAIL_WINDOW:
        cnt, ts = 0, now
    cnt += 1
    _FAIL_STATE[key] = (cnt, ts)
    return cnt >= _FAIL_LIMIT


def _clear_fails(gid: str, uid: str) -> None:
    """绑定成功时清零失败计数。"""
    _FAIL_STATE.pop((gid, uid), None)


async def on_group_message(ev) -> None:
    """群里发「绑定 xxx」。

    按**模式**决定 xxx 当什么解，而不是靠猜形状：mode 0 只认验证码（码是「进过服」
    的凭据，让它退化成凭名字就能绑，等于把拦截白做），mode 1 认游戏名（顺带也认码，
    因为码一定比名字更准）。
    """
    basic = (await ctx.ablocking(settings.get, "bind_config") or {}).get("basic") or {}
    prefix = str(basic.get("general_prefix") or "")
    arg = _tail_after(str(ev.text or ""), "绑定" + prefix)
    if arg is None:
        return

    gid, uid = str(ev.gid or ""), str(ev.uid or "")
    # 群级白名单：群组管理里没启用这个群（或没同步进列表）就不处理绑定。
    # 跟欢迎语 / 退群事件互相独立。这条消息不 ev.stop()，放行给别的插件。
    group, group_on = await ctx.agroup_enabled(gid)
    if not group_on:
        ctx.info(f"群{{blue}}{ctx.group_label(gid, group)}{{/}}未启用，忽略绑定请求")
        return

    messages = await ctx.ablocking(settings.bind_messages, "", gid)
    ev.stop()      # 这是条命令，别再派发给别的插件（复读机之类）

    # 限速要在 ev.stop() 之后、任何查库之前拦住：穷举四位码时别让它继续打库。
    if _fail_blocked(gid, uid):
        await ctx.asend_group(gid, "尝试太频繁，请稍后再试")
        return

    mode = int(basic.get("mode") or 0)
    if not arg:
        hint = "绑定 1234" if mode == 0 else "绑定 Steve"
        await ctx.asend_group(gid, f"请在「绑定」后面加上内容，例如：{hint}")
        return

    # EasyBot 风格的触发留痕（码模式带码，名字模式只记触发）。
    ctx.info(f"用户{{blue}}{uid}{{/}}在群聊{{blue}}{ctx.group_label(gid, group)}{{/}}触发绑定"
             + (f",发送的验证码为{{blue}}{arg}{{/}}" if mode == 0 else ""))

    row = None
    if len(arg) <= 8 and re.fullmatch(r"[A-Za-z0-9]+", arg):
        row = await ctx.ablocking(find_by_code, arg.lower())

    if row is None and mode == 0:
        # 验证码模式：名字在这里没有意义，直接告诉他码不对/过期。
        # （不说「没有找到这个游戏名」—— 那会把人引到完全错误的方向）
        # arg 来自群消息，可能带 [CQ:...]，只转义动态值、不动管理员配的模板。
        limited = _record_fail(gid, uid)
        if limited:
            await ctx.asend_group(gid, "尝试太频繁，请稍后再试")
        else:
            await ctx.asend_group(gid, render_message(
                messages.get("bind_failed", ""), user=ctx.cq_escape(arg),
                why="验证码不对或已过期，请重新进入服务器获取"))
        return

    ok = await _complete(gid, uid, basic, messages, row=row, name="" if row else arg)
    if not ok:
        _record_fail(gid, uid)


async def _social_of(uid: str) -> Optional[dict]:
    """拿发消息这个人的社交账号记录；没有就建一条。

    先按 QQ 号查本地库，查不到再问 QQ 接口要昵称。**接口失败也要建记录** ——
    QQ 掉线不该让绑定功能跟着废掉，昵称回头能在「社交账号」页刷新。

    头像不依赖 QQ 接口：QQ 头像地址是按号拼的，绑定落库时一起写上，避免
    「群里绑完，社交账号页还是默认头像，得手动点刷新」。
    """
    if not uid:
        return None
    avatar_url = db.social_avatar_url("qq", str(uid))
    social = await ctx.ablocking(db.find_social_account, "qq", str(uid))
    if social is not None:
        # 迁移过来的老记录可能没存头像，绑定成功时顺手补上。
        if avatar_url and not social.get("avatar_url"):
            await ctx.ablocking(db.update_social_account, social["id"],
                                avatar_url=avatar_url)
            social["avatar_url"] = avatar_url
        return social
    name = ""
    try:
        api = ctx.qq()
        if api is not None:
            info = await api.get_stranger_info(int(uid), timeout=5)
            if isinstance(info, dict):
                name = str(info.get("nickname") or "")
    except Exception as e:
        ctx.warn(f"取 QQ {uid} 昵称失败: {type(e).__name__}: {e}")
    return await ctx.ablocking(db.upsert_social_account, "qq", str(uid),
                               name or f"QQ {uid}", avatar_url=avatar_url)


async def _find_player(row: Optional[dict], name: str) -> Optional[dict]:
    """定位要绑的玩家。有验证码就走 uuid（重名时不会认错人）。"""
    if row is not None:
        uuid = str(row.get("player_uuid") or "")
        if uuid:
            found = await ctx.ablocking(db.find_player_by_uuid, uuid)
            if found:
                return found
        pname = str(row.get("player_name") or "")
        return await ctx.ablocking(db.find_player_by_name, pname) if pname else None

    found = await ctx.ablocking(db.find_player_by_name, name)
    if found:
        return found
    # 精确匹配不到时试一次忽略大小写 —— 群里手打名字经常漏掉大写。
    # 只在**唯一命中**时才采用，多个候选就老实报失败，别猜。
    # （查询本身在 SQL 里用 lower() 比，不再把几百行拉进 Python。）
    hits = await ctx.ablocking(db.find_players_by_name_ci, name)
    return hits[0] if len(hits) == 1 else None


async def _complete(gid: str, uid: str, basic: dict, messages: dict, *,
                    row: Optional[dict] = None, name: str = "") -> bool:
    """把玩家和社交账号关联起来。验证码绑定和按名字绑定共用这一段。

    返回是否绑定成功 —— 调用方据此累计/清零「绑定失败」限速计数。
    """
    social = await _social_of(uid)
    if social is None:
        await ctx.asend_group(gid, "没能确认你的 QQ 身份，请稍后再试")
        return False

    player = await _find_player(row, name)
    label = name or str((row or {}).get("player_name") or "")
    if player is None:
        why = ("验证码不对或已过期，请重新进服获取"
               if row is not None else "没有找到这个游戏名，请确认拼写（注意大小写）")
        # label 可能是群消息里玩家手打的名字，也可能是库里的玩家名，都要 CQ 转义。
        await ctx.asend_group(gid, render_message(
            messages.get("bind_failed", ""), user=ctx.cq_escape(label),
            why=ctx.cq_escape(why)))
        return False

    target_name = str(player.get("name") or "")
    max_bind = int(basic.get("max_bind_count") or 0)
    ok, why, owner = await _try_bind(player, social, max_bind)
    if not ok:
        # why 里可能拼了对方社交账号的昵称（用户可控），同样要转义。
        reason = f"这个游戏账号{why}" if owner else why
        await ctx.asend_group(gid, render_message(
            messages.get("bind_failed", ""), user=ctx.cq_escape(target_name),
            why=ctx.cq_escape(reason)))
        return False

    if row is not None and row.get("code"):
        await ctx.ablocking(db.consume_bind_code, str(row["code"]))

    await ctx.asend_group(gid, render_message(
        messages.get("bind_success", ""), user=ctx.cq_escape(target_name),
        social=ctx.cq_escape(str(social.get("uuid") or ""))))
    _clear_fails(gid, uid)
    await ctx.aemit("mc.bound", player=player, social=social, group_id=gid, uid=uid)
    await _notify_release(player, social)
    return True


async def _try_bind(player: dict, social: dict, max_bind: int) -> tuple:
    """绑定前最后两道检查 + 落库，`_complete` 与 `confirm_in_game` 共用：

    1. 玩家已经绑在**别的**社交账号名下 → 拒绝；
    2. 过「最大绑定数」限制（db.bind_player_social 内做）→ 落库。

    返回 (ok, why, who)。ok=False 时 why 是能直接填 `#why` 占位符的原因；
    who 是「绑到了谁」的账号名（仅第一种失败时非空 —— 两条入口的这句话文案
    一个带「这个游戏账号」前缀一个不带，所以谁失望谁自己拼，这里不替他们定稿）。
    """
    if player.get("social_account_id") and \
            int(player["social_account_id"]) != int(social["id"]):
        other = await ctx.ablocking(db.get_social_account, player["social_account_id"])
        who = (other or {}).get("name") or (other or {}).get("uuid") or "别的账号"
        return False, f"已经绑定了 {who}", who
    ok, why = await ctx.ablocking(db.bind_player_social, player["id"], social["id"], max_bind)
    return bool(ok), str(why or ""), ""


async def _notify_release(player: dict, social: dict) -> None:
    """通知各服务器「别再拦这个玩家了」。

    用归属表决定发给谁；玩家还没归属记录时发给所有在线服务器 —— 只是一条放行通知，
    多发几台的开销可以接受。
    """
    servers = await ctx.ablocking(db.list_player_servers, player["id"]) or []
    online = ctx.live_server_ids()
    targets = [s for s in servers if s in online] or online
    frame = P.bind_success_notify(str(player.get("name") or ""), social.get("id"),
                                  str(social.get("name") or social.get("uuid") or ""))
    for sid in targets:
        await ctx.ato_server(sid, frame)


# ======================================================================
# 解绑
# ======================================================================

async def on_unbind_message(ev) -> None:
    """群里发「解绑 <游戏名>」—— EasyBot 的绑定成功消息里就是这么引导的。

    只允许本人操作：解绑的目标必须在**发消息这个人**名下，否则谁都能把别人的号解掉。
    """
    basic = (await ctx.ablocking(settings.get, "bind_config") or {}).get("basic") or {}
    if not basic.get("allow_unbind", True):
        return
    arg = _tail_after(str(ev.text or ""), "解绑" + str(basic.get("general_prefix") or ""))
    if arg is None:
        return

    gid, uid = str(ev.gid or ""), str(ev.uid or "")
    group, group_on = await ctx.agroup_enabled(gid)
    if not group_on:
        ctx.info(f"群{{blue}}{ctx.group_label(gid, group)}{{/}}未启用，忽略解绑请求")
        return
    messages = await ctx.ablocking(settings.bind_messages, "", gid)
    ev.stop()

    social = await ctx.ablocking(db.find_social_account, "qq", uid)
    if social is None:
        await ctx.asend_group(gid, render_message(
            messages.get("ub_bind_failed", ""), user=ctx.cq_escape(arg),
            why="你还没有绑定任何游戏账号"))
        return

    mine = await ctx.ablocking(db.find_players_of_social, "qq", str(social["uuid"])) or []
    target = next((p for p in mine if str(p.get("name") or "") == arg), None)
    if target is None:
        await ctx.asend_group(gid, render_message(
            messages.get("ub_bind_failed", ""), user=ctx.cq_escape(arg),
            why=ctx.cq_escape(f"你名下没有叫「{arg}」的游戏账号")))
        return

    await ctx.ablocking(db.unbind_player, target["id"])
    await ctx.asend_group(gid, render_message(
        messages.get("unbind_success", ""), user=ctx.cq_escape(arg)))
    await ctx.aemit("mc.unbound", player=target, social=social, group_id=gid, uid=uid)
    await notify_unbind(str(target.get("name") or ""), str(social.get("uuid") or ""))


async def notify_unbind(player_name: str, social_uuid: str = "") -> None:
    """告诉各服务器：这人被解绑了，还在线的话踢下去（`unbind_kick` 模板）。

    面板上点「解绑」也走这里 —— 一条路径，两边行为一致。
    """
    if not player_name:
        return
    messages = (await ctx.acfg("bind_config") or {}).get("messages") or {}
    frame = P.unbind_notify(player_name,
                            render_message(messages.get("unbind_kick", ""), social=social_uuid))
    for sid in ctx.live_server_ids():
        await ctx.ato_server(sid, frame)


def notify_unbind_sync(player_name: str, social_uuid: str = "") -> None:
    """给 Flask 线程用的同步版本（面板页面上点解绑走这条）。"""
    if not player_name:
        return
    messages = (settings.get("bind_config") or {}).get("messages") or {}
    frame = P.unbind_notify(player_name,
                            render_message(messages.get("unbind_kick", ""), social=social_uuid))
    b = ctx.bridge()
    if b is None:
        return
    for sid in ctx.live_server_ids():
        b.send(sid, frame)


# ======================================================================
# 游戏内输码（MC 插件上报 CONFIRM_BIND）
# ======================================================================

async def confirm_in_game(name: str, uuid: str, code: str, server_id: str) -> dict:
    """插件上报 CONFIRM_BIND（游戏内输码）时的兼容回帧。

    现行 mode 0 绑定流程不放行游戏内输码（码只在踢出提示里给本人，去群里发
    「绑定 <码>」完成），所以这张码没有 `social_uuid` 时走的是错误提示，
    不再引导玩家进服输码。这里返回的消息发给 MC 插件（游戏文本），不做 CQ 转义。
    """
    code = str(code or "").strip().lower()
    if not code:
        return {"success": False, "message": "验证码是空的"}

    basic = (await ctx.ablocking(settings.get, "bind_config") or {}).get("basic") or {}
    messages = await ctx.ablocking(settings.bind_messages, server_id, "")
    row = await ctx.ablocking(find_by_code, code)
    if row is None:
        return {"success": False,
                "message": render_message(messages.get("bind_failed", ""), user=name,
                                          why="验证码不对或已过期")}

    social_uuid = str(row.get("social_uuid") or "")
    # 码上的 QQ 可能还没有本地记录（管理员在面板上代发码时，那个人可能从没在群里
    # 说过话），`_social_of` 会顺手建一条 —— 不然「码是对的，却说过期/来路不明」，
    # 管理员和玩家都看不出哪里错了。
    social = await _social_of(social_uuid) if social_uuid else None
    if social is None:
        return {"success": False,
                "message": "请到群里发送「绑定 <验证码>」完成绑定"}

    player = None
    if uuid:
        player = await ctx.ablocking(db.find_player_by_uuid, uuid)
    if player is None:
        player = await ctx.ablocking(db.find_player_by_name, name)
    if player is None:
        player = await ctx.ablocking(db.upsert_player, name, uuid)

    max_bind = int(basic.get("max_bind_count") or 0)
    ok, why, _owner = await _try_bind(player, social, max_bind)
    if not ok:
        return {"success": False,
                "message": render_message(messages.get("bind_failed", ""), user=name, why=why)}

    await ctx.ablocking(db.consume_bind_code, code)
    await ctx.aemit("mc.bound", player=player, social=social, group_id="", uid=social["uuid"])
    await _notify_release(player, social)
    return {"success": True, "player_name": name,
            "message": render_message(messages.get("bind_success", ""), user=name,
                                      social=str(social.get("uuid") or ""))}


# ======================================================================
# 绑定查询（挂在群内「我的绑定 / 查询 xxx」上）
# ======================================================================

async def on_query_message(ev) -> None:
    """绑定查询（`bind_query_config`）。

    EasyBot 的真实配置里 prefix 是空串、q_self="我的绑定"、q_other="查询"，
    所以「我的绑定」查自己、「查询 <名字或QQ>」查别人。
    `allow_users` 是 false 表示不限，是列表时只有名单里的人能查别人。
    """
    cfg = await ctx.ablocking(settings.get, "bind_query") or {}
    if not cfg.get("enable", True):
        return

    text = ctx.plain_text(str(ev.text or ""))
    prefix = str(cfg.get("prefix") or "")
    q_self = prefix + str(cfg.get("q_self") or "我的绑定")
    q_other = prefix + str(cfg.get("q_other") or "查询")
    gid, uid = str(ev.gid or ""), str(ev.uid or "")

    is_self = bool(cfg.get("enable_self", True)) and text == q_self
    if not is_self and not text.startswith(q_other):
        return

    # 群级白名单：跟「绑定」同一个开关，没启用（或没同步进列表）的群不响应
    group, group_on = await ctx.agroup_enabled(gid)
    if not group_on:
        ctx.info(f"群{{blue}}{ctx.group_label(gid, group)}{{/}}未启用，忽略绑定查询")
        return

    if is_self:
        ev.stop()
        social = await ctx.ablocking(db.find_social_account, "qq", uid)
        if social is None:
            await ctx.asend_group(gid, "你还没有绑定任何游戏账号")
            return
        mine = await ctx.ablocking(db.find_players_of_social, "qq", str(social["uuid"])) or []
        await ctx.asend_group(gid, _render_bind_list(social, mine))
        return

    ev.stop()

    allow = cfg.get("allow_users")
    if isinstance(allow, list) and allow and str(uid) not in [str(a) for a in allow]:
        await ctx.asend_group(gid, "你没有查询他人绑定的权限")
        return

    target = text[len(q_other):].strip()
    if not target:
        await ctx.asend_group(gid, f"用法：{ctx.cq_escape(q_other)} <游戏名或QQ号>")
        return

    if target.isdigit():
        social = await ctx.ablocking(db.find_social_account, "qq", target)
        if social is None:
            await ctx.asend_group(gid, f"QQ {target} 还没有绑定任何账号")
            return
        players = await ctx.ablocking(db.find_players_of_social, "qq", target) or []
        await ctx.asend_group(gid, _render_bind_list(social, players))
        return

    players = await ctx.ablocking(db.find_players_by_name, target) or []
    if not players:
        await ctx.asend_group(gid, f"没有找到玩家「{ctx.cq_escape(target)}」")
        return
    lines = [f"游戏名「{ctx.cq_escape(target)}」的绑定情况："]
    for p in players:
        if p.get("social_account_id"):
            acc = await ctx.ablocking(db.get_social_account, p["social_account_id"])
            who = (acc or {}).get("name") or (acc or {}).get("uuid") or "?"
            lines.append(f"  {ctx.cq_escape(p['name'])} → {ctx.cq_escape(who)}")
        else:
            lines.append(f"  {ctx.cq_escape(p['name'])} → 未绑定")
    await ctx.asend_group(gid, "\n".join(lines))


def _render_bind_list(social: dict, players: list) -> str:
    # 社交账号名来自 QQ 昵称、玩家名来自 MC，都属于用户可控文本，发群前转义。
    who = ctx.cq_escape(social.get("name") or social.get("uuid") or "?")
    if not players:
        return f"账号 {who} 还没有绑定任何游戏账号"
    names = "、".join(ctx.cq_escape(str(p.get("name") or "")) for p in players)
    return f"账号 {who} 绑定了 {len(players)} 个游戏账号：\n{names}"
