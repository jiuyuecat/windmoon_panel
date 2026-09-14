from datetime import datetime, timezone

# 包内相对导入 —— 不用 sys.path 注入。插件被框架以 plugins.qq_ban_query.main 的
# 形式导入，相对导入天然可用，也不会把本插件的目录塞进全局 sys.path 去和别的插件
# 撞同名模块。
from .libertybans_query import LibertyBansDB, PunishmentType


class LibertyBansDisabledError(RuntimeError):
    pass


# 由本插件的 init() 注入（读的是插件自己的 config.json 里的 libertybans 段）。
# 原来这里直接读 qqbot 的 configq 全局，拆出来后插件不该再去碰别人的配置。
_config = {}


def set_config(lb_cfg: dict) -> None:
    """注入 LibertyBans 连接配置。在 init() 里调用。"""
    global _config
    _config = lb_cfg if isinstance(lb_cfg, dict) else {}
    _close_cached_db()


# 连接缓存：每次查询都新建连接在面板这种低频场景下没必要，但也别一直攥着 ——
# 提供一个显式的关闭口，插件卸载时调用。
_cached = {"db": None}


def _close_cached_db():
    db = _cached.get("db")
    _cached["db"] = None
    if db is not None:
        try:
            db.close()
        except Exception:
            pass


def _create_db():
    lb_cfg = _config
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
