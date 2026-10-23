"""
mc_console 的接口层公共件
========================

面板的每个接口都返回 `{"success": bool, "message": str, ...}`，前端 `WM.fetchJSON`
就是按这个契约归一化的。这里包几个小工具，免得十几个路由里反复写同样的形状。
"""

from flask import request, jsonify


def body() -> dict:
    """请求体当成 dict 取。不是 JSON 对象就给空 dict（前端漏传也不会 500）。"""
    payload = request.get_json(silent=True)
    return payload if isinstance(payload, dict) else {}


def ok(**fields):
    return jsonify({"success": True, **fields})


def fail(message: str, code: int = 400, **fields):
    return jsonify({"success": False, "message": message, **fields}), code


def atoi(value, default: int = 0, *, low: int = None, high: int = None) -> int:
    """
    把前端传来的「数字」转成 int。

    前端 input 里拿到的永远是字符串，直接 int() 会在用户清空输入框时炸掉整个
    请求（然后前端只看到 500，不知道是自己没填）。所以统一走这里：
    转不了就用 default，越界就夹到边界。
    """
    try:
        out = int(str(value).strip() or default)
    except (TypeError, ValueError):
        return default
    if low is not None:
        out = max(low, out)
    if high is not None:
        out = min(high, out)
    return out


def truthy(value) -> bool:
    """前端 checkbox 传真布尔，但手改的请求可能传 "false"/"0" 这类字符串。"""
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() not in ("", "0", "false", "no", "off", "none", "null")


def page_args(default_limit: int = 50, max_limit: int = 200):
    """列表接口通用的分页参数：`?page=1&limit=50&q=关键词`。"""
    limit = atoi(request.args.get("limit"), default_limit, low=1, high=max_limit)
    page = atoi(request.args.get("page"), 1, low=1)
    return {
        "keyword": (request.args.get("q") or "").strip(),
        "limit": limit,
        "offset": (page - 1) * limit,
        "page": page,
    }


def need(condition, message: str, code: int = 400):
    """`if not x: return fail(...)` 的短写。返回 None 表示检查通过。

    用法：
        bad = need(sid, "缺少 server_id")
        if bad: return bad
    """
    return None if condition else fail(message, code)
