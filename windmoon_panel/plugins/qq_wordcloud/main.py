"""
词云
====

自动统计群聊词频，`.词云`（管理员）生成今日词云图；面板上有一个管理页面。

**分词在每条群消息上跑。** `jieba.lcut()` 是同步的，直接放在事件回调里会卡住
所有插件共享的那个事件循环 —— 所以这里全部走 `core_api.run_blocking`。
渲染（PIL，秒级）同理。

数据、字体、页面都跟着本插件走：

    字体不再随仓库分发，由 _find_font() 回退到系统字体
    data/{日期}.json           词频 + 消息条数（丢不得，当天统计靠它）
    data/wordcloud_picture/    渲染出来的 png（可以随便删，重新生成就有）
    data/group_names.json      群名缓存（图上标题要用）

json 和 png 刻意分开放：部署时只想带必须的数据、不想拿旧产物覆盖线上，
一眼就能分出哪个是哪个。
"""

import json
import os
from datetime import datetime

from . import wordcloud_gen as wcg

_core = None
_log = None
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

    文案走 `wcg.build_push_message()`，和 `wordcloud_gen.generate_daily()` 是
    **同一个函数** —— `.词云` 发出来的和每天定点那条天然一字不差（以前是两处
    各写一遍 f-string、靠注释提醒同步，现在从源头上不可能发得不一样）。
    同样把文字和图片拼在一条消息里发。

    刻意**不碰词频数据**（不发 `clear_words`）—— 那是每日任务收尾时干的
    （见 generate_daily 的 docstring）。手动把图发出去，但今天的词不能清，
    否则这一天剩下的消息全白统计，晚上定点那张图会明显偏小。
    """
    today = datetime.now().strftime('%Y-%m-%d')
    # PIL 渲染是秒级同步重活，丢线程池 —— 直接在事件循环里跑会把所有插件一起卡住
    img_path = await _core.run_blocking(wcg.generate_wordcloud, today, gid, pool="render")
    if not (img_path and os.path.exists(img_path)):
        await _core.qq.send_group_msg(gid, "今日暂无词云数据")
        return False
    abs_path = os.path.abspath(img_path).replace('\\', '/')
    n = wcg.load_msg_count(today, gid)
    # 文字和图片拼成同一条消息——分成两条发会出现「先一句话、再一张图」，
    # 图片和它的说明被打散在两屏里。文案走共享函数（见 build_push_message），
    # 一言库首读 5MB 是同步活，丢线程池（和上面渲染同一个道理）。
    msg = await _core.run_blocking(wcg.build_push_message, n, abs_path)
    await _core.qq.send_group_msg(gid, msg)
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


_daily_future = None  # 当前每日生成任务的 Future；重排时间时先 cancel 掉旧的


def _schedule_daily_task(hour: int, minute: int) -> bool:
    """按新时间重排每日任务。

    重排前先取消上一条每日任务的 Future（它正睡在 asyncio.sleep 里，
    cancel 会让它立刻醒来退出），不再靠「代次计数器」等它自己睡醒。
    插件卸载/重载时由 loader 调 `runtime.cancel_owner(插件名)` 统一取消
    本插件名下所有定时任务（含下面那条落盘循环），owner 由 CoreAPI
    从加载上下文自动打上，不会留幽灵定时器。

    注意这里只 cancel `_daily_future`，不能调 `cancel_my_tasks()` ——
    那会把词频落盘的 `schedule_every` 一起干掉，而调本函数的页面操作
    并不会重新创建落盘循环。
    """
    global _daily_future
    if _daily_future is not None:
        _daily_future.cancel()
        _daily_future = None

    async def _daily_job():
        if not _ui.get("enabled", True):
            return
        await wcg.generate_daily()
        _record_run()

    try:
        _daily_future = _core.schedule_daily(
            hour, _daily_job, minute=minute, name="词云每日生成")
    except Exception as e:
        _warn(f"重排每日词云任务失败: {type(e).__name__}: {e}")
        return False
    _info(f"词云每日生成已定在 {hour:02d}:{minute:02d}")
    return True


def _record_run():
    """记一笔「刚刚跑过」，页面上显示用。"""
    try:
        _STATUS_CACHE["last_run"] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    except Exception:
        pass


def _block_hit(gid: int) -> dict:
    """拿今天的词频跑一遍屏蔽词，回一个 {total, blocked} 给页面显示。

    页面上「当前会滤掉 12 / 1234 个词」就是它。加这个词的理由：屏蔽词是**生成图时**
    才起作用的，如果只能靠「生成一张图、肉眼看少没少」来验证，加错了词根本发现不了。
    真实词频就在这里，顺手算一下，成本可以忽略。

    任何一步出问题都返回 0，不往外抛 —— 这是个纯展示用的辅助信息，不该让接口挂掉。
    """
    try:
        today = datetime.now().strftime('%Y-%m-%d')
        freq = wcg.load_words(today, gid)
        total = len(freq)
        return {"total": total, "blocked": total - len(wcg._apply_block_words(freq, gid))}
    except Exception:
        return {"total": 0, "blocked": 0}


def _register_page(api_obj):
    import base64
    from flask import request, jsonify

    async def wordcloud_api():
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
            # 只回前端真正读的字段（hour/minute/last_run，见 web/page.py 的
            # loadSchedule）：enabled 没有页面开关，groups 由上面的 action=groups
            # 单独提供 —— 以前塞在这里纯属死重量。config 的 enabled 键和
            # 生成逻辑里的判断不受影响。
            return jsonify({"success": True, "hour": cur["hour"], "minute": cur["minute"],
                            "last_run": _STATUS_CACHE.get("last_run", "")})

        if action == "generate":
            try:
                gid = int(request.args.get("gid", 0))
            except (TypeError, ValueError):
                return jsonify({"success": False, "msg": "群号不合法"})
            if not _core.group_control.is_enabled(FEATURE, gid):
                return jsonify({"success": False, "msg": "该群未启用词云"})
            date_str = datetime.now().strftime('%Y-%m-%d')
            try:
                # PIL 渲染是秒级同步重活，用独立渲染池，别占着 Flask 线程 /
                # 默认 IO 池（渲染忙时进服判定等短任务还要用 IO 池）
                img_path = await _core.run_blocking(
                    wcg.generate_wordcloud, date_str, gid, pool="render")
                if img_path and os.path.exists(img_path):
                    with open(img_path, 'rb') as f:
                        img_b64 = base64.b64encode(f.read()).decode('utf-8')
                    return jsonify({"success": True, "image": img_b64,
                                    "msg_count": wcg.load_msg_count(date_str, gid)})
                return jsonify({"success": False, "msg": "暂无数据，无法生成词云"})
            except Exception as e:
                return jsonify({"success": False, "msg": str(e)})

        if action == "block_words":
            # 按群的屏蔽词。GET 读、POST 整表覆盖（和 qqbot 的违禁词接口一个口径）。
            # gid 走 query（前端把 action 和 gid 都放 URL 上，POST 的 body 只装 words，
            # 和 schedule 那个调用保持一致）。
            try:
                gid = int(request.args.get("gid", 0))
            except (TypeError, ValueError):
                return jsonify({"success": False, "msg": "群号不合法"})
            if gid <= 0:
                return jsonify({"success": False, "msg": "群号不合法"})

            if request.method == "POST":
                payload = request.get_json(silent=True) or {}
                words = payload.get("words")
                if not isinstance(words, list):
                    return jsonify({"success": False, "msg": "words 必须是数组"})
                if len(words) > wcg.BLOCK_WORDS_MAX:
                    return jsonify({"success": False,
                                    "msg": f"屏蔽词最多 {wcg.BLOCK_WORDS_MAX} 个"
                                           f"（收到 {len(words)} 个）"})
                try:
                    # save_block_words 自己会 strip / 丢空 / 去重（大小写不敏感）
                    wcg.save_block_words(gid, words)
                except Exception as e:
                    return jsonify({"success": False,
                                    "msg": f"写入失败（检查文件属主/权限）: "
                                           f"{type(e).__name__}: {e}"})
                saved = wcg.load_block_words(gid)
                return jsonify({"success": True, "gid": gid, "words": saved,
                                "hit": _block_hit(gid),
                                "msg": f"已保存 {len(saved)} 个屏蔽词"})

            return jsonify({"success": True, "gid": gid,
                            "words": wcg.load_block_words(gid),
                            "hit": _block_hit(gid),
                            "max": wcg.BLOCK_WORDS_MAX})

        if action == "test":
            # 测试词云：内置样例词频 + 临时文件，不读不写 data/ 里的日文件和 png
            from . import wordcloud_test as wct
            try:
                # 同样是 PIL 渲染，走独立渲染池，避免堵住请求线程和默认 IO 池
                img_path = await _core.run_blocking(
                    wct.generate_test_wordcloud, pool="render")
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
    """后台预热 jieba 词典，别卡住插件加载（首条消息到达时已经热好了）。

    这是一次性任务，正常返回是预期行为；插件 API 的 run_task 默认不会因为
    正常返回打 WARNING（常驻循环需要的话可传 warn_on_return=True）。
    """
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
    # 把面板日志也喂给 wordcloud_gen —— 它自己 `logging.getLogger(__name__)`
    # 是够不到面板 handler 的（详见那边 set_logger 的注释）。没有这一步，
    # 每日任务的 INFO 日志（「群 x 已发送」「已清空词频」）全都到不了面板。
    wcg.set_logger(_log)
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
    # 每轮 init 重置界面状态；卸载时 loader 会按 owner（插件名）取消这两条
    # 定时任务，重排每日生成时由 _schedule_daily_task 取消旧 Future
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

    # 启动时清一遍往天的日文件。清理本身挂了每日任务里也有（收尾时调），
    # 但那条只在「有启用词云的群」时才会走到 —— 一个群都没开、或者任务本身就
    # 没启用时，残片会一直攒着。这里补一刀，保证每次重载/重启都能收敛。
    # 同步列一下目录，很快，不丢线程池。
    try:
        wcg.cleanup_old_day_files()
    except Exception as e:
        _warn(f"启动清理历史词频文件失败: {type(e).__name__}: {e}")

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
