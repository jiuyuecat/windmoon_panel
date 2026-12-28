"""
群服互通（`dp/sync.json`）
==========================

一条配置管四件事，字段名照 EasyBot 原样保留（迁移时整段搬过来）：

    游戏 → 群       enable_message / enable_death / enable_enter_exit
                    message_template / death_template / join_template / exit_template
                    触发词 server_key_word，匹配方式 server_sync_type

    群 → 游戏       enable_sync_to_server，触发词 key_word，匹配方式 sync_type
                    模板 group_to_server_template

    跨服广播        enable_sync_message_to_server / enable_sync_death_to_server /
                    enable_sync_join_to_server / enable_sync_exit_to_server
                    模板 sync_to_server_*_template，兜底 notify_server_template

    违禁词          enable_prohibited_word_detection / use_internal_prohibited_word_detection
                    custom_prohibited_words / replace_prohibited_word

配置是**按服务器**存的（`sync.options[<server_id>]`），所以「大厅消息」这种触发词
只把消息发给大厅那台，不会串台。

## 模板占位符

    #server_name   发生在哪台服务器      #player_name  玩家名
    #content       消息正文（含死亡原因）
    #nick          发言人在群里的昵称（群→服 方向）
    #group_name    群名（群→服 方向）

## 关于跨服广播（`enable_sync_*_to_server`）

EasyBot 主程序闭源，这四个开关的确切行为只能从字段名和 `notify_server_template`
（`[#server_name]<#player_name>:#content`，带「来自哪台服」的前缀）推断。
面板按「把这台服的事也广播到**其他在线服务器**的聊天栏」实现 —— 这是唯一让这四个
开关以及它们各自的模板都有意义的解释。页面上也这么写。
"""

import time
from typing import Optional

from . import ctx, db, protocol as P, settings, words

#: 每台服务器每个方向的限流窗口（秒）。同一个玩家连发时不要把服务器刷爆。
_send_window: dict = {}
_SEND_WINDOW = 3


# ======================================================================
# 模板渲染
# ======================================================================

def render_template(template: str, *, server: str = "", player: str = "",
                    content: str = "", nick: str = "", group: str = "") -> str:
    out = str(template or "")
    for token, value in (("#server_name", server), ("#player_name", player),
                         ("#content", content), ("#nick", nick),
                         ("#group_name", group)):
        out = out.replace(token, str(value or ""))
    return out


def _sync_cfg(raw, server_id: str) -> dict:
    """某台服务器的互通设置。`raw` 是调用方已经读出的整份 sync 配置 ——
    一条群消息要按服务器循环取各台的配置，配置只在入口读一次库，这里只做内存查找。"""
    return settings.sync_item(raw, server_id)


# ======================================================================
# 关键词匹配（sync_type / server_sync_type）
# ======================================================================

def match_keyword(text: str, keyword: str, sync_type: int) -> Optional[str]:
    """按 sync_type 判断这条消息该不该同步，该的话返回**去掉触发词**的正文。

        0  全部同步（不要求触发词）
        1  包含触发词（去掉它，前后都算正文）
        2  以触发词开头（去掉它）
    """
    keyword = str(keyword or "")
    body = str(text or "")
    if int(sync_type or 0) == 0:
        return body
    if not keyword:
        return body                      # 选了「有关键词」却没填词 = 不过滤
    if int(sync_type or 0) == 1:
        at = body.find(keyword)
        if at < 0:
            return None
        return (body[:at] + body[at + len(keyword):]).strip()
    if body.startswith(keyword):
        return body[len(keyword):].strip()
    return None


# ======================================================================
# 违禁词
# ======================================================================

def check_words(cfg: dict, text: str) -> tuple:
    """检测违禁词。返回 (通过?, 处理后的文本, 命中的词)。

    没开检测、或者没命中，第一个返回值都是 True。开了替换就把命中处打码，
    没开替换就直接拦下（调用方负责回一句「消息含违禁词」）。
    """
    if not cfg.get("enable_prohibited_word_detection"):
        return True, text, []
    table = words.build(cfg.get("custom_prohibited_words"),
                        use_internal=bool(cfg.get("use_internal_prohibited_word_detection", True)))
    hits = words.detect(text, table)
    if not hits:
        return True, text, []
    if cfg.get("replace_prohibited_word"):
        return True, words.mask(text, hits), [h[0] for h in hits]
    return False, text, [h[0] for h in hits]


# ======================================================================
# 游戏 → 群
# ======================================================================

def _targets(cfg: dict) -> tuple:
    """这条配置要发到哪些群。notify_groups 里存的是群对象（EasyBot 的格式）。"""
    groups = []
    for item in (cfg.get("notify_groups") or []):
        if isinstance(item, dict):
            gid = str(item.get("group_id") or "").split(".")[-1]
        else:
            gid = str(item)
        gid = gid.replace("qq.", "").strip()
        if gid:
            groups.append(gid)
    return groups


async def on_chat(ev) -> None:
    """游戏内聊天 → 群。"""
    await _push(ev, kind="message")


async def on_death(ev) -> None:
    await _push(ev, kind="death")


async def on_enter(ev) -> None:
    await _push(ev, kind="enter")


async def on_exit(ev) -> None:
    await _push(ev, kind="exit")


async def _push(ev, kind: str) -> None:
    sid = str(ev.server_id or "")
    raw = await ctx.ablocking(settings.get, "sync")
    cfg = _sync_cfg(raw, sid)

    switch = {"message": "enable_message", "death": "enable_death",
              "enter": "enable_enter_exit", "exit": "enable_enter_exit"}[kind]
    if not cfg.get(switch):
        return

    content = str(ev.data.get("message") or ev.data.get("raw_text") or "").strip()
    if kind in ("enter", "exit"):
        content = ""
    if kind == "message":
        body = match_keyword(content, cfg.get("server_key_word"),
                             cfg.get("server_sync_type") or 0)
        if body is None:
            return                       # 没带触发词，这条不同步
        content = body
    if kind in ("message", "death") and not content:
        return

    ok, content, _hits = check_words(cfg, content)
    if not ok:
        ctx.info(f"[互通] {sid} 的消息命中违禁词，未同步到群")
        return

    server_name = ctx.server_label(sid)
    player = str(ev.data.get("name") or "")
    template = {
        "message": cfg.get("message_template") or "#server_name(#player_name)：#content",
        "death": cfg.get("death_template") or "#server_name：#content",
        "enter": cfg.get("join_template") or "玩家[#player_name]加入了【#server_name】",
        "exit": cfg.get("exit_template") or "玩家[#player_name]退出了【#server_name】",
    }[kind]
    # 只转义动态值，模板本身由管理员配置，可能含 #server_name 之外的有意内容；
    # 聊天正文/玩家名来自 MC，可包含 `[CQ:...]`，不转义会被 OneBot 当 CQ 段执行。
    text = render_template(template, server=ctx.cq_escape(server_name),
                           player=ctx.cq_escape(player),
                           content=ctx.cq_escape(content))
    if not text.strip():
        return

    for gid in _targets(cfg):
        if not _allow(sid, gid, kind, player):
            continue
        await ctx.asend_group(gid, text)

    # 私聊目标（notify_users 存的是 EasyBot 的社交账号 id）
    for uid in (cfg.get("notify_users") or []):
        target = await ctx.ablocking(_social_qq, str(uid))
        if target:
            await ctx.asend_private(target, text)


async def _social_qq(social_id: str) -> str:
    try:
        acc = db.get_social_account(int(social_id))
    except (TypeError, ValueError):
        return ""
    return str((acc or {}).get("uuid") or "")


def _allow(server_id: str, gid: str, kind: str, player: str = "") -> bool:
    """进服/退服消息的粗限流。

    **只挡 promoted 的进退消息**，聊天和死亡不做限流 —— 有人连续说话是常态，
    把它丢掉等于互通时好时坏，比刷屏更难接受。而进退消息在服务器重启/掉线重连时
    会成批刷出来（几十个人同时上线），那才是真正需要挡的场景。

    粒度是「同一台服 → 同一个群 → 同一个人」，所以甲进服不会影响乙进服。
    """
    if kind not in ("enter", "exit"):
        return True
    key = (server_id, gid, kind, player)
    now = time.time()
    last = _send_window.get(key)
    if last and now - last < _SEND_WINDOW:
        return False
    _send_window[key] = now
    if len(_send_window) > 500:          # 别让它无限长
        for k in [k for k, t in _send_window.items() if now - t > 600]:
            _send_window.pop(k, None)
    return True


# ======================================================================
# 群 → 游戏
# ======================================================================

async def on_group_message(ev) -> None:
    """群消息 → 服务器聊天栏。

    只有「这台服务器配的 notify_groups 里包含这个群」才会转发 —— 一个机器人在
    十几个群里，不筛的话每个群的话都会进游戏。
    """
    gid = str(ev.gid or "")
    # ev.text 是 OneBot 原始消息，可能带 [CQ:at,...]/[CQ:image,...]；先剥成纯文本
    # 再限长，免得 CQ 码字面进游戏聊天栏，也避免长消息刷屏。
    text = ctx.plain_text(str(ev.text or ""))[:200]
    if not text:
        return

    sender = ev.data.get("sender") or {}
    nick = str(sender.get("card") or sender.get("nickname") or ev.uid or "")
    qq = str(ev.uid or "")

    # 谁发的？绑定了哪个玩家？游戏里要说是谁在说话
    player = ""
    if qq:
        social = await ctx.ablocking(db.find_social_account, "qq", qq)
        if social:
            rows = await ctx.ablocking(db.find_players_of_social, "qq", str(social["uuid"])) or []
            if rows:
                player = str(rows[0].get("name") or "")

    # 配置只在入口读一次：库里的 options 按服务器分节，循环里逐台从内存里取。
    raw = await ctx.ablocking(settings.get, "sync")
    for server_id in [str(k) for k in ((raw or {}).get("options") or {})]:
        cfg = _sync_cfg(raw, server_id)
        if not cfg.get("enable_sync_to_server"):
            continue
        if gid not in _targets(cfg):
            continue
        body = match_keyword(text, cfg.get("key_word"), cfg.get("sync_type") or 0)
        if body is None or not body:
            continue

        ok, body, hits = check_words(cfg, body)
        if not ok:
            ctx.info(f"[互通] 群 {gid} 的消息命中违禁词（{'、'.join(hits)}），未同步到游戏")
            continue

        template = cfg.get("group_to_server_template") or "#nick：#content"
        group = await ctx.ablocking(db.get_group, gid)
        line = render_template(template, server=ctx.server_label(server_id),
                               player=player, content=body, nick=nick,
                               group=str((group or {}).get("name") or gid))
        if not line.strip():
            continue
        if not await ctx.ato_server(server_id, P.send_to_chat(line)):
            ctx.info(f"[互通] {ctx.server_label(server_id)} 不在线，群消息没发过去")
        # 带了触发词的（sync_type 1/2）说明这条消息是**专门发给游戏**的，
        # 拦掉后面的命令引擎；sync_type=0「全部同步」时不能拦 ——
        # 那样群里所有命令都失效了。
        if int(cfg.get("sync_type") or 0) != 0:
            ev.stop()
        return         # 一条群消息只往一台服务器发（第一台命中的），避免多服重复刷屏


# ======================================================================
# 跨服广播（服 → 其他服）
# ======================================================================

async def broadcast_to_servers(ev, kind: str) -> None:
    """把一台服的事件广播到**其他**在线服务器。

    用 `SEND_TO_CHAT`（广播不触发聊天事件），所以不会回环 —— 这是能安全做跨服
    广播的前提：A 服广播出去的消息不会再被当成「A 服有人说话」同步一次。
    """
    sid = str(ev.server_id or "")
    raw = await ctx.ablocking(settings.get, "sync")
    cfg = _sync_cfg(raw, sid)
    switch = {
        "message": "enable_sync_message_to_server",
        "death": "enable_sync_death_to_server",
        "enter": "enable_sync_join_to_server",
        "exit": "enable_sync_exit_to_server",
    }.get(kind)
    if not switch or not cfg.get(switch):
        return

    content = str(ev.data.get("message") or ev.data.get("raw_text") or "").strip()
    player = str(ev.data.get("name") or "")
    if kind == "message":
        body = match_keyword(content, cfg.get("server_key_word"),
                             cfg.get("server_sync_type") or 0)
        if body is None:
            return
        content = body
    ok, content, _hits = check_words(cfg, content)
    if not ok:
        return

    template = (cfg.get(f"sync_to_server_{kind}_template")
                or cfg.get("notify_server_template")
                or "[#server_name]<#player_name>:#content")
    line = render_template(template, server=ctx.server_label(sid),
                           player=player, content=content)
    if not line.strip():
        return

    for other in ctx.live_server_ids():
        if other == sid:
            continue                     # 不广播回自己
        await ctx.ato_server(other, P.send_to_chat(line))


async def on_chat_broadcast(ev) -> None:
    await broadcast_to_servers(ev, "message")


async def on_death_broadcast(ev) -> None:
    await broadcast_to_servers(ev, "death")


async def on_enter_broadcast(ev) -> None:
    await broadcast_to_servers(ev, "enter")


async def on_exit_broadcast(ev) -> None:
    await broadcast_to_servers(ev, "exit")
