"""
词云
====

自动统计群聊词频，`.词云`（管理员）生成今日词云图；面板上有一个管理页面。

**分词在每条群消息上跑。** `jieba.lcut()` 是同步的，直接放在事件回调里会卡住
所有插件共享的那个事件循环 —— 所以这里全部走 `core_api.run_blocking`。
渲染（PIL，秒级）同理。

数据、字体、页面都跟着本插件走：

    assets/zt.TTF              11.7MB 字体，_find_font() 第一优先
    data/wordcloud_data/       词频 json + 渲染出来的 png
    data/group_names.json      群名缓存（图上标题要用）
"""

import os
from datetime import datetime

from . import wordcloud_gen as wcg

_core = None
_log = None

FEATURE = "wordcloud"
COMMAND = ".词云"
ADMIN_ONLY = True


def _is_admin(ev) -> bool:
    """管理员限定命令。事件里带了完整的 sender，不用再去够别的东西。"""
    sender = ev.data.get("sender") if isinstance(ev.data, dict) else None
    sender = sender if isinstance(sender, dict) else {}
    return sender.get("role") in ("owner", "admin")


async def _handle_wordcloud(ev):
    today = datetime.now().strftime('%Y-%m-%d')
    try:
        # PIL 渲染是秒级同步重活，丢线程池
        img_path = await _core.run_blocking(wcg.generate_wordcloud, today, ev.gid)
    except Exception as e:
        _warn(f"生成词云失败: {type(e).__name__}: {e}")
        await _core.qq.send_group_msg(ev.gid, f"[CQ:at,qq={ev.uid}] 生成词云失败: {e}")
        return

    if img_path and os.path.exists(img_path):
        abs_path = os.path.abspath(img_path).replace('\\', '/')
        n = wcg.load_msg_count(today, ev.gid)
        await _core.qq.send_group_msg(
            ev.gid, f"[CQ:at,qq={ev.uid}] 今日词云生成成功，共统计了{n}条消息:")
        await _core.qq.send_group_msg(ev.gid, f"[CQ:image,file=file:///{abs_path}]")
    else:
        await _core.qq.send_group_msg(ev.gid, f"[CQ:at,qq={ev.uid}] 今日暂无词云数据")


def _register_page(api_obj):
    import base64
    from flask import request, jsonify
    from .web.page import get_html

    def wordcloud_api():
        action = request.args.get("action", "groups")

        if action == "groups":
            # 原先读的是 qqbot 的 scope；现在读本功能自己的白名单，
            # 和「群聊控制」页面上勾的是同一份
            return jsonify({"groups": _core.group_control.groups_of(FEATURE)})

        if action == "generate":
            try:
                gid = int(request.args.get("gid", 0))
            except (TypeError, ValueError):
                return jsonify({"success": False, "msg": "群号不合法"})
            if not _core.group_control.is_enabled(FEATURE, gid):
                return jsonify({"success": False, "msg": "该群未启用词云"})
            date_str = datetime.now().strftime('%Y-%m-%d')
            try:
                img_path = wcg.generate_wordcloud(date_str, gid)
                if img_path and os.path.exists(img_path):
                    with open(img_path, 'rb') as f:
                        img_b64 = base64.b64encode(f.read()).decode('utf-8')
                    return jsonify({"success": True, "image": img_b64,
                                    "msg_count": wcg.load_msg_count(date_str, gid)})
                return jsonify({"success": False, "msg": "暂无数据，无法生成词云"})
            except Exception as e:
                return jsonify({"success": False, "msg": str(e)})

        if action == "test":
            # 测试词云：内置样例词频 + 临时文件，不读不写 data/wordcloud_data/
            from . import wordcloud_test as wct
            try:
                img_path = wct.generate_test_wordcloud()
                if img_path and os.path.exists(img_path):
                    with open(img_path, 'rb') as f:
                        img_b64 = base64.b64encode(f.read()).decode('utf-8')
                    wct._cleanup(img_path)
                    return jsonify({"success": True, "image": img_b64})
                return jsonify({"success": False,
                                "msg": "测试词云渲染失败，检查 assets/ 下的字体文件"})
            except Exception as e:
                return jsonify({"success": False, "msg": str(e)})

        if action == "font_metrics":
            from . import wordcloud_test as wct
            try:
                return jsonify(wct.font_metrics_info())
            except Exception as e:
                return jsonify({"font_path": None, "tests": [], "error": str(e)})

        return jsonify({"success": False, "msg": "未知操作"})

    api_obj.register_webpage(wordcloud_api, "/qq_wordcloud/api", methods=["GET"])
    api_obj.register_AJAX_webpage(get_html(), "qq_wordcloud_page")
    api_obj.register_sidebar("词云管理", "fa-cloud", "qq_wordcloud_page")


async def _preload():
    """后台预热 jieba 词典，别卡住插件加载（首条消息到达时已经热好了）。"""
    try:
        await _core.run_blocking(wcg.preload_jieba)
        _info("jieba 词典预热完成")
    except Exception as e:
        _warn(f"jieba 词典预热失败（首次分词会慢一点）: {e}")


def init(api_obj, core_api_obj):
    global _core, _log
    _core = core_api_obj
    _log = api_obj.get_Logger()

    wcg.set_core(core_api_obj)
    cfg = core_api_obj.plugin_config("wordcloud")

    core_api_obj.register_group_control(
        FEATURE, "词云", "选择哪些群启用词云统计与 .词云", "fa-cloud")

    _register_page(api_obj)
    core_api_obj.run_task(_preload(), what="jieba 预热")

    # ---- 每条消息的词频采集 ----
    @core_api_obj.on("qq.group_message")
    async def on_group_message(ev):
        if not core_api_obj.group_control.is_enabled(FEATURE, ev.gid):
            return
        if ev.text.startswith('.'):
            return
        try:
            today = datetime.now().strftime('%Y-%m-%d')
            # 分词是同步重活，丢线程池 —— 一条消息不做，全体插件一起卡
            words = await core_api_obj.run_blocking(wcg.collect_words, ev.raw)
            # 下面两步只动内存缓冲，很快；由定时任务批量落盘
            wcg.save_words(today, words, ev.gid)
            wcg.count_message(today, ev.gid)
        except Exception as e:
            _warn(f"词云采集失败: {type(e).__name__}: {e}")

    # ---- .词云 命令（管理员） ----
    @core_api_obj.on("qq.group_message")
    async def on_wordcloud_cmd(ev):
        if not ev.is_command(COMMAND):
            return
        if not core_api_obj.group_control.is_enabled(FEATURE, ev.gid):
            return
        if ADMIN_ONLY and not _is_admin(ev):
            await core_api_obj.qq.send_group_msg(
                ev.gid, f"[CQ:at,qq={ev.uid}] 你没有权限使用该指令")
            return
        await _handle_wordcloud(ev)

    # ---- 定时任务 ----
    if cfg.get("enabled", True):
        try:
            hour = int(cfg.get("hour", 21))
        except (TypeError, ValueError):
            hour = 21
        core_api_obj.schedule_daily(hour, wcg.generate_daily, name="词云每日生成")
        _info(f"词云每日生成已定在 {hour}:00")

    # 词频缓冲定时落盘。**无论词云是否启用都要跑** —— 否则内存里的缓冲永远不落盘
    try:
        interval = max(5, int(cfg.get("flush_interval", 60)))
    except (TypeError, ValueError):
        interval = 60
    core_api_obj.schedule_every(interval, wcg.flush_pending, name="词频落盘")

    # 连上后刷一遍群名缓存（词云图标题要用）
    @core_api_obj.on("qq.connected")
    async def on_connected(ev):
        try:
            names = await wcg.refresh_group_names()
            if names:
                _info(f"群名缓存已刷新，共 {len(names)} 个群")
        except Exception as e:
            _warn(f"群名缓存刷新失败（标题将回退到群号）: {e}")


def main(api, core_api):
    pass


def unload():
    # 把内存里的词频落盘，别丢
    try:
        wcg.flush_pending()
    except Exception as e:
        _warn(f"卸载时落盘词频失败: {e}")


def _info(msg):
    if _log:
        _log.info(msg)


def _warn(msg):
    if _log:
        _log.warning(msg)
