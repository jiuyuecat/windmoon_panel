# 后台 Web API 层（由 main.py 抽离，C3）：所有 /qqbot_api/* 接口在此定义与注册。
# 只在插件内部分层，不涉及框架核心。检测相关的可变状态（_sf_instance/_emb_instance）
# 仍在 main 模块，故通过传入的 main 模块对象 m 访问，避免重复 import 产生第二份状态。
import os
import json
import time
import base64
from datetime import datetime

import configq as cfg
import lottery
import feature_guard as fg
import wordcloud_gen as wcg
from storage import load_data, save_data
from penalty import get_penalty_records
from libertybans_service import (
    LibertyBansDisabledError, query_bans, serialize_ban, summarize_bans,
)


def register_all(api_obj, m):
    """把所有后台 Web API 注册到核心提供的 api_obj。
    m: main 模块对象（复用其检测状态与助手函数）。"""
    # 稳定的助手/状态别名（这些引用不会被重新赋值，可安全绑定为局部）
    _load_forbidden_words = m._load_forbidden_words
    _save_forbidden_words = m._save_forbidden_words
    _load_sf_config = m._load_sf_config
    _save_sf_config = m._save_sf_config
    _build_sf_instance = m._build_sf_instance
    _build_emb_instance = m._build_emb_instance
    _sf_check = m._sf_check
    _sf_available = m._sf_available
    _bot_status = m._bot_status
    _EMB_STATE_PATH = m._EMB_STATE_PATH
    _SF_STATE_PATH = m._SF_STATE_PATH
    # 注意：m._sf_instance / m._emb_instance 会被 _build_* 重新赋值，
    # 故处理函数里一律走 m.xxx 实时读取，不在此绑定局部。

    def bottles_api():
        from flask import request, jsonify
        path = os.path.join(cfg.PD, "data", "bottles.json")
        try:
            if os.path.exists(path):
                with open(path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
            else:
                data = {"bottles": [], "last_action": {"throw": {}, "pick": {}}}
        except Exception:
            data = {"bottles": [], "last_action": {"throw": {}, "pick": {}}}

        if request.method == 'GET':
            return jsonify(data)

        try:
            payload = request.get_json(force=True)
        except Exception as e:
            return jsonify({"success": False, "msg": str(e)})

        # 新增
        if request.method == 'POST':
            gid = int(payload.get('gid', 0))
            frm = int(payload.get('from', 0))
            text = payload.get('text', '')
            remaining = int(payload.get('remaining_picks', 1))
            now = int(time.time())
            bid = payload.get('id') or f"{frm}_{now}"
            bottle = {"id": bid, "from": frm, "gid": gid, "text": text, "time": now, "remaining_picks": remaining}
            data.setdefault('bottles', []).append(bottle)
            try:
                with open(path, 'w', encoding='utf-8') as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
                return jsonify({"success": True, "msg": "新增成功"})
            except Exception as e:
                return jsonify({"success": False, "msg": str(e)})

        # 更新
        if request.method == 'PUT':
            bid = payload.get('id')
            if not bid:
                return jsonify({"success": False, "msg": "缺少 id"})
            found = False
            for b in data.get('bottles', []):
                if b.get('id') == bid:
                    b['gid'] = int(payload.get('gid', b.get('gid', 0)))
                    b['from'] = int(payload.get('from', b.get('from', 0)))
                    b['text'] = payload.get('text', b.get('text', ''))
                    b['remaining_picks'] = int(payload.get('remaining_picks', b.get('remaining_picks', 1)))
                    found = True
                    break
            if not found:
                return jsonify({"success": False, "msg": "未找到漂流瓶"})
            try:
                with open(path, 'w', encoding='utf-8') as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
                return jsonify({"success": True, "msg": "保存成功"})
            except Exception as e:
                return jsonify({"success": False, "msg": str(e)})

        # 删除
        if request.method == 'DELETE':
            bid = payload.get('id')
            if not bid:
                return jsonify({"success": False, "msg": "缺少 id"})
            newb = [b for b in data.get('bottles', []) if b.get('id') != bid]
            data['bottles'] = newb
            try:
                with open(path, 'w', encoding='utf-8') as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
                return jsonify({"success": True, "msg": "删除成功"})
            except Exception as e:
                return jsonify({"success": False, "msg": str(e)})

        return jsonify({"success": False, "msg": "不支持的方法"})

    api_obj.register_webpage(bottles_api, "/qqbot_api/bottles", methods=["GET", "POST", "PUT", "DELETE"])

    # ---- 漂流瓶违禁词检测模式 API ----
    def bottle_filter_mode_api():
        from flask import request, jsonify
        cfg_path = os.path.join(cfg.PD, "config.json")
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                full_cfg = json.load(f)
        except Exception:
            full_cfg = {}
        bottle_cfg = full_cfg.setdefault("qqbot", {}).setdefault("bottle", {})
        if request.method == "GET":
            return jsonify({"mode": bottle_cfg.get("bottle_filter_mode", "in")})
        try:
            payload = request.get_json(force=True)
            mode = payload.get("mode", "in")
            if mode not in ("in", "sf", "embedding", "off"):
                return jsonify({"success": False, "msg": "无效的模式"})
            bottle_cfg["bottle_filter_mode"] = mode
            tmp = cfg_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(full_cfg, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, cfg_path)
            # 就地更新，保持 cfg.config 对象身份不变，避免持有其引用的模块读到旧配置
            cfg.config.clear()
            cfg.config.update(full_cfg)
            return jsonify({"success": True, "msg": f"检测模式已切换: {mode}"})
        except Exception as e:
            return jsonify({"success": False, "msg": str(e)})

    api_obj.register_webpage(bottle_filter_mode_api, "/qqbot_api/bottle_filter_mode", methods=["GET", "POST"])

    # ---- 群语录 API ----
    def quotes_api():
        from flask import request, jsonify
        import quotes as qmod
        if request.method == "GET":
            page = int(request.args.get("page", 1))
            per_page = int(request.args.get("per_page", 20))
            data = qmod.list_quotes(page=page, per_page=per_page)
            st = qmod.stats()
            data["users"] = st["users"]
            return jsonify(data)
        elif request.method == "DELETE":
            try:
                payload = request.get_json(force=True)
                qid = int(payload.get("id", 0))
                qmod.delete_quote(qid)
                return jsonify({"success": True, "msg": "已删除"})
            except Exception as e:
                return jsonify({"success": False, "msg": str(e)})
        return jsonify({"success": False, "msg": "不支持的方法"})

    api_obj.register_webpage(quotes_api, "/qqbot_api/quotes", methods=["GET", "DELETE"])

    # 注册违禁词 API（GET 读取 / POST 保存）— 文件持久化
    def forbidden_api():
        from flask import request, jsonify
        if request.method == "GET":
            words = _load_forbidden_words()
            return jsonify({"words": words})
        elif request.method == "POST":
            try:
                data = request.get_json(force=True)
                words = data.get("words", [])
                _save_forbidden_words(words)
                return jsonify({"success": True, "msg": "保存成功"})
            except Exception as e:
                return jsonify({"success": False, "msg": str(e)})
        return jsonify({"success": False, "msg": "不支持的方法"})

    api_obj.register_webpage(forbidden_api, "/qqbot_api/forbidden_words", methods=["GET", "POST"])

    # ---- sensitive_filter 设置 API ----
    def sf_settings_api():
        from flask import request, jsonify
        if request.method == "GET":
            cfg_data = _load_sf_config()
            cfg_data["available"] = _sf_available
            cfg_data["sf_active"] = m._sf_instance is not None
            cfg_data["emb_active"] = m._emb_instance is not None
            return jsonify(cfg_data)
        elif request.method == "POST":
            try:
                payload = request.get_json(force=True)
                merged = _load_sf_config()
                for k in ("active_mode", "enabled", "use_llm", "llm_api_key", "llm_base_url",
                           "llm_model", "llm_gray_low", "llm_gray_high", "embedding_threshold"):
                    if k in payload:
                        merged[k] = payload[k]
                # 互斥：切换模式时同步 enabled 字段
                if merged.get("active_mode") == "sf":
                    merged["enabled"] = True
                elif merged.get("active_mode") == "embedding":
                    merged["enabled"] = False
                _save_sf_config(merged)
                _build_sf_instance()
                _build_emb_instance()
                return jsonify({"success": True, "msg": "设置已保存",
                                "sf_active": m._sf_instance is not None,
                                "emb_active": m._emb_instance is not None})
            except Exception as e:
                return jsonify({"success": False, "msg": str(e)})
        return jsonify({"success": False, "msg": "不支持的方法"})

    api_obj.register_webpage(sf_settings_api, "/qqbot_api/sf_settings", methods=["GET", "POST"])

    # ---- embedding 反馈 API ----
    def emb_feedback_api():
        from flask import request, jsonify
        if request.method != "POST":
            return jsonify({"success": False, "msg": "仅支持 POST"})
        if m._emb_instance is None:
            return jsonify({"success": False, "msg": "Embedding 检测未启用"})
        try:
            payload = request.get_json(force=True)
            text = payload.get("text", "")
            word = payload.get("word", "")
            result = payload.get("result", "FP")
            if not text:
                return jsonify({"success": False, "msg": "请输入检测文本"})
            m._emb_instance.feedback(text, word, result)
            m._emb_instance.export_state(_EMB_STATE_PATH)
            return jsonify({"success": True, "msg": "反馈已提交"})
        except Exception as e:
            return jsonify({"success": False, "msg": str(e)})

    api_obj.register_webpage(emb_feedback_api, "/qqbot_api/emb_feedback", methods=["POST"])

    # ---- sensitive_filter 反馈 API ----
    def sf_feedback_api():
        from flask import request, jsonify
        if request.method != "POST":
            return jsonify({"success": False, "msg": "仅支持 POST"})
        if m._sf_instance is None:
            return jsonify({"success": False, "msg": "sensitive_filter 未启用"})
        try:
            payload = request.get_json(force=True)
            text = payload.get("text", "")
            word = payload.get("word", "")
            methods = payload.get("methods", [])
            result = payload.get("result", "FP")
            actual = payload.get("actual", True)
            if not text:
                return jsonify({"success": False, "msg": "请输入检测文本"})
            m._sf_instance.feedback(text, word, methods, result, actual=actual)
            m._sf_instance.export_state(_SF_STATE_PATH)
            return jsonify({"success": True, "msg": "反馈已提交，模型已更新"})
        except Exception as e:
            return jsonify({"success": False, "msg": str(e)})

    api_obj.register_webpage(sf_feedback_api, "/qqbot_api/sf_feedback", methods=["POST"])

    # ---- 检测测试 API（双模式） ----
    def sf_test_api():
        from flask import request, jsonify
        if request.method != "POST":
            return jsonify({"success": False, "msg": "仅支持 POST"})
        try:
            payload = request.get_json(force=True)
            text = payload.get("text", "")
            if not text:
                return jsonify({"success": False, "msg": "请输入测试文本"})
            result = _sf_check(text)
            if result is None:
                return jsonify({"success": False, "msg": "检测引擎未启用"})
            if result.get("mode") == "sf" and m._sf_instance is not None:
                result["report"] = m._sf_instance.explain(text)
            return jsonify(result)
        except Exception as e:
            return jsonify({"success": False, "msg": str(e)})

    api_obj.register_webpage(sf_test_api, "/qqbot_api/sf_test", methods=["POST"])

    # ---- 词云 API ----
    def wordcloud_api():
        from flask import request, jsonify
        import wordcloud_gen as wcg
        import base64
        action = request.args.get("action", "")

        if action == "groups":
            scope = cfg.config.get("qqbot", {}).get("scope", [])
            return jsonify({"groups": scope})

        if action == "generate":
            gid = int(request.args.get("gid", 0))
            scope = cfg.config.get("qqbot", {}).get("scope", [])
            if scope and gid not in scope:
                return jsonify({"success": False, "msg": "不在作用域内的群组"})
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
            # 测试词云：内置样例词频 + 临时文件，不读不写 data/wordcloud_data/，不用先选群
            import wordcloud_test as wct
            try:
                img_path = wct.generate_test_wordcloud()
                if img_path and os.path.exists(img_path):
                    with open(img_path, 'rb') as f:
                        img_b64 = base64.b64encode(f.read()).decode('utf-8')
                    wct._cleanup(img_path)
                    return jsonify({"success": True, "image": img_b64})
                return jsonify({"success": False, "msg": "测试词云渲染失败，检查 assets/ 下的字体文件"})
            except Exception as e:
                return jsonify({"success": False, "msg": str(e)})

        if action == "font_metrics":
            # 字体信息：当前字体在若干典型字号下的 bbox 和 mask_size，纯 JSON
            import wordcloud_test as wct
            try:
                return jsonify(wct.font_metrics_info())
            except Exception as e:
                return jsonify({"font_path": None, "tests": [], "error": str(e)})

        return jsonify({"success": False, "msg": "未知操作"})

    api_obj.register_webpage(wordcloud_api, "/qqbot_api/wordcloud", methods=["GET"])

    # ---- 处罚记录 API ----
    def penalty_records_api():
        from flask import request, jsonify
        if request.method != "GET":
            return jsonify({"success": False, "msg": "仅支持 GET"})
        page = int(request.args.get("page", 1))
        per_page = int(request.args.get("per_page", 20))
        q = request.args.get("q", "")
        action_filter = request.args.get("action", "")
        result = get_penalty_records(page=page, per_page=per_page, q=q, action_filter=action_filter)
        return jsonify(result)

    api_obj.register_webpage(penalty_records_api, "/qqbot_api/penalty_records", methods=["GET"])

    # ---- QQBot 状态监控 API ----
    def bot_status_api():
        from flask import jsonify
        data = _bot_status.to_dict()
        data["features"] = fg.get_all()
        return jsonify(data)

    api_obj.register_webpage(bot_status_api, "/qqbot_api/bot_status", methods=["GET"])

    def feature_toggle_api():
        from flask import request, jsonify
        try:
            payload = request.get_json(force=True)
            name = payload.get("name", "")
            enabled = bool(payload.get("enabled", True))
            return jsonify(fg.set_enabled(name, enabled))
        except Exception as e:
            return jsonify({"ok": False, "msg": str(e)})

    api_obj.register_webpage(feature_toggle_api, "/qqbot_api/feature/toggle", methods=["POST"])

    def feature_reset_api():
        from flask import request, jsonify
        try:
            payload = request.get_json(force=True)
            name = payload.get("name", "")
            return jsonify(fg.reset_circuit(name))
        except Exception as e:
            return jsonify({"ok": False, "msg": str(e)})

    api_obj.register_webpage(feature_reset_api, "/qqbot_api/feature/reset", methods=["POST"])

    def bot_status_clear_api():
        from flask import jsonify
        _bot_status.clear_errors()
        return jsonify({"success": True, "msg": "错误记录已清空"})

    api_obj.register_webpage(bot_status_clear_api, "/qqbot_api/bot_status/clear", methods=["POST"])

    # ---- 彩票管理 API ----
    def lottery_admin_api():
        from flask import jsonify
        data = lottery.admin_get_full_state()
        data["rewards"] = lottery.admin_get_all_rewards()
        return jsonify(data)

    api_obj.register_webpage(lottery_admin_api, "/qqbot_api/lottery_admin", methods=["GET"])

    def lottery_toggle_api():
        from flask import request, jsonify
        try:
            payload = request.get_json(force=True)
            enabled = bool(payload.get("enabled", True))
            result = lottery.set_enabled(enabled)
            return jsonify(result)
        except Exception as e:
            return jsonify({"ok": False, "msg": str(e)})

    api_obj.register_webpage(lottery_toggle_api, "/qqbot_api/lottery_admin/toggle", methods=["POST"])

    def lottery_interval_api():
        from flask import request, jsonify
        try:
            payload = request.get_json(force=True)
            days = int(payload.get("days", 1))
            result = lottery.set_interval(days)
            return jsonify(result)
        except Exception as e:
            return jsonify({"ok": False, "msg": str(e)})

    api_obj.register_webpage(lottery_interval_api, "/qqbot_api/lottery_admin/interval", methods=["POST"])

    def lottery_set_nums_api():
        from flask import request, jsonify
        try:
            payload = request.get_json(force=True)
            nums = payload.get("nums", [])
            result = lottery.admin_set_next_nums(nums)
            return jsonify(result)
        except Exception as e:
            return jsonify({"ok": False, "msg": str(e)})

    api_obj.register_webpage(lottery_set_nums_api, "/qqbot_api/lottery_admin/set_nums", methods=["POST"])

    def lottery_clear_nums_api():
        from flask import jsonify
        result = lottery.admin_clear_next_nums()
        return jsonify(result)

    api_obj.register_webpage(lottery_clear_nums_api, "/qqbot_api/lottery_admin/clear_nums", methods=["POST"])

    def lottery_draw_api():
        from flask import jsonify
        lc = lottery.get_lottery_config()
        result = lottery.draw(lc)
        if result.get("ok"):
            for prize_key in ["first", "second", "third"]:
                for t in result["results"].get(prize_key, []):
                    lottery.grant_prize(t["uid"], prize_key)
            lottery.new_round()
        return jsonify(result)

    api_obj.register_webpage(lottery_draw_api, "/qqbot_api/lottery_admin/draw", methods=["POST"])

    def lottery_del_reward_api():
        from flask import request, jsonify
        try:
            payload = request.get_json(force=True)
            idx = int(payload.get("idx", -1))
            result = lottery.admin_delete_reward(idx)
            return jsonify(result)
        except Exception as e:
            return jsonify({"ok": False, "msg": str(e)})

    api_obj.register_webpage(lottery_del_reward_api, "/qqbot_api/lottery_admin/delete_reward", methods=["POST"])

    # ---- LibertyBans 封禁查询 API ----
    def ban_query_api():
        from flask import request, jsonify
        if request.method != "GET":
            return jsonify({"success": False, "msg": "仅支持 GET"})
        name = request.args.get("name", "").strip()
        if not name:
            return jsonify({"success": False, "msg": "请输入玩家名"})
        try:
            records = query_bans(name)
            result = [serialize_ban(r) for r in records[:50]]
            return jsonify({
                "success": True,
                "records": result,
                "stats": summarize_bans(records),
                "truncated": len(records) > len(result),
            })
        except LibertyBansDisabledError:
            return jsonify({"success": False, "msg": "LibertyBans 未启用"})
        except Exception as e:
            return jsonify({"success": False, "msg": f"查询失败: {e}"})

    api_obj.register_webpage(ban_query_api, "/qqbot_api/ban_query", methods=["GET"])

    # ---- 误封反馈 API ----
    _BAN_FB_PATH = os.path.join(cfg.PD, "data", "ban_feedback.json")

    def _load_ban_feedback():
        if not os.path.exists(_BAN_FB_PATH):
            return {"records": []}
        try:
            with open(_BAN_FB_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {"records": []}

    def _save_ban_feedback(data):
        save_data(_BAN_FB_PATH, data)

    def ban_feedback_api():
        from flask import jsonify
        data = _load_ban_feedback()
        return jsonify({"records": data.get("records", [])})

    api_obj.register_webpage(ban_feedback_api, "/qqbot_api/ban_feedback", methods=["GET"])

    def ban_feedback_resolve_api():
        from flask import request, jsonify
        import time as _time
        try:
            payload = request.get_json(force=True)
            fb_id = int(payload.get("id", 0))
            result_text = payload.get("result", "").strip()
            if not result_text:
                return jsonify({"success": False, "msg": "请输入解决结果"})
            data = _load_ban_feedback()
            found = False
            for r in data.get("records", []):
                if r.get("id") == fb_id:
                    r["resolved"] = True
                    r["resolve_result"] = result_text
                    r["resolved_at"] = int(_time.time())
                    found = True
                    break
            if not found:
                return jsonify({"success": False, "msg": "未找到该反馈记录"})
            _save_ban_feedback(data)
            return jsonify({"success": True, "msg": "已标记为已解决"})
        except Exception as e:
            return jsonify({"success": False, "msg": str(e)})

    api_obj.register_webpage(ban_feedback_resolve_api, "/qqbot_api/ban_feedback/resolve", methods=["POST"])
