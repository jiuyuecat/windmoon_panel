# -*- coding: utf-8 -*-
"""服务器数据 —— 统计接口。

契约见 `tmp/stats_contract.md`：

* 前缀 `/api/mc/admin/stats/*`，管理守卫按前缀生效，视图里不再鉴权；
* 统一 `common.ok(**fields)` / `common.fail(msg, code)`，时间一律 unix 秒；
* 按天/小时分桶统一用 `stats.day_of / stats.hour_of`（面板本地时区）；
* 「全部服务器」在 Python 里按服务器循环再合并，**不写 UNION 大 SQL**：
  players 求和，tps / cpu / ram / disk_free / ping 取各服有值项的平均，
  会话类指标按 `player_uuid` 去重后再合并。

数据源：`core/mc/stats.py`（统计库）、`core/mc/geo.py`（地理库状态）、
`core/mc/store.py`（服务器清单）。
"""

import datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from flask import request

from .. import geo, stats, store
from .common import fail, ok, page_args

# 活跃指数阈值 T（秒）与统计窗口：最近 3 周
ACTIVITY_THRESHOLD = 1800
ACTIVITY_WINDOW = 21 * 86400
# 指标缺口的判定阈值（秒），与 stats.uptime / downtime 内部保持一致
STALE_GAP = 180
# 概览/性能曲线一次最多返回多少个点（前端 SVG 撑不住更多）
MAX_POINTS = 720

# range 参数 -> 秒数；0 表示全部历史
# 「实时」不是真·秒级：指标表本来就是一分钟一行，窗口取最近 15 分钟，
# 前端在这一档上定时重拉（见 stats_perf.py 的 LIVE_MS）。
RANGE_SECONDS = {
    "realtime": 15 * 60,
    "1h": 3600,
    "12h": 12 * 3600,
    "24h": 24 * 3600,
    "7d": 7 * 86400,
    "30d": 30 * 86400,
    "all": 0,
}

# 序列里要在各服之间做平均的字段（players 单独求和）
SERIES_AVG_KEYS = ("tps", "mspt", "cpu", "ram_used", "disk_free", "ping_avg",
                    "uptime", "cpu_temp")

# 性能档位：hours -> 展示名
PERF_BLOCKS = ((24, "24h"), (24 * 7, "7d"), (24 * 30, "30d"))

# 会话列表一次最多返回多少条（洞察仍按全量算）
SESSION_LIMIT = 300


# ======================================================================
# 基础工具
# ======================================================================

def _servers() -> List[Dict[str, Any]]:
    return list(store.list_servers() or [])


def _server_names() -> Dict[str, str]:
    return {str(s.get("id")): str(s.get("name") or s.get("id")) for s in _servers()}


def _online_map() -> Dict[str, bool]:
    """按最后一条分钟指标判断在线（3 分钟内有数据就算在线）。"""
    now = stats.now()
    out: Dict[str, bool] = {}
    for sid in _server_names():
        row = _one("SELECT MAX(minute) AS m FROM server_metric WHERE server_id=?", (sid,))
        last = int((row or {}).get("m") or 0)
        out[sid] = bool(last and now - last <= STALE_GAP)
    return out


def _selected() -> Tuple[List[str], str]:
    """返回 (服务器 id 列表, 原始 server 参数)。all / 空 = 全部服务器。"""
    server = (request.args.get("server") or "all").strip()
    all_ids = [str(s.get("id")) for s in _servers()]
    if not server or server == "all":
        return all_ids, "all"
    return [server], server


def _range_arg(default: str = "24h") -> Tuple[int, int, str]:
    name = (request.args.get("range") or default).strip()
    if name not in RANGE_SECONDS:
        name = default
    span = RANGE_SECONDS[name]
    until = stats.now()
    since = 0 if not span else until - span
    return since, until, name


def _rows(sql: str, args: Sequence[Any] = ()) -> List[Dict[str, Any]]:
    with stats.connect() as conn:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]


def _one(sql: str, args: Sequence[Any] = ()) -> Optional[Dict[str, Any]]:
    rows = _rows(sql, args)
    return rows[0] if rows else None


def _in(sids: Sequence[str]) -> str:
    return ",".join("?" * len(sids))


def _avg(values: Iterable[float]) -> Optional[float]:
    vals = [float(v) for v in values if v is not None]
    if not vals:
        return None
    return round(sum(vals) / len(vals), 3)


def _ratio(part: int, total: int, digits: int = 1) -> Optional[float]:
    if not total:
        return None
    return round(part * 100.0 / total, digits)


def _day_label(ts: int) -> str:
    return datetime.datetime.fromtimestamp(int(ts)).strftime("%m-%d")


def _week_label(ts: int) -> str:
    return datetime.datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d")


def _thin(points: List[Dict[str, Any]], limit: int = MAX_POINTS) -> List[Dict[str, Any]]:
    """点太多就等距抽稀，保留首尾。"""
    total = len(points)
    if total <= limit:
        return points
    step = total / float(limit)
    out = [points[int(i * step)] for i in range(limit)]
    out[-1] = points[-1]
    return out


# ======================================================================
# 指标序列：跨服合并
# ======================================================================

def _series(sids: Sequence[str], since: int, until: int,
            bucket: str = "minute") -> List[Dict[str, Any]]:
    """按 ts 合并各服序列：players 求和，其余字段取有值项平均。"""
    acc: Dict[int, Dict[str, Any]] = {}
    for sid in sids:
        for row in stats.metric_series(sid, since, until, bucket) or []:
            ts = int(row.get("ts") or 0)
            slot = acc.setdefault(ts, {"players": 0, "vals": {}})
            slot["players"] += int(row.get("players") or 0)
            for key in SERIES_AVG_KEYS:
                val = row.get(key)
                if val is None:
                    continue
                slot["vals"].setdefault(key, []).append(float(val))
    out: List[Dict[str, Any]] = []
    for ts in sorted(acc):
        slot = acc[ts]
        item: Dict[str, Any] = {"ts": ts, "players": slot["players"]}
        for key in SERIES_AVG_KEYS:
            item[key] = _avg(slot["vals"].get(key) or [])
        out.append(item)
    return out


def _avg_of(points: Sequence[Dict[str, Any]], key: str) -> Optional[float]:
    return _avg([p.get(key) for p in points if p.get(key) is not None])


def _max_of(points: Sequence[Dict[str, Any]], key: str) -> Optional[float]:
    vals = [float(p[key]) for p in points if p.get(key) is not None]
    return round(max(vals), 3) if vals else None


def _min_of(points: Sequence[Dict[str, Any]], key: str) -> Optional[float]:
    vals = [float(p[key]) for p in points if p.get(key) is not None]
    return round(min(vals), 3) if vals else None


def _sample_count(sids: Sequence[str], since: int, until: int) -> int:
    if not sids:
        return 0
    row = _one("SELECT COUNT(*) AS c FROM server_metric WHERE server_id IN (%s)"
               " AND minute>=? AND minute<=?" % _in(sids), tuple(sids) + (since, until))
    return int((row or {}).get("c") or 0)


def _peak_sum(sids: Sequence[str], since: int, until: int) -> Dict[str, int]:
    """各服求和后的峰值：在合并序列里找 players 最大的一格。"""
    value, ts = 0, 0
    for item in _series(sids, since, until, "minute"):
        cur = int(item.get("players") or 0)
        if cur > value:
            value, ts = cur, int(item["ts"])
    return {"value": value, "ts": ts}


def _best_peak(sids: Sequence[str]) -> Dict[str, int]:
    """历史最高：单服取真峰值，多服把各服峰值相加（同一分钟未必同时达到）。"""
    value, ts = 0, 0
    for sid in sids:
        peak, when = stats.peak_players(sid) or (0, 0)
        if int(peak or 0) > 0:
            value += int(peak)
            ts = max(ts, int(when or 0))
    return {"value": value, "ts": ts}


def _low_tps(sids: Sequence[str], since: int, until: int) -> int:
    if not sids:
        return 0
    row = _one("SELECT COUNT(*) AS c FROM server_metric WHERE server_id IN (%s)"
               " AND minute>=? AND minute<=? AND tps IS NOT NULL AND tps>0 AND tps<15" % _in(sids),
               tuple(sids) + (since, until))
    return int((row or {}).get("c") or 0)


def _downtime(sids: Sequence[str], since: int, until: int) -> Optional[int]:
    """区间停机时长；样本少于 2 条时按契约给 null。"""
    if not sids or _sample_count(sids, since, until) < 2:
        return None
    return sum(int(stats.downtime(sid, since, until) or 0) for sid in sids)


def _latest(sids: Sequence[str]) -> Dict[str, Any]:
    """当前状态：取各服最后一条分钟指标。"""
    avgs: Dict[str, List[float]] = {k: [] for k in
                                    ("tps", "mspt_avg", "cpu", "ram_used", "disk_free",
                                     "ping_avg", "ping_min", "ping_max", "cpu_temp")}
    players = max_players = ram_max = 0
    uptime = 0
    last_ts = 0
    for sid in sids:
        row = _one("SELECT * FROM server_metric WHERE server_id=? ORDER BY minute DESC LIMIT 1",
                   (sid,))
        if not row:
            continue
        players += int(row.get("players") or 0)
        max_players += int(row.get("max_players") or 0)
        ram_max += int(row.get("ram_max") or 0)
        last_ts = max(last_ts, int(row.get("minute") or 0))
        for key in avgs:
            val = row.get(key)
            if val is not None:
                avgs[key].append(float(val))
        uptime = max(uptime, int(stats.uptime(sid) or 0))
    now = stats.now()
    out: Dict[str, Any] = {
        "uptime": uptime,
        "players": players,
        "max_players": max_players,
        "ram_max": ram_max or None,
        "last_ts": last_ts,
        "stale": bool(not last_ts or now - last_ts > STALE_GAP),
    }
    for key, vals in avgs.items():
        out[key] = _avg(vals)
    return out


# ======================================================================
# 会话：跨服合并（按 player_uuid 去重）
# ======================================================================

def _sessions(sids: Sequence[str], since: int, until: int) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for sid in sids:
        for row in stats.sessions_between(sid, since, until) or []:
            item = dict(row)
            item["_server"] = sid
            rows.append(item)
    rows.sort(key=lambda r: int(r.get("start_ts") or 0))
    return rows


def _clip_playtime(row: Dict[str, Any], since: int, until: int) -> int:
    start = int(row.get("start_ts") or 0)
    end = int(row.get("end_ts") or 0) or until
    return max(0, min(end, until) - max(start, since))


def _session_facts(sids: Sequence[str], since: int, until: int) -> Dict[str, Any]:
    """区间内会话类指标，跨服按 (uuid, 开始时间) 去重。"""
    rows = _sessions(sids, since, until)
    uuids, new_uuids, seen = set(), set(), set()
    playtime = afk = 0
    lengths: List[int] = []
    for row in rows:
        uuid = str(row.get("player_uuid") or "")
        key = (uuid or str(row.get("player_name") or ""), int(row.get("start_ts") or 0))
        if key in seen:
            continue
        seen.add(key)
        if uuid:
            uuids.add(uuid)
            if int(row.get("first_session") or 0) == 1:
                new_uuids.add(uuid)
        playtime += _clip_playtime(row, since, until)
        afk += int(row.get("afk") or 0)
        if int(row.get("end_ts") or 0) > 0:
            lengths.append(int(row.get("playtime") or 0))
    return {
        "rows": rows,
        "sessions": len(seen),
        "unique_players": len(uuids),
        "new_players": len(new_uuids),
        "playtime": playtime,
        "afk": afk,
        "lengths": lengths,
    }


def _retention_rate(rows: Sequence[Dict[str, Any]], since: int, until: int) -> Optional[float]:
    """留存率：窗口内新玩家中，窗口后半段还有会话的比例（%）。"""
    if until <= since:
        return None
    mid = since + (until - since) / 2.0
    new_uuids, later = set(), set()
    for row in rows:
        uuid = str(row.get("player_uuid") or "")
        if not uuid:
            continue
        if int(row.get("first_session") or 0) == 1:
            new_uuids.add(uuid)
        if int(row.get("start_ts") or 0) >= mid:
            later.add(uuid)
    if not new_uuids:
        return None
    return round(len(new_uuids & later) * 100.0 / len(new_uuids), 1)


def _distinct_players(sids: Sequence[str], since: int = 0,
                      until: Optional[int] = None) -> int:
    if not sids:
        return 0
    until = int(until or stats.now())
    row = _one("SELECT COUNT(DISTINCT player_uuid) AS c FROM player_session"
               " WHERE server_id IN (%s) AND player_uuid<>'' AND start_ts>=? AND start_ts<=?"
               % _in(sids), tuple(sids) + (int(since), until))
    return int((row or {}).get("c") or 0)


def _activity_playtimes(sids: Sequence[str]) -> Dict[str, List[int]]:
    """最近 3 周每段会话时长，跨服合并后算活跃指数。"""
    since = stats.now() - ACTIVITY_WINDOW
    out: Dict[str, List[int]] = {}
    for sid in sids:
        for uuid, pts in (stats.recent_playtimes(sid, since) or {}).items():
            out.setdefault(str(uuid), []).extend([int(x or 0) for x in (pts or [])])
    return out


def _player_rows_merged(sids: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """玩家级聚合（跨服合并）：会话数/时长/afk/首末在线/最近 30 天延迟。"""
    since_ping = stats.now() - 30 * 86400
    out: Dict[str, Dict[str, Any]] = {}
    for sid in sids:
        for row in stats.player_rows(sid, 0, since_ping) or []:
            uuid = str(row.get("player_uuid") or "")
            if not uuid:
                continue
            item = out.setdefault(uuid, {
                "uuid": uuid, "name": "", "sessions": 0, "playtime": 0, "afk": 0,
                "first_seen": 0, "last_seen": 0,
                "ping_avg": [], "ping_min": [], "ping_max": [],
            })
            name = str(row.get("player_name") or "")
            if name:
                item["name"] = name
            item["sessions"] += int(row.get("sessions") or 0)
            item["playtime"] += int(row.get("playtime") or 0)
            item["afk"] += int(row.get("afk") or 0)
            first = int(row.get("first_seen") or 0)
            last = int(row.get("last_seen") or 0)
            item["first_seen"] = first if not item["first_seen"] else min(item["first_seen"], first)
            item["last_seen"] = max(item["last_seen"], last)
            if row.get("ping_avg") is not None:
                item["ping_avg"].append(float(row["ping_avg"]))
            if row.get("ping_min") is not None:
                item["ping_min"].append(float(row["ping_min"]))
            if row.get("ping_max") is not None:
                item["ping_max"].append(float(row["ping_max"]))
    for item in out.values():
        item["ping_avg"] = _avg(item["ping_avg"])
        item["ping_min"] = _min_of([{"v": v} for v in item["ping_min"]], "v")
        item["ping_max"] = _max_of([{"v": v} for v in item["ping_max"]], "v")
    return out


def _index(uuid: str, plays: Dict[str, List[int]]) -> float:
    return float(stats.activity_index(plays.get(uuid) or [], ACTIVITY_THRESHOLD))


# ======================================================================
# /meta
# ======================================================================

def api_meta():
    """服务器清单 + 数据起点 + 地理库状态。"""
    online = _online_map()
    servers = []
    for s in _servers():
        sid = str(s.get("id"))
        servers.append({"id": sid, "name": s.get("name") or sid,
                        "online": bool(online.get(sid))})
    since_row = _one("SELECT MIN(minute) AS m FROM server_metric")
    data_since = int((since_row or {}).get("m") or 0) or None
    ready = bool(geo.available())
    if not ready:
        # 首次访问顺手起一个后台下载线程，页面据此显示「下载中」
        try:
            geo.ensure_download(block=False)
        except Exception:       # 下载失败不影响其它数据
            pass
    return ok(servers=servers, data_since=data_since, geo_ready=ready)


# ======================================================================
# /overview
# ======================================================================

def _last7(sids: Sequence[str]) -> Dict[str, Any]:
    now = stats.now()
    since = now - 7 * 86400
    facts = _session_facts(sids, since, now)
    points = _series(sids, since, now, "hour")
    return {
        "unique_players": facts["unique_players"],
        "unique_per_day": round(facts["unique_players"] / 7.0, 1),
        "new_players": facts["new_players"],
        "retention": _retention_rate(facts["rows"], since, now),
        "avg_tps": _avg_of(points, "tps"),
        "downtime": _downtime(sids, since, now),
    }


def _overview_numbers(sids: Sequence[str], since: int, until: int,
                      latest: Dict[str, Any]) -> Dict[str, Any]:
    facts = _session_facts(sids, since, until)
    plays = _activity_playtimes(sids)
    regular = sum(1 for uuid in plays if _index(uuid, plays) >= 2.0)
    playtime = facts["playtime"]
    sessions = facts["sessions"]
    return {
        "uptime": latest.get("uptime") or 0,
        "total_players": _distinct_players(sids),
        "regular_players": regular,
        "online": 0 if latest.get("stale") else latest.get("players") or 0,
        "max_players": latest.get("max_players") or 0,
        "last_peak": _peak_sum(sids, stats.now() - 48 * 3600, stats.now()),
        "best_peak": _best_peak(sids),
        "playtime": playtime,
        "playtime_per_player": round(playtime / facts["unique_players"]) if facts["unique_players"] else None,
        "avg_session": round(playtime / sessions) if sessions else None,
        "sessions": sessions,
    }


def _week_compare(sids: Sequence[str]) -> Dict[str, Any]:
    """本周 vs 上周（周一 00:00 起算）。"""
    now = stats.now()
    today = stats.day_of(now)
    weekday = datetime.datetime.fromtimestamp(today).weekday()
    cur_start = today - weekday * 86400
    prev_start = cur_start - 7 * 86400
    cur = _session_facts(sids, cur_start, now)
    prev = _session_facts(sids, prev_start, cur_start)
    cur_points = _series(sids, cur_start, now, "hour")
    prev_points = _series(sids, prev_start, cur_start, "hour")

    def _row(label: str, prev_val: Any, cur_val: Any, digits: int = 0) -> Dict[str, Any]:
        p = None if prev_val is None else round(float(prev_val), digits)
        c = None if cur_val is None else round(float(cur_val), digits)
        delta = None if (p is None or c is None) else round(c - p, digits)
        pct = None if not p else round((c - p) * 100.0 / p, 1)
        return {"label": label, "prev": p, "cur": c, "delta": delta, "delta_pct": pct}

    rows = [
        _row("上线玩家数", prev["unique_players"], cur["unique_players"]),
        _row("新增玩家", prev["new_players"], cur["new_players"]),
        _row("游戏时长", prev["playtime"], cur["playtime"]),
        _row("上线次数", prev["sessions"], cur["sessions"]),
        _row("平均延迟", _avg_of(prev_points, "ping_avg") or 0,
             _avg_of(cur_points, "ping_avg") or 0, 1),
    ]
    return {
        "current": {"start": cur_start, "end": now},
        "previous": {"start": prev_start, "end": cur_start},
        "rows": rows,
    }


def api_overview():
    sids, _server = _selected()
    since, until, range_name = _range_arg("24h")
    points = _series(sids, since, until)
    return ok(
        range=range_name,
        series=[{"ts": p["ts"], "players": p["players"], "tps": p["tps"]}
                for p in _thin(points)],
        last7=_last7(sids),
        numbers=_overview_numbers(sids, since, until, _latest(sids)),
        weeks=_week_compare(sids),
    )


# ======================================================================
# /activity
# ======================================================================

def _day_buckets(rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    buckets: Dict[int, Dict[str, Any]] = {}
    for row in rows:
        day = stats.day_of(int(row.get("start_ts") or 0))
        slot = buckets.setdefault(day, {"uuids": set(), "playtime": 0, "sessions": 0})
        uuid = str(row.get("player_uuid") or "")
        if uuid:
            slot["uuids"].add(uuid)
        slot["playtime"] += int(row.get("playtime") or 0)
        slot["sessions"] += 1
    return [{"day": day, "unique_players": len(buckets[day]["uuids"]),
             "playtime": buckets[day]["playtime"], "sessions": buckets[day]["sessions"]}
            for day in sorted(buckets)]


def _hour_buckets(rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    buckets: Dict[int, Dict[str, Any]] = {}
    for row in rows:
        hour = datetime.datetime.fromtimestamp(int(row.get("start_ts") or 0)).hour
        slot = buckets.setdefault(hour, {"uuids": set(), "playtime": 0, "sessions": 0})
        uuid = str(row.get("player_uuid") or "")
        if uuid:
            slot["uuids"].add(uuid)
        slot["playtime"] += int(row.get("playtime") or 0)
        slot["sessions"] += 1
    return [{"hour": h, "unique_players": len(buckets[h]["uuids"]),
             "playtime": buckets[h]["playtime"], "sessions": buckets[h]["sessions"]}
            for h in sorted(buckets)]


def _activity_block(sids: Sequence[str], seconds: int) -> Dict[str, Any]:
    now = stats.now()
    since = now - seconds
    facts = _session_facts(sids, since, now)
    days = max(1.0, seconds / 86400.0)
    return {
        "unique_players": facts["unique_players"],
        "unique_per_day": round(facts["unique_players"] / days, 1),
        "new_players": facts["new_players"],
        "new_per_day": round(facts["new_players"] / days, 1),
        "retention": _retention_rate(facts["rows"], since, now),
        "playtime": facts["playtime"],
        "playtime_per_day": round(facts["playtime"] / days),
        "avg_session": round(facts["playtime"] / facts["sessions"]) if facts["sessions"] else None,
        "sessions": facts["sessions"],
    }


def _activity_insights(sids: Sequence[str], since: int, until: int,
                       rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """首次进服时的在线人数、首次会话时长、独自进服次数。

    在线人数用小时聚合的 players（分钟级数据在长窗口里取不到），
    所以这里算的是「进服那一小时的平均在线」。
    """
    hour_players = {int(p["ts"]): float(p["players"] or 0)
                    for p in _series(sids, since, until, "hour")}
    join_online: List[float] = []
    first_lengths: List[int] = []
    lone = lone_new = 0
    for row in rows:
        start = int(row.get("start_ts") or 0)
        online = hour_players.get(stats.hour_of(start))
        is_new = int(row.get("first_session") or 0) == 1
        if online is not None and 0 < online <= 1.5:
            lone += 1
            if is_new:
                lone_new += 1
        if is_new:
            if online is not None:
                join_online.append(online)
            if int(row.get("end_ts") or 0) > 0:
                first_lengths.append(int(row.get("playtime") or 0))
    first_lengths.sort()
    median = None
    if first_lengths:
        half = len(first_lengths) // 2
        median = first_lengths[half] if len(first_lengths) % 2 else \
            int((first_lengths[half - 1] + first_lengths[half]) / 2)
    return {
        "first_join_online_avg": _avg(join_online),
        "first_session_avg": _avg(first_lengths),
        "first_session_median": median,
        "lone_joins": lone,
        "lone_new_joins": lone_new,
    }


def api_activity():
    sids, _server = _selected()
    view = (request.args.get("view") or "day").strip()
    since, until, range_name = _range_arg("30d")
    facts = _session_facts(sids, since, until)
    rows = facts["rows"]

    if view == "hour":
        series: List[Dict[str, Any]] = _hour_buckets(rows)
    elif view == "calendar":
        series = [{"ts": b["day"], "value": b["unique_players"]}
                  for b in _day_buckets(rows)]
    elif view == "punch":
        cells: Dict[Tuple[int, int], int] = {}
        for row in rows:
            stamp = datetime.datetime.fromtimestamp(int(row.get("start_ts") or 0))
            key = (stamp.weekday(), stamp.hour)
            cells[key] = cells.get(key, 0) + 1
        series = [{"weekday": k[0], "hour": k[1], "count": v}
                  for k, v in sorted(cells.items())]
    else:
        view = "day"
        series = _day_buckets(rows)

    return ok(
        view=view,
        range=range_name,
        series=series,
        numbers={
            "30d": _activity_block(sids, 30 * 86400),
            "7d": _activity_block(sids, 7 * 86400),
            "24h": _activity_block(sids, 86400),
        },
        insights=_activity_insights(sids, since, until, rows),
    )


# ======================================================================
# /players
# ======================================================================

def _players_base(sids: Sequence[str]) -> Dict[str, Any]:
    groups = list(stats.ACTIVITY_GROUPS)
    plays = _activity_playtimes(sids)
    rows_map = _player_rows_merged(sids)
    current = {str(i): 0 for i in range(len(groups))}
    for uuid in plays:
        current[str(stats.activity_group(_index(uuid, plays)))] += 1

    # 最近 8 周：每周按「当周会话时长」重算一次活跃指数
    now = stats.now()
    today = stats.day_of(now)
    weekday = datetime.datetime.fromtimestamp(today).weekday()
    week_start = today - weekday * 86400
    development = []
    for back in range(8, 0, -1):
        start = week_start - (back - 1) * 7 * 86400
        end = start + 7 * 86400
        per: Dict[str, List[int]] = {}
        for sid in sids:
            for row in stats.sessions_between(sid, start, end) or []:
                uuid = str(row.get("player_uuid") or "")
                if uuid:
                    per.setdefault(uuid, []).append(_clip_playtime(row, start, end))
        bucket = {str(i): 0 for i in range(len(groups))}
        for uuid, pts in per.items():
            bucket[str(stats.activity_group(stats.activity_index(pts, ACTIVITY_THRESHOLD)))] += 1
        development.append({"week": _week_label(start), "groups": bucket})

    total = len(rows_map)
    playtime = sum(r["playtime"] for r in rows_map.values())
    afk = sum(r["afk"] for r in rows_map.values())
    sessions = sum(r["sessions"] for r in rows_map.values())
    regular = [r for uuid, r in rows_map.items() if _index(uuid, plays) >= 2.0]
    reg_playtime = sum(r["playtime"] for r in regular)
    reg_afk = sum(r["afk"] for r in regular)
    reg_sessions = sum(r["sessions"] for r in regular)

    trends = {
        "total": total,
        "regular": len(regular),
        "playtime_avg": round(playtime / total) if total else None,
        "afk_pct": _ratio(afk, playtime),
        "regular_playtime_avg": round(reg_playtime / len(regular)) if regular else None,
        "regular_avg_session": round(reg_playtime / reg_sessions) if reg_sessions else None,
        "regular_afk_pct": _ratio(reg_afk, reg_playtime),
    }

    # 新玩家 -> 普通玩家；曾经普通 -> 最近一周没上线
    recent = now - ACTIVITY_WINDOW
    new_uuids = {u for u, r in rows_map.items() if r["first_seen"] >= recent}
    new_regular = sum(1 for u in new_uuids if _index(u, plays) >= 2.0)
    prev_act, cur_act = set(), set()
    for sid in sids:
        for row in stats.sessions_between(sid, now - ACTIVITY_WINDOW, now - 7 * 86400) or []:
            prev_act.add(str(row.get("player_uuid") or ""))
        for row in stats.sessions_between(sid, now - 7 * 86400, now) or []:
            cur_act.add(str(row.get("player_uuid") or ""))
    prev_regular = {u for u in prev_act if u and _index(u, plays) >= 2.0}
    lost = len(prev_regular - cur_act)

    return ok(
        development=development,
        current=current,
        trends=trends,
        insights={"new_to_regular": new_regular, "regular_to_inactive": lost},
        groups=groups,
    )


def _players_list(sids: Sequence[str]) -> Dict[str, Any]:
    args = page_args(default_limit=50, max_limit=200)
    keyword = str(args["keyword"] or "").strip().lower()
    rows_map = _player_rows_merged(sids)
    plays = _activity_playtimes(sids)
    geo_map = stats.player_geo_map() or {}
    items = []
    for uuid, row in rows_map.items():
        name = row["name"] or ""
        if keyword and keyword not in name.lower() and keyword not in uuid.lower():
            continue
        idx = round(_index(uuid, plays), 3)
        items.append({
            "uuid": uuid,
            "name": name or uuid[:8],
            "activity_index": idx,
            "activity_group": stats.activity_group(idx),
            "playtime": row["playtime"],
            "sessions": row["sessions"],
            "registered": row["first_seen"],
            "last_seen": row["last_seen"],
            "province": _player_province(geo_map, uuid),
            "ping_avg": row["ping_avg"],
            "ping_min": row["ping_min"],
            "ping_max": row["ping_max"],
        })
    items.sort(key=lambda x: (-x["activity_index"], -x["playtime"]))
    total = len(items)
    limit = int(args["limit"])
    offset = max(0, (int(args["page"]) - 1) * limit)
    return ok(items=items[offset:offset + limit], total=total,
              page=int(args["page"]), limit=limit,
              groups=list(stats.ACTIVITY_GROUPS))


def _players_joinaddr(sids: Sequence[str]) -> Dict[str, Any]:
    since, until, range_name = _range_arg("30d")
    by_day: Dict[int, Dict[str, int]] = {}
    totals: Dict[str, int] = {}
    for row in _sessions(sids, since, until):
        addr = str(row.get("join_address") or "").strip().lower() or "未知"
        day = stats.day_of(int(row.get("start_ts") or 0))
        by_day.setdefault(day, {})
        by_day[day][addr] = by_day[day].get(addr, 0) + 1
        totals[addr] = totals.get(addr, 0) + 1
    ordered = sorted(totals.items(), key=lambda kv: (-kv[1], kv[0]))
    return ok(
        range=range_name,
        series=[{"day": d, "addresses": by_day[d]} for d in sorted(by_day)],
        addresses=[a for a, _ in ordered],
        totals=dict(ordered),
    )


# 省级行政区：ip2region 给的是「广西」「广东省」这类写法，先归一成省名全称，
# 再落进地图 key（前端 SC.PROVINCE_KEY 认全称）。不属于中国的地址一律算
# 「未知」—— 地图只有中国，硬塞进省份列表会把海外玩家标成一个不存在的省。
_PROVINCE_ALIASES = {
    "广西": "广西壮族自治区", "广西壮族": "广西壮族自治区",
    "内蒙古": "内蒙古自治区",
    "西藏": "西藏自治区",
    "宁夏": "宁夏回族自治区", "宁夏回族": "宁夏回族自治区",
    "新疆": "新疆维吾尔自治区", "新疆维吾尔": "新疆维吾尔自治区",
    "香港": "香港特别行政区", "香港岛": "香港特别行政区",
    "澳门": "澳门特别行政区",
}

_CN_PROVINCES = frozenset((
    "北京市", "天津市", "河北省", "山西省", "内蒙古自治区", "辽宁省",
    "吉林省", "黑龙江省", "上海市", "江苏省", "浙江省", "安徽省",
    "福建省", "江西省", "山东省", "河南省", "湖北省", "湖南省",
    "广东省", "广西壮族自治区", "海南省", "重庆市", "四川省", "贵州省",
    "云南省", "西藏自治区", "陕西省", "甘肃省", "青海省", "宁夏回族自治区",
    "新疆维吾尔自治区", "台湾省", "香港特别行政区", "澳门特别行政区",
))


def _province_name(raw: Any) -> str:
    """省份名归一化：认不出来的（海外、空、0）统一叫「未知」。"""
    s = str(raw or "").strip()
    if not s or s in ("0", "未知"):
        return "未知"
    s = _PROVINCE_ALIASES.get(s, s)
    if s not in _CN_PROVINCES:
        for suffix in ("省", "市", "自治区"):
            if s + suffix in _CN_PROVINCES:
                s = s + suffix
                break
    return s if s in _CN_PROVINCES else "未知"


def _ping_num(v) -> Optional[float]:
    return None if v is None else round(float(v), 1)


def _player_province(geo_map: Dict[str, Dict[str, str]], uuid: str) -> str:
    return _province_name((geo_map.get(uuid) or {}).get("province"))


def _province_buckets(sids: Sequence[str]):
    """按归一化省份聚合玩家：人数、平均/最小/最大延迟、最后在线。

    返回 (buckets, rows_map)：明细模式也要用同一套「该玩家算哪个省」的判定。
    """
    rows_map = _player_rows_merged(sids)
    geo_map = stats.player_geo_map() or {}
    buckets: Dict[str, Dict[str, Any]] = {}
    for uuid, row in rows_map.items():
        province = _player_province(geo_map, uuid)
        b = buckets.setdefault(province, {
            "province": province, "players": 0,
            "_pings": [], "ping_min": None, "ping_max": None, "last_seen": 0,
        })
        b["players"] += 1
        if row.get("ping_avg") is not None:
            b["_pings"].append(float(row["ping_avg"]))
        if row.get("ping_min") is not None:
            v = float(row["ping_min"])
            b["ping_min"] = v if b["ping_min"] is None else min(b["ping_min"], v)
        if row.get("ping_max") is not None:
            v = float(row["ping_max"])
            b["ping_max"] = v if b["ping_max"] is None else max(b["ping_max"], v)
        b["last_seen"] = max(int(b["last_seen"]), int(row.get("last_seen") or 0))
    out = []
    for b in buckets.values():
        pings = b.pop("_pings")
        b["ping_avg"] = round(sum(pings) / len(pings), 1) if pings else None
        b["ping_min"] = _ping_num(b["ping_min"])
        b["ping_max"] = _ping_num(b["ping_max"])
        out.append(b)
    # 人多的省排前面，「未知」永远垫底 —— 它不是省份，不该混在中间
    out.sort(key=lambda b: (b["province"] == "未知", -b["players"], b["province"]))
    return out, rows_map


# ----------------------------------------------------------------------
# 会话页（玩家数据 → 玩家会话）
# ----------------------------------------------------------------------

def _sessions_tab(sids: Sequence[str]) -> Dict[str, Any]:
    """会话日历 + 会话列表 + 区间洞察。

    参数：
      day      指定某一天（本地日 0 点时间戳），给了就只算这一天，日历高亮它
      since    自定义区间起点（配合 until）
      until    自定义区间终点
    都不给时默认「今天」。

    为什么日历和列表分两个区间：日历要一整月（好看清哪天人多），
    列表要精确到某一天（一屏能看完）。
    """
    now = stats.now()
    today = stats.day_of(now)

    month_arg = str(request.args.get("month") or "").strip()
    month_start = stats.day_of(int(month_arg)) if month_arg.isdigit() else today
    # 日历固定展示 month 所在整月（周一起始）
    d0 = datetime.datetime.fromtimestamp(month_start)
    first = d0.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if first.month == 12:
        nxt = first.replace(year=first.year + 1, month=1)
    else:
        nxt = first.replace(month=first.month + 1)
    cal_since = int(first.timestamp())
    cal_until = int(nxt.timestamp())

    day_arg = str(request.args.get("day") or "").strip()
    if day_arg.isdigit():
        sel_since = stats.day_of(int(day_arg))
        sel_until = sel_since + 86400
    else:
        sel_since, sel_until = cal_since, cal_until

    # ---- 日历：每天几个会话、几个人、多少时长 ----
    days: Dict[int, Dict[str, Any]] = {}
    for row in _sessions(sids, cal_since, cal_until):
        day = stats.day_of(int(row.get("start_ts") or 0))
        slot = days.setdefault(day, {"day": day, "sessions": 0, "players": set(),
                                     "playtime": 0, "afk": 0})
        slot["sessions"] += 1
        uuid = str(row.get("player_uuid") or "")
        if uuid:
            slot["players"].add(uuid)
        slot["playtime"] += _clip_playtime(row, cal_since, cal_until)
        slot["afk"] += int(row.get("afk") or 0)
    calendar = []
    for day in sorted(days):
        slot = days[day]
        calendar.append({
            "day": day,
            "sessions": slot["sessions"],
            "players": len(slot["players"]),
            "playtime": slot["playtime"],
            "afk": slot["afk"],
        })

    # ---- 选中区间的会话列表 ----
    names = _server_names()
    rows = _sessions(sids, sel_since, sel_until)
    seen = set()
    items = []
    world_time: Dict[str, int] = {}
    playtime = afk = 0
    players = set()
    new_uuids = set()
    for row in rows:
        uuid = str(row.get("player_uuid") or "")
        key = (uuid or str(row.get("player_name") or ""), int(row.get("start_ts") or 0))
        if key in seen:
            continue
        seen.add(key)
        dur = _clip_playtime(row, sel_since, sel_until)
        world = str(row.get("world") or "").strip() or "未知"
        world_time[world] = world_time.get(world, 0) + dur
        playtime += dur
        afk += int(row.get("afk") or 0)
        if uuid:
            players.add(uuid)
        # first_session = 这段会话是「这个人在这台服的第一段」，也就是「新来的」。
        # 按 uuid 去重：同一个人在两台服各算一次新，这里只算一个人。
        if uuid and int(row.get("first_session") or 0) == 1:
            new_uuids.add(uuid)
        items.append({
            "uuid": uuid,
            "name": str(row.get("player_name") or "") or (uuid[:8] if uuid else "（未知玩家）"),
            "server_id": str(row.get("_server") or ""),
            "server_name": names.get(str(row.get("_server") or ""), ""),
            "start": int(row.get("start_ts") or 0),
            "end": int(row.get("end_ts") or 0),
            "duration": dur,
            "afk": int(row.get("afk") or 0),
            "world": world,
        })
    items.sort(key=lambda x: -x["start"])

    # ---- 洞察：区间总在线时间 vs 会话时长之和 ----
    span = max(0, sel_until - sel_since)
    # 多服时各服时长直接相加会超过区间长度（10 台服各在线一整天就是 10 天）。
    # 分母跟着一起放大：N 台服在区间内最多能有 N × span 秒。
    uptime_sum = 0
    for sid in sids:
        uptime_sum += _uptime_in_span(sid, sel_since, sel_until)
    uptime_cap = span * max(1, len(sids))

    # ---- 当天上线的玩家按活跃档分组 ----
    # 活跃指数是「最近三周每段会话时长」算出来的，跟日期无关；所以这里回答的是
    # 「今天来的这些人，各自处在什么档」，不是「今天表现算什么档」。
    plays = _activity_playtimes(sids)
    groups = [0] * len(stats.ACTIVITY_GROUPS)
    for uuid in players:
        groups[stats.activity_group(_index(uuid, plays))] += 1

    return ok(
        calendar=calendar,
        month=cal_since,
        # 大服一天能有几千条会话，全塞进响应会把浏览器卡住：截断并告诉前端
        # 还有多少条没显示。洞察里的数字仍是全量的，不受截断影响。
        sessions=items[:SESSION_LIMIT],
        total=len(items),
        truncated=max(0, len(items) - SESSION_LIMIT),
        insights={
            "players": len(players),
            "sessions": len(items),
            "new_players": len(new_uuids),
            "playtime": playtime,
            "avg_playtime": round(playtime / len(players)) if players else None,
            "afk": afk,
            "afk_pct": _ratio(afk, playtime),
            "uptime": uptime_sum,
            "span": span,
            "servers": len(sids),
            "uptime_pct": (round(uptime_sum * 100.0 / uptime_cap, 2)
                           if uptime_cap else None),
            "groups": groups,
            "group_names": stats.ACTIVITY_GROUPS,
        },
        worlds=[{"world": w, "playtime": t}
                for w, t in sorted(world_time.items(), key=lambda kv: -kv[1])],
        selected={"since": sel_since, "until": sel_until},
    )


def _uptime_in_span(server_id: str, since: int, until: int) -> int:
    """区间内服务器有上报的总秒数（按分钟指标断档估算，和停机时长同口径）。"""
    if until <= since:
        return 0
    rows = _rows(
        "SELECT minute FROM server_metric WHERE server_id=? AND minute>=? AND minute<=?"
        " ORDER BY minute", (server_id, since, until))
    if not rows:
        return 0
    total = 0
    prev = None
    for row in rows:
        m = int(row.get("minute") or 0)
        if prev is not None:
            gap = m - prev
            # 60 秒一跳是正常；超过 180 秒说明中间断了，扣掉断档
            if gap <= 180:
                total += gap
            else:
                total += 60
        prev = m
    return total + 60 if prev is not None else 0


def _players_geo(sids: Sequence[str]) -> Dict[str, Any]:
    # 明细模式：前端传的是归一化后的省名全称，但也让它对简称幂等
    # （「广西」和「广西壮族自治区」命中同一条），省得接口对拼法敏感。
    # 空参数是「看汇总」，不能直接过 _province_name —— 它会把空串归成「未知」。
    raw = str(request.args.get("province") or "").strip()
    province = _province_name(raw) if raw else ""
    ready = bool(geo.available())
    if province:
        rows_map = _player_rows_merged(sids)
        geo_map = stats.player_geo_map() or {}
        plays = _activity_playtimes(sids)
        players = []
        for uuid, row in rows_map.items():
            if _player_province(geo_map, uuid) != province:
                continue
            idx = round(_index(uuid, plays), 3)
            players.append({
                "uuid": uuid,
                "name": row["name"] or uuid[:8],
                "playtime": row["playtime"],
                "sessions": row["sessions"],
                "registered": row["first_seen"],
                "last_seen": row["last_seen"],
                "activity_index": idx,
                "activity_group": stats.activity_group(idx),
                "ping_avg": row["ping_avg"],
                "ping_min": row["ping_min"],
                "ping_max": row["ping_max"],
            })
        players.sort(key=lambda p: -p["playtime"])
        return ok(province=province, players=players, total=len(players),
                  geo_ready=ready)
    provinces, _rows = _province_buckets(sids)
    known = sum(p["players"] for p in provinces if p["province"] != "未知")
    return ok(provinces=provinces, geo_ready=ready,
              resolved=known, total=sum(p["players"] for p in provinces))


def api_players():
    sids, _server = _selected()
    tab = (request.args.get("tab") or "base").strip()
    if tab == "base":
        return _players_base(sids)
    if tab == "list":
        return _players_list(sids)
    if tab == "joinaddr":
        return _players_joinaddr(sids)
    if tab == "geo":
        return _players_geo(sids)
    if tab == "sessions":
        return _sessions_tab(sids)
    return fail("未知的统计标签页：%s" % tab)


# ======================================================================
# /performance
# ======================================================================

def _perf_block(sids: Sequence[str], hours: int) -> Dict[str, Any]:
    until = stats.now()
    since = until - hours * 3600
    points = _series(sids, since, until)
    return {
        "players_avg": _avg_of(points, "players"),
        "players_max": _max_of(points, "players"),
        "tps_avg": _avg_of(points, "tps"),
        "tps_min": _min_of(points, "tps"),
        "cpu_avg": _avg_of(points, "cpu"),
        "cpu_max": _max_of(points, "cpu"),
        "ram_avg": _avg_of(points, "ram_used"),
        "ram_max": _max_of(points, "ram_used"),
        "disk_free_min": _min_of(points, "disk_free"),
        "ping_avg": _avg_of(points, "ping_avg"),
        "ping_max": _max_of(points, "ping_avg"),
        "samples": _sample_count(sids, since, until),
        "downtime": _downtime(sids, since, until),
        "low_tps": _low_tps(sids, since, until),
    }


def api_performance():
    sids, _server = _selected()
    since, until, range_name = _range_arg("24h")
    latest = _latest(sids)
    # 实时档前端每几秒拉一次；30 天 / 7 天 / 24 小时那三档汇总不必跟着重算，
    # 首屏已经画过，轮询带 lite=1 只取曲线和当前状态。
    lite = (request.args.get("lite") or "").strip() in ("1", "true", "yes")
    return ok(
        range=range_name,
        series=_thin(_series(sids, since, until)),
        numbers={} if lite else {name: _perf_block(sids, hours) for hours, name in PERF_BLOCKS},
        now={
            "uptime": latest.get("uptime") or 0,
            "online": 0 if latest.get("stale") else latest.get("players") or 0,
            "max_players": latest.get("max_players") or 0,
            "tps": latest.get("tps"),
            "mspt": latest.get("mspt_avg"),
            "cpu": latest.get("cpu"),
            "ram_used": latest.get("ram_used"),
            "ram_max": latest.get("ram_max"),
            "disk_free": latest.get("disk_free"),
            "cpu_temp": latest.get("cpu_temp"),
            "ping_avg": latest.get("ping_avg"),
            "ping_min": latest.get("ping_min"),
            "ping_max": latest.get("ping_max"),
            "last_ts": latest.get("last_ts") or None,
            "stale": bool(latest.get("stale")),
        },
    )


# ======================================================================
# /plugins
# ======================================================================

def api_plugins():
    """插件清单。`server` 只影响 items（列表和概况数字），

    各服插件数（`servers`）永远按全部服务器算 —— 那张饼图的作用就是横向比
    「哪台服装得多」，跟着选择器走就没有比较对象了。
    """
    sids, server = _selected()
    names = _server_names()
    rows = stats.plugins("" if server == "all" else server) or []
    items = []
    for row in rows:
        sid = str(row.get("server_id") or "")
        items.append({
            "server_id": sid,
            "server_name": names.get(sid, sid),
            "name": str(row.get("name") or ""),
            "version": str(row.get("version") or ""),
            "enabled": bool(row.get("enabled")),
            "updated_at": int(row.get("updated_at") or 0),
        })
    items.sort(key=lambda x: (x["server_name"], x["name"]))
    # 各服插件数：固定按全部服务器统计，与 items 的筛选无关
    all_rows = stats.plugins("") or []
    servers = []
    for s in _servers():
        sid = str(s.get("id"))
        servers.append({"id": sid, "name": names.get(sid, sid),
                        "count": sum(1 for r in all_rows
                                     if str(r.get("server_id") or "") == sid)})
    return ok(items=items, total=len(items), servers=servers,
              enabled=sum(1 for i in items if i["enabled"]))


# ======================================================================
# 路由表
# ======================================================================

def routes():
    """延迟导入 service，避免与 service 形成循环（同 routes/servers.py）。"""
    return [
        (api_meta, "/api/mc/admin/stats/meta", ["GET"]),
        (api_overview, "/api/mc/admin/stats/overview", ["GET"]),
        (api_activity, "/api/mc/admin/stats/activity", ["GET"]),
        (api_players, "/api/mc/admin/stats/players", ["GET"]),
        (api_performance, "/api/mc/admin/stats/performance", ["GET"]),
        (api_plugins, "/api/mc/admin/stats/plugins", ["GET"]),
    ]
