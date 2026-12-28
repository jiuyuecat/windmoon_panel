import os
import sys
import json
import threading
import time

# 全部内部模块走包内相对导入，不往 sys.path 塞插件子目录：
# 扁平顶层名（handlers、utils、storage…）会留在 sys.modules 里，卸载时
# lplugins 只清 plugins.qqbot.* 前缀，导致热重载后子模块仍是旧对象，
# 还会污染其它插件的同名模块。相对导入让所有子模块都以 plugins.qqbot.*
# 身份进 sys.modules，随卸载一起清干净。
from .core import configq as cfg
from .core import feature_guard as fg
from .core.bot_status import BotStatus

# handle_* 不在这里 import：指令注册表（handlers.COMMAND_REGISTRY）直接持有函数
# 引用，main 只按 cmd_entry["fn"] 调用 —— 之前那九个名字 import 进来从没被用过。
from .features.handlers import (
    _get_nickname,
    COMMAND_REGISTRY, cmd_help_text,
)
from .core.utils import extract_at_qq, strip_cq
from .core.storage import _ABORT, load_data, save_data, update_bottles
from .features.penalty import record_penalty_violation
from .features import help_image

api = set()
core_api = set()
logger = set()

_bot_status = BotStatus()

# 违禁检测 / 语录采集改成在线程池里跑之后，这两条路径会并发了 —— 各自加锁保护
# 「读改写」那一段（丢更新的经典场景，见 _detect_and_record 的注释）。
_forbidden_lock = threading.Lock()
_quotes_lock = threading.Lock()

# ---- 复读机追踪 ---- gid -> {"text": str, "users": set, "done": bool}
_repeater_tracker = {}


async def _check_forbidden(uid, gid, raw, message_id):
    """违禁词检测 + 处罚。返回 True 表示命中（调用方据此中断本条的后续处理）。

    分两半，因为中间那条线不能踩：

    - **检测和落盘是同步重活**（读违禁词表、子串/全量比对、处罚记录的读改写），
      丢 `run_blocking` 到线程池 —— 事件循环是所有插件共享的，堵在这里等于堵住
      所有插件的消息。
    - **发消息必须在事件循环上**（`call_api` 要 await 那条 WebSocket）。线程池
      里没有 running loop，`await` 直接炸。所以线程池只算出「该怎么罚」，
      发消息回到循环上做。

    总开关是 `config.json → qqbot.forbidden.enabled`（面板「违禁词管理」页上那个
    开关），`_detect_and_record_locked` 里会先查它，关了就直接当没命中。
    """
    try:
        verdict = await core_api.run_blocking(_detect_and_record, uid, gid, raw)
    except Exception as e:
        # 违禁检测不该因为自己炸了就把群消息整条吃掉 —— 记一笔后放行
        logger.warning(f"违禁词检测/处罚记录失败: {type(e).__name__}: {e}")
        return False

    if not verdict:
        return False

    client = _get_client()
    hits = verdict["hits"]
    if message_id:
        try:
            await client.delete_msg(message_id)
        except Exception as e:
            logger.warning(f"撤回消息失败: {e}")

    if verdict["action"] == "警告":
        await client.send_group_msg(
            gid, f"[CQ:at,qq={uid}] ! 消息含有{hits}个违禁词（第1次），已撤回并警告")
    else:
        await client.set_group_ban(gid, uid, verdict["dur"])
        await client.send_group_msg(
            gid, f"[CQ:at,qq={uid}] !! 消息含有{hits}个违禁词"
                 f"（第{verdict['cnt']}次），禁言 {verdict['dur'] // 60} 分钟")
    return True


def _detect_and_record(uid, gid, raw):
    """线程池里跑的那一半：只判定 + 落盘，不发消息。

    返回 None（没命中）或
    `{"action": str, "cnt": int, "dur": int, "hits": int}`。

    **整段串行**（`_forbidden_lock`）。合并循环之前，这条路径跑在 qqbot 自己的接收
    循环里，天然串行；丢进线程池之后多条消息会并发进来。

    `record_penalty_violation` 是「读整个 json → 改 → 写回」，两次并发就是经典的
    丢更新 —— 一个人连刷两条，计数只会 +1，禁言时长跟着算错。锁放在线程池**里**
    而不是拿到循环上去 acquire，所以仍然不挡别的插件。
    """
    with _forbidden_lock:
        return _detect_and_record_locked(uid, gid, raw)


def _forbidden_cfg():
    """违禁检测的判定设置（`_load_sf_config` 的规整版，供检测逻辑直接用）。

    放 data/ 而不是 config.json：config.json 是仓库跟踪的配置文件，每次更新都会
    按仓库版覆盖 —— 面板上改的开关会被静默翻回去。data/ 下是本机运行时数据，
    更新不碰。
    """
    c = _load_sf_config()
    return {
        "enabled": bool(c.get("enabled", True)),
        "mode": "full" if c.get("mode") == "full" else "keyword",
    }


def _detect_and_record_locked(uid, gid, raw):
    """违禁词判定：拿消息原文去比对违禁词表。

    两种匹配模式，由 `config.json → qqbot.forbidden.mode` 决定：

    - `keyword`（默认）：**子串包含** —— 只要消息里出现违禁词就算命中。
      「妈妈」命中「妈妈好」「好妈妈」。
    - `full`：**整条消息完全相等** —— 去 CQ 码、去首尾空白后一字不差才算。
      「妈妈」只命中「妈妈」，不命中「妈妈好」。

    大小写不敏感（两边都 upper）；CQ 码（@某人、表情）先剥掉再比，
    否则「@某某 妈妈」在 full 模式下永远不相等。
    """
    conf = _forbidden_cfg()
    if not conf["enabled"]:
        return None

    forbidden = _load_forbidden_words()
    if not forbidden:
        return None

    # 去 CQ 码 + 首尾空白；keyword 模式在 upper 后的原文里找子串
    cleaned = strip_cq(raw)
    mode = conf["mode"]
    haystack = cleaned.upper()
    if mode == "full":
        hit_words = [w for w in forbidden if w and w.upper() == haystack]
    else:
        hit_words = [w for w in forbidden if w and w.upper() in haystack]

    if not hit_words:
        return None

    hits = len(hit_words)
    logger.info(f"违禁词检测命中（{mode}）: {hit_words}")

    action, cnt, dur = record_penalty_violation(uid, gid, raw)
    return {"action": action, "cnt": cnt, "dur": dur, "hits": hits}


def _insert_quote(uid, gid, raw):
    """线程池里跑：SQLite 写。同样加锁 —— 语录库同 uid 有每日上限，
    校验和插入之间被别的线程插一脚就会超限。"""
    with _quotes_lock:
        from .features import quotes as qmod
        return qmod.insert_quote(uid, gid, raw)


async def _call_feature(feature_name, coro, client=None, gid=None, uid=None):
    """功能守卫包装：检查可用性 → 执行 → 熔断记录"""
    if not fg.is_available(feature_name):
        if client and gid and uid:
            await client.send_group_msg(gid, f"[CQ:at,qq={uid}] 该功能暂时不可用")
        return
    g = fg.get(feature_name)
    if g:
        g.record_call()
    try:
        await coro
    except Exception as e:
        fg.record_error(feature_name, e)
        raise


async def _report_error(context, exc):
    """统一错误处理：记录到状态追踪器 + 面板日志。"""
    import traceback as _tb
    _, _, tb = sys.exc_info()
    tb_str = "".join(_tb.format_exception(type(exc), exc, tb)) if tb else f"{type(exc).__name__}: {exc}"
    _bot_status.record_error(context, exc, tb_str)
    err_msg = f"[{context}] {type(exc).__name__}: {exc}"
    if logger and not isinstance(logger, set):
        logger.error(err_msg)


def _is_admin(data: dict) -> bool:
    return data.get("sender", {}).get("role") in ("owner", "admin")


def _find_cmd(text: str):
    for e in COMMAND_REGISTRY:
        if e.get("exact"):
            if text == e["cmd"]:
                return e
        else:
            if text.startswith(e["cmd"]):
                return e
    return None


# ---- 违禁词文件路径 ----
_FW_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "forbidden_words.json")

# 内存缓存：仅当文件 mtime 变化时才重读，避免每条消息都读盘
_fw_cache = {"mtime": None, "words": []}

def _load_forbidden_words():
    try:
        m = os.path.getmtime(_FW_PATH)
    except OSError:
        return []
    if _fw_cache["mtime"] == m:
        return _fw_cache["words"]
    try:
        with open(_FW_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        words = data.get("words", [])
    except Exception:
        words = []
    _fw_cache["mtime"] = m
    _fw_cache["words"] = words
    return words

def _save_forbidden_words(words):
    save_data(_FW_PATH, {"words": words})


# ---- 违禁检测设置（总开关 + 匹配模式）----
# 路径沿用历史的 sf_config.json（内容为 {"enabled":…, "mode":…,
# "bottle_filter_mode":…}，漂流瓶档位 1.0.11 起也存这份）——
# 不改文件名是为了让线上那份旧文件原地平滑过渡，且面板/接口的注释不用改。
_SF_CFG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "sf_config.json")

# 内存缓存（mtime 门控）：文件没变就不读盘，避免每条消息读一次 JSON
_sfcfg_cache = {"mtime": None, "data": {}}


def _load_sf_config():
    """违禁检测设置：`data/sf_config.json`（面板「违禁词管理」页读写）。

    - `enabled`（默认 True）：总开关。
    - `mode`（默认 keyword）：`keyword` = 子串包含；`full` = 整条消息完全相等。
    - `bottle_filter_mode`（默认 keyword）：漂流瓶内容的检测档位，
      `keyword` / `full` / `off` —— 漂流瓶单独一档，与总开关无关。
      1.0.11 起从 config.json 的 `qqbot.bottle` 段迁来（面板「违禁词管理」页
      写、插件读，同一个文件，运行时数据更新不覆盖）。
    """
    cfg_data = {"enabled": True, "mode": "keyword", "bottle_filter_mode": "keyword"}
    try:
        m = os.path.getmtime(_SF_CFG_PATH)
    except OSError:
        return cfg_data
    if _sfcfg_cache["mtime"] != m:
        try:
            with open(_SF_CFG_PATH, "r", encoding="utf-8") as f:
                _sfcfg_cache["data"] = json.load(f)
            _sfcfg_cache["mtime"] = m
        except Exception:
            _sfcfg_cache["data"] = {}
    cfg_data.update(_sfcfg_cache["data"] or {})
    if cfg_data.get("bottle_filter_mode") not in ("keyword", "full", "off"):
        cfg_data["bottle_filter_mode"] = "keyword"
    return cfg_data


def _save_sf_config(data):
    """读-改-写：只更新本函数管的 `enabled` / `mode` 两个键，其余
    （`bottle_filter_mode` 等）原样保留 —— 同一个文件归两组设置共用。"""
    current = _load_sf_config()
    current["enabled"] = bool(data.get("enabled", True))
    current["mode"] = "full" if data.get("mode") == "full" else "keyword"
    save_data(_SF_CFG_PATH, current)


# ---- 语录设置（总开关 + 采集开关）----
# 「群语录」和「语录采集」原来是两个独立的功能守卫，但它们是同一条管道的两端
# （一个往库里写、一个从库里读），拆开只会让人搞混谁管谁。合并成 data/quotes_config.json。
_QUOTES_CFG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "quotes_config.json")
_quotescfg_cache = {"mtime": None, "data": {}}


def _load_quotes_config():
    """语录设置。

    - `enabled`（默认 True）：总开关。关掉后 `.语录` 不响应，也不再采集。
    - `collect`（默认 True）：只控制采集（往库里写）。总开关关着时它无意义。
    """
    cfg_data = {"enabled": True, "collect": True}
    try:
        m = os.path.getmtime(_QUOTES_CFG_PATH)
    except OSError:
        return cfg_data
    if _quotescfg_cache["mtime"] != m:
        try:
            with open(_QUOTES_CFG_PATH, "r", encoding="utf-8") as f:
                _quotescfg_cache["data"] = json.load(f)
            _quotescfg_cache["mtime"] = m
        except Exception:
            _quotescfg_cache["data"] = {}
    cfg_data.update(_quotescfg_cache["data"] or {})
    return cfg_data


def _save_quotes_config(data):
    save_data(_QUOTES_CFG_PATH, {
        "enabled": bool(data.get("enabled", True)),
        "collect": bool(data.get("collect", True)),
    })


def init(api_obj, core_api_obj):
    global api, core_api, logger, _client
    api = api_obj
    core_api = core_api_obj
    logger = api.get_Logger()
    cfg.load_config()
    api.show_log("qqbot加载!", "info")

    # ---- 收 / 发都接到系统层连接（不再自带 WebSocket）----
    # 适配器持有 QQAPI 而不是 QQConnection：面板「保存并重连」会换一个
    # connection 实例，走 `qq.connection` 实时取才拿得到新的那个。
    _client = _CoreQQClient(core_api_obj.qq)
    register_listeners(core_api_obj)
    # 热重载时 qq.connected 早就广播过了，这里补一次状态，免得状态页显示离线
    try:
        _bot_status.connected = core_api_obj.qq.is_connected()
    except Exception:
        pass

    # 把 core_api 暴露给 config 模块，方便 handlers 使用
    cfg.core_api = core_api_obj

    # ---- 注册功能守卫 ----
    fg.register("漂流瓶",  label="漂流瓶",    desc="扔/捡漂流瓶系统",        error_threshold=5, window_sec=600)
    fg.register("群管",    label="群管指令",  desc="禁言/解禁/踢人/全体禁言", error_threshold=5, window_sec=600)
    fg.register("复读机",  label="复读机",    desc="3人重复自动复读",        error_threshold=3, window_sec=600)
    fg.load_state()

    # 注册群聊控制（只注册白名单逻辑，不生成独立页面 —— UI 嵌入了 QQBot管理页）。
    # 走常规入口而不是手写 `_features[...] = {...}`：手写的版本能读，但绕过了
    # _ensure_routes()（接口能不能用取决于有没有别的插件先注册过）和元信息校验
    # （漏了 description，一个键就把 GET 打成 500）。
    core_api_obj.register_group_control(
        "qqbot", "QQBot", "选择哪些群启用 QQBot", "fa-robot", page=False
    )

    # QQBot 管理主页 —— 5 个子页面折叠进一个页面
    from .web.web_pages import _get_management_html
    api_obj.register_AJAX_webpage(_get_management_html(), "qqbot_management")
    api_obj.register_sidebar("QQBot管理", "fa-robot", "qqbot_management")

    # 在 init 时迁移旧池并确保字段
    try:
        from .core.storage import migrate_if_needed
        qqbot_cfg = cfg.config.get('qqbot', {})
        bottle_cfg = qqbot_cfg.get('bottle', {})
        migrate_if_needed(os.path.join(cfg.PD, 'data', 'bottles.json'), bottle_cfg)
    except Exception:
        pass

    # 语录建表（一次）+ 过期清理
    try:
        from .features import quotes as qmod
        qmod.init_db()
        qmod.cleanup_old()
    except Exception:
        pass

    # 后台 Web API 已抽到 web/web_api.py（插件内部分层）；传入本模块以复用检测状态/助手
    # 相对导入后它以 plugins.qqbot.web.web_api 进 sys.modules，不再与框架 api 包撞名
    from .web import web_api as _web_api
    _web_api.register_all(api_obj, sys.modules[__name__])

    # 渲染帮助图片（启动时一次性生成，缓存到内存）。渲染走**面板系统级的渲染服务**
    # （core_api.render_html_sync），与 mc_console 的图片模板同一个渲染器 ——
    # 本插件不再自带浏览器探测 / html2image / PIL 那几套。
    help_image.init_help_image(COMMAND_REGISTRY, logger, core_api_obj)


# ---------------------------------------------------------------------
# 系统层连接适配
# ---------------------------------------------------------------------
# 本插件不再自己连 NapCat。功能代码（features/handlers.py 等）按老接口的口径
# 调用：`await client.send_group_msg(gid, "...")`。`_CoreQQClient` 就是那个
# client：**薄壳一层**，逐方法转发给 `core_api.qq`（QQAPI 门面）；OneBot action
# 字典的构建收敛在面板 `core/qq_connection.py` 一处（act_* builder）。
#
# 收发两条路径：
#   收 —— 系统层广播 `qq.group_message`，由 `_on_group_message` 消费
#   发 —— `_CoreQQClient` → `QQAPI` → `QQConnection.call_api()` → 同一条 WebSocket
#
# 等待语义与老 WSClient 完全一致：不带 wait 的方法只发不等响应
# （原 `send`）；`get_group_member_info` 发并等响应，超时/失败返回 None
# （原 `send_and_wait`）。


class _CoreQQClient:
    """老 `WSClient` 的适配层，现在是 `QQAPI` 门面的薄壳 —— 每个方法都有
    门面对应，转发时连参数都不改。"""

    def __init__(self, qq_api):
        self._qq = qq_api

    # ---- 只发不等响应（对应门面方法的 wait=False 默认值，原 `send` 语义）----

    async def send_group_msg(self, gid: int, message: str):
        await self._qq.send_group_msg(gid, message)

    async def set_group_ban(self, gid: int, uid: int, duration: int = 0):
        await self._qq.set_group_ban(gid, uid, duration)

    async def set_group_whole_ban(self, gid: int, enable: bool = True):
        await self._qq.set_group_whole_ban(gid, enable)

    async def set_group_kick(self, gid: int, uid: int):
        await self._qq.set_group_kick(gid, uid)

    async def delete_msg(self, message_id: int):
        await self._qq.delete_msg(message_id)

    # ---- 发并等响应（原 `send_and_wait` 语义，超时/失败返回 None）----

    async def get_group_member_info(self, gid: int, uid: int, timeout: float = 5.0):
        """门面直接返回响应的 data 段（失败/超时是 None）。"""
        return await self._qq.get_group_member_info(gid, uid, timeout=timeout)


_client = None   # 适配器实例，init() 里建


def _get_client():
    if _client is None:
        raise RuntimeError("qqbot 尚未初始化（_client 未建）")
    return _client


def main(api, core_api):
    # 收发都走系统层了（监听器在 init() 里注册），没有后台线程要起。
    api.get_Logger().info("插件加载完成")


async def _handle_dev_cmd(client, uid, gid, raw):
    """处理 .Dev.* 调试指令"""
    parts = raw.strip().split(maxsplit=1)
    cmd = parts[0].upper() if parts else ""
    arg = parts[1].strip() if len(parts) > 1 else ""

    if cmd == ".DEV.报错":
        context = arg or "手动测试"
        try:
            raise RuntimeError(f"手动触发的测试异常 (来自用户 {uid})")
        except Exception as e:
            await _report_error(context, e)
        entry = _bot_status.errors[0] if _bot_status.errors else {}
        await client.send_group_msg(gid,
            f"[CQ:at,qq={uid}] ✅ 测试错误已触发\n"
            f"记录ID: #{entry.get('id', '?')}\n"
            f"上下文: {context}\n"
            f"事故等级: {entry.get('incident_level', '?')}\n"
            f"危险等级: {entry.get('danger_level', '?')}\n"
            f"查看详细: 后台 → QQBot状态")

    elif cmd == ".DEV.状态":
        d = _bot_status.to_dict()
        status_icon = "🟢" if d["connected"] else "🔴"
        await client.send_group_msg(gid,
            f"[CQ:at,qq={uid}] QQBot 状态快照\n"
            f"{status_icon} 连接: {'在线' if d['connected'] else '离线'}\n"
            f"⏱ 运行: {d['uptime']}\n"
            f"🔄 重连: {d['reconnect_count']} 次\n"
            f"❌ 错误: {d['error_count']} 条\n"
            f"📦 缓存: {len(d['errors'])} 条")

    elif cmd == ".DEV.清空错误":
        _bot_status.clear_errors()
        await client.send_group_msg(gid, f"[CQ:at,qq={uid}] 🗑 错误记录已清空")


    elif cmd == ".DEV.帮助":
        await client.send_group_msg(gid,
            f"[CQ:at,qq={uid}] Dev 调试指令\n"
            f".Dev.报错 [上下文] — 手动触发测试错误\n"
            f".Dev.状态 — 查看运行状态快照\n"
            f".Dev.清空错误 — 清空所有错误记录\n"
            f".Dev.帮助 — 显示此帮助")

    else:
        await client.send_group_msg(gid, f"[CQ:at,qq={uid}] 未知Dev指令，使用 .Dev.帮助 查看可用命令")


async def _on_group_message(ev):
    """系统层广播的群消息 —— 取代了原来 `ws_main()` 里的 `on_message`。

    报文解析和 scope 过滤都在连接层做完了，这里拿到的是拆好的字段；原始
    OneBot 报文在 `ev.data["data"]`（`_is_admin` 要读它的 sender.role）。

    注意本函数跑在**系统层的异步循环**上，不再有自己的一条循环。同步的读盘 /
    模型推理会把整个面板的消息流水线一起堵住，所以重活一律丢 `run_blocking`。
    """
    gid = ev.gid
    uid = ev.uid

    # 群聊白名单（面板「QQBot管理」页顶部勾选；空 = 所有群都不响应）
    if not core_api.group_control.is_enabled("qqbot", gid):
        return

    client = _get_client()
    raw = ev.raw or ""
    text = raw.strip().upper()
    data = ev.data.get("data") if isinstance(ev.data.get("data"), dict) else {}
    qqbot_config = cfg.config.get("qqbot", {})
    try:
        # 违禁词检测 + 处罚。检测/落盘是同步重活，丢线程池（见 _check_forbidden 的
        # 注释：合并循环之后，堵在这里就是堵住所有插件的消息）。命中返回 True，
        # 本条到此为止。
        if await _check_forbidden(uid, gid, raw, data.get("message_id")):
            return

        # ---- 复读机 ----
        # 漂流瓶/群管走 _call_feature 做熔断计数，复读机是这里的内联逻辑，
        # 计数就地补上 —— 之前异常只进 _report_error，熔断器和状态页的
        # 调用/错误计数都看不到它。
        if fg.is_available("复读机"):
            _repeat_guard = fg.get("复读机")
            if _repeat_guard:
                _repeat_guard.record_call()
            try:
                tracker = _repeater_tracker.get(gid)
                if tracker and tracker["text"] == raw and uid not in tracker["users"]:
                    tracker["users"].add(uid)
                    if len(tracker["users"]) >= 3 and not tracker["done"]:
                        tracker["done"] = True
                        await client.send_group_msg(gid, raw)
                else:
                    _repeater_tracker[gid] = {"text": raw, "users": {uid}, "done": False}
            except Exception as e:
                fg.record_error("复读机", e)
                raise

        # ---- 群语录随机采集（20% 概率，排除指令消息） ----
        # import 放在无条件位置，避免复读机被禁用/熔断时此处 NameError 导致语录静默停采
        import random as _rnd
        _qconf = _load_quotes_config()
        if (_qconf["enabled"] and _qconf["collect"] and not text.startswith('.')
                and len(raw) >= 4 and _rnd.random() < 0.20):
            # SQLite 写是同步阻塞的，同样丢线程池；失败无所谓，静默跳过
            try:
                await core_api.run_blocking(_insert_quote, uid, gid, raw)
            except Exception:
                pass

        # ---- 注册表驱动指令分发 ----
        cmd_entry = _find_cmd(text)
        if cmd_entry and cmd_entry.get("fn"):
            cmd_name = cmd_entry["name"]
            logger.info(f"收到{cmd_name}消息，用户ID: {uid}")

            if cmd_entry.get("admin") and not _is_admin(data):
                await client.send_group_msg(gid, f"[CQ:at,qq={uid}] 你没有权限使用该指令")
            else:
                fn = cmd_entry["fn"]
                if cmd_entry.get("raw"):
                    coro = fn(client, uid, gid, raw)
                else:
                    coro = fn(client, uid, gid)
                feature_map = {
                    "扔漂流瓶": "漂流瓶", "捡漂流瓶": "漂流瓶",
                    "我的漂流瓶": "漂流瓶", "删除漂流瓶": "漂流瓶",
                    "禁言": "群管", "解禁": "群管",
                    "踢人": "群管", "全体禁言": "群管", "解除全体禁言": "群管",
                }
                feat = feature_map.get(cmd_name)
                if feat:
                    await _call_feature(feat, coro, client, gid, uid)
                else:
                    await coro
        # ---- 特殊指令（内联逻辑） ----
        elif text == ".帮助":
            logger.info(f"收到帮助消息，用户ID: {uid}")
            try:
                b64 = help_image.get_help_image_b64()
                if b64:
                    await client.send_group_msg(gid, f"[CQ:image,file=base64://{b64}]")
                    return
            except Exception:
                pass
            await client.send_group_msg(gid, f"[CQ:at,qq={uid}] {cmd_help_text()}")
        elif text.startswith(".语录"):
            logger.info(f"收到语录消息，用户ID: {uid}")
            if not _load_quotes_config()["enabled"]:
                await client.send_group_msg(gid, f"[CQ:at,qq={uid}] 该功能暂时不可用")
            else:
                try:
                    bottles_path = os.path.join(cfg.PD, "data", "bottles.json")
                    _now = int(time.time())
                    _cd = int(qqbot_config.get("bottle", {}).get("quotes_cooldown", 30))
                    # 冷却检查与写入在同一把 bottles_lock 内原子完成：原来
                    # 先 load、经过 SQLite/网络 await 后再 save 整个 _bdata，
                    # 并发请求会同时通过冷却，还会把期间别人写入的漂流瓶覆盖掉。
                    _wait_box = []

                    def _reserve_quote(data):
                        _last = int(data.get("last_action", {}).get("quotes", {}).get(str(uid), 0))
                        if _now - _last < _cd:
                            _wait_box.append(_cd - (_now - _last))
                            return _ABORT
                        data.setdefault("last_action", {}).setdefault("quotes", {})[str(uid)] = _now

                    await core_api.run_blocking(update_bottles, bottles_path, _reserve_quote)
                    if _wait_box:
                        await client.send_group_msg(
                            gid, f"[CQ:at,qq={uid}] 你还需要等待 {_wait_box[0]} 秒后才能查看语录")
                    else:
                        from .features import quotes as qmod
                        target = extract_at_qq(raw)
                        # 查库是同步 SQLite 读，丢线程池（_get_nickname 本身就是
                        # 一次要等响应的网络往返，await 在这儿是安全的）
                        if target:
                            quote = await core_api.run_blocking(
                                qmod.random_quote, target, gid)
                        else:
                            quote = await core_api.run_blocking(
                                qmod.random_quote, uid, gid)
                        if quote:
                            if target:
                                target_name = await _get_nickname(client, gid, target)
                                who = f"{target_name} 的语录"
                            else:
                                caller_name = await _get_nickname(client, gid, uid)
                                who = f"{caller_name} 的语录"
                            await client.send_group_msg(gid, f"{who}：\n「{quote}」")
                        else:
                            await client.send_group_msg(gid, f"[CQ:at,qq={uid}] 暂无语录")
                except Exception as e:
                    logger.warning(f"语录查询失败: {type(e).__name__}: {e}")
                    raise
        elif text.startswith(".DEV."):
            if _is_admin(data):
                await _handle_dev_cmd(client, uid, gid, raw)
            else:
                await client.send_group_msg(gid, f"[CQ:at,qq={uid}] 你没有权限使用该指令")
    except Exception as e:
        await _report_error("消息处理", e)

async def _on_qq_connected(ev=None):
    """系统层连上了。qqbot 自己的状态卡片（`.DEV.状态` / 状态页）跟着变绿。"""
    _bot_status.on_connect()
    logger.info("QQ 连接已就绪（系统层）")


async def _on_qq_disconnected(ev=None):
    _bot_status.on_disconnect()
    logger.info("QQ 连接已断开（系统层）")


def register_listeners(core_api_obj):
    """收支两侧都挂到系统层。

    owner 由 `CoreAPI.on()` 自动记成本插件，卸载 / 热重载时会被摘干净。
    """
    core_api_obj.on("qq.group_message", _on_group_message)
    core_api_obj.on("qq.connected", _on_qq_connected)
    core_api_obj.on("qq.disconnected", _on_qq_disconnected)
