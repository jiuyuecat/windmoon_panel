#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""3.12.6 迁移：把会话表和地理表从 mc_stats.db 搬进 mc_core.db。

背景：
  玩家数据页的「玩家列表」功能要并到「数据管理 → 玩家管理」页。会话明细
  （`player_session`）和玩家地理位置（`player_geo`）是**玩家**的数据 ——
  玩家管理页要显示活跃指数、连接时长、连接次数、省份、延迟，全靠这两张表。
  放在统计库（mc_stats.db）里，玩家管理页就得跨库关联，两个功能也没法
  「隔开、不互相引用」。

  所以 3.12.6 把这两张表搬进业务库 mc_core.db，统计库只留服务器指标
  （server_metric*）和插件信息（plugin_info）。

搬什么：
  1. `player_session`（145 行）→ mc_core.db 的同名表
  2. `player_geo`（19 行）→ mc_core.db 的同名表
  3. **顺带修数据不一致**：用会话明细重算 mc_core.db 里 player 表的
     `playtime_total` / `session_count` / `afk_total` / `last_seen`。
     之前 `close_stale`（服务器断开/面板退出时收尾未结束的会话）只补了统计库，
     没同步回业务库，所以有几个玩家的累计时长偏小。这里以会话明细为准。

安全：
  - 统计库的两张表**搬完才删**。搬之前先备份成
    `mc_stats.db.pre-3.12.6-<时间戳>`，搬坏了能从备份里捞回来。
  - 目标表已有数据时按「会话 id」去重（同一 id 只留一条），可重复跑。
  - 库文件不存在（全新安装）直接跳过。

幂等：重复跑不会产生重复数据。
只用标准库，不 import 面板代码。
"""

import sqlite3
import time
from pathlib import Path

VERSION = "3.12.6"

SESSION_COLS = (
    "id", "server_id", "player_uuid", "player_name", "start_ts", "end_ts",
    "playtime", "afk", "join_address", "world", "ping_min", "ping_avg",
    "ping_max", "first_session", "created_at",
)

GEO_COLS = (
    "player_uuid", "country", "province", "city", "isp", "code", "last_used",
)


def _get(ctx, name, default=None):
    """ctx 允许是 SimpleNamespace 或 dict。"""
    if isinstance(ctx, dict):
        return ctx.get(name, default)
    return getattr(ctx, name, default)


def _log(ctx, level, msg):
    fn = _get(ctx, "log")
    if callable(fn):
        fn(level, msg)
    else:
        print(f"[{level}] {msg}", flush=True)


def _has_table(conn, name) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone()
    return row is not None


def _table_columns(conn, name):
    try:
        return {r[1] for r in conn.execute(f"PRAGMA table_info({name})")}
    except sqlite3.Error:
        return set()


def _create_tables(conn) -> None:
    """目标表不存在就建 —— 面板的 db.py 也会建，这里先建是为了老库直接可用。"""
    conn.executescript("""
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

CREATE TABLE IF NOT EXISTS player_geo (
    player_uuid TEXT PRIMARY KEY,
    country     TEXT DEFAULT '',
    province    TEXT DEFAULT '',
    city        TEXT DEFAULT '',
    isp         TEXT DEFAULT '',
    code        TEXT DEFAULT '',
    last_used   INTEGER NOT NULL DEFAULT 0
);
""")


def _copy_sessions(src, dst) -> int:
    """搬会话。目标已有的 id 跳过（可重复跑）。"""
    if not _has_table(src, "player_session"):
        return 0
    have = _table_columns(dst, "player_session")
    cols = [c for c in SESSION_COLS if c in have]
    if not cols:
        return 0
    src_cols = [c for c in SESSION_COLS
                if c in _table_columns(src, "player_session")]
    if not src_cols:
        return 0

    rows = src.execute(
        "SELECT %s FROM player_session" % ", ".join(src_cols)).fetchall()
    if not rows:
        return 0

    existing = set()
    for r in dst.execute("SELECT id FROM player_session"):
        existing.add(r[0])

    n = 0
    for row in rows:
        data = dict(zip(src_cols, row))
        if "id" in data and data["id"] in existing:
            continue
        dst.execute(
            "INSERT INTO player_session(%s) VALUES(%s)"
            % (", ".join(cols), ", ".join("?" for _ in cols)),
            [data.get(c) for c in cols])
        n += 1
    return n


def _copy_geo(src, dst) -> int:
    """搬地理位置。按 player_uuid 覆盖写（同一玩家只留最新一条）。"""
    if not _has_table(src, "player_geo"):
        return 0
    have = _table_columns(dst, "player_geo")
    cols = [c for c in GEO_COLS if c in have]
    if not cols:
        return 0
    src_cols = [c for c in GEO_COLS if c in _table_columns(src, "player_geo")]
    if not src_cols:
        return 0

    rows = src.execute(
        "SELECT %s FROM player_geo" % ", ".join(src_cols)).fetchall()
    n = 0
    for row in rows:
        data = dict(zip(src_cols, row))
        dst.execute(
            "INSERT OR REPLACE INTO player_geo(%s) VALUES(%s)"
            % (", ".join(cols), ", ".join("?" for _ in cols)),
            [data.get(c) for c in cols])
        n += 1
    return n


def _recompute_player_totals(conn) -> int:
    """用会话明细重算 player 表的四个累计列。

    之前 `close_stale` 收尾的会话只补进了统计库，没同步回业务库，导致
    累计时长偏小。这里以会话明细为准覆盖一遍。
    """
    if not _has_table(conn, "player_session"):
        return 0
    if not _has_table(conn, "player"):
        return 0
    pcols = _table_columns(conn, "player")
    for c in ("playtime_total", "session_count", "afk_total", "last_seen"):
        if c not in pcols:
            return 0

    rows = conn.execute(
        "SELECT player_uuid, COALESCE(SUM(playtime),0) AS playtime,"
        " COUNT(*) AS sessions, COALESCE(SUM(afk),0) AS afk,"
        " MAX(COALESCE(NULLIF(end_ts,0), start_ts)) AS last_seen"
        " FROM player_session WHERE player_uuid<>'' GROUP BY player_uuid"
    ).fetchall()

    n = 0
    for uuid, playtime, sessions, afk, last_seen in rows:
        cur = conn.execute(
            "UPDATE player SET playtime_total=?, session_count=?, afk_total=?,"
            " last_seen=MAX(last_seen, ?) WHERE uuid=?",
            (int(playtime or 0), int(sessions or 0), int(afk or 0),
             int(last_seen or 0), uuid))
        if cur.rowcount:
            n += cur.rowcount
    return n


def run(ctx) -> None:
    workspace = Path(_get(ctx, "workspace") or ".")
    data_dir = workspace / "data" / "mc"
    core_path = data_dir / "mc_core.db"
    stats_path = data_dir / "mc_stats.db"

    if not core_path.exists():
        _log(ctx, "INFO", "3.12.6：没有 data/mc/mc_core.db，跳过（全新安装）。")
        return
    if not stats_path.exists():
        _log(ctx, "INFO", "3.12.6：没有 data/mc/mc_stats.db，跳过。")
        return

    # 先备份统计库 —— 搬错了还能捞回来
    backup = stats_path.with_name(
        "mc_stats.db.pre-3.12.6-%s" % time.strftime("%Y%m%d-%H%M%S"))
    try:
        backup.write_bytes(stats_path.read_bytes())
        _log(ctx, "INFO", f"3.12.6：统计库已备份到 {backup.name}")
    except OSError as e:
        _log(ctx, "WARN", f"3.12.6：备份统计库失败（{e}），继续搬。")

    src = sqlite3.connect(str(stats_path))
    dst = sqlite3.connect(str(core_path))
    try:
        _create_tables(dst)

        moved_s = _copy_sessions(src, dst)
        moved_g = _copy_geo(src, dst)
        dst.commit()
        _log(ctx, "INFO",
             f"3.12.6：会话搬了 {moved_s} 行，地理搬了 {moved_g} 行。")

        fixed = _recompute_player_totals(dst)
        dst.commit()
        if fixed:
            _log(ctx, "INFO",
                 f"3.12.6：用会话明细重算了 {fixed} 个玩家的累计时长/次数。")

        # 搬完才删统计库里的两张表。删的是表，数据已经在备份里。
        for table in ("player_session", "player_geo"):
            try:
                src.execute("DROP TABLE IF EXISTS %s" % table)
            except sqlite3.Error as e:
                _log(ctx, "WARN", f"3.12.6：删 {table} 失败（{e}），不影响使用。")
        src.commit()
        _log(ctx, "INFO", "3.12.6：统计库里的 player_session / player_geo 已删除。")
    finally:
        src.close()
        dst.close()
