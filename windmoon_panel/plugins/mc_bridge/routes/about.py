"""
软件信息与 EasyBot 数据导入
===========================

「软件相关 → 软件信息」页要一眼看出：面板的 MC 桥、双向 WS、QQ 连接、数据库
各自是什么状态，装的是哪个版本，data 目录在哪。出问题时第一件事就是看这一页。

导入功能也放这里 —— 它是一次性的维护动作，不该在侧边栏单开一项。
"""

import os
import platform
import sys
import time

from flask import request

from .. import store
from ..core import db, migrate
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
    """一页看全所有子系统的状态。"""
    b = ctx.bridge()
    qq = ctx.qq()
    counts = db.stats()

    servers = store.list_servers()
    online_ids = ctx.live_server_ids()
    server_rows = [{
        "id": s.get("id"),
        "name": s.get("name"),
        "enabled": bool(s.get("enabled", True)),
        "online": bool(s.get("online")),
        "bridge": s.get("id") in online_ids,
        "ever_reported": s.get("online") is not None,
        "last_seen": s.get("last_seen") or 0,
    } for s in servers]

    data_dir = os.path.dirname(db.db_path()) if db.db_path() else ""
    db_file = _stat(db.db_path()) if db.db_path() else None

    # QQ 连接状态：OneBot 的 is_connected 只管「WS 通不通」，
    # 有连接但没登录的话也是不可用的，所以顺带把登录号带出来。
    qq_info = {"connected": ctx.qq_available(), "self_id": "", "nickname": ""}
    if qq and qq_info["connected"]:
        try:
            info = qq.get_login_info()
            if isinstance(info, dict):
                qq_info["self_id"] = str(info.get("user_id") or "")
                qq_info["nickname"] = str(info.get("nickname") or "")
        except Exception as e:
            ctx.warn(f"取 QQ 登录信息失败: {type(e).__name__}: {e}")

    return ok(
        panel={
            "version": _panel_version(),
            "python": sys.version.split()[0],
            "platform": f"{platform.system()} {platform.release()}",
            "started_at": int(_STARTED_AT),
            "uptime": int(time.time() - _STARTED_AT),
        },
        plugin={
            "name": "mc_bridge",
            "version": _plugin_version(),
            "features": [
                "服务器状态上报与工单", "双向 WebSocket 桥", "玩家 / 社交账号 / 群组数据",
                "绑定验证码流程", "群服互通", "自定义命令", "远程命令控制台",
                "图片模板与渲染",
            ],
        },
        bridge={
            "running": bool(b and b.status().get("running")),
            "host": (b.status().get("host") if b else ""),
            "port": (b.status().get("port") if b else 0),
            "path": (b.status().get("path") if b else ""),
            "online": len(online_ids),
            "last_error": (b.status().get("last_error") if b else ""),
            "sessions": b.sessions() if b else [],
        },
        qq=qq_info,
        db={"path": db.db_path(), "dir": data_dir, "file": db_file, "counts": counts},
        servers=server_rows,
        config_files=[
            # 2.3.0 起「插件配置」这个标签只对了一半：config.json 现在只是插件清单
            # （宿主按固定路径读它加载插件），桥设置已经搬进下面那个库里。
            # 路径走 normpath —— 不然页面上会显示成 `…\data\..\config.json`。
            {"name": "插件清单",
             "path": os.path.normpath(os.path.join(os.path.dirname(db.db_path()), "..",
                                                   "config.json"))},
            {"name": "桥设置", "path": db.db_path()},
            {"name": "服务器清单", "path": os.path.join(data_dir, "servers.json")},
            {"name": "玩家工单", "path": os.path.join(data_dir, "tickets.json")},
        ],
        migration=migrate.status(),
    )


def _plugin_version() -> str:
    try:
        from .. import main
        return getattr(main, "VERSION", "0.0.0")
    except Exception:
        return "0.0.0"


def _panel_version() -> str:
    """面板版本从根目录的 VERSION 文件读（没有就报未知）。"""
    here = os.path.dirname(os.path.abspath(__file__))
    for _ in range(6):
        here = os.path.dirname(here)
        candidate = os.path.join(here, "VERSION")
        if os.path.isfile(candidate):
            try:
                with open(candidate, "r", encoding="utf-8") as f:
                    return f.read().strip() or "未知"
            except OSError:
                return "未知"
    return "未知"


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
