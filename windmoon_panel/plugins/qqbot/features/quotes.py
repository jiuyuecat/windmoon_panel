import os
import re
import sqlite3
import time

PD = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 插件根目录（本文件位于 features/ 子目录，上溯一级）
DB_PATH = os.path.join(PD, "data", "quotes.db")

RETENTION_DAYS = 10
DAILY_LIMIT = 10


def init_db():
    """启动时建表/建索引一次。热路径的 _conn() 不再重复执行 DDL。"""
    c = sqlite3.connect(DB_PATH)
    try:
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("""CREATE TABLE IF NOT EXISTS quotes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            uid INTEGER NOT NULL,
            gid INTEGER NOT NULL,
            content TEXT NOT NULL,
            ts INTEGER NOT NULL
        )""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_quotes_uid_gid ON quotes(uid, gid)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_quotes_ts ON quotes(ts)")
        c.commit()
    finally:
        c.close()


def _conn():
    # 仅建立连接，不再每次重跑建表/建索引（DDL 已在 init_db 启动时执行一次）
    return sqlite3.connect(DB_PATH)


_CQ_RE = re.compile(r'\[CQ:[^\]]*\]')


def strip_cq(text):
    return _CQ_RE.sub('', text).strip()


def insert_quote(uid, gid, content):
    content = strip_cq(content)
    if not content or len(content) < 2:
        return False
    conn = _conn()
    try:
        now = int(time.time())
        today_start = now - (now % 86400)
        cur = conn.execute(
            "SELECT COUNT(*) FROM quotes WHERE uid=? AND gid=? AND ts>=?",
            (uid, gid, today_start)
        )
        if cur.fetchone()[0] >= DAILY_LIMIT:
            return False
        conn.execute(
            "INSERT INTO quotes(uid, gid, content, ts) VALUES(?,?,?,?)",
            (uid, gid, content, now)
        )
        conn.commit()
        return True
    finally:
        conn.close()


def random_quote(uid, gid=None):
    conn = _conn()
    try:
        if gid:
            cur = conn.execute(
                "SELECT content FROM quotes WHERE uid=? AND gid=? ORDER BY RANDOM() LIMIT 1",
                (uid, gid)
            )
        else:
            cur = conn.execute(
                "SELECT content FROM quotes WHERE uid=? ORDER BY RANDOM() LIMIT 1",
                (uid,)
            )
        row = cur.fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def list_quotes(uid=None, gid=None, page=1, per_page=20, q=None):
    conn = _conn()
    try:
        where, params = [], []
        if uid:
            where.append("uid=?")
            params.append(uid)
        if gid:
            where.append("gid=?")
            params.append(gid)
        # 内容搜索。以前面板是在**当前这一页**里做前端过滤的，而分页又是服务端做的，
        # 结果就是「搜索只能搜到本页 20 条」—— 看着能用，其实搜不全。放到 SQL 里才对。
        if q:
            where.append("content LIKE ?")
            params.append(f"%{q}%")
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        cur = conn.execute(f"SELECT COUNT(*) FROM quotes{clause}", params)
        total = cur.fetchone()[0]
        offset = (page - 1) * per_page
        cur = conn.execute(
            f"SELECT id, uid, gid, content, ts FROM quotes{clause} ORDER BY ts DESC LIMIT ? OFFSET ?",
            params + [per_page, offset]
        )
        rows = [{"id": r[0], "uid": r[1], "gid": r[2], "content": r[3], "ts": r[4]} for r in cur.fetchall()]
        return {"total": total, "page": page, "per_page": per_page, "rows": rows}
    finally:
        conn.close()


def delete_quote(qid):
    conn = _conn()
    try:
        conn.execute("DELETE FROM quotes WHERE id=?", (qid,))
        conn.commit()
        return conn.total_changes > 0
    finally:
        conn.close()


def cleanup_old():
    cutoff = int(time.time()) - RETENTION_DAYS * 86400
    conn = _conn()
    try:
        conn.execute("DELETE FROM quotes WHERE ts < ?", (cutoff,))
        conn.commit()
    finally:
        conn.close()


def stats():
    conn = _conn()
    try:
        cur = conn.execute("SELECT COUNT(*) FROM quotes")
        total = cur.fetchone()[0]
        cur = conn.execute("SELECT COUNT(DISTINCT uid) FROM quotes")
        users = cur.fetchone()[0]
        return {"total": total, "users": users}
    finally:
        conn.close()
