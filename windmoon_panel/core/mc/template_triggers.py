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

## 一次消息最多出几张

`/api/mc/admin/templates` 页面上能配出「一个词触发好几个模板」，全渲染一遍会有
十几秒延迟、群里刷一屏图。所以这里最多出 `MAX_IMAGES` 张，多出来的记一条日志 ——
用户看得见「为什么没全出」，而不是以为功能坏了。
"""

from . import ctx, db, render, templates
from .commands import plain_text

#: 一条群消息最多出几张图（每个模板一张）
MAX_IMAGES = 3


# ======================================================================
# 上下文
# ======================================================================

async def _accounts_of(uid: str) -> tuple:
    """发送者绑定的玩家 + 这些玩家在哪些服务器上。

    返回 `(players, server_ids)`。没绑账号就是 `([], [])` —— 这时候还能命中的
    只有不挑服务器的关键词（比如在线的群榜单）。
    """
    social = await ctx.ablocking(db.find_social_account, "qq", uid)
    if not social:
        return [], []
    players = await ctx.ablocking(db.find_players_of_social, "qq", str(social["uuid"])) or []
    players = sorted(players, key=lambda p: str(p.get("name") or ""))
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

    ev.stop()       # 这条消息是「要图」的，别再当命令/查询去匹配一遍

    if not render.available():
        # 渲染器没配好：说清楚该去哪配，别让用户对着「发了没反应」猜。
        # 原因多半是面板那个 Python 没装 playwright（面板不自带），所以直接说装法。
        await ctx.asend_group(
            gid, "面板还没配好图片渲染器，模板出不了图。"
                 "请让管理员在面板那个 Python 里装好 Playwright（pip install playwright），"
                 "再到「面板设置 → 系统设置 → 图片渲染」看状态。")
        return

    if len(hits) > MAX_IMAGES:
        ctx.info(f"[模板] 一条消息命中 {len(hits)} 个模板，只出前 {MAX_IMAGES} 张")
        hits = hits[:MAX_IMAGES]

    names = [str(p.get("name") or "") for p in players]
    for hit in hits:
        sid = hit["server_id"]
        try:
            image = await _render_hit(hit, uid, names, sid, gid)
        except Exception as e:
            ctx.warn(f"[模板] 渲染「{hit['package'].get('name')} / "
                     f"{hit['template'].get('name')}」失败: {type(e).__name__}: {e}")
            continue
        if image:
            await ctx.asend_group(gid, f"[CQ:image,file={image}]")


async def _render_hit(hit: dict, uid: str, names: list, server_id: str, gid: str) -> str:
    context = templates.build_context(
        user_id=uid, player_name=(names[0] if names else ""), player_names=names,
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
