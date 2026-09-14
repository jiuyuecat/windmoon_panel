#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LibertyBans Query - 通过用户名查询 Minecraft 服务器 LibertyBans 处罚记录的 Python 库

优先使用 libertybans_simple_history 视图，fallback 手动 JOIN
支持 MySQL / MariaDB
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import List, Optional
from enum import IntEnum

import pymysql
import pymysql.cursors


class PunishmentType(IntEnum):
    """处罚类型"""
    BAN = 0
    MUTE = 1
    WARN = 2
    KICK = 3


class VictimType(IntEnum):
    """受害者类型"""
    PLAYER = 0
    IP = 1
    COMPOSITE = 2


@dataclass
class PunishmentRecord:
    """单条处罚记录"""
    id: int
    type: PunishmentType
    type_name: str
    victim_name: str
    victim_uuid: Optional[str]
    victim_type: VictimType
    operator_name: Optional[str]
    operator_uuid: Optional[str]
    reason: str
    scope: Optional[str]
    start_time: Optional[datetime]
    end_time: Optional[datetime]
    removed: bool


class LibertyBansDB:
    """
    LibertyBans 数据库查询类
    """

    def __init__(
        self,
        host: str = "localhost",
        port: int = 3306,
        user: str = "root",
        password: str = "",
        database: str = "libertybans",
        charset: str = "utf8mb4",
        table_prefix: str = "libertybans_",
        debug: bool = False,
    ):
        self.host = host
        self.port = port
        self.user = user
        self.password = password
        self.database = database
        self.charset = charset
        self.table_prefix = table_prefix
        self.debug = debug
        self._conn = None
        self._has_simple_history = None  # 缓存视图是否存在

    # ---------- 内部工具 ----------

    def _table(self, name: str) -> str:
        return f"{self.table_prefix}{name}"

    @staticmethod
    def _bin_to_uuid(binary: Optional[bytes]) -> Optional[str]:
        if not binary or len(binary) != 16:
            return None
        return str(uuid.UUID(bytes=binary))

    @staticmethod
    def _uuid_to_bin(uuid_str: str) -> bytes:
        return uuid.UUID(uuid_str).bytes

    def _log(self, msg: str):
        if self.debug:
            print(f"[DEBUG] {msg}")

    def _connect(self):
        if self._conn is None:
            self._conn = pymysql.connect(
                host=self.host,
                port=self.port,
                user=self.user,
                password=self.password,
                database=self.database,
                charset=self.charset,
                cursorclass=pymysql.cursors.DictCursor,
                autocommit=True,
                connect_timeout=3,
                read_timeout=5,
                write_timeout=5,
            )
        return self._conn

    def close(self):
        if self._conn:
            self._conn.close()
            self._conn = None

    def __enter__(self):
        self._connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def _check_simple_history(self) -> bool:
        """检查 simple_history 视图是否存在"""
        if self._has_simple_history is not None:
            return self._has_simple_history
        conn = self._connect()
        with conn.cursor() as cur:
            try:
                cur.execute(f"SELECT 1 FROM `{self._table('simple_history')}` LIMIT 1")
                self._has_simple_history = True
            except Exception:
                self._has_simple_history = False
        self._log(f"simple_history 视图存在: {self._has_simple_history}")
        return self._has_simple_history

    # ---------- 查询方法 ----------

    def get_uuid_by_name(self, username: str) -> Optional[str]:
        conn = self._connect()
        with conn.cursor() as cur:
            sql = f"""
                SELECT HEX(`uuid`) as hex_uuid
                FROM `{self._table('names')}`
                WHERE `lower_name` = LOWER(%s)
                ORDER BY `updated` DESC
                LIMIT 1
            """
            cur.execute(sql, (username,))
            row = cur.fetchone()
            if row and row.get("hex_uuid"):
                hex_uuid = row["hex_uuid"]
                return f"{hex_uuid[:8]}-{hex_uuid[8:12]}-{hex_uuid[12:16]}-{hex_uuid[16:20]}-{hex_uuid[20:]}"
            return None

    def get_name_by_uuid(self, uuid_bin: bytes) -> Optional[str]:
        conn = self._connect()
        with conn.cursor() as cur:
            sql = f"""
                SELECT `name`
                FROM `{self._table('names')}`
                WHERE `uuid` = %s
                ORDER BY `updated` DESC
                LIMIT 1
            """
            cur.execute(sql, (uuid_bin,))
            row = cur.fetchone()
            return row["name"] if row else None

    def get_name_by_uuid_str(self, uuid_str: str) -> Optional[str]:
        try:
            return self.get_name_by_uuid(self._uuid_to_bin(uuid_str))
        except ValueError:
            return None

    def get_punishments_by_name(
        self,
        username: str,
        types: Optional[List[PunishmentType]] = None,
        include_removed: bool = True,
        limit: int = 100,
    ) -> List[PunishmentRecord]:
        """
        通过用户名查询历史处罚记录
        优先使用 simple_history 视图
        """
        if self._check_simple_history():
            return self._get_from_simple_history(username, types, include_removed, limit)
        return self._get_from_manual_join(username, types, include_removed, limit)

    def _get_from_simple_history(
        self,
        username: str,
        types: Optional[List[PunishmentType]] = None,
        include_removed: bool = True,
        limit: int = 100,
    ) -> List[PunishmentRecord]:
        """通过 simple_history 视图查询"""
        type_filter = ""
        if types:
            type_filter = f"AND `type` IN ({','.join(str(int(t)) for t in types)})"

        removed_filter = ""
        if not include_removed:
            removed_filter = "AND `removal_reason` IS NULL"

        conn = self._connect()
        with conn.cursor() as cur:
            # simple_history 视图字段（根据 LibertyBans 源码推断）
            # 通常包含: id, type, victim_type, victim_uuid, victim_address,
            #          operator, reason, scope, start, end,
            #          removal_reason, remover, ...
            # 但不同版本可能有差异，用 * 查询后动态处理
            sql = f"""
                SELECT *
                FROM `{self._table('simple_history')}`
                WHERE `victim_uuid` = (
                    SELECT `uuid` FROM `{self._table('names')}`
                    WHERE `lower_name` = LOWER(%s)
                    ORDER BY `updated` DESC LIMIT 1
                )
                {type_filter}
                {removed_filter}
                ORDER BY `start` DESC
                LIMIT %s
            """
            self._log(f"视图查询 SQL")
            cur.execute(sql, (username, limit))
            rows = cur.fetchall()
            self._log(f"视图查询返回 {len(rows)} 条")
            return self._parse_simple_history_rows(rows, username)

    def _parse_simple_history_rows(self, rows: List[dict], username: str) -> List[PunishmentRecord]:
        """解析 simple_history 视图返回的行"""
        records = []
        for row in rows:
            # 动态获取字段，兼容不同版本
            pid = row.get("id") or row.get("punishment_id") or 0
            ptype_val = row.get("type") or 0
            reason = row.get("reason") or ""
            scope = row.get("scope")
            start_ts = row.get("start")
            end_ts = row.get("end")

            # victim
            victim_uuid = self._bin_to_uuid(row.get("victim_uuid"))
            victim_type = row.get("victim_type", 0)
            victim_name = row.get("victim_name") or username

            # operator
            operator_uuid = self._bin_to_uuid(row.get("operator"))
            operator_name = row.get("operator_name")
            if not operator_name and operator_uuid:
                operator_name = self.get_name_by_uuid_str(operator_uuid)

            # removed
            removed = row.get("removal_reason") is not None or row.get("remover") is not None

            start_dt = self._parse_timestamp(start_ts)
            end_dt = self._parse_timestamp(end_ts)
            ptype = PunishmentType(ptype_val)

            records.append(PunishmentRecord(
                id=pid,
                type=ptype,
                type_name=ptype.name,
                victim_name=victim_name,
                victim_uuid=victim_uuid,
                victim_type=VictimType(victim_type),
                operator_name=operator_name,
                operator_uuid=operator_uuid,
                reason=reason,
                scope=scope,
                start_time=start_dt,
                end_time=end_dt,
                removed=removed,
            ))
        return records

    def _get_from_manual_join(
        self,
        username: str,
        types: Optional[List[PunishmentType]] = None,
        include_removed: bool = True,
        limit: int = 100,
    ) -> List[PunishmentRecord]:
        """手动 JOIN 查询（fallback）"""
        victim_uuid_str = self.get_uuid_by_name(username)
        self._log(f"手动查询 UUID: {victim_uuid_str}")

        if not victim_uuid_str:
            return self._get_fallback_by_name_join(username, types, include_removed, limit)

        victim_uuid_bin = self._uuid_to_bin(victim_uuid_str)
        return self._query_punishments_by_uuid_bin(
            victim_uuid_bin, username, types, include_removed, limit
        )

    def _query_punishments_by_uuid_bin(
        self,
        victim_uuid_bin: bytes,
        username: str,
        types: Optional[List[PunishmentType]] = None,
        include_removed: bool = True,
        limit: int = 100,
    ) -> List[PunishmentRecord]:
        type_filter = ""
        if types:
            type_filter = f"AND p.`type` IN ({','.join(str(int(t)) for t in types)})"

        removed_filter = ""
        if not include_removed:
            removed_filter = "AND h.`id` IS NULL"

        conn = self._connect()
        with conn.cursor() as cur:
            sql = f"""
                SELECT
                    p.`id` AS punishment_id,
                    p.`type` AS punishment_type,
                    p.`operator` AS operator_uuid_bin,
                    p.`reason` AS reason,
                    p.`scope` AS scope,
                    p.`start` AS start_time,
                    p.`end` AS end_time,
                    v.`type` AS victim_type,
                    v.`uuid` AS victim_uuid_bin,
                    h.`id` AS history_id
                FROM `{self._table('punishments')}` p
                INNER JOIN `{self._table('victims')}` v ON p.`id` = v.`id`
                LEFT JOIN `{self._table('history')}` h ON p.`id` = h.`id`
                WHERE v.`uuid` = %s
                  {type_filter}
                  {removed_filter}
                ORDER BY p.`start` DESC
                LIMIT %s
            """
            cur.execute(sql, (victim_uuid_bin, limit))
            rows = cur.fetchall()
            self._log(f"手动查询返回 {len(rows)} 条")
            return self._parse_manual_rows(rows, username)

    def _get_fallback_by_name_join(
        self,
        username: str,
        types: Optional[List[PunishmentType]] = None,
        include_removed: bool = True,
        limit: int = 100,
    ) -> List[PunishmentRecord]:
        type_filter = ""
        if types:
            type_filter = f"AND p.`type` IN ({','.join(str(int(t)) for t in types)})"

        removed_filter = ""
        if not include_removed:
            removed_filter = "AND h.`id` IS NULL"

        conn = self._connect()
        with conn.cursor() as cur:
            sql = f"""
                SELECT
                    p.`id` AS punishment_id,
                    p.`type` AS punishment_type,
                    p.`operator` AS operator_uuid_bin,
                    p.`reason` AS reason,
                    p.`scope` AS scope,
                    p.`start` AS start_time,
                    p.`end` AS end_time,
                    v.`type` AS victim_type,
                    v.`uuid` AS victim_uuid_bin,
                    h.`id` AS history_id,
                    n.`name` AS victim_name
                FROM `{self._table('punishments')}` p
                INNER JOIN `{self._table('victims')}` v ON p.`id` = v.`id`
                INNER JOIN `{self._table('names')}` n ON v.`uuid` = n.`uuid`
                LEFT JOIN `{self._table('history')}` h ON p.`id` = h.`id`
                WHERE n.`lower_name` = LOWER(%s)
                  {type_filter}
                  {removed_filter}
                GROUP BY p.`id`
                ORDER BY p.`start` DESC
                LIMIT %s
            """
            cur.execute(sql, (username, limit))
            rows = cur.fetchall()
            self._log(f"fallback 查询返回 {len(rows)} 条")
            return self._parse_manual_rows(rows, username)

    def _parse_manual_rows(self, rows: List[dict], username: str) -> List[PunishmentRecord]:
        records = []
        for row in rows:
            operator_uuid = self._bin_to_uuid(row.get("operator_uuid_bin"))
            victim_uuid = self._bin_to_uuid(row.get("victim_uuid_bin"))

            operator_name = None
            if operator_uuid:
                operator_name = self.get_name_by_uuid_str(operator_uuid)

            start_dt = self._parse_timestamp(row.get("start_time"))
            end_dt = self._parse_timestamp(row.get("end_time"))
            ptype = PunishmentType(row["punishment_type"])
            victim_name = row.get("victim_name", username)

            records.append(PunishmentRecord(
                id=row["punishment_id"],
                type=ptype,
                type_name=ptype.name,
                victim_name=victim_name,
                victim_uuid=victim_uuid,
                victim_type=VictimType(row.get("victim_type", 0)),
                operator_name=operator_name,
                operator_uuid=operator_uuid,
                reason=row.get("reason", ""),
                scope=row.get("scope"),
                start_time=start_dt,
                end_time=end_dt,
                removed=row.get("history_id") is not None,
            ))
        return records

    def get_punishments_by_uuid(
        self,
        uuid_str: str,
        types: Optional[List[PunishmentType]] = None,
        include_removed: bool = True,
        limit: int = 100,
    ) -> List[PunishmentRecord]:
        username = self.get_name_by_uuid_str(uuid_str) or "Unknown"
        if self._check_simple_history():
            type_filter = ""
            if types:
                type_filter = f"AND `type` IN ({','.join(str(int(t)) for t in types)})"
            removed_filter = ""
            if not include_removed:
                removed_filter = "AND `removal_reason` IS NULL"
            conn = self._connect()
            with conn.cursor() as cur:
                sql = f"""
                    SELECT * FROM `{self._table('simple_history')}`
                    WHERE `victim_uuid` = %s
                    {type_filter}
                    {removed_filter}
                    ORDER BY `start` DESC
                    LIMIT %s
                """
                cur.execute(sql, (self._uuid_to_bin(uuid_str), limit))
                rows = cur.fetchall()
                return self._parse_simple_history_rows(rows, username)
        else:
            victim_uuid_bin = self._uuid_to_bin(uuid_str)
            return self._query_punishments_by_uuid_bin(
                victim_uuid_bin, username, types, include_removed, limit
            )

    def get_active_punishments_by_name(
        self,
        username: str,
        types: Optional[List[PunishmentType]] = None,
    ) -> List[PunishmentRecord]:
        all_records = self.get_punishments_by_name(
            username, types=types, include_removed=False, limit=100,
        )
        now = datetime.now(timezone.utc)
        active = []
        for r in all_records:
            if r.end_time is None or r.end_time > now:
                active.append(r)
        return active

    # ---------- 诊断 ----------

    def diagnose_player(self, username: str) -> dict:
        result = {
            "username": username,
            "uuid_from_names": None,
            "names_count": 0,
            "victims_count": 0,
            "punishments_count": 0,
            "simple_history_exists": self._check_simple_history(),
            "sample_records": [],
        }
        conn = self._connect()
        with conn.cursor() as cur:
            sql = f"SELECT HEX(`uuid`) as hex_uuid, `name`, `lower_name`, `updated` FROM `{self._table('names')}` WHERE `lower_name` = LOWER(%s)"
            cur.execute(sql, (username,))
            names_rows = cur.fetchall()
            result["names_count"] = len(names_rows)
            if names_rows:
                result["uuid_from_names"] = self._hex_to_uuid(names_rows[0]["hex_uuid"])
                result["names_records"] = names_rows

            if result["uuid_from_names"]:
                uuid_bin = self._uuid_to_bin(result["uuid_from_names"])
                sql = f"SELECT COUNT(*) as cnt FROM `{self._table('victims')}` WHERE `uuid` = %s"
                cur.execute(sql, (uuid_bin,))
                result["victims_count"] = cur.fetchone()["cnt"]

                sql = f"""
                    SELECT COUNT(*) as cnt
                    FROM `{self._table('punishments')}` p
                    INNER JOIN `{self._table('victims')}` v ON p.`id` = v.`id`
                    WHERE v.`uuid` = %s
                """
                cur.execute(sql, (uuid_bin,))
                result["punishments_count"] = cur.fetchone()["cnt"]

            if result["simple_history_exists"]:
                try:
                    sql = f"SELECT * FROM `{self._table('simple_history')}` LIMIT 1"
                    cur.execute(sql)
                    row = cur.fetchone()
                    result["simple_history_columns"] = list(row.keys()) if row else []
                except Exception as e:
                    result["simple_history_error"] = str(e)

        return result

    @staticmethod
    def _hex_to_uuid(hex_str: str) -> str:
        return f"{hex_str[:8]}-{hex_str[8:12]}-{hex_str[12:16]}-{hex_str[16:20]}-{hex_str[20:]}"

    # ---------- 辅助 ----------

    @staticmethod
    def _parse_timestamp(ts) -> Optional[datetime]:
        if ts is None:
            return None
        if isinstance(ts, datetime):
            return ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts
        if isinstance(ts, (int, float)):
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        return None

    def get_all_names(self, username_pattern: Optional[str] = None, limit: int = 100) -> List[dict]:
        conn = self._connect()
        with conn.cursor() as cur:
            if username_pattern:
                sql = f"""
                    SELECT DISTINCT `name`, HEX(`uuid`) as hex_uuid, `updated`
                    FROM `{self._table('names')}`
                    WHERE `lower_name` LIKE LOWER(%s)
                    ORDER BY `updated` DESC
                    LIMIT %s
                """
                cur.execute(sql, (f"%{username_pattern}%", limit))
            else:
                sql = f"""
                    SELECT `name`, HEX(`uuid`) as hex_uuid, MAX(`updated`) as updated
                    FROM `{self._table('names')}`
                    GROUP BY `uuid`
                    ORDER BY updated DESC
                    LIMIT %s
                """
                cur.execute(sql, (limit,))
            return cur.fetchall()

    def get_statistics(self, username: str) -> dict:
        records = self.get_punishments_by_name(username, include_removed=True, limit=9999)
        stats = {
            "total": len(records),
            "ban": 0, "mute": 0, "warn": 0, "kick": 0,
            "active": 0, "removed": 0,
        }
        now = datetime.now(timezone.utc)
        for r in records:
            stats[r.type_name.lower()] += 1
            if r.removed:
                stats["removed"] += 1
            elif r.end_time is None or r.end_time > now:
                stats["active"] += 1
        return stats

    def raw_query(self, sql: str, params: tuple = ()) -> List[dict]:
        conn = self._connect()
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()


# ---------- 便捷函数 ----------

def query_player_history(
    username: str,
    host: str = "localhost",
    port: int = 3306,
    user: str = "root",
    password: str = "",
    database: str = "libertybans",
    table_prefix: str = "libertybans_",
) -> List[PunishmentRecord]:
    with LibertyBansDB(
        host=host, port=port, user=user, password=password,
        database=database, table_prefix=table_prefix,
    ) as db:
        return db.get_punishments_by_name(username)


# ---------- CLI ----------

if __name__ == "__main__":
    import argparse
    import json

    parser = argparse.ArgumentParser(description="LibertyBans 处罚记录查询工具")
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=3306)
    parser.add_argument("--user", default="root")
    parser.add_argument("--password", default="")
    parser.add_argument("--database", default="libertybans")
    parser.add_argument("--prefix", default="libertybans_")
    parser.add_argument("--active", action="store_true")
    parser.add_argument("--stats", action="store_true")
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--diagnose", action="store_true")
    parser.add_argument("--view", action="store_true", help="强制使用 simple_history 视图")
    parser.add_argument("--manual", action="store_true", help="强制使用手动 JOIN")
    parser.add_argument("username")

    args = parser.parse_args()

    with LibertyBansDB(
        host=args.host, port=args.port, user=args.user,
        password=args.password, database=args.database,
        table_prefix=args.prefix, debug=args.debug,
    ) as db:
        if args.diagnose:
            result = db.diagnose_player(args.username)
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        elif args.stats:
            stats = db.get_statistics(args.username)
            print(json.dumps(stats, ensure_ascii=False, indent=2))
        else:
            if args.manual:
                db._has_simple_history = False
            elif args.view:
                db._has_simple_history = True

            if args.active:
                records = db.get_active_punishments_by_name(args.username)
            else:
                records = db.get_punishments_by_name(args.username)

            if not records:
                print(f"未找到玩家 {args.username} 的处罚记录")
            else:
                print(f"{'ID':<12} {'类型':<8} {'操作者':<16} {'原因':<30} {'开始时间':<20} {'结束时间':<20} {'状态':<8}")
                print("-" * 116)
                for r in records:
                    status = "已撤销" if r.removed else ("生效中" if (r.end_time is None or r.end_time > datetime.now(timezone.utc)) else "已过期")
                    start = r.start_time.strftime("%Y-%m-%d %H:%M") if r.start_time else "N/A"
                    end = r.end_time.strftime("%Y-%m-%d %H:%M") if r.end_time else "永久"
                    op = r.operator_name or "Console"
                    print(f"{r.id:<12} {r.type_name:<8} {op:<16} {r.reason:<30} {start:<20} {end:<20} {status:<8}")