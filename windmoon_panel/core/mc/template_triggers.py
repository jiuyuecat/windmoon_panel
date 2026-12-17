"""
关键词触发出图
==============

群消息命中「图片模板 → 关键词」时出一张图发回群。这是图片模板最常用的用法：
配一个「我的信息」关键词，玩家在群里发这四个字，就收到一张自己的数据卡片。

    群消息 → 找发送者绑了哪些玩家 → 玩家的服务器 → 关键词匹配 → 渲染 → 发图

## 为什么要按服务器匹配

关键词配置里每个词都带一个「服务器」字段（照 EasyBot 的 `template_keywords.json`，
`token` 存的就是面板的服务器 id）。同一个模板在 A 服和 B 服可以配不同的词，
玩家在 A 服上发词就只该触发 A 服那条 —— 不然一个人会同时收到两份图。

没绑账号、或者不在任何已知服务器上的玩家，只看那些**不挑服务器**的关键词
（`token` 为空）。

## 群级白名单

跟自定义命令一样：`ctx.agroup_enabled()` 没开的群不出图（群组管理里没启用、
或者没同步进列表的群都算没开）。只有关键词命中了才查这一下，普通聊天不付开销。

## 一次消息最多出几张

`/api/mc/admin/templates` 页面上能配出「一个词触发好几个模板」，全渲染一遍会有
十几秒延迟、群里刷一屏图。所以这里最多出 `MAX_IMAGES` 张，多出来的记一条日志 ——
用户看得见「为什么没全出」，而不是以为功能坏了。
"""

import time

from . import ctx, db, render, settings, templates
from .ctx import plain_text

#: 一条群消息最多出几张图（每个模板一张）
MAX_IMAGES = 3

#: OneBot 重连、多个机器人账号或误部署两个面板实例，都可能把同一条群消息
#: 投递两次。这里按 (群号, message_id) 做短 TTL 去重 —— 只认 OneBot 带了
#: message_id 的消息，没带就照旧处理，避免误杀正常的连续相同提问。
_DEDUPE_TTL = 10.0
_RECENT_MESSAGES = {}


def _prune_recent(now: float) -> None:
    """顺手清掉过期记录，别让这个字典随群消息无限增长。"""
    cutoff = now - _DEDUPE_TTL
    for key, seen_at in list(_RECENT_MESSAGES.items()):
        if seen_at < cutoff:
            _RECENT_MESSAGES.pop(key, None)


# ======================================================================
# 上下文
# ======================================================================

async def _accounts_of(uid: str) -> tuple:
    """发送者绑定的玩家 + 这些玩家在哪些服务器上。

    返回 `(players, server_ids)`。没绑账号就是 `([], [])` —— 这时候还能命中的
    只有不挑服务器的关键词（比如在线的群榜单）。

    玩家按绑定先后排（`ctx.players_of`，最早的账号是 1 号），跟「自定义命令」
    那边一致 —— 账号序号就是绑定顺序。
    """
    players = await ctx.players_of(uid)
    servers = []
    for player in players:
        for sid in await ctx.ablocking(db.list_player_servers, player["id"]) or []:
            if sid not in servers:
                servers.append(str(sid))
    return players, servers


def _candidates(server_ids: list) -> list:
    """关键词匹配要试哪些服务器。

    `""` 排在最前（不挑服务器的词优先），再去玩家各自的服务器 —— 顺序决定
    命中顺序，稳定比「碰巧」重要：同一个词在两个服都配了，先出的是通用那张。
    """
    out = [""]
    for sid in server_ids:
        if sid and sid not in out:
            out.append(str(sid))
    return out


def _dedupe(hits: list) -> list:
    """同一个模板被多个服务器各命中一次时只留一条（先命中的那个）。"""
    seen, out = set(), []
    for hit in hits:
        mark = (hit["pid"], hit["key"])
        if mark in seen:
            continue
        seen.add(mark)
        out.append(hit)
    return out


# ======================================================================
# 事件
# ======================================================================

async def on_group_message(ev) -> None:
    text = plain_text(str(ev.text or ""))
    if not text:
        return

    # 关键词表很小（几十条），每次匹配都现读一遍：配置改完立刻生效，
    # 不用为了「改词要重载插件」这种小事留个坑。
    if not await ctx.ablocking(_has_keywords):
        return

    gid, uid = str(ev.gid or ""), str(ev.uid or "")

    players, servers = await _accounts_of(uid)

    hits = []
    for sid in _candidates(servers):
        for hit in await ctx.ablocking(templates.match_on_message, text, sid):
            hit = dict(hit)
            hit["server_id"] = sid
            hits.append(hit)
    hits = _dedupe(hits)
    if not hits:
        return

    # 同一条消息被重复投递时，只处理第一次；否则会渲染并发送两张图。
    # 必须放在关键词命中之后：否则群里任何普通聊天都会占用 message_id 记录，
    # 一旦机器人把不同消息的 message_id 填成同一个值，真正的关键词消息就会被
    # 误判成“重复投递”而静默跳过 —— 表现就是所有模板突然都不触发。
    message_id = (ev.data or {}).get("message_id")
    if message_id is not None:
        key = (gid, str(message_id))
        now = time.monotonic()
        _prune_recent(now)
        if _RECENT_MESSAGES.get(key, 0) > now - _DEDUPE_TTL:
            ctx.info("[模板] 同一条群消息重复投递，已忽略")
            return
        _RECENT_MESSAGES[key] = now

    # 群级白名单：群组管理里没启用这个群（或没同步进列表）就不出图，也不
    # ev.stop() —— 放给后面的插件。命中了才查库，普通聊天不付这次查询。
    group, group_on = await ctx.agroup_enabled(gid)
    if not group_on:
        ctx.info(f"群{{blue}}{ctx.group_label(gid, group)}{{/}}未启用，忽略图片模板关键词")
        return

    ev.stop()       # 这条消息是「要图」的，别再当命令/查询去匹配一遍

    if not render.available():
        # 渲染器没配好：说清楚该去哪配，别让用户对着「发了没反应」猜。
        # 原因多半是面板那个 Python 没装 playwright（面板不自带），所以直接说装法。
        await ctx.asend_group(
            gid, "面板还没配好图片渲染器，模板出不了图。"
                 "请让管理员在面板那个 Python 里装好 Playwright（pip install playwright），"
                 "再到「系统设置 → 图片渲染」看状态。")
        return

    # 权限档：跟「自定义命令」共用一套（0 所有人 / 3 已绑定 / 1 群管理 / 2 仅群主）。
    sender = ev.data.get("sender") or {}
    role = str(sender.get("role") or "member")
    is_admin = await ctx.is_panel_admin(uid)
    allowed = []
    for hit in hits:
        perm = int((hit.get("config") or {}).get("permission") or 0)
        if settings.check_permission(perm, is_panel_admin=is_admin,
                                    group_role=role, has_bound=bool(players)):
            allowed.append(hit)
    if not allowed:
        await ctx.asend_group(gid, "你没有权限使用这个模板")
        return
    hits = allowed

    if len(hits) > MAX_IMAGES:
        ctx.info(f"[模板] 一条消息命中 {len(hits)} 个模板，只出前 {MAX_IMAGES} 张")
        hits = hits[:MAX_IMAGES]

    names = [str(p.get("name") or "") for p in players]
    # 多账号：消息后面可以带账号序号（「我的资历 2」）。没带就出第 1 个账号的图，
    # 并按配置提示玩家还有别的账号。
    index, rest = _pick_account(text, hits, names)

    sent_any = False
    other_used = False
    for hit in hits:
        sid = hit["server_id"]
        target = _other_player(hit, rest)
        if target:
            other_used = True
        try:
            image = await _render_hit(hit, uid, names, index, sid, gid, target)
        except Exception as e:
            ctx.warn(f"[模板] 渲染「{hit['package'].get('name')} / "
                     f"{hit['template'].get('name')}」失败: {type(e).__name__}: {e}")
            continue
        if image:
            await ctx.asend_group(gid, f"[CQ:image,file={image}]")
            sent_any = True

    if sent_any and not other_used:
        await _maybe_tip_accounts(hits, text, names, index, gid)


def _other_player(hit: dict, rest: str) -> str:
    """「允许指定他人」开着时，把关键词后面那段当成玩家名。

    EasyBot 的语义是「我的信息 Steve」看 Steve 的卡片。名字取第一个词 —— MC
    游戏名里不会有空格，免得把一句闲聊当成玩家名。没开这个开关就一律忽略。
    """
    if not rest or not (hit.get("config") or {}).get("specifyOther"):
        return ""
    name = str(rest).split()[0].strip()
    return name if 0 < len(name) <= 32 else ""


def _pick_account(text: str, hits: list, names: list):
    """这条消息要看第几个账号。

    返回 `(index, rest_text)`；index 是账号下标（0 基）。识别不出就当第 1 个。
    """
    word = str(hits[0].get("keyword") or "")
    rest = text[len(word):].strip() if word and text.startswith(word) else ""
    m = ctx.ACCOUNT_ARG_RE.match(rest or "")
    if m and len(names) > 1:
        n = int(m.group(1))
        if 1 <= n <= len(names):
            return n - 1, (m.group(2) or "").strip()
    return 0, rest


async def _maybe_tip_accounts(hits: list, text: str, names: list,
                              index: int, gid: str) -> None:
    """绑了多个账号时提示一下「还有别的账号」。

    只在「多账号提示」开着、且玩家没带序号时提示一次 —— 带序号就说明他知道
    有多个账号，不用再啰嗦。
    """
    if len(names) < 2:
        return
    if index > 0:
        return
    tip = False
    for hit in hits:
        if (hit.get("config") or {}).get("multipleAccountTips"):
            tip = True
            break
    if not tip:
        return
    word = str(hits[0].get("keyword") or "")
    rest = text[len(word):].strip() if word and text.startswith(word) else ""
    if ctx.ACCOUNT_ARG_RE.match(rest or ""):
        return
    await ctx.asend_group(
        gid, f"检测到你绑定了 {len(names)} 个账号。"
             f"试试输入「{word} 2」来查看其他账号。")


async def _render_hit(hit: dict, uid: str, names: list, index: int,
                       server_id: str, gid: str, target: str = "") -> str:
    player = target or (names[index] if 0 <= index < len(names) else "")
    context = templates.build_context(
        user_id=uid, player_name=player, player_names=names,
        server_id=server_id, is_bind=bool(names),
        extra={"type": "message", "group_id": gid, "keyword": hit.get("keyword")})
    # 我们已经在异步侧，渲染是阻塞的 —— 走 arender_template（内部丢线程池），
    # **不能**用 ctx.call：那是给不在循环里的线程用的，在这里调会当场报错。
    png = await templates.arender_template(hit["pid"], hit["key"], context)
    return await ctx.ablocking(render.save_png, png, "template")


def _has_keywords() -> bool:
    """有没有配过任何关键词。一条都没有就不必往下走（大多数用户不会配）。"""
    for _pid, items in (templates.keyword_summary() or {}).items():
        if items:
            return True
    return False
