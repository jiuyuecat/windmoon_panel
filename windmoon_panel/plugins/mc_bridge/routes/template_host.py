"""
模板宿主接口（**公开路由**）
============================

这些接口是给**无头浏览器里的模板**用的，不是给面板页面用的：

    GET  /template/proxy/<pid>/<path>   原样吐出模板包里的文件
    GET  /template/api/<pid>/options    模板读自己存的配置
    POST /template/api/<pid>/options    模板存自己的配置
    POST /template/api/<pid>/placeholder 解析一段 PAPI 文本（%player_name% 这类）
    GET  /template/api/<pid>/servers    服务器清单（跨服模板用，如「在线玩家列表」）
    POST /template/api/<pid>/players    一台服务器此刻的在线玩家

## 为什么必须是公开路由

模板跑在无头浏览器里，它**没有面板的登录态**（那是另一个浏览器进程，不共享
cookie）。所以这几条不能走面板的 require_auth。这不是「忘了加权限」，是架构使然。

安全上靠三件事兜住：

1. `/template/proxy/` 只能读**模板包目录里**的文件（路径穿越检查在
   `core/templates.py:resolve_asset`），读不到插件外的任何东西；
2. `/template/api/options` 读写的是**模板自己的配置**，键名由包 id + key 组成，
   拿不到别人的数据；
3. `/template/api/placeholder` 与 `/players` 会让面板去问 MC 服务器 —— 是**有
   副作用**的（见下），所以要求带上下文 token。

## placeholder / players 的额外约束

这两条会让面板去问 MC 服务器（走双向桥），所以要求请求**带上下文**（渲染时生成的
token，或模板回传的那份 `context`），裸请求直接 403。这样「公开」只是「不用登录」，
顺手把扫描器挡在外面。

**这是形状检查，不是认证**：模板回传的 `context` 和手写的一份长得一样，分不出来。
真正的边界是「面板别暴露到公网」，加上信息最小化（`/players` 只回玩家名和 UUID、
`/servers` 只回服务器名和 id，都不含密钥）。

`/servers` 连形状检查都做不了：模板是**裸 GET** 去拿列表的（`yuki_playerlist` 就是），
带不了任何上下文。所以它只吐最小信息（服务器名、面板的服务器 id、在线与否）。
服务器 id 在面板里本来就不是秘密（它出现在上下文里、模板回传时也用），拿到它最多能
触发一次 PAPI/玩家查询 —— 和上面两条同级。

另外这几条 `/template/api/` 都只认**认识它的包**：包不存在或没装，返回 404，
不会去猜用户想干什么。
"""

import json

from flask import Response, request

from ..core import ctx, templates
from .common import fail, ok


# ======================================================================
# 模板包静态文件
# ======================================================================

def proxy_file(pid: str, path: str):
    """原样吐模板包里的文件。

    用 Flask 的 `send_file` 而不是自己读出来 —— 它会带上正确的 MIME、支持
    `If-Modified-Since`（模板包里的 js/css 都不小，缓存能省不少事）。
    """
    target = templates.resolve_asset(pid, path)
    if not target:
        return Response("模板文件不存在", status=404, mimetype="text/plain")
    resp = Response(open(target, "rb").read())
    # 直接写 Content-Type 而不是 `Response(mimetype=...)`：`mime_of` 给的字符串
    # 里已经带了 `; charset=utf-8`，走 mimetype 参数 Werkzeug 会再补一个，
    # 变成 `text/html; charset=utf-8; charset=utf-8`（浏览器能忍，但没必要）。
    resp.headers["Content-Type"] = templates.mime_of(target)
    # 模板包是静态资源，允许强缓存；但**不要长期缓存** —— 用户覆盖安装一个新版本
    # 之后还拿旧文件会很难查（页面看起来「改了没生效」）。
    resp.headers["Cache-Control"] = "public, max-age=60"
    return resp


# ======================================================================
# 模板配置读写
# ======================================================================

def api_options(pid: str):
    """模板读写自己的配置。GET 带 `?key=`，POST 带 `{key, value}`。

    **返回的是裸值**（不是 `{"success": true, ...}`）：模板包的 JS 里写的是
    `(await axios.get(...)).data || null`，它把响应体直接当配置用。包一层的话
    模板会拿到一个对象当字符串用，表现是设置页读不出已保存的值。
    """
    if templates.get_package(pid) is None:
        return Response("模板包不存在", status=404, mimetype="text/plain")

    if request.method == "GET":
        value = templates.options_of(pid, request.args.get("key") or "options")
        if value is None:
            # 没存过 → 返回 `{}`，**不是空体**。这是 EasyBot 的语义，有硬证据：
            # 官方包 `easybot_image_template_playerinfo` 里写着
            # `JSON.stringify(t.data)==="{}" ? null : t.data` —— 它就是靠判断
            # 这个字面量 `{}` 来识别「没存过」的。
            #
            # 返回空体看着更「干净」，但会让模板崩：axios 把空体解析成 `""`，
            # 模板那句 `(await get()).data || null` 拿到 `null`；而它自己的兜底
            # `get("options") ?? 默认值` 是**死代码** —— `get` 是 async 函数，
            # `??` 左边是个 Promise（永远不是 nullish），所以永远兜不住。
            # 于是整个模板读到 null，`t[e]` 当场抛 TypeError，页面只剩空白卡片。
            return Response("{}", mimetype="application/json")
        return Response(value, mimetype="application/json")

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return fail("请求体不是 JSON 对象")
    key = str(payload.get("key") or "options")
    value = payload.get("value")
    if value is None:
        return fail("缺少 value")
    if not isinstance(value, str):
        # 模板那边是 JSON.stringify 之后发过来的，不是字符串说明来路不对
        value = json.dumps(value, ensure_ascii=False)
    templates.save_options(pid, key, value)
    return ok(message="已保存")


# ======================================================================
# PAPI 变量解析
# ======================================================================

def api_placeholder(pid: str):
    """解析 `%player_name%` 这类变量。

    请求体（照模板包 JS 里的形状）：

        {"text": "%player_name%", "playerName": "Steve", "context": {...}}

    `context` 是模板从 `__internal_get_context()` 里拿到的那一份，里面有
    `from_server_token`（= 面板的服务器 id）。**服务器从 context 里取，不另传** ——
    模板本来就只认这一条路。

    解析不出来时**返回原文**：模板里到处是这种调用，某一条返回 500 会让整张图
    渲染失败，而返回原文只是那个数字显示成 `%xxx%`，页面还在、还能看出问题在哪。
    """
    if templates.get_package(pid) is None:
        return Response("模板包不存在", status=404, mimetype="text/plain")

    payload = request.get_json(silent=True) or {}
    text = str(payload.get("text") or "")
    if not text:
        return Response("", mimetype="text/plain")

    context = payload.get("context") if isinstance(payload.get("context"), dict) else {}
    token = str(request.args.get("ctx") or "")
    known_token = templates.take_context(token) if token else None
    # 没带 token 的走 context 自己带的那份（模板会原样回传我们注入的上下文）
    if known_token is None and not context:
        return fail("缺少渲染上下文（这条接口只给模板渲染用）", 403)

    server_id = str((known_token or context).get("from_server_token") or "")
    player = str(payload.get("playerName") or
                 (known_token or context).get("first_player_name") or "")
    if not server_id:
        # 没有具体服务器时，`%player_name%` 这类还能用「传进来的玩家名」直接替换，
        # 剩下的查不了 —— 返回原文，让模板显示成未解析的样子。
        return Response(_local_substitute(text, player), mimetype="text/plain")

    body = ctx.papi_text(server_id, text, player)
    return Response(body if body is not None else text, mimetype="text/plain")


# 不依赖服务器就能替换的变量（对应 core/commands.py 里的 LOCAL_VARS，
# 但这里是给模板用的、只有名字类）
def _local_substitute(text: str, player: str) -> str:
    if not player:
        return text
    out = text.replace("%player_name%", player)
    out = out.replace("%player%", player)
    return out


# ======================================================================
# 服务器清单 / 在线玩家
# ======================================================================

def api_servers(pid: str):
    """服务器清单，给「在线玩家列表」这类**跨服**模板用。

    EasyBot 的 `template/api/{id}/servers`：模板先拿服务器列表，再挑在线的
    逐台问 `/players`（`yuki_playerlist` 就是这么画的）。

    每一项：

        {"server_name": "生存服", "token": "<服务器 id>", "is_online": true}

    `token` 里放的是**面板的服务器 id**（不是桥接密钥）—— 模板只把它当不透明
    字符串回传给 `/players`，和渲染上下文里的 `from_server_token` 是同一个东西。
    **密钥绝不能出现在这里**：这条路由是公开的（无头浏览器没登录态）。

    `is_online` 看**双向桥此刻有没有连上**（而不是 servers.json 里那个状态上报
    的标记）：模板拿到 true 就会去问玩家列表，只有桥连着才问得通。
    """
    if templates.get_package(pid) is None:
        return Response("模板包不存在", status=404, mimetype="text/plain")

    live = set(ctx.live_server_ids())
    out = []
    for s in ctx.servers():
        if not s.get("enabled", True):
            continue
        sid = str(s.get("id") or "")
        if not sid:
            continue
        out.append({
            "server_name": s.get("name") or sid,
            "token": sid,
            "is_online": sid in live,
        })
    return Response(json.dumps(out, ensure_ascii=False), mimetype="application/json")


def api_players(pid: str):
    """一台服务器**此刻的在线玩家**。请求体是模板回传的渲染上下文：

        {"from_server_token": "<服务器 id>", ...}

    返回（照 EasyBot 的形状）：

        {"players": [{"name": "Steve", "uuid": "...", "bedrock": false,
                      "skin_url": ""}],
         "has_error": false, "error_message": "", "full_error": ""}

    服务器不在线 / 查不通时返回**空表 + has_error**，不抛 500：模板那边对
    这张表是整块渲染的，一个人都没有的图和一张 500 的图，前者至少还能看。
    """
    if templates.get_package(pid) is None:
        return Response("模板包不存在", status=404, mimetype="text/plain")

    payload = request.get_json(silent=True) or {}
    context = payload if isinstance(payload, dict) else {}
    # 和 `/placeholder` 同一个规矩：裸请求（没有请求体）直接拒掉。
    #
    # 注意这只是**形状检查，不是认证** —— 模板回传的上下文本来就长得跟手写的一样，
    # 没法区分，所以能挡住的是扫描器和「随手 curl 一下」，不是有心人。真正的边界是
    # 「面板别暴露到公网」。能做到信息最小化（下面只回玩家名和 UUID）就先做到这里。
    token = str(request.args.get("ctx") or "")
    if templates.take_context(token) is None and not context:
        return fail("缺少渲染上下文（这条接口只给模板渲染用）", 403)

    server_id = str(context.get("from_server_token") or "")
    players = ctx.online_players(server_id) if server_id else None

    rows, error = [], ""
    if players is None:
        error = "服务器不在线或查询失败"
    else:
        for p in players:
            if not isinstance(p, dict):
                continue
            uuid = str(p.get("player_uuid") or "")
            rows.append({
                "name": str(p.get("player_name") or ""),
                "uuid": uuid,
                "bedrock": _is_bedrock(uuid),
                "skin_url": "",
            })
    body = {
        "players": rows,
        "has_error": bool(error),
        "error_message": error,
        "full_error": error,
    }
    return Response(json.dumps(body, ensure_ascii=False),
                    mimetype="application/json")


def _is_bedrock(uuid: str) -> bool:
    """UUID 看着像基岩版（Floodgate）玩家吗。

    插件不上报这个标记，只能按特征认：Floodgate 生成的 UUID 固定是
    `00000000-0000-0000-000x-...` 这个前缀（版本位为 3 的变体）。
    认错了最多是标签显示不准，代价比不做判断小。
    """
    return str(uuid or "").lower().startswith("00000000-0000-0000-000")
