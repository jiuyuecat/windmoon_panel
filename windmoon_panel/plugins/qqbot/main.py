import sys
import os
# 插件根目录 + 各功能子目录都加入 sys.path，让扁平 import（import lottery 等）在分文件夹后依旧可用。
# main 由宿主最先加载，故此处在任何插件 import 之前完成 bootstrap。
_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
for _sub in ("", "core", "features", "detection", "web"):
    _p = os.path.join(_BASE_DIR, _sub) if _sub else _BASE_DIR
    if _p not in sys.path:
        sys.path.insert(0, _p)

import json
import re
import threading
import time

import configq as cfg

from handlers import (
    handle_help,
    handle_ban, handle_unban, handle_kick, handle_whole_ban,
    handle_system_status, handle_throw_bottle, handle_pick_bottle,
    handle_my_bottles, handle_delete_bottle,
    _get_nickname,
    set_bottle_sf_check, set_bottle_emb_check,
    set_logger as _set_handlers_logger,
    COMMAND_REGISTRY, cmd_help_text,
    lottery_service,
)
import feature_guard as fg
from utils import send_msg, delete_msg, set_group_ban
from storage import load_data, save_data
from bot_status import BotStatus
from penalty import record_penalty_violation, get_penalty_records
from web_pages import (
    _get_forbidden_words_html, _get_bottles_html, _get_quotes_html,
    _get_status_html,
    _get_penalty_html,
)
os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"
import help_image

# ---- sensitive_filter 延迟导入 ----
_sf_available = False
_SensitiveWordFilter = None
try:
    from sensitive_filter import SensitiveWordFilter as _SensitiveWordFilter
    _sf_available = True
except ImportError:
    pass

# ---- embedding 检测器导入 ----
from embedding_detector import EmbeddingDetector

api = set()
core_api = set()
logger = set()

_bot_status = BotStatus()

# 违禁检测 / 语录采集改成在线程池里跑之后，这两条路径会并发了 —— 各自加锁保护
# 「读改写」那一段（丢更新的经典场景，见 _detect_and_record 的注释）。
_forbidden_lock = threading.Lock()
_quotes_lock = threading.Lock()


async def _check_forbidden(uid, gid, raw, message_id):
    """违禁词检测 + 处罚。返回 True 表示命中（调用方据此中断本条的后续处理）。

    分两半，因为中间那条线不能踩：

    - **检测和落盘是同步重活**（读违禁词表、拼音/拆字/AC 自动机匹配、embedding
      的 bge 模型推理、处罚记录的读改写），丢 `run_blocking` 到线程池 ——
      事件循环是所有插件共享的，堵在这里等于堵住所有插件的消息。
    - **发消息必须在事件循环上**（`call_api` 要 await 那条 WebSocket）。线程池
      里没有 running loop，`await` 直接炸。所以线程池只算出「该怎么罚」，
      发消息回到循环上做。
    """
    if not fg.is_available("违禁检测"):
        return False
    try:
        verdict = await core_api.run_blocking(
            _detect_and_record, uid, gid, raw)
    except Exception as e:
        # 违禁检测不该因为自己炸了就把群消息整条吃掉 —— 记「违禁检测」名下后放行
        fg.record_error("违禁检测", e)
        logger.warning(f"违禁词检测/处罚记录失败: {type(e).__name__}: {e}")
        return False

    if not verdict:
        return False

    client = _get_client()
    hits = verdict["hits"]
    if verdict["exempt"]:
        logger.info(f"用户 {uid} 使用违禁词免死金牌豁免")
        return False     # 豁免了就不算处理过，后续该跑还得跑

    if message_id:
        try:
            await client.send(delete_msg(message_id))
        except Exception as e:
            logger.warning(f"撤回消息失败: {e}")

    if verdict["action"] == "警告":
        await client.send(send_msg(
            gid, f"[CQ:at,qq={uid}] ! 消息含有{hits}个违禁词（第1次），已撤回并警告"))
    else:
        await client.send(set_group_ban(gid, uid, verdict["dur"]))
        await client.send(send_msg(
            gid, f"[CQ:at,qq={uid}] !! 消息含有{hits}个违禁词"
                 f"（第{verdict['cnt']}次），禁言 {verdict['dur'] // 60} 分钟"))
    return True


def _detect_and_record(uid, gid, raw):
    """线程池里跑的那一半：只判定 + 落盘，不发消息。

    返回 None（没命中）或
    `{"exempt": bool, "action": str, "cnt": int, "dur": int, "hits": int}`。

    **整段串行**（`_forbidden_lock`）。合并循环之前，这条路径跑在 qqbot 自己的接收
    循环里，天然串行；丢进线程池之后多条消息会并发进来。两件事都要靠这把锁：

    1. `record_penalty_violation` 是「读整个 json → 改 → 写回」，两次并发就是
       经典的丢更新 —— 一个人连刷两条，计数只会 +1，禁言时长跟着算错。
    2. 检测器实例（sensitive_filter / embedding 的 bge 模型）不是为多线程写的，
       并发进去可能撞出诡异结果。

    锁放在线程池**里**而不是拿到循环上去 acquire，所以仍然不挡别的插件。
    """
    with _forbidden_lock:
        return _detect_and_record_locked(uid, gid, raw)


def _detect_and_record_locked(uid, gid, raw):
    sf_result = _sf_check(raw)
    hits = len((sf_result or {}).get("details", [])) or 1
    if sf_result and sf_result.get("hit"):
        logger.info(f"违禁词检测命中: {sf_result.get('details', [])}")
    else:
        forbidden = _load_forbidden_words()
        if not forbidden:
            return None
        raw_upper = raw.upper()
        if not any(word.upper() in raw_upper for word in forbidden):
            return None

    _lsvc = lottery_service()
    if _lsvc and _lsvc.has_reward(uid, "forbidden_pass"):
        _lsvc.use_reward(uid, "forbidden_pass")
        return {"exempt": True, "action": "", "cnt": 0, "dur": 0, "hits": hits}

    action, cnt, dur = record_penalty_violation(uid, gid, raw)
    return {"exempt": False, "action": action, "cnt": cnt, "dur": dur, "hits": hits}


def _insert_quote(uid, gid, raw):
    """线程池里跑：SQLite 写。同样加锁 —— 语录库同 uid 有每日上限，
    校验和插入之间被别的线程插一脚就会超限。"""
    with _quotes_lock:
        import quotes as qmod
        return qmod.insert_quote(uid, gid, raw)


async def _call_feature(feature_name, coro, client=None, gid=None, uid=None):
    """功能守卫包装：检查可用性 → 执行 → 熔断记录"""
    if not fg.is_available(feature_name):
        if client and gid and uid:
            await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 该功能暂时不可用"))
        return
    g = fg.get(feature_name)
    if g:
        g.record_call()
    try:
        await coro
    except Exception as e:
        fg.record_error(feature_name, e)
        raise


async def _report_error(client, gid, uid, context, exc, notify_admin=False):
    """统一错误处理：记录日志 + 追踪器 + 可选群内反馈"""
    import traceback as _tb, sys
    _, _, tb = sys.exc_info()
    tb_str = "".join(_tb.format_exception(type(exc), exc, tb)) if tb else f"{type(exc).__name__}: {exc}"
    _bot_status.record_error(context, exc, tb_str)
    err_msg = f"[{context}] {type(exc).__name__}: {exc}"
    if logger and not isinstance(logger, set):
        logger.error(err_msg)
    if notify_admin and gid and client:
        try:
            await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 操作失败，请稍后再试"))
        except Exception:
            pass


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


# ---- sensitive_filter 配置持久化与实例管理 ----
_SF_CFG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "sf_config.json")
_SF_STATE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "sf_state.json")
_EMB_STATE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "emb_state.json")
_sf_instance = None
_emb_instance = None

# sf_config.json 的内存缓存（mtime 门控）
_sfcfg_cache = {"mtime": None, "data": {}}

# ---- 复读机追踪 ----
_repeater_tracker = {}  # gid -> {"text": str, "users": set, "done": bool}

def _default_sf_config():
    return {
        "active_mode": "none",
        "enabled": False,
        "use_llm": False,
        "llm_api_key": "",
        "llm_base_url": "",
        "llm_model": "gpt-3.5-turbo",
        "llm_gray_low": 0.30,
        "llm_gray_high": 0.70,
        "embedding_threshold": 0.70,
    }

def _load_sf_config():
    cfg_data = _default_sf_config()
    try:
        m = os.path.getmtime(_SF_CFG_PATH)
    except OSError:
        return cfg_data
    # 仅当文件 mtime 变化时才重新读盘解析，避免每条消息都读 sf_config.json
    if _sfcfg_cache["mtime"] != m:
        try:
            with open(_SF_CFG_PATH, "r", encoding="utf-8") as f:
                _sfcfg_cache["data"] = json.load(f)
            _sfcfg_cache["mtime"] = m
        except Exception:
            _sfcfg_cache["data"] = {}
    cfg_data.update(_sfcfg_cache["data"])
    return cfg_data

def _save_sf_config(data):
    save_data(_SF_CFG_PATH, data)

def _build_sf_instance():
    global _sf_instance
    _log = lambda lvl, msg: getattr(logger, lvl)(msg) if logger and not isinstance(logger, set) else None
    if not _sf_available:
        _sf_instance = None
        _log("warning", "sensitive_filter 库未安装，智能检测不可用")
        return
    sf_cfg = _load_sf_config()
    if sf_cfg.get("active_mode") != "sf":
        _sf_instance = None
        _log("info", "sensitive_filter 非活跃模式，跳过初始化")
        return
    try:
        kwargs = dict(max_gap=3, prob_threshold=0.55, use_bayesian=True, use_rl=True)
        if sf_cfg.get("use_llm"):
            kwargs["use_llm"] = True
            kwargs["llm_api_key"] = sf_cfg.get("llm_api_key", "") or None
            kwargs["llm_base_url"] = sf_cfg.get("llm_base_url", "") or None
            kwargs["llm_model"] = sf_cfg.get("llm_model", "gpt-3.5-turbo")
            kwargs["llm_gray_low"] = float(sf_cfg.get("llm_gray_low", 0.30))
            kwargs["llm_gray_high"] = float(sf_cfg.get("llm_gray_high", 0.70))
        f = _SensitiveWordFilter(**kwargs)
        words = _load_forbidden_words()
        for w in words:
            f.add_word(w)
        f.finalize()
        if os.path.exists(_SF_STATE_PATH):
            try:
                f.import_state(_SF_STATE_PATH)
            except Exception:
                pass
        _sf_instance = f
        _log("info", f"sensitive_filter 实例已创建: {f!r}, 注册违禁词 {len(words)} 个")
    except Exception as e:
        _sf_instance = None
        _log("error", f"sensitive_filter 初始化失败: {e}")

def _build_emb_instance():
    global _emb_instance
    _log = lambda lvl, msg: getattr(logger, lvl)(msg) if logger and not isinstance(logger, set) else None
    sf_cfg = _load_sf_config()
    if sf_cfg.get("active_mode") != "embedding":
        _emb_instance = None
        return
    try:
        threshold = float(sf_cfg.get("embedding_threshold", 0.75))
        d = EmbeddingDetector(threshold=threshold)
        words = _load_forbidden_words()
        d.rebuild(words, _EMB_STATE_PATH)
        d.warmup()  # 启动期预加载 bge 模型，避免首条消息触发时同步下载/加载卡住事件循环
        _emb_instance = d
        _log("info", f"EmbeddingDetector 实例已创建: {d!r}, 注册违禁词 {len(words)} 个")
    except Exception as e:
        _emb_instance = None
        _log("error", f"EmbeddingDetector 初始化失败: {e}")

def _sf_check(text):
    sf_cfg = _load_sf_config()
    mode = sf_cfg.get("active_mode", "none")

    if mode == "embedding" and _emb_instance is not None:
        try:
            hit, details = _emb_instance.check(text)
            return {"hit": hit, "details": [
                {"word": d["word"], "probability": d["similarity"],
                 "start": 0, "end": 0} for d in details
            ], "explanations": [], "mode": "embedding"}
        except Exception as e:
            if logger and not isinstance(logger, set):
                logger.warning(f"embedding check error: {e}")
            return None

    if mode == "sf" and _sf_instance is not None:
        try:
            hit, details, exps = _sf_instance.check(text)
            if not details:
                return {"hit": False, "details": [], "explanations": []}
            HIGH_CONF_METHODS = {'精确匹配', '拼音匹配', '拆字检测', 'AC自动机', 'pinyin', 'exact', 'component'}
            safe_details = []
            for d in details:
                methods = set(d.methods) if d.methods else set()
                prob = d.probability
                if prob >= 0.75:
                    safe_details.append(d)
                elif methods & HIGH_CONF_METHODS:
                    safe_details.append(d)
                elif len(methods) >= 2 and prob >= 0.40:
                    safe_details.append(d)
            safe_hit = len(safe_details) > 0
            return {"hit": safe_hit, "details": [
                {"word": d.word, "probability": round(d.probability, 4),
                 "start": int(d.start), "end": int(d.end)} for d in safe_details
            ], "explanations": _sf_serialize(exps), "mode": "sf"}
        except Exception as e:
            if logger and not isinstance(logger, set):
                logger.warning(f"sf check error: {e}")
            return None

    return None

def _sf_serialize(obj):
    import numpy as _np
    if isinstance(obj, dict):
        return {k: _sf_serialize(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sf_serialize(v) for v in obj]
    if isinstance(obj, (_np.integer,)):
        return int(obj)
    if isinstance(obj, (_np.floating,)):
        return float(obj)
    if isinstance(obj, _np.ndarray):
        return obj.tolist()
    return obj


def init(api_obj, core_api_obj):
    global api, core_api, logger, _client
    api = api_obj
    core_api = core_api_obj
    logger = api.get_Logger()
    _set_handlers_logger(logger)   # handlers 自己的 logging 写不进面板日志，把面板 logger 递过去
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
    fg.register("漂流瓶",  label="漂流瓶",    icon="ship",        desc="扔/捡漂流瓶系统",        error_threshold=5, window_sec=600)
    fg.register("语录",    label="群语录",    icon="book",        desc="随机群语录",             error_threshold=5, window_sec=600)
    fg.register("群管",    label="群管指令",  icon="gavel",       desc="禁言/解禁/踢人/全体禁言", error_threshold=5, window_sec=600)
    fg.register("违禁检测",label="违禁词检测",icon="shield",      desc="消息违禁词检测与处罚",    error_threshold=5, window_sec=600)
    fg.register("复读机",  label="复读机",    icon="copy",        desc="3人重复自动复读",        error_threshold=3, window_sec=600)
    fg.register("语录采集",label="语录采集",  icon="database",     desc="随机采集群消息进语录库",  error_threshold=5, window_sec=600)
    fg.load_state()

    # 注册群聊控制（只注册白名单逻辑，不生成独立页面 —— UI 嵌入了 QQBot管理页）。
    # 走常规入口而不是手写 `_features[...] = {...}`：手写的版本能读，但绕过了
    # _ensure_routes()（接口能不能用取决于有没有别的插件先注册过）和元信息校验
    # （漏了 description，一个键就把 GET 打成 500）。
    core_api_obj.register_group_control(
        "qqbot", "QQBot", "选择哪些群启用 QQBot", "fa-robot", page=False
    )

    # QQBot 管理主页 —— 5 个子页面折叠进一个页面
    from web_pages import _get_management_html
    api_obj.register_AJAX_webpage(_get_management_html(), "qqbot_management")
    api_obj.register_sidebar("QQBot管理", "fa-robot", "qqbot_management")

    # 在 init 时迁移旧池并确保字段
    try:
        from storage import migrate_if_needed
        qqbot_cfg = cfg.config.get('qqbot', {})
        bottle_cfg = qqbot_cfg.get('bottle', {})
        migrate_if_needed(os.path.join(cfg.PD, 'data', 'bottles.json'), bottle_cfg)
    except Exception:
        pass

    # 语录建表（一次）+ 过期清理
    try:
        import quotes as qmod
        qmod.init_db()
        qmod.cleanup_old()
    except Exception:
        pass

    # 后台 Web API 已抽到 web/web_api.py（插件内部分层）；传入本模块以复用检测状态/助手
    # 注意：命名为 web_api 而非 api，避免与框架核心的 api 包在 sys.modules 里撞名
    import web_api as _web_api
    _web_api.register_all(api_obj, sys.modules[__name__])

    # 初始化检测实例
    _build_sf_instance()
    _build_emb_instance()

    # 渲染帮助图片（启动时一次性生成，缓存到内存）
    help_image.init_help_image(COMMAND_REGISTRY, logger)

    # 注入漂流瓶违禁词检测函数（独立于主模式）
    def _bottle_sf_check(text):
        if _sf_instance is None:
            return None
        try:
            hit, details, exps = _sf_instance.check(text)
            if not details:
                return {"hit": False}
            HIGH_CONF_METHODS = {'精确匹配', '拼音匹配', '拆字检测', 'AC自动机', 'pinyin', 'exact', 'component'}
            for d in details:
                if d.probability >= 0.75:
                    return {"hit": True}
                if set(d.methods or []) & HIGH_CONF_METHODS:
                    return {"hit": True}
                if len(set(d.methods or [])) >= 2 and d.probability >= 0.40:
                    return {"hit": True}
            return {"hit": False}
        except Exception:
            return None

    def _bottle_emb_check(text):
        if _emb_instance is None:
            return None
        try:
            hit, details = _emb_instance.check(text)
            return {"hit": hit}
        except Exception:
            return None

    set_bottle_sf_check(_bottle_sf_check)
    set_bottle_emb_check(_bottle_emb_check)


# ---------------------------------------------------------------------
# 系统层连接适配
# ---------------------------------------------------------------------
# 本插件不再自己连 NapCat。功能代码（features/handlers.py 等）当初是按「自带
# 连接」写的：到处都是 `await client.send(send_msg(gid, "..."))`、
# `await client.send_and_wait(get_group_member_info(...))`，参数都是现成的
# OneBot action 字典。下面这个**适配器**把这些调用原样转接到系统层连接
# （`core_api.qq`），于是那五十多个调用点一行都不用动。
#
# 收发两条路径：
#   收 —— 系统层广播 `qq.group_message`，由 `_on_group_message` 消费
#   发 —— `_CoreQQClient` → `QQConnection.call_api()` → 同一条 WebSocket
#
# 没把调用点逐个换成 `core_api.qq.send_group_msg(...)` 是因为那是纯搬运：
# 改五十多处、风险大、收益为零。适配器把差异收敛在这一个类里。


class _CoreQQClient:
    """老 `WSClient` 的 `send` / `send_and_wait` 接口，转接系统层连接。"""

    def __init__(self, qq_api):
        self._qq = qq_api

    def _conn(self):
        conn = self._qq.connection
        if conn is None:
            # 老 WSClient 未连接时抛的也是 RuntimeError（QQNotConnected 就是
            # RuntimeError 的子类），这里保持一致，免得调用方的 except 口味变了
            raise RuntimeError("QQ 连接未启用（config/qqbot.yaml → qqbot.enabled）")
        return conn

    async def send(self, action: dict):
        """只发不等响应 —— 老 `WSClient.send` 的语义。"""
        return await self._conn().call_api(action)

    async def send_and_wait(self, action: dict, timeout: float = 5.0):
        """发并等后端响应，超时返回 None。"""
        return await self._conn().call_api(action, timeout=timeout)


_client = None   # 适配器实例，init() 里建


def _get_client():
    if _client is None:
        raise RuntimeError("qqbot 尚未初始化（_client 未建）")
    return _client


def main(api, core_api):
    # 收发都走系统层了（监听器在 init() 里注册），没有后台线程要起。
    api.get_Logger().info("插件加载完成")


async def _handle_dev_cmd(client, uid, gid, text, raw):
    """处理 .Dev.* 调试指令"""
    parts = raw.strip().split(maxsplit=1)
    cmd = parts[0].upper() if parts else ""
    arg = parts[1].strip() if len(parts) > 1 else ""

    if cmd == ".DEV.报错":
        context = arg or "手动测试"
        try:
            raise RuntimeError(f"手动触发的测试异常 (来自用户 {uid})")
        except Exception as e:
            await _report_error(client, gid, uid, context, e, notify_admin=False)
        entry = _bot_status.errors[0] if _bot_status.errors else {}
        await client.send(send_msg(gid,
            f"[CQ:at,qq={uid}] ✅ 测试错误已触发\n"
            f"记录ID: #{entry.get('id', '?')}\n"
            f"上下文: {context}\n"
            f"事故等级: {entry.get('incident_level', '?')}\n"
            f"危险等级: {entry.get('danger_level', '?')}\n"
            f"查看详细: 后台 → QQBot状态"))

    elif cmd == ".DEV.状态":
        d = _bot_status.to_dict()
        status_icon = "🟢" if d["connected"] else "🔴"
        await client.send(send_msg(gid,
            f"[CQ:at,qq={uid}] QQBot 状态快照\n"
            f"{status_icon} 连接: {'在线' if d['connected'] else '离线'}\n"
            f"⏱ 运行: {d['uptime']}\n"
            f"🔄 重连: {d['reconnect_count']} 次\n"
            f"❌ 错误: {d['error_count']} 条\n"
            f"📦 缓存: {len(d['errors'])} 条"))

    elif cmd == ".DEV.清空错误":
        _bot_status.clear_errors()
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 🗑 错误记录已清空"))


    elif cmd == ".DEV.帮助":
        await client.send(send_msg(gid,
            f"[CQ:at,qq={uid}] Dev 调试指令\n"
            f".Dev.报错 [上下文] — 手动触发测试错误\n"
            f".Dev.状态 — 查看运行状态快照\n"
            f".Dev.清空错误 — 清空所有错误记录\n"
            f".Dev.帮助 — 显示此帮助"))

    else:
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 未知Dev指令，使用 .Dev.帮助 查看可用命令"))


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
        if fg.is_available("复读机"):
            tracker = _repeater_tracker.get(gid)
            if tracker and tracker["text"] == raw and uid not in tracker["users"]:
                tracker["users"].add(uid)
                if len(tracker["users"]) >= 3 and not tracker["done"]:
                    tracker["done"] = True
                    await client.send(send_msg(gid, raw))
            else:
                _repeater_tracker[gid] = {"text": raw, "users": {uid}, "done": False}

        # ---- 群语录随机采集（20% 概率，排除指令消息） ----
        # import 放在无条件位置，避免复读机被禁用/熔断时此处 NameError 导致语录静默停采
        import random as _rnd
        if (fg.is_available("语录采集") and not text.startswith('.')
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
                await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 你没有权限使用该指令"))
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
                import help_image
                b64 = help_image.get_help_image_b64()
                if b64:
                    await client.send(send_msg(gid, f"[CQ:image,file=base64://{b64}]"))
                    return
            except Exception:
                pass
            await client.send(send_msg(gid, f"[CQ:at,qq={uid}] {cmd_help_text()}"))
        elif text.startswith(".语录"):
            logger.info(f"收到语录消息，用户ID: {uid}")
            if not fg.is_available("语录"):
                await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 该功能暂时不可用"))
            else:
                g = fg.get("语录")
                if g: g.record_call()
                try:
                    bottles_path = os.path.join(cfg.PD, "data", "bottles.json")
                    _now = int(time.time())
                    _cd = int(qqbot_config.get("bottle", {}).get("quotes_cooldown", 30))
                    _bdata = load_data(bottles_path)
                    _last = int(_bdata.get("last_action", {}).get("quotes", {}).get(str(uid), 0))
                    if _now - _last < _cd:
                        _wait = _cd - (_now - _last)
                        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 你还需要等待 {_wait} 秒后才能查看语录"))
                    else:
                        import quotes as qmod
                        at_match = re.search(r'\[CQ:at,qq=(\d+)\]', raw)
                        target = int(at_match.group(1)) if at_match else None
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
                            await client.send(send_msg(gid, f"{who}：\n「{quote}」"))
                        else:
                            await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 暂无语录"))
                        _bdata.setdefault("last_action", {}).setdefault("quotes", {})[str(uid)] = _now
                        try:
                            save_data(bottles_path, _bdata)
                        except Exception:
                            pass
                except Exception as e:
                    fg.record_error("语录", e)
                    raise
        elif text.startswith(".DEV."):
            if _is_admin(data):
                await _handle_dev_cmd(client, uid, gid, text, raw)
            else:
                await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 你没有权限使用该指令"))
    except Exception as e:
        await _report_error(client, gid, uid, "消息处理", e, notify_admin=False)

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
