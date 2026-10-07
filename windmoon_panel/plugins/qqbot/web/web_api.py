# 后台 Web API 层（由 main.py 抽离，C3）：所有 /qqbot_api/* 接口在此定义与注册。
# 只在插件内部分层，不涉及框架核心。
import os
import json
import time
import base64
from datetime import datetime

import configq as cfg
import feature_guard as fg
from storage import load_data, save_data
from penalty import get_penalty_records


def register_all(api_obj, m):
    """把所有后台 Web API 注册到核心提供的 api_obj。
    m: main 模块对象（复用其检测状态与助手函数）。"""
    # 稳定的助手/状态别名（这些引用不会被重新赋值，可安全绑定为局部）
    _load_forbidden_words = m._load_forbidden_words
    _save_forbidden_words = m._save_forbidden_words
    _load_sf_config = m._load_sf_config
    _save_sf_config = m._save_sf_config
    _load_quotes_config = m._load_quotes_config
    _save_quotes_config = m._save_quotes_config
    _bot_status = m._bot_status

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
            return jsonify({"mode": bottle_cfg.get("bottle_filter_mode", "keyword")})
        try:
            payload = request.get_json(force=True)
            mode = payload.get("mode", "keyword")
            if mode not in ("keyword", "full", "off"):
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
            q = (request.args.get("q") or "").strip() or None
            data = qmod.list_quotes(page=page, per_page=per_page, q=q)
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

    # ---- 违禁检测设置 API（总开关 + 匹配模式）----
    # 存 data/sf_config.json（运行时数据，更新不覆盖），面板「违禁词管理」页读写。
    def forbidden_settings_api():
        from flask import request, jsonify
        if request.method == "GET":
            c = _load_sf_config()
            return jsonify({
                "enabled": bool(c.get("enabled", True)),
                "mode": "full" if c.get("mode") == "full" else "keyword",
            })
        try:
            payload = request.get_json(force=True)
            c = _load_sf_config()
            if "enabled" in payload:
                c["enabled"] = bool(payload["enabled"])
            if "mode" in payload:
                mode = payload["mode"]
                if mode not in ("keyword", "full"):
                    return jsonify({"success": False, "msg": "无效的匹配模式"})
                c["mode"] = mode
            _save_sf_config({"enabled": bool(c.get("enabled", True)),
                             "mode": "full" if c.get("mode") == "full" else "keyword"})
            return jsonify({"success": True, "msg": "设置已保存"})
        except Exception as e:
            return jsonify({"success": False, "msg": str(e)})

    api_obj.register_webpage(forbidden_settings_api, "/qqbot_api/forbidden_settings",
                             methods=["GET", "POST"])

    # ---- 语录设置 API（总开关 + 采集开关）----
    # 存 data/quotes_config.json。原来是「语录」/「语录采集」两个功能守卫，合并成一个。
    def quotes_settings_api():
        from flask import request, jsonify
        if request.method == "GET":
            c = _load_quotes_config()
            return jsonify({"enabled": bool(c.get("enabled", True)),
                            "collect": bool(c.get("collect", True))})
        try:
            payload = request.get_json(force=True)
            c = _load_quotes_config()
            if "enabled" in payload:
                c["enabled"] = bool(payload["enabled"])
            if "collect" in payload:
                c["collect"] = bool(payload["collect"])
            _save_quotes_config(c)
            return jsonify({"success": True, "msg": "设置已保存"})
        except Exception as e:
            return jsonify({"success": False, "msg": str(e)})

    api_obj.register_webpage(quotes_settings_api, "/qqbot_api/quotes_settings",
                             methods=["GET", "POST"])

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
        # 只有「漂流瓶 / 群管 / 复读机」还是功能守卫。「违禁检测」的开关归
        # 「违禁词管理」页、「语录」/「语录采集」合并后归「群语录管理」页，
        # 都不在这里出现 —— 免得同一个开关两处能改、说法还可能不一致。
        _HIDDEN = {"违禁检测", "语录", "语录采集"}
        data["features"] = [f for f in fg.get_all() if f["name"] not in _HIDDEN]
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

    # ---- 子页面 AJAX 端点（QQBot 管理页展开折叠区域时调用）----
    from pages.forbidden_words import _get_forbidden_words_html
    from pages.bottles import _get_bottles_html
    from pages.quotes import _get_quotes_html
    from pages.status import _get_status_html
    from pages.penalty import _get_penalty_html

    _page_map = {
        "forbidden_words": _get_forbidden_words_html,
        "bottles": _get_bottles_html,
        "quotes": _get_quotes_html,
        "status": _get_status_html,
        "penalty": _get_penalty_html,
    }

    def sub_page(feature):
        from flask import Response
        fn = _page_map.get(feature)
        if not fn:
            return Response("未知功能: " + feature, status=404)
        return Response(fn(), content_type="text/html; charset=utf-8")

    api_obj.register_webpage(sub_page, "/qqbot/api/page/<feature>", methods=["GET"])

