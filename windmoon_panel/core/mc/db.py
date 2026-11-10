"""
mc_console 的数据层（SQLite）
===========================

面板接管了 EasyBot 的角色之后，需要一套自己的库来放玩家、社交账号、群组、绑定
关系、玩家历史记录，以及从 EasyBot 那边搬过来的各项配置。

**3.12.6 起玩家会话明细（`player_session`）和地理位置（`player_geo`）也在这个库里** ——
它们原先在统计库 `mc_stats.db`，但那是「玩家」的数据，玩家管理页要显示活跃指数、
连接时长、连接次数、省份、延迟，放业务库里才不用跨库关联。统计库从那以后只剩
服务器指标和插件快照。搬迁由 `update/migrations/3.12.6.py` 完成。

**为什么是 SQLite 而不是继续用 JSON**：玩家 1393 条、社交账号 953 条、历史记录
83 万条 —— 这个量级用 JSON 每次读改写全会非常慢，而且并发写必然丢数据。
SQLite 是标准库自带（不需要装任何东西），WAL 模式下允许「一个写 + 多个读」并发，
正合这里的形态：Flask 的请求线程在看，事件循环和 WS 会话在写。

**连接策略**：不做长连接池。每次操作开一个短连接，写完就关 —— 打开 SQLite 文件的
开销是微秒级，换来的是「谁都不用操心连接是不是跨线程了」。写的串行化由 `_write_lock`
保证（SQLite 自己会用 SQLITE_BUSY 挡住并发写，但那是靠报错来实现的，不如自己排队）。

**为什么配置项存在 KV 表里**：绑定设置、群服互通、自定义命令这些配置天生是嵌套结构
（比如「群服互通」按服务器分节、「绑定设置」的消息模板还能按服务器覆盖），
在 EasyBot 那边就是一份份 JSON。硬拆成关系表只会让读写两边都变复杂，
所以原样按 JSON 存进 `config` 表，键名与 EasyBot 的 dp 文件一一对应，迁移时直接搬。

时间一律存 **unix 秒**（INTEGER）。EasyBot 用的是 .NET DateTime 字符串，
迁移时用 `parse_dotnet_time` 转过来。
"""

import json
import math
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# ---- 由 main.init() 注入 ----
_DB_PATH: Optional[str] = None
_log = None

# 写操作串行化。SQLite 的 WAL 允许「一写多读」，但同一进程里两个线程同时写
# 会拿到 SQLITE_BUSY（除非开 busy_timeout 并容忍重试）。这里自己排队更干净：
# 写操作不重，排队几乎不影响吞吐，但彻底避免了「偶发 database is locked」。
_write_lock = threading.RLock()


def bind(data_dir: str, log=None) -> None:
    """由 main.init() 调用：定下库文件位置并建表。"""
    global _DB_PATH, _log
    _DB_PATH = os.path.join(data_dir, "mc_core.db")
    _log = log
    init_schema()


def db_path() -> str:
    return _DB_PATH or ""


# ======================================================================
# 连接与建表
# ======================================================================

@contextmanager
def connect():
    """开一个短连接。行按 sqlite3.Row 返回（可以按列名取值）。"""
    if not _DB_PATH:
        raise RuntimeError("mc_console 数据层未初始化：先调用 db.bind()")
    conn = sqlite3.connect(_DB_PATH, timeout=15.0)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def _exec_write(fn):
    """在写锁里跑一段「拿连接 → 做事 → 提交」的逻辑。"""
    with _write_lock:
        with connect() as conn:
            result = fn(conn)
            conn.commit()
            return result


def _exec_read(fn):
    """读操作不用排队：WAL 模式下读写不互相阻塞。"""
    with connect() as conn:
        return fn(conn)


SCHEMA = """
-- 玩家。Uuid 允许为空（EasyBot 那边也有没上报 UUID 的老数据）。
CREATE TABLE IF NOT EXISTS player (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    name              TEXT    NOT NULL,
    uuid              TEXT    DEFAULT '',
    ip                TEXT    DEFAULT '',
    ip_string         TEXT    DEFAULT '',
    social_account_id INTEGER,
    created_at        INTEGER NOT NULL DEFAULT 0,
    last_updated_at   INTEGER NOT NULL DEFAULT 0
);
-- 玩家的身份是 uuid，不是游戏名 —— 名字会变、也会撞车（真实数据里就有三对
-- 同名但不同 uuid 的玩家），按名字做唯一索引会把他们合并掉。uuid 为空的历史
-- 数据才退回按名字识别，所以两个索引都建、都带条件。
CREATE INDEX IF NOT EXISTS idx_player_name ON player(name);
CREATE UNIQUE INDEX IF NOT EXISTS idx_player_uuid_unique
    ON player(uuid) WHERE uuid <> '';
CREATE INDEX IF NOT EXISTS idx_player_social ON player(social_account_id);

-- 社交账号（QQ 号）。platform 目前恒为 qq，留字段是为了以后接别的平台。
CREATE TABLE IF NOT EXISTS social_account (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    platform        TEXT    NOT NULL DEFAULT 'qq',
    uuid            TEXT    NOT NULL,
    name            TEXT    DEFAULT '',
    avatar_url      TEXT    DEFAULT '',
    created_at      INTEGER NOT NULL DEFAULT 0,
    last_updated_at INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_social_platform_uuid
    ON social_account(platform, uuid);

-- 玩家归属的 MC 服务器。server_id 是面板服务器清单（见 store.py，落在 store_doc 表）
-- 里的 id，不再是自增整数 —— 两套服务器 id 只会让人对不上。
CREATE TABLE IF NOT EXISTS player_server (
    player_id INTEGER NOT NULL,
    server_id TEXT    NOT NULL,
    PRIMARY KEY (player_id, server_id)
);
CREATE INDEX IF NOT EXISTS idx_player_server_server ON player_server(server_id);

-- QQ 群。enabled = 机器人是否在这个群工作；welcome 是入群欢迎语。
CREATE TABLE IF NOT EXISTS group_info (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    platform         TEXT    NOT NULL DEFAULT 'qq',
    group_id         TEXT    NOT NULL,
    name             TEXT    DEFAULT '',
    avatar           TEXT    DEFAULT '',
    enabled          INTEGER NOT NULL DEFAULT 0,
    member_count     INTEGER NOT NULL DEFAULT 0,
    max_member_count INTEGER NOT NULL DEFAULT 0,
    welcome          TEXT    DEFAULT '',
    updated_at       INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_group_platform_id
    ON group_info(platform, group_id);

-- 玩家历史记录。type: 0=进服 1=其它 2=聊天 4=死亡 5=成就（沿用 EasyBot 的取值）。
CREATE TABLE IF NOT EXISTS player_record (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    player_name TEXT    NOT NULL,
    server_id   TEXT    DEFAULT '',
    type        INTEGER NOT NULL DEFAULT 0,
    data        TEXT    DEFAULT '',
    time        INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_record_player ON player_record(player_name, time DESC);
CREATE INDEX IF NOT EXISTS idx_record_type_time ON player_record(type, time DESC);

-- 服务器实时状态快照（在线玩家等），按服务器只留最近若干条。
CREATE TABLE IF NOT EXISTS server_state (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    server_id  TEXT    NOT NULL,
    players    TEXT    DEFAULT '[]',
    time       INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_state_server_time ON server_state(server_id, time DESC);

-- 服务器硬件/运行环境档案（WS 握手与心跳里上报）。
CREATE TABLE IF NOT EXISTS server_profile (
    server_id      TEXT PRIMARY KEY,
    os_name        TEXT DEFAULT '',
    jvm            TEXT DEFAULT '',
    java_version   TEXT DEFAULT '',
    user_name      TEXT DEFAULT '',
    plugin_version TEXT DEFAULT '',
    max_memory     INTEGER DEFAULT 0,
    memory_used    INTEGER DEFAULT 0,
    memory_free    INTEGER DEFAULT 0,
    memory_total   INTEGER DEFAULT 0,
    cpu_name       TEXT DEFAULT '',
    cpu_count      INTEGER DEFAULT 0,
    cpu_use        REAL    DEFAULT 0,
    time           INTEGER DEFAULT 0
);

-- 绑定验证码。一码一行，用过或过期由清理任务删掉。
-- social_uuid 是「这张码是哪个 QQ 申请的」，只有 QQ 主动绑定模式会填：
-- 那种模式下码由群里发起、在游戏内提交，提交时要靠它知道该绑给谁。
CREATE TABLE IF NOT EXISTS bind_code (
    code        TEXT PRIMARY KEY,
    player_name TEXT NOT NULL,
    player_uuid TEXT DEFAULT '',
    server_id   TEXT DEFAULT '',
    social_uuid TEXT DEFAULT '',
    created_at  INTEGER NOT NULL DEFAULT 0,
    expire_at   INTEGER NOT NULL DEFAULT 0,
    used_at     INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_code_expire ON bind_code(expire_at);
CREATE INDEX IF NOT EXISTS idx_code_player ON bind_code(player_uuid, created_at DESC);

-- 远程命令控制台：进（发的命令）与出（执行结果）都记，按服务器分。
CREATE TABLE IF NOT EXISTS server_console (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    server_id TEXT NOT NULL,
    kind      TEXT NOT NULL DEFAULT 'in',   -- in=下发 out=回显
    operator  TEXT DEFAULT '',
    content   TEXT DEFAULT '',
    time      INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_console_server_time ON server_console(server_id, time DESC);

-- 配置项（值是一份 JSON）。键名与 EasyBot 的 dp 文件名一一对应：
--   bind_config / bind_query / commands / sync / quit_options /
--   rename_options / app_options / template_settings / template_keywords /
--   renderer / bridge
CREATE TABLE IF NOT EXISTS config (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL DEFAULT '{}',
    updated_at INTEGER NOT NULL DEFAULT 0
);

-- 一次登录一行。end_ts=0 表示还在线（面板重启/服务器崩溃后由 close_stale 收尾）。
-- 3.12.6 从 mc_stats.db 搬过来：会话是「玩家」的数据，玩家管理页要用，
-- 放在业务库里才不用跨库关联。
CREATE TABLE IF NOT EXISTS player_session (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    server_id     TEXT    NOT NULL,
    player_uuid   TEXT    NOT NULL DEFAULT '',
    player_name   TEXT    NOT NULL DEFAULT '',
    start_ts      INTEGER NOT NULL,
    end_ts        INTEGER NOT NULL DEFAULT 0,
    playtime      INTEGER NOT NULL DEFAULT 0,
    afk           INTEGER NOT NULL DEFAULT 0,
    join_address  TEXT    NOT NULL DEFAULT '',
    world         TEXT    NOT NULL DEFAULT '',
    ping_min      REAL,
    ping_avg      REAL,
    ping_max      REAL,
    first_session INTEGER NOT NULL DEFAULT 0,
    created_at    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_session_player ON player_session(player_uuid, start_ts);
CREATE INDEX IF NOT EXISTS idx_session_server_start ON player_session(server_id, start_ts);
CREATE INDEX IF NOT EXISTS idx_session_open ON player_session(server_id, end_ts);
CREATE INDEX IF NOT EXISTS idx_session_name ON player_session(player_name);

-- 玩家最新地理位置。只存解析结果，不存 IP —— IP 在业务库的 player 表里。
CREATE TABLE IF NOT EXISTS player_geo (
    player_uuid TEXT PRIMARY KEY,
    country     TEXT DEFAULT '',
    province    TEXT DEFAULT '',
    city        TEXT DEFAULT '',
    isp         TEXT DEFAULT '',
    code        TEXT DEFAULT '',
    last_used   INTEGER NOT NULL DEFAULT 0
);

-- 元信息：迁移进度、最后检查时间这类零散状态。
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

-- 面板自己用的两份清单（键名：servers / tickets），值是整份 JSON。
-- 和 config 表一个道理：形态是嵌套结构（服务器条目里带 status、还可能带迁移
-- 过来的额外字段），而且每次都是整份读、整份写，拆成关系表两头都更麻烦。
-- 2.4.0 之前这是 data/ 下的 servers.json 和 tickets.json 两个文件，并进来是因为
-- 「一份数据库备份」要能覆盖全部（服务器密钥是最不能丢的东西），
-- 且 data 目录只剩一个文件、搬机器不用记着别漏。
CREATE TABLE IF NOT EXISTS store_doc (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL DEFAULT '{}',
    updated_at INTEGER NOT NULL DEFAULT 0
);
"""


def init_schema() -> None:
    """建表。幂等，每次加载插件都会跑一遍（几十毫秒）。"""
    def _run(conn):
        # 早期版本把 name 建成了唯一索引，会把同名玩家合并掉。名字改不了索引，
        # 只能先删掉重建 —— 旧的 idx_player_name 是 UNIQUE 的，不删的话下面的
        # CREATE INDEX IF NOT EXISTS 会被跳过，约束一直留着。
        conn.execute("DROP INDEX IF EXISTS idx_player_name")
        conn.executescript(SCHEMA)
        _add_missing_columns(conn)
        # WAL：读写不互相阻塞。只在建表时设一次，之后是持久属性。
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")

    _exec_write(_run)
    if _log:
        _log.info(f"mc_console 数据库就绪: {_DB_PATH}")


#: 后加的列。`CREATE TABLE IF NOT EXISTS` 对**已存在**的表什么都不做，
#: 所以新列要单独补 —— SQLite 没有 ADD COLUMN IF NOT EXISTS，只能自己查一遍。
#: 插件每次加载都会跑，老库（装的早）和新库（一次建全）都能到同一个形状。
_ADDED_COLUMNS = [
    # (表, 列名, 列定义) —— bind_code.social_uuid 是 QQ 主动绑定模式用的
    ("bind_code", "social_uuid", "social_uuid TEXT DEFAULT ''"),
    # group_info.welcome_enabled 是「这个群要不要发入群欢迎语」的开关，
    # 老库补列时默认 1（开），与新库 CREATE TABLE 的默认值保持一致。
    ("group_info", "welcome_enabled", "welcome_enabled INTEGER NOT NULL DEFAULT 1"),
    # 服务器数据用的玩家概况。统计库（mc_stats.db）存时间序列，这几列是跨服
    # 汇总的「一辈子」数字：玩家管理页和玩家列表都要用，放业务库省一次跨库查询。
    ("player", "first_played", "first_played INTEGER NOT NULL DEFAULT 0"),
    ("player", "last_seen", "last_seen INTEGER NOT NULL DEFAULT 0"),
    ("player", "playtime_total", "playtime_total INTEGER NOT NULL DEFAULT 0"),
    ("player", "session_count", "session_count INTEGER NOT NULL DEFAULT 0"),
    ("player", "afk_total", "afk_total INTEGER NOT NULL DEFAULT 0"),
    # 会话页「玩得最多的世界」用；桥 3.0.1 起进服帧才带 world，老数据是空串
    ("player_session", "world", "world TEXT NOT NULL DEFAULT ''"),
]


def _add_missing_columns(conn) -> None:
    for table, column, ddl in _ADDED_COLUMNS:
        try:
            have = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        except sqlite3.Error:
            continue                      # 表还没建出来（理论上不会）
        if column not in have:
            try:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")
            except sqlite3.Error:
                # 老版本 SQLite 或并发加载时可能已经在补了，不阻断启动
                pass


# ======================================================================
# 小工具
# ======================================================================

def now() -> int:
    return int(time.time())


def parse_dotnet_time(value, default: int = 0) -> int:
    """.NET / EF Core 写进 SQLite 的 DateTime → unix 秒。

    形如 `2024-08-06 14:41:44.1234567`（无时区，按 UTC 存的是 EF 的默认行为，
    但这里的库里混着本地时间，所以只做到「尽量解析」，解析不了就返回 default ——
    迁移时一个字段解析失败不该让整行丢掉。
    """
    if value in (None, ""):
        return default
    if isinstance(value, (int, float)):
        # 已经是 epoch 秒/毫秒
        return int(value / 1000) if value > 1e11 else int(value)
    text = str(value).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S"):
        try:
            return int(datetime.strptime(text[:26], fmt).replace(
                tzinfo=timezone.utc).timestamp())
        except ValueError:
            continue
    return default


# ======================================================================
# 配置 KV
# ======================================================================

def get_config(key: str, default: Any = None) -> Any:
    """读一份配置。库里没有就返回 default（不写回 —— 读取不该有副作用）。"""
    with connect() as conn:
        row = conn.execute("SELECT value FROM config WHERE key=?", (key,)).fetchone()
    if row is None:
        return default
    try:
        return json.loads(row["value"])
    except (TypeError, ValueError):
        if _log:
            _log.warning(f"配置 {key} 内容不是合法 JSON，按默认值处理")
        return default


def set_config(key: str, value: Any) -> bool:
    payload = json.dumps(value, ensure_ascii=False, indent=2)

    def _run(conn):
        conn.execute(
            "INSERT INTO config(key, value, updated_at) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, "
            "updated_at=excluded.updated_at",
            (key, payload, now()))

    try:
        _exec_write(_run)
        return True
    except Exception as e:
        if _log:
            _log.error(f"保存配置 {key} 失败: {type(e).__name__}: {e}")
        return False


def get_meta(key: str, default: str = "") -> str:
    with connect() as conn:
        row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_meta(key: str, value: str) -> None:
    def _run(conn):
        conn.execute(
            "INSERT INTO meta(key, value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
    _exec_write(_run)


# ======================================================================
# store_doc：服务器清单与工单（见 store.py）
# ======================================================================

def get_doc(key: str, default: Any = None) -> Any:
    """读一份文档。库里没有就返回 default（读取不写回、没有副作用）。"""
    with connect() as conn:
        row = conn.execute("SELECT value FROM store_doc WHERE key=?", (key,)).fetchone()
    if row is None:
        return default
    try:
        return json.loads(row["value"])
    except (TypeError, ValueError):
        if _log:
            _log.warning(f"store_doc.{key} 内容不是合法 JSON，按默认值处理")
        return default


def set_doc(key: str, value: Any) -> None:
    payload = json.dumps(value, ensure_ascii=False, indent=2)

    def _run(conn):
        conn.execute(
            "INSERT INTO store_doc(key, value, updated_at) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, "
            "updated_at=excluded.updated_at",
            (key, payload, int(time.time())))

    _exec_write(_run)


# ======================================================================
# 社交账号
# ======================================================================

def social_avatar_url(platform: str, uuid: str) -> str:
    """社交账号头像地址。OneBot 的 get_stranger_info 不回头像，QQ 的是按号拼的。"""
    platform = str(platform or "").strip().lower()
    uid = str(uuid or "").strip()
    if platform == "qq" and uid:
        return f"https://q1.qlogo.cn/g?b=qq&nk={uid}&s=100"
    return ""


def _social_row(row) -> dict:
    return {
        "id": row["id"],
        "platform": row["platform"],
        "uuid": row["uuid"],
        "name": row["name"] or "",
        "avatar_url": row["avatar_url"] or "",
        "created_at": row["created_at"],
        "last_updated_at": row["last_updated_at"],
        "player_count": row["player_count"] if "player_count" in row.keys() else None,
    }


def list_social_accounts(keyword: str = "", limit: int = 100, offset: int = 0):
    """社交账号分页。keyword 同时匹配 QQ 号与昵称。

    返回 (items, total)。带上 player_count 是为了列表页能直接显示「绑了几个玩家」，
    省掉每行一次查询。
    """
    like = f"%{keyword.strip()}%"
    where = ""
    args: List[Any] = []
    if keyword.strip():
        where = "WHERE (s.uuid LIKE ? OR s.name LIKE ?)"
        args = [like, like]

    with connect() as conn:
        total = conn.execute(
            f"SELECT COUNT(*) AS c FROM social_account s {where}", args).fetchone()["c"]
        rows = conn.execute(
            f"""SELECT s.*, (SELECT COUNT(*) FROM player p
                             WHERE p.social_account_id = s.id) AS player_count
                FROM social_account s {where}
                ORDER BY s.last_updated_at DESC, s.id DESC
                LIMIT ? OFFSET ?""", args + [limit, offset]).fetchall()
    return [_social_row(r) for r in rows], int(total)


def get_social_account(sid: int) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM social_account WHERE id=?", (sid,)).fetchone()
    return _social_row(row) if row else None


def list_social_for_refresh(after_id: int = 0, limit: int = 20):
    """批量刷新 QQ 资料用：按 id 升序取一批 (id, uuid)，并返回还剩多少条。

    返回 (items, remaining)；remaining 是 id > after_id 的总条数（含本批）。
    前端每处理完一批就把 after_id 设成本批最后一个 id，直到 remaining 为 0。
    """
    aid = int(after_id or 0)
    lim = max(1, min(100, int(limit or 20)))
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, uuid FROM social_account WHERE id > ? ORDER BY id LIMIT ?",
            (aid, lim)).fetchall()
        remaining = conn.execute(
            "SELECT COUNT(*) AS c FROM social_account WHERE id > ?", (aid,)).fetchone()["c"]
    items = [{"id": int(r["id"]), "uuid": str(r["uuid"])} for r in rows]
    return items, int(remaining)


def find_social_account(platform: str, uuid: str) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM social_account WHERE platform=? AND uuid=?",
            (platform, str(uuid))).fetchone()
    return _social_row(row) if row else None


def upsert_social_account(platform: str, uuid: str, name: str = "",
                          avatar_url: str = "") -> Optional[dict]:
    """按 (platform, uuid) 插入或更新。返回那一行。"""
    ts = now()

    def _run(conn):
        conn.execute(
            """INSERT INTO social_account(platform, uuid, name, avatar_url,
                                          created_at, last_updated_at)
               VALUES(?,?,?,?,?,?)
               ON CONFLICT(platform, uuid) DO UPDATE SET
                   name = CASE WHEN excluded.name <> '' THEN excluded.name ELSE name END,
                   avatar_url = CASE WHEN excluded.avatar_url <> ''
                                     THEN excluded.avatar_url ELSE avatar_url END,
                   last_updated_at = excluded.last_updated_at""",
            (platform, str(uuid), name or "", avatar_url or "", ts, ts))
        return conn.execute(
            "SELECT * FROM social_account WHERE platform=? AND uuid=?",
            (platform, str(uuid))).fetchone()

    row = _exec_write(_run)
    return _social_row(row) if row else None


def update_social_account(sid: int, **fields) -> bool:
    allowed = ("name", "avatar_url")
    patch = {k: v for k, v in fields.items() if k in allowed}
    if not patch:
        return False
    patch["last_updated_at"] = now()
    sets = ", ".join(f"{k}=?" for k in patch)

    def _run(conn):
        cur = conn.execute(f"UPDATE social_account SET {sets} WHERE id=?",
                           list(patch.values()) + [sid])
        return cur.rowcount > 0
    return bool(_exec_write(_run))


def delete_social_account(sid: int) -> bool:
    """删账号。**同时解绑它名下的玩家** —— 外键在 SQLite 里默认不强制，
    留着 social_account_id 指向一个不存在的行，会让玩家列表显示出诡异的状态。"""
    def _run(conn):
        conn.execute("UPDATE player SET social_account_id=NULL, last_updated_at=? "
                     "WHERE social_account_id=?", (now(), sid))
        cur = conn.execute("DELETE FROM social_account WHERE id=?", (sid,))
        return cur.rowcount > 0
    return bool(_exec_write(_run))


def unbind_social(sid: int) -> int:
    """只解绑、不删账号。返回被解绑的玩家数。

    和 delete_social_account 的区别：这个账号（QQ 号）还在，玩家下次自己重新绑定
    时不用重新录入身份。管理员想「清掉这个人的绑定但留着记录」时用这个。
    """
    def _run(conn):
        cur = conn.execute("UPDATE player SET social_account_id=NULL, last_updated_at=? "
                           "WHERE social_account_id=?", (now(), sid))
        return cur.rowcount
    return int(_exec_write(_run) or 0)


# ======================================================================
# 玩家
# ======================================================================

def _player_row(row) -> dict:
    keys = row.keys()
    return {
        "id": row["id"],
        "name": row["name"],
        "uuid": row["uuid"] or "",
        "ip": row["ip"] or "",
        "ip_string": row["ip_string"] or "",
        "social_account_id": row["social_account_id"],
        "created_at": row["created_at"],
        "last_updated_at": row["last_updated_at"],
        "social_uuid": (row["social_uuid"] or "") if "social_uuid" in keys else "",
        "social_name": (row["social_name"] or "") if "social_name" in keys else "",
        "server_count": row["server_count"] if "server_count" in keys else None,
        "first_played": int(row["first_played"] or 0) if "first_played" in keys else 0,
        "last_seen": int(row["last_seen"] or 0) if "last_seen" in keys else 0,
        "playtime_total": int(row["playtime_total"] or 0) if "playtime_total" in keys else 0,
        "session_count": int(row["session_count"] or 0) if "session_count" in keys else 0,
        "afk_total": int(row["afk_total"] or 0) if "afk_total" in keys else 0,
    }


_PLAYER_SELECT = """
    SELECT p.*, s.uuid AS social_uuid, s.name AS social_name,
           (SELECT COUNT(*) FROM player_server ps WHERE ps.player_id = p.id) AS server_count
    FROM player p
    LEFT JOIN social_account s ON s.id = p.social_account_id
"""


def list_players(keyword: str = "", limit: int = 50, offset: int = 0,
                 only_bound: Optional[bool] = None, server_id: str = ""):
    """玩家分页。keyword 匹配游戏名 / UUID / 绑定的 QQ 号。

    only_bound: True 只看已绑定，False 只看未绑定，None 不筛。
    server_id: 只看归属这台服务器的玩家。
    """
    clauses, args = [], []
    kw = keyword.strip()
    if kw:
        like = f"%{kw}%"
        clauses.append("(p.name LIKE ? OR p.uuid LIKE ? OR s.uuid LIKE ? OR s.name LIKE ?)")
        args += [like, like, like, like]
    if only_bound is True:
        clauses.append("p.social_account_id IS NOT NULL")
    elif only_bound is False:
        clauses.append("p.social_account_id IS NULL")
    if server_id:
        clauses.append("EXISTS (SELECT 1 FROM player_server ps "
                       "WHERE ps.player_id = p.id AND ps.server_id = ?)")
        args.append(server_id)

    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    with connect() as conn:
        total = conn.execute(
            f"""SELECT COUNT(*) AS c FROM player p
                LEFT JOIN social_account s ON s.id = p.social_account_id
                {where}""", args).fetchone()["c"]
        rows = conn.execute(
            f"{_PLAYER_SELECT} {where} ORDER BY p.last_updated_at DESC, p.id DESC "
            f"LIMIT ? OFFSET ?", args + [limit, offset]).fetchall()
    return [_player_row(r) for r in rows], int(total)


def get_player(pid: int) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute(f"{_PLAYER_SELECT} WHERE p.id=?", (pid,)).fetchone()
    return _player_row(row) if row else None


def find_player_by_name(name: str) -> Optional[dict]:
    """按游戏名找玩家。**可能重名**，返回最近更新过的那一个。

    需要确定性时请用 find_player_by_uuid；这里保留是为了「玩家在群里报自己的
    游戏名」这类只能按名字查的入口 —— 拿不到 uuid，只能取最活跃的候选。
    """
    if not name:
        return None
    with connect() as conn:
        row = conn.execute(
            f"{_PLAYER_SELECT} WHERE p.name=? ORDER BY p.last_updated_at DESC, p.id DESC "
            f"LIMIT 1", (name,)).fetchone()
    return _player_row(row) if row else None


def find_players_by_name(name: str) -> List[dict]:
    """同名玩家可能有多个（真实数据里就有）。管理页要展示全部。"""
    if not name:
        return []
    with connect() as conn:
        rows = conn.execute(f"{_PLAYER_SELECT} WHERE p.name=?", (name,)).fetchall()
    return [_player_row(r) for r in rows]


def find_players_by_name_ci(name: str) -> List[dict]:
    """按游戏名找玩家，**忽略大小写**（群里手打名字经常漏掉大写）。

    返回全部命中（最近更新的在前），由调用方决定「唯一命中才采用」。
    在 SQL 里用 lower() 比，不再把几百行拉进 Python 逐个比对。
    """
    if not name:
        return []
    with connect() as conn:
        rows = conn.execute(
            f"{_PLAYER_SELECT} WHERE lower(p.name)=lower(?) "
            f"ORDER BY p.last_updated_at DESC, p.id DESC", (name,)).fetchall()
    return [_player_row(r) for r in rows]


def find_player_by_uuid(uuid: str) -> Optional[dict]:
    """按 MC uuid 找玩家。uuid 是玩家的稳定身份，优先用它。"""
    if not uuid:
        return None
    with connect() as conn:
        row = conn.execute(f"{_PLAYER_SELECT} WHERE p.uuid=?", (str(uuid).strip(),)).fetchone()
    return _player_row(row) if row else None


def find_players_of_social(platform: str, uuid: str) -> List[dict]:
    """某个 QQ 号绑定的全部玩家。绑定查询、解绑都要用。"""
    with connect() as conn:
        rows = conn.execute(
            f"""{_PLAYER_SELECT}
                JOIN social_account s2 ON s2.id = p.social_account_id
                WHERE s2.platform=? AND s2.uuid=?""", (platform, str(uuid))).fetchall()
    return [_player_row(r) for r in rows]


def upsert_player(name: str, uuid: str = "", ip: str = "", ip_string: str = "",
                  created_at: Optional[int] = None,
                  social_account_id: Optional[int] = None,
                  last_updated_at: Optional[int] = None) -> Optional[dict]:
    """按 uuid 插入或更新玩家；uuid 为空时退回按游戏名。

    MC 侧的稳定身份是 uuid：玩家可以改名，不同玩家也可以重名。所以有 uuid 就
    认 uuid（顺带把名字刷新成最新的），没有才拿名字当身份 —— 迁移过来的老数据
    里有 uuid 为空的，只能这样兜底。

    last_updated_at: 「最后一次见到这个玩家」的时间。**迁移时要传**，否则 1390 个
    历史玩家的「最近活跃」全变成导入那一刻，页面上按活跃排序就彻底失去意义。
    运行时的进出服上报不传，走默认的 now()。
    """
    if not name:
        return None
    ts = last_updated_at if last_updated_at else now()
    created = created_at if created_at else ts
    uuid = (uuid or "").strip()
    name = name.strip()

    def _run(conn):
        where = "uuid=?" if uuid else "name=?"
        key = uuid if uuid else name
        row = conn.execute(f"SELECT id FROM player WHERE {where}", (key,)).fetchone()
        if row:
            sets = ["name=?", "uuid=?", "ip=?", "ip_string=?", "last_updated_at=?"]
            args = [name, uuid, ip or "", ip_string or "", ts]
            # 只有明确传了 social_account_id 才动绑定关系：运行时的进出服上报不传，
            # 免得把玩家已经绑好的 QQ 号覆盖成 NULL。迁移脚本会传，重复跑也正确。
            if social_account_id is not None:
                sets.append("social_account_id=?")
                args.append(social_account_id)
            args.append(row["id"])
            conn.execute(f"UPDATE player SET {', '.join(sets)} WHERE id=?", args)
            pid = row["id"]
        else:
            cur = conn.execute(
                """INSERT INTO player(name, uuid, ip, ip_string, social_account_id,
                                      created_at, last_updated_at)
                   VALUES(?,?,?,?,?,?,?)""",
                (name, uuid, ip or "", ip_string or "", social_account_id, created, ts))
            pid = cur.lastrowid
        return conn.execute(f"{_PLAYER_SELECT} WHERE p.id=?", (pid,)).fetchone()

    row = _exec_write(_run)
    return _player_row(row) if row else None


def update_player(pid: int, **fields) -> bool:
    """改玩家。改名时要连带改历史记录与归属表里的旧名字/旧 id 引用。"""
    allowed = ("name", "uuid", "ip", "ip_string", "social_account_id")
    patch = {k: v for k, v in fields.items() if k in allowed}
    if not patch:
        return False
    patch["last_updated_at"] = now()
    sets = ", ".join(f"{k}=?" for k in patch)

    def _run(conn):
        cur = conn.execute(f"UPDATE player SET {sets} WHERE id=?",
                           list(patch.values()) + [pid])
        return cur.rowcount > 0
    return bool(_exec_write(_run))


def delete_player(pid: int) -> bool:
    """删玩家：连带清掉归属关系。历史记录**保留** —— 它按游戏名索引，
    名字可能被别人重新使用，删掉历史会连带毁掉新玩家的记录。"""
    def _run(conn):
        conn.execute("DELETE FROM player_server WHERE player_id=?", (pid,))
        cur = conn.execute("DELETE FROM player WHERE id=?", (pid,))
        return cur.rowcount > 0
    return bool(_exec_write(_run))


def bind_player_social(pid: int, social_id: int, max_bind: int = 0) -> tuple:
    """把玩家绑到一个 QQ 号。返回 (ok, message)。

    `max_bind` > 0 时限制「一个 QQ 号最多绑几个玩家」，超了拒绝 ——
    这是「绑定设置 → 最大绑定数」的落地点，放在数据层做是为了让所有入口
    （游戏内验证码、QQ 命令、面板手动绑）共用同一道限制。
    """
    def _run(conn):
        if max_bind and max_bind > 0:
            cnt = conn.execute("SELECT COUNT(*) AS c FROM player WHERE social_account_id=?",
                               (social_id,)).fetchone()["c"]
            already = conn.execute("SELECT social_account_id FROM player WHERE id=?",
                                   (pid,)).fetchone()
            if already and already["social_account_id"] == social_id:
                return True, "已经绑定了"
            if cnt >= max_bind:
                return False, f"该账号已绑定 {cnt} 个玩家，达到上限 {max_bind}"
        conn.execute("UPDATE player SET social_account_id=?, last_updated_at=? WHERE id=?",
                     (social_id, now(), pid))
        return True, "绑定成功"

    return _exec_write(_run)


def unbind_player(pid: int) -> bool:
    def _run(conn):
        cur = conn.execute(
            "UPDATE player SET social_account_id=NULL, last_updated_at=? WHERE id=?",
            (now(), pid))
        return cur.rowcount > 0
    return bool(_exec_write(_run))


# ---- 玩家 ↔ 服务器 ----

def list_player_servers(pid: int) -> List[str]:
    with connect() as conn:
        rows = conn.execute("SELECT server_id FROM player_server WHERE player_id=?",
                            (pid,)).fetchall()
    return [r["server_id"] for r in rows]


def add_player_server(pid: int, server_id: str) -> bool:
    if not server_id:
        return False

    def _run(conn):
        conn.execute("INSERT OR IGNORE INTO player_server(player_id, server_id) VALUES(?,?)",
                     (pid, server_id))
        return True
    return bool(_exec_write(_run))


def remove_player_server(pid: int, server_id: str) -> bool:
    """删掉一条归属关系。不存在返回 False。"""
    if not server_id:
        return False

    def _run(conn):
        cur = conn.execute(
            "DELETE FROM player_server WHERE player_id=? AND server_id=?",
            (int(pid), str(server_id)))
        return cur.rowcount > 0
    return bool(_exec_write(_run))


def set_player_servers(pid: int, server_ids: Iterable[str]) -> None:
    wanted = {str(s) for s in server_ids if s}

    def _run(conn):
        current = {r["server_id"] for r in conn.execute(
            "SELECT server_id FROM player_server WHERE player_id=?", (pid,)).fetchall()}
        for sid in wanted - current:
            conn.execute("INSERT OR IGNORE INTO player_server(player_id, server_id) "
                         "VALUES(?,?)", (pid, sid))
        for sid in current - wanted:
            conn.execute("DELETE FROM player_server WHERE player_id=? AND server_id=?",
                         (pid, sid))
    _exec_write(_run)


# ======================================================================
# 群组
# ======================================================================

def _group_row(row) -> dict:
    return {
        "id": row["id"],
        "platform": row["platform"],
        "group_id": row["group_id"],
        "name": row["name"] or "",
        "avatar": row["avatar"] or "",
        "enabled": bool(row["enabled"]),
        "member_count": row["member_count"],
        "max_member_count": row["max_member_count"],
        "welcome": row["welcome"] or "",
        "welcome_enabled": bool(row["welcome_enabled"])
                           if row["welcome_enabled"] is not None else True,
        "updated_at": row["updated_at"],
    }


def list_groups(keyword: str = "") -> List[dict]:
    kw = keyword.strip()
    where, args = "", []
    if kw:
        where = "WHERE (group_id LIKE ? OR name LIKE ?)"
        args = [f"%{kw}%", f"%{kw}%"]
    with connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM group_info {where} ORDER BY member_count DESC, id ASC",
            args).fetchall()
    return [_group_row(r) for r in rows]


def get_group(group_id, platform: str = "qq") -> Optional[dict]:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM group_info WHERE platform=? AND group_id=?",
            (platform, str(group_id))).fetchone()
    return _group_row(row) if row else None


def upsert_group(group_id, name: str = "", avatar: str = "",
                 member_count: int = 0, max_member_count: int = 0,
                 enabled: Optional[bool] = None, welcome: Optional[str] = None,
                 welcome_enabled: Optional[bool] = None,
                 platform: str = "qq") -> Optional[dict]:
    """同步一个群。新增的群默认 **enabled=0**：启用绑定是管理员对每个群的明确
    决定（和欢迎语 / 退群事件一样），不该因为「机器人碰巧在群里」就自动打开 ——
    之前默认 1，用户以为欢迎语把绑定带开了，其实是同步那天就开着。
    已存在的群只更新名称/人数/头像，不动 enabled 与 welcome ——
    同样是管理员的决定，不能被一次列表刷新覆盖掉。"""
    str_gid = str(group_id)
    ts = now()

    def _run(conn):
        exists = conn.execute(
            "SELECT id FROM group_info WHERE platform=? AND group_id=?",
            (platform, str_gid)).fetchone()
        if exists:
            conn.execute(
                """UPDATE group_info SET
                       name = CASE WHEN ? <> '' THEN ? ELSE name END,
                       avatar = CASE WHEN ? <> '' THEN ? ELSE avatar END,
                       member_count = ?, max_member_count = ?, updated_at = ?
                   WHERE id = ?""",
                (name or "", name or "", avatar or "", avatar or "",
                 int(member_count or 0), int(max_member_count or 0), ts, exists["id"]))
        else:
            conn.execute(
                """INSERT INTO group_info(platform, group_id, name, avatar, enabled,
                                          member_count, max_member_count, welcome, updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (platform, str_gid, name or "", avatar or "", 0,
                 int(member_count or 0), int(max_member_count or 0), "", ts))
        row = conn.execute("SELECT * FROM group_info WHERE platform=? AND group_id=?",
                           (platform, str_gid)).fetchone()
        if row is not None and (enabled is not None or welcome is not None
                                or welcome_enabled is not None):
            if enabled is not None:
                conn.execute("UPDATE group_info SET enabled=? WHERE id=?",
                             (1 if enabled else 0, row["id"]))
            if welcome is not None:
                conn.execute("UPDATE group_info SET welcome=? WHERE id=?",
                             (welcome, row["id"]))
            if welcome_enabled is not None:
                conn.execute("UPDATE group_info SET welcome_enabled=? WHERE id=?",
                             (1 if welcome_enabled else 0, row["id"]))
            row = conn.execute("SELECT * FROM group_info WHERE id=?", (row["id"],)).fetchone()
        return row

    row = _exec_write(_run)
    return _group_row(row) if row else None


def update_group(group_id, **fields) -> bool:
    """改群设置（enabled / welcome / welcome_enabled / name）。传群号或内部 id 都行。

    welcome_enabled 是「这个群要不要发入群欢迎语」的开关，布尔进来按 1/0 落库，
    待遇与 enabled 相同。

    **先按群号找，找不到再按内部 id 找。** 早先的写法是「是数字且长度小于 8
    就当内部 id」，于是 5 位的 QQ 群号（10001 这种）被当成内部 id，
    `UPDATE … WHERE id=10001` 一行都匹配不到，欢迎语改了半天等于没改；
    更糟的是表里真有一万行时它会改到**别的群**头上。群号是调用方手里有的东西，
    优先按它找才是对的。
    """
    allowed = ("enabled", "welcome", "welcome_enabled", "name")
    patch = {k: v for k, v in fields.items() if k in allowed}
    if not patch:
        return False
    if "enabled" in patch:
        patch["enabled"] = 1 if patch["enabled"] else 0
    if "welcome_enabled" in patch:
        patch["welcome_enabled"] = 1 if patch["welcome_enabled"] else 0
    patch["updated_at"] = now()
    sets = ", ".join(f"{k}=?" for k in patch)
    want = str(group_id)

    def _run(conn):
        row = conn.execute("SELECT id FROM group_info WHERE group_id=?",
                           (want,)).fetchone()
        if row is None and want.isdigit():
            row = conn.execute("SELECT id FROM group_info WHERE id=?",
                               (int(want),)).fetchone()
        if row is None:
            return False
        cur = conn.execute("UPDATE group_info SET %s WHERE id=?" % sets,
                           list(patch.values()) + [row["id"]])
        return cur.rowcount > 0
    return bool(_exec_write(_run))


# ======================================================================
# 玩家记录 / 服务器状态 / 档案 / 控制台
# ======================================================================

def add_record(player_name: str, server_id: str, type_: int, data: str,
               time_: Optional[int] = None) -> None:
    ts = int(time_ or now())

    def _run(conn):
        conn.execute(
            "INSERT INTO player_record(player_name, server_id, type, data, time) "
            "VALUES(?,?,?,?,?)", (player_name or "", server_id or "", int(type_),
                                  data or "", ts))
    _exec_write(_run)


def list_records(player_name: str = "", server_id: str = "", type_: Optional[int] = None,
                 limit: int = 50, offset: int = 0):
    clauses, args = [], []
    if player_name:
        clauses.append("player_name=?")
        args.append(player_name)
    if server_id:
        clauses.append("server_id=?")
        args.append(server_id)
    if type_ is not None:
        clauses.append("type=?")
        args.append(int(type_))
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    with connect() as conn:
        total = conn.execute(f"SELECT COUNT(*) AS c FROM player_record {where}",
                             args).fetchone()["c"]
        rows = conn.execute(
            f"SELECT * FROM player_record {where} ORDER BY time DESC, id DESC "
            f"LIMIT ? OFFSET ?", args + [limit, offset]).fetchall()
    return [dict(r) for r in rows], int(total)


def add_server_state(server_id: str, players: List[str], time_: Optional[int] = None,
                     keep: int = 200) -> None:
    """记一次在线玩家快照，并把这台服务器的旧快照裁到 keep 条。"""
    ts = int(time_ or now())
    payload = json.dumps(list(players or []), ensure_ascii=False)

    def _run(conn):
        conn.execute("INSERT INTO server_state(server_id, players, time) VALUES(?,?,?)",
                     (server_id, payload, ts))
        conn.execute(
            """DELETE FROM server_state WHERE server_id=? AND id NOT IN
               (SELECT id FROM server_state WHERE server_id=? ORDER BY id DESC LIMIT ?)""",
            (server_id, server_id, int(keep)))
    _exec_write(_run)


def online_summary(fresh_seconds: int = 180) -> dict:
    """当前在线的服务器数与玩家总数，给仪表盘「数据简报」用。

    「在线」跟桥的心跳超时同一条线：server_profile 的心跳档案在 fresh_seconds
    内更新过（桥默认 30 秒一跳、6 倍超时 = 180 秒，见 bridge.DEFAULT_INTERVAL）。
    玩家数取每台在线服务器最近一条 server_state 快照求和。
    """
    cutoff = now() - int(fresh_seconds)
    with connect() as conn:
        rows = conn.execute(
            """SELECT p.server_id AS server_id, s.players AS players
               FROM server_profile p
               LEFT JOIN server_state s
                 ON s.id = (SELECT id FROM server_state
                            WHERE server_id = p.server_id ORDER BY id DESC LIMIT 1)
               WHERE p.time > ?""",
            (cutoff,)).fetchall()
    players = 0
    for r in rows:
        try:
            players += len(json.loads(r["players"] or "[]"))
        except (TypeError, ValueError):
            pass
    return {"servers": len(rows), "players": players}


def save_server_profile(server_id: str, data: Dict[str, Any]) -> None:
    """存一次服务器环境档案（握手/心跳带的硬件与插件版本信息）。"""
    fields = {
        "os_name": str(data.get("os_name") or ""),
        "jvm": str(data.get("jvm") or ""),
        "java_version": str(data.get("java_version") or ""),
        "user_name": str(data.get("user_name") or ""),
        "plugin_version": str(data.get("plugin_version") or ""),
        "max_memory": int(data.get("max_memory") or 0),
        "memory_used": int(data.get("memory_used") or 0),
        "memory_free": int(data.get("memory_free") or 0),
        "memory_total": int(data.get("memory_total") or 0),
        "cpu_name": str(data.get("cpu_name") or ""),
        "cpu_count": int(data.get("cpu_count") or 0),
        "cpu_use": float(data.get("cpu_use") or 0),
        "time": now(),
    }
    cols = ", ".join(fields.keys())
    marks = ", ".join("?" for _ in fields)
    updates = ", ".join(f"{k}=excluded.{k}" for k in fields)

    def _run(conn):
        conn.execute(
            f"INSERT INTO server_profile(server_id, {cols}) VALUES(?, {marks}) "
            f"ON CONFLICT(server_id) DO UPDATE SET {updates}",
            [server_id] + list(fields.values()))
    _exec_write(_run)


def get_server_memory(server_id: str) -> Optional[dict]:
    """读某台服务器最近上报的内存占用（MB）。没上报过返回 None。

    仪表盘「MC 服务器状态」表的内存列要用；只取 UI 需要的三个字段，
    其余硬件档案（CPU/OS 等）只在远程命令页按需另读。
    """
    with connect() as conn:
        row = conn.execute(
            "SELECT max_memory, memory_used, memory_total "
            "FROM server_profile WHERE server_id=? ORDER BY time DESC LIMIT 1",
            (server_id,)).fetchone()
    if not row:
        return None
    return {"max_memory": row["max_memory"], "memory_used": row["memory_used"],
            "memory_total": row["memory_total"]}


def add_console(server_id: str, kind: str, content: str, operator: str = "",
                time_: Optional[int] = None) -> None:
    def _run(conn):
        conn.execute(
            "INSERT INTO server_console(server_id, kind, operator, content, time) "
            "VALUES(?,?,?,?,?)",
            (server_id, kind, operator or "", content or "", int(time_ or now())))
    _exec_write(_run)


def list_console(server_id: str = "", limit: int = 200,
                 after_id: int = 0) -> List[dict]:
    """读控制台记录，按 id 升序返回。

    `after_id` 给了就只取比它新的（增量追加用），否则取最近 limit 条。
    """
    where, args = [], []
    if server_id:
        where.append("server_id=?")
        args.append(server_id)
    if after_id:
        where.append("id>?")
        args.append(int(after_id))
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    with connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM server_console {clause} ORDER BY id DESC LIMIT ?",
            args + [int(limit)]).fetchall()
    return [dict(r) for r in reversed(rows)]


def clear_console(server_id: str = "") -> int:
    def _run(conn):
        if server_id:
            cur = conn.execute("DELETE FROM server_console WHERE server_id=?", (server_id,))
        else:
            cur = conn.execute("DELETE FROM server_console")
        return cur.rowcount
    return int(_exec_write(_run) or 0)


# ======================================================================
# 绑定验证码
# ======================================================================

def create_bind_code(code: str, player_name: str, player_uuid: str, server_id: str,
                     ttl_seconds: int, social_uuid: str = "") -> None:
    """建一张验证码。

    `social_uuid` 是「谁申请的这张码」（QQ 号），只在 QQ 主动绑定模式下填 ——
    那种模式码由群里发起、游戏内提交，提交时得知道绑给谁。游戏内验证码模式留空。
    """
    ts = now()

    def _run(conn):
        conn.execute(
            "INSERT OR REPLACE INTO bind_code(code, player_name, player_uuid, server_id, "
            "social_uuid, created_at, expire_at, used_at) VALUES(?,?,?,?,?,?,?,0)",
            (code, player_name, player_uuid or "", server_id or "",
             str(social_uuid or ""), ts, ts + max(30, int(ttl_seconds))))
    _exec_write(_run)


def get_bind_code(code: str) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM bind_code WHERE code=?", (str(code),)).fetchone()
    return dict(row) if row else None


def active_code_of_player(player_uuid: str, player_name: str = "") -> Optional[dict]:
    """这个玩家手上还有没有没用过的码（优先按 uuid 找）。"""
    with connect() as conn:
        if player_uuid:
            row = conn.execute(
                "SELECT * FROM bind_code WHERE player_uuid=? AND used_at=0 "
                "ORDER BY created_at DESC LIMIT 1", (str(player_uuid),)).fetchone()
        elif player_name:
            row = conn.execute(
                "SELECT * FROM bind_code WHERE player_name=? AND used_at=0 "
                "ORDER BY created_at DESC LIMIT 1", (str(player_name),)).fetchone()
        else:
            row = None
    return dict(row) if row else None


def latest_code_of_player(player_uuid: str, player_name: str, within: int) -> Optional[dict]:
    """最近发过的码（含过期/已用的），用于「别刷屏」的冷却判断。"""
    since = now() - max(1, int(within))
    with connect() as conn:
        if player_uuid:
            row = conn.execute(
                "SELECT * FROM bind_code WHERE player_uuid=? AND created_at>=? "
                "ORDER BY created_at DESC LIMIT 1", (str(player_uuid), since)).fetchone()
        elif player_name:
            row = conn.execute(
                "SELECT * FROM bind_code WHERE player_name=? AND created_at>=? "
                "ORDER BY created_at DESC LIMIT 1", (str(player_name), since)).fetchone()
        else:
            row = None
    return dict(row) if row else None


def consume_bind_code(code: str) -> Optional[dict]:
    """标记验证码已用。返回那一行，已被用过或不存在则返回 None。"""
    ts = now()

    def _run(conn):
        row = conn.execute("SELECT * FROM bind_code WHERE code=?", (str(code),)).fetchone()
        if row is None or row["used_at"]:
            return None
        conn.execute("UPDATE bind_code SET used_at=? WHERE code=?", (ts, str(code)))
        return dict(row)
    return _exec_write(_run)


def purge_bind_codes() -> int:
    """清掉过期或已用的验证码，返回清掉的条数。"""
    def _run(conn):
        cur = conn.execute("DELETE FROM bind_code WHERE expire_at < ? OR used_at > 0",
                           (now(),))
        return cur.rowcount
    return int(_exec_write(_run) or 0)


# ======================================================================
# 统计（仪表盘与 /api/mc/admin/about 用）
# ======================================================================

def stats() -> dict:
    with connect() as conn:
        one = lambda sql, args=(): conn.execute(sql, args).fetchone()["c"]  # noqa: E731
        return {
            "players": one("SELECT COUNT(*) AS c FROM player"),
            "players_bound": one("SELECT COUNT(*) AS c FROM player "
                                 "WHERE social_account_id IS NOT NULL"),
            "socials": one("SELECT COUNT(*) AS c FROM social_account"),
            "groups": one("SELECT COUNT(*) AS c FROM group_info"),
            "groups_enabled": one("SELECT COUNT(*) AS c FROM group_info WHERE enabled=1"),
            "records": one("SELECT COUNT(*) AS c FROM player_record"),
            "codes": one("SELECT COUNT(*) AS c FROM bind_code WHERE expire_at > ? AND used_at=0",
                         (now(),)),
            "db_size": os.path.getsize(_DB_PATH) if _DB_PATH and os.path.exists(_DB_PATH) else 0,
            "db_path": _DB_PATH or "",
        }


# ======================================================================
# 服务器数据：玩家概况（跨服汇总）
# ======================================================================

def touch_player_activity(name: str, uuid: str = "", ip: str = "",
                          first_played: int = 0, ts: Optional[int] = None) -> Optional[dict]:
    """进服时更新「最后见到」与首次游戏时间。

    `first_played` 由桥插件从 `OfflinePlayer.getFirstPlayed()` 取；老版本插件
    不上报（0）时不覆盖已有值。返回更新后的玩家行（没有就返回 None）。
    """
    ts = int(ts or now())
    uuid = (uuid or "").strip()
    name = (name or "").strip()
    if not name and not uuid:
        return None

    def _run(conn):
        row = conn.execute(
            "SELECT id FROM player WHERE uuid=?" if uuid else "SELECT id FROM player WHERE name=?",
            (uuid if uuid else name,)).fetchone()
        if row is None:
            return None
        sets = ["last_seen=?", "last_updated_at=?"]
        args = [ts, ts]
        if ip:
            sets.append("ip=?")
            args.append(ip)
        if int(first_played or 0) > 0:
            # 取更早的那个：迁移过来的 created_at 可能比 first_played 还早
            sets.append("first_played=CASE WHEN first_played>0 AND first_played<?"
                        " THEN first_played ELSE ? END")
            args += [int(first_played), int(first_played)]
        args.append(row["id"])
        conn.execute(f"UPDATE player SET {', '.join(sets)} WHERE id=?", args)
        return conn.execute(f"{_PLAYER_SELECT} WHERE p.id=?", (row["id"],)).fetchone()

    row = _exec_write(_run)
    return _player_row(row) if row else None


def add_player_playtime(name: str, uuid: str = "", seconds: int = 0,
                        afk: int = 0, ts: Optional[int] = None) -> None:
    """会话结束时累加游戏时长与会话数（跨服汇总）。"""
    uuid = (uuid or "").strip()
    name = (name or "").strip()
    if not (uuid or name):
        return
    ts = int(ts or now())
    secs = max(0, int(seconds or 0))

    def _run(conn):
        where = "uuid=?" if uuid else "name=?"
        conn.execute(
            f"UPDATE player SET playtime_total=playtime_total+?, session_count=session_count+1,"
            f" afk_total=afk_total+?, last_seen=?, last_updated_at=? WHERE {where}",
            (secs, max(0, int(afk or 0)), ts, ts, uuid if uuid else name))

    _exec_write(_run)


# ======================================================================
# 会话 / 地理 / 活跃指数（3.12.6 从 mc_stats.db 搬过来）
# ======================================================================

#: 活跃指数分组，顺序与前端图例一致。
ACTIVITY_GROUPS = ["不活跃", "偶尔上线", "经常上线", "活跃", "非常活跃"]

#: 省份简称。ip2region 给的是「广西」「内蒙古」这种简称，玩家列表一行放不下
#: 「广西壮族自治区」，用这个表换成「广西」「内蒙古」。查不到就原样返回。
PROVINCE_SHORT = {
    "北京市": "北京", "天津市": "天津", "河北省": "河北", "山西省": "山西",
    "内蒙古自治区": "内蒙古", "辽宁省": "辽宁", "吉林省": "吉林",
    "黑龙江省": "黑龙江", "上海市": "上海", "江苏省": "江苏",
    "浙江省": "浙江", "安徽省": "安徽", "福建省": "福建", "江西省": "江西",
    "山东省": "山东", "河南省": "河南", "湖北省": "湖北", "湖南省": "湖南",
    "广东省": "广东", "广西壮族自治区": "广西", "海南省": "海南",
    "重庆市": "重庆", "四川省": "四川", "贵州省": "贵州", "云南省": "云南",
    "西藏自治区": "西藏", "陕西省": "陕西", "甘肃省": "甘肃",
    "青海省": "青海", "宁夏回族自治区": "宁夏",
    "新疆维吾尔自治区": "新疆", "台湾省": "台湾",
    "香港特别行政区": "香港", "澳门特别行政区": "澳门",
}


def province_short(name: str) -> str:
    """省份全称 → 简称（「广西壮族自治区」→「广西」）。"""
    s = str(name or "").strip()
    return PROVINCE_SHORT.get(s, s)


def _ts_arg(ts: Optional[int]) -> int:
    """0 是合法时间戳（1970），不能和「没传」混为一谈 —— `ts or now()` 会把 0
    悄悄换成当前时间，「全部」区间（since=0）因此被截成今天零点，序列全空。"""
    return now() if ts is None else int(ts)


def day_of(ts: Optional[int] = None) -> int:
    """本地时区的当天 00:00。0 当「从最早算起」用 —— Windows 上本地时区
    1970-01-01 00:00 是负时间戳，datetime.timestamp() 会直接抛 OSError。"""
    t = _ts_arg(ts)
    if t <= 0:
        return 0
    d = datetime.fromtimestamp(t)
    return int(d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


def _f(v) -> Optional[float]:
    try:
        return round(float(v), 3)
    except (TypeError, ValueError):
        return None


def _i(v, default: int = 0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


# ======================================================================
# 会话 / 地理 / 活跃指数（3.12.6 从 mc_stats.db 搬过来）
# ======================================================================


def open_session(server_id: str, player_uuid: str, player_name: str,
                 join_address: str = "", world: str = "",
                 ts: Optional[int] = None) -> Optional[int]:
    """开始一次会话。同一玩家在该服还有未结束的会话时先关掉它（异常补登）。"""
    sid = str(server_id or "")
    uuid = str(player_uuid or "")
    name = str(player_name or "")
    if not sid or not (uuid or name):
        return None
    start = int(ts or now())

    def _run(conn):
        # 同一玩家在同一服不应该有两条未结束会话；有就是上一次没收到退服帧
        # （崩溃/面板重启），用这一条的 start 作为上一段的结束时间。
        conn.execute(
            "UPDATE player_session SET end_ts=?, playtime=MAX(0, ?-start_ts)"
            " WHERE server_id=? AND player_uuid=? AND end_ts=0",
            (start, start, sid, uuid))
        first = 1 if conn.execute(
            "SELECT 1 FROM player_session WHERE server_id=? AND player_uuid=? LIMIT 1",
            (sid, uuid)).fetchone() is None else 0
        cur = conn.execute(
            "INSERT INTO player_session(server_id, player_uuid, player_name, start_ts,"
            " join_address, world, first_session, created_at)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (sid, uuid, name, start, str(join_address or ""), str(world or ""),
             first, now()))
        return int(cur.lastrowid)

    return _exec_write(_run)

def close_session(server_id: str, player_uuid: str, player_name: str = "",
                  afk: int = 0, ping_min=None, ping_avg=None, ping_max=None,
                  ts: Optional[int] = None) -> Optional[Dict[str, int]]:
    """结束一次会话。返回 {playtime, afk}；没有未结束会话时返回 None。"""
    sid = str(server_id or "")
    uuid = str(player_uuid or "")
    end = int(ts or now())

    def _run(conn):
        row = conn.execute(
            "SELECT id, start_ts FROM player_session WHERE server_id=? AND player_uuid=?"
            " AND end_ts=0 ORDER BY id DESC LIMIT 1", (sid, uuid)).fetchone()
        if row is None:
            return None
        playtime = max(0, end - int(row["start_ts"]))
        conn.execute(
            "UPDATE player_session SET end_ts=?, playtime=?, afk=?,"
            " ping_min=?, ping_avg=?, ping_max=?, player_name=COALESCE(NULLIF(?, ''), player_name)"
            " WHERE id=?",
            (end, playtime, max(0, _i(afk)), _f(ping_min), _f(ping_avg), _f(ping_max),
             str(player_name or ""), row["id"]))
        return {"playtime": playtime, "afk": max(0, _i(afk))}

    return _exec_write(_run)

def close_stale(server_id: str, end_ts: Optional[int] = None) -> int:
    """关闭某服所有未结束会话（服务器断开/重启时）。"""
    sid = str(server_id or "")
    end = int(end_ts or now())

    def _run(conn):
        cur = conn.execute(
            "UPDATE player_session SET end_ts=?, playtime=MAX(0, ?-start_ts)"
            " WHERE server_id=? AND end_ts=0", (end, end, sid))
        return cur.rowcount

    return int(_exec_write(_run) or 0)

def close_all_stale(end_ts: Optional[int] = None) -> int:
    end = int(end_ts or now())

    def _run(conn):
        cur = conn.execute(
            "UPDATE player_session SET end_ts=?, playtime=MAX(0, ?-start_ts)"
            " WHERE end_ts=0", (end, end))
        return cur.rowcount

    return int(_exec_write(_run) or 0)

def upsert_geo(player_uuid: str, country: str = "", province: str = "",
               city: str = "", isp: str = "", code: str = "") -> None:
    uuid = str(player_uuid or "")
    if not uuid:
        return

    def _run(conn):
        conn.execute(
            "INSERT INTO player_geo(player_uuid, country, province, city, isp, code, last_used)"
            " VALUES(?,?,?,?,?,?,?) ON CONFLICT(player_uuid) DO UPDATE SET"
            " country=excluded.country, province=excluded.province, city=excluded.city,"
            " isp=excluded.isp, code=excluded.code, last_used=excluded.last_used",
            (uuid, str(country or ""), str(province or ""), str(city or ""),
             str(isp or ""), str(code or "").lower(), now()))

    _exec_write(_run)

def sessions_between(server_id: str, since: int, until: Optional[int] = None,
                     limit: int = 200000) -> List[Dict[str, Any]]:
    until = int(until or now())

    def _run(conn):
        rows = conn.execute(
            "SELECT * FROM player_session WHERE server_id=? AND start_ts>=? AND start_ts<=?"
            " ORDER BY start_ts LIMIT ?", (server_id, since, until, int(limit))).fetchall()
        return [dict(r) for r in rows]

    return _exec_read(_run) or []


#: 活跃指数的观察窗口（秒）：最近 3 周的每段会话时长。
ACTIVITY_WINDOW = 21 * 86400

#: 活跃指数算不算「达到阈值」的时长（秒）。
ACTIVITY_THRESHOLD = 1800


def player_activity_summary(uuids: Iterable[str],
                            window: int = ACTIVITY_WINDOW,
                            ping_window: int = 30 * 86400) -> Dict[str, Dict[str, Any]]:
    """一批玩家的活动摘要：活跃指数、分组、连接时长/次数、延迟、省份。

    玩家管理页的列表要显示这些，所以做成「按 uuid 批量查一次」，
    别在列表循环里逐个查会话表。

    返回 {uuid: {...}}，没有会话记录的 uuid 也会给一条（指数 0、分组 0）。
    """
    uuids = [str(u or "").strip() for u in uuids if str(u or "").strip()]
    if not uuids:
        return {}

    since = now() - int(window)
    since_ping = now() - int(ping_window)

    def _run(conn):
        # 分批 IN，避免 SQLite 变量数超限（默认 999）
        plays: Dict[str, List[int]] = {}
        agg: Dict[str, Dict[str, Any]] = {}
        chunk = 400
        for i in range(0, len(uuids), chunk):
            part = uuids[i:i + chunk]
            marks = ",".join("?" for _ in part)

            rows = conn.execute(
                "SELECT player_uuid, playtime FROM player_session"
                " WHERE player_uuid IN (%s) AND start_ts>=? AND end_ts>0" % marks,
                part + [since]).fetchall()
            for r in rows:
                plays.setdefault(str(r["player_uuid"]), []).append(int(r["playtime"] or 0))

            rows2 = conn.execute(
                "SELECT player_uuid, COUNT(*) AS sessions,"
                " COALESCE(SUM(playtime),0) AS playtime,"
                " AVG(ping_avg) AS ping_avg, MIN(ping_min) AS ping_min,"
                " MAX(ping_max) AS ping_max, MAX(start_ts) AS last_seen"
                " FROM player_session WHERE player_uuid IN (%s)"
                " GROUP BY player_uuid" % marks, part).fetchall()
            for r in rows2:
                u = str(r["player_uuid"])
                agg[u] = {
                    "sessions": int(r["sessions"] or 0),
                    "playtime": int(r["playtime"] or 0),
                    "ping_avg": _f(r["ping_avg"]),
                    "ping_min": _f(r["ping_min"]),
                    "ping_max": _f(r["ping_max"]),
                    "last_seen": int(r["last_seen"] or 0),
                }
            # 延迟只看最近 ping_window 内的会话
            rows3 = conn.execute(
                "SELECT player_uuid, AVG(ping_avg) AS ping_avg,"
                " MIN(ping_min) AS ping_min, MAX(ping_max) AS ping_max"
                " FROM player_session WHERE player_uuid IN (%s)"
                " AND start_ts>=? AND ping_avg IS NOT NULL"
                " GROUP BY player_uuid" % marks, part + [since_ping]).fetchall()
            for r in rows3:
                u = str(r["player_uuid"])
                a = agg.setdefault(u, {"sessions": 0, "playtime": 0, "last_seen": 0})
                a["ping_avg"] = _f(r["ping_avg"])
                a["ping_min"] = _f(r["ping_min"])
                a["ping_max"] = _f(r["ping_max"])

        geo_rows = conn.execute(
            "SELECT player_uuid, country, province, city FROM player_geo").fetchall()
        geo = {str(r["player_uuid"]): dict(r) for r in geo_rows}

        out: Dict[str, Dict[str, Any]] = {}
        for u in uuids:
            a = agg.get(u) or {}
            idx = activity_index(plays.get(u) or [], ACTIVITY_THRESHOLD)
            g = geo.get(u) or {}
            out[u] = {
                "activity_index": idx,
                "activity_group": activity_group(idx),
                "sessions": a.get("sessions", 0),
                "playtime": a.get("playtime", 0),
                "ping_avg": a.get("ping_avg"),
                "ping_min": a.get("ping_min"),
                "ping_max": a.get("ping_max"),
                "last_seen": a.get("last_seen", 0),
                "country": g.get("country") or "",
                "province": g.get("province") or "",
                "city": g.get("city") or "",
            }
        return out

    return _exec_read(_run) or {}


def playtime_between(server_id: str, since: int, until: Optional[int] = None) -> int:
    """区间内所有会话的在线秒数（只算落在区间内的部分）。"""
    until = int(until or now())

    def _run(conn):
        row = conn.execute(
            "SELECT COALESCE(SUM("
            "  MAX(0, MIN(COALESCE(NULLIF(end_ts,0), ?), ?) - MAX(start_ts, ?))"
            "), 0) AS secs FROM player_session WHERE server_id=? AND start_ts<=?"
            " AND COALESCE(NULLIF(end_ts,0), ?)>=?",
            (until, until, since, server_id, until, until, since)).fetchone()
        return int(row["secs"] if row else 0)

    return _exec_read(_run) or 0

def session_player_rows(server_id: str, since_activity: int,
                         since_ping: int = 0) -> List[Dict[str, Any]]:
    """会话表按玩家聚合：每玩家一行（供 Python 计算活跃指数/分页）。

    注意跟 `list_players` 区分开：那个是读 `player` 表（玩家档案），
    这个是读 `player_session`（会话明细），按 server_id 分服聚合。
    """
    def _run(conn):
        rows = conn.execute(
            "SELECT player_uuid, MAX(player_name) AS player_name,"
            " COUNT(*) AS sessions, COALESCE(SUM(playtime),0) AS playtime,"
            " COALESCE(SUM(afk),0) AS afk, MIN(start_ts) AS first_seen,"
            " MAX(COALESCE(NULLIF(end_ts,0), start_ts)) AS last_seen,"
            " AVG(CASE WHEN start_ts>=? THEN ping_avg END) AS ping_avg,"
            " MIN(CASE WHEN start_ts>=? THEN ping_min END) AS ping_min,"
            " MAX(CASE WHEN start_ts>=? THEN ping_max END) AS ping_max"
            " FROM player_session WHERE server_id=? AND player_uuid<>''"
            " GROUP BY player_uuid", (since_ping, since_ping, since_ping, server_id)).fetchall()
        return [dict(r) for r in rows]

    return _exec_read(_run) or []

def recent_playtimes(server_id: str, since: int) -> Dict[str, List[int]]:
    """最近 3 周每个玩家的每段会话时长，用来算活跃指数。"""
    def _run(conn):
        rows = conn.execute(
            "SELECT player_uuid, playtime FROM player_session WHERE server_id=?"
            " AND start_ts>=? AND end_ts>0", (server_id, since)).fetchall()
        out: Dict[str, List[int]] = {}
        for r in rows:
            out.setdefault(str(r["player_uuid"]), []).append(int(r["playtime"] or 0))
        return out

    return _exec_read(_run) or {}

def player_geo_map() -> Dict[str, Dict[str, str]]:
    def _run(conn):
        rows = conn.execute("SELECT * FROM player_geo").fetchall()
        return {str(r["player_uuid"]): dict(r) for r in rows}

    return _exec_read(_run) or {}

def activity_index(playtimes: Iterable[int], threshold: int = 1800) -> float:
    """Plan 的活跃指数公式：最近 3 周每段会话的游戏时长越接近阈值，指数越高。

    `A = 5 - 5 * avg(1 / (π/2 * (t/T) + 1))`
    t=0 时约 0，t=T 时约 2.5，t 很大时趋近 5。
    """
    values = [max(0, int(t)) for t in playtimes]
    if not values:
        return 0.0
    s = 0.0
    for t in values:
        s += 1.0 / (math.pi / 2.0 * (t / float(threshold)) + 1.0)
    return round(5.0 - 5.0 * (s / len(values)), 3)

def activity_group(index: float) -> int:
    """0 不活跃 / 1 偶尔上线 / 2 经常上线 / 3 活跃 / 4 非常活跃。"""
    if index < 1:
        return 0
    if index < 2:
        return 1
    if index < 3:
        return 2
    if index < 3.75:
        return 3
    return 4


def distinct_players(server_ids: Sequence[str], since: int,
                     until: Optional[int] = None) -> int:
    """一批服务器合起来的去重玩家数（会话表在业务库里，这里按 server_id 过滤）。"""
    ids = [str(s) for s in (server_ids or []) if str(s or "").strip()]
    if not ids:
        return 0
    until = int(until or now())

    def _run(conn):
        marks = ",".join("?" for _ in ids)
        row = conn.execute(
            "SELECT COUNT(DISTINCT player_uuid) AS c FROM player_session"
            " WHERE server_id IN (%s) AND player_uuid<>'' AND start_ts>=? AND start_ts<=?"
            % marks, tuple(ids) + (int(since), until)).fetchone()
        return int(row["c"] if row else 0)

    return _exec_read(_run) or 0


def unique_players(server_id: str, since: int, until: Optional[int] = None) -> int:
    until = int(until or now())

    def _run(conn):
        row = conn.execute(
            "SELECT COUNT(DISTINCT player_uuid) AS c FROM player_session"
            " WHERE server_id=? AND start_ts>=? AND start_ts<=?",
            (server_id, since, until)).fetchone()
        return int(row["c"] if row else 0)

    return _exec_read(_run) or 0

def new_players(server_id: str, since: int, until: Optional[int] = None) -> int:
    until = int(until or now())

    def _run(conn):
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM player_session WHERE server_id=? AND first_session=1"
            " AND start_ts>=? AND start_ts<=?", (server_id, since, until)).fetchone()
        return int(row["c"] if row else 0)

    return _exec_read(_run) or 0

def daily_activity(server_id: str, since: int, until: Optional[int] = None) -> List[Dict[str, Any]]:
    """按本地日聚合：独立玩家、新玩家、会话数、游戏时长、峰值在线。"""
    until = int(until or now())

    def _run(conn):
        rows = conn.execute(
            "SELECT (start_ts - ?) / 86400 AS day_idx,"
            " COUNT(DISTINCT player_uuid) AS unique_players,"
            " SUM(CASE WHEN first_session=1 THEN 1 ELSE 0 END) AS new_players,"
            " COUNT(*) AS sessions, COALESCE(SUM(playtime),0) AS playtime"
            " FROM player_session WHERE server_id=? AND start_ts>=? AND start_ts<=?"
            " GROUP BY (start_ts - ?) / 86400 ORDER BY day_idx",
            (day_of(since), server_id, since, until, day_of(since))).fetchall()
        return [dict(r) for r in rows]

    return _exec_read(_run) or []

def hourly_activity(server_id: str, since: int, until: Optional[int] = None) -> List[Dict[str, Any]]:
    until = int(until or now())

    def _run(conn):
        rows = conn.execute(
            "SELECT start_ts/3600*3600 AS hour, COUNT(DISTINCT player_uuid) AS unique_players,"
            " SUM(CASE WHEN first_session=1 THEN 1 ELSE 0 END) AS new_players"
            " FROM player_session WHERE server_id=? AND start_ts>=? AND start_ts<=?"
            " GROUP BY start_ts/3600*3600 ORDER BY hour", (server_id, since, until)).fetchall()
        return [dict(r) for r in rows]

    return _exec_read(_run) or []

def punchcard(server_id: str, since: int, until: Optional[int] = None) -> List[Dict[str, int]]:
    """登录时间散点：星期 × 小时（本地时区）。SQLite 不认时区，所以在 Python 里分桶。"""
    until = int(until or now())
    rows = sessions_between(server_id, since, until, limit=200000)
    out: Dict[Tuple[int, int], int] = {}
    for s in rows:
        d = datetime.fromtimestamp(int(s["start_ts"]))
        key = (d.weekday(), d.hour)     # 0=周一
        out[key] = out.get(key, 0) + 1
    return [{"weekday": k[0], "hour": k[1], "count": v} for k, v in sorted(out.items())]

def session_stats(server_id: str, since: int, until: Optional[int] = None) -> Dict[str, Any]:
    until = int(until or now())

    def _run(conn):
        r = conn.execute(
            "SELECT COUNT(*) AS sessions, AVG(playtime) AS avg_len,"
            " COALESCE(SUM(playtime),0) AS playtime, COALESCE(SUM(afk),0) AS afk"
            " FROM player_session WHERE server_id=? AND start_ts>=? AND start_ts<=?"
            " AND end_ts>0", (server_id, since, until)).fetchone()
        return dict(r) if r else {"sessions": 0, "avg_len": 0, "playtime": 0, "afk": 0}

    return _exec_read(_run) or {}
