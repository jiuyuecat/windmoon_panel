"""
命令类接口：自定义命令 / 命令身份 / 远程命令
============================================

对应侧边栏「命令相关」下的两个页面，外加「群服互通」的配置读写 —— 这三块的共同点
是**配置都是按服务器或按关键词索引的字典**，页面上的每次编辑都要在字典里改一小块，
所以放一个模块里统一处理读写。

字段名照 EasyBot 的 dp 文件（command.json / role_config.json / robot.json 的
rconOptions / sync.json），迁移过来就能直接用，以后回头看也认得。

**命令的 id 是自己生成的 UUID**，不是索引：EasyBot 那边就是这么存的，而且
「地皮服签到」这类命令有好几个关键词（Scopes），用名字当 key 会撞车。
"""

import uuid

from flask import request

from .. import commands as engine
from .. import ctx, db, settings, words
from ..render import strip_colors
from .common import atoi, body, fail, ok, truthy

#: 命令类型：0 回文本 / 1 执行命令 / 2 PAPI 文本（见 core/commands.py 的说明）
TYPE_LABELS = {0: "回复文本", 1: "执行命令", 2: "解析 PAPI 变量"}
TYPE_HINTS = {
    0: "直接把下面的文本发到群里，可以用 #昵称# / %player_name% 这类变量。",
    1: "在服务器上执行命令（可以写多条，按顺序跑）。",
    2: "把一段带 %变量% 的文本交给服务器的 PlaceholderAPI 解析，结果显示在群里。",
}


# ======================================================================
# 自定义命令
# ======================================================================

def commands_get():
    return ok(
        items=settings.command_list(),
        roles=_role_options(),
        servers=ctx.server_options(),
        perm_labels={str(k): v for k, v in settings.PERM_LABELS.items()},
        type_labels={str(k): v for k, v in TYPE_LABELS.items()},
        type_hints={str(k): v for k, v in TYPE_HINTS.items()},
        local_vars=list(engine.LOCAL_VARS),
        command_limit=int((settings.get("app_options") or {}).get("command_limit") or
                          engine.MAX_COMMANDS_PER_MESSAGE),
    )


def _role_options() -> list:
    out = []
    for rid, role in (settings.roles_all() or {}).items():
        if not isinstance(role, dict):
            continue
        out.append({"id": rid, "name": role.get("name") or rid,
                    "members": list(role.get("members") or []),
                    "count": len(role.get("members") or [])})
    out.sort(key=lambda r: str(r.get("name") or ""))
    return out


def _clean_scopes(raw, server_ids) -> list:
    """Scopes 归一化：只留认得出的服务器，关键词去空格、空的不存。

    `Servers` 里出现面板已删掉的服务器 id 时**丢掉它**（并且在结果里报一句），
    不原样留着 —— 留着的话页面上显示「已选 2 台服务器」，实际一台也不在，
    比直接告诉用户「有一台不存在」更难查。
    """
    out = []
    for item in (raw if isinstance(raw, list) else []):
        if not isinstance(item, dict):
            continue
        kw = str(item.get("KeyWord") or "").strip()
        if not kw:
            continue
        servers = [str(s) for s in (item.get("Servers") or []) if str(s) in server_ids]
        out.append({"KeyWord": kw, "Servers": servers,
                    "EnableRegex": truthy(item.get("EnableRegex"))})
    return out


def _clean_commands_list(raw) -> list:
    """RunOptions.Commands 归一化：[{Command: "…"}]，空行丢掉。"""
    out = []
    for item in (raw if isinstance(raw, list) else []):
        text = str((item or {}).get("Command") if isinstance(item, dict) else item or "").strip()
        if text:
            out.append({"Command": text})
    return out


def command_save():
    """新建或修改一条命令。`id` 为空 = 新建。"""
    payload = body()
    cid = str(payload.get("id") or "").strip()
    name = str(payload.get("CommandName") or "").strip()
    if not name:
        return fail("命令名不能为空")
    if len(name) > 40:
        return fail("命令名太长（最多 40 个字）")

    server_ids = {str(s["id"]) for s in ctx.server_options()}
    raw_scopes = payload.get("Scopes") or []
    scopes = _clean_scopes(raw_scopes, server_ids)
    if not scopes:
        return fail("至少要有一个关键词，否则这条命令永远不会被触发")

    # 关键词在不同命令之间重复是**允许的**（真实数据里「总人数」在四台服各一条），
    # 但同一条命令里重复就没意义了 —— 去重，免得群里回两遍。
    seen, uniq = set(), []
    for sc in scopes:
        key = (sc["KeyWord"], sc["EnableRegex"])
        if key in seen:
            continue
        seen.add(key)
        uniq.append(sc)
    scopes = uniq

    ctype = atoi(payload.get("Type"), 0, low=0, high=2)
    runs = _clean_commands_list((payload.get("RunOptions") or {}).get("Commands"))
    if ctype == 1 and not runs:
        return fail("类型是「执行命令」，但一条命令都没填")
    if ctype == 2 and not str((payload.get("PapiOptions") or {}).get("Text") or "").strip():
        return fail("类型是「解析 PAPI 变量」，但文本是空的")
    if ctype in (1, 2) and not any(sc["Servers"] for sc in scopes):
        return fail("执行类命令至少要选一台服务器")

    perm = atoi(payload.get("Permissions"), settings.PERM_EVERYONE, low=0, high=5)
    role_id = str(payload.get("CustomRoleId") or "").strip()
    if perm == settings.PERM_CUSTOM_ROLE and role_id not in (settings.roles_all() or {}):
        return fail("选了「自定义角色」但没选具体角色（先在下面的角色区里建一个）")

    commands_map = dict(settings.commands_all())
    is_new = not cid or cid not in commands_map
    if is_new:
        cid = str(uuid.uuid4())

    item = {
        "CommandId": cid,
        "CommandName": name,
        "ImageMode": truthy(payload.get("ImageMode")),
        "Type": ctype,
        "EnablePapi": truthy(payload.get("EnablePapi")),
        "Permissions": perm,
        "CustomRoleId": role_id or None,
        "CustomBindRequired": truthy(payload.get("CustomBindRequired")),
        "Scopes": scopes,
        "TextOptions": {"Text": str((payload.get("TextOptions") or {}).get("Text") or "")},
        "RunOptions": {"Commands": runs},
        "PapiOptions": {"Text": str((payload.get("PapiOptions") or {}).get("Text") or "")},
        "MultipleAccounts": atoi(payload.get("MultipleAccounts"), 0, low=0, high=100),
        "MultipleAccountTips": truthy(payload.get("MultipleAccountTips")),
        "SpecifyOther": truthy(payload.get("SpecifyOther")),
    }
    commands_map[cid] = item
    settings.save("commands", {"Commands": commands_map})
    return ok(message=("已新建" if is_new else "已保存") + f"命令「{name}」", item=item)


def command_delete():
    payload = body()
    cid = str(payload.get("id") or "")
    commands_map = dict(settings.commands_all())
    item = commands_map.pop(cid, None)
    if item is None:
        return fail("命令不存在", 404)
    settings.save("commands", {"Commands": commands_map})
    return ok(message=f"已删除「{(item or {}).get('CommandName') or cid}」")


def command_duplicate():
    """复制一条命令（换个关键词/服务器再存一份）。

    真实数据里「总人数」在四台服务器上各有一条，只有 Scopes 里的服务器不同。
    手工再填一遍容易漏字段，复制是最顺手的做法。
    """
    payload = body()
    src = dict(settings.commands_all().get(str(payload.get("id") or "")) or {})
    if not src:
        return fail("命令不存在", 404)
    new_id = str(uuid.uuid4())
    src["CommandId"] = new_id
    src["CommandName"] = (str(src.get("CommandName") or "") + " 副本")[:40]
    commands_map = dict(settings.commands_all())
    commands_map[new_id] = src
    settings.save("commands", {"Commands": commands_map})
    return ok(message="已复制", item=src)


def command_test():
    """试跑匹配：给一段群消息，看会命中哪些命令、权限判定结果如何。

    **不真的下发到服务器**（那会真的在服务器上执行命令），只把「谁会被触发、
    以什么权限、发给哪几台服」列出来。匹配和权限判定都直接调引擎里的同一份函数
    （core/commands.py 的 match_scope / permitted），不重写一遍逻辑 ——
    页面上试出来的结果和真实跑起来的必须一致，复制一份判定迟早会跑偏。
    """
    payload = body()
    text = engine.plain_text(str(payload.get("text") or ""))
    if not text:
        return fail("请输入一段群消息")

    role = str(payload.get("role") or "member")
    is_admin = truthy(payload.get("is_admin"))
    uid = str(payload.get("uid") or "").strip()
    roles = settings.roles_all() or {}
    online = set(ctx.live_server_ids())
    names = {str(s["id"]): s["name"] for s in ctx.server_options()}

    # 「已绑定的用户」档要查库；和群里跑命令一样，绑定 = 名下有玩家
    has_bound = False
    if uid:
        social = db.find_social_account("qq", uid)
        if social:
            has_bound = bool(db.find_players_of_social("qq", str(social["uuid"])))

    hits = []
    for cmd in settings.command_list():
        found = engine.match_scope(cmd, text)
        if not found:
            continue
        allowed = engine.permitted(cmd, is_admin, role, uid, roles, has_bound=has_bound)
        perm = int(cmd.get("Permissions") or 0)
        hits.append({
            "id": cmd.get("id"),
            "name": cmd.get("CommandName"),
            "keyword": found["scope"].get("KeyWord"),
            "arg": found["arg"],
            "type": int(cmd.get("Type") or 0),
            "type_label": TYPE_LABELS.get(int(cmd.get("Type") or 0), "未知"),
            "permission": perm,
            "permission_label": settings.PERM_LABELS.get(perm, "未知"),
            "allowed": allowed,
            "describe": engine.describe(cmd, found, sender_role=role,
                                        is_panel_admin=is_admin),
            "servers": [{"id": s, "name": names.get(s, s), "online": s in online}
                        for s in (found["scope"].get("Servers") or [])],
        })

    limit = int((settings.get("app_options") or {}).get("command_limit") or
                engine.MAX_COMMANDS_PER_MESSAGE)
    return ok(text=text, hits=hits, limit=limit,
              will_run=sum(1 for h in hits if h["allowed"]),
              truncated=max(0, len(hits) - max(1, limit)))


# ======================================================================
# 命令身份（自定义角色）
# ======================================================================

def role_save():
    """新建/修改一个自定义角色。成员是一串 QQ 号。"""
    payload = body()
    name = str(payload.get("name") or "").strip()
    if not name:
        return fail("角色名不能为空")
    if len(name) > 30:
        return fail("角色名太长（最多 30 个字）")

    members = payload.get("members")
    if isinstance(members, str):
        members = [x.strip() for x in members.replace("，", ",").replace("\n", ",").split(",")]
    if not isinstance(members, list):
        return fail("成员必须是 QQ 号列表")
    members = [str(m).strip() for m in members if str(m).strip()]
    if not members:
        return fail("角色里至少要有一个 QQ 号")

    roles = dict(settings.roles_all())
    rid = str(payload.get("id") or "").strip()
    is_new = not rid or rid not in roles
    if is_new:
        rid = str(uuid.uuid4())
    roles[rid] = {"name": name, "members": members}
    settings.save("roles", {"roles": roles})
    return ok(message=("已新建" if is_new else "已保存") + f"角色「{name}」",
              item={"id": rid, "name": name, "members": members})


def role_delete():
    payload = body()
    rid = str(payload.get("id") or "")
    roles = dict(settings.roles_all())
    item = roles.pop(rid, None)
    if item is None:
        return fail("角色不存在", 404)

    # 有没有命令/设置还在用这个角色？删掉之后它们会变成「所有人都不能用」，
    # 这是个难查的状态（表现为那条命令突然不响应），所以先在回复里说清楚。
    used_by = []
    for cmd in settings.command_list():
        if str(cmd.get("CustomRoleId") or "") == rid:
            used_by.append(str(cmd.get("CommandName") or cmd.get("id")))
    rename = settings.get("rename_options") or {}
    if str(rename.get("renamePassCustomRoleId") or "") == rid:
        used_by.append("群名片放行")
    console = settings.get("console_options") or {}
    if str(console.get("custom_role_id") or "") == rid:
        used_by.append("远程命令")

    settings.save("roles", {"roles": roles})
    msg = f"已删除角色「{(item or {}).get('name') or rid}」"
    if used_by:
        msg += "，但下面这些地方还在引用它，记得改：「" + "、".join(used_by) + "」"
    return ok(message=msg, used_by=used_by)


# ======================================================================
# 远程命令（面板控制台）
# ======================================================================

def console_get():
    """远程命令页的配置：命令分组、权限、图片模式、回显群。"""
    cfg = settings.get("console_options")
    groups = []
    for item in (cfg.get("keys") or []):
        if not isinstance(item, dict):
            continue
        groups.append({"key": str(item.get("key") or ""),
                       "servers": [str(s) for s in (item.get("servers") or [])]})

    servers = ctx.server_options()
    known = {str(s["id"]) for s in servers}
    grouped = {s for g in groups for s in g["servers"]}
    return ok(
        config={**cfg, "keys": groups},
        servers=servers,
        online=ctx.live_server_ids(),
        perm_labels={str(k): v for k, v in settings.PERM_LABELS.items()},
        roles=_role_options(),
        groups=[{"group_id": g["group_id"], "name": g["name"]} for g in db.list_groups()],
        # 一次命令最多往服务器写多少条历史（面板侧截断，和 db.console_max 一致）
        max_lines=500,
        ungrouped=[s["id"] for s in servers if str(s["id"]) not in grouped],
        stale=sorted(grouped - known),
    )


def console_save():
    """保存远程命令设置。分组（keys）整段替换 —— 页面上是一整块编辑区。"""
    payload = body()
    cfg = settings.get("console_options")

    if "keys" in payload:
        known = {str(s["id"]) for s in ctx.server_options()}
        groups = []
        for item in (payload.get("keys") or []):
            if not isinstance(item, dict):
                continue
            name = str(item.get("key") or "").strip()
            if not name:
                continue
            servers = [str(s) for s in (item.get("servers") or []) if str(s) in known]
            groups.append({"key": name, "servers": servers})
        cfg["keys"] = groups

    if "image_mode" in payload:
        cfg["image_mode"] = truthy(payload.get("image_mode"))
    if "permissions" in payload:
        cfg["permissions"] = atoi(payload.get("permissions"), settings.PERM_GROUP_ADMIN,
                                  low=0, high=4)
    if "custom_role_id" in payload:
        cfg["custom_role_id"] = str(payload.get("custom_role_id") or "").strip()
    if "forward_group" in payload:
        cfg["forward_group"] = atoi(payload.get("forward_group"), 0, low=0)

    settings.save("console_options", cfg)
    saved = settings.get("console_options")
    if int(saved.get("permissions") or 0) == settings.PERM_CUSTOM_ROLE \
            and str(saved.get("custom_role_id") or "") not in (settings.roles_all() or {}):
        return ok(message="已保存，但「自定义角色」还没选具体角色 —— 现在谁都不能用远程命令",
                  config={**saved, "keys": saved.get("keys") or []})
    return ok(message="远程命令设置已保存", config={**saved, "keys": saved.get("keys") or []})


def console_run():
    """给一台或多台服务器下发命令，结果写进控制台历史。

    `server_ids` 一次可以给多台 —— 页面上选了「命令分组」就是这个形状。
    逐台下发、逐台记历史，某台不在线**不影响**其他台：批量下发的场景里，
    因为一台服没连上就整批不发，是最容易让人以为功能坏了的行为。
    """
    bridge = ctx.bridge()
    if bridge is None:
        return fail("双向桥未启用（MC 服务器 → 桥接参数里可以打开）")

    payload = body()
    command = str(payload.get("command") or "").strip()
    if not command:
        return fail("命令不能为空")
    if len(command) > 500:
        return fail("命令太长（最多 500 字）")

    raw = payload.get("server_ids")
    if isinstance(raw, str):
        raw = [x.strip() for x in raw.replace("，", ",").split(",")]
    if not isinstance(raw, list):
        raw = [payload.get("server_id")]
    targets = []
    for sid in raw:
        sid = str(sid or "").strip()
        if sid and sid not in targets:
            targets.append(sid)
    if not targets:
        return fail("没有选择服务器")

    known = {str(s["id"]): s["name"] for s in ctx.server_options()}
    unknown = [s for s in targets if s not in known]
    if unknown:
        return fail("服务器不存在：" + "、".join(unknown), 404)

    player = str(payload.get("player") or "").strip()
    operator = str(payload.get("operator") or "面板").strip() or "面板"

    results = []
    for sid in targets:
        label = known[sid]
        db.add_console(sid, kind="in", content=command, operator=operator)
        if not bridge.is_online(sid):
            out = "这台服务器不在线（插件没连上双向桥）"
            db.add_console(sid, kind="out", content=out, operator="系统")
            results.append({"server_id": sid, "name": label, "success": False,
                            "result": out, "online": False})
            continue
        try:
            # 命令一律以控制台身份执行（这样回显才能被插件捕获、回帧带回）；
            # player 只作为 PAPI 变量的解析上下文，填了就顺带解析 %xxx%
            resp = ctx.call(bridge.run_command(sid, command, player_name=player,
                                               enable_papi=bool(player)),
                            timeout=20, what="远程命令")
        except Exception as e:
            out = f"下发失败：{type(e).__name__}: {e}"
            db.add_console(sid, kind="out", content=out, operator="系统")
            results.append({"server_id": sid, "name": label, "success": False,
                            "result": out, "online": True})
            continue

        if not resp:
            out = "超时未回帧"
            db.add_console(sid, kind="out", content=out, operator="系统")
            results.append({"server_id": sid, "name": label, "success": False,
                            "result": out, "online": True})
            continue

        # 插件回的是命令的原始回显，带 § 颜色码 —— 网页控制台是纯文本，
        # 不洗就显示成 §a 这种字面量
        text = strip_colors(str(resp.get("result") or resp.get("message") or ""))
        good = bool(resp.get("success", True))
        db.add_console(sid, kind="out", content=text or "（无输出）", operator="服务器")
        results.append({"server_id": sid, "name": label, "success": good,
                        "result": text or "（无输出）", "online": True})

    done = [r for r in results if r["success"]]
    failed = [r for r in results if not r["success"]]
    if len(results) == 1:
        message = results[0]["result"]
    else:
        message = f"{len(done)} 台成功" + (f"，{len(failed)} 台失败" if failed else "")

    return ok(results=results, message=message,
              forward_error=_forward_console(results, command, operator),
              success_count=len(done), fail_count=len(failed))


def _forward_console(results, command: str, operator: str) -> str:
    """把这次下发与结果发到回显群（`console_options.forward_group`）。

    回显群是**面板自加**的字段（EasyBot 的 rconOptions 里没有），空着就不发。
    发失败只返回一句原因，不影响下发结果本身 —— 命令已经在服务器上跑过了。
    """
    cfg = settings.get("console_options") or {}
    gid = atoi(cfg.get("forward_group"), 0, low=0)
    if not gid:
        return ""
    if not ctx.qq_available():
        return "QQ 没连接，没能回显"

    lines = [f"【远程命令】{operator}：{command}"]
    for r in results:
        head = f"{r['name']}：" if len(results) > 1 else ""
        lines.append(f"{head}{r['result']}")
    text = "\n".join(lines)

    if cfg.get("image_mode"):
        image = ctx.call(engine.render_or_empty(
            "console_card", title="远程命令", command=command, operator=operator,
            results=results, lines=lines), timeout=25, what="渲染控制台图片")
        if image:
            text = f"[CQ:image,file={image}]"

    sent, err = ctx.send_group(gid, text)
    return "" if sent else f"回显失败：{err}"


def console_history():
    sid = str(request.args.get("server_id") or "")
    limit = atoi(request.args.get("limit"), 100, low=1, high=500)
    return ok(lines=db.list_console(sid, limit=limit), server_id=sid)


def console_clear():
    payload = body()
    sid = str(payload.get("server_id") or "")
    removed = db.clear_console(sid)
    if not removed:
        return ok(message="本来就是空的", removed=0)
    return ok(message=(f"已清掉「{ctx.server_label(sid)}」的 {removed} 条记录"
                       if sid else f"已清掉全部 {removed} 条记录"), removed=removed)


# ======================================================================
# 群服互通（配置面）
# ======================================================================

def sync_get():
    servers = []
    for s in ctx.server_options():
        cfg = settings.sync_of(str(s["id"]))
        servers.append({"id": s["id"], "name": s["name"], **cfg})
    groups = [{"group_id": g["group_id"], "name": g["name"]} for g in db.list_groups()]
    online = ctx.live_server_ids()

    # notify_users 存的是内部 id，页面上要显示成 QQ 号 —— 这里把用到的那些
    # 一次查出来给前端做映射（逐个查会变成 N+1）。
    qq_of_user = {}
    for s in servers:
        for uid in (s.get("notify_users") or []):
            key = str(uid)
            if key in qq_of_user:
                continue
            try:
                acc = db.get_social_account(int(key))
            except (TypeError, ValueError):
                continue
            if acc:
                qq_of_user[key] = str(acc.get("uuid") or "")

    return ok(
        servers=servers, groups=groups, online=online, qq_of_user=qq_of_user,
        internal_words=list(words.INTERNAL_WORDS),
        perm_labels={str(k): v for k, v in settings.PERM_LABELS.items()},
        placeholders={
            "to_group": "#server_name #player_name #content",
            "to_server": "#server_name #player_name #content #nick #group_name",
        },
        sync_types={"0": "全部消息", "1": "包含触发词", "2": "以触发词开头"},
    )


def _clean_id_list(raw, valid) -> list:
    if isinstance(raw, str):
        raw = [x.strip() for x in raw.replace("，", ",").replace("\n", ",").split(",")]
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw:
        value = str(item.get("group_id") if isinstance(item, dict) else item or "").strip()
        value = value.replace("qq.", "").split(".")[-1]
        if value and value in valid and value not in out:
            out.append(value)
    return out


def sync_save():
    """保存某台服务器的互通设置。

    目标群（notify_groups）在 EasyBot 里存的是**群对象**（带名字和头像），
    这里保持同样的形状存（面板上换群后旧名字还在，页面上不用再去查一次群名），
    但只信 `group_id` —— 名字和头像只是显示用的缓存。
    """
    payload = body()
    sid = str(payload.get("server_id") or "").strip()
    if not sid:
        return fail("缺少服务器")
    if not any(str(s["id"]) == sid for s in ctx.server_options()):
        return fail("服务器不存在", 404)

    data = payload.get("config")
    if not isinstance(data, dict):
        return fail("缺少配置内容")

    known_groups = {str(g["group_id"]): g for g in db.list_groups()}
    cfg = dict(settings.sync_of(sid))

    bool_keys = (
        "enable_prohibited_word_detection", "use_internal_prohibited_word_detection",
        "replace_prohibited_word",
        "enable_message", "enable_death", "enable_enter_exit",
        "enable_sync_to_server",
        "enable_sync_message_to_server", "enable_sync_death_to_server",
        "enable_sync_join_to_server", "enable_sync_exit_to_server",
    )
    str_keys = (
        "custom_prohibited_words",
        "message_template", "death_template", "join_template", "exit_template",
        "group_to_server_template", "key_word", "server_key_word",
        "sync_to_server_message_template", "sync_to_server_death_template",
        "sync_to_server_join_template", "sync_to_server_exit_template",
        "notify_server_template",
    )
    for key in bool_keys:
        if key in data:
            cfg[key] = truthy(data.get(key))
    for key in str_keys:
        if key in data:
            cfg[key] = str(data.get(key) or "")
    if "sync_type" in data:
        cfg["sync_type"] = atoi(data.get("sync_type"), 0, low=0, high=2)
    if "server_sync_type" in data:
        cfg["server_sync_type"] = atoi(data.get("server_sync_type"), 0, low=0, high=2)
    if "sync_message_amount" in data:
        cfg["sync_message_amount"] = atoi(data.get("sync_message_amount"), -1, low=-1, high=1000)

    if "notify_groups" in data:
        gids = _clean_id_list(data.get("notify_groups"), set(known_groups))
        cfg["notify_groups"] = []
        for gid in gids:
            g = known_groups.get(gid) or {}
            cfg["notify_groups"].append({
                "platform": "qq", "group_id": gid,
                "name": g.get("name") or "", "avatar": g.get("avatar") or "",
                "ShortId": f"qq.{gid}",
            })

    warn_missing = []
    if "notify_users" in data:
        # 存的是**社交账号的内部 id**（core/sync.py 用它反查 QQ 号）。页面上填的是
        # QQ 号，这里顺手换成内部 id —— 直接存 QQ 号的话，发私聊时按 id 一查就查
        # 到别人头上（QQ 号和内部 id 都是数字）。
        raw = data.get("notify_users")
        if isinstance(raw, str):
            raw = [x.strip() for x in raw.replace("，", ",").replace("\n", ",").split(",")]
        ids, missing = [], []
        for value in (raw if isinstance(raw, list) else []):
            qq = str(value or "").strip()
            if not qq:
                continue
            acc = db.find_social_account("qq", qq)
            if acc is None:
                missing.append(qq)
                continue
            ids.append(str(acc["id"]))
        cfg["notify_users"] = ids
        # 认不出的 QQ 只提示、不阻断：**先落库再说**。原来在这里提前 return 过，
        # 结果是「填了 5 个 QQ、有 1 个没记录」时整份配置都没存进去，页面上还
        # 显示「已保存」—— 用户以为存好了，其实什么都没存。
        warn_missing = missing

    options = dict((settings.get("sync") or {}).get("options") or {})
    options[sid] = cfg
    settings.save("sync", {"options": options})
    if warn_missing:
        return ok(message=f"已保存，但这几个 QQ 面板里没有记录，没存进去：{'、'.join(warn_missing)}"
                          "（先在「社交账号」页里建，或者让他们在群里说一句话）",
                  config=cfg)
    return ok(message=f"「{ctx.server_label(sid)}」的互通设置已保存", config=cfg)


def sync_words_test():
    """违禁词自检：给一句话，看会不会被拦、被打成什么样。

    判定直接调**互通引擎的同一份函数**（core/sync.py 的 check_words）：
    自己再写一遍的话，「试出来没事、发出去被拦」这种对不上账最难查。

    可以带上 `config`（页面上还没保存的那份表单内容），这样「改完先试试、
    合适了再保存」也能走通 —— 只能测已保存的配置就少了半截用处。
    """
    from .. import sync as sync_engine

    payload = body()
    text = str(payload.get("text") or "")
    if not text.strip():
        return fail("请输入一句话")

    sid = str(payload.get("server_id") or "").strip()
    cfg = settings.sync_of(sid) if sid else dict(settings.sync_of(""))
    incoming = payload.get("config")
    if isinstance(incoming, dict):
        for key in ("enable_prohibited_word_detection",
                    "use_internal_prohibited_word_detection",
                    "replace_prohibited_word"):
            if key in incoming:
                cfg[key] = truthy(incoming.get(key))
        if "custom_prohibited_words" in incoming:
            cfg["custom_prohibited_words"] = str(incoming.get("custom_prohibited_words") or "")

    allowed, masked, hits = sync_engine.check_words(cfg, text)
    return ok(allowed=allowed, original=text, masked=masked, hits=hits,
              server_id=sid, server_name=ctx.server_label(sid) if sid else "",
              effective={k: cfg.get(k) for k in
                         ("enable_prohibited_word_detection",
                          "use_internal_prohibited_word_detection",
                          "replace_prohibited_word", "custom_prohibited_words")})


ROUTES = [
    (commands_get, "/api/mc/admin/commands", ["GET"]),
    (command_save, "/api/mc/admin/commands/save", ["POST"]),
    (command_delete, "/api/mc/admin/commands/delete", ["POST"]),
    (command_duplicate, "/api/mc/admin/commands/duplicate", ["POST"]),
    (command_test, "/api/mc/admin/commands/test", ["POST"]),

    (role_save, "/api/mc/admin/roles/save", ["POST"]),
    (role_delete, "/api/mc/admin/roles/delete", ["POST"]),

    (console_get, "/api/mc/admin/console/options", ["GET"]),
    (console_save, "/api/mc/admin/console/options/save", ["POST"]),
    (console_run, "/api/mc/admin/console/run", ["POST"]),
    (console_history, "/api/mc/admin/console", ["GET"]),
    (console_clear, "/api/mc/admin/console/clear", ["POST"]),

    (sync_get, "/api/mc/admin/sync", ["GET"]),
    (sync_save, "/api/mc/admin/sync/save", ["POST"]),
    (sync_words_test, "/api/mc/admin/sync/words", ["POST"]),
]
