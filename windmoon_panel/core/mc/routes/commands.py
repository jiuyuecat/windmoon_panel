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

from flask import request, send_file

from .. import db, fonts, settings, words
from ..ctx import bridge, call, live_server_ids, server_label, server_options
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
        servers=server_options(),
    )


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


def _next_sort(commands_map: dict) -> int:
    """新命令排到末尾：取现有最大 Sort + 1。"""
    values = []
    for cmd in commands_map.values():
        if not isinstance(cmd, dict):
            continue
        try:
            values.append(int(cmd.get("Sort")))
        except (TypeError, ValueError):
            pass
    return (max(values) if values else -1) + 1


def command_save():
    """新建或修改一条命令。`id` 为空 = 新建。"""
    payload = body()
    cid = str(payload.get("id") or "").strip()
    name = str(payload.get("CommandName") or "").strip()
    if not name:
        return fail("命令名不能为空")
    if len(name) > 40:
        return fail("命令名太长（最多 40 个字）")

    server_ids = {str(s["id"]) for s in server_options()}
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

    perm = atoi(payload.get("Permissions"), settings.PERM_EVERYONE, low=0, high=3)

    commands_map = dict(settings.commands_all())
    settings.ensure_command_sort(commands_map)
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
        "Scopes": scopes,
        "TextOptions": {"Text": str((payload.get("TextOptions") or {}).get("Text") or "")},
        "RunOptions": {"Commands": runs},
        "PapiOptions": {"Text": str((payload.get("PapiOptions") or {}).get("Text") or "")},
        "MultipleAccounts": atoi(payload.get("MultipleAccounts"), 0, low=0, high=1),
        "SpecifyOther": truthy(payload.get("SpecifyOther")),
        "Sort": _next_sort(commands_map) if is_new
                else int(commands_map.get(cid, {}).get("Sort") or 0),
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
    settings.ensure_command_sort(commands_map)
    src["Sort"] = _next_sort(commands_map)
    commands_map[new_id] = src
    settings.save("commands", {"Commands": commands_map})
    return ok(message="已复制", item=src)


def command_reorder():
    """保存命令卡片拖动后的顺序（整段替换 Sort）。"""
    ids = body().get("ids")
    if not isinstance(ids, list):
        return fail("排序格式不对")
    commands_map = dict(settings.commands_all())
    if not commands_map:
        return ok(message="没有可排序的命令")

    ordered = []
    seen = set()
    for raw in ids:
        cid = str(raw or "").strip()
        if cid and cid in commands_map and cid not in seen:
            seen.add(cid)
            ordered.append(cid)
    if not ordered:
        return fail("没有找到要排序的命令")

    pos = 0
    for cid in ordered:
        commands_map[cid]["Sort"] = pos
        pos += 1
    # 页面没传的（理论上不会有）统一放末尾，避免它们丢掉顺序
    for cid, cmd in commands_map.items():
        if cid not in seen and isinstance(cmd, dict):
            cmd["Sort"] = pos
            pos += 1
    settings.save("commands", {"Commands": commands_map})
    return ok(message="已保存排序", ids=ordered)


# ======================================================================
# 自定义命令图片模式：字体管理
# ======================================================================

def command_font_get():
    return ok(font=fonts.current_font())


def command_font_upload():
    """上传命令图片模式的自定义字体（multipart 字段名：file）。"""
    f = request.files.get("file")
    if f is None:
        return fail("没有收到字体文件")
    try:
        font = fonts.save_font(f)
    except ValueError as exc:
        return fail(str(exc))
    except Exception as exc:
        return fail(f"保存字体失败：{type(exc).__name__}: {exc}")
    return ok(message="字体已上传", font=font)


def command_font_delete():
    removed = fonts.delete_font()
    if not removed:
        return fail("当前没有自定义字体")
    return ok(message="已删除自定义字体")


def command_font_file():
    """给字体管理弹窗做预览用；实际出图仍由 render.py 以 base64 内嵌。"""
    path = fonts.font_path()
    if not path:
        return fail("当前没有自定义字体", 404)
    resp = send_file(path, mimetype=fonts.font_mime(path.rsplit(".", 1)[-1]),
                     conditional=True)
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ======================================================================
# 远程命令（面板控制台）
# ======================================================================

def console_get():
    """远程命令页需要的数据：可选服务器、在线状态、群聊触发规则。"""
    rules = []
    for item in settings.remote_command_rules():
        if not isinstance(item, dict):
            continue
        rules.append({
            "id": str(item.get("id") or ""),
            "keyword": str(item.get("keyword") or ""),
            "servers": [str(s) for s in (item.get("servers") or []) if str(s)],
            "permission": atoi(item.get("permission"), settings.PERM_GROUP_ADMIN, low=0, high=3),
        })
    return ok(
        servers=server_options(),
        online=live_server_ids(),
        rules=rules,
    )


def console_rules_save():
    """保存远程命令的群聊触发规则（整段替换）。

    一条规则 = 关键词 + 若干目标服务器 + 权限档。同一关键词可以配多台服务器；
    完全重复的「关键词 + 服务器组合」去重，免得一条消息把同一条命令发两遍。
    """
    raw = body().get("rules")
    if not isinstance(raw, list):
        return fail("规则格式不对")

    known = {str(s["id"]) for s in server_options()}
    rules, seen = [], set()
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            continue
        keyword = str(item.get("keyword") or "").strip()
        if not keyword:
            return fail(f"第 {idx + 1} 条规则还没填关键词")
        if len(keyword) > 40:
            return fail(f"第 {idx + 1} 条规则的关键词太长（最多 40 字）")

        servers = []
        for sid in (item.get("servers") or []):
            sid = str(sid or "").strip()
            if sid in known and sid not in servers:
                servers.append(sid)
        if not servers:
            return fail(f"第 {idx + 1} 条规则还没选服务器")

        key = (keyword, tuple(servers))
        if key in seen:
            continue
        seen.add(key)
        rules.append({
            "id": str(item.get("id") or "").strip() or str(uuid.uuid4()),
            "keyword": keyword,
            "servers": servers,
            "permission": atoi(item.get("permission"), settings.PERM_GROUP_ADMIN,
                               low=0, high=3),
        })

    if len(rules) > 100:
        return fail("规则太多了（最多 100 条）")
    settings.save("remote_commands", {"rules": rules})
    return ok(message=f"已保存 {len(rules)} 条规则", rules=rules)


def console_run():
    """给一台服务器下发命令，结果写进控制台历史。

    接口仍接受 `server_ids` 数组（保留批量形状），页面上从下拉框只选一台。
    某台不在线不影响其他台：批量下发的场景里，因为一台服没连上就整批不发，
    是最容易让人以为功能坏了的行为。
    """
    # 局部变量别叫 bridge：它和模块顶部导入的 bridge() 同名，赋值会让整个函数
    # 里的 bridge 变成局部变量，右边的 bridge() 反而读不到（UnboundLocalError）。
    b = bridge()
    if b is None:
        return fail("双向桥未运行（面板 → 玩家反馈 → 桥接参数）")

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

    known = {str(s["id"]): s["name"] for s in server_options()}
    unknown = [s for s in targets if s not in known]
    if unknown:
        return fail("服务器不存在：" + "、".join(unknown), 404)

    player = str(payload.get("player") or "").strip()
    operator = str(payload.get("operator") or "面板").strip() or "面板"

    results = []
    for sid in targets:
        label = known[sid]
        db.add_console(sid, kind="in", content=command, operator=operator)
        if not b.is_online(sid):
            out = "这台服务器不在线（插件没连上双向桥）"
            db.add_console(sid, kind="out", content=out, operator="系统")
            results.append({"server_id": sid, "name": label, "success": False,
                            "result": out, "online": False})
            continue
        try:
            # 命令一律以控制台身份执行（这样回显才能被插件捕获、回帧带回）；
            # player 只作为 PAPI 变量的解析上下文，填了就顺带解析 %xxx%
            resp = call(b.run_command(sid, command, player_name=player,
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
              success_count=len(done), fail_count=len(failed))


def console_history():
    sid = str(request.args.get("server_id") or "")
    limit = atoi(request.args.get("limit"), 100, low=1, high=500)
    after_id = atoi(request.args.get("after_id"), 0, low=0)
    return ok(lines=db.list_console(sid, limit=limit, after_id=after_id),
              server_id=sid)


def console_clear():
    payload = body()
    sid = str(payload.get("server_id") or "")
    removed = db.clear_console(sid)
    if not removed:
        return ok(message="本来就是空的", removed=0)
    return ok(message=(f"已清掉「{server_label(sid)}」的 {removed} 条记录"
                       if sid else f"已清掉全部 {removed} 条记录"), removed=removed)


# ======================================================================
# 群服互通（配置面）
# ======================================================================

def sync_get():
    # sync 配置一次读库，再逐台从这份已读出的配置里取（原来每台调一次
    # settings.sync_of，等于 N 台服开 N 次 SQLite）。
    raw = settings.get("sync")
    servers = []
    for s in server_options():
        cfg = settings.sync_item(raw, str(s["id"]))
        servers.append({"id": s["id"], "name": s["name"], **cfg})
    groups = [{"group_id": g["group_id"], "name": g["name"]} for g in db.list_groups()]
    online = live_server_ids()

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
    if not any(str(s["id"]) == sid for s in server_options()):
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
    return ok(message=f"「{server_label(sid)}」的互通设置已保存", config=cfg)


ROUTES = [
    (commands_get, "/api/mc/admin/commands", ["GET"]),
    (command_save, "/api/mc/admin/commands/save", ["POST"]),
    (command_delete, "/api/mc/admin/commands/delete", ["POST"]),
    (command_duplicate, "/api/mc/admin/commands/duplicate", ["POST"]),
    (command_reorder, "/api/mc/admin/commands/reorder", ["POST"]),
    (command_font_get, "/api/mc/admin/commands/font", ["GET"]),
    (command_font_upload, "/api/mc/admin/commands/font/upload", ["POST"]),
    (command_font_delete, "/api/mc/admin/commands/font/delete", ["POST"]),
    (command_font_file, "/api/mc/admin/commands/font/file", ["GET"]),
    (console_get, "/api/mc/admin/console/options", ["GET"]),
    (console_rules_save, "/api/mc/admin/console/rules/save", ["POST"]),
    (console_run, "/api/mc/admin/console/run", ["POST"]),
    (console_history, "/api/mc/admin/console", ["GET"]),
    (console_clear, "/api/mc/admin/console/clear", ["POST"]),

    (sync_get, "/api/mc/admin/sync", ["GET"]),
    (sync_save, "/api/mc/admin/sync/save", ["POST"]),
]
