"""
面板概况与 EasyBot 数据导入
===========================

「软件信息」页已删除，但 `/api/mc/admin/about` 等接口保留：`migration` 字段给
「MC 服务器」主页的「从 EasyBot 导入数据」卡用。

导入功能是一次性的维护动作，不该在侧边栏单开一项。
"""

import os
import platform
import sys
import time

from flask import request

from .. import db, migrate
from . import ctx
from .common import body, fail, ok, truthy

# 进程启动时间。用来算「已运行」——面板是常驻进程，这个值等于面板的启动时刻。
_STARTED_AT = time.time()


def _stat(path: str):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return {"size": st.st_size, "mtime": int(st.st_mtime)}


def about():
    """一页看全面板版本与数据概况。"""
    counts = db.stats()

    data_dir = os.path.dirname(db.db_path()) if db.db_path() else ""
    db_file = _stat(db.db_path()) if db.db_path() else None

    return ok(
        panel={
            "version": _panel_version(),
            "python": sys.version.split()[0],
            "platform": f"{platform.system()} {platform.release()}",
            "started_at": int(_STARTED_AT),
            "uptime": int(time.time() - _STARTED_AT),
        },
        db={"path": db.db_path(), "dir": data_dir, "file": db_file, "counts": counts},
        config_files=[
            # 从 3.9.0 起没有插件清单了：代码在 core/mc/，数据只有一个库文件，
            # 桥设置、服务器清单、工单、玩家全在里面。
            {"name": "数据库", "path": db.db_path()},
            {"name": "数据目录", "path": data_dir},
        ],
        migration=migrate.status(),
    )


def _panel_version() -> str:
    """面板版本由 main.py 在启动时注入，不再靠目录层级去找 VERSION 文件。"""
    return ctx.panel_version() or "未知"


def migrate_status():
    return ok(**migrate.status())


def migrate_scan():
    """只扫描不写库：先让人看见「会导入多少」，再决定要不要真的导。"""
    payload = body()
    path = str(payload.get("path") or request.args.get("path") or "").strip()
    found = path or migrate.find_source()
    if not found:
        return fail("没找到 EasyBot.db，请手动指定路径")
    info = migrate.inspect(found)
    if info.get("error"):
        return fail(info["error"])
    return ok(**info)


def migrate_run():
    """执行导入。**这是会写库的操作**，所以前端有二次确认。

    `include_records` 默认关：83 万条历史记录会让这次请求跑很久，
    多数人不需要它们。
    """
    payload = body()
    path = str(payload.get("path") or "").strip()
    include_records = truthy(payload.get("include_records"))
    backup = payload.get("backup")
    backup = True if backup is None else truthy(backup)

    try:
        report = migrate.run(source=path or None,
                             include_records=include_records,
                             backup=backup)
    except Exception as e:
        ctx.error(f"EasyBot 导入失败: {type(e).__name__}: {e}")
        return fail(f"导入失败：{type(e).__name__}: {e}", 500)
    if report.get("error"):
        return fail(report["error"], 500)
    return ok(message=report.get("summary") or "导入完成", report=report)


def migrate_retry_records():
    """补导历史记录（先跑过一次不带记录的导入之后用）。"""
    payload = body()
    path = str(payload.get("path") or "").strip()
    try:
        report = migrate.import_records(source=path or None)
    except Exception as e:
        return fail(f"导入记录失败：{type(e).__name__}: {e}", 500)
    if report.get("error"):
        return fail(report["error"], 500)
    return ok(message=report.get("summary") or "记录导入完成", report=report)


def clear_records():
    """清掉所有历史记录（导入错了要能回退）。"""
    payload = body()
    if str(payload.get("confirm") or "") != "确认":
        return fail('二次确认失败：请在确认框里输入「确认」')

    def _run(conn):
        cur = conn.execute("DELETE FROM player_record")
        return cur.rowcount
    removed = db._exec_write(_run)
    return ok(message=f"已清掉 {removed} 条历史记录", removed=removed)


ROUTES = [
    (about, "/api/mc/admin/about", ["GET"]),
    (migrate_status, "/api/mc/admin/migrate", ["GET"]),
    (migrate_scan, "/api/mc/admin/migrate/scan", ["POST"]),
    (migrate_run, "/api/mc/admin/migrate/run", ["POST"]),
    (migrate_retry_records, "/api/mc/admin/migrate/records", ["POST"]),
    (clear_records, "/api/mc/admin/migrate/clear-records", ["POST"]),
]
