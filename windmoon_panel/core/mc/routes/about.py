"""
面板概况与 EasyBot 数据导入
===========================

`/api/mc/admin/about` 只有一个消费方：「MC 服务器」主页的「从 EasyBot 导入数据」卡
（web/page.py 的迁移 IIFE），它只读 `migration` 字段，所以这里只回 migration。

导入功能是一次性的维护动作，不该在侧边栏单开一项。
"""

from flask import request

from .. import migrate
from ..ctx import error
from .common import body, fail, ok, truthy


def about():
    """给「从 EasyBot 导入数据」卡用的迁移状态。"""
    return ok(migration=migrate.status())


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
        error(f"EasyBot 导入失败: {type(e).__name__}: {e}")
        return fail(f"导入失败：{type(e).__name__}: {e}", 500)
    if report.get("error"):
        return fail(report["error"], 500)
    return ok(message=report.get("summary") or "导入完成", report=report)


ROUTES = [
    (about, "/api/mc/admin/about", ["GET"]),
    (migrate_scan, "/api/mc/admin/migrate/scan", ["POST"]),
    (migrate_run, "/api/mc/admin/migrate/run", ["POST"]),
]
