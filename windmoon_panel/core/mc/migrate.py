"""EasyBot 两阶段导入：只读识别 → 用户确认 → 强制备份 → 原子迁移。

ZIP 只读取 EasyBot.db 及其同级 dp/ 支持配置；源库应先关闭 EasyBot 并完成
WAL checkpoint 再复制。历史固定导入 Type IN (0,2,4)，通过独立来源表幂等，
不约束 player_record 内容，也不删除旧重复记录。详见 `docs/EasyBot迁移说明.md`。
"""

import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import stat
import tempfile
import threading
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path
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
    uri = Path(path).resolve().as_uri() + "?mode=ro&immutable=1"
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
    except sqlite3.Error as exc:
        if str(exc).startswith("no such table:"):
            return []
        raise ValueError(f"EasyBot 数据表读取失败：{exc}") from exc


# ======================================================================
# 主流程
# ======================================================================

_import_lock = threading.Lock()
_upload_lock = threading.RLock()
_active_uploads = set()


class MigrationBusy(ValueError):
    """另一个导入仍在进行；保留上传文件供稍后重试。"""


@contextmanager
def claim_upload(token: str):
    """同一 token 的确认请求互斥，也防止清理线程删掉使用中的源库。"""
    with _upload_lock:
        if token in _active_uploads:
            raise MigrationBusy("这个文件正在导入，请勿重复提交")
        source = resolve_upload(token)
        if not source:
            raise ValueError("上传的文件已过期或不存在，请重新上传")
        _active_uploads.add(token)
    try:
        yield source
    finally:
        with _upload_lock:
            _active_uploads.discard(token)


def migrate(easybot_dir: str, *, logger=None) -> Dict[str, Any]:
    """固定导入玩家、配置及进服/聊天/死亡历史。备份失败或任一步失败不写入。"""
    from . import store

    if not _import_lock.acquire(blocking=False):
        raise MigrationBusy("已有 EasyBot 导入正在进行，请稍后重试")
    report: Dict[str, Any] = {
        "source": os.path.join(easybot_dir, "EasyBot.db"),
        "servers": {"created": 0, "matched": 0},
        "social_accounts": 0, "players": 0, "players_merged": 0,
        "player_servers": 0, "groups": 0, "records": 0,
        "records_skipped": 0, "configs": [], "warnings": [],
    }
    try:
        plan = inspect(easybot_dir)
        if plan.get("error"):
            raise ValueError(plan["error"])
        configs, config_errors, reason, config_missing = _scan_configs(easybot_dir)
        report["warnings"].extend(config_errors)
        report["config_missing"] = config_missing
        if config_missing:
            report["warnings"].append(
                f"缺少 {len(config_missing)} 个推荐配置文件，本次不会更新这些配置："
                + "、".join(config_missing))
        if not configs and reason:
            report["warnings"].append(reason)
        conn = _open_source(easybot_dir)
        try:
            # store 普通写操作先拿 store 锁，再拿 db 写锁，迁移遵守相同顺序。
            with store._lock:
                report["backup"] = backup_db()  # 成功才允许开启写事务
                with db.transaction():
                    server_map, token_map = _migrate_servers(conn, report, logger)
                    _drop_legacy_tokens(report)
                    _migrate_social(conn, report, logger)
                    _migrate_players(conn, report, server_map, logger)
                    _migrate_groups(conn, report, logger)
                    _migrate_records(conn, report, logger, token_map)
                    _migrate_configs(configs, report, logger, token_map)
                    _migrate_welcome(configs, report, logger)
                    db.set_meta("easybot_migrated_at", str(db.now()))
                    db.set_meta("easybot_source", os.path.abspath(easybot_dir))
        finally:
            conn.close()
        return report
    finally:
        _import_lock.release()


# ======================================================================
# 各表
# ======================================================================

def _migrate_servers(conn, report, logger) -> tuple:
    """EasyBot ServerInfo → 面板服务器清单。

    返回 `(server_map, token_map)`：
      · server_map：{EasyBot Id: 面板 server id}，玩家归属用；
      · token_map：{EasyBot Token: 面板 server id}，历史与配置映射用。

    旧 Token 只存在于本次导入的返回值里，不写进服务器清单 —— 服务器一律用
    面板自己生成的密钥。重复导入靠名称匹配已有服务器，密钥保持不变。
    """
    from . import store

    mapping: Dict[int, str] = {}
    tokens: Dict[str, str] = {}
    for row in _rows(conn, "SELECT * FROM ServerInfo"):
        name = (row["Name"] or "").strip()
        token = str(row["Token"] or "")
        if not name:
            continue
        existing = store.find_by_name(name)
        if existing:
            # 已经迁过（或用户手动建过同名服务器）：不动密钥
            mapping[int(row["Id"])] = existing["id"]
            report["servers"]["matched"] += 1
        else:
            srv = store.add_server(name)
            mapping[int(row["Id"])] = srv["id"]
            report["servers"]["created"] += 1
        if token:
            owner = tokens.get(token)
            if owner and owner != mapping[int(row["Id"])]:
                raise ValueError(
                    "EasyBot 里有多个服务器共用同一个 Token，无法确定配置应归到哪台服务器，"
                    "请先在 EasyBot 中修正后重试")
            tokens[token] = mapping[int(row["Id"])]

    _log(logger, f"服务器: 新建 {report['servers']['created']} / 命中已有 "
                 f"{report['servers']['matched']}")
    return mapping, tokens


def _drop_legacy_tokens(report) -> None:
    """清掉旧版本遗留在服务器清单里的 EasyBot Token。

    只删字段，不动密钥和其它设置；没有旧字段时什么都不做。
    """
    from . import store

    with store._lock:
        servers = store.list_servers()
        cleaned = [s for s in servers if "easybot_token" in s]
        if not cleaned:
            return
        for srv in cleaned:
            srv.pop("easybot_token", None)
        store._save_servers(servers)
    report["warnings"].append(
        f"已清除 {len(cleaned)} 台服务器上遗留的 EasyBot 旧 Token，桥接请使用面板生成的密钥。")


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


def _source_identity(token) -> str:
    """每条历史以原始 Token 标识来源，与 ServerInfo 增删或上传库无关。"""
    # 不 strip 或映射 Token；无 Token 的记录共用固定空源命名空间。
    return _digest(["easybot-record-token-v1", str(token or "")])


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    default=str, separators=(",", ":")).encode("utf-8")).hexdigest()


def _record_query(conn) -> str:
    columns = list(conn.execute('PRAGMA table_info("PlayerRecords")'))
    primary = sorted((r for r in columns if r["pk"]), key=lambda r: r["pk"])
    quote = lambda name: '"' + name.replace('"', '""') + '"'
    if primary:
        identity = ", ".join(quote(r["name"]) + f' AS "__source_pk_{i}"'
                             for i, r in enumerate(primary))
        order = ", ".join(quote(r["name"]) for r in primary)
    else:
        identity, order = 'rowid AS "__source_pk_0"', "rowid"
    return (f'SELECT {identity}, * FROM "PlayerRecords" '
            f'WHERE "Type" IN (0,2,4) ORDER BY {order}')


def _migrate_records(conn, report, logger, token_map=None) -> None:
    """游标分批读取，独立来源表去重；合法的相同内容事件仍可各自保存。"""
    if not _table_exists(conn, "PlayerRecords"):
        return
    token_map = token_map or {}
    db.exec_write(lambda target: target.execute("""
        CREATE TABLE IF NOT EXISTS easybot_record_source (
            source_id TEXT NOT NULL,
            source_row TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            record_id INTEGER NOT NULL,
            imported_at INTEGER NOT NULL,
            PRIMARY KEY (source_id, source_row, content_hash)
        )
    """))
    cursor = conn.execute(_record_query(conn))
    while True:
        rows = cursor.fetchmany(2000)
        if not rows:
            break
        batch = []
        for row in rows:
            source_row = _digest([row[k] for k in row.keys()
                                  if k.startswith("__source_pk_")])
            raw = [row[k] for k in ("Name", "Token", "Type", "Data", "Time")]
            batch.append((_source_identity(row["Token"]), source_row, _digest(raw), (
                str(row["Name"] or ""), token_map.get(str(row["Token"] or ""), ""),
                int(row["Type"]), str(row["Data"] or ""),
                db.parse_dotnet_time(row["Time"]))))

        def flush(target):
            added = skipped = 0
            for source_id, source_row, content_hash, values in batch:
                exists = target.execute(
                    "SELECT 1 FROM easybot_record_source WHERE source_id=? "
                    "AND source_row=? AND content_hash=?",
                    (source_id, source_row, content_hash)).fetchone()
                if exists:
                    skipped += 1
                    continue
                record = target.execute(
                    "INSERT INTO player_record(player_name, server_id, type, data, time) "
                    "VALUES(?,?,?,?,?)", values)
                target.execute(
                    "INSERT INTO easybot_record_source "
                    "(source_id, source_row, content_hash, record_id, imported_at) "
                    "VALUES(?,?,?,?,?)",
                    (source_id, source_row, content_hash, record.lastrowid, db.now()))
                added += 1
            return added, skipped

        added, skipped = db.exec_write(flush)
        report["records"] += added
        report["records_skipped"] += skipped
    _log(logger, f"历史记录: 新增 {report['records']} / 已导入跳过 {report['records_skipped']}")


def _remap_token(token: str, token_map: Dict[str, str],
                 counter: dict, field: str) -> str:
    """旧 Token → 面板 server id；映射不到返回空串并计数（调用方决定怎么跳过）。"""
    token = str(token or "")
    if not token:
        return ""
    ours = (token_map or {}).get(token, "")
    if not ours:
        counter[field] = counter.get(field, 0) + 1
    return ours


# ======================================================================
# 配置
# ======================================================================

_SUPPORTED_CONFIGS = set(_DP_CONFIGS) | {"robot.json", "group_options_all.json"}
_MAX_CONFIG_BYTES = 16 * 1024 * 1024


def _validate_config(filename: str, data) -> None:
    if not isinstance(data, dict):
        raise ValueError("顶层必须是 JSON 对象")
    expected = {
        "command.json": "Commands", "sync.json": "options",
        "quit_options.json": "options", "template_keywords.json": "kvs",
        "template_settings.json": "data", "group_options_all.json": "Options",
    }.get(filename)
    if expected and not isinstance(data.get(expected), dict):
        raise ValueError(f"{expected} 必须是对象")
    if filename in ("sync.json", "quit_options.json", "group_options_all.json"):
        if any(not isinstance(v, dict) for v in data[expected].values()):
            raise ValueError(f"{expected} 的每一项必须是对象")
    if filename == "robot.json":
        fields = ("enableModifyGroupNickName", "forceModifyGroupNickName", "ignoreIfNameExists",
                  "renamePassOwner", "renamePassAdmin")
        if not any(key in data for key in fields):
            raise ValueError("未包含受支持的群名片设置字段")
        for key in fields:
            if key in data and not isinstance(data[key], bool):
                raise ValueError(f"{key} 必须是布尔值")
    if filename == "bind_config.json":
        for key in ("basic", "messages", "group_messages", "server_messages"):
            if key in data and not isinstance(data[key], dict):
                raise ValueError(f"{key} 必须是对象")
        for key in ("group_messages", "server_messages"):
            if any(not isinstance(v, dict) for v in data.get(key, {}).values()):
                raise ValueError(f"{key} 的每一项必须是对象")
        basic = data.get("basic", {})
        if "bind_required_servers" in basic and (
                not isinstance(basic["bind_required_servers"], list) or
                any(not isinstance(v, str) for v in basic["bind_required_servers"])):
            raise ValueError("basic.bind_required_servers 必须是 Token 字符串数组")
    if filename == "command.json":
        for cid, command in data["Commands"].items():
            if not isinstance(command, dict):
                raise ValueError(f"Commands.{cid} 必须是对象")
            # 只校验运行时会解引用的已知结构，允许未知字段与缺省选项。
            for option in ("TextOptions", "PapiOptions", "RunOptions"):
                if option in command and not isinstance(command[option], dict):
                    raise ValueError(f"Commands.{cid}.{option} 必须是对象")
            actions = command.get("RunOptions", {}).get("Commands", [])
            if not isinstance(actions, list):
                raise ValueError(f"Commands.{cid}.RunOptions.Commands 必须是数组")
            if any(not isinstance(item, dict) for item in actions):
                raise ValueError(f"Commands.{cid}.RunOptions.Commands 的每一项必须是对象")
            for field in ("Type", "Permissions", "MultipleAccounts"):
                try:
                    int(command.get(field) or 0)
                except (TypeError, ValueError, OverflowError) as exc:
                    raise ValueError(f"Commands.{cid}.{field} 必须可转换为整数") from exc
            scopes = command.get("Scopes", [])
            if not isinstance(scopes, list):
                raise ValueError(f"Commands.{cid}.Scopes 必须是数组")
            for scope in scopes:
                if not isinstance(scope, dict) or not isinstance(scope.get("Servers", []), list):
                    raise ValueError(f"Commands.{cid}.Scopes 的项和 Servers 格式不正确")
                if any(not isinstance(v, str) for v in scope.get("Servers", [])):
                    raise ValueError(f"Commands.{cid}.Scopes.Servers 必须是 Token 字符串数组")


def _scan_configs(easybot_dir: str):
    """仅合法且受支持的配置算作已识别，非法文件逐项说明。

    返回值第四项是「推荐但本次没有的文件」：缺任意一个都不阻止导入，
    只用于预览和报告里提醒哪些配置这次不会更新。
    """
    dp = os.path.join(easybot_dir, "dp")
    if not os.path.isdir(dp):
        return {}, [], "未识别面板配置文件：没有 dp/ 目录；仅导入数据库数据。", sorted(_SUPPORTED_CONFIGS)
    configs, errors = {}, []
    for filename in sorted(_SUPPORTED_CONFIGS):
        path = os.path.join(dp, filename)
        if not os.path.isfile(path):
            continue
        try:
            if os.path.getsize(path) > _MAX_CONFIG_BYTES:
                raise ValueError("配置文件超过 16 MB")
            with open(path, encoding="utf-8-sig") as stream:
                data = json.load(stream, parse_constant=lambda value: (_ for _ in ()).throw(
                    ValueError(f"不支持的 JSON 常量 {value}")))
            _validate_config(filename, data)
            configs[filename] = data
        except (OSError, UnicodeError, ValueError, RecursionError) as exc:
            errors.append(f"dp/{filename} 配置无效，已跳过：{exc}")
    missing = sorted(name for name in _SUPPORTED_CONFIGS
                     if not os.path.isfile(os.path.join(dp, name)))
    reason = "" if configs else "未识别面板配置文件：dp/ 为空，或没有有效的受支持 JSON；不会导入任何配置。"
    return configs, errors, reason, missing


def _save_config_bundle(config_dir: str) -> Dict[str, Any]:
    """确认前备份，原子导入配置 ZIP 中的受支持设置。

    配置包没有源服务器清单，无法把旧 Token 映射到面板服务器；因此不读取
    任何已存旧 Token，映射不到的服务器引用直接跳过并提醒。
    """
    from . import store

    configs, errors, reason, missing = _scan_configs(config_dir)
    if not configs:
        raise ValueError(reason or "没有有效的受支持面板配置文件")
    if not _import_lock.acquire(blocking=False):
        raise MigrationBusy("已有 EasyBot 导入正在进行，请稍后重试")
    report = {
        "mode": "config", "source": os.path.abspath(config_dir),
        "servers": {"created": 0, "matched": 0},
        "social_accounts": 0, "players": 0, "players_merged": 0,
        "player_servers": 0, "groups": 0, "records": 0,
        "records_skipped": 0, "configs": [], "warnings": list(errors),
        "config_missing": missing,
    }
    if missing:
        report["warnings"].append(
            f"缺少 {len(missing)} 个推荐配置文件，本次不会更新这些配置："
            + "、".join(missing))
    try:
        with store._lock:
            report["backup"] = backup_db()
            with db.transaction():
                _migrate_configs(configs, report, None)
                _migrate_welcome(configs, report, None)
                db.set_meta("easybot_config_imported_at", str(db.now()))
                db.set_meta("easybot_config_source", os.path.abspath(config_dir))
        report["summary"] = f"面板配置导入完成：{len(report['configs'])} 份"
        return report
    finally:
        _import_lock.release()


def inspect_config_upload(config_dir: str) -> Dict[str, Any]:
    """识别只含 dp/ 的配置包。"""
    configs, errors, reason, missing = _scan_configs(config_dir)
    if not configs:
        raise ValueError(reason or "没有有效的受支持面板配置文件")
    return {"configs": sorted(configs), "config_errors": errors,
            "config_missing": missing}



def _migrate_configs(configs, report, logger, token_map=None) -> None:
    token_map = token_map or {}
    unmapped: Dict[str, int] = {}
    for filename, key in _DP_CONFIGS.items():
        if filename not in configs:
            continue
        data = configs[filename]
        if key == "sync":
            data = _remap_sync(data, token_map, unmapped)
        elif key == "bind_config":
            data = _remap_bind_config(data, token_map, unmapped)
        elif key == "commands":
            data = _remap_commands(data, token_map, unmapped)
        elif key == "template_keywords":
            data = _remap_template_keywords(data, token_map, unmapped)
        settings.save(key, data)
        report["configs"].append(filename)

    robot = configs.get("robot.json")
    if robot is not None:
        fields = ("enableModifyGroupNickName", "forceModifyGroupNickName",
                  "ignoreIfNameExists", "renamePassOwner", "renamePassAdmin")
        settings.save("rename_options", {key: robot[key] for key in fields if key in robot})
        report["configs"].append("robot.json (rename_options)")

    if unmapped:
        detail = "、".join(f"{name} {count} 处" for name, count in sorted(unmapped.items()))
        report["warnings"].append(
            f"以下服务器引用在本次导入中找不到对应服务器，已跳过（旧 Token 不写入面板）：{detail}。"
            "需要的话请在面板对应页面重新选择服务器。")
    _log(logger, f"配置: {len(report['configs'])} 份")


def _remap_commands(data, token_map, unmapped):
    import copy
    out = copy.deepcopy(data)
    for command in out["Commands"].values():
        for scope in command.get("Scopes", []):
            mapped = []
            for token in scope.get("Servers", []):
                ours = _remap_token(token, token_map, unmapped, "自定义命令")
                if ours:
                    mapped.append(ours)
            scope["Servers"] = mapped
    return out


def _remap_sync(data, token_map, unmapped):
    """sync.json 的键是 EasyBot Token，换成面板 server id；映射不到的条目跳过。"""
    options = (data or {}).get("options")
    if not isinstance(options, dict):
        return data
    remapped = {}
    for token, cfg in options.items():
        ours = _remap_token(token, token_map, unmapped, "群服互通")
        if ours:
            remapped[ours] = cfg
    return {"options": remapped}


def _remap_bind_config(data, token_map, unmapped):
    """绑定设置里按服务器索引的两处引用换成面板 server id。

    EasyBot 的 bind_config 有两处按服务器索引，都是 **Token**：
      - `basic.bind_required_servers`：必须绑定才能进的服务器
      - `server_messages`：按服务器覆盖的消息模板
    映射不到的引用直接丢掉，旧 Token 不写进面板。
    """
    if not isinstance(data, dict):
        return data
    out = dict(data)

    basic = dict(out.get("basic") or {})
    if isinstance(basic.get("bind_required_servers"), list):
        mapped = []
        for token in basic["bind_required_servers"]:
            ours = _remap_token(token, token_map, unmapped, "绑定必需服务器")
            if ours:
                mapped.append(ours)
        basic["bind_required_servers"] = mapped
    out["basic"] = basic

    for field in ("server_messages",):
        table = out.get(field)
        if not isinstance(table, dict):
            continue
        remapped = {}
        for token, cfg in table.items():
            ours = _remap_token(token, token_map, unmapped, "绑定服务器消息")
            if ours:
                remapped[ours] = cfg
        out[field] = remapped
    return out


def _remap_template_keywords(data, token_map, unmapped):
    """模板关键词里的服务器 token 换成面板 server id。

    `token` 为空表示「不挑服务器」，保持为空；映射不到的整条关键词丢掉，
    避免旧 Token 留在面板配置里（页面保存时本来也会丢掉它）。
    """
    kvs = (data or {}).get("kvs")
    if not isinstance(kvs, dict):
        return data
    out_kvs = {}
    for pid, items in kvs.items():
        cleaned = []
        for item in (items or []):
            if not isinstance(item, dict):
                continue
            entry = dict(item)
            words = []
            for word in (item.get("keywords") or []):
                if not isinstance(word, dict):
                    continue
                token = str(word.get("token") or "")
                if token:
                    ours = _remap_token(token, token_map, unmapped, "模板关键词")
                    if not ours:
                        continue
                    token = ours
                entry_word = dict(word)
                entry_word["token"] = token
                words.append(entry_word)
            entry["keywords"] = words
            cleaned.append(entry)
        out_kvs[pid] = cleaned
    return {"kvs": out_kvs}


def _migrate_welcome(configs, report, logger) -> None:
    """group_options_all.json 里的入群欢迎语 → 群表的 welcome 字段。"""
    data = configs.get("group_options_all.json")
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

def backup_db() -> str:
    """使用 SQLite Backup API 包含已提交 WAL；失败直接终止导入。"""
    src = db.db_path()
    if not src or not os.path.isfile(src):
        raise RuntimeError("面板数据库不存在，无法创建导入前备份")
    folder = os.path.join(tempfile.gettempdir(), "mc_console-backup")
    os.makedirs(folder, exist_ok=True)
    fd, dst = tempfile.mkstemp(prefix=os.path.basename(src) + ".bak-", suffix=".db", dir=folder)
    os.close(fd)
    try:
        source_uri = Path(src).resolve().as_uri() + "?mode=ro"
        source = sqlite3.connect(source_uri, uri=True, timeout=15)
        try:
            target = sqlite3.connect(dst)
            try:
                source.backup(target)
                if target.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise RuntimeError("备份数据库完整性检查失败")
            finally:
                target.close()
        finally:
            source.close()
        return dst
    except Exception as exc:
        try:
            os.remove(dst)
        except OSError:
            pass
        raise RuntimeError(f"导入前备份失败，未执行迁移：{exc}") from exc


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

_UPLOAD_ROOT = "easybot_migrate"
# 单次上传上限 1 GB、解压后上限 2 GB —— EasyBot.db 通常几十到几百 MB，
# 留足余量，同时挡住误传大文件把磁盘写满。
MAX_UPLOAD_BYTES = 1024 * 1024 * 1024
_MAX_UNCOMPRESSED = 2 * 1024 * 1024 * 1024


def upload_root() -> str:
    """临时上传目录：<面板数据目录>/easybot_migrate/<token>/。"""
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
    with _upload_lock:
        for name in names:
            if name in _active_uploads or not _valid_token(name):
                continue
            path = os.path.join(root, name)
            try:
                if os.path.isdir(path) and now - os.path.getmtime(path) > max_age:
                    shutil.rmtree(path, ignore_errors=True)
            except OSError:
                pass


def _valid_token(token: str) -> bool:
    return len(token) == 16 and all(c in "0123456789abcdef" for c in token)


def _safe_extract(zf: zipfile.ZipFile, dest: str) -> str:
    """先检查全部目录项，再只提取唯一 db 和同级支持配置到固定目标名。"""
    entries = zf.infolist()
    if len(entries) > 20000:
        raise ValueError("压缩包文件数量过多（上限 20000 项）")
    names, files, total = {}, set(), 0
    device = re.compile(r"^(con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])(?:\.|$)", re.I)
    for member in entries:
        name = member.orig_filename.replace("\\", "/")
        parts = name.rstrip("/").split("/")
        if (not name or name.startswith("/") or len(name) > 512 or
                any(not p or p in (".", "..") or p.endswith((".", " ")) or
                    any(ord(c) < 32 or c in ':<>"|?*' for c in p) or
                    device.match(p) for p in parts)):
            raise ValueError("压缩包包含不安全路径（路径穿越、设备名或 ADS 等）")
        mode = (member.external_attr >> 16) & 0xffff
        if stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise ValueError("压缩包包含符号链接或特殊设备文件")
        if member.flag_bits & 1:
            raise ValueError("不支持加密压缩包")
        key = "/".join(parts).casefold()
        if key in names:
            raise ValueError("压缩包存在重复或大小写冲突路径")
        names[key] = member
        if not member.is_dir():
            files.add(key)
        total += member.file_size
        if member.file_size < 0 or total > _MAX_UNCOMPRESSED:
            raise ValueError("压缩包声明的解压体积超过 2 GB")
    for key in names:
        parts = key.split("/")
        if any("/".join(parts[:i]) in files for i in range(1, len(parts))):
            raise ValueError("压缩包存在文件与目录路径冲突")
    databases = [name for name in files if name.rsplit("/", 1)[-1] == "easybot.db"]
    if len(databases) > 1:
        raise ValueError("压缩包包含多个 EasyBot.db，无法确定要导入的数据库")
    config_dirs = set()
    for name in files:
        base = name.rsplit("/", 1)[-1]
        if base.lower() == "easybot.db":
            continue
        parent = name.rsplit("/", 1)[0] if "/" in name else ""
        if base in _SUPPORTED_CONFIGS:
            if parent == "dp" or parent.endswith("/dp"):
                config_dirs.add(parent)
            elif not parent:
                config_dirs.add("")
    if len(config_dirs) > 1:
        raise ValueError("压缩包包含多个 dp 配置目录，无法确定要导入的配置")
    if not databases and not config_dirs:
        raise ValueError("压缩包中未找到 EasyBot.db 或可识别的 dp 配置 JSON")

    selected = []
    if databases:
        database = databases[0]
        if len(database.split("/")) > 2:
            raise ValueError("EasyBot.db 只能在 ZIP 根目录或一层外包装目录内")
        db_parent = database.rsplit("/", 1)[0] if "/" in database else ""
        selected.append((names[database], "source/EasyBot.db", _MAX_UNCOMPRESSED))
        config_parent = (db_parent + "/dp") if db_parent else "dp"
        config_files = [filename for filename in sorted(_SUPPORTED_CONFIGS)
                        if config_parent + "/" + filename in names]
        config_destination = "source/dp"
    else:
        database = ""
        config_parent = next(iter(config_dirs))
        config_files = [filename for filename in sorted(_SUPPORTED_CONFIGS)
                        if ((config_parent + "/") if config_parent else "") + filename in names]
        config_destination = "config/dp"

    if config_parent and len(config_parent.split("/")) > 2:
        raise ValueError("dp 配置目录只能在 ZIP 根目录或一层外包装目录内")
    for filename in config_files:
        member_path = ((config_parent + "/") if config_parent else "") + filename
        selected.append((names[member_path], config_destination + "/" + filename,
                         _MAX_CONFIG_BYTES))
    if not selected:
        raise ValueError("压缩包中没有可提取的数据库或有效配置")

    os.makedirs(dest, exist_ok=True)
    written = 0
    for member, relative, limit in selected:
        if member.file_size > limit:
            raise ValueError(f"{relative} 超过允许大小")
        target = os.path.join(dest, *relative.split("/"))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        size = 0
        with zf.open(member) as source, open(target, "xb") as output:
            while True:
                chunk = source.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                written += len(chunk)
                if size > limit or written > _MAX_UNCOMPRESSED:
                    raise ValueError("压缩包实际解压大小超过限制")
                output.write(chunk)
        if size != member.file_size:
            raise ValueError("压缩包文件大小校验失败")
    return dest


def _save_upload(stream, path: str) -> None:
    source = getattr(stream, "stream", stream)
    size = 0
    with open(path, "xb") as output:
        while True:
            chunk = source.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_UPLOAD_BYTES:
                raise ValueError("文件太大（上限 1 GB）")
            output.write(chunk)


def prepare_upload(stream, filename: str) -> Dict[str, Any]:
    """只准备文件，不导入。ZIP 支持一层包装，只提取数据库及同级支持配置。"""
    purge_uploads()
    token = secrets.token_hex(8)
    token_dir = os.path.join(upload_root(), token)
    os.makedirs(token_dir, exist_ok=False)
    name = str(filename or "EasyBot.db").replace("\\", "/").rsplit("/", 1)[-1].strip() or "EasyBot.db"
    try:
        name = str(filename or "EasyBot.db").replace("\\", "/").rsplit("/", 1)[-1].strip() or "EasyBot.db"
        db_dir = os.path.join(token_dir, "source")
        if name.lower().endswith(".zip"):
            tmp_zip = os.path.join(token_dir, "upload.zip")
            _save_upload(stream, tmp_zip)
            try:
                with zipfile.ZipFile(tmp_zip) as archive:
                    _safe_extract(archive, token_dir)
            except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError) as exc:
                raise ValueError(f"压缩包损坏或格式不支持：{exc}") from exc
            finally:
                os.remove(tmp_zip)
            mode = "database" if os.path.isfile(os.path.join(db_dir, "EasyBot.db")) else "config"
            if mode == "config" and not os.path.isdir(os.path.join(token_dir, "config", "dp")):
                raise ValueError("压缩包中未找到 EasyBot.db 或可识别的 dp 配置 JSON")
            prepared_dir = db_dir if mode == "database" else os.path.join(token_dir, "config")
        else:
            os.makedirs(db_dir, exist_ok=False)
            _save_upload(stream, os.path.join(db_dir, "EasyBot.db"))
            mode, prepared_dir = "database", db_dir
        with open(os.path.join(token_dir, "_upload.json"), "w", encoding="utf-8") as output:
            json.dump({"dir": os.path.relpath(prepared_dir, token_dir),
                       "name": name, "mode": mode}, output)
        return {"token": token, "dir": prepared_dir, "name": name, "mode": mode,
                "dp": os.path.isdir(os.path.join(prepared_dir, "dp"))}
    except Exception:
        shutil.rmtree(token_dir, ignore_errors=True)
        raise


def resolve_upload(token: str) -> str:
    """上传 token → 源目录。过期/不存在返回空串。"""
    if not _valid_token(str(token or "")):
        return ""
    token_dir = os.path.abspath(os.path.join(upload_root(), token))
    try:
        meta = json.loads(Path(token_dir, "_upload.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    path = os.path.abspath(os.path.join(token_dir, str(meta.get("dir") or "")))
    if path != token_dir and not path.startswith(token_dir + os.sep):
        return ""
    mode = meta.get("mode", "database")
    if mode == "database":
        return path if os.path.isfile(os.path.join(path, "EasyBot.db")) else ""
    if mode == "config":
        return path if os.path.isdir(os.path.join(path, "dp")) else ""
    return ""


def upload_mode(token: str) -> str:
    if not _valid_token(str(token or "")):
        return ""
    try:
        meta = json.loads(Path(upload_root(), token, "_upload.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return meta.get("mode", "database")


def drop_upload(token: str) -> None:
    if not _valid_token(str(token or "")):
        return
    shutil.rmtree(os.path.join(upload_root(), token), ignore_errors=True)


def discard_upload(token: str) -> bool:
    """用户放弃这次上传时删掉临时目录。正在导入的 token 不删，返回 False。"""
    if not _valid_token(str(token or "")):
        return False
    with _upload_lock:
        if token in _active_uploads:
            return False
        shutil.rmtree(os.path.join(upload_root(), token), ignore_errors=True)
    return True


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
                where = ' WHERE "Type" IN (0,2,4)' if table == "PlayerRecords" else ""
                out["counts"][table] = conn.execute(
                    f'SELECT COUNT(*) AS c FROM "{table}"{where}').fetchone()["c"]
        if not out["tables"].get("Player"):
            raise ValueError("未识别 EasyBot 玩家数据库（缺少 Player 表）")
        required = {
            "ServerInfo": {"Id", "Name", "Token"},
            "SocialAccount": {"Id", "Platform", "Uuid", "Name", "AvatarUrl"},
            "Player": {"Id", "Name", "Uuid", "Ip", "IpString", "SocialAccountId", "CreatedTime", "LastUpdatedTime"},
            "PlayerServerInfo": {"PlayersId", "ServersId"},
            "Group": {"GroupId", "Platform", "Name", "GroupAvatar", "MemberCount", "MaxMemberCount", "Enabled"},
            "PlayerRecords": {"Name", "Token", "Type", "Data", "Time"},
        }
        for table, needed in required.items():
            if not out["tables"].get(table):
                continue
            have = {r["name"] for r in conn.execute(f'PRAGMA table_info("{table}")')}
            if not needed <= have:
                raise ValueError(f"{table} 缺少必要字段：{', '.join(sorted(needed - have))}")
        configs, config_errors, reason, config_missing = _scan_configs(easybot_dir)
        out["dp_files"] = sorted(configs)
        out["config_missing"] = config_missing
        out["has_dp"] = os.path.isdir(os.path.join(easybot_dir, "dp"))
        out["configs_recognized"] = bool(configs)
        out["config_errors"] = config_errors
        out["config_reason"] = reason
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


def run(source: Optional[str] = None, *, logger=None, mode: str = "database") -> Dict[str, Any]:
    """页面入口：执行一次完整导入。

    `source` 可以是 EasyBot 目录，也可以是 EasyBot.db 的路径（页面上用户直接
    复制过来的多半是后者）。为空则自动找。
    """
    if mode == "config":
        path = os.path.abspath(str(source or ""))
        if not os.path.isdir(os.path.join(path, "dp")):
            raise ValueError("上传的配置压缩包不存在或已过期，请重新上传")
        report = _save_config_bundle(path)
        report["dir"] = path
        return report
    path = _resolve_dir(source)
    if not path:
        return {"error": "没找到 EasyBot 目录，请手动填写（目录里要有 EasyBot.db）"}
    report = migrate(path, logger=logger)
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
    parts.append(f"历史记录 +{report['records']}（已导入跳过 {report.get('records_skipped', 0)}）")
    parts.append(f"配置 {len(report.get('configs', []))} 份")
    return "导入完成：" + "、".join(parts)


# ======================================================================
# 后台导入任务（页面用）
# ======================================================================
# 「确认导入」以前在 Flask 请求里同步跑 run()：83 万条记录要跑几十秒，这期间整个
# 面板的 HTTP 都停摆 —— 面板是 gevent（没打 monkey patch），一个原生阻塞调用就把
# 所有请求 / SSE 的 greenlet 一起卡住。现在请求只做「占住 token + 起线程」就返回，
# 导入在一条普通 OS 线程里跑，页面轮询 task_status() / latest_task() 看进度和结果。
#
# 这里只管**任务状态**；导入本身（事务、备份、幂等、claim_upload 的互斥）一行没动。
# 线程里跑的是阻塞的 SQLite 操作，正好该在 OS 线程里，不该在 greenlet 里。
#
# 状态是进程内的一张表：面板重启就没了。前端拿到 unknown 要明确告诉用户「没法确认
# 这次导入的结果」，而不是一直转圈（导入本身要么整体提交、要么一点没改，所以
# 核对一下数据或重导一次即可 —— 重导会跳过已导入的历史）。

_task_lock = threading.Lock()
_tasks: Dict[str, Dict[str, Any]] = {}   # token → 任务状态
_TASK_KEEP = 20                          # 已结束的任务最多留这么多条（切回页面还能看结果）

TASK_RUNNING = "running"
TASK_DONE = "done"
TASK_ERROR = "error"


def _task_view(task: Optional[Dict[str, Any]], empty_state: str) -> Dict[str, Any]:
    """给接口用的快照：浅拷贝一份、补上已用秒数，别把内部字典交出去。"""
    if not task:
        return {"token": "", "state": empty_state, "message": "", "elapsed": 0}
    out = dict(task)
    now = time.time()
    end = float(out.get("finished_at") or 0) or now
    started = float(out.get("started_at") or 0) or end
    out["elapsed"] = round(max(0.0, end - started), 1)
    return out


def _task_update(token: str, **fields) -> None:
    with _task_lock:
        task = _tasks.get(token)
        if task is not None:
            task.update(fields)


def _task_finish(token: str, state: str, only_if_running: bool = False, **fields) -> None:
    """记终态，并把太旧的已结束任务清掉（只留最近 _TASK_KEEP 条，运行中的不动）。

    only_if_running=True：只在任务还停在 running 时才改。_import_worker 最外层的
    finally 用它兜底 —— 线程不管因为什么退出（包括 Exception 之外的 BaseException），
    任务都不能永远停在 running，否则页面会一直转圈。"""
    with _task_lock:
        task = _tasks.get(token)
        if task is not None:
            if only_if_running and task.get("state") != TASK_RUNNING:
                return
            task.update(fields)
            task["state"] = state
            task["finished_at"] = time.time()
        finished = sorted(
            (t for t in _tasks.values() if t.get("state") != TASK_RUNNING),
            key=lambda t: float(t.get("finished_at") or 0))
        for stale in finished[:max(0, len(finished) - _TASK_KEEP)]:
            _tasks.pop(stale.get("token"), None)


def task_status(token: str) -> Dict[str, Any]:
    """某个 token 的任务状态。查不到（面板重启过 / 标识不对）给 state='unknown'。"""
    if not _valid_token(str(token or "")):
        return _task_view(None, "unknown")
    with _task_lock:
        task = _tasks.get(token)
        return _task_view(dict(task) if task else None, "unknown")


def latest_task() -> Dict[str, Any]:
    """最近一次任务（不管成功失败、不管哪个 token）。页面切回来先按它画。"""
    with _task_lock:
        tasks = sorted(_tasks.values(),
                       key=lambda t: float(t.get("started_at") or 0), reverse=True)
        return _task_view(dict(tasks[0]) if tasks else None, "none")


def import_busy() -> bool:
    """此刻是不是已有一个导入在跑。只探一下 _import_lock，不占着。"""
    if _import_lock.acquire(blocking=False):
        _import_lock.release()
        return False
    return True


class _TaskLogger:
    """把 run(logger=…) 打出来的进度行记进任务的 phase 字段，页面能看出走到哪一步
    （「玩家: 1390」「历史记录: …」）。导入逻辑本来就会打这些日志，这里只是接住。"""

    def __init__(self, token: str):
        self._token = token

    def info(self, msg) -> None:
        _task_update(self._token, phase=str(msg))

    def warning(self, msg) -> None:      # 警告都进了 report["warnings"]，不用重复记
        return

    def debug(self, msg) -> None:
        return


def _log_error(msg: str) -> None:
    """线程里没有 Flask 请求上下文，日志走 ctx（migrate 挂在 service 的 import 链上，
    所以仍然延迟导入）。"""
    try:
        from . import ctx
        ctx.error(msg)
    except Exception:
        pass


def _import_worker(claim, token: str, source: str) -> None:
    """后台线程的主体。和原来请求里的那段一一对应：跑导入 → 成功失败都删上传文件
    → 释放 claim → 记终态。"""
    try:
        try:
            mode = upload_mode(token)
            report = run(source=source, mode=mode, logger=_TaskLogger(token))
        finally:
            # 导入跑过就删（成功失败都一样）：库只有几十 MB，重传比留残留干净。
            # 放在 claim 内部删，避免和并发清理抢同一个目录。
            drop_upload(token)
        if report.get("error"):
            _task_finish(token, TASK_ERROR, error=str(report["error"]),
                         message=str(report["error"]))
            return
        _task_finish(token, TASK_DONE, report=report,
                     message=report.get("summary") or "导入完成")
    except MigrationBusy as exc:
        # start_import() 里已经探过一次 _import_lock，但探完到线程真正跑起来之间有
        # 窗口：另一个导入（比如 CLI、或另一张页面）刚好插进来了
        _task_finish(token, TASK_ERROR, error=str(exc), message=str(exc), busy=True)
    except ValueError as exc:
        _task_finish(token, TASK_ERROR, error=str(exc), message=str(exc))
    except Exception as exc:
        _log_error(f"EasyBot 导入失败: {type(exc).__name__}: {exc}")
        message = f"导入失败，未提交任何更改：{type(exc).__name__}: {exc}"
        _task_finish(token, TASK_ERROR, error=message, message=message)
    finally:
        try:
            claim.__exit__(None, None, None)
        finally:
            # 兜底：走到这儿状态还是 running，说明线程是被 Exception 之外的东西
            # （SystemExit 之类）打断的 —— 不能让它永远转圈
            _task_finish(
                token, TASK_ERROR, only_if_running=True,
                error="导入线程意外结束，未提交任何更改（事务未提交，库没有变化）",
                message="导入线程意外结束，未提交任何更改")


def start_import(token: str) -> Dict[str, Any]:
    """页面「确认导入」：占住 token、登记任务、起后台线程，立刻返回任务状态。

    同步部分（还在请求线程里）故意把会直接变成 4xx 的两件事先做掉：
      · 另一个导入正在跑 → MigrationBusy（接口回 409）；
      · claim_upload(token)：同一个 token 同时只能有一个确认请求 → MigrationBusy
        （409）；上传过期 / 不存在 → ValueError（400）。
    claim_upload 是个 @contextmanager，而这里要「请求里占住、线程里释放」跨线程
    持有，所以手动调 __enter__ / __exit__ —— 语义和 with 语句完全一样。占住之后
    线程才起来：这期间 discard_upload / purge_uploads 都删不掉正在用的源库。
    """
    if import_busy():
        raise MigrationBusy("已有 EasyBot 导入正在进行，请稍后重试")
    claim = claim_upload(token)
    source = claim.__enter__()
    task = {
        "token": token, "state": TASK_RUNNING,
        "started_at": time.time(), "finished_at": 0.0,
        "phase": "准备中：检查源库并备份", "message": "导入进行中",
    }
    with _task_lock:
        _tasks[token] = task
    try:
        threading.Thread(target=_import_worker, args=(claim, token, source),
                         name="easybot-import-" + token[:8], daemon=True).start()
    except Exception as exc:
        # 线程都没起来：按「确认过就清掉上传文件」的规矩把源删掉、释放 claim，
        # 再把 500 抛给请求
        try:
            drop_upload(token)
        finally:
            claim.__exit__(None, None, None)
        _task_finish(token, TASK_ERROR,
                     error=f"导入没能启动：{type(exc).__name__}: {exc}",
                     message="导入没能启动")
        raise
    return _task_view(task, TASK_RUNNING)


# ======================================================================
# 命令行入口
# ======================================================================

def _cli(argv=None) -> int:
    """CLI 与页面采用同样的固定历史范围和强制备份策略。"""
    import argparse
    import logging

    ap = argparse.ArgumentParser(
        description="从 EasyBot 导入数据到面板（幂等，可重复跑）")
    ap.add_argument("--source", default="",
                    help="EasyBot 目录或 EasyBot.db 的路径；不给则自动找")
    ap.add_argument("--data-dir", default="",
                    help="面板数据库放哪（默认 <面板根>/data/mc）；导到别处时用")
    ap.add_argument("--scan", action="store_true", help="只看会导入什么，不写数据")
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

    try:
        report = run(source=path, logger=logger)
    except Exception as exc:
        logger.error(f"导入失败，已回滚：{exc}")
        return 2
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
