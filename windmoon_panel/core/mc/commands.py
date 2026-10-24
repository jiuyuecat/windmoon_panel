"""
自定义命令引擎
==============

在群里发一个关键词，面板去服务器上干活，把结果发回群。EasyBot 的 `dp/command.json`：

    "bcc643b0-…": {
      "CommandId": "bcc643b0-…", "CommandName": "总人数-大厅",
      "ImageMode": false, "Type": 2, "EnablePapi": false,
      "Permissions": 2, "CustomRoleId": null, "CustomBindRequired": false,
      "Scopes": [{"KeyWord": "总人数", "Servers": ["<服务器id>"], "EnableRegex": false}],
      "TextOptions": {"Text": ""},
      "RunOptions": {"Commands": [{"Command": ""}]},
      "PapiOptions": {"Text": "…%server_online%/%server_max_players%…"},
      "MultipleAccounts": 1, "MultipleAccountTips": false, "SpecifyOther": false
    }

## Type 决定这条命令干什么

    0  回一段固定文本（TextOptions.Text）
    1  在服务器上执行命令（RunOptions.Commands）
    2  让服务器解析一段 PAPI 文本（PapiOptions.Text），把结果发回群

## 关键词怎么匹配

`Scopes` 是「关键词 → 目标服务器」的映射，一条命令可以有好几个 Scope（真实数据里
「地皮服签到」就同时认「咕咕签到」和「地皮服签到」）。同一个关键词出现在多条命令上
是**故意的**：`总人数` 在四台服务器上各有一条命令，发一次会收到四条（每台一条）。

    EnableRegex=false  消息 == 关键词，或者以「关键词 + 空格」开头（空格后算参数）
    EnableRegex=true   拿关键词当正则搜（用 re.search，不要求从头匹配）

## 文档里查不到的三个字段（EasyBot 主程序闭源）

    MultipleAccounts      用几个绑定账号执行：0 = 全部，N = 前 N 个
    MultipleAccountTips   一次执行了多个账号时，要不要@一下发送者
    SpecifyOther          允许在命令后面指定「替谁执行」

面板按这个语义实现，页面上也照这么说（命令编辑框里有说明）。这三个字段只影响
「这个 QQ 绑了好几个游戏账号」的情况，`OneAccount` 的场景下怎么写都一样。
"""

import re
from typing import Optional

from . import ctx, db, protocol as P, settings

#: 一次群消息最多触发几条命令。关键词撞车 + 一堆服务器时，不设上限会把群刷屏。
MAX_COMMANDS_PER_MESSAGE = 5

#: 面板本地就能替换的变量。其余 `%xxx%` 一律交给服务器的 PlaceholderAPI。
#: 「自定义命令」页要把这份清单显示给用户看，所以是公开名字（不带下划线）。
LOCAL_VARS = ("player_name", "player_uuid", "social_account", "nick",
              "group_id", "server_name", "server")


# ======================================================================
# 匹配
# ======================================================================

_CQ_RE = re.compile(r"\[CQ:[^\]]+\]")


def plain_text(raw: str) -> str:
    """去掉 CQ 码只留纯文本。@机器人 之后跟的关键词要能匹配上。"""
    return _CQ_RE.sub("", raw or "").strip()


def match_scope(cmd: dict, text: str) -> Optional[dict]:
    """这条命令认不认这条消息？认的话返回 {scope, arg}。"""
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
                return {"scope": scope, "arg": text[m.end():].strip()}
        elif text == kw:
            return {"scope": scope, "arg": ""}
        elif text.startswith(kw + " "):
            return {"scope": scope, "arg": text[len(kw):].strip()}
    return None


def active_commands() -> list:
    return [c for c in settings.command_list() if c.get("CommandId") or c.get("id")]


# ======================================================================
# 主入口（挂在 qq.group_message 上）
# ======================================================================

async def on_group_message(ev) -> None:
    text = plain_text(str(ev.text or ""))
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

    ev.stop()       # 这是条命令，别再派发给别的插件

    gid, uid = str(ev.gid or ""), str(ev.uid or "")
    sender = ev.data.get("sender") or {}
    role = str(sender.get("role") or "member")
    nick = str(sender.get("card") or sender.get("nickname") or "")
    roles = await ctx.ablocking(settings.roles_all) or {}

    # 绑定信息权限档（已绑定的用户）和执行阶段都要用，查一次库两边共用
    players = await _players_of(uid)

    # 面板管理员在群里也享受最高权限（和 check_permission 的约定一致）
    is_admin = await _is_panel_admin(uid)

    limit = int((await ctx.acfg("app_options") or {}).get("command_limit") or
                MAX_COMMANDS_PER_MESSAGE)

    ran = 0
    for cmd, found in hits:
        if ran >= max(1, limit):
            ctx.info(f"[命令] 一次消息触发了多于 {limit} 条命令，剩下的不再执行")
            break
        ok = permitted(cmd, is_admin, role, uid, roles, has_bound=bool(players))
        if not ok:
            await ctx.asend_group(gid, f"你没有权限使用「{cmd.get('CommandName') or '该命令'}」")
            ran += 1
            continue
        ran += 1
        try:
            await _run_command(cmd, found, ev, gid, uid, nick, players=players)
        except Exception as e:
            ctx.error(f"[命令] 执行「{cmd.get('CommandName')}」出错: {type(e).__name__}: {e}")
            await ctx.asend_group(gid, f"执行「{cmd.get('CommandName')}」时出错：{e}")


def permitted(cmd: dict, is_admin: bool, role: str, uid: str, roles: dict,
              has_bound: bool = False) -> bool:
    """这条命令这个人能不能用。页面上的「试跑」也走这里 —— 判定只有一份。"""
    return settings.check_permission(
        cmd.get("Permissions", 0), is_panel_admin=is_admin,
        group_role=role, custom_role_id=str(cmd.get("CustomRoleId") or ""),
        roles=roles, has_bound=has_bound)


def describe(cmd: dict, found: dict, *, sender_role: str = "",
             is_panel_admin: bool = False) -> str:
    """一句话说明「这条命令会干什么」，给页面上的匹配测试用。

    刻意用大白话复述 `_run_command` 的分支（而不是把逻辑再写一遍）：这里只要
    「看得懂」，真正执行只有一条路（`_run_command`），说明文字对不上最多是文案问题。
    """
    scope = found.get("scope") or {}
    arg = str(found.get("arg") or "")
    servers = [str(s) for s in (scope.get("Servers") or [])]
    kind = int(cmd.get("Type") or 0)
    if kind == 0:
        return "把固定文本发到群里"
    if not servers:
        return "没有指定服务器，不会执行任何东西"
    where = f"{len(servers)} 台服务器"
    if kind == 2:
        return f"在{where}上解析 PAPI 文本，结果发回群"
    lines = [str((i or {}).get("Command") or "") for i in
             ((cmd.get("RunOptions") or {}).get("Commands") or [])]
    lines = [l for l in lines if l.strip()]
    tail = f"（命令：{lines[0]}{'…' if len(lines) > 1 else ''}）" if lines else ""
    if arg:
        tail += f"，参数「{arg}」会替换 {{arg}}"
    return f"在{where}上执行 {len(lines)} 条命令{tail}"


async def _is_panel_admin(uid: str) -> bool:
    """群里这个人是不是面板管理员。

    面板的账号体系里管理员是**面板用户名**，跟 QQ 号没有天然对应，所以只能靠
    「社交账号 → 玩家 → …」这条链推。推不出来就当普通群成员 —— 宁可让管理员
    在群里没有特权（他可以在面板上操作），也不能误放行。
    """
    if not uid:
        return False
    mapping = await ctx.acfg("command_admin_map")
    qqs = (mapping or {}).get("qq") or []
    return str(uid) in [str(q) for q in qqs]


# ======================================================================
# 执行
# ======================================================================

async def _players_of(uid: str) -> list:
    """发送者绑定的玩家（按绑定顺序没有保证，所以按名字排一下，结果稳定）。"""
    social = await ctx.ablocking(db.find_social_account, "qq", uid)
    if not social:
        return []
    rows = await ctx.ablocking(db.find_players_of_social, "qq", str(social["uuid"])) or []
    return sorted(rows, key=lambda p: str(p.get("name") or ""))


async def _run_command(cmd: dict, found: dict, ev, gid: str, uid: str, nick: str,
                       players: Optional[list] = None) -> None:
    kind = int(cmd.get("Type") or 0)
    scope = found["scope"]
    arg = found["arg"]
    servers = [str(s) for s in (scope.get("Servers") or [])]

    if players is None:
        players = await _players_of(uid)
    if cmd.get("CustomBindRequired") and not players:
        await ctx.asend_group(gid, f"「{cmd.get('CommandName')}」需要先绑定游戏账号，"
                                   f"请在群里发：绑定 <游戏名>")
        return

    # MultipleAccounts：0 = 全部绑定账号，N = 前 N 个。命令里带 %player_name% 时
    # 才会真的按账号逐个执行，否则只用第一个账号的变量渲染（避免重复输出）。
    limit = int(cmd.get("MultipleAccounts") or 0)
    chosen = players[:limit] if limit > 0 else players
    if not chosen:
        chosen = [None]        # 没绑账号也要能跑（比如「赞助」这种纯文本命令）

    base = {
        "player_name": str((players[0] or {}).get("name") or "") if players else "",
        "player_uuid": str((players[0] or {}).get("uuid") or "") if players else "",
        "social_account": uid, "nick": nick, "group_id": gid,
    }

    if kind == 0:
        text = _fill(str((cmd.get("TextOptions") or {}).get("Text") or ""), base, arg)
        if text.strip():
            await ctx.asend_group(gid, text)
        return

    if not servers:
        await ctx.asend_group(gid, f"「{cmd.get('CommandName')}」还没有指定服务器")
        return

    extra = ""
    if cmd.get("MultipleAccountTips") and len(chosen) > 1:
        extra = f"[CQ:at,qq={uid}] 已为 {len(chosen)} 个账号执行\n"

    out_lines = []
    for sid in servers:
        if not ctx.bridge() or not ctx.bridge().is_online(sid):
            out_lines.append(f"「{ctx.server_label(sid)}」不在线")
            continue
        label = ctx.server_label(sid)

        if kind == 2:
            template = str((cmd.get("PapiOptions") or {}).get("Text") or "")
            for who in chosen:
                vars_ = dict(base)
                vars_.update(_player_vars(who))
                vars_["server_name"] = label
                text = _fill(template, vars_, arg)
                resp = await ctx.arequest(sid, P.papi_query(text, vars_["player_name"]))
                out_lines.append(_unwrap(resp, text))
            continue

        # Type 1：执行命令。每个选中的账号跑一遍（RunOptions.Commands 可以有多条）
        for who in chosen:
            vars_ = dict(base)
            vars_.update(_player_vars(who))
            vars_["server_name"] = label
            for item in ((cmd.get("RunOptions") or {}).get("Commands") or []):
                raw = str((item or {}).get("Command") or "").strip()
                if not raw:
                    continue
                line = _fill(raw, vars_, arg)
                resp = await ctx.arequest(
                    sid, P.run_command(line, player_name=vars_["player_name"],
                                       enable_papi=bool(cmd.get("EnablePapi"))))
                out_lines.append(_unwrap(resp, f"{label}: {line}"))

    # ImageMode 走图片模板渲染（S5）。渲染器没就绪时降级成文本 ——
    # 命令不能用「图渲染不出来」当借口什么都不发。
    body = extra + ("\n".join(l for l in out_lines if l is not None) or "（没有输出）")
    if cmd.get("ImageMode"):
        image = await _render_image(cmd, body, base)
        if image:
            await ctx.asend_group(gid, f"[CQ:image,file={image}]")
            return
    await ctx.asend_group(gid, body)


async def _render_image(cmd: dict, body: str, base: dict) -> str:
    """按图片模板渲染命令输出。S5 之前渲染器还没接上，这里返回空串表示「渲染不了」，
    调用方会降级成发文本。"""
    return await render_or_empty("command_card", cmd=cmd, body=body, base=base)


async def render_or_empty(fn_name: str, **kwargs) -> str:
    """图片渲染挂钩：S5 的图片模板引擎（core/mc/render.py）提供 `render_*` 函数。

    没装 / 没配渲染器时返回空串，**这不是错误** —— 调用方会降级成发文本。
    命令不能因为「图渲染不出来」就什么都不发，那等于把「功能没配好」变成「功能坏了」。
    远程命令（core/rcon.py）也走这个挂钩。
    """
    try:
        from . import render
    except ImportError:
        return ""
    fn = getattr(render, fn_name, None)
    if fn is None:
        return ""
    try:
        return await fn(**kwargs) or ""
    except Exception as e:
        ctx.warn(f"[渲染] {fn_name} 失败，已降级为文本: {type(e).__name__}: {e}")
        return ""


def _player_vars(player: Optional[dict]) -> dict:
    if not player:
        return {"player_name": "", "player_uuid": ""}
    return {"player_name": str(player.get("name") or ""),
            "player_uuid": str(player.get("uuid") or "")}


def _unwrap(resp: Optional[dict], fallback: str) -> Optional[str]:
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
    for key in ("result", "text", "message"):
        value = resp.get(key)
        if value:
            return strip_colors(str(value))
    return fallback


def _fill(template: str, vars_: dict, arg: str = "") -> str:
    """替换 `%xxx%` 变量与 `{arg}`（命令后面跟的参数）。

    `%xxx%` 里认不出来的**原样留着** —— 那是要给服务器上的 PlaceholderAPI 解析的
    （`%server_online%` 这类面板根本不知道的东西）。
    """
    out = str(template or "").replace("{arg}", arg or "")
    for key in LOCAL_VARS:
        if key in vars_:
            out = out.replace(f"%{key}%", str(vars_.get(key) or ""))
    return out
