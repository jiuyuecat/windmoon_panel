import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import configq as cfg
from libertybans_query import LibertyBansDB, PunishmentType


class LibertyBansDisabledError(RuntimeError):
    pass


def _create_db():
    lb_cfg = cfg.config.get("qqbot", {}).get("libertybans", {})
    if not lb_cfg.get("enabled", False):
        raise LibertyBansDisabledError("LibertyBans 未启用")
    return LibertyBansDB(
        host=lb_cfg.get("host", "localhost"),
        port=int(lb_cfg.get("port", 3306)),
        user=lb_cfg.get("user", "root"),
        password=lb_cfg.get("password", ""),
        database=lb_cfg.get("database", "libertybans"),
        charset=lb_cfg.get("charset", "utf8mb4"),
        table_prefix=lb_cfg.get("table_prefix", "libertybans_"),
        debug=bool(lb_cfg.get("debug", False)),
    )


def punishment_status(record, now=None):
    now = now or datetime.now(timezone.utc)
    if record.removed:
        return "removed"
    if record.end_time is None:
        return "permanent"
    if record.end_time > now:
        return "active"
    return "expired"


def query_bans(username, active_only=False, limit=100):
    with _create_db() as db:
        records = db.get_punishments_by_name(
            username,
            types=[PunishmentType.BAN],
            include_removed=True,
            limit=limit,
        )
    if not active_only:
        return records
    now = datetime.now(timezone.utc)
    return [r for r in records if punishment_status(r, now) in ("active", "permanent")]


def summarize_bans(records):
    now = datetime.now(timezone.utc)
    statuses = [punishment_status(r, now) for r in records]
    return {
        "total": len(records),
        "ban": len(records),
        "mute": 0,
        "warn": 0,
        "kick": 0,
        "active": sum(s in ("active", "permanent") for s in statuses),
        "removed": statuses.count("removed"),
        "expired": statuses.count("expired"),
    }


def serialize_ban(record):
    return {
        "id": record.id,
        "type": record.type_name,
        "victim": record.victim_name,
        "reason": record.reason,
        "operator": record.operator_name or "Console",
        "scope": record.scope,
        "start_time": record.start_time.isoformat() if record.start_time else None,
        "end_time": record.end_time.isoformat() if record.end_time else None,
        "status": punishment_status(record),
        "removed": record.removed,
        "removal_reason": getattr(record, "removal_reason", None),
        "remover": getattr(record, "remover_name", None),
    }


def snapshot_ban(record):
    return {
        "id": record.id,
        "type": record.type_name,
        "reason": record.reason or "",
        "operator": record.operator_name or "Console",
        "scope": record.scope,
        "start": record.start_time.isoformat() if record.start_time else None,
        "end": record.end_time.isoformat() if record.end_time else None,
    }
