"""EasyBot 两阶段导入：上传仅识别，持 token 确认后才写库。"""

from flask import request

from .. import migrate
from ..ctx import error
from .common import body, fail, ok


def about():
    return ok(migration=migrate.status())


def migrate_upload():
    """单 db / ZIP 自动识别；无论是否携带 dry_run 都不会自动导入。"""
    file = request.files.get("file")
    if not file or not file.filename:
        return fail("没有收到文件", 400)
    # 留出 multipart 边界和字段开销；实际文件仍由流式写入严格限制。
    if (request.content_length or 0) > migrate.MAX_UPLOAD_BYTES + 1024 * 1024:
        return fail("文件太大（上限 1 GB）", 413)
    token = ""
    try:
        prepared = migrate.prepare_upload(file, file.filename)
        token = prepared["token"]
        mode = prepared["mode"]
        if mode == "config":
            info = migrate.inspect_config_upload(prepared["dir"])
            return ok(
                token=token, name=prepared["name"], mode=mode,
                db="", db_time=0, counts={}, dp_files=info["configs"],
                has_dp=True, configs_recognized=True,
                config_errors=info["config_errors"], config_reason="",
                config_missing=info.get("config_missing") or [],
            )
        info = migrate.inspect(prepared["dir"])
        if info.get("error"):
            migrate.drop_upload(token)
            return fail(info["error"], 400)
        return ok(
            token=token, name=prepared["name"], mode=mode,
            db=info.get("db") or "", db_time=info.get("db_time") or 0,
            counts=info.get("counts") or {}, dp_files=info.get("dp_files") or [],
            has_dp=info.get("has_dp", False),
            configs_recognized=info.get("configs_recognized", False),
            config_errors=info.get("config_errors") or [],
            config_reason=info.get("config_reason") or "",
            config_missing=info.get("config_missing") or [],
        )
    except ValueError as exc:
        if token:
            migrate.drop_upload(token)
        return fail(str(exc), 400)
    except Exception as exc:
        if token:
            migrate.drop_upload(token)
        error(f"EasyBot 数据库上传失败: {type(exc).__name__}: {exc}")
        return fail(f"保存或识别失败：{exc}", 500)


def migrate_import():
    """token 同时只能有一个确认请求；确认过就清掉上传文件，成功失败都不留。

    导入本身在后台线程里跑（migrate.start_import），请求只负责启动就返回 —— 以前在
    请求里同步跑，83 万条记录要让整个面板的 HTTP 停摆几十秒。409 / 400 的语义和
    同步版一致：另一个导入在跑、同一个 token 重复提交 → 409；上传过期 → 400。
    同一个 token 重复提交时把正在跑的那次任务一起带回去，前端直接去追它的进度。"""
    payload = body()
    token = str(payload.get("token") or "").strip()
    try:
        task = migrate.start_import(token)
    except migrate.MigrationBusy as exc:
        # 同一个 token 的另一次请求还在导入 —— 文件正在用，绝不能删。
        # 是不是「同一个 token」看任务表就能分清，前端不用去猜 message。
        running = migrate.task_status(token)
        if running.get("state") == migrate.TASK_RUNNING:
            return fail(str(exc), 409, task=running)
        return fail(str(exc), 409)
    except ValueError as exc:
        return fail(str(exc), 400)
    except Exception as exc:
        error(f"EasyBot 导入启动失败: {type(exc).__name__}: {exc}")
        return fail(f"导入未能启动：{type(exc).__name__}: {exc}", 500)
    return ok(message="导入已在后台开始", task=task)


def migrate_status():
    """导入任务状态（页面轮询）。带 ?token= 查那一次；不带就给最近一次 ——
    页面切走再回来时先按最近一次的结果画，正在跑的话接着轮询。

    未登记到 API_PAGE_RULES，所以和其它 /api/mc/admin/migrate/* 一样只给管理员。"""
    token = (request.args.get("token") or "").strip()
    return ok(task=migrate.task_status(token) if token else migrate.latest_task())


def migrate_discard():
    """用户关掉确认框/换页时放弃这次上传：删掉临时目录。"""
    token = str(body().get("token") or "").strip()
    return ok(dropped=migrate.discard_upload(token))


ROUTES = [
    (about, "/api/mc/admin/about", ["GET"]),
    (migrate_upload, "/api/mc/admin/migrate/upload", ["POST"]),
    (migrate_import, "/api/mc/admin/migrate/import", ["POST"]),
    (migrate_status, "/api/mc/admin/migrate/status", ["GET"]),
    (migrate_discard, "/api/mc/admin/migrate/discard", ["POST"]),
]
