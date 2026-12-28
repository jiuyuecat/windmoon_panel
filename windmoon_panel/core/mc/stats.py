"""
服务器数据统计库（mc_stats.db）
================================

和 `mc_core.db` 分开放的理由：

* **写入频率不同**。业务库是「有事才写」（进服、绑定、工单），统计库是
  「每台服每分钟一行」。两者共用一把 SQLite 写锁时，统计写入会拖慢绑定、
  服务器清单这些关键路径。
* **清理策略不同**。统计库按保留期删旧数据（分钟 30 天、小时 400 天），
  业务库的数据是永久的。分开后清理任务不会碰到玩家/密钥/绑定关系。
* **备份粒度不同**。业务库丢了是灾难（服务器密钥、绑定关系），统计库丢了
  只是历史图表没了，重新积累即可。导入 EasyBot 时的自动备份只备份业务库。

**3.12.6 起这里只剩服务器指标**：`server_metric` / `server_metric_hour` /
`server_metric_day`（性能页、玩家会话页的在线趋势）和 `plugin_info`（插件概览页）。

玩家的会话明细（`player_session`）和地理位置（`player_geo`）搬去了
`mc_core.db` —— 它们是**玩家**的数据，玩家管理页要显示活跃指数、连接时长、
连接次数、省份、延迟，放业务库里玩家管理页才不用跨库关联。搬迁由
`update/migrations/3.12.6.py` 完成（老库的数据先搬过去再删表）。

时间一律 unix 秒。聚合按**面板本地时区**切天/小时（日图表要和用户看到的
日期一致，不能用 UTC）。
"""

import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

# ---- 由 service.init() 注入 ----
_DB_PATH: Optional[str] = None
_log = None

#: 写操作串行化，理由与 mc_core.db 相同（SQLite 的 WAL 只保证一写多读）。
_write_lock = threading.RLock()

#: 保留期（秒）
KEEP_MINUTE = 30 * 86400
KEEP_HOUR = 400 * 86400


SCHEMA = """
-- 每台服务器每分钟一行。桥每 30 秒上报一次，同一分钟内多次上报合并成一行：
-- 在线人数取分钟内的最大值（峰值），TPS/CPU/内存取最后一次，ping 取分钟内的
-- 最小/平均/最大。
CREATE TABLE IF NOT EXISTS server_metric (
    server_id   TEXT    NOT NULL,
    minute      INTEGER NOT NULL,
    players     INTEGER NOT NULL DEFAULT 0,
    max_players INTEGER NOT NULL DEFAULT 0,
    tps         REAL,
    mspt_avg    REAL,
    mspt_95     REAL,
    mspt_jitter REAL,
    cpu         REAL,
    ram_used    INTEGER,
    ram_max     INTEGER,
    disk_free   INTEGER,
    uptime      INTEGER,
    ping_min    REAL,
    ping_avg    REAL,
    ping_max    REAL,
    cpu_temp    REAL,
    samples     INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (server_id, minute)
);
CREATE INDEX IF NOT EXISTS idx_metric_minute ON server_metric(minute);

-- 小时/天聚合。查询 7 天/30 天图时直接读这两张表，不扫分钟表。
CREATE TABLE IF NOT EXISTS server_metric_hour (
    server_id     TEXT    NOT NULL,
    hour          INTEGER NOT NULL,
    samples       INTEGER NOT NULL DEFAULT 0,
    players_avg   REAL,
    players_max   INTEGER,
    tps_avg       REAL,
    mspt_avg      REAL,
    cpu_avg       REAL,
    ram_avg       REAL,
    disk_free_avg REAL,
    uptime_max    INTEGER,
    ping_avg      REAL,
    ping_max      REAL,
    cpu_temp_avg  REAL,
    online        INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (server_id, hour)
);
CREATE INDEX IF NOT EXISTS idx_metric_hour_hour ON server_metric_hour(hour);

CREATE TABLE IF NOT EXISTS server_metric_day (
    server_id     TEXT    NOT NULL,
    day           INTEGER NOT NULL,
    samples       INTEGER NOT NULL DEFAULT 0,
    players_avg   REAL,
    players_max   INTEGER,
    tps_avg       REAL,
    mspt_avg      REAL,
    cpu_avg       REAL,
    ram_avg       REAL,
    disk_free_avg REAL,
    uptime_max    INTEGER,
    ping_avg      REAL,
    ping_max      REAL,
    cpu_temp_avg  REAL,
    online        INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (server_id, day)
);
CREATE INDEX IF NOT EXISTS idx_metric_day_day ON server_metric_day(day);

-- 每台服当前安装的插件（每次上报整份替换该服的快照）。
CREATE TABLE IF NOT EXISTS plugin_info (
    server_id  TEXT    NOT NULL,
    name       TEXT    NOT NULL,
    version    TEXT    DEFAULT '',
    enabled    INTEGER NOT NULL DEFAULT 1,
    updated_at INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (server_id, name)
);
"""


# ======================================================================
# 连接与建表
# ======================================================================

def bind(data_dir: str, log=None) -> None:
    global _DB_PATH, _log
    _DB_PATH = os.path.join(data_dir, "mc_stats.db")
    _log = log
    init_schema()


@contextmanager
def connect():
    if not _DB_PATH:
        raise RuntimeError("mc_stats 数据层未初始化：先调用 stats.bind()")
    conn = sqlite3.connect(_DB_PATH, timeout=15.0)
    conn.row_factory = sqlite3.Row
    # synchronous 是连接级属性，只在 init_schema() 那次连接上设过的话，
    # 其余短连接仍是默认 FULL（每次提交 fsync）；WAL 是库级属性，设一次即可。
    conn.execute("PRAGMA synchronous=NORMAL")
    try:
        yield conn
    finally:
        conn.close()


def _exec_write(fn):
    with _write_lock:
        with connect() as conn:
            result = fn(conn)
            conn.commit()
            return result


def _exec_read(fn):
    with connect() as conn:
        return fn(conn)


def init_schema() -> None:
    def _run(conn):
        conn.executescript(SCHEMA)
        _add_missing_columns(conn)
        _drop_dead_tables(conn)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")

    _exec_write(_run)
    if _log:
        _log.info(f"mc_stats 数据库就绪: {_DB_PATH}")


#: 已经不用的表，建表语句里已经没有了，但老库里还留着（`CREATE TABLE IF NOT
#: EXISTS` 不会删表）。启动时直接 DROP，省得统计库越攒越大。
#:
#: - `kill`：3.12.1 概览页去掉「玩家击杀 / 死亡次数」后就没地方写了。
#:   3.12.1 之前这张表一直在写，老库里可能有历史数据 —— 一并清除，数据早已
#:   没有读取方，删了不影响功能。
#:
#: `player_session` / `player_geo` 3.12.6 搬去了 mc_core.db，但它们**不在**
#: 这个列表里：那两张表有历史数据，要先由迁移脚本搬过去才能删。只在启动时
#: DROP 的话，没跑迁移脚本就重启面板会把老数据直接丢掉。
_DEAD_TABLES = ("kill",)


def _drop_dead_tables(conn) -> None:
    for table in _DEAD_TABLES:
        try:
            conn.execute(f"DROP TABLE IF EXISTS {table}")
        except sqlite3.Error:
            pass


# 老库补列：`CREATE TABLE IF NOT EXISTS` 不会给已存在的表加列，3.12.1 之前建的
# 统计库里没有温度字段，靠这张表在启动时 ALTER 补齐。新增列一律写在这里。
_ADDED_COLUMNS = (
    ("server_metric", "cpu_temp", "cpu_temp REAL"),
    ("server_metric_hour", "cpu_temp_avg", "cpu_temp_avg REAL"),
    ("server_metric_day", "cpu_temp_avg", "cpu_temp_avg REAL"),
    # 3.12.6：`player_session` / `player_geo` 搬去了 mc_core.db，
    # 这两张表的补列也跟着过去（见 db.py 的 _ADDED_COLUMNS）。
)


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
                # 并发加载时可能已经补上了，不阻断启动
                pass


def now() -> int:
    return int(time.time())


def _ts_arg(ts: Optional[int]) -> int:
    """0 是合法时间戳（1970），不能和「没传」混为一谈 —— `ts or now()` 会把 0
    悄悄换成当前时间，「全部」区间（since=0）因此被截成今天零点，序列全空。"""
    return now() if ts is None else int(ts)


def minute_of(ts: Optional[int] = None) -> int:
    return _ts_arg(ts) // 60 * 60


def hour_of(ts: Optional[int] = None) -> int:
    return _ts_arg(ts) // 3600 * 3600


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
# 写入：服务器指标
# ======================================================================

def add_metric(server_id: str, payload: Dict[str, Any], ts: Optional[int] = None) -> None:
    """合并一条状态上报到当前分钟。

    在线人数取最大值（分钟峰值），其它指标取最后一次；ping 取并集的最值，
    samples 用来算平均。
    """
    sid = str(server_id or "")
    if not sid:
        return
    m = minute_of(ts)
    players = _i(payload.get("online", payload.get("players_count", 0)))
    max_players = _i(payload.get("max", 0))
    tps = _f(payload.get("tps"))
    mspt = _f(payload.get("mspt_avg"))
    mspt95 = _f(payload.get("mspt_95"))
    jitter = _f(payload.get("mspt_jitter"))
    cpu = _f(payload.get("cpu"))
    ram_used = _f(payload.get("ram_used"))
    ram_max = _f(payload.get("ram_max"))
    disk_free = _f(payload.get("disk_free"))
    uptime = _i(payload.get("uptime"), None)
    pmin = _f(payload.get("ping_min"))
    pavg = _f(payload.get("ping_avg"))
    pmax = _f(payload.get("ping_max"))
    cpu_temp = _f(payload.get("cpu_temp"))

    def _run(conn):
        row = conn.execute(
            "SELECT players, max_players, samples, ping_min, ping_avg, ping_max "
            "FROM server_metric WHERE server_id=? AND minute=?", (sid, m)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO server_metric(server_id, minute, players, max_players, tps,"
                " mspt_avg, mspt_95, mspt_jitter, cpu, ram_used, ram_max, disk_free,"
                " uptime, ping_min, ping_avg, ping_max, cpu_temp, samples)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)",
                (sid, m, players, max_players, tps, mspt, mspt95, jitter, cpu,
                 ram_used, ram_max, disk_free, uptime, pmin, pavg, pmax, cpu_temp))
            return
        samples = int(row["samples"] or 0) + 1
        # 分钟内的 ping 用「最小值最小、最大值最大、平均值滚动」合并
        merged_min = _min_opt(row["ping_min"], pmin)
        merged_max = _max_opt(row["ping_max"], pmax)
        old_avg = row["ping_avg"]
        if old_avg is None:
            merged_avg = pavg
        elif pavg is None:
            merged_avg = old_avg
        else:
            merged_avg = round((float(old_avg) * (samples - 1) + float(pavg)) / samples, 3)
        conn.execute(
            "UPDATE server_metric SET players=?, max_players=?, tps=COALESCE(?, tps),"
            " mspt_avg=COALESCE(?, mspt_avg), mspt_95=COALESCE(?, mspt_95),"
            " mspt_jitter=COALESCE(?, mspt_jitter), cpu=COALESCE(?, cpu),"
            " ram_used=COALESCE(?, ram_used), ram_max=COALESCE(?, ram_max),"
            " disk_free=COALESCE(?, disk_free), uptime=COALESCE(?, uptime),"
            " ping_min=?, ping_avg=?, ping_max=?, cpu_temp=COALESCE(?, cpu_temp),"
            " samples=?"
            " WHERE server_id=? AND minute=?",
            (max(int(row["players"] or 0), players),
             max(int(row["max_players"] or 0), max_players),
             tps,
             mspt, mspt95, jitter, cpu, ram_used, ram_max, disk_free, uptime,
             merged_min, merged_avg, merged_max, cpu_temp, samples, sid, m))

    _exec_write(_run)


def _min_opt(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return min(a, b)


def _max_opt(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return max(a, b)


# ======================================================================
# 写入：地理 / 插件
# ======================================================================


def save_plugins(server_id: str, plugins: Iterable[Dict[str, Any]]) -> None:
    sid = str(server_id or "")
    rows = []
    for p in plugins or []:
        name = str((p or {}).get("name") or "").strip()
        if not name:
            continue
        rows.append((sid, name, str(p.get("version") or ""),
                     1 if p.get("enabled", True) else 0, now()))
    if not sid:
        return

    def _run(conn):
        conn.execute("DELETE FROM plugin_info WHERE server_id=?", (sid,))
        if rows:
            conn.executemany(
                "INSERT INTO plugin_info(server_id, name, version, enabled, updated_at)"
                " VALUES(?,?,?,?,?)", rows)

    _exec_write(_run)


# ======================================================================
# 聚合与清理
# ======================================================================

def _bucket_add(bucket: Dict[str, Any], row) -> None:
    """把一分钟样本并进一个聚合桶（None 不参与平均）。"""
    bucket["samples"] += 1
    bucket["players_sum"] += int(row["players"] or 0)
    bucket["players_max"] = max(bucket["players_max"], int(row["players"] or 0))
    for src, key in (("tps", "tps"), ("mspt_avg", "mspt"), ("cpu", "cpu"),
                     ("ram_used", "ram"), ("disk_free", "disk"),
                     ("ping_avg", "ping"), ("cpu_temp", "temp")):
        value = row[src]
        if value is not None:
            bucket[key + "_sum"] += float(value)
            bucket[key + "_n"] += 1
    if row["uptime"] is not None:
        bucket["uptime_max"] = max(bucket["uptime_max"], int(row["uptime"]))
    if row["ping_max"] is not None:
        value = float(row["ping_max"])
        bucket["ping_max"] = value if bucket["ping_max"] is None else max(bucket["ping_max"], value)


def _bucket_new() -> Dict[str, Any]:
    return {"samples": 0, "players_sum": 0, "players_max": 0,
            "tps_sum": 0.0, "tps_n": 0, "mspt_sum": 0.0, "mspt_n": 0,
            "cpu_sum": 0.0, "cpu_n": 0, "ram_sum": 0.0, "ram_n": 0,
            "disk_sum": 0.0, "disk_n": 0, "uptime_max": 0,
            "ping_sum": 0.0, "ping_n": 0, "ping_max": None,
            "temp_sum": 0.0, "temp_n": 0}


def _bucket_avg(total: float, count: int):
    return round(total / count, 3) if count else None


def _bucket_flush(conn, table: str, ts_col: str, buckets: Dict[Any, Dict[str, Any]]) -> int:
    for (server_id, ts), b in buckets.items():
        conn.execute(
            f"INSERT INTO {table}(server_id, {ts_col}, samples, players_avg,"
            " players_max, tps_avg, mspt_avg, cpu_avg, ram_avg, disk_free_avg,"
            " uptime_max, ping_avg, ping_max, cpu_temp_avg, online)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
            f" ON CONFLICT(server_id, {ts_col}) DO UPDATE SET samples=excluded.samples,"
            " players_avg=excluded.players_avg, players_max=excluded.players_max,"
            " tps_avg=excluded.tps_avg, mspt_avg=excluded.mspt_avg,"
            " cpu_avg=excluded.cpu_avg, ram_avg=excluded.ram_avg,"
            " disk_free_avg=excluded.disk_free_avg, uptime_max=excluded.uptime_max,"
            " ping_avg=excluded.ping_avg, ping_max=excluded.ping_max,"
            " cpu_temp_avg=excluded.cpu_temp_avg, online=excluded.online",
            (server_id, int(ts), b["samples"],
             _bucket_avg(b["players_sum"], b["samples"]), b["players_max"],
             _bucket_avg(b["tps_sum"], b["tps_n"]), _bucket_avg(b["mspt_sum"], b["mspt_n"]),
             _bucket_avg(b["cpu_sum"], b["cpu_n"]), _bucket_avg(b["ram_sum"], b["ram_n"]),
             _bucket_avg(b["disk_sum"], b["disk_n"]), b["uptime_max"],
             _bucket_avg(b["ping_sum"], b["ping_n"]), b["ping_max"],
             _bucket_avg(b["temp_sum"], b["temp_n"]),
             1 if b["samples"] else 0))
    return len(buckets)


_METRIC_COLS = ("server_id, minute, players, tps, mspt_avg, cpu, ram_used,"
                " disk_free, uptime, ping_avg, ping_max, cpu_temp")


def aggregate_hours(hours: int = 6) -> int:
    """把最近 N 小时的小时聚合重算一遍（幂等，重复跑不会重复累计）。"""
    since = hour_of() - int(hours) * 3600

    def _run(conn):
        rows = conn.execute(
            f"SELECT {_METRIC_COLS} FROM server_metric WHERE minute>=? ORDER BY minute",
            (since,)).fetchall()
        buckets: Dict[Any, Dict[str, Any]] = {}
        for r in rows:
            key = (r["server_id"], hour_of(int(r["minute"])))
            _bucket_add(buckets.setdefault(key, _bucket_new()), r)
        return _bucket_flush(conn, "server_metric_hour", "hour", buckets)

    return int(_exec_write(_run) or 0)


def aggregate_days(days: int = 3) -> int:
    """按**本地日**重算最近 N 天的聚合（与 day_of 的切天口径一致）。"""
    since = day_of() - int(days) * 86400

    def _run(conn):
        rows = conn.execute(
            f"SELECT {_METRIC_COLS} FROM server_metric WHERE minute>=? ORDER BY minute",
            (since,)).fetchall()
        buckets: Dict[Any, Dict[str, Any]] = {}
        for r in rows:
            key = (r["server_id"], day_of(int(r["minute"])))
            _bucket_add(buckets.setdefault(key, _bucket_new()), r)
        return _bucket_flush(conn, "server_metric_day", "day", buckets)

    return int(_exec_write(_run) or 0)


def cleanup() -> Dict[str, int]:
    """删过期的时间序列。"""
    now_ts = now()

    def _run(conn):
        minute_cut = now_ts - KEEP_MINUTE
        hour_cut = now_ts - KEEP_HOUR
        m = conn.execute("DELETE FROM server_metric WHERE minute<?", (minute_cut,)).rowcount
        h = conn.execute("DELETE FROM server_metric_hour WHERE hour<?", (hour_cut,)).rowcount
        return {"metric": int(m), "hour": int(h)}

    return _exec_write(_run)


# ======================================================================
# 查询：通用
# ======================================================================

def _series_from_metric(conn, table: str, ts_col: str, server_id: str,
                        since: int, until: int,
                        players_col: str = "players") -> List[Dict[str, Any]]:
    """从分钟/小时/天表取一条序列。表名/列名由调用方控制（内部常量）。

    小时/天表的列名带 `_avg` / `_max` 后缀，这里统一映射成和分钟表一样的
    键名，页面只认一套字段。
    """
    if table == "server_metric":
        cols = {"tps": "tps", "cpu": "cpu", "ram": "ram_used",
                "disk": "disk_free", "ping": "ping_avg", "pingmax": "ping_max",
                "uptime": "uptime", "temp": "cpu_temp"}
    else:
        cols = {"tps": "tps_avg", "cpu": "cpu_avg", "ram": "ram_avg",
                "disk": "disk_free_avg", "ping": "ping_avg", "pingmax": "ping_max",
                "uptime": "uptime_max", "temp": "cpu_temp_avg"}
    # mspt_avg 在分钟/小时/天三张表里同名，直接带出来给性能页用；
    # 以前这里没给，页面只能拿 TPS 反算，那个数不是服务端上报的原生指标。
    sql = (f"SELECT {ts_col} AS ts, {players_col} AS players,"
           f" {cols['tps']} AS tps, mspt_avg AS mspt, {cols['cpu']} AS cpu,"
           f" {cols['ram']} AS ram_used, {cols['disk']} AS disk_free,"
           f" {cols['ping']} AS ping_avg, {cols['pingmax']} AS ping_max,"
           f" {cols['uptime']} AS uptime, {cols['temp']} AS cpu_temp"
           f" FROM {table} WHERE server_id=? AND {ts_col}>=? AND {ts_col}<=?"
           f" ORDER BY {ts_col}")
    return [dict(r) for r in conn.execute(sql, (server_id, since, until)).fetchall()]


def metric_series(server_id: str, since: int, until: Optional[int] = None,
                  bucket: str = "minute",
                  players_col: Optional[str] = None) -> List[Dict[str, Any]]:
    """按粒度取指标序列。bucket: minute / hour / day，自动选合适的表。

    players_col 只对小时/天表有意义（默认 players_avg）：想画「峰值」就传
    players_max。分钟表没有这个选择，列本身就叫 players。
    """
    until = int(until or now())
    if bucket == "minute" and until - since > 2 * 86400:
        bucket = "hour"
    if bucket == "hour" and until - since > 35 * 86400:
        bucket = "day"
    if bucket == "day":
        return _exec_read(lambda c: _series_from_metric(
            c, "server_metric_day", "day", server_id, day_of(since), day_of(until),
            players_col=players_col or "players_avg"))
    if bucket == "hour":
        return _exec_read(lambda c: _series_from_metric(
            c, "server_metric_hour", "hour", server_id, hour_of(since), hour_of(until),
            players_col=players_col or "players_avg"))
    return _exec_read(lambda c: _series_from_metric(
        c, "server_metric", "minute", server_id, since, until))


def peak_players(server_id: str, since: Optional[int] = None,
                 until: Optional[int] = None) -> Tuple[int, int]:
    """(峰值, 时间)。"""
    since = int(since or 0)
    until = int(until or now())

    def _run(conn):
        row = conn.execute(
            "SELECT players, minute FROM server_metric WHERE server_id=? AND minute>=?"
            " AND minute<=? ORDER BY players DESC, minute ASC LIMIT 1",
            (server_id, since, until)).fetchone()
        return (int(row["players"]), int(row["minute"])) if row else (0, 0)

    return _exec_read(_run)


def window_peaks(server_ids: Iterable[str],
                 windows: List[Tuple[int, int]],
                 bucket: str = "minute") -> List[Optional[int]]:
    """多个窗口的「同一时刻在线人数」峰值。

    `windows` 是 `[(since, until), …]`，返回与之等长的列表：没有采样返回
    None（前端显示 `–`），有采样但没人返回 0 —— 两者不能混。

    **口径**：单服取该服在线人数采样的最大值；多服先按同一个时间桶把各服
    `players` 求和、再取最大（= 各服在线人数之和的峰值），和「同时在线玩家数」
    以及服务器列表的「历史最高在线」同源。不是把各服峰值相加 —— 那是上界，
    不是同一时刻。

    `bucket="minute"` 查 `server_metric`（保留 30 天）；`bucket="hour"` 查
    `server_metric_hour`（保留 400 天），给 30 天列的对比期用 —— 那段已经
    超出分钟表保留期，只能退到小时粒度。多个窗口合在一条 SQL 里算，避免
    每列扫一遍 30 天。
    """
    sids = [str(s) for s in (server_ids or []) if s]
    if not sids or not windows:
        return [None] * len(windows)

    if bucket == "hour":
        table, ts_col, val_col = "server_metric_hour", "hour", "players_max"
    else:
        table, ts_col, val_col = "server_metric", "minute", "players"

    cases = ", ".join("MAX(CASE WHEN t BETWEEN ? AND ? THEN s END)"
                      for _ in windows)
    case_params: List[int] = []
    for since, until in windows:
        case_params.extend([int(since), int(until)])

    since = min(int(w[0]) for w in windows)
    until = max(int(w[1]) for w in windows)

    if len(sids) == 1:
        sql = (f"SELECT {cases} FROM ("
               f" SELECT {ts_col} AS t, {val_col} AS s FROM {table}"
               f" WHERE server_id=? AND {ts_col}>=? AND {ts_col}<=?)")
        params = case_params + [sids[0], since, until]
    else:
        marks = ",".join("?" for _ in sids)
        sql = (f"SELECT {cases} FROM ("
               f" SELECT {ts_col} AS t, SUM({val_col}) AS s FROM {table}"
               f" WHERE server_id IN ({marks})"
               f" AND {ts_col}>=? AND {ts_col}<=? GROUP BY {ts_col})")
        params = case_params + sids + [since, until]

    def _run(conn):
        row = conn.execute(sql, params).fetchone()
        return [None if row[i] is None else int(row[i])
                for i in range(len(windows))]

    return _exec_read(_run)


def uptime(server_id: str) -> int:
    """当前连续在线时长（秒）：从最后一条指标往前找第一段连续分钟。"""
    def _run(conn):
        rows = conn.execute(
            "SELECT minute FROM server_metric WHERE server_id=? ORDER BY minute DESC LIMIT 2000",
            (server_id,)).fetchall()
        if not rows:
            return 0
        last = int(rows[0]["minute"])
        prev = last
        for r in rows[1:]:
            m = int(r["minute"])
            if prev - m > 180:      # 超过 3 分钟断档就算中间停过
                break
            prev = m
        # 最后一条离现在超过 3 分钟，说明当前已经离线
        if now() - last > 180:
            return 0
        return max(0, now() - prev)

    return int(_exec_read(_run) or 0)


def downtime(server_id: str, since: int, until: Optional[int] = None) -> int:
    """区间内停机时长（秒）：指标分钟之间超过 3 分钟的断档按停机算。"""
    until = int(until or now())

    def _run(conn):
        rows = conn.execute(
            "SELECT minute FROM server_metric WHERE server_id=? AND minute>=? AND minute<=?"
            " ORDER BY minute", (server_id, since, until)).fetchall()
        if len(rows) < 2:
            return max(0, until - since)
        total = 0
        prev = int(rows[0]["minute"])
        for r in rows[1:]:
            m = int(r["minute"])
            gap = m - prev
            if gap > 180:
                total += gap - 60
            prev = m
        return total

    return int(_exec_read(_run) or 0)


# ======================================================================
# 查询：插件清单
# ======================================================================


def plugins(server_id: str = "") -> List[Dict[str, Any]]:
    def _run(conn):
        if server_id:
            rows = conn.execute(
                "SELECT * FROM plugin_info WHERE server_id=? ORDER BY name",
                (server_id,)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM plugin_info ORDER BY server_id, name").fetchall()
        return [dict(r) for r in rows]

    return _exec_read(_run) or []
