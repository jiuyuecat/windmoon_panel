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

import json
import os
from datetime import datetime

from . import wordcloud_gen as wcg

_core = None
_log = None
_plugin_api = None          # 记下来，以后要用（重排定时任务不改路由，留个口子）
_ui = {}                    # 每轮 init 重建的定时状态：enabled / gen / hour / minute
_STATUS_CACHE = {}          # 最近一次跑定时任务的状态，页面显示用

FEATURE = "wordcloud"
COMMAND = ".词云"
ADMIN_ONLY = True

# 默认每天生成时间（config.json → wordcloud.hour / wordcloud.minute）
DEFAULT_HOUR = 21
DEFAULT_MINUTE = 0


def _is_admin(ev) -> bool:
    """管理员限定命令。事件里带了完整的 sender，不用再去够别的东西。"""
    sender = ev.data.get("sender") if isinstance(ev.data, dict) else None
    sender = sender if isinstance(sender, dict) else {}
    return sender.get("role") in ("owner", "admin")


async def _send_today_wordcloud(gid):
    """生成并推送本群今日词云，返回是否真的发出去了。

    和 `wordcloud_gen.generate_daily()` 的推送方式严格对齐：**同一句文案、同样
    把文字和图片拼在一条消息里发**，所以 `.词云` 发出来的和每天定点那条一字不差。

    刻意**不碰词频数据**（不发 `clear_words`）—— 那是每日任务收尾时干的
    （见 generate_daily 的 docstring）。手动把图发出去，但今天的词不能清，
    否则这一天剩下的消息全白统计，晚上定点那张图会明显偏小。
    """
    today = datetime.now().strftime('%Y-%m-%d')
    # PIL 渲染是秒级同步重活，丢线程池 —— 直接在事件循环里跑会把所有插件一起卡住
    img_path = await _core.run_blocking(wcg.generate_wordcloud, today, gid)
    if not (img_path and os.path.exists(img_path)):
        await _core.qq.send_group_msg(gid, "今日暂无词云数据")
        return False
    abs_path = os.path.abspath(img_path).replace('\\', '/')
    n = wcg.load_msg_count(today, gid)
    # 文字和图片拼成同一条消息——分成两条发会出现「先一句话、再一张图」，
    # 图片和它的说明被打散在两屏里
    await _core.qq.send_group_msg(
        gid, f"今日词云生成成功，共统计了{n}条消息[CQ:image,file=file:///{abs_path}]")
    return True


def _read_schedule() -> dict:
    """从 config.json 读每天的生成时间。

    **每次都重读文件**（不走 `core_api.plugin_config()`，那个是 init 时读一次的
    那份），因为页面上改完时间要立刻生效。
    """
    hour, minute = DEFAULT_HOUR, DEFAULT_MINUTE
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json"),
                  encoding="utf-8") as f:
            section = (json.load(f) or {}).get("wordcloud") or {}
        hour = int(section.get("hour", DEFAULT_HOUR))
        minute = int(section.get("minute", DEFAULT_MINUTE))
    except Exception as e:
        _warn(f"读取词云定时配置失败，用默认 {DEFAULT_HOUR}:{DEFAULT_MINUTE:02d}: "
              f"{type(e).__name__}: {e}")
    # 越界一律夹回来，别让一个手抖的 99 变成「这个任务再也不跑」
    hour = max(0, min(23, hour))
    minute = max(0, min(59, minute))
    return {"hour": hour, "minute": minute}


def _save_schedule(hour: int, minute: int) -> dict:
    """把生成时间写回 config.json，**只动 wordcloud.hour / wordcloud.minute**。

    读-改-写整份文件：别的段（main / group_control / enabled / flush_interval）
    原样保留。用 core_api.write_json 的原子写，写一半失败不会留半个文件。
    """
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            data = {}
    except Exception as e:
        return {"ok": False, "msg": f"读不到配置文件: {type(e).__name__}: {e}"}

    section = data.get("wordcloud")
    if not isinstance(section, dict):
        section = {}
    section["hour"] = int(hour)
    section["minute"] = int(minute)
    data["wordcloud"] = section
    try:
        _core.write_json(path, data)
    except Exception as e:
        return {"ok": False,
                "msg": f"写入失败（检查文件属主/权限）: {type(e).__name__}: {e}"}
    return {"ok": True}


def _schedule_daily_task(hour: int, minute: int) -> bool:
    """按新时间重排每日任务。

    ⚠️ `schedule_daily()` 是「睡到下一个触发点」的常驻协程，
    `async_runtime` **没有取消接口**，所以改时间只能靠一个「代次」把老循环作废：
    每排一次代次 +1，老循环醒来一看自己不是最新的就自动退出。

    这不是洁癖 —— 不这么做的话，页面上改两次时间，到点会**连发两份**词云。
    顺带这也修掉了一个既有隐患：插件重载时不会有任何东西取消旧循环，
    重载一次就多一个「幽灵定时器」。
    """
    _ui["gen"] = _ui.get("gen", 0) + 1
    gen = _ui["gen"]

    async def _daily_job():
        if not _ui.get("enabled", True):
            return
        if gen != _ui.get("gen"):
            return          # 排在我之后又重排过，我这轮作废
        await wcg.generate_daily()
        _record_run()

    try:
        _core.schedule_daily(hour, _daily_job, minute=minute, name="词云每日生成")
    except Exception as e:
        _warn(f"重排每日词云任务失败: {type(e).__name__}: {e}")
        return False
    _ui["hour"] = hour
    _ui["minute"] = minute
    _info(f"词云每日生成已定在 {hour:02d}:{minute:02d}")
    return True


def _record_run():
    """记一笔「刚刚跑过」，页面上显示用。"""
    try:
        _STATUS_CACHE["last_run"] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    except Exception:
        pass


def _register_page(api_obj):
    import base64
    from flask import request, jsonify

    def wordcloud_api():
        action = request.args.get("action", "groups")

        if action == "groups":
            # 群勾选在「群聊控制」那块（/api/group_control/wordcloud），这里只喂
            # 上面的「选择群组」下拉框：已启用的群 + 群名（QQ 离线时也是名字而不是
            # 一串数字）。群名取自 fetch_groups()，和群聊控制页共用同一套
            # 「拉取 + 缓存 + 合并三路来源」，一次调用拿到全部。
            groups = _core.group_control.groups_of(FEATURE)
            names = {}
            try:
                rows, _connected, _notice = _core.group_control.fetch_groups(groups)
                names = {r["id"]: r.get("name") or "" for r in rows}
            except Exception as e:
                # 拉不到就退回词云自己的群名缓存，不至于让下拉框整个空掉
                _warn(f"拉群列表失败，群名回退到本地缓存: {e}")
            out = [{"id": gid,
                    "name": names.get(gid) or wcg.load_group_name(gid) or ""}
                   for gid in groups]
            return jsonify({"groups": out})

        if action == "schedule":
            # 页面上的「每日生成时间」。get = 读当前设置，set = 存并立刻重排
            if request.method == "POST":
                payload = request.get_json(silent=True) or {}
                try:
                    hour = int(payload.get("hour"))
                    minute = int(payload.get("minute", 0))
                except (TypeError, ValueError):
                    return jsonify({"success": False, "msg": "小时/分钟必须是数字"})
                if not (0 <= hour <= 23) or not (0 <= minute <= 59):
                    return jsonify({"success": False,
                                    "msg": "小时要在 0-23、分钟要在 0-59 之间"})
                res = _save_schedule(hour, minute)
                if not res.get("ok"):
                    return jsonify({"success": False, "msg": res.get("msg", "保存失败")})
                # 存盘成功才重排任务 —— 反过来会出现「内存里改了、磁盘没改」，
                # 重启后面板显示的时间和实际跑的时间对不上
                scheduled = _schedule_daily_task(hour, minute)
                if not scheduled:
                    return jsonify({"success": False,
                                    "msg": "已写入配置，但重排定时任务失败，请重载插件"})
                return jsonify({"success": True, "hour": hour, "minute": minute,
                                "msg": f"已保存，词云将在每天 {hour:02d}:{minute:02d} 生成"})
            cur = _read_schedule()
            return jsonify({"success": True, "hour": cur["hour"], "minute": cur["minute"],
                            "enabled": bool(_ui.get("enabled", True)),
                            "last_run": _STATUS_CACHE.get("last_run", ""),
                            "groups": _core.group_control.groups_of(FEATURE)})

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

    # 同一路径注册**一个**视图并在里面按 request.method 分派 ——
    # 注册两个会被「重载替换视图函数」的机制按 endpoint 顶掉（见标准 API 的说明）
    api_obj.register_webpage(wordcloud_api, "/qq_wordcloud/api", methods=["GET", "POST"])
    from .web.page import get_html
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
    global _core, _log, _plugin_api
    _core = core_api_obj
    _log = api_obj.get_Logger()
    _plugin_api = api_obj

    wcg.set_core(core_api_obj)
    cfg = core_api_obj.plugin_config("wordcloud")

    # 群聊控制已嵌入词云管理页（web/page.py），不再生成独立页面 ——
    # page=False 只登记 feature：读写接口（页面那块调它）和 groups_of/is_enabled
    # 才有东西可查。不登记的话页面上点刷新/保存就是
    #「未注册的群聊控制功能: wordcloud」。
    core_api_obj.register_group_control(
        FEATURE, "词云", "选择哪些群启用词云", "fa-cloud", page=False
    )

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
        try:
            await _send_today_wordcloud(ev.gid)
        except Exception as e:
            _warn(f"手动生成词云失败: {type(e).__name__}: {e}")
            await core_api_obj.qq.send_group_msg(
                ev.gid, f"[CQ:at,qq={ev.uid}] 生成词云失败: {e}")

    # ---- 定时任务 ----
    # 每轮 init 都重置界面状态，并让上一轮留下的定时循环作废（见 _schedule_daily_task）
    _ui.clear()
    _ui["enabled"] = bool(cfg.get("enabled", True))
    if _ui["enabled"]:
        cur = _read_schedule()
        _schedule_daily_task(cur["hour"], cur["minute"])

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
