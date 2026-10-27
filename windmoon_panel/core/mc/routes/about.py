"""
面板概况与 EasyBot 数据导入
===========================

`/api/mc/admin/about` 只有一个消费方：「MC 服务器」主页的「从 EasyBot 导入数据」卡
（web/page.py 的迁移 IIFE），它只读 `migration` 字段，所以这里只回 migration。

导入流程（页面上是「上传数据库」按钮）：
    POST /api/mc/admin/migrate/upload?dry_run=1   multipart file
        → 落盘到临时目录，返回 token + 会导入多少条（不写面板库）
    POST /api/mc/admin/migrate/import             JSON {token, include_records}
        → 从 token 指向的临时目录执行导入，成功后删掉临时目录

上传支持 `EasyBot.db` 单文件，或包含 `EasyBot.db`（及同目录 `dp/`）的 zip。
不再支持填目录路径扫描 —— 面板可能跑在另一台机器上，路径往往不存在。
"""

from flask import request

from .. import migrate
from ..ctx import error
from .common import body, fail, ok, truthy


def about():
    """给「从 EasyBot 导入数据」卡用的迁移状态。"""
    return ok(migration=migrate.status())


def migrate_upload():
    """上传数据库文件。dry_run=1 只解析并返回数量，不写面板库。"""
    file = request.files.get("file")
    if not file or not file.filename:
        return fail("没有收到文件", 400)

    # multipart 的体积在 Content-Length 里，先挡一道，避免写到一半才发现太大
    length = request.content_length or 0
    if length > migrate.MAX_UPLOAD_BYTES:
        return fail("文件太大（上限 1 GB）", 413)

    try:
        prepared = migrate.prepare_upload(file, file.filename)
    except ValueError as e:
        return fail(str(e), 400)
    except OSError as e:
        error(f"EasyBot 数据库上传失败: {type(e).__name__}: {e}")
        return fail(f"保存失败：{e}", 500)

    token = prepared["token"]
    if truthy(request.args.get("dry_run")):
        info = migrate.inspect(prepared["dir"])
        if info.get("error"):
            migrate.drop_upload(token)
            return fail(info["error"], 400)
        counts = info.get("counts") or {}
        return ok(
            token=token,
            name=prepared["name"],
            db=info.get("db") or "",
            db_time=info.get("db_time") or 0,
            counts=counts,
            dp_files=info.get("dp_files") or [],
            has_dp=bool(prepared.get("dp")),
        )

    # 没带 dry_run：上传即导入（给脚本/调试用；页面走 token 那一步）
    try:
        report = migrate.run(source=prepared["dir"], include_records=False,
                             backup=True)
    finally:
        migrate.drop_upload(token)
    if report.get("error"):
        return fail(report["error"], 500)
    return ok(message=report.get("summary") or "导入完成", report=report)


def migrate_import():
    """按上传时拿到的 token 执行导入。成功后清掉临时目录。"""
    payload = body()
    token = str(payload.get("token") or "").strip()
    include_records = truthy(payload.get("include_records"))

    source = migrate.resolve_upload(token)
    if not source:
        return fail("上传的文件已过期或不存在，请重新上传", 400)

    try:
        report = migrate.run(source=source, include_records=include_records,
                             backup=True)
    except Exception as e:
        error(f"EasyBot 导入失败: {type(e).__name__}: {e}")
        return fail(f"导入失败：{type(e).__name__}: {e}", 500)

    if report.get("error"):
        return fail(report["error"], 500)

    migrate.drop_upload(token)
    return ok(message=report.get("summary") or "导入完成", report=report)


ROUTES = [
    (about, "/api/mc/admin/about", ["GET"]),
    (migrate_upload, "/api/mc/admin/migrate/upload", ["POST"]),
    (migrate_import, "/api/mc/admin/migrate/import", ["POST"]),
]
