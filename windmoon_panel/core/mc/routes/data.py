"""
数据管理接口：社交账号 / 玩家 / 群组
====================================

对应侧边栏「数据管理」下的三个页面。三张表之间是有关系的（玩家 ← 绑定 → 社交
账号，玩家 ← 归属 → 服务器），所以放在一个模块里，避免「改绑定」这件事散落在
两个模块里各写一遍。

**平台常量**：现在只有 QQ，但表结构留了 `platform` 字段。所有入口都收 `platform`
参数（默认 qq），以后接别的平台不用改表。
"""

import asyncio
import os
import secrets
import time

from flask import request

from .. import binding, db, settings
# qq_sync 是同步门面（Flask 线程专用），qq 是异步门面（循环线程里 await），
# data_dir 是运行时数据目录；其余用 ctx 前缀的（server_name / server_options / …）也来自根 ctx。
from ..ctx import (call, data_dir, error, qq, qq_available,
                   qq_sync, server_name, server_options)
from .common import atoi, body, fail, ok, page_args, truthy

PLATFORM = "qq"


def avatar_of(qq: str) -> str:
    """QQ 头像地址。OneBot 的 get_stranger_info 不回头像，但头像是按号拼出来的。"""
    return db.social_avatar_url(PLATFORM, qq)


def record_type_label(t: int) -> str:
    return {0: "进服", 1: "其它", 2: "聊天", 4: "死亡", 5: "成就"}.get(int(t or 0), "其它")


# ======================================================================
# 社交账号
# ======================================================================

def social_list():
    args = page_args(default_limit=30)
    items, total = db.list_social_accounts(args["keyword"], args["limit"], args["offset"])
    return ok(items=items, total=total, page=args["page"], limit=args["limit"])


def social_detail():
    sid = atoi(request.args.get("id"), 0)
    acc = db.get_social_account(sid)
    if acc is None:
        return fail("社交账号不存在", 404)
    players = db.find_players_of_social(acc["platform"], acc["uuid"])
    for p in players:
        p["servers"] = [{"id": s, "name": server_name(s)} for s in db.list_player_servers(p["id"])]
    return ok(account=acc, players=players)


def social_delete():
    sid = atoi(body().get("id"), 0)
    acc = db.get_social_account(sid)
    if acc is None:
        return fail("社交账号不存在", 404)
    db.delete_social_account(sid)
    return ok(message=f"已删除 {acc['uuid']}，它名下的玩家已解绑")


def social_refresh():
    """从 QQ 拉一次昵称，顺手把头像拼出来。

    OneBot 没有「头像」字段，头像是按 QQ 号拼的 URL —— 但历史数据里的 avatar_url
    可能是 EasyBot 当年抓的，未必还准。这里统一重算一遍，至少比留空强。
    """
    payload = body()
    sid = atoi(payload.get("id"), 0)
    acc = db.get_social_account(sid)
    if acc is None:
        return fail("社交账号不存在", 404)
    if not qq_available():
        return fail("QQ 未连接，无法补全资料")

    try:
        info = qq_sync().get_stranger_info(int(acc["uuid"]))
    except Exception as e:
        return fail(f"查询失败：{type(e).__name__}: {e}", 502)
    if not info:
        return fail("QQ 没有返回资料（可能是隐私设置）", 502)

    fields = {"avatar_url": avatar_of(acc["uuid"])}
    nick = str(info.get("nickname") or "").strip()
    if nick:
        fields["name"] = nick
    db.update_social_account(sid, **fields)
    return ok(message=f"已更新为「{nick}」" if nick else "已更新头像",
              account=db.get_social_account(sid))


#: 一条 get_stranger_info 的等待上限。QQ 后端若已确认在超时边界上缓慢返回，
#: 适当调大不会炸，但会让「每一批」都等满这么久才放弃。
_QQ_STRANGER_TIMEOUT = 3.0

#: 一批里最多同时发多少个 get_stranger_info。`get_stranger_info` 是普通 OneBot
#: action，并发是线程安全的（各自带 echo 配对）；QQ 后端通常能并行处理。
#: 一次把整批（默认 20）全发出去往往比「只开一半」更快，但别发太多 —— 要给
#: 后端留点并发量，也别把面板对 QQ 的连接打满。
_QQ_POOL = 16


async def _fetch_batch(api, batch, pool, timeout):
    """并发拉一批 QQ 昵称：uuid -> 昵称。

    `api` 是 QQAPI 异步门面（在循环线程里 await 它）。逐个 await 会串行（一批
    20 个 = 20 个 QQ 往返累加），这里用信号量限住并发、`asyncio.gather` 一次发
    出一批 —— 一批的耗时被「最慢那一个」包住，而不是 20 倍。单个失败 / 返回
    空给空串，不拖垮整批。
    """
    sem = asyncio.Semaphore(pool)

    async def _one(row):
        async with sem:
            try:
                info = await api.get_stranger_info(int(row["uuid"]), timeout=timeout)
            except Exception:
                return row["uuid"], ""
            return row["uuid"], str((info or {}).get("nickname") or "").strip()

    out = await asyncio.gather(*(_one(r) for r in batch))
    return dict(out)


def social_refresh_all():
    """一键刷新全部社交账号的 QQ 资料（昵称 + 头像）。

    分批做：前端每次传 `after_id`，后端按 id 升序处理 `limit` 条后把
    `next_after_id` / `remaining` 回去，前端接着调下一批。这样一个请求不会被
    几百个账号拖到超时，页面上也能显示进度。

    **一批内并发拉昵称**（见 `_fetch_batch`）：一批只用「最慢那一个」的时间，
    而不是 20 倍串行。downstream 慢时提速一个数量级。
    """
    payload = body()
    after_id = atoi(payload.get("after_id"), 0)
    limit = atoi(payload.get("limit"), 20)

    if not qq_available():
        return fail("QQ 未连接，无法补全资料")

    rows, remaining = db.list_social_for_refresh(after_id, limit)
    if not rows:
        return ok(updated=0, failed=0, next_after_id=after_id, remaining=0)

    # 并发拉昵称（QQAPI 异步门面；call 在循环线程上跑并等待结果）。
    # 一批默认 20 个、并发上限 16，最多两波，波内每号 ≤3s，整体给足 12s。
    nicks = call(
        _fetch_batch(qq(), rows, _QQ_POOL, _QQ_STRANGER_TIMEOUT),
        timeout=12.0,
        what="一键刷新 QQ 资料",
    )

    updated = 0
    failed = 0
    for row in rows:
        uuid = row["uuid"]
        nick = nicks.get(uuid, "")
        fields = {"avatar_url": avatar_of(uuid)}
        if nick:
            fields["name"] = nick
        try:
            db.update_social_account(row["id"], **fields)
        except Exception:
            failed += 1
            continue
        if nick:
            updated += 1
        else:
            failed += 1

    return ok(updated=updated, failed=failed,
              next_after_id=rows[-1]["id"],
              remaining=max(0, remaining - len(rows)))


# ======================================================================
# 玩家
# ======================================================================

def _bound_filter():
    raw = (request.args.get("bound") or "").strip().lower()
    if raw in ("1", "true", "yes", "bound"):
        return True
    if raw in ("0", "false", "no", "unbound"):
        return False
    return None


def player_list():
    args = page_args(default_limit=30)
    items, total = db.list_players(
        args["keyword"], args["limit"], args["offset"],
        only_bound=_bound_filter(),
        server_id=(request.args.get("server_id") or "").strip())
    # 补上归属服务器名：列表里要显示「在哪些服玩过」，不然只有一堆 id
    for p in items:
        p["servers"] = [{"id": s, "name": server_name(s)}
                        for s in db.list_player_servers(p["id"])]
    # 活动摘要：活跃指数/分组、连接时长与次数、延迟、省份。
    # 批量查一次，别在循环里逐个查会话表。
    summary = db.player_activity_summary([p.get("uuid") or "" for p in items])
    for p in items:
        s = summary.get(p.get("uuid") or "") or {}
        p["activity_index"] = s.get("activity_index")
        p["activity_group"] = s.get("activity_group")
        p["sessions"] = s.get("sessions", 0)
        p["playtime"] = s.get("playtime", 0)
        p["ping_avg"] = s.get("ping_avg")
        p["ping_min"] = s.get("ping_min")
        p["ping_max"] = s.get("ping_max")
        p["province"] = db.province_short(s.get("province") or "")
    return ok(items=items, total=total, page=args["page"], limit=args["limit"],
              groups=list(db.ACTIVITY_GROUPS))


def player_detail():
    pid = atoi(request.args.get("id"), 0)
    player = db.get_player(pid)
    if player is None:
        return fail("玩家不存在", 404)
    # server_name(s) 取一次名字就够：名字空不空就是 exists，别对同一个 id 查两遍
    servers = []
    for s in db.list_player_servers(pid):
        name = server_name(s)
        servers.append({"id": s, "name": name, "exists": name != ""})
    record_limit = 10
    record_page = atoi(request.args.get("record_page"), 1, low=1)
    # 先计数再夹页码，避免越界页返回空白，也不把全部历史记录读进内存。
    with db.connect() as conn:
        total = int(conn.execute(
            "SELECT COUNT(*) FROM player_record WHERE player_name=?",
            (player["name"],)).fetchone()[0])
        record_page = min(record_page, max(1, (total + record_limit - 1) // record_limit))
        records = [dict(r) for r in conn.execute(
            "SELECT * FROM player_record WHERE player_name=? "
            "ORDER BY time DESC, id DESC LIMIT ? OFFSET ?",
            (player["name"], record_limit, (record_page - 1) * record_limit)).fetchall()]
    for r in records:
        r["type_label"] = record_type_label(r.get("type"))
        r["server_name"] = server_name(r.get("server_id"))
    # 同名玩家：真实数据里存在，得让管理员看见「你点的可能不是唯一那个」
    same_name = [{"id": p["id"], "uuid": p["uuid"], "last_updated_at": p["last_updated_at"]}
                 for p in db.find_players_by_name(player["name"]) if p["id"] != pid]
    return ok(player=player, servers=servers, records=records, record_total=total,
              record_page=record_page, record_limit=record_limit, same_name=same_name)


def player_create():
    payload = body()
    name = str(payload.get("name") or "").strip()
    if not name:
        return fail("游戏名不能为空")
    uuid = str(payload.get("uuid") or "").strip()
    if uuid:
        exists = db.find_player_by_uuid(uuid)
        if exists:
            return fail(f"这个 UUID 已经是「{exists['name']}」了，不能重复创建")
    else:
        # 没给 uuid 时按名字查重 —— 否则「新建」会被当成「改名」悄悄覆盖掉老玩家
        dup = db.find_player_by_name(name)
        if dup:
            return fail(f"已经有一个同名玩家「{dup['name']}」（UUID {dup['uuid'] or '空'}），"
                        f"要改它请直接编辑，不要新建")
    player = db.upsert_player(name, uuid=uuid,
                              ip=str(payload.get("ip") or "").strip())
    if player is None:
        return fail("创建失败")
    return ok(message=f"已创建玩家「{name}」", player=player)


def player_update():
    payload = body()
    pid = atoi(payload.get("id"), 0)
    player = db.get_player(pid)
    if player is None:
        return fail("玩家不存在", 404)

    fields = {}
    if "name" in payload:
        name = str(payload.get("name") or "").strip()
        if not name:
            return fail("游戏名不能为空")
        fields["name"] = name
    if "uuid" in payload:
        uuid = str(payload.get("uuid") or "").strip()
        if uuid and uuid != player["uuid"]:
            other = db.find_player_by_uuid(uuid)
            if other:
                return fail(f"这个 UUID 已经属于「{other['name']}」")
        fields["uuid"] = uuid
    for key in ("ip", "ip_string"):
        if key in payload:
            fields[key] = str(payload.get(key) or "").strip()
    if not fields:
        return fail("没有要改的内容")

    db.update_player(pid, **fields)
    return ok(message="已保存", player=db.get_player(pid))


def player_delete():
    pid = atoi(body().get("id"), 0)
    player = db.get_player(pid)
    if player is None:
        return fail("玩家不存在", 404)
    db.delete_player(pid)
    return ok(message=f"已删除「{player['name']}」，历史记录保留")


def player_bind():
    """面板手动绑定：填一个 QQ 号即可，账号不存在就顺手建一个。"""
    payload = body()
    pid = atoi(payload.get("id"), 0)
    player = db.get_player(pid)
    if player is None:
        return fail("玩家不存在", 404)

    qq = str(payload.get("social") or payload.get("qq") or "").strip()
    if not qq:
        return fail("请填 QQ 号")
    if not qq.isdigit():
        return fail("QQ 号必须是纯数字")

    name = str(payload.get("name") or "").strip()
    acc = db.find_social_account(PLATFORM, qq)
    if acc is None:
        acc = db.upsert_social_account(PLATFORM, qq, name=name or f"QQ{qq}",
                                       avatar_url=avatar_of(qq))
    ok_bind, message = db.bind_player_social(pid, acc["id"], max_bind=_max_bind())
    if not ok_bind:
        return fail(message)
    return ok(message=f"已把「{player['name']}」绑定到 {qq}",
              player=db.get_player(pid), account=acc)


def player_unbind():
    pid = atoi(body().get("id"), 0)
    player = db.get_player(pid)
    if player is None:
        return fail("玩家不存在", 404)
    if not player["social_account_id"]:
        return fail("这个玩家本来就没绑定")
    db.unbind_player(pid)
    # 面板上点解绑也走 binding 的通知：告诉各服务器这人被解绑了，还在线就踢下去
    # （跟群里发「解绑」同一条路径）。通知失败只记日志 —— 解绑本身已经完成，
    # 不能因为踢人失败把整个请求报成错误，让管理员以为没解成。
    try:
        binding.notify_unbind_sync(str(player.get("name") or ""),
                                   str(player.get("social_uuid") or ""))
    except Exception as e:
        error(f"解绑通知失败（玩家 {player.get('name')}）: {type(e).__name__}: {e}")
    return ok(message=f"已解绑「{player['name']}」")


def player_server_remove():
    """删掉玩家的一条归属服务器（详情里点垃圾桶）。"""
    payload = body()
    pid = atoi(payload.get("id"), 0)
    sid = str(payload.get("server_id") or "").strip()
    player = db.get_player(pid)
    if player is None:
        return fail("玩家不存在", 404)
    if not sid:
        return fail("缺少 server_id")
    if not db.remove_player_server(pid, sid):
        return fail("这条归属关系不存在", 404)
    return ok(message="已删除该归属", servers=db.list_player_servers(pid))


# ======================================================================
# 群组
# ======================================================================

def group_list():
    # db.list_groups 只收关键词、一次返回全量（page_args 取的 limit/offset 它
    # 根本不看），所以这里只取 q 参数，total 直接用 len(items)。
    items = db.list_groups((request.args.get("q") or "").strip())
    # 退群事件配置一次读齐再逐群索引（原来每群调一次 settings.quit_of，
    # 每次都开一遍 SQLite）。合并逻辑与 settings.quit_of 保持一致，
    # 包括「早期版本裸群号键」的回退。
    quit_opts = settings.quit_options_all()
    for g in items:
        gid = str(g["group_id"])
        item = quit_opts.get(f"qq.{gid}") or quit_opts.get(gid) or {}
        g["quit"] = {
            "send_quit_message": False,
            "message": "",
            "social_account_unbind_on_exit": False,
            **item,
        }
    return ok(items=items, total=len(items), qq=qq_available())


def group_update():
    payload = body()
    gid = str(payload.get("group_id") or "").strip()
    if not gid:
        return fail("缺少群号")
    if db.get_group(gid) is None:
        return fail("群不存在", 404)
    fields = {}
    if "enabled" in payload:
        fields["enabled"] = truthy(payload.get("enabled"))
    if "welcome" in payload:
        fields["welcome"] = str(payload.get("welcome") or "")
    if "welcome_enabled" in payload:
        fields["welcome_enabled"] = truthy(payload.get("welcome_enabled"))
    if "name" in payload:
        fields["name"] = str(payload.get("name") or "").strip()
    if not fields:
        return fail("没有要改的内容")
    db.update_group(gid, **fields)
    return ok(message="已保存", group=db.get_group(gid))


# ----------------------------------------------------------------------
# 群 × 插件 矩阵（「群组管理」页的「插件管理」弹窗）
# ----------------------------------------------------------------------
# 白名单本体按「功能」存在各插件 config.json 的 group_control 段里（见
# api/group_control.py），但管理员是按群来配的，所以这里提供按群的读写视图。

def _group_control():
    """取群控管理器（模块级单例，见 api/group_control.manager()）。

    mc_console 拿不到 CoreAPI 实例，所以走 `api.group_control.manager()`。
    面板还没初始化完时返回 None。
    """
    try:
        from api.group_control import manager as _mgr
    except Exception:
        return None
    return _mgr()


def group_features():
    """GET /api/mc/admin/groups/features?group_id=<群号>

    不给 group_id 时只返回功能清单（弹窗首次打开用）；
    给了就顺带返回该群当前启用了哪些。
    """
    mgr = _group_control()
    if mgr is None:
        return fail("群聊控制组件不可用（面板可能还在启动中）", 503)

    gid = str(request.args.get("group_id") or "").strip()
    feats = mgr.features()
    # 每个功能当前是否在这个群启用 —— 一次算完，前端直接用
    for f in feats:
        try:
            f["enabled"] = bool(gid) and mgr.is_enabled(f["feature"], gid)
        except Exception:
            f["enabled"] = False
    return ok(features=feats, group_id=gid or None,
              total=len(feats))


def group_features_save():
    """POST /api/mc/admin/groups/features

    请求体 {"group_id": "619473451", "features": ["qqbot", "wordcloud"]}
    语义是**覆盖式**：没列出来的功能在这个群就是关掉的。
    """
    mgr = _group_control()
    if mgr is None:
        return fail("群聊控制组件不可用（面板可能还在启动中）", 503)

    payload = body()
    gid = str(payload.get("group_id") or "").strip()
    if not gid:
        return fail("缺少群号")
    if db.get_group(gid) is None:
        return fail("群不存在", 404)
    raw = payload.get("features")
    if not isinstance(raw, list):
        return fail("features 必须是数组")

    ok_flag, message, changed = mgr.set_group_features(gid, raw)
    if not ok_flag:
        # 「未注册的功能」是调用方传错了参数（400），写盘失败才是服务端问题（500）
        code = 400 if "未注册的功能" in message else 500
        return fail(message, code)
    return ok(message=message, group_id=gid, changed=changed)


def group_refresh():
    """从 QQ 拉群列表写进面板。

    这里是**唯一**会用 QQ 数据覆盖面板的地方，但只更新名称/人数/头像 ——
    enabled 和 welcome 是管理员的决定，刷新不该把它们冲掉（db.upsert_group 保证）。

    这里必须用 qq_sync()（同步门面）而不是异步客户端：本函数跑在 Flask 的同步
    线程里，异步 QQAPI 的 get_group_list() 是 async def，直接调用只会返回一个
    还没 await 的协程对象，拿它当列表迭代就 TypeError —— 之前群列表刷新
    500 的根因就是这个。
    """
    if not qq_available():
        return fail("QQ 未连接，无法刷新群列表")
    try:
        groups = qq_sync().get_group_list()
    except Exception as e:
        return fail(f"拉取失败：{type(e).__name__}: {e}", 502)
    if not groups:
        return fail("QQ 返回了空列表，检查一下机器人是不是掉线了", 502)

    added = 0
    for g in groups:
        gid = g.get("group_id")
        if gid is None:
            continue
        before = db.get_group(gid)
        db.upsert_group(gid, name=str(g.get("group_name") or ""),
                        member_count=int(g.get("member_count") or 0),
                        max_member_count=int(g.get("max_member_count") or 0))
        if before is None:
            added += 1
    return ok(message=f"同步完成：QQ 上有 {len(groups)} 个群，新增 {added} 个",
              added=added, total=len(groups))


def group_upload_welcome_image():
    """群组管理页上传欢迎语图片（multipart 字段名：file）。

    存到 <数据目录>/uploads/welcome/ 下，而不是临时目录 —— data/mc/ 在 update.py
    的保护清单里，面板更新不会把图片冲掉。返回保存后的**绝对路径**：欢迎语模板里
    引用这个路径，最终由 OneBot(NapCat) 在本机读图发送，所以面板和 NapCat 都得
    拿得到它。

    只收 png / jpg / jpeg / gif / webp，最大 5MB。文件名用「毫秒时间戳-4位随机」
    重新生成，绝不用用户上传的原始文件名（防路径穿越，也免得中文/空格文件名
    在 NapCat 那边出幺蛾子）。
    """
    f = request.files.get("file")
    if f is None or not f.filename:
        return fail("没有收到文件")
    ext = os.path.splitext(f.filename)[1].lower().lstrip(".")
    if ext not in ("png", "jpg", "jpeg", "gif", "webp"):
        return fail("只支持 png / jpg / gif / webp 图片")

    # 用 seek 探大小，不把整个文件读进内存；保存前把游标拨回开头
    f.stream.seek(0, os.SEEK_END)
    if f.stream.tell() > 5 * 1024 * 1024:
        return fail("图片太大（超过 5MB）")
    f.stream.seek(0)

    target_dir = os.path.join(data_dir(), "uploads", "welcome")
    os.makedirs(target_dir, exist_ok=True)
    name = f"{int(time.time() * 1000)}-{secrets.token_hex(2)}.{ext}"
    path = os.path.join(target_dir, name)
    f.save(path)
    return ok(path=path, name=name)


# ======================================================================
# 公共选项（各页面的下拉框共用）
# ======================================================================

def options():
    """公共选项（各页面的下拉框共用）。"""
    return ok(servers=server_options())


def _max_bind() -> int:
    try:
        return int((settings.bind_basic() or {}).get("max_bind_count") or 0)
    except (TypeError, ValueError):
        return 0


ROUTES = [
    (social_list, "/api/mc/admin/social", ["GET"]),
    (social_detail, "/api/mc/admin/social/detail", ["GET"]),
    (social_delete, "/api/mc/admin/social/delete", ["POST"]),
    (social_refresh, "/api/mc/admin/social/refresh", ["POST"]),
    (social_refresh_all, "/api/mc/admin/social/refresh-all", ["POST"]),

    (player_list, "/api/mc/admin/players", ["GET"]),
    (player_detail, "/api/mc/admin/players/detail", ["GET"]),
    (player_create, "/api/mc/admin/players/create", ["POST"]),
    (player_update, "/api/mc/admin/players/update", ["POST"]),
    (player_delete, "/api/mc/admin/players/delete", ["POST"]),
    (player_bind, "/api/mc/admin/players/bind", ["POST"]),
    (player_unbind, "/api/mc/admin/players/unbind", ["POST"]),
    (player_server_remove, "/api/mc/admin/players/server/remove", ["POST"]),

    (group_list, "/api/mc/admin/groups", ["GET"]),
    (group_update, "/api/mc/admin/groups/update", ["POST"]),
    (group_refresh, "/api/mc/admin/groups/refresh", ["POST"]),
    # 群 × 插件矩阵：「群组管理」页每行的「插件管理」按钮用
    (group_features, "/api/mc/admin/groups/features", ["GET"]),
    # 注意：POST 不能和上面的 GET 用同一个 URL —— routes/__init__.py 的
    # _endpoint() 只按 URL 生成 endpoint 名，同 URL 第二条会被 Flask 静默忽略。
    (group_features_save, "/api/mc/admin/groups/features/save", ["POST"]),
    (group_upload_welcome_image, "/api/mc/admin/groups/upload-image", ["POST"]),

    (options, "/api/mc/admin/options", ["GET"]),
]
