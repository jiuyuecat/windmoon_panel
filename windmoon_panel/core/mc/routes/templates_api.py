"""
图片模板接口
============

「扩展管理 → 图片模板」页用：

    GET    /api/mc/admin/templates                包列表 + 关键词摘要 + 渲染器状态
    POST   /api/mc/admin/templates/install        zip / .ezimg 上传安装（base64 传，见下）
    POST   /api/mc/admin/templates/delete         删包（连关键词与设置一起清）
    GET    /api/mc/admin/templates/export         把一个包打成 zip 下载
    GET    /api/mc/admin/templates/keywords       某包的关键词配置
    POST   /api/mc/admin/templates/keywords/save  存关键词
    POST   /api/mc/admin/templates/preview        试渲染一张图 → 返回 base64 预览

**上传为什么用 base64 而不是 multipart**：面板没有装 multipart 解析的前置配置
（Flask 的 `MAX_CONTENT_LENGTH` 也没为此调过），而 zip 包通常几 MB；
base64 塞进 JSON 请求体是这里最省事、最不容易在部署环境上翻车的做法
（`request.get_json()` 本来就在用）。代价是体积大 1/3，对模板包这个量级无所谓。
"""

import base64
import binascii
from io import BytesIO

from flask import request, send_file

from .. import ctx, templates
from ..ezimg import is_ezimg, ezimg_to_zip
from .common import body, fail, ok


def _server_ids() -> set:
    return {str(s["id"]) for s in ctx.server_options()}


def _package_row(pkg: dict, keywords: dict) -> dict:
    """包列表里的一行。**不把 manifest 原样吐给前端** —— 里面有大段的模板
    设置 schema，页面上用不到，白白撑大响应。"""
    return {
        "id": pkg["id"],
        "name": pkg["name"],
        "description": pkg["description"],
        "version": pkg["version"],
        "authors": pkg["authors"],
        "tags": pkg["tags"],
        "icon": pkg["icon"],
        "dependencies": pkg["dependencies"],
        "folder": pkg["folder"],
        "settings_path": pkg["settings_path"],
        "settings_allow": pkg["settings_allow"],
        "templates": pkg["templates"],
        "mtime": pkg["mtime"],
        "size": pkg["size"],
        "keywords": keywords.get(pkg["id"]) or {},
    }


def templates_get():
    """包列表。顺带把渲染器状态一起回 —— 页面上「能不能出图」要在同一屏说清楚。"""
    packages, broken = templates.list_packages()
    kws = templates.keyword_summary()
    service = ctx.render_service()
    return ok(
        items=[_package_row(p, kws) for p in packages],
        broken=broken,
        root=templates.package_root(),
        renderer=(service.status() if service else {}),
    )


def templates_install():
    """装一个包。`zip` 是 base64 的文件内容，zip 或 EasyBot 的 .ezimg 都收。"""
    payload = body()
    raw = str(payload.get("zip") or "")
    if not raw:
        return fail("没有收到文件内容")
    if "," in raw[:80] and raw.lstrip().startswith("data:"):
        raw = raw.split(",", 1)[1]              # data:application/zip;base64,xxx
    try:
        data = base64.b64decode(raw, validate=False)
    except (binascii.Error, ValueError) as e:
        return fail(f"文件内容不是合法的 base64：{e}")
    if not data:
        return fail("文件是空的")
    if len(data) > 80 * 1024 * 1024:
        return fail("文件太大（超过 80MB）")

    # EasyBot 的 .ezimg 先转成标准 zip，再走同一套安装逻辑；普通 zip 原样不动。
    # 80MB 上限按解码后的原始字节算（上面已校验），转换后的体积由 install_zip 自己把关。
    try:
        if is_ezimg(data):
            data = ezimg_to_zip(data)
    except ValueError as e:
        return fail(f"ezimg 模板包解析失败：{e}")

    result = templates.install_zip(data, overwrite=bool(payload.get("overwrite")))
    if not result.get("ok"):
        # 冲突时回 200 + conflict 标记：页面要弹「覆盖安装」的二次确认，
        # 用 4xx 会让前端的统一错误处理先把 toast 弹出来，体验是「先报错再问」。
        if result.get("conflict"):
            return ok(conflict=True, id=result.get("id"), name=result.get("name"),
                      message=result["message"])
        return fail(result.get("message") or "安装失败")
    return ok(message=result.get("message"), id=result.get("id"))


def templates_delete():
    payload = body()
    pid = str(payload.get("id") or "").strip()
    if not pid:
        return fail("缺少模板包 id")
    result = templates.delete_package(pid)
    if not result.get("ok"):
        return fail(result.get("message") or "删除失败")
    return ok(message=result["message"])


def templates_export():
    """把一个模板包打成 zip 下载。必须走 GET —— 只有 GET 才能用 `<a>`/导航
    触发浏览器下载；响应走 send_file，错误仍按本文件约定返回 JSON。"""
    pid = str(request.args.get("id") or "").strip()
    result = templates.export_zip(pid)
    if not result:
        return fail("模板包不存在或无法导出", 404)
    data, filename = result
    resp = send_file(
        BytesIO(data),
        mimetype="application/zip",
        as_attachment=True,
        download_name=filename,
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


def keywords_get():
    pid = str(request.args.get("id") or "").strip()
    pkg = templates.get_package(pid)
    if pkg is None:
        return fail("模板包不存在", 404)
    return ok(
        item={"pid": pid, "kvs": templates.keywords_of(pid)},
        templates=[{"key": t["key"], "name": t["name"], "width": t["width"]}
                   for t in pkg["templates"]],
        servers=[{"id": s["id"], "name": s["name"]} for s in ctx.server_options()],
    )


def keywords_save():
    payload = body()
    pid = str(payload.get("pid") or "").strip()
    pkg = templates.get_package(pid)
    if pkg is None:
        return fail("模板包不存在", 404)
    keys = {t["key"] for t in pkg["templates"]}
    items = templates.clean_keywords(payload.get("kvs"), _server_ids(), keys)
    # 认不出的模板 key 被丢掉时**要说出来**：用户配了一堆词却一个都没生效，
    # 页面必须能告诉他「有 N 条指向了不存在的模板」。
    dropped = 0
    raw_items = payload.get("kvs") if isinstance(payload.get("kvs"), list) else []
    for item in raw_items:
        if isinstance(item, dict) and str(item.get("key") or "") not in keys:
            dropped += 1
    templates.save_keywords(pid, items)
    msg = f"已保存「{pkg['name']}」的关键词"
    if dropped:
        msg += f"（有 {dropped} 条指向了不存在的模板，已忽略）"
    return ok(message=msg, item={"pid": pid, "kvs": items})


def templates_preview():
    """试渲染一张图。

    返回的 PNG 用 base64 塞在 JSON 里（不走文件路径）—— 预览是**一次性**的，
    落盘再让页面去取等于多一个要清理的中间产物。图不大（几百 KB）时这样最省事。
    """
    payload = body()
    pid = str(payload.get("pid") or "").strip()
    key = str(payload.get("key") or "").strip()
    found = templates.get_template(pid, key)
    if not found:
        return fail("模板不存在", 404)

    server_id = str(payload.get("server_id") or "").strip()
    player = str(payload.get("player_name") or "").strip()
    uid = str(payload.get("user_id") or "").strip()
    if server_id and server_id not in _server_ids():
        server_id = ""

    context = templates.build_context(
        user_id=uid, player_name=player, server_id=server_id,
        is_bind=bool(player),
        extra={"type": "preview"})

    service = ctx.render_service()
    if service is None:
        return fail("面板没有启用图片渲染服务")
    status = service.status()
    if not status.get("engine_effective"):
        return fail("还没有可用的渲染引擎，先去「系统设置 → 图片渲染」配好")

    try:
        # 渲染是阻塞的（无头浏览器几秒起步），而这里是 Flask 线程 —— 既不能自己
        # 直接调（会卡住请求线程的其它工作），也不能原地 await 协程（这里没有循环）。
        # 所以交给系统异步循环：`call` 把协程投过去等结果，`arender_template`
        # 内部再把真正阻塞的那步丢进线程池。
        png = ctx.call(templates.arender_template(pid, key, context),
                       timeout=90, what="试渲染模板")
    except Exception as e:
        return ok(png="", error=f"{type(e).__name__}: {e}",
                  message=f"渲染失败：{type(e).__name__}: {e}")

    return ok(
        png=base64.b64encode(png).decode("ascii"),
        bytes=len(png),
        engine=status.get("engine_effective"),
        url=(f"{ctx.panel_base_url()}/template/proxy/{pid}/"
             f"{found['template']['path']}"),
        message=f"渲染成功（{len(png)} 字节）",
    )


ROUTES = [
    (templates_get, "/api/mc/admin/templates", ["GET"]),
    (templates_install, "/api/mc/admin/templates/install", ["POST"]),
    (templates_delete, "/api/mc/admin/templates/delete", ["POST"]),
    (templates_export, "/api/mc/admin/templates/export", ["GET"]),
    (keywords_get, "/api/mc/admin/templates/keywords", ["GET"]),
    (keywords_save, "/api/mc/admin/templates/keywords/save", ["POST"]),
    (templates_preview, "/api/mc/admin/templates/preview", ["POST"]),
]
