# 后台 Web API 层（由 main.py 抽离，C3）：所有 /qqbot_api/* 接口在此定义与注册。
# 只在插件内部分层，不涉及框架核心。
import os
import time

from ..core import configq as cfg
from ..core import feature_guard as fg
from ..core.storage import _ABORT, bottles_lock, load_data, save_data, update_bottles
from ..features.penalty import get_penalty_records


def register_all(api_obj, m):
    """把所有后台 Web API 注册到核心提供的 api_obj。
    m: main 模块对象（复用其检测状态与助手函数）。"""
    def _bad(msg, code=400):
        """参数错误统一回 JSON + 400，不让 int(None) 之类炸成 500。"""
        from flask import jsonify
        return jsonify({"success": False, "ok": False, "msg": msg}), code

    def _json_body():
        """silent=True：不无视 Content-Type，挡掉 text/plain 跨站表单 CSRF。"""
        from flask import request
        payload = request.get_json(silent=True)
        return payload if isinstance(payload, dict) else None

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

        if request.method == 'GET':
            # 与插件同一把锁下读，避免读到与后续操作不一致的旧快照
            with bottles_lock:
                data = load_data(path)
            return jsonify(data)

        payload = _json_body()
        if payload is None:
            # 保留 HTTP 200 的旧响应契约（WM.fetchJSON 读 data.success），
            # 前端不会因为这里报错而整页跳转
            return jsonify({"success": False, "msg": "请求体必须是 JSON 对象"})

        # 所有分支的「读 → 改 → 原子写」都在 update_bottles 的 bottles_lock
        # 内完成：Flask 线程与事件回调线程池共用这把锁，不再互相覆盖更新。
        error = []

        def _mutate(data):
            if request.method == 'POST':
                try:
                    gid = int(payload.get('gid', 0))
                    frm = int(payload.get('from', 0))
                    remaining = int(payload.get('remaining_picks', 1))
                except (TypeError, ValueError):
                    error.append(("gid/from/remaining_picks 必须是数字", 400))
                    return _ABORT
                now = int(time.time())
                bid = payload.get('id') or f"{frm}_{now}"
                bottle = {"id": bid, "from": frm, "gid": gid,
                          "text": payload.get('text', ''), "time": now,
                          "remaining_picks": remaining}
                data.setdefault('bottles', []).append(bottle)
                return "新增成功"

            if request.method == 'PUT':
                bid = payload.get('id')
                if not bid:
                    error.append(("缺少 id", 400))
                    return _ABORT
                for b in data.get('bottles', []):
                    if b.get('id') == bid:
                        try:
                            b['gid'] = int(payload.get('gid', b.get('gid', 0)))
                            b['from'] = int(payload.get('from', b.get('from', 0)))
                            b['remaining_picks'] = int(
                                payload.get('remaining_picks', b.get('remaining_picks', 1)))
                        except (TypeError, ValueError):
                            error.append(("gid/from/remaining_picks 必须是数字", 400))
                            return _ABORT
                        b['text'] = payload.get('text', b.get('text', ''))
                        return "保存成功"
                error.append(("未找到漂流瓶", 200))
                return _ABORT

            if request.method == 'DELETE':
                bid = payload.get('id')
                if not bid:
                    error.append(("缺少 id", 400))
                    return _ABORT
                data['bottles'] = [b for b in data.get('bottles', []) if b.get('id') != bid]
                return "删除成功"

            error.append(("不支持的方法", 200))
            return _ABORT

        try:
            ok_msg = update_bottles(path, _mutate)
        except Exception as e:
            return jsonify({"success": False, "msg": str(e)})

        if error:
            msg, code = error[0]
            if code == 400:
                return _bad(msg)
            return jsonify({"success": False, "msg": msg})
        return jsonify({"success": True, "msg": ok_msg})

    api_obj.register_webpage(bottles_api, "/qqbot_api/bottles", methods=["GET", "POST", "PUT", "DELETE"])

    # ---- 漂流瓶违禁词检测模式 API ----
    # 存 data/sf_config.json 的 `bottle_filter_mode`（1.0.11 起从 config.json 的
    # qqbot.bottle 段迁来：运行时数据更新不覆盖，插件读的也是这一份）。
    def bottle_filter_mode_api():
        from flask import jsonify
        if request.method == "GET":
            return jsonify({"mode": _load_sf_config().get("bottle_filter_mode", "keyword")})
        payload = _json_body()
        if payload is None:
            return jsonify({"success": False, "msg": "请求体必须是 JSON 对象"})
        try:
            mode = payload.get("mode", "keyword")
            if mode not in ("keyword", "full", "off"):
                return jsonify({"success": False, "msg": "无效的模式"})
            current = _load_sf_config()
            current["bottle_filter_mode"] = mode
            _save_sf_config(current)
            return jsonify({"success": True, "msg": f"检测模式已切换: {mode}"})
        except Exception as e:
            return jsonify({"success": False, "msg": str(e)})

    api_obj.register_webpage(bottle_filter_mode_api, "/qqbot_api/bottle_filter_mode", methods=["GET", "POST"])

    # ---- 群语录 API ----
    def quotes_api():
        from flask import request, jsonify
        from ..features import quotes as qmod
        if request.method == "GET":
            try:
                page = int(request.args.get("page", 1))
                per_page = int(request.args.get("per_page", 20))
            except (TypeError, ValueError):
                return _bad("page/per_page 必须是数字")
            if page < 1 or per_page < 1 or per_page > 200:
                return _bad("page/per_page 超出允许范围")
            q = (request.args.get("q") or "").strip() or None
            data = qmod.list_quotes(page=page, per_page=per_page, q=q)
            st = qmod.stats()
            data["users"] = st["users"]
            return jsonify(data)
        elif request.method == "DELETE":
            payload = _json_body()
            if payload is None:
                return jsonify({"success": False, "msg": "请求体必须是 JSON 对象"})
            try:
                qid = int(payload.get("id", 0))
            except (TypeError, ValueError):
                return _bad("id 必须是数字")
            try:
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
            data = _json_body()
            if data is None:
                return jsonify({"success": False, "msg": "请求体必须是 JSON 对象"})
            words = data.get("words", [])
            # 检测逻辑会对每个词调 .upper()，非字符串会直接炸掉群消息处理
            if not isinstance(words, list) or not all(isinstance(w, str) for w in words):
                return _bad("words 必须是字符串数组")
            try:
                _save_forbidden_words(words)
                return jsonify({"success": True, "msg": "保存成功"})
            except Exception as e:
                return jsonify({"success": False, "msg": str(e)})
        return jsonify({"success": False, "msg": "不支持的方法"})

    api_obj.register_webpage(forbidden_api, "/qqbot_api/forbidden_words", methods=["GET", "POST"])

    # ---- 违禁检测设置 API（总开关 + 匹配模式）----
    # 存 data/sf_config.json（运行时数据，更新不覆盖），面板「违禁词管理」页读写。
    def forbidden_settings_api():
        from flask import jsonify
        if request.method == "GET":
            c = _load_sf_config()
            return jsonify({
                "enabled": bool(c.get("enabled", True)),
                "mode": "full" if c.get("mode") == "full" else "keyword",
            })
        payload = _json_body()
        if payload is None:
            return jsonify({"success": False, "msg": "请求体必须是 JSON 对象"})
        try:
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
        from flask import jsonify
        if request.method == "GET":
            c = _load_quotes_config()
            return jsonify({"enabled": bool(c.get("enabled", True)),
                            "collect": bool(c.get("collect", True))})
        payload = _json_body()
        if payload is None:
            return jsonify({"success": False, "msg": "请求体必须是 JSON 对象"})
        try:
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
        try:
            page = int(request.args.get("page", 1))
            per_page = int(request.args.get("per_page", 20))
        except (TypeError, ValueError):
            return _bad("page/per_page 必须是数字")
        if page < 1 or per_page < 1 or per_page > 200:
            return _bad("page/per_page 超出允许范围")
        q = request.args.get("q", "")
        action_filter = request.args.get("action", "")
        result = get_penalty_records(page=page, per_page=per_page, q=q, action_filter=action_filter)
        return jsonify(result)

    api_obj.register_webpage(penalty_records_api, "/qqbot_api/penalty_records", methods=["GET"])

    # ---- QQBot 状态监控 API ----
    def bot_status_api():
        from flask import jsonify
        data = _bot_status.to_dict()
        # 注册表里只剩「漂流瓶 / 群管 / 复读机」三个守卫。原来这里还要滤掉
        # 「违禁检测 / 语录 / 语录采集」（开关各归各页），合并进文件后那几个
        # 守卫已不注册，过滤恒空，直接给全量。
        data["features"] = fg.get_all()
        return jsonify(data)

    api_obj.register_webpage(bot_status_api, "/qqbot_api/bot_status", methods=["GET"])

    def feature_toggle_api():
        from flask import jsonify
        payload = _json_body()
        if payload is None:
            return jsonify({"ok": False, "msg": "请求体必须是 JSON 对象"})
        try:
            name = payload.get("name", "")
            enabled = bool(payload.get("enabled", True))
            return jsonify(fg.set_enabled(name, enabled))
        except Exception as e:
            return jsonify({"ok": False, "msg": str(e)})

    api_obj.register_webpage(feature_toggle_api, "/qqbot_api/feature/toggle", methods=["POST"])

    def feature_reset_api():
        from flask import jsonify
        payload = _json_body()
        if payload is None:
            return jsonify({"ok": False, "msg": "请求体必须是 JSON 对象"})
        try:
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
    from .pages.forbidden_words import _get_forbidden_words_html
    from .pages.bottles import _get_bottles_html
    from .pages.quotes import _get_quotes_html
    from .pages.status import _get_status_html
    from .pages.penalty import _get_penalty_html

    _page_map = {
        "forbidden_words": _get_forbidden_words_html,
        "bottles": _get_bottles_html,
        "quotes": _get_quotes_html,
        "status": _get_status_html,
        "penalty": _get_penalty_html,
    }

    def sub_page(feature):
        from flask import Response, jsonify
        fn = _page_map.get(feature)
        if not fn:
            # 原来直接把 feature 拼进 text/html 响应，URL 里带 <script> 就是
            # 反射型 XSS；改成固定 JSON 错误体（前端只显示 HTTP 状态码）
            return jsonify({"error": "未知功能"}), 404
        return Response(fn(), content_type="text/html; charset=utf-8")

    api_obj.register_webpage(sub_page, "/qqbot/api/page/<feature>", methods=["GET"])

