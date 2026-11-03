"""
服务器数据统计库（mc_stats.db）
================================

和 `mc_core.db` 分开放的理由：

* **写入频率不同**。业务库是「有事才写」（进服、绑定、工单），统计库是
  「每台服每分钟一行」，还有会话、ping、击杀。两者共用一把 SQLite 写锁时，
  统计写入会拖慢绑定、服务器清单这些关键路径。
* **清理策略不同**。统计库按保留期删旧数据（分钟 30 天、小时 400 天），
  业务库的数据是永久的。分开后清理任务不会碰到玩家/密钥/绑定关系。
* **备份粒度不同**。业务库丢了是灾难（服务器密钥、绑定关系），统计库丢了
  只是历史图表没了，重新积累即可。导入 EasyBot 时的自动备份只备份业务库。

玩家基础信息（首次进服、最后在线、累计游戏时长、会话数）仍然写在
`mc_core.db` 的 `player` 表里 —— 玩家管理页也要用；这里只放时间序列。

时间一律 unix 秒。聚合按**面板本地时区**切天/小时（日图表要和用户看到的
日期一致，不能用 UTC）。
"""

import math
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

#: 活跃指数分组，顺序与前端图例一致。
ACTIVITY_GROUPS = ["不活跃", "偶尔上线", "经常上线", "活跃", "非常活跃"]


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
    online        INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (server_id, day)
);
CREATE INDEX IF NOT EXISTS idx_metric_day_day ON server_metric_day(day);

-- 一次登录一行。end_ts=0 表示还在线（面板重启/服务器崩溃后由 close_stale 收尾）。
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

-- PvP 击杀。生物击杀没有数据源（桥不采集），所以这里只有玩家杀玩家。
CREATE TABLE IF NOT EXISTS kill (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    server_id   TEXT    NOT NULL,
    time        INTEGER NOT NULL,
    killer_uuid TEXT    DEFAULT '',
    killer_name TEXT    NOT NULL,
    victim_uuid TEXT    DEFAULT '',
    victim_name TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_kill_server_time ON kill(server_id, time);
CREATE INDEX IF NOT EXISTS idx_kill_killer ON kill(killer_name, time);

-- 玩家最新地理位置。只存解析结果，不存 IP —— IP 在业务库的 player 表里。
CREATE TABLE IF NOT EXISTS player_geo (
    player_uuid TEXT PRIMARY KEY,
    country     TEXT DEFAULT '',
    province    TEXT DEFAULT '',
    city        TEXT DEFAULT '',
    isp         TEXT DEFAULT '',
    code        TEXT DEFAULT '',   -- ISO2 国家代码（世界地图着色用）
    last_used   INTEGER NOT NULL DEFAULT 0
);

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


def db_path() -> str:
    return _DB_PATH or ""


@contextmanager
def connect():
    if not _DB_PATH:
        raise RuntimeError("mc_stats 数据层未初始化：先调用 stats.bind()")
    conn = sqlite3.connect(_DB_PATH, timeout=15.0)
    conn.row_factory = sqlite3.Row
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
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")

    _exec_write(_run)
    if _log:
        _log.info(f"mc_stats 数据库就绪: {_DB_PATH}")


def now() -> int:
    return int(time.time())


def minute_of(ts: Optional[int] = None) -> int:
    return int(ts or now()) // 60 * 60


def hour_of(ts: Optional[int] = None) -> int:
    return int(ts or now()) // 3600 * 3600


def day_of(ts: Optional[int] = None) -> int:
    """本地时区的当天 00:00。"""
    d = datetime.fromtimestamp(int(ts or now()))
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
    uptime = _i(payload.get("uptime"), None) if payload.get("uptime") is not None else None
    pmin = _f(payload.get("ping_min"))
    pavg = _f(payload.get("ping_avg"))
    pmax = _f(payload.get("ping_max"))

    def _run(conn):
        row = conn.execute(
            "SELECT players, max_players, samples, ping_min, ping_avg, ping_max "
            "FROM server_metric WHERE server_id=? AND minute=?", (sid, m)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO server_metric(server_id, minute, players, max_players, tps,"
                " mspt_avg, mspt_95, mspt_jitter, cpu, ram_used, ram_max, disk_free,"
                " uptime, ping_min, ping_avg, ping_max, samples)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)",
                (sid, m, players, max_players, tps, mspt, mspt95, jitter, cpu,
                 ram_used, ram_max, disk_free, uptime, pmin, pavg, pmax))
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
            " ping_min=?, ping_avg=?, ping_max=?, samples=?"
            " WHERE server_id=? AND minute=?",
            (max(int(row["players"] or 0), players),
             max(int(row["max_players"] or 0), max_players),
             tps if tps is not None else None,
             mspt, mspt95, jitter, cpu, ram_used, ram_max, disk_free, uptime,
             merged_min, merged_avg, merged_max, samples, sid, m))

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
# 写入：会话
# ======================================================================

def open_session(server_id: str, player_uuid: str, player_name: str,
                 join_address: str = "", ts: Optional[int] = None) -> Optional[int]:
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
            " join_address, first_session, created_at) VALUES(?,?,?,?,?,?,?)",
            (sid, uuid, name, start, str(join_address or ""), first, now()))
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


# ======================================================================
# 写入：击杀 / 地理 / 插件
# ======================================================================

def add_kill(server_id: str, killer_name: str, victim_name: str,
             killer_uuid: str = "", victim_uuid: str = "",
             ts: Optional[int] = None) -> None:
    sid = str(server_id or "")
    killer = str(killer_name or "").strip()
    victim = str(victim_name or "").strip()
    if not sid or not killer or not victim or killer == victim:
        return
    t = int(ts or now())

    def _run(conn):
        # 同一条死亡事件可能被重发（插件重连补发），按 (服务器, 时间, 双方) 去重
        dup = conn.execute(
            "SELECT 1 FROM kill WHERE server_id=? AND time=? AND killer_name=? AND victim_name=?"
            " LIMIT 1", (sid, t, killer, victim)).fetchone()
        if dup:
            return
        conn.execute(
            "INSERT INTO kill(server_id, time, killer_uuid, killer_name, victim_uuid, victim_name)"
            " VALUES(?,?,?,?,?,?)",
            (sid, t, str(killer_uuid or ""), killer, str(victim_uuid or ""), victim))

    _exec_write(_run)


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
                     ("ping_avg", "ping")):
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
            "ping_sum": 0.0, "ping_n": 0, "ping_max": None}


def _bucket_avg(total: float, count: int):
    return round(total / count, 3) if count else None


def _bucket_flush(conn, table: str, ts_col: str, buckets: Dict[Any, Dict[str, Any]]) -> int:
    for (server_id, ts), b in buckets.items():
        conn.execute(
            f"INSERT INTO {table}(server_id, {ts_col}, samples, players_avg,"
            " players_max, tps_avg, mspt_avg, cpu_avg, ram_avg, disk_free_avg,"
            " uptime_max, ping_avg, ping_max, online)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
            f" ON CONFLICT(server_id, {ts_col}) DO UPDATE SET samples=excluded.samples,"
            " players_avg=excluded.players_avg, players_max=excluded.players_max,"
            " tps_avg=excluded.tps_avg, mspt_avg=excluded.mspt_avg,"
            " cpu_avg=excluded.cpu_avg, ram_avg=excluded.ram_avg,"
            " disk_free_avg=excluded.disk_free_avg, uptime_max=excluded.uptime_max,"
            " ping_avg=excluded.ping_avg, ping_max=excluded.ping_max, online=excluded.online",
            (server_id, int(ts), b["samples"],
             _bucket_avg(b["players_sum"], b["samples"]), b["players_max"],
             _bucket_avg(b["tps_sum"], b["tps_n"]), _bucket_avg(b["mspt_sum"], b["mspt_n"]),
             _bucket_avg(b["cpu_sum"], b["cpu_n"]), _bucket_avg(b["ram_sum"], b["ram_n"]),
             _bucket_avg(b["disk_sum"], b["disk_n"]), b["uptime_max"],
             _bucket_avg(b["ping_sum"], b["ping_n"]), b["ping_max"],
             1 if b["samples"] else 0))
    return len(buckets)


_METRIC_COLS = ("server_id, minute, players, tps, mspt_avg, cpu, ram_used,"
                " disk_free, uptime, ping_avg, ping_max")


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
    """删过期的时间序列。会话/击杀不受保留期影响。"""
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
                "uptime": "uptime"}
    else:
        cols = {"tps": "tps_avg", "cpu": "cpu_avg", "ram": "ram_avg",
                "disk": "disk_free_avg", "ping": "ping_avg", "pingmax": "ping_max",
                "uptime": "uptime_max"}
    # mspt_avg 在分钟/小时/天三张表里同名，直接带出来给性能页用；
    # 以前这里没给，页面只能拿 TPS 反算，那个数不是服务端上报的原生指标。
    sql = (f"SELECT {ts_col} AS ts, {players_col} AS players,"
           f" {cols['tps']} AS tps, mspt_avg AS mspt, {cols['cpu']} AS cpu,"
           f" {cols['ram']} AS ram_used, {cols['disk']} AS disk_free,"
           f" {cols['ping']} AS ping_avg, {cols['pingmax']} AS ping_max,"
           f" {cols['uptime']} AS uptime"
           f" FROM {table} WHERE server_id=? AND {ts_col}>=? AND {ts_col}<=?"
           f" ORDER BY {ts_col}")
    return [dict(r) for r in conn.execute(sql, (server_id, since, until)).fetchall()]


def metric_series(server_id: str, since: int, until: Optional[int] = None,
                  bucket: str = "minute") -> List[Dict[str, Any]]:
    """按粒度取指标序列。bucket: minute / hour / day，自动选合适的表。"""
    until = int(until or now())
    if bucket == "minute" and until - since > 2 * 86400:
        bucket = "hour"
    if bucket == "hour" and until - since > 35 * 86400:
        bucket = "day"
    if bucket == "day":
        return _exec_read(lambda c: _series_from_metric(
            c, "server_metric_day", "day", server_id, day_of(since), day_of(until),
            players_col="players_avg"))
    if bucket == "hour":
        return _exec_read(lambda c: _series_from_metric(
            c, "server_metric_hour", "hour", server_id, hour_of(since), hour_of(until),
            players_col="players_avg"))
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


def low_tps_spikes(server_id: str, since: int, until: Optional[int] = None,
                   threshold: float = 15.0) -> int:
    until = int(until or now())

    def _run(conn):
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM server_metric WHERE server_id=? AND minute>=?"
            " AND minute<=? AND tps IS NOT NULL AND tps>0 AND tps<?",
            (server_id, since, until, threshold)).fetchone()
        return int(row["c"] if row else 0)

    return _exec_read(_run)


def averages(server_id: str, since: int, until: Optional[int] = None) -> Dict[str, Any]:
    until = int(until or now())

    def _run(conn):
        r = conn.execute(
            "SELECT AVG(players) AS players, AVG(tps) AS tps, AVG(mspt_avg) AS mspt,"
            " AVG(cpu) AS cpu, AVG(ram_used) AS ram, AVG(disk_free) AS disk,"
            " AVG(ping_avg) AS ping_avg, MIN(ping_min) AS ping_min, MAX(ping_max) AS ping_max,"
            " COUNT(*) AS samples FROM server_metric"
            " WHERE server_id=? AND minute>=? AND minute<=?",
            (server_id, since, until)).fetchone()
        return dict(r) if r else {}

    return _exec_read(_run) or {}


# ======================================================================
# 查询：会话聚合
# ======================================================================

def sessions_between(server_id: str, since: int, until: Optional[int] = None,
                     limit: int = 200000) -> List[Dict[str, Any]]:
    until = int(until or now())

    def _run(conn):
        rows = conn.execute(
            "SELECT * FROM player_session WHERE server_id=? AND start_ts>=? AND start_ts<=?"
            " ORDER BY start_ts LIMIT ?", (server_id, since, until, int(limit))).fetchall()
        return [dict(r) for r in rows]

    return _exec_read(_run) or []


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


def kill_counts(server_id: str, since: int, until: Optional[int] = None) -> Dict[str, int]:
    until = int(until or now())

    def _run(conn):
        r = conn.execute(
            "SELECT COUNT(*) AS kills FROM kill WHERE server_id=? AND time>=? AND time<=?",
            (server_id, since, until)).fetchone()
        return {"kills": int(r["kills"] if r else 0)}

    return _exec_read(_run) or {"kills": 0}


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


def join_address_daily(server_id: str, since: int, until: Optional[int] = None) -> Dict[str, Any]:
    until = int(until or now())
    rows = sessions_between(server_id, since, until, limit=200000)
    by_day: Dict[int, Dict[str, int]] = {}
    addresses: Dict[str, int] = {}
    for s in rows:
        addr = str(s.get("join_address") or "").strip().lower() or "未知"
        day = day_of(int(s["start_ts"]))
        by_day.setdefault(day, {})
        by_day[day][addr] = by_day[day].get(addr, 0) + 1
        addresses[addr] = addresses.get(addr, 0) + 1
    series = [{"day": d, "addresses": by_day[d]} for d in sorted(by_day)]
    ordered = sorted(addresses.items(), key=lambda kv: (-kv[1], kv[0]))
    return {"series": series, "addresses": [a for a, _ in ordered],
            "totals": dict(ordered)}


def geo_distribution(server_id: str, since: int = 0) -> List[Dict[str, Any]]:
    """按国家聚合玩家人数和 ping。国家取 player_geo 的最新值。"""
    def _run(conn):
        rows = conn.execute(
            "SELECT COALESCE(NULLIF(g.country,''),'未知') AS country,"
            " COUNT(DISTINCT s.player_uuid) AS players,"
            " AVG(s.ping_avg) AS ping_avg, MIN(s.ping_min) AS ping_min,"
            " MAX(s.ping_max) AS ping_max, MAX(s.start_ts) AS last_seen"
            " FROM player_session s LEFT JOIN player_geo g ON g.player_uuid=s.player_uuid"
            " WHERE s.server_id=? AND s.start_ts>=?"
            " GROUP BY COALESCE(NULLIF(g.country,''),'未知')"
            " ORDER BY players DESC", (server_id, int(since))).fetchall()
        return [dict(r) for r in rows]

    return _exec_read(_run) or []


def country_players(server_id: str, country: str, limit: int = 2000) -> List[Dict[str, Any]]:
    def _run(conn):
        rows = conn.execute(
            "SELECT s.player_uuid, s.player_name, MAX(s.start_ts) AS last_seen,"
            " AVG(s.ping_avg) AS ping_avg, MIN(s.ping_min) AS ping_min,"
            " MAX(s.ping_max) AS ping_max"
            " FROM player_session s LEFT JOIN player_geo g ON g.player_uuid=s.player_uuid"
            " WHERE s.server_id=? AND COALESCE(NULLIF(g.country,''),'未知')=?"
            " GROUP BY s.player_uuid, s.player_name ORDER BY last_seen DESC LIMIT ?",
            (server_id, country, int(limit))).fetchall()
        return [dict(r) for r in rows]

    return _exec_read(_run) or []


# ======================================================================
# 查询：玩家列表 / 活跃指数
# ======================================================================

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


def player_rows(server_id: str, since_activity: int,
                since_ping: int = 0) -> List[Dict[str, Any]]:
    """玩家列表的原始聚合：每玩家一行（供 Python 计算活跃指数/分页）。"""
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


def player_targets(server_id: str, since: int) -> Dict[str, Dict[str, Any]]:
    """玩家级目标（留存/群体用）：注册、最后在线、总时长、会话数、国家。"""
    rows = player_rows(server_id, since)
    geo = player_geo_map()
    return {
        str(r["player_uuid"]): {
            "uuid": r["player_uuid"],
            "name": r["player_name"],
            "sessions": int(r["sessions"] or 0),
            "playtime": int(r["playtime"] or 0),
            "afk": int(r["afk"] or 0),
            "first_seen": int(r["first_seen"] or 0),
            "last_seen": int(r["last_seen"] or 0),
            "country": (geo.get(str(r["player_uuid"])) or {}).get("country") or "",
            "province": (geo.get(str(r["player_uuid"])) or {}).get("province") or "",
            "ping_avg": r["ping_avg"],
            "ping_min": r["ping_min"],
            "ping_max": r["ping_max"],
        }
        for r in rows
    }


def session_lengths(server_id: str, since: int) -> List[int]:
    def _run(conn):
        rows = conn.execute(
            "SELECT playtime FROM player_session WHERE server_id=? AND start_ts>=?"
            " AND end_ts>0", (server_id, since)).fetchall()
        return [int(r["playtime"] or 0) for r in rows]

    return _exec_read(_run) or []
