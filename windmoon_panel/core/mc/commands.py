"""
自定义命令引擎
==============

在群里发一个关键词，面板去服务器上干活，把结果发回群。EasyBot 的 `dp/command.json`：

    "bcc643b0-…": {
      "CommandId": "bcc643b0-…", "CommandName": "总人数-大厅",
      "ImageMode": false, "Type": 2, "EnablePapi": false,
      "Permissions": 2,
      "Scopes": [{"KeyWord": "总人数", "Servers": ["<服务器id>"], "EnableRegex": false}],
      "TextOptions": {"Text": ""},
      "RunOptions": {"Commands": [{"Command": ""}]},
      "PapiOptions": {"Text": "…%server_online%/%server_max_players%…"},
      "MultipleAccounts": 1, "SpecifyOther": false, "Sort": 0
    }

## Type 决定这条命令干什么

    0  回一段固定文本（TextOptions.Text）
    1  在服务器上执行命令（RunOptions.Commands）
    2  让服务器解析一段 PAPI 文本（PapiOptions.Text），把结果发回群

## 群级白名单（先于一切）

「群组管理」里没启用的群、以及没同步进那个列表的群，一条命令都不执行。
判断统一走 `ctx.agroup_enabled()`（绑定 / 图片模板也用同一个入口）。

命中关键词但群没开时：记一条日志，说明是「群未启用」而不是「命令坏了」，
并且**不** `ev.stop()` —— 这条消息在本面板里不算命令，还要继续流给别的插件。

## 关键词怎么匹配

`Scopes` 是「关键词 → 目标服务器」的映射，一条命令可以有好几个 Scope（真实数据里
「地皮服签到」就同时认「咕咕签到」和「地皮服签到」）。同一个关键词出现在多条命令上
是**故意的**：`总人数` 在四台服务器上各有一条命令，发一次会收到四条（每台一条）。

    EnableRegex=false  消息 == 关键词，或者以「关键词 + 空格」开头（空格后算参数）
    EnableRegex=true   拿关键词当正则搜（用 re.search，不要求从头匹配）

## 多账号（字段名与 EasyBot 对齐）

    MultipleAccounts      0 = 根据选择（默认第 1 个账号，消息后面加序号选别的）
                          1 = 全部执行（每个绑定账号各跑一遍）

    SpecifyOther          允许在命令后面指定「替谁执行」（页面保留开关，暂未接）

    MultiAccountTip       **面板自己加的字段，EasyBot 没有**：关闭后不再在结果末尾
                          追加「💡 提示: 输入 "关键词 2" 查看其他账号」。缺省按开启算。

绑定多个账号时，整条结果只在最前面 @ 一次发送者：

  - 「根据选择」默认只用第 1 个账号，发 `关键词 2` 才切到第 2 个；
  - 「全部执行」每个账号各出一段，但不会每段都 @；
  - 玩家只绑了一个账号时既不加 @，也不追加多账号提示。

## 群聊远程命令（远程命令页）

`on_remote_message` 是另一套更简单的规则：关键词只做前缀，并且必须用空格和命令
隔开（`原版服命令 list`）；空格后面的原文原样作为控制台命令发给规则选的服务器。
规则存在 `remote_commands` 里，和 `commands`
完全分开 —— 它不参与 Type / 图片 / 多账号那套引擎，只按「关键词 → 服务器列表 →
权限档」执行。
"""

import re
from typing import Optional

from . import ctx, db, protocol as P, render, settings

#: 面板本地就能替换的变量。其余 `%xxx%` 一律交给服务器的 PlaceholderAPI。
#: 只在下面 `_fill` 里用 —— 页面上展示的变量示例是 web 那边自己写的，
#: 两侧并不共享这份清单。
LOCAL_VARS = ("player_name", "player_uuid", "social_account", "nick",
              "group_id", "server_name")

#: `#` 开头的短变量（不带结尾 `%`，也不经过 PAPI）。值和 `%server_name%` 是同一个，
#: 只是短 —— 一条命令勾了几台服时结果会逐台各出一段，正文里要标出「这段是哪台服
#: 的」，写成 `%server_name%` 太长。
#: 顺序有意义：长的排前面，否则 `#server_name` 会先被 `#server` 吃掉，变成
#: 「大厅_name」。
SHORT_VARS = (("#server_name", "server_name"), ("#server", "server_name"))


# ======================================================================
# 匹配
# ======================================================================

def match_scope(cmd: dict, text: str) -> Optional[dict]:
    """这条命令认不认这条消息？认的话返回 {scope, arg, keyword}。"""
    for scope in (cmd.get("Scopes") or []):
        if not isinstance(scope, dict):
            continue
        kw = str(scope.get("KeyWord") or "").strip()
        if not kw:
            continue
        if scope.get("EnableRegex"):
            try:
                m = re.search(kw, text)
            except re.error:
                continue                       # 正则写错了不该让整个引擎停摆
            if m:
                return {"scope": scope, "arg": text[m.end():].strip(),
                        "keyword": (m.group(0) or kw).strip()}
        elif text == kw:
            return {"scope": scope, "arg": "", "keyword": kw}
        elif text.startswith(kw + " "):
            return {"scope": scope, "arg": text[len(kw):].strip(), "keyword": kw}
    return None


# ======================================================================
# 主入口（挂在 qq.group_message 上）
# ======================================================================

async def on_group_message(ev) -> None:
    text = ctx.plain_text(str(ev.text or ""))
    if not text:
        return

    commands = await ctx.ablocking(settings.command_list)
    hits = []
    for cmd in commands or []:
        found = match_scope(cmd, text)
        if found:
            hits.append((cmd, found))
    if not hits:
        return

    gid = str(ev.gid or "")

    # 群级白名单：群组管理里没启用这个群（或者这个群根本没同步进列表），
    # 一条命令都不执行。这里**不** ev.stop() —— 它在本面板里不算命令，
    # 放给后面的插件（互通/模板/绑定各自还会查属于它们自己的开关）。
    group, group_on = await ctx.agroup_enabled(gid)
    if not group_on:
        names = "、".join(str((c or {}).get("CommandName") or "?") for c, _ in hits)
        ctx.info(f"群{{blue}}{ctx.group_label(gid, group)}{{/}}未启用，"
                 f"忽略命令[{{blue}}{names}{{/}}]")
        return

    ev.stop()       # 这是条命令，别再派发给别的插件

    uid = str(ev.uid or "")
    sender = ev.data.get("sender") or {}
    role = str(sender.get("role") or "member")
    nick = str(sender.get("card") or sender.get("nickname") or "")

    # 绑定信息权限档（已绑定的用户）和执行阶段都要用，查一次库两边共用
    players = await ctx.players_of(uid)

    # 面板管理员在群里也享受最高权限（和 check_permission 的约定一致）
    is_admin = await ctx.is_panel_admin(uid)

    # 一次命中可能不止一条命令（同一个关键词在多台服务器上各配一条），
    # 群名只查一次，日志里统一用「群号(群名)」。上面查开关时已经拿到群记录了。
    glabel = ctx.group_label(gid, group)

    for cmd, found in hits:
        # EasyBot 风格的触发留痕：谁、在哪个群、触发了哪条命令（权限不够也记）。
        ctx.info(f"用户{{blue}}{uid}({nick or uid}){{/}}在群聊{{blue}}{glabel}{{/}}"
                 f"触发了命令[{{blue}}{cmd.get('CommandName') or '?'}{{/}}]")
        ok = permitted(cmd, is_admin, role, uid, has_bound=bool(players))
        if not ok:
            await ctx.asend_group(gid, "你没有权限使用「"
                                  + ctx.cq_escape(cmd.get("CommandName") or "该命令") + "」")
            continue
        try:
            await _run_command(cmd, found, ev, gid, uid, nick, players=players)
        except Exception as e:
            ctx.error(f"[命令] 执行「{cmd.get('CommandName')}」出错: {type(e).__name__}: {e}")
            await ctx.asend_group(gid, "执行「"
                                  + ctx.cq_escape(cmd.get("CommandName"))
                                  + f"」时出错：{ctx.cq_escape(e)}")


# ======================================================================
# 群聊远程命令（远程命令页的「关键词 → 服务器」规则）
# ======================================================================

async def on_remote_message(ev) -> None:
    """群里的「关键词 + 空格 + 命令」→ 原样下发到规则指定的服务器。

    和自定义命令的分工：自定义命令负责「关键词 → 模板/PAPI/固定命令」那套完整
    引擎；这里只做最直白的一件事 —— 前缀和命令之间用空格隔开，空格后面的整段
    文字就是控制台命令。

    匹配到的规则可能不止一条（同一个前缀配了几台服务器，或者两个前缀都命中），
    全部执行，结果合并成一条群消息发回去。
    """
    text = ctx.plain_text(str(ev.text or ""))
    if not text:
        return

    rules = await ctx.ablocking(settings.remote_command_rules)
    hits = []
    for rule in rules or []:
        if not isinstance(rule, dict):
            continue
        kw = str(rule.get("keyword") or "").strip()
        if not kw:
            continue
        if text == kw:
            hits.append((rule, kw, ""))
        elif text.startswith(kw) and text[len(kw):len(kw) + 1].isspace():
            # 关键词必须完整出现，后面空一格再写命令；不做「关键词直接粘命令」
            # 的匹配（`原版服命令list` 不会被当成 `原版服命令 list`）。
            hits.append((rule, kw, text[len(kw):].strip()))
    if not hits:
        return

    gid = str(ev.gid or "")

    # 同自定义命令：群级白名单没开就整条忽略，也不 ev.stop()。
    group, group_on = await ctx.agroup_enabled(gid)
    if not group_on:
        names = "、".join(kw for _rule, kw, _arg in hits)
        ctx.info(f"群{{blue}}{ctx.group_label(gid, group)}{{/}}未启用，"
                 f"忽略远程命令[{{blue}}{names}{{/}}]")
        return

    ev.stop()       # 这是条远程命令，别再派发给后面模板/绑定等监听器

    uid = str(ev.uid or "")
    sender = ev.data.get("sender") or {}
    role = str(sender.get("role") or "member")
    nick = str(sender.get("card") or sender.get("nickname") or "")
    players = await ctx.players_of(uid)
    is_admin = await ctx.is_panel_admin(uid)

    blocks = []          # (规则关键词, 服务器名, 回显)
    problems = []

    def add_problem(msg: str) -> None:
        if msg not in problems:
            problems.append(msg)

    # 同一个群里的几条规则命中共用一次群名查询（开关检查时已取到群记录）
    glabel = ctx.group_label(gid, group)

    for rule, kw, arg in hits:
        ctx.info(f"用户{{blue}}{uid}({nick or uid}){{/}}在群聊{{blue}}{glabel}{{/}}"
                 f"触发了远程命令[{{blue}}{kw}{{/}}]")

        perm = int(rule.get("permission") or 0)
        if not settings.check_permission(perm, is_panel_admin=is_admin,
                                         group_role=role, has_bound=bool(players)):
            add_problem(f"你没有权限使用「{kw}」")
            continue
        if not arg:
            add_problem(f"在「{kw}」后面加上要执行的命令")
            continue
        if len(arg) > 500:
            add_problem(f"「{kw}」后面的命令太长（最多 500 字）")
            continue

        servers = [str(s) for s in (rule.get("servers") or []) if str(s)]
        if not servers:
            add_problem(f"「{kw}」还没有选择服务器")
            continue

        player_name = str((players[0] or {}).get("name") or "") if players else ""
        operator = "群聊"
        for sid in servers:
            label = ctx.server_label(sid)
            if not (ctx.bridge() and ctx.bridge().is_online(sid)):
                add_problem(f"「{label}」不在线")
                continue
            await ctx.ablocking(db.add_console, sid, kind="in", content=arg,
                                operator=operator)
            try:
                resp = await ctx.arequest(
                    sid, P.run_command(arg, player_name=player_name,
                                       enable_papi=bool(player_name)))
                out = _unwrap(resp, "（无输出）")
            except Exception as e:
                out = f"下发失败：{type(e).__name__}: {e}"
            if not out:
                out = "（无输出）"
            await ctx.ablocking(db.add_console, sid, kind="out", content=out,
                                operator="服务器")
            blocks.append((kw, label, out))

    # 只有一台服务器、一条规则命中时不用加前缀；多台/多条时标清楚是谁回的。
    with_label = len(blocks) > 1 or len(hits) > 1 or bool(problems)
    lines = []
    for kw, label, out in blocks:
        if with_label:
            lines.append(f"【{kw} · {label}】\n{out}")
        else:
            lines.append(out)
    lines.extend(problems)
    body = "\n".join(line for line in lines if line)
    if body:
        # body 含服务器命令回显 / 异常文本，属于 MC 可控内容，发群前转义。
        await ctx.asend_group(gid, ctx.cq_escape(body))


def permitted(cmd: dict, is_admin: bool, role: str, uid: str,
              has_bound: bool = False) -> bool:
    """这条命令这个人能不能用。"""
    return settings.check_permission(
        cmd.get("Permissions", 0), is_panel_admin=is_admin,
        group_role=role, has_bound=has_bound)


# ======================================================================
# 执行
# ======================================================================

def _pick_accounts(cmd: dict, players: list, arg: str):
    """按 EasyBot 的规则挑这次要执行的账号。

    返回 (chosen, index, rest_arg, error)：

      - 只有一个账号（或没绑定）：原样用这一个，序号参数继续当 `{arg}` 用
      - 多个账号 + 消息里带序号：用那个账号，序号从 `{arg}` 里剥掉
      - 多个账号 +「全部执行」：所有账号各跑一遍
      - 多个账号 +「根据选择」：默认第 1 个
    """
    total = len(players)
    if total <= 1:
        return (players[:1] or [None], None, arg, "")

    wanted, rest = None, arg
    m = ctx.ACCOUNT_ARG_RE.match(arg or "")
    if m:
        n = int(m.group(1))
        if not 1 <= n <= total:
            return ([], None, arg, f"你只绑定了 {total} 个账号，没有第 {n} 个")
        wanted = n
        rest = (m.group(2) or "").strip()

    if wanted is not None:
        return ([players[wanted - 1]], wanted, rest, "")
    if int(cmd.get("MultipleAccounts") or 0) == 1:
        return (players, None, arg, "")
    return ([players[0]], 1, arg, "")


async def _run_command(cmd: dict, found: dict, ev, gid: str, uid: str, nick: str,
                       players: Optional[list] = None) -> None:
    kind = int(cmd.get("Type") or 0)
    scope = found["scope"]
    arg = found["arg"]
    keyword = str(found.get("keyword") or "").strip()
    servers = [str(s) for s in (scope.get("Servers") or [])]

    if players is None:
        players = await ctx.players_of(uid)
    players = list(players or [])

    base = {
        "player_name": str((players[0] or {}).get("name") or "") if players else "",
        "player_uuid": str((players[0] or {}).get("uuid") or "") if players else "",
        "social_account": uid, "nick": nick, "group_id": gid,
    }

    if kind == 0:
        text = _fill(str((cmd.get("TextOptions") or {}).get("Text") or ""), base, arg)
        if text.strip():
            mention = f"[CQ:at,qq={uid}]" if cmd.get("ImageMode") else ""
            await _send_result(cmd, text, gid, base, mention=mention)
        return

    if not servers:
        await ctx.asend_group(gid, "「"
                              + ctx.cq_escape(cmd.get("CommandName"))
                              + "」还没有指定服务器")
        return

    chosen, index, arg, err = _pick_accounts(cmd, players, arg)
    if err:
        await ctx.asend_group(gid, ctx.cq_escape(err))
        return

    online, offline = [], []
    for sid in servers:
        if ctx.bridge() and ctx.bridge().is_online(sid):
            online.append(sid)
        else:
            offline.append(f"「{ctx.server_label(sid)}」不在线")

    # 每个账号一整段输出。@ 只加在整条结果最前面，全部执行时也只 @ 一次。
    account_blocks = []
    if kind == 2:
        template = str((cmd.get("PapiOptions") or {}).get("Text") or "")
        for who in chosen:
            vars_ = dict(base)
            vars_.update(_player_vars(who))
            lines = []
            for sid in online:
                vars_["server_name"] = ctx.server_label(sid)
                text = _fill(template, vars_, arg)
                resp = await ctx.arequest(sid, P.papi_query(text, vars_["player_name"]))
                lines.append(_unwrap(resp, text))
            account_blocks.append("\n".join(lines))
    else:
        # Type 1：执行命令。每个选中的账号跑一遍（RunOptions.Commands 可以有多条）
        for who in chosen:
            vars_ = dict(base)
            vars_.update(_player_vars(who))
            lines = []
            for sid in online:
                vars_["server_name"] = ctx.server_label(sid)
                for item in ((cmd.get("RunOptions") or {}).get("Commands") or []):
                    raw = str((item or {}).get("Command") or "").strip()
                    if not raw:
                        continue
                    line = _fill(raw, vars_, arg).strip()
                    if not line:
                        continue
                    resp = await ctx.arequest(
                        sid, P.run_command(line, player_name=vars_["player_name"],
                                           enable_papi=bool(cmd.get("EnablePapi"))))
                    lines.append(_unwrap(resp, f"{ctx.server_label(sid)}: {line}"))
            account_blocks.append("\n".join(lines))

    total = len(players)
    all_mode = int(cmd.get("MultipleAccounts") or 0) == 1
    parts = [block for block in account_blocks if block]

    body = "\n".join(parts)
    # @ 单独放消息里，不塞进 body：图片模式下 body 会画进卡片，
    # CQ 码会变成卡片里的一行字；实际 @ 要在图片外面由 QQ 渲染。
    # 图片模式一律 @ 发送者（和 PAPI 图片回复一致）；文字模式仍是多账号才 @。
    mention = (f"[CQ:at,qq={uid}]"
               if cmd.get("ImageMode") or (total > 1 and body) else "")
    if offline:
        body = (body + "\n" if body else "") + "\n".join(offline)
    if not body:
        body = "（没有输出）"

    # 多账号提醒：只有「根据选择」、确实有多个账号、并且这条命令没关掉提示时才追加。
    # `MultiAccountTip` 缺省（老数据没这个字段）按开启算，和加开关之前的行为一致。
    tip_on = cmd.get("MultiAccountTip")
    if total > 1 and not all_mode and (tip_on is None or bool(tip_on)):
        other = (index + 1) if index and index < total else 1
        tip_kw = keyword or str(cmd.get("CommandName") or "").strip()
        body += f'\n💡 提示: 输入 "{tip_kw} {other}" 查看其他账号。'

    # ImageMode 走图片模板渲染（S5）。渲染器没就绪时降级成文本 ——
    # 命令不能用「图渲染不出来」当借口什么都不发。
    await _send_result(cmd, body, gid, base, mention=mention)


async def _send_result(cmd: dict, body: str, gid: str, base: dict,
                       mention: str = "") -> None:
    """按 ImageMode 发图或发文字；渲染失败时降级为文本。

    mention 是 CQ @ 码，只拼在最终消息前面，不参与卡片渲染。
    """
    prefix = f"{mention}\n" if mention else ""
    if cmd.get("ImageMode"):
        # 图片模式把 body 画进卡片 HTML（render.py 里已做 HTML 转义），
        # 最终只发有意拼好的 @ 与 [CQ:image] 两段，不转义整条消息。
        image = await _render_image(cmd, body, base)
        if image:
            await ctx.asend_group(gid, f"{prefix}[CQ:image,file={image}]")
            return
    # 文本模式的 body 含 _fill 替换进去的 %nick%（群名片）、{arg} 以及服务器
    # 命令回显，都是用户/MC 可控文本；只在发群前转义正文，不动 prefix 里的
    # [CQ:at,qq=...]。管理员模板本身的有意 CQ 段也保留。
    await ctx.asend_group(gid, f"{prefix}{ctx.cq_escape(body)}")


async def _render_image(cmd: dict, body: str, base: dict) -> str:
    """按图片模板渲染命令输出。渲染器没就绪时返回空串表示「渲染不了」，
    调用方会降级成发文本。"""
    return await render_or_empty(cmd=cmd, body=body, base=base)


async def render_or_empty(**kwargs) -> str:
    """图片渲染挂钩：调 `core/mc/render.py` 的 `command_card` 出图。

    没装 / 没配渲染器时返回空串，**这不是错误** —— 调用方会降级成发文本。
    命令不能因为「图渲染不出来」就什么都不发，那等于把「功能没配好」变成「功能坏了」。
    """
    try:
        return await render.command_card(**kwargs) or ""
    except Exception as e:
        ctx.warn(f"[渲染] command_card 失败，已降级为文本: {type(e).__name__}: {e}")
        return ""


def _player_vars(player: Optional[dict]) -> dict:
    if not player:
        return {"player_name": "", "player_uuid": ""}
    return {"player_name": str(player.get("name") or ""),
            "player_uuid": str(player.get("uuid") or "")}


def _unwrap(resp: Optional[dict], fallback: str) -> str:
    """把服务器回帧里的文本取出来。

    三种回帧字段名都得认：PAPI 查询回 `text`，跑命令回 `result`，
    出错回 `message`。漏掉哪个都会让「命令明明执行了、群里却显示原样变量」
    这种看起来像没生效的现象。

    取出来还要洗掉 MC 颜色码（`§a` 这类）：插件回的是命令的**原始回显**，
    带色；群里是纯文本，不洗就显示成 `§a签到成功` 这种字面量。
    """
    if resp is None:
        return "（服务器没有响应）"
    if resp.get("success") is False:
        return str(resp.get("message") or "（执行失败）")
    from .render import strip_colors
    value = P.frame_text(resp, ("result", "text", "message"))
    if value is not None:
        return strip_colors(value)
    return fallback


def _fill(template: str, vars_: dict, arg: str = "") -> str:
    """替换 `%xxx%` 变量、`#xxx` 短变量与 `{arg}`（命令后面跟的参数）。

    `%xxx%` 里认不出来的**原样留着** —— 那是要给服务器上的 PlaceholderAPI 解析的
    （`%server_online%` 这类面板根本不知道的东西）。

    这里**不做** CQ 转义：`_fill` 的结果也会当作控制台命令下发到 MC 服务器，
    转义会把 `&` 变成 `&amp;`。发群文本（含 `%nick%`、`{arg}`、服务器回显）
    统一在 `_send_result` 的最后一个发送点用 `ctx.cq_escape()` 转义正文。
    """
    out = str(template or "").replace("{arg}", arg or "")
    for key in LOCAL_VARS:
        if key in vars_:
            out = out.replace(f"%{key}%", str(vars_.get(key) or ""))
    # 短变量：按 SHORT_VARS 的顺序换，长的在前，免得 `#server_name` 被 `#server`
    # 啃成「大厅_name」。空值也照换 —— 正文里留个 `#server` 比留空更莫名其妙。
    for token, key in SHORT_VARS:
        if key in vars_:
            out = out.replace(token, str(vars_.get(key) or ""))
    return out
