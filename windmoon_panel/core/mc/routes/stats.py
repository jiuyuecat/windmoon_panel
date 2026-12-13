# -*- coding: utf-8 -*-
"""服务器数据 —— 统计接口。

* 前缀 `/api/mc/admin/stats/*`，全局守卫按「接口 → 页面」表校验（3.13.17 起 MC
  页面可以按系统权限授权给普通用户），视图里不再鉴权；
* 统一 `common.ok(**fields)` / `common.fail(msg, code)`，时间一律 unix 秒；
* 按天/小时分桶统一用 `stats.day_of / stats.hour_of`（面板本地时区）；
* 「全部服务器」在 Python 里按服务器循环再合并，**不写 UNION 大 SQL**：
  players 求和，tps / cpu / ram / disk_free / ping 取各服有值项的平均，
  会话类指标按 `player_uuid` 去重后再合并。

数据源：`core/mc/stats.py`（统计库：服务器指标）、`core/mc/db.py`（业务库：
玩家会话与地理位置，3.12.6 起从统计库搬过来的）、`core/mc/geo.py`（地理库状态）、
`core/mc/store.py`（服务器清单）。
"""

import datetime
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from flask import request

from .. import db, geo, stats, store
from .common import fail, ok

# 活跃指数阈值 T（秒）与统计窗口：最近 30 天 —— 口径定义在 db.py，这里引用同名常量
ACTIVITY_THRESHOLD = db.ACTIVITY_THRESHOLD
ACTIVITY_WINDOW = db.ACTIVITY_WINDOW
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
    "3d": 3 * 86400,
    "7d": 7 * 86400,
    "30d": 30 * 86400,
    "all": 0,
}

# 序列里要在各服之间做平均的字段（players 单独求和）
SERIES_AVG_KEYS = ("tps", "mspt", "cpu", "ram_used", "disk_free", "ping_avg",
                    "uptime", "cpu_temp")

# 性能档位：hours -> 展示名

# 会话列表一次最多返回多少条（洞察仍按全量算）
SESSION_LIMIT = 300


# ======================================================================
# 基础工具
# ======================================================================

def _servers() -> List[Dict[str, Any]]:
    return list(store.list_servers() or [])


def _server_names() -> Dict[str, str]:
    return {str(s.get("id")): str(s.get("name") or s.get("id")) for s in _servers()}


def _online_map(sids: Optional[Sequence[str]] = None) -> Dict[str, bool]:
    """按最后一条分钟指标判断在线（3 分钟内有数据就算在线）。

    一台服一条 `MAX(minute)`，但**共用一条连接**：走的是
    `sqlite_autoindex_server_metric_1(server_id, minute)` 的覆盖索引，
    单条 0.02ms；原来每台服各开一次连接（`sqlite3.connect` + 关连接
    加起来 0.1ms 量级），四台服就是四次建连的固定开销。

    别改成 `GROUP BY server_id` 一次查完 —— 那个要扫全表 5 万行，
    本机实测 2.3ms，比四条索引查询（合计 0.08ms）慢三十倍。

    `sids` 传了就用它，不传才现读服务器清单（调用方已经读过时别读第二遍）。
    """
    now = stats.now()
    out: Dict[str, bool] = {}
    if sids is None:
        sids = list(_server_names())
    if not sids:
        return out
    with stats.connect() as conn:
        for sid in sids:
            row = conn.execute("SELECT MAX(minute) AS m FROM server_metric"
                               " WHERE server_id=?", (sid,)).fetchone()
            last = int((row["m"] if row else 0) or 0)
            out[str(sid)] = bool(last and now - last <= STALE_GAP)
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
    if name not in RANGE_SECONDS and name != "today":
        name = default
    until = stats.now()
    if name == "today":
        # 「今天」不是固定秒数 —— 从本地零点起算
        since = stats.day_of(until)
    else:
        span = RANGE_SECONDS[name]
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
            bucket: str = "minute",
            players_col: Optional[str] = None) -> List[Dict[str, Any]]:
    """按 ts 合并各服序列：players 求和，其余字段取有值项平均。

    players_col 透传给 `stats.metric_series`（小时/天表可选 players_avg /
    players_max）。求和对两种口径都成立：各服的人加起来就是全服的人。

    **单服走直通**：性能页只允许选一台服，这时「合并」等于把每个字段的平均值
    算一遍自己（`_avg([v])`），720 点 × 8 个字段 = 5760 次 `_avg` 调用、
    每次还要建一个临时 list。本机实测这一项在 24 小时档占接口耗时的一大半
    （45ms 里 30ms 花在这里）。单服直接按行输出、只补一次 round，语义完全
    一致（`_avg` 的 round(x, 3) 对单值就是同一个数）。
    """
    if len(sids) == 1:
        rows = stats.metric_series(sids[0], since, until, bucket, players_col) or []
        return [
            {
                "ts": int(r.get("ts") or 0),
                "players": int(r.get("players") or 0),
                **{k: (None if r.get(k) is None else round(float(r[k]), 3))
                   for k in SERIES_AVG_KEYS},
            }
            for r in rows
        ]
    acc: Dict[int, Dict[str, Any]] = {}
    for sid in sids:
        for row in stats.metric_series(sid, since, until, bucket, players_col) or []:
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


def _max_of(points: Sequence[Dict[str, Any]], key: str) -> Optional[float]:
    vals = [float(p[key]) for p in points if p.get(key) is not None]
    return round(max(vals), 3) if vals else None


def _min_of(points: Sequence[Dict[str, Any]], key: str) -> Optional[float]:
    vals = [float(p[key]) for p in points if p.get(key) is not None]
    return round(min(vals), 3) if vals else None


def _day_start(ts: int, days_ago: int = 0) -> int:
    """`ts` 所在那天的 00:00，再往前推 `days_ago` 个自然日。

    给「按天分桶」的图表用。天表查询的边界是**闭区间**（`day >= ? AND
    day <= ?`），两端还会各自向下取整到当天 00:00 —— 所以起点得给准，否则
    会多出一天。

    直接减 `days_ago * 86400` 秒：中国全境不实行夏令时，UTC+8 每年都是 24
    小时不变，「6 天前的 00:00」就是「现在减 6×86400 秒取整到 00:00」。
    """
    return stats.day_of(int(ts) - int(days_ago) * 86400)


def _fill_days(points: List[Dict[str, Any]], since_day: int, until_day: int
               ) -> List[Dict[str, Any]]:
    """把按天分桶的序列补齐成「每天一个点」，缺的那天标 `no_data=True`。

    天表里某天没有行，是因为那天**根本没有上报**（桥插件没连上 / 服务器关机）。
    原来这些天直接被跳过，图上就少几根柱子 —— 看着像「昨天以前都是 6 天」，
    而实际窗口是 7 天，用户分不清是「没数据」还是「窗口只有 6 天」。

    补成 0 并带上 `no_data` 标记：柱子照样占位（高度 0），x 轴照样有标签，
    前端把标签写成「11-14（暂未上报）」。

    只在**天**粒度用（`since_day` / `until_day` 都是当天 00:00）。
    """
    by_ts = {int(p.get("ts") or 0): p for p in points}
    out: List[Dict[str, Any]] = []
    ts = int(since_day)
    step = 86400
    while ts <= int(until_day):
        hit = by_ts.get(ts)
        if hit is None:
            out.append({"ts": ts, "players": 0, "no_data": True})
        else:
            item = dict(hit)
            item.setdefault("no_data", False)
            out.append(item)
        ts += step
    return out


def _sample_count(sids: Sequence[str], since: int, until: int) -> int:
    if not sids:
        return 0
    row = _one("SELECT COUNT(*) AS c FROM server_metric WHERE server_id IN (%s)"
               " AND minute>=? AND minute<=?" % _in(sids), tuple(sids) + (since, until))
    return int((row or {}).get("c") or 0)


def _downtime(sids: Sequence[str], since: int, until: int) -> Optional[int]:
    """区间停机时长；样本少于 2 条时按契约给 null。"""
    if not sids or _sample_count(sids, since, until) < 2:
        return None
    return sum(int(stats.downtime(sid, since, until) or 0) for sid in sids)


# 「近 7 天停机时长」单独缓一下：它不随区间变，但实时档每 5 秒轮询都要它，
# 而算一次要扫 7 天的分钟表（每台服约 1 万个点）。停机时长按分钟计，
# 60 秒内不变 —— 用比主缓存更长的 TTL，轮询基本都命中。
_DOWNTIME_CACHE: Dict[str, Tuple[float, Optional[int]]] = {}
_DOWNTIME_TTL = 60.0


def _downtime_7d_cached(sids: Sequence[str], now: int) -> Optional[int]:
    key = ",".join(sorted(sids))
    hit = _DOWNTIME_CACHE.get(key)
    if hit and now - hit[0] <= _DOWNTIME_TTL:
        return hit[1]
    value = _downtime(sids, now - 7 * 86400, now)
    if len(_DOWNTIME_CACHE) >= 32:      # 服务器换过/删过会留下旧 key，别攒
        _DOWNTIME_CACHE.clear()
    _DOWNTIME_CACHE[key] = (now, value)
    return value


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
        for row in db.sessions_between(sid, since, until) or []:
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


def _activity_playtimes(sids: Sequence[str]) -> Dict[str, List[int]]:
    """最近 30 天每段会话时长，跨服合并后算活跃指数。"""
    since = stats.now() - ACTIVITY_WINDOW
    out: Dict[str, List[int]] = {}
    for sid in sids:
        for uuid, pts in (db.recent_playtimes(sid, since) or {}).items():
            out.setdefault(str(uuid), []).extend([int(x or 0) for x in (pts or [])])
    return out


def _player_rows_merged(sids: Sequence[str], since: int = 0) -> Dict[str, Dict[str, Any]]:
    """玩家级聚合（跨服合并）：会话数/时长/afk/首末在线/最近 30 天延迟。

    `since` > 0 时只统计那个时刻之后开始的会话 —— 地理位置页的时间档用它，
    窗口里没玩过的人不会出现在结果里；0（默认）= 全部历史。
    延迟照旧只看最近 30 天（ping 窗口跟时间档无关）。
    """
    since_ping = stats.now() - 30 * 86400
    out: Dict[str, Dict[str, Any]] = {}
    for sid in sids:
        for row in db.session_player_rows(sid, 0, since_ping, since=since) or []:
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
    return float(db.activity_index(plays.get(uuid) or [], ACTIVITY_THRESHOLD))


def _index_lookup(plays: Dict[str, List[int]]) -> Callable[[str], float]:
    """活跃指数的按 uuid 缓存查询。

    同一批 uuid 的指数在一次请求里要算好几遍（当前分组、regular 筛选、
    新老流动、概况数字），而 `_index` 是纯函数 —— 结果只取决于 plays 里
    这个 uuid 的会话时长。这里按 uuid 算一次缓存成 dict，之后全走缓存。
    """
    cache: Dict[str, float] = {}

    def lookup(uuid: str) -> float:
        if uuid not in cache:
            cache[uuid] = _index(uuid, plays)
        return cache[uuid]

    return lookup


# ======================================================================
# /meta
# ======================================================================

def api_meta():
    """服务器清单 + 数据起点 + 地理库状态。"""
    # 服务器清单只读一次：`_online_map()` 内部也要它，原来两边各读一遍
    # （每次都是一次 SQLite 建连 + JSON 解析）。
    servers_raw = _servers()
    online = _online_map([str(s.get("id")) for s in servers_raw])
    servers = []
    for s in servers_raw:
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

def _last7(facts: Dict[str, Any]) -> Dict[str, Any]:
    """近 7 天卡，6 个磁贴（3×2）：上线玩家数 / 会话数 / 挂机占比、
    新增玩家 / 首次进服平均时长 / 人均游戏时长。

    `facts` 是调用方扫好的 7 天窗口会话事实 —— 活跃概况表的 compare=7
    当前期和这里是同一段会话，算一次传引用复用，别扫两遍。

    「日均上线玩家数」「留存率」「停机时长」2026-11-17 随磁贴一起删：
    - 留存率的口径有毛病（首段落在窗口后半段的新玩家会被自动算成留存，
      只来了一次的也计为「留下来」），用户要求删 —— 活跃概况表里按
      30d/7d/3d/24h 各窗口算的那份和 `_retention_rate` 函数一起清了；
    - 剩下两个是跟着这批磁贴一起下的，没人要了。停机时长的计算函数
      （_downtime / _downtime_7d_cached）性能页还在用，不删。
    """
    return {
        "unique_players": facts["unique_players"],
        "new_players": facts["new_players"],
        # 会话数：窗口内 join→quit 的段数（跨服按 (uuid, 开始时间) 去重）。
        "sessions": facts["sessions"],
        # 首次进服平均时长：窗口内「第一段会话」的平均时长（秒）。
        # 原来这数在「首次进服」卡里，跟着页面的区间选择器变；挪到这张
        # 「近 7 天」卡后口径得固定成 7 天，所以这里自己算一份。
        "first_session_avg": _first_session_avg(facts["rows"]),
        # 挂机占比（近 7 天口径）：这张卡标题叫「近 7 天」，占比就得跟着窗口
        # 走 —— 原来前端用的是 trends.afk_pct，那是全历史聚合，口径不符。
        "afk_pct": _ratio(facts["afk"], facts["playtime"]),
    }


def _first_session_avg(rows: Sequence[Dict[str, Any]]) -> Optional[float]:
    """首次进服会话的平均时长（秒）。

    「首次进服」= 该玩家的第一段会话（`first_session=1`）。只算已经结束的
    那一段 —— 没结束的在玩中，时长还在涨，算进去会把平均值拉偏。
    """
    lengths = [int(r.get("playtime") or 0) for r in rows
               if int(r.get("first_session") or 0) == 1
               and int(r.get("end_ts") or 0) > 0]
    return _avg(lengths)


def _overview_numbers(sids: Sequence[str], since: int, until: int,
                      latest: Dict[str, Any],
                      plays: Optional[Dict[str, List[int]]] = None,
                      index_of: Optional[Callable[[str], float]] = None,
                      facts: Optional[Dict[str, Any]] = None
                      ) -> Dict[str, Any]:
    # facts 不传就自己算；/overview 里与 _last7 是同一个 7 天窗口，
    # 扫一遍会话表传进来复用。
    if facts is None:
        facts = _session_facts(sids, since, until)
    # plays / index_of 不传就自己算；/overview 里与 _players_base_data 共用
    # 同一份，别对最近 30 天的会话时长和每个 uuid 的活跃指数重复算。
    if plays is None:
        plays = _activity_playtimes(sids)
    if index_of is None:
        index_of = _index_lookup(plays)
    regular = sum(1 for uuid in plays if index_of(uuid) >= 2.0)
    playtime = facts["playtime"]
    # 3.13.7：前端磁贴删了「当前在线」「累计玩家数」「上线次数」「总游戏时长」
    # 「今日累计上线玩家」，这五个键跟着去掉 ——
    # 「累计玩家数」本来就要一次 distinct_players 的 SQL 扫会话表，
    # 「今日累计上线玩家」还要**再多扫一遍**（当天那一段的 _session_facts），
    # 前端不用了，这两次扫描一起省掉。
    # 「best_peak」（历史最高在线）搬去了「MC 服务器」页的服务器卡片，
    # 由 api_state 按服各算各的（service._peak_cached），不再在这里算。
    # 「avg_session」（平均每次在线）删除 —— 活跃概况表还有一份按
    # 30 天 / 7 天 / 3 天 / 24 小时算的（_activity_block_at）。
    # 「uptime」（已运行时长）也是死键 —— 性能页的「已运行时长」直接读
    # _latest()，玩家会话页没有任何磁贴用 numbers.uptime。
    return {
        "regular_players": regular,
        # 同时在线玩家数：各服最后一条分钟指标的 players 之和 —— 此刻有多少人
        # 同时在线。桥一停采样就停，这个数是最后一次采到的；stale / last_ts
        # 两个键就是给前端提醒「数字可能是旧的」用的。
        "online_now": int(latest.get("players") or 0),
        # 数据过期标记 + 最后上报时间：前端靠这两个显示「桥插件可能没连上，
        # 上面的数字是那一刻的」。不传的话前端那句提示永远不显示（一直是
        # undefined），指标采样一停，面板就成了「当前在线 0 人」却毫无说明。
        "stale": bool(latest.get("stale")),
        "last_ts": latest.get("last_ts") or None,
        "playtime_per_player": round(playtime / facts["unique_players"]) if facts["unique_players"] else None,
    }


# ---------------- 短 TTL 缓存 ----------------
# 统计接口每个请求都同步扫会话表（/overview 本机实测 ~120ms、/activity ~50ms，
# gevent 串行下多请求耗时叠加）。这类「报表」数字 30 秒内不变不影响使用 ——
# 页面又没有自动轮询，数字本来就只在刷新时更新。缓存 30 秒，二次访问直接命中。
# key 用原始 query string（server / compare 的全组合）；服务器数量有限，条数到
# 不了上限，上限只是防奇怪参数堆积的保险。

_STATS_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_STATS_CACHE_TTL = 30.0
_STATS_CACHE_MAX = 64


def _cache_key(prefix: str) -> str:
    return prefix + "?" + (request.query_string or b"").decode("latin-1")


def _cache_get(key: str) -> Optional[Dict[str, Any]]:
    hit = _STATS_CACHE.get(key)
    if not hit:
        return None
    ts, data = hit
    if stats.now() - ts > _STATS_CACHE_TTL:
        _STATS_CACHE.pop(key, None)
        return None
    return data


def _cache_put(key: str, data: Dict[str, Any]) -> None:
    if len(_STATS_CACHE) >= _STATS_CACHE_MAX:
        _STATS_CACHE.clear()
    _STATS_CACHE[key] = (stats.now(), data)


def api_overview():
    ck = _cache_key("overview")
    cached = _cache_get(ck)
    if cached is not None:
        return ok(**cached)
    sids, _server = _selected()
    # 统计区间选择器已删：这一页所有窗口统一「近 7 天」，趋势图固定按天分桶
    # （小时粒度是配 12h/24h 短区间用的，区间没了它也没了）。
    now7 = stats.now()
    since7 = now7 - 7 * 86400
    # 用天表（保留 400 天）不扫分钟表。取 players_max 而不是 players_avg：
    # 天表里的 avg 是全天平均（0.019 这种小数），_series 求和时会被 int() 截成 0，
    # 图上整片空白；而且「这一天最多多少人在线」本来也比平均值好读。
    #
    # **趋势图的窗口单独算，不复用 since7**：天表查询会把两个边界各自向下
    # 取整到当天 00:00，而且是闭区间（`day >= ? AND day <= ?`）。按秒算的
    # 7×86400 起点落在「7 天前的 21:09」，取整后变成「7 天前的 00:00」，
    # 闭区间就多包了 7 天前那一整天 —— 图上画出来是 **8 根**柱子。
    #
    # 这里改成「含今天在内的 7 个自然日」：今天往前数第 6 天的 00:00 起，
    # 到今天 00:00 止，闭区间正好 7 天（图上是 7 根柱子）。
    trend_start = _day_start(now7, 6)
    trend = _series(sids, trend_start, now7, "day", "players_max")
    # 补成「每天一个点」：天表里没有的那天 = 那天没上报（桥没连上 / 关机），
    # 补 0 并标 no_data，前端画成 0 高柱子 + 标签写「（暂未上报）」。
    # 不补的话图上少几根柱子，看着像窗口不是 7 天。
    trend = _fill_days(trend, trend_start, _day_start(now7, 0))
    # 下面几块共用同一份数据，都只算一次：
    # - 此刻卡的区间数字和「近 7 天」卡（_last7）是同一个 7 天窗口，
    #   会话事实扫一遍会话表就够（facts7 传进 _overview_numbers 复用）；
    # - 最近 30 天的每段会话时长（_overview_numbers 和 _players_base_data 都要）；
    # - 活跃指数按 uuid 缓存（分组 / 筛选 / 对比反复要算同一个 uuid）。
    facts7 = _session_facts(sids, since7, now7)
    # 近 30 天的挂机占比：「活跃玩家（近 30 天）」卡里也要一个挂机占比，
    # 口径跟着卡标题走（30 天，ACTIVITY_WINDOW）。跟 facts7 一样是一次
    # 带索引的区间扫（idx_session_server_start），/overview 本身有 30 秒缓存。
    facts30 = _session_facts(sids, now7 - ACTIVITY_WINDOW, now7)
    plays = _activity_playtimes(sids)
    index_of = _index_lookup(plays)
    # 玩家概况页删掉后，它的「当前玩家数 / 趋势 / 流动」三块并进了在线活动页
    # （3.13.7 起在线活动页又整页并进了玩家会话页）。
    # 这里直接调 _players_base_data —— 它算的都是「截至现在」的全量口径，放
    # 一起算省得前端再发一次请求。
    base = _players_base_data(sids, plays=plays, index_of=index_of)
    # 活跃概况表的数据一并算进来（compare 固定 7 天 —— 页面打开时的初始档）：
    # 前端打开本页从「三趟请求（meta + overview + activity）」变成两趟，而且
    # 当前期窗口跟 facts7 是同一段会话，_activity_data 直接复用不再重扫。
    data = dict(
        series=[{"ts": p["ts"], "players": p["players"],
                 "no_data": bool(p.get("no_data"))} for p in _thin(trend)],
        last7=_last7(facts7),
        numbers=_overview_numbers(sids, since7, now7, _latest(sids),
                                  plays=plays, index_of=index_of, facts=facts7),
        # 近 30 天挂机占比：「活跃玩家（近 30 天）」卡的磁贴，口径跟卡标题走。
        afk_pct_30=_ratio(facts30["afk"], facts30["playtime"]),
        current=base.get("current"),
        trends=base.get("trends"),
        insights=base.get("insights"),
        groups=base.get("groups"),
        activity=_activity_data(sids, "7", now=now7, facts7=facts7),
    )
    _cache_put(ck, data)
    return ok(**data)


# ======================================================================
# /activity
# ======================================================================

def _activity_block_at(sids: Sequence[str], since: int, until: int,
                       facts: Optional[Dict[str, Any]] = None,
                       peak: Optional[int] = None) -> Dict[str, Any]:
    """指定窗口的活跃概况数据。

    `facts` 传调用方已经扫好的同窗口会话事实就不再重扫 —— /overview 的
    7 天窗口（facts7）与 compare=7 的当前期是同一段，复用省一次全表扫。
    `peak` 是同一时刻在线峰值，由 `_activity_data` 一次查完传进来（它要
    跨窗口合并成一条 SQL，不能每个 block 各查一遍）。
    """
    if facts is None:
        facts = _session_facts(sids, since, until)
    days = max(1.0, (until - since) / 86400.0)
    return {
        "unique_players": facts["unique_players"],
        "unique_per_day": round(facts["unique_players"] / days, 1),
        "new_players": facts["new_players"],
        "new_per_day": round(facts["new_players"] / days, 1),
        "playtime": facts["playtime"],
        "playtime_per_day": round(facts["playtime"] / days),
        "avg_session": round(facts["playtime"] / facts["sessions"]) if facts["sessions"] else None,
        "sessions": facts["sessions"],
        # 2026-12-04：活跃概况卡新增「在线玩家峰值」。口径是窗口内同一时刻
        # 的最大在线人数（分钟级采样，多服按同一分钟求和），不是各服峰值相加。
        "peak_players": peak,
    }


#: 活跃概况表的对比期：键是接口参数 compare 的值，值是「对比前 N 天」。
#: 前端右上角三个按钮就是这三个。
COMPARE_DAYS = {"1": 1, "3": 3, "7": 7, "30": 30}


def _activity_delta(cur: Dict[str, Any], prev: Dict[str, Any],
                    key: str, digits: int = 0) -> Dict[str, Any]:
    """一个指标的变化（当前期 − 对比期）。

    对比期是「紧挨着的等长前一段」：对比前 7 天 = 上一个 7 天，对比前 1 天 =
    昨天。两个窗口一样长，累计值（游戏时长、上线次数）才比得了 —— 用「本周
    vs 上周」那种按自然周切的算法，这周最多 6 天、比值永远是负的。
    """
    c = cur.get(key)
    p = prev.get(key)
    c = None if c is None else round(float(c), digits)
    p = None if p is None else round(float(p), digits)
    delta = None if (p is None or c is None) else round(c - p, digits)
    pct = None if not p else round((c - p) * 100.0 / p, 1)
    return {"cur": c, "prev": p, "delta": delta, "delta_pct": pct}


def _activity_data(sids: Sequence[str], cmp_key: str,
                   now: Optional[int] = None,
                   facts7: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """活跃概况表的全部数据（/activity 与 /overview 的合并响应共用）。

    compare = 对比前 N 天（1 / 3 / 7 / 30，默认 7）。当前期取「近 N 天」，
    对比期取紧挨着的上一个 N 天 —— 两个窗口等长，累计值才可比。

    「7 天」块与 compare=7 时的当前期是同一个窗口，只算一次；调用方（/overview）
    把它已扫好的 7 天会话事实传进来，当前期连表都不用再扫。
    """
    cmp_days = COMPARE_DAYS.get(cmp_key, 7)
    now = stats.now() if now is None else now
    span = cmp_days * 86400

    # 四列固定口径（30 天 / 7 天 / 3 天 / 24 小时）。先把四段的「同一时刻
    # 在线峰值」合成一条 SQL 算出来（分钟表保留 30 天，四段都覆盖）。
    peaks = stats.window_peaks(sids, [
        (now - 30 * 86400, now),
        (now - 7 * 86400, now),
        (now - 3 * 86400, now),
        (now - 86400, now),
    ], bucket="minute")
    peak_30, peak_7, peak_3, peak_24 = peaks

    # 四列：30 天 / 7 天 / 3 天 / 24 小时。
    # 3 天列是 3.13.7 加的（用户要求放在 7 天和 24 小时中间）——
    # 7 天到 24 小时跨度太大，中间插一档更好看趋势。
    block30 = _activity_block_at(sids, now - 30 * 86400, now, peak=peak_30)
    # 「7 天」块与 compare=7 时的当前期是同一个窗口，只算一次；调用方（/overview）
    # 把它已扫好的 7 天会话事实传进来，当前期连表都不用再扫。
    block7 = _activity_block_at(sids, now - 7 * 86400, now,
                                facts=facts7, peak=peak_7)
    block3 = _activity_block_at(sids, now - 3 * 86400, now, peak=peak_3)
    block24 = _activity_block_at(sids, now - 86400, now, peak=peak_24)
    numbers = {"30d": block30, "7d": block7, "3d": block3, "24h": block24}
    # 当前期：compare=7 就是 7 天块，其余复用对应列，不用再扫一遍。
    cur = {30: block30, 7: block7, 3: block3, 1: block24}[cmp_days]

    # 对比期：紧挨着的上一个等长窗口 —— [now-2span, now-span]。
    # （3.13.5 之前这里写成 _activity_block_at(sids, now - span, now - span)，
    #   起点终点一样，窗口宽度为 0 —— 对比期恒为 0，变化列显示成「+全部」。）
    # 峰值：compare=30 的对比期落在 30~60 天前，分钟表已经清掉了，退到小时
    # 表（保留 400 天）；其余窗口仍在分钟表保留期内。
    prev_bucket = "hour" if span * 2 > 30 * 86400 else "minute"
    prev_peak = stats.window_peaks(
        sids, [(now - 2 * span, now - span)], bucket=prev_bucket)[0]
    prev = _activity_block_at(sids, now - 2 * span, now - span, peak=prev_peak)
    return {
        "compare": cmp_key,
        "compare_days": cmp_days,
        "numbers": numbers,
        "compare_block": cur,
        "prev_block": prev,
    }


def api_activity():
    ck = _cache_key("activity")
    cached = _cache_get(ck)
    if cached is not None:
        return ok(**cached)
    sids, _server = _selected()
    cmp_key = (request.args.get("compare") or "7").strip()
    data = _activity_data(sids, cmp_key)
    _cache_put(ck, data)
    return ok(**data)


# ======================================================================
# /players
# ======================================================================

def _players_base(sids: Sequence[str]) -> Dict[str, Any]:
    """当前玩家数（五档分组）+ 趋势 + 流动。

    3.12.10 起这张卡并进了「在线活动」页（3.13.7 起那一页又并进了玩家会话页），
    玩家概况页整页删掉。原先这接口还算一份「玩家发展」（最近 8 周每周重算活跃
    指数），那是全接口里最重的一段 —— 8 周 × 每台服全量会话扫一遍。现在没人看
    它了，整块去掉。

    「玩家总数」「活跃玩家」也不在这里算了：概览的「此刻」区已经有了，
    同一页放两份一样的数字没意义。

    真正的计算在 `_players_base_data`（纯 dict 版）—— `/overview` 也要用同一份，
    免得两处各算一遍、口径还可能对不上。
    """
    return ok(**_players_base_data(sids))


def _players_base_data(sids: Sequence[str],
                       plays: Optional[Dict[str, List[int]]] = None,
                       index_of: Optional[Callable[[str], float]] = None
                       ) -> Dict[str, Any]:
    """`_players_base` 的纯 dict 版 —— 供 `/overview` 直接拼进响应。

    路由层的 `ok()` 返回的是 Flask Response，没法再往里塞字段，所以这里把
    数据算成 dict，路由那边自己 `ok(**data)`。

    plays / index_of 由调用方传入时直接复用（/overview 里 _overview_numbers
    要同一份），不传就自己算。
    """
    groups = list(db.ACTIVITY_GROUPS)
    if plays is None:
        plays = _activity_playtimes(sids)
    if index_of is None:
        index_of = _index_lookup(plays)
    rows_map = _player_rows_merged(sids)
    current = {str(i): 0 for i in range(len(groups))}
    for uuid in plays:
        current[str(db.activity_group(index_of(uuid)))] += 1

    now = stats.now()
    regular = [r for uuid, r in rows_map.items() if index_of(uuid) >= 2.0]
    reg_playtime = sum(r["playtime"] for r in regular)

    # 「playtime_avg」（全历史人均时长）删了 —— 没有任何页面渲染过它，
    # 「人均游戏时长」磁贴用的是 numbers.playtime_per_player（近 7 天口径）。
    # 「afk_pct」（全历史挂机占比）也删了 —— 「近 7 天」卡的挂机占比改用
    # last7.afk_pct（同窗口口径），全历史这份没人要了。
    # 「regular_afk_pct」（活跃玩家挂机占比）2026-11-16 随磁贴一起删，连
    # 只伺候它的 reg_afk 求和也去掉。trends 现在只剩一个键。
    trends = {
        "regular_playtime_avg": round(reg_playtime / len(regular)) if regular else None,
    }

    # 新玩家 -> 普通玩家；曾经普通 -> 最近一周没上线
    recent = now - ACTIVITY_WINDOW
    new_uuids = {u for u, r in rows_map.items() if r["first_seen"] >= recent}
    new_regular = sum(1 for u in new_uuids if index_of(u) >= 2.0)
    prev_act, cur_act = set(), set()
    for sid in sids:
        for row in db.sessions_between(sid, now - ACTIVITY_WINDOW, now - 7 * 86400) or []:
            prev_act.add(str(row.get("player_uuid") or ""))
        for row in db.sessions_between(sid, now - 7 * 86400, now) or []:
            cur_act.add(str(row.get("player_uuid") or ""))
    prev_regular = {u for u in prev_act if u and index_of(u) >= 2.0}
    lost = len(prev_regular - cur_act)

    return {
        "current": current,
        "trends": trends,
        "insights": {"new_to_regular": new_regular, "regular_to_inactive": lost},
        "groups": groups,
    }




def _joinaddr_day_label(day: int) -> str:
    """「11-15」—— 只有月日，不带年份。"""
    dt = datetime.datetime.fromtimestamp(day)
    return "%d-%02d" % (dt.month, dt.day)


def _joinaddr_week_buckets(start_day: int, end_day: int, n: int,
                           by_day: Dict[int, Dict[str, int]]) -> List[Dict[str, Any]]:
    """把 [start_day, end_day]（本地日 0 点，含两端）均分成 n 段聚合计数。

    段长尽量均摊（31 天分 4 段 = 8/8/8/7），不留出「最后一周只有 2 天」的
    短尾巴；每段一天不落全部出桶，没会话的段也给空桶（图上画 0，x 轴不缺位）。
    """
    total = int((end_day - start_day) // 86400) + 1
    n = max(1, min(n, total))
    base, rem = divmod(total, n)
    out: List[Dict[str, Any]] = []
    lo = start_day
    for i in range(n):
        size = base + (1 if i < rem else 0)
        hi = lo + size * 86400          # 不含
        addrs: Dict[str, int] = {}
        for d, counts in by_day.items():
            if lo <= d < hi:
                for a, c in counts.items():
                    addrs[a] = addrs.get(a, 0) + c
        out.append({"label": "第%s周" % "一二三四五六"[i], "addresses": addrs})
        lo = hi
    return out


def _joinaddr_month_buckets(by_day: Dict[int, Dict[str, int]]) -> List[Dict[str, Any]]:
    """按自然月聚拢，标签「11月」（跨年也不带年份 —— 用户点名不要）。"""
    months: Dict[Tuple[int, int], Dict[str, int]] = {}
    for d in sorted(by_day):
        dt = datetime.datetime.fromtimestamp(d)
        key = (dt.year, dt.month)
        bucket = months.setdefault(key, {})
        for a, c in by_day[d].items():
            bucket[a] = bucket.get(a, 0) + c
    return [{"label": "%d月" % m[1], "addresses": months[m]} for m in sorted(months)]


def _joinaddr_series(since: int, until: int, range_name: str,
                     by_day: Dict[int, Dict[str, int]]) -> List[Dict[str, Any]]:
    """进服地址分布的 x 轴分桶，粗细跟时间档走：

      today / 3d / 7d   每天一根，标签「11-15」
      30d               均分 4 段，「第一周 ~ 第四周」
      all               看真实数据跨度：<=7 天按天；8~30 天按周（最多 4 段，
                        段长均分，标签同上）；更长按自然月，「11月」「12月」
    """
    days = sorted(by_day)
    if not days:
        return []
    if range_name == "all":
        total = (days[-1] - days[0]) // 86400 + 1
        if total <= 7:
            return [{"label": _joinaddr_day_label(d), "addresses": by_day[d]}
                    for d in days]
        if total <= 30:
            return _joinaddr_week_buckets(days[0], days[-1], -(-total // 7), by_day)
        return _joinaddr_month_buckets(by_day)
    if range_name == "30d":
        return _joinaddr_week_buckets(stats.day_of(since), stats.day_of(until), 4, by_day)
    # today / 3d / 7d：每天一根（稀疏日不补 0，跟老行为一致）
    return [{"label": _joinaddr_day_label(d), "addresses": by_day[d]} for d in days]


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
        series=_joinaddr_series(since, until, range_name, by_day),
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


def _province_buckets(sids: Sequence[str], since: int = 0):
    """按归一化省份聚合玩家：人数、平均/最小/最大延迟、最后在线。

    `since` 传时间档起点（0 = 全部历史）：只统计窗口内玩过的玩家。
    返回 (buckets, rows_map)：明细模式也要用同一套「该玩家算哪个省」的判定。
    """
    rows_map = _player_rows_merged(sids, since)
    geo_map = db.player_geo_map() or {}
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

    # ---- 洞察：停机时长 ----
    # 选中区间内服务器停机的时长。跟其它数字一样跟着日历选中的那天 / 那段走。
    #
    # 原来这里有「当天在线率」（有上报的分钟数 ÷ 总分钟数），它和停机时长是
    # 同一个数据源的正反面 —— 用户要求只留停机时长这一个更直观的口径。
    downtime = _downtime(sids, sel_since, sel_until)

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
            # 停机时长（秒）：选中区间内服务器没在跑的时长。样本不足时 null。
            "downtime": downtime,
        },
        worlds=[{"world": w, "playtime": t}
                for w, t in sorted(world_time.items(), key=lambda kv: -kv[1])],
        selected={"since": sel_since, "until": sel_until},
    )


def _players_geo(sids: Sequence[str]) -> Dict[str, Any]:
    # 时间档：页面右上角的分段按钮（今天 / 3d / 7d / 30d / all）。
    # 不给参数时是「全部历史」—— 老的书签 / 外部脚本还能拿到原来的口径。
    since, _until, range_name = _range_arg("all")
    # 明细模式：前端传的是归一化后的省名全称，但也让它对简称幂等
    # （「广西」和「广西壮族自治区」命中同一条），省得接口对拼法敏感。
    # 空参数是「看汇总」，不能直接过 _province_name —— 它会把空串归成「未知」。
    raw = str(request.args.get("province") or "").strip()
    province = _province_name(raw) if raw else ""
    ready = bool(geo.available())
    if province:
        rows_map = _player_rows_merged(sids, since)
        geo_map = db.player_geo_map() or {}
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
                "activity_group": db.activity_group(idx),
                "ping_avg": row["ping_avg"],
                "ping_min": row["ping_min"],
                "ping_max": row["ping_max"],
            })
        players.sort(key=lambda p: -p["playtime"])
        return ok(province=province, players=players, total=len(players),
                  geo_ready=ready, range=range_name)
    provinces, _rows = _province_buckets(sids, since)
    known = sum(p["players"] for p in provinces if p["province"] != "未知")
    return ok(provinces=provinces, geo_ready=ready, range=range_name,
              resolved=known, total=sum(p["players"] for p in provinces))


def api_players():
    sids, _server = _selected()
    tab = (request.args.get("tab") or "base").strip()
    # tab=base：玩家概况页删了，这块数据并进了概览区（/overview 里一起给）。
    # 这个分支留着是因为它是正式对外接口，外部脚本可能还在调 —— 内容是精简后的版本。
    if tab == "base":
        return _players_base(sids)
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

def api_performance():
    sids, _server = _selected()
    since, until, range_name = _range_arg("24h")
    # 实时档前端每几秒拉一次；30 天 / 7 天 / 24 小时那三档汇总不必跟着重算，
    # 首屏已经画过，轮询带 lite=1 只取曲线和当前状态。
    lite = (request.args.get("lite") or "").strip() in ("1", "true", "yes")
    # 缓存只给「不轮询」的那几档用（实时档 5 秒一轮，缓存 30 秒会把「实时」冻住）。
    # 这一页一次要扫 24 小时的分钟表（720 点）+ 近 7 天停机时长，本机实测
    # 45ms、响应 109KB；重复点进同一档没有理由重算 —— 指标表一分钟一行，
    # 30 秒内数字本来就不会变。
    ck = _cache_key("performance")
    if range_name != "realtime" and not lite:
        cached = _cache_get(ck)
        if cached is not None:
            return ok(**cached)
    latest = _latest(sids)
    now = stats.now()
    payload = dict(
        range=range_name,
        series=_thin(_series(sids, since, until)),
        now={
            "uptime": latest.get("uptime") or 0,
            # 近 7 天的停机时长（固定 7 天，不随区间变）：实时轮询也带着，
            # 「当前状态」那片数字要显示它。
            "downtime_7d": _downtime_7d_cached(sids, now),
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
    if range_name != "realtime" and not lite:
        _cache_put(ck, payload)
    return ok(**payload)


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
    # 全部服务器的插件清单只查一次：server=all 时 items 就是它，指定单服时
    # items 再单独查；下面那张「各服插件数」永远按全量算 —— 两处复用同一份。
    all_rows = stats.plugins("") or []
    rows = all_rows if server == "all" else (stats.plugins(server) or [])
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

# 静态清单（collect 按模块的 ROUTES 收集）；视图都是本模块的函数，
# 不需要 servers.py 那种延迟导入的 routes() 写法。
ROUTES = [
    (api_meta, "/api/mc/admin/stats/meta", ["GET"]),
    (api_overview, "/api/mc/admin/stats/overview", ["GET"]),
    (api_activity, "/api/mc/admin/stats/activity", ["GET"]),
    (api_players, "/api/mc/admin/stats/players", ["GET"]),
    (api_performance, "/api/mc/admin/stats/performance", ["GET"]),
    (api_plugins, "/api/mc/admin/stats/plugins", ["GET"]),
]
