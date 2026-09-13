import sys
import os
# 插件根目录 + 各功能子目录都加入 sys.path，让扁平 import（import lottery 等）在分文件夹后依旧可用。
# main 由宿主最先加载，故此处在任何插件 import 之前完成 bootstrap。
_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
for _sub in ("", "core", "features", "detection", "external", "web"):
    _p = os.path.join(_BASE_DIR, _sub) if _sub else _BASE_DIR
    if _p not in sys.path:
        sys.path.insert(0, _p)

import asyncio
import json
import re
import threading
import time
from datetime import datetime

import configq as cfg
import ws_client
from handlers import (
    handle_like, handle_hitokoto, handle_random, handle_help,
    handle_ban, handle_unban, handle_kick, handle_whole_ban,
    handle_system_status, handle_throw_bottle, handle_pick_bottle,
    handle_my_bottles, handle_delete_bottle,
    handle_wordcloud, _get_nickname,
    set_bottle_sf_check, set_bottle_emb_check,
    set_logger as _set_handlers_logger,
    handle_ban_query, handle_ban_feedback_submit,
    COMMAND_REGISTRY, cmd_help_text,
)
import wordcloud_gen as wcg
import lottery
import feature_guard as fg
from libertybans_service import (
    LibertyBansDisabledError,
    query_bans,
    serialize_ban,
    summarize_bans,
)
from utils import send_msg, delete_msg, set_group_ban
from storage import load_data, save_data
from bot_status import BotStatus
from penalty import record_penalty_violation, get_penalty_records
from web_pages import (
    _get_forbidden_words_html, _get_bottles_html, _get_quotes_html,
    _get_wordcloud_html, _get_status_html, _get_lottery_html,
    _get_penalty_html, _get_ban_query_html, _get_ban_feedback_html,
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


def _extract_text(msg) -> str:
    """从 go-cqhttp 消息字段中提取纯文本，兼容 str 和 list 两种格式"""
    if isinstance(msg, str):
        return msg
    if isinstance(msg, list):
        parts = []
        for seg in msg:
            if isinstance(seg, dict) and seg.get("type") == "text":
                parts.append(seg.get("data", {}).get("text", ""))
            elif isinstance(seg, str):
                parts.append(seg)
        return "".join(parts)
    return str(msg) if msg else ""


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
    global api, core_api, logger
    api = api_obj
    core_api = core_api_obj
    logger = api.get_Logger()
    _set_handlers_logger(logger)   # handlers 自己的 logging 写不进面板日志，把面板 logger 递过去
    cfg.load_config()
    api.show_log("qqbot加载!", "info")

    # 把 core_api 暴露给 config 模块，方便 handlers 使用
    cfg.core_api = core_api_obj

    # ---- 注册功能守卫 ----
    fg.register("赞我",    label="赞我",      icon="thumbs-up",   desc="给用户点赞10次",         error_threshold=5, window_sec=600)
    fg.register("一言",    label="一言",      icon="quote-left",  desc="获取随机一言",           error_threshold=5, window_sec=600)
    fg.register("随机数",  label="随机数",    icon="dice",        desc="生成随机数",             error_threshold=3, window_sec=600)
    fg.register("漂流瓶",  label="漂流瓶",    icon="ship",        desc="扔/捡漂流瓶系统",        error_threshold=5, window_sec=600)
    fg.register("语录",    label="群语录",    icon="book",        desc="随机群语录",             error_threshold=5, window_sec=600)
    fg.register("词云",    label="词云",      icon="cloud",       desc="生成今日词云",           error_threshold=3, window_sec=600)
    fg.register("群管",    label="群管指令",  icon="gavel",       desc="禁言/解禁/踢人/全体禁言", error_threshold=5, window_sec=600)
    fg.register("违禁检测",label="违禁词检测",icon="shield",      desc="消息违禁词检测与处罚",    error_threshold=5, window_sec=600)
    fg.register("复读机",  label="复读机",    icon="copy",        desc="3人重复自动复读",        error_threshold=3, window_sec=600)
    fg.register("彩票",    label="群彩票",    icon="ticket",      desc="群彩票系统",             error_threshold=5, window_sec=600)
    fg.register("封禁查询",label="封禁查询",  icon="shield",      desc="LibertyBans封禁记录查询", error_threshold=5, window_sec=600)
    fg.register("误封反馈",label="误封反馈",  icon="exclamation-circle", desc="误封反馈提交与处理",  error_threshold=5, window_sec=600)
    fg.load_state()

    # 注册违禁词管理 AJAX 页面和侧边栏
    api_obj.register_AJAX_webpage(_get_forbidden_words_html(), "qqbot_forbidden_words")
    api_obj.register_sidebar("QQBot违禁词", "fa-ban", "qqbot_forbidden_words")
    # 注册漂流瓶管理后台页面和侧边栏
    api_obj.register_AJAX_webpage(_get_bottles_html(), "qqbot_bottles")
    api_obj.register_sidebar("漂流瓶管理", "fa-ship", "qqbot_bottles")
    # 注册群语录管理后台页面和侧边栏
    api_obj.register_AJAX_webpage(_get_quotes_html(), "qqbot_quotes")
    api_obj.register_sidebar("群语录管理", "fa-quote-left", "qqbot_quotes")
    # 注册词云管理后台页面和侧边栏
    api_obj.register_AJAX_webpage(_get_wordcloud_html(), "qqbot_wordcloud")
    api_obj.register_sidebar("词云管理", "fa-cloud", "qqbot_wordcloud")
    # 注册处罚记录管理后台页面和侧边栏
    api_obj.register_AJAX_webpage(_get_penalty_html(), "qqbot_penalty")
    api_obj.register_sidebar("处罚记录", "fa-gavel", "qqbot_penalty")
    # 注册 QQBot 状态监控页面和侧边栏
    api_obj.register_AJAX_webpage(_get_status_html(), "qqbot_status")
    api_obj.register_sidebar("QQBot状态", "fa-heartbeat", "qqbot_status")
    # 注册彩票管理页面和侧边栏
    api_obj.register_AJAX_webpage(_get_lottery_html(), "qqbot_lottery")
    api_obj.register_sidebar("彩票管理", "fa-ticket", "qqbot_lottery")
    # 注册封禁查询页面和侧边栏
    api_obj.register_AJAX_webpage(_get_ban_query_html(), "qqbot_ban_query")
    api_obj.register_sidebar("封禁查询", "fa-shield", "qqbot_ban_query")
    # 注册误封反馈管理页面和侧边栏
    api_obj.register_AJAX_webpage(_get_ban_feedback_html(), "qqbot_ban_feedback")
    api_obj.register_sidebar("误封反馈", "fa-exclamation-circle", "qqbot_ban_feedback")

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

    # 启动期预热 jieba 词典，避免首条消息分词时加载词典卡顿
    try:
        wcg.preload_jieba()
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


def main(api, core_api):
    t = threading.Thread(target=run_ws_client, daemon=True)
    t.start()
    api.get_Logger().info("插件加载完成")


def run_ws_client():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(ws_main())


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

    elif cmd == ".DEV.开奖":
        lc = lottery.get_lottery_config()
        result = lottery.draw(lc)
        if not result["ok"]:
            await client.send(send_msg(gid, f"[CQ:at,qq={uid}] {result['msg']}"))
        else:
            drawn_nums = result["drawn_nums"]
            nums_str = " ".join(f"[{n:02d}]" for n in drawn_nums)
            prize_map = {"first": "🥇一等", "second": "🥈二等", "third": "🥉三等"}
            lines = [f"[CQ:at,qq={uid}] 🎰 手动开奖\n号码: {nums_str}\n共 {result['total_tickets']} 张彩票"]
            for key, label in prize_map.items():
                winners = result["results"].get(key, [])
                if winners:
                    w_str = ", ".join(str(w["uid"]) for w in winners)
                    lines.append(f"{label}: {w_str}")
                else:
                    lines.append(f"{label}: 无人中奖")
            # 发放奖励
            for prize_key in ["first", "second", "third"]:
                for t in result["results"].get(prize_key, []):
                    lottery.grant_prize(t["uid"], prize_key)
            lottery.new_round()
            await client.send(send_msg(gid, "\n".join(lines)))

    elif cmd == ".DEV.买彩票":
        result = lottery.dev_buy_ticket(uid, gid)
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] {result['msg']}"))

    elif cmd == ".DEV.新一期":
        rid = lottery.new_round()
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] ✅ 已开启第 {rid} 期彩票"))

    elif cmd == ".DEV.帮助":
        await client.send(send_msg(gid,
            f"[CQ:at,qq={uid}] Dev 调试指令\n"
            f".Dev.报错 [上下文] — 手动触发测试错误\n"
            f".Dev.状态 — 查看运行状态快照\n"
            f".Dev.清空错误 — 清空所有错误记录\n"
            f".Dev.开奖 — 手动执行彩票开奖\n"
            f".Dev.新一期 — 开启新一轮彩票\n"
            f".Dev.买彩票 — 直接购买彩票(跳过消息门槛)\n"
            f".Dev.帮助 — 显示此帮助"))

    else:
        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 未知Dev指令，使用 .Dev.帮助 查看可用命令"))


async def ws_main():
    qqbot_config = cfg.config.get("qqbot", {})
    url = qqbot_config.get("url", "ws://localhost:8080")
    token = qqbot_config.get("token", "")
    retry_delay = qqbot_config.get("retry_delay", 5)
    scope = qqbot_config.get("scope", [])
    logger.debug(f"QQBot配置 - URL: {url}, Token: {'(已设置)' if token else '(未设置)'}, Retry Delay: {retry_delay}s, Scope: {scope}")

    client = ws_client.WSClient(
        uri=url,
        token=token if token else None,
        reconnect=True,
        reconnect_delay=retry_delay
    )

    async def on_open():
        _bot_status.on_connect()
        logger.info("Bot连接注册成功")
        # 刷新群名缓存（词云图标题要用）。必须 create_task：on_open 是在 _recv_loop 启动前
        # 被 await 的，此处直接 await send_and_wait 没人读响应帧，必然超时。
        async def _refresh_names():
            try:
                names = await wcg.refresh_group_names(client)
                if names:
                    logger.info(f"群名缓存已刷新，共 {len(names)} 个群")
                else:
                    logger.warning("群名缓存刷新失败或为空，词云标题将回退到群号")
            except Exception as e:
                logger.warning(f"群名缓存刷新异常: {type(e).__name__}: {e}")
        asyncio.create_task(_refresh_names())

    async def on_message(msg):
        try:
            data = json.loads(msg)
            logger.debug(f"收到消息: {data}")
        except Exception:
            logger.warning(f"无法解析消息: {msg}")
            return

        post_type = data.get("post_type")

        # 消息事件（只处理群消息；私聊无 gid，走群路径会以 gid=None 持续报错）
        if post_type == "message" and data.get("message_type") == "group":
            uid = data.get("sender", {}).get("user_id") or data.get("user_id")
            raw = data.get("raw_message") or _extract_text(data.get("message", ""))
            text = raw.strip().upper()
            gid = data.get("group_id")

            # 实时读取 scope，后台改群作用域即时生效（不再用启动时缓存的局部变量）
            scope_live = cfg.config.get("qqbot", {}).get("scope", [])
            if gid and (gid in scope_live or not scope_live):
                # 按群功能开关（config.json 的 group_features，未配置即开启）
                lottery_on = cfg.group_feature(gid, "lottery")
                wordcloud_on = cfg.group_feature(gid, "wordcloud")
                try:
                    # 彩票消息计数（带反刷屏）—— 放进 try，避免其异常冒泡触发断线重连
                    if lottery_on:
                        lottery.count_message(uid, text)
                    # 违禁词检测
                    if fg.is_available("违禁检测"):
                        forbidden = _load_forbidden_words()
                        triggered = False
                        sf_result = _sf_check(raw)
                        if sf_result and sf_result.get("hit"):
                            triggered = True
                            logger.info(f"违禁词检测命中: {sf_result.get('details', [])}")
                        elif forbidden:
                            raw_upper = raw.upper()
                            for word in forbidden:
                                if word.upper() in raw_upper:
                                    triggered = True
                                    break
                        if triggered:
                            if lottery.has_reward(uid, "forbidden_pass"):
                                lottery.use_reward(uid, "forbidden_pass")
                                logger.info(f"用户 {uid} 使用违禁词免死金牌豁免")
                            else:
                                mid = data.get("message_id")
                                if mid:
                                    try:
                                        await client.send(delete_msg(mid))
                                    except Exception as e:
                                        logger.warning(f"撤回消息失败: {e}")
                                try:
                                    action, cnt, dur = record_penalty_violation(uid, gid, raw)
                                    if action == "警告":
                                        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] ! 消息含有{len((sf_result or {}).get('details', [])) or 1}个违禁词（第1次），已撤回并警告"))
                                    else:
                                        await client.send(set_group_ban(gid, uid, dur))
                                        dur_m = dur // 60
                                        await client.send(send_msg(gid, f"[CQ:at,qq={uid}] !! 消息含有{len((sf_result or {}).get('details', [])) or 1}个违禁词（第{cnt}次），禁言 {dur_m} 分钟"))
                                except Exception as e:
                                    fg.record_error("违禁检测", e)
                                    logger.warning(f"违禁词处罚执行失败: {e}")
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
                    import quotes as qmod
                    import random as _rnd
                    if not text.startswith('.') and len(raw) >= 4 and _rnd.random() < 0.20:
                        try:
                            qmod.insert_quote(uid, gid, raw)
                        except Exception:
                            pass

                    # ---- 词云数据采集（排除指令消息；本群关了词云就连采集一起停） ----
                    if wordcloud_on and not text.startswith('.'):
                        try:
                            today = datetime.now().strftime('%Y-%m-%d')
                            words = wcg.collect_words(raw)
                            wcg.save_words(today, words, gid)
                            wcg.count_message(today, gid)
                        except Exception:
                            pass

                    # ---- 注册表驱动指令分发 ----
                    cmd_entry = _find_cmd(text)
                    if cmd_entry and cmd_entry.get("fn"):
                        cmd_name = cmd_entry["name"]
                        logger.info(f"收到{cmd_name}消息，用户ID: {uid}")

                        if cmd_entry.get("admin") and not _is_admin(data):
                            await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 你没有权限使用该指令"))
                        elif cmd_entry.get("gfeature") and not cfg.group_feature(gid, cmd_entry["gfeature"]):
                            # 按群功能开关（注册表条目里的 gfeature 字段），未配置即开启
                            await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 本群未开启「{cmd_name}」功能"))
                        else:
                            fn = cmd_entry["fn"]
                            if cmd_entry.get("raw"):
                                coro = fn(client, uid, gid, raw)
                            else:
                                coro = fn(client, uid, gid)
                            feature_map = {
                                "赞我": "赞我", "一言": "一言", "随机数": "随机数",
                                "扔漂流瓶": "漂流瓶", "捡漂流瓶": "漂流瓶",
                                "我的漂流瓶": "漂流瓶", "删除漂流瓶": "漂流瓶",
                                "词云": "词云", "禁言": "群管", "解禁": "群管",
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
                                import quotes as qmod
                                bottles_path = os.path.join(cfg.PD, "data", "bottles.json")
                                _now = int(time.time())
                                _cd = int(qqbot_config.get("bottle", {}).get("quotes_cooldown", 30))
                                _bdata = load_data(bottles_path)
                                _last = int(_bdata.get("last_action", {}).get("quotes", {}).get(str(uid), 0))
                                if _now - _last < _cd:
                                    _wait = _cd - (_now - _last)
                                    await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 你还需要等待 {_wait} 秒后才能查看语录"))
                                else:
                                    at_match = re.search(r'\[CQ:at,qq=(\d+)\]', raw)
                                    target = int(at_match.group(1)) if at_match else None
                                    quote = qmod.random_quote(target, gid) if target else qmod.random_quote(uid, gid)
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
                    elif text in (".买彩票", ".我的彩票", ".开奖记录", ".彩票帮助"):
                        # 按群功能开关：本群关了彩票就只回一句，不再往下走
                        if not cfg.group_feature(gid, "lottery"):
                            await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 本群未开启彩票功能"))
                        elif text == ".买彩票":
                            await _call_feature("彩票", lottery.handle_buy(client, uid, gid), client, gid, uid)
                        elif text == ".我的彩票":
                            await _call_feature("彩票", lottery.handle_my_tickets(client, uid, gid), client, gid, uid)
                        elif text == ".开奖记录":
                            await _call_feature("彩票", lottery.handle_lottery_result(client, uid, gid), client, gid, uid)
                        else:
                            await lottery.handle_lottery_help(client, uid, gid)
                    elif text.startswith(".DEV."):
                        if _is_admin(data):
                            await _handle_dev_cmd(client, uid, gid, text, raw)
                        else:
                            await client.send(send_msg(gid, f"[CQ:at,qq={uid}] 你没有权限使用该指令"))
                except Exception as e:
                    await _report_error(client, gid, uid, "消息处理", e, notify_admin=False)

        # 通知事件（新人入群欢迎）
        elif post_type == "notice" and data.get("notice_type") == "group_increase":
            gid = data.get("group_id")
            new_uid = data.get("user_id")
            qcfg = cfg.config.get("qqbot", {})
            scope_live = qcfg.get("scope", [])
            if gid and (gid in scope_live or not scope_live):
                try:
                    logger.info(f"群{gid}有新成员{new_uid}加入")
                    welcome_msg = qcfg.get("welcome_message", "欢迎新成员加入！").format(uid=new_uid)
                    await client.send(send_msg(gid, welcome_msg))
                except Exception as e:
                    await _report_error(client, gid, None, "入群通知", e)

    async def on_close():
        _bot_status.on_disconnect()
        logger.info("Bot连接已关闭")

    async def on_error(exc):
        import traceback as _tb, sys
        _, _, tb = sys.exc_info()
        tb_str = "".join(_tb.format_exception(type(exc), exc, tb)) if tb else f"{type(exc).__name__}: {exc}"
        _bot_status.record_error("WebSocket连接", exc, tb_str)
        logger.error(f"Bot连接发生错误: {type(exc).__name__}: {exc}")

    client.on_open = on_open
    client.on_message = on_message
    client.on_close = on_close
    client.on_error = on_error

    # 启动词云每日定时任务
    wc_cfg = qqbot_config.get("wordcloud", {})
    if wc_cfg.get("enabled", True):
        wc_hour = int(wc_cfg.get("hour", 21))
        asyncio.create_task(wcg.daily_task(client, scope, hour=wc_hour))
    # 词频缓冲定时落盘（无论词云是否启用都要跑，否则内存缓冲不落盘）
    asyncio.create_task(wcg.flush_loop(60))

    # 启动彩票定时任务
    lt_cfg = qqbot_config.get("lottery", {})
    lottery.load_msg_counts()  # 回灌当天消息计数，避免重启丢进度（与彩票是否启用无关）
    if lt_cfg.get("enabled", True):
        lottery.ensure_round()
        asyncio.create_task(lottery.daily_draw_task(client, scope, hour=int(lt_cfg.get("draw_hour", 21))))
        asyncio.create_task(lottery.auto_like_daily_task(client))

    # 定时刷新彩票消息计数
    async def _flush_loop():
        while True:
            await asyncio.sleep(300)
            lottery.flush_msg_counts()
    asyncio.create_task(_flush_loop())

    await client.run_forever()
