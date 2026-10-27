"""
从 EasyBot 迁移数据
===================

面板接管 EasyBot 之后，老数据不能丢：玩家、社交账号、群组、绑定关系，以及那一堆
配置（绑定设置、自定义命令、群服互通、退群事件、群名片、图片模板关键词……）。

**只读打开源库**。EasyBot 的 db 是 WAL 模式、可能正被它自己占着，所以用
`file:...?immutable=1` 打开 —— 这个模式告诉 SQLite「我不写，别加锁」，
即使 EasyBot 正在跑也能安全读。

**幂等**：按「平台+QQ号」「游戏名」「群号」去重，重复跑不会产生重复行，
只会把变化的部分更新过来（比如玩家改绑了 QQ 号）。

**不做的事**：
- 不迁移 EasyBot 的服务器 Token 作为面板密钥 —— 那是 EasyBot 的凭据，面板用自己的。
  原 Token 记在服务器的 `easybot_token` 字段里，方便以后对账，但界面上不展示。
- 历史记录（83 万条）默认不迁，要迁得显式打开开关（`with_records=True`，
  页面上是导入时的一个复选框）。
- 图片模板的「关键词/设置」是按 EasyBot 的模板运行时 id 索引的，我们的模板 id 不同，
  所以原样搬过来但**不会**自动生效，页面上会提示需要重新绑定到具体模板。
"""

import json
import os
import secrets
import shutil
import sqlite3
import time
import zipfile
from typing import Any, Dict, List, Optional

from . import db, settings

# EasyBot 的 dp 文件 → 我们的配置键
_DP_CONFIGS = {
    "bind_config.json": "bind_config",
    "bind_query_config.json": "bind_query",
    "command.json": "commands",
    "sync.json": "sync",
    "quit_options.json": "quit_options",
    "template_keywords.json": "template_keywords",
    "template_settings.json": "template_settings",
    "app_options": "app_options",
}


def _log(logger, msg, level="info"):
    if logger:
        getattr(logger, level, logger.info)(msg)


# ======================================================================
# 源库读取
# ======================================================================

def _open_source(easybot_dir: str) -> sqlite3.Connection:
    """只读打开 EasyBot.db。immutable=1 表示不写、不加锁。"""
    path = os.path.join(easybot_dir, "EasyBot.db")
    if not os.path.exists(path):
        raise FileNotFoundError(f"找不到 EasyBot 数据库: {path}")
    uri = "file:" + path.replace("\\", "/") + "?immutable=1"
    conn = sqlite3.connect(uri, uri=True, timeout=10.0)
    conn.row_factory = sqlite3.Row
    return conn


def _table_exists(conn, name: str) -> bool:
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
    return row is not None


def _rows(conn, sql, args=()) -> List[sqlite3.Row]:
    try:
        return conn.execute(sql, args).fetchall()
    except sqlite3.Error:
        return []


# ======================================================================
# 主流程
# ======================================================================

def migrate(easybot_dir: str, *, with_records: bool = False,
            record_limit: int = 0, backup: bool = True, logger=None) -> Dict[str, Any]:
    """执行一次迁移，返回报告。

    with_records: 是否连 83 万条历史记录一起搬（默认 False）。
    record_limit: >0 时最多搬这么多条记录（先试跑用）。
    backup: 动手前是否先备份我们自己的库（默认 True；重复试跑可关掉）。
    """
    report: Dict[str, Any] = {
        "source": os.path.join(easybot_dir, "EasyBot.db"),
        "servers": {"created": 0, "matched": 0},
        "social_accounts": 0,
        "players": 0,
        "players_merged": 0,
        "player_servers": 0,
        "groups": 0,
        "records": 0,
        "configs": [],
        "warnings": [],
    }

    if not os.path.exists(easybot_dir):
        raise FileNotFoundError(f"EasyBot 目录不存在: {easybot_dir}")

    # ---- 先备份自己的库（backup=False 时明确跳过）----
    if backup:
        bak = backup_db()
        if bak:
            report["backup"] = bak

    conn = _open_source(easybot_dir)
    try:
        server_map = _migrate_servers(conn, report, logger)      # easybot ServerId -> 我们的 id
        _migrate_social(conn, report, logger)
        _migrate_players(conn, report, server_map, logger)
        _migrate_groups(conn, report, logger)
        if with_records:
            _migrate_records(conn, report, record_limit, logger)
    finally:
        conn.close()

    _migrate_configs(easybot_dir, report, logger)
    _migrate_welcome(easybot_dir, report, logger)

    db.set_meta("easybot_migrated_at", str(db.now()))
    db.set_meta("easybot_source", os.path.abspath(easybot_dir))
    return report


# ======================================================================
# 各表
# ======================================================================

def _migrate_servers(conn, report, logger) -> Dict[int, str]:
    """EasyBot ServerInfo → 面板服务器清单。返回 {EasyBot Id: 我们的 id}。"""
    from . import store

    mapping: Dict[int, str] = {}
    for row in _rows(conn, "SELECT * FROM ServerInfo"):
        name = (row["Name"] or "").strip()
        token = row["Token"] or ""
        if not name:
            continue
        existing = store.find_by_easybot_token(token) or store.find_by_name(name)
        if existing:
            # 已经迁过（或用户手动建过同名服务器）：补上 token 关联，不动密钥
            if not existing.get("easybot_token") and token:
                store.update_server(existing["id"], easybot_token=token)
            mapping[int(row["Id"])] = existing["id"]
            report["servers"]["matched"] += 1
            continue
        srv = store.add_server(name, easybot_token=token)
        mapping[int(row["Id"])] = srv["id"]
        report["servers"]["created"] += 1

    _log(logger, f"服务器: 新建 {report['servers']['created']} / 命中已有 "
                 f"{report['servers']['matched']}")
    return mapping


def _migrate_social(conn, report, logger) -> None:
    for row in _rows(conn, "SELECT * FROM SocialAccount"):
        uuid = str(row["Uuid"] or "").strip()
        if not uuid:
            continue
        db.upsert_social_account(
            platform=str(row["Platform"] or "qq"),
            uuid=uuid,
            name=str(row["Name"] or ""),
            avatar_url=str(row["AvatarUrl"] or ""),
        )
        report["social_accounts"] += 1
    _log(logger, f"社交账号: {report['social_accounts']}")


def _migrate_players(conn, report, server_map, logger) -> None:
    # 按「最后更新时间」升序处理：EasyBot 按游戏名做主键，玩家改一次名就会多一行，
    # 同一个 uuid 于是能出现好几行。后写的覆盖先写的，所以升序遍历完留下的就是
    # 最新的那个名字。
    rows = sorted(_rows(conn, "SELECT * FROM Player"),
                  key=lambda r: db.parse_dotnet_time(r["LastUpdatedTime"], default=0))

    # 整表预载。之前是循环里逐玩家各查一遍 SocialAccount / PlayerServerInfo，
    # 一千多个玩家就是两千多次查询；一次读进 dict，循环里只做内存查找。
    social_by_id: Dict[int, sqlite3.Row] = {}
    for srow in _rows(conn, "SELECT * FROM SocialAccount"):
        try:
            social_by_id[int(srow["Id"])] = srow
        except (TypeError, ValueError):
            continue
    servers_by_player: Dict[int, list] = {}
    for ps in _rows(conn, "SELECT * FROM PlayerServerInfo"):
        try:
            pid_key = int(ps["PlayersId"])
            servers_by_player.setdefault(pid_key, []).append(int(ps["ServersId"] or 0))
        except (TypeError, ValueError):
            continue

    for row in rows:
        name = str(row["Name"] or "").strip()
        if not name:
            continue

        uuid = str(row["Uuid"] or "").strip()

        # 先解决绑定的社交账号（要拿到我们库里的 id）
        social_id = None
        eb_social_id = row["SocialAccountId"]
        if eb_social_id:
            try:
                srow = social_by_id.get(int(eb_social_id))
            except (TypeError, ValueError):
                srow = None
            if srow is not None:
                acc_uuid = str(srow["Uuid"] or "").strip()
                if acc_uuid:
                    acc = db.find_social_account(str(srow["Platform"] or "qq"), acc_uuid)
                    if acc:
                        social_id = acc["id"]

        # 写之前先看本人是不是已经在库里了（同一个 uuid 但名字不同 = 改过名）。
        # 只在 upsert 之后比对是不行的 —— 那时名字已经被这次写入改掉了。
        before = db.find_player_by_uuid(uuid) if uuid else None

        player = db.upsert_player(
            name=name,
            uuid=uuid,
            ip=str(row["Ip"] or ""),
            ip_string=str(row["IpString"] or ""),
            created_at=db.parse_dotnet_time(row["CreatedTime"], default=db.now()),
            social_account_id=social_id,
            # 保留「最后一次见到」的时间，别让 1390 个历史玩家的活跃时间
            # 全变成导入那一刻（页面按活跃排序会失去意义）。
            last_updated_at=db.parse_dotnet_time(row["LastUpdatedTime"], default=0) or None,
        )
        if not player:
            continue
        report["players"] += 1

        # EasyBot 里同一个人改过名会留下多行，我们按 uuid 认人所以合并成一行。
        # 如实报出来，免得对账时以为是我们丢数据。
        if before and before["name"] != name:
            report["players_merged"] += 1
            report["warnings"].append(
                f"玩家 {before['name']} 改名为 {name}（同一个 UUID），"
                f"EasyBot 里是两行，已合并为一行")

        # 归属的服务器
        try:
            eb_sids = servers_by_player.get(int(row["Id"])) or []
        except (TypeError, ValueError):
            eb_sids = []
        for eb_sid in eb_sids:
            ours = server_map.get(eb_sid)
            if ours:
                db.add_player_server(player["id"], ours)
                report["player_servers"] += 1

    _log(logger, f"玩家: {report['players']}（归属关系 {report['player_servers']}，"
                 f"合并改名 {report['players_merged']}）")


def _migrate_groups(conn, report, logger) -> None:
    if not _table_exists(conn, "Group"):
        return
    for row in _rows(conn, 'SELECT * FROM "Group"'):
        gid = str(row["GroupId"] or "").strip()
        if not gid:
            continue
        db.upsert_group(
            group_id=gid,
            platform=str(row["Platform"] or "qq"),
            name=str(row["Name"] or ""),
            avatar=str(row["GroupAvatar"] or ""),
            member_count=int(row["MemberCount"] or 0),
            max_member_count=int(row["MaxMemberCount"] or 0),
            enabled=bool(row["Enabled"]),
        )
        report["groups"] += 1
    _log(logger, f"群组: {report['groups']}")


def _migrate_records(conn, report, limit, logger) -> None:
    """历史记录。量大（83 万条），逐条插入会很慢，所以用一条 INSERT 批量写。"""
    sql = "SELECT * FROM PlayerRecords"
    if limit and limit > 0:
        sql += f" LIMIT {int(limit)}"
    batch, total = [], 0

    def flush(conn2):
        conn2.executemany(
            "INSERT INTO player_record(player_name, server_id, type, data, time) "
            "VALUES(?,?,?,?,?)", batch)

    for row in _rows(conn, sql):
        # 记录是按 EasyBot token 存的；映射到我们的服务器 id，映射不到就留空
        server_id = _server_of_token(str(row["Token"] or ""))
        batch.append((str(row["Name"] or ""), server_id, int(row["Type"] or 0),
                      str(row["Data"] or ""), db.parse_dotnet_time(row["Time"])))
        total += 1
        if len(batch) >= 2000:
            db._exec_write(flush)
            batch = []
            if logger and total % 50000 == 0:
                _log(logger, f"  历史记录已导入 {total} 条…")
    if batch:
        db._exec_write(flush)

    report["records"] = total
    _log(logger, f"历史记录: {total}")


_token_cache: Dict[str, str] = {}


def _server_of_token(token: str) -> str:
    """EasyBot token → 我们的 server id。查不到返回空串（不阻断导入）。"""
    if not token:
        return ""
    if token in _token_cache:
        return _token_cache[token]
    from . import store
    srv = store.find_by_easybot_token(token)
    result = srv["id"] if srv else ""
    _token_cache[token] = result
    return result


# ======================================================================
# 配置
# ======================================================================

def _migrate_configs(easybot_dir: str, report, logger) -> None:
    dp = os.path.join(easybot_dir, "dp")

    # ---- 直接的 JSON 配置 ----
    for filename, key in _DP_CONFIGS.items():
        path = os.path.join(dp, filename)
        if not os.path.exists(path):
            continue
        data = _read_json(path)
        if data is None:
            report["warnings"].append(f"{filename} 不是合法 JSON，已跳过")
            continue
        # sync / commands 这类是按 EasyBot token 索引的，尽量换成我们的 id
        if key == "sync":
            data = _remap_sync(data, report)
        elif key == "bind_config":
            data = _remap_bind_config(data, report)
        settings.save(key, data)
        report["configs"].append(filename)

    # ---- robot.json：拆成「群名片」与「远程命令」两份 ----
    robot = _read_json(os.path.join(dp, "robot.json"))
    if isinstance(robot, dict):
        settings.save("rename_options", {
            "enableModifyGroupNickName": bool(robot.get("enableModifyGroupNickName")),
            "forceModifyGroupNickName": bool(robot.get("forceModifyGroupNickName")),
            "ignoreIfNameExists": bool(robot.get("ignoreIfNameExists", True)),
            "renamePassOwner": bool(robot.get("renamePassOwner", True)),
            "renamePassAdmin": bool(robot.get("renamePassAdmin")),
        })
        # rconOptions.keys 里的 servers 存的是 EasyBot 的 Token，换成我们的服务器 id；
        # 对不上的保留原值并在报告里提一句（服务器可能早就删了）
        rcon = robot.get("rconOptions") or {}
        keys, unmapped = [], 0
        for item in (rcon.get("keys") or []):
            if not isinstance(item, dict):
                continue
            mapped = []
            for token in (item.get("servers") or []):
                ours = _server_of_token(str(token))
                if ours:
                    mapped.append(ours)
                else:
                    unmapped += 1
            keys.append({"key": str(item.get("key") or ""), "servers": mapped})
        settings.save("console_options", {
            "keys": keys,
            "image_mode": bool(rcon.get("image_mode")),
            "permissions": int(rcon.get("permissions", 1) or 1),
            "forward_group": 0,
        })
        report["configs"] += ["robot.json (rename_options)", "robot.json (console_options)"]
        if unmapped:
            report["warnings"].append(
                f"远程命令有 {unmapped} 个服务器 Token 对不上，相关分组里的服务器会少几个")

    _log(logger, f"配置: {len(report['configs'])} 份")


def _remap_sync(data, report):
    """sync.json 的键是 EasyBot token。能对上的换成我们的服务器 id；
    对不上的（多半是早就下线、删掉的服务器）**保留原键**，不丢配置，
    但在报告里提一句 —— 那些条目在面板上点不到，用户心里得有数。"""
    options = (data or {}).get("options")
    if not isinstance(options, dict):
        return data
    remapped, unmapped = {}, 0
    for token, cfg in options.items():
        ours = _server_of_token(token)
        if ours:
            remapped[ours] = cfg
        else:
            remapped[token] = cfg
            unmapped += 1
    if unmapped:
        report["warnings"].append(
            f"群服互通有 {unmapped} 台服务器的 Token 在服务器清单里找不到对应项，"
            f"配置已原样保留但界面上暂时选不到")
    return {"options": remapped}


def _remap_bind_config(data, report):
    """绑定设置里的服务器引用要换成我们的 id。

    EasyBot 的 bind_config 有两处按服务器索引，都是 **Token**：
      - `basic.bind_required_servers`：必须绑定才能进的服务器
      - `server_messages`：按服务器覆盖的消息模板
    不换的话「必须绑定」那条形同虚设（id 永远匹配不上），
    而按服务器覆盖的消息会变成一堆孤儿键，页面上看不到也删不掉。
    """
    if not isinstance(data, dict):
        return data
    out = dict(data)
    unmapped = 0

    basic = dict(out.get("basic") or {})
    if isinstance(basic.get("bind_required_servers"), list):
        mapped = []
        for token in basic["bind_required_servers"]:
            ours = _server_of_token(str(token))
            if ours:
                mapped.append(ours)
            else:
                unmapped += 1
        basic["bind_required_servers"] = mapped
    out["basic"] = basic

    for field in ("server_messages",):
        table = out.get(field)
        if not isinstance(table, dict):
            continue
        remapped = {}
        for token, cfg in table.items():
            ours = _server_of_token(token)
            if ours:
                remapped[ours] = cfg
            else:
                remapped[token] = cfg
                unmapped += 1
        out[field] = remapped

    if unmapped:
        report["warnings"].append(
            f"绑定设置里有 {unmapped} 处服务器 Token 对不上（服务器可能已删除），"
            f"相关设置已保留但页面上选不到")
    return out


def _migrate_welcome(easybot_dir: str, report, logger) -> None:
    """group_options_all.json 里的入群欢迎语 → 群表的 welcome 字段。"""
    data = _read_json(os.path.join(easybot_dir, "dp", "group_options_all.json"))
    options = (data or {}).get("Options") if isinstance(data, dict) else None
    if not isinstance(options, dict):
        return
    count = 0
    for key, cfg in options.items():
        gid = key.split(".", 1)[1] if key.startswith("qq.") else key
        welcome = (cfg or {}).get("Welcome") if isinstance(cfg, dict) else None
        if gid and welcome:
            db.update_group(gid, welcome=str(welcome))
            count += 1
    if count:
        report["configs"].append("group_options_all.json (欢迎语)")
        _log(logger, f"入群欢迎语: {count} 个群")


# ======================================================================
# 工具
# ======================================================================

def _read_json(path: str):
    if not os.path.exists(path):
        return None
    for enc in ("utf-8-sig", "utf-8"):
        try:
            with open(path, encoding=enc) as f:
                return json.load(f)
        except (UnicodeDecodeError, ValueError):
            continue
    return None


def backup_db() -> Optional[str]:
    """迁移前把我们的库备份一份，返回备份路径。

    备份放**系统临时目录**（`<临时目录>/mc_console-backup/`），不放 data/ ——
    那个目录要保持只有一个库文件（数据全在里面，旁边再堆几个 .bak 只会让人分不清
    哪个是活的）。临时目录可能被系统清理，要长期留着就自己复制走。
    """
    src = db.db_path()
    if not src or not os.path.exists(src):
        return None
    import shutil
    import tempfile
    from datetime import datetime
    folder = os.path.join(tempfile.gettempdir(), "mc_console-backup")
    dst = os.path.join(folder, os.path.basename(src) + ".bak-" +
                       datetime.now().strftime("%Y%m%d-%H%M%S"))
    try:
        os.makedirs(folder, exist_ok=True)
        shutil.copy2(src, dst)
        return dst
    except OSError:
        return None


# ======================================================================
# 给页面用的入口（自动找源库 / 预览 / 执行 / 状态）
# ======================================================================

def _panel_root_from_db() -> str:
    """从库文件路径反推面板根：`<面板根>/data/mc/mc_core.db` → `<面板根>`。

    CLI（`python -m core.mc.migrate`）里没有 service.init，ctx.panel_root() 是空的；
    但 db.bind 一定跑过，库文件路径反推最稳。反推出的目录不存在就返回空串。
    """
    path = db.db_path()
    if not path:
        return ""
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(path))))
    return root if os.path.isdir(root) else ""


def find_source() -> str:
    """自动找一个 EasyBot 目录。

    找法：先看环境变量，再从面板根目录开始往上逐层看兄弟目录里有没有名字带
    easybot 的、或者干脆就叫 EasyBot 的目录。找不到返回空串（页面会让用户手填路径）。
    """
    env = os.environ.get("WINDMOON_EASYDB") or os.environ.get("EASYBOT_DIR")
    if env and os.path.exists(os.path.join(env, "EasyBot.db")):
        return os.path.abspath(env)

    # 面板根：优先 ctx 里注入的，其次从库文件路径反推，最后退回当前目录。
    # ctx 在函数内延迟导入 —— migrate 挂在 service 的 import 链上，稳字当头。
    from . import ctx
    here = ctx.panel_root() or _panel_root_from_db() or os.path.abspath(os.getcwd())
    for _ in range(4):
        if os.path.exists(os.path.join(here, "EasyBot.db")):
            return here
        parent = os.path.dirname(here)
        if not parent or parent == here:
            break
        try:
            names = os.listdir(parent)
        except OSError:
            names = []
        # 精确名优先，然后模糊匹配，避免 "easybot-dev-win-x64" 这种安装包目录抢在前面
        for wanted in ("EasyBot", "ezbot"):
            cand = os.path.join(parent, wanted)
            if os.path.exists(os.path.join(cand, "EasyBot.db")):
                return cand
        for name in sorted(names):
            low = name.lower()
            if "easybot" in low or low == "ezbot":
                cand = os.path.join(parent, name)
                if os.path.exists(os.path.join(cand, "EasyBot.db")):
                    return cand
        here = parent
    return ""


# ======================================================================
# 上传导入：页面上传 EasyBot.db / zip，不再让用户填目录路径
# ======================================================================

_UPLOAD_ROOT = "migrate_upload"
# 单次上传上限 1 GB、解压后上限 2 GB —— EasyBot.db 通常几十到几百 MB，
# 留足余量，同时挡住误传大文件把磁盘写满。
MAX_UPLOAD_BYTES = 1024 * 1024 * 1024
_MAX_UNCOMPRESSED = 2 * 1024 * 1024 * 1024


def upload_root() -> str:
    """临时上传目录：<面板数据目录>/mc/migrate_upload/<token>/。"""
    from . import ctx
    root = os.path.join(ctx.data_dir(), _UPLOAD_ROOT)
    os.makedirs(root, exist_ok=True)
    return root


def purge_uploads(max_age: int = 6 * 3600) -> None:
    """清掉超过 max_age 秒没动过的上传目录（上传后没点导入的残留）。"""
    root = upload_root()
    now = time.time()
    try:
        names = os.listdir(root)
    except OSError:
        return
    for name in names:
        path = os.path.join(root, name)
        try:
            if os.path.isdir(path) and now - os.path.getmtime(path) > max_age:
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            pass


def _valid_token(token: str) -> bool:
    return len(token) == 16 and all(c in "0123456789abcdef" for c in token)


def _safe_extract(zf: zipfile.ZipFile, dest: str) -> None:
    """解压 zip，跳过绝对路径与 ../ 越界项，并限制解压后总体积。"""
    root = os.path.abspath(dest)
    total = 0
    for member in zf.infolist():
        name = member.filename.replace("\\", "/")
        if not name or name.startswith("/") or ".." in name.split("/"):
            continue
        target = os.path.abspath(os.path.join(root, name))
        if target != root and not target.startswith(root + os.sep):
            continue
        if member.is_dir():
            os.makedirs(target, exist_ok=True)
            continue
        total += max(0, int(member.file_size))
        if total > _MAX_UNCOMPRESSED:
            raise ValueError("压缩包解压后太大（超过 2 GB）")
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with zf.open(member) as src, open(target, "wb") as out:
            shutil.copyfileobj(src, out)


def _find_db_dir(base: str, depth: int = 2) -> str:
    """在解压目录里找 EasyBot.db，最多往下找 depth 层（压缩包常多套一层文件夹）。"""
    if os.path.isfile(os.path.join(base, "EasyBot.db")):
        return base
    if depth <= 0:
        return ""
    try:
        entries = sorted(os.listdir(base))
    except OSError:
        return ""
    for entry in entries:
        path = os.path.join(base, entry)
        if os.path.isdir(path):
            found = _find_db_dir(path, depth - 1)
            if found:
                return found
    return ""


def prepare_upload(stream, filename: str) -> Dict[str, Any]:
    """把上传的文件落盘成「含 EasyBot.db 的目录」，返回 {token, dir, name, dp}。

    支持两种：
      - `.zip`：解压后找 EasyBot.db（可同时带上同目录的 dp/ 配置）；
      - 其他（.db / .sqlite / .db3 / 无后缀）：原样存成 EasyBot.db。
    """
    purge_uploads()
    token = secrets.token_hex(8)
    token_dir = os.path.join(upload_root(), token)
    os.makedirs(token_dir, exist_ok=True)

    name = os.path.basename(str(filename or "EasyBot.db")).strip() or "EasyBot.db"
    low = name.lower()

    if low.endswith(".zip"):
        tmp_zip = os.path.join(token_dir, "upload.zip")
        stream.save(tmp_zip)
        if os.path.getsize(tmp_zip) > MAX_UPLOAD_BYTES:
            shutil.rmtree(token_dir, ignore_errors=True)
            raise ValueError("文件太大（上限 1 GB）")
        try:
            with zipfile.ZipFile(tmp_zip) as zf:
                _safe_extract(zf, token_dir)
        except zipfile.BadZipFile:
            shutil.rmtree(token_dir, ignore_errors=True)
            raise ValueError("压缩包损坏或不是 zip 文件")
        except Exception:
            shutil.rmtree(token_dir, ignore_errors=True)
            raise
        finally:
            try:
                os.remove(tmp_zip)
            except OSError:
                pass
        db_dir = _find_db_dir(token_dir)
        if not db_dir:
            shutil.rmtree(token_dir, ignore_errors=True)
            raise ValueError("压缩包里没有找到 EasyBot.db")
    else:
        db_dir = token_dir
        db_path = os.path.join(token_dir, "EasyBot.db")
        stream.save(db_path)
        if os.path.getsize(db_path) > MAX_UPLOAD_BYTES:
            shutil.rmtree(token_dir, ignore_errors=True)
            raise ValueError("文件太大（上限 1 GB）")

    rel = os.path.relpath(db_dir, token_dir)
    with open(os.path.join(token_dir, "_upload.json"), "w", encoding="utf-8") as f:
        json.dump({"dir": rel, "name": name}, f)

    return {
        "token": token,
        "dir": db_dir,
        "name": name,
        "dp": os.path.isdir(os.path.join(db_dir, "dp")),
    }


def resolve_upload(token: str) -> str:
    """上传 token → 源目录。过期/不存在返回空串。"""
    if not _valid_token(str(token or "")):
        return ""
    token_dir = os.path.join(upload_root(), token)
    meta_path = os.path.join(token_dir, "_upload.json")
    try:
        with open(meta_path, encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, ValueError):
        return ""
    db_dir = os.path.abspath(os.path.join(token_dir, str(meta.get("dir") or ".")))
    token_abs = os.path.abspath(token_dir)
    if db_dir != token_abs and not db_dir.startswith(token_abs + os.sep):
        return ""
    return db_dir if os.path.isfile(os.path.join(db_dir, "EasyBot.db")) else ""


def drop_upload(token: str) -> None:
    if not _valid_token(str(token or "")):
        return
    shutil.rmtree(os.path.join(upload_root(), token), ignore_errors=True)


def inspect(easybot_dir: str) -> Dict[str, Any]:
    """只读扫一遍源库：会导入多少条，源库什么时候更新的。不写任何东西。"""
    out: Dict[str, Any] = {
        "path": os.path.abspath(easybot_dir) if easybot_dir else "",
        "db": "",
        "tables": {},
        "counts": {},
        "db_time": 0,
        "already": status(),
    }
    if not easybot_dir:
        out["error"] = "没有指定 EasyBot 目录"
        return out
    db_file = os.path.join(easybot_dir, "EasyBot.db")
    if not os.path.exists(db_file):
        out["error"] = f"这个目录里没有 EasyBot.db：{db_file}"
        return out
    out["db"] = db_file
    try:
        out["db_time"] = int(os.path.getmtime(db_file))
    except OSError:
        pass

    try:
        conn = _open_source(easybot_dir)
    except Exception as e:
        out["error"] = f"打不开数据库：{type(e).__name__}: {e}"
        return out
    try:
        wanted = ["ServerInfo", "SocialAccount", "Player", "PlayerServerInfo",
                  "Group", "PlayerRecords"]
        for table in wanted:
            exists = _table_exists(conn, table)
            out["tables"][table] = exists
            if exists:
                out["counts"][table] = conn.execute(
                    f'SELECT COUNT(*) AS c FROM "{table}"').fetchone()["c"]
        # dp 目录里有多少份配置能搬
        dp = os.path.join(easybot_dir, "dp")
        out["dp_files"] = sorted(os.listdir(dp)) if os.path.isdir(dp) else []
    except Exception as e:
        out["error"] = f"读取失败：{type(e).__name__}: {e}"
    finally:
        conn.close()
    return out


def status() -> Dict[str, Any]:
    """面板这边的迁移状态：上次什么时候导的、从哪导的、现在库里有多少。"""
    counts = {}
    try:
        counts = db.stats()
    except Exception:
        pass
    migrated_at = db.get_meta("easybot_migrated_at", "")
    return {
        "migrated": bool(migrated_at),
        "migrated_at": int(migrated_at) if str(migrated_at).isdigit() else 0,
        "source": db.get_meta("easybot_source", ""),
        "counts": counts,
    }


def run(source: Optional[str] = None, *, include_records: bool = False,
        backup: bool = True, record_limit: int = 0, logger=None) -> Dict[str, Any]:
    """页面入口：执行一次完整导入。

    `source` 可以是 EasyBot 目录，也可以是 EasyBot.db 的路径（页面上用户直接
    复制过来的多半是后者）。为空则自动找。
    """
    path = _resolve_dir(source)
    if not path:
        return {"error": "没找到 EasyBot 目录，请手动填写（目录里要有 EasyBot.db）"}
    report = migrate(path, with_records=include_records, backup=backup,
                     record_limit=record_limit, logger=logger)
    report["dir"] = path
    report["summary"] = _summary(report)
    return report


def _resolve_dir(source: Optional[str]) -> str:
    """把用户给的路径统一成「含 EasyBot.db 的目录」。"""
    raw = str(source or "").strip().strip('"')
    if not raw:
        return find_source()
    if os.path.isfile(raw):
        return os.path.dirname(os.path.abspath(raw))
    if os.path.isdir(raw):
        return os.path.abspath(raw)
    return ""


def _summary(report: Dict[str, Any]) -> str:
    parts = [
        f"服务器 +{report['servers']['created']}",
        f"社交账号 {report['social_accounts']}",
        f"玩家 {report['players']}",
        f"群组 {report['groups']}",
    ]
    if report.get("players_merged"):
        parts.append(f"合并改名 {report['players_merged']}")
    if report.get("records"):
        parts.append(f"历史记录 {report['records']}")
    return "导入完成：" + "、".join(parts)


# ======================================================================
# 命令行入口
# ======================================================================

def _cli(argv=None) -> int:
    """命令行导入。给「历史记录几十万条」这种页面里跑不动的情况用。

    在 windmoon_panel 目录下跑（要从那里 import 面板）：

        python -m core.mc.migrate --scan
        python -m core.mc.migrate --source D:/EasyBot
        python -m core.mc.migrate --records --limit 200000
        python -m core.mc.migrate --clear-records

    页面上的「从 EasyBot 导入」走的是同一套函数，两边结果一致。
    """
    import argparse
    import logging

    ap = argparse.ArgumentParser(
        description="从 EasyBot 导入数据到面板（幂等，可重复跑）")
    ap.add_argument("--source", default="",
                    help="EasyBot 目录或 EasyBot.db 的路径；不给则自动找")
    ap.add_argument("--data-dir", default="",
                    help="面板数据库放哪（默认 <面板根>/data/mc）；导到别处时用")
    ap.add_argument("--scan", action="store_true", help="只看会导入什么，不写数据")
    ap.add_argument("--records", action="store_true", help="连历史记录一起导（很慢）")
    ap.add_argument("--limit", type=int, default=0, help="历史记录最多导多少条（0 = 不限）")
    ap.add_argument("--clear-records", action="store_true", help="清空面板已有的历史记录")
    args = ap.parse_args(argv)

    # CLI 里没有面板，得自己把数据目录绑上。
    # 默认是 <面板根>/data/mc —— 和面板运行时用的是同一个。
    from . import store
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    data_dir = os.path.abspath(args.data_dir) if args.data_dir else os.path.join(root, "data", "mc")
    os.makedirs(data_dir, exist_ok=True)

    logger = logging.getLogger("migrate")
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    db.bind(data_dir)
    logger.info(f"面板数据库: {db.db_path()}")

    if args.clear_records:
        def _clear(conn):
            return conn.execute("DELETE FROM player_record").rowcount
        removed = db._exec_write(_clear)
        logger.info(f"清空历史记录：删了 {removed} 条")
        return 0

    path = _resolve_dir(args.source)
    if not path:
        logger.error("没找到 EasyBot 目录（用 --source 指定，目录里要有 EasyBot.db）")
        return 2

    if args.scan:
        info = inspect(path)
        if info.get("error"):
            logger.error(info["error"])
            return 2
        logger.info(f"EasyBot: {info['db']}")
        for table, n in (info.get("counts") or {}).items():
            logger.info(f"  {table}: {n}")
        logger.info(f"  可搬的 dp 配置: {len(info.get('dp_files') or [])} 份")
        logger.info(f"面板已有: {info.get('already', {}).get('counts')}")
        return 0

    report = run(source=path, include_records=args.records,
                 record_limit=args.limit, logger=logger)
    if report.get("error"):
        logger.error(report["error"])
        return 2
    logger.info(report.get("summary", "导入完成"))
    for line in report.get("warnings") or []:
        logger.warning("  ! " + str(line))
    logger.info(f"面板现在有: {db.stats()}")
    if report.get("backup"):
        logger.info(f"导入前的备份: {report['backup']}")
    return 0


if __name__ == "__main__":      # pragma: no cover
    import sys as _sys
    raise SystemExit(_cli())
