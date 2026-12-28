"""
模板宿主接口（**公开前缀 + 来源校验**）
============================

这些接口是给**无头浏览器里的模板**用的，不是给面板页面用的：

    GET  /template/proxy/<pid>/<path>   原样吐出模板包里的文件
    GET  /template/api/<pid>/options    模板读自己存的配置
    POST /template/api/<pid>/options    模板存自己的配置
    POST /template/api/<pid>/placeholder 解析一段 PAPI 文本（%player_name% 这类）
    GET  /template/api/<pid>/servers    服务器清单（跨服模板用，如「在线玩家列表」）
    POST /template/api/<pid>/players    一台服务器此刻的在线玩家
    GET  /template/corsanywhere/<pid>/<url>  代取外部资源（EasyBot 的跨域代理）

## 为什么走公开前缀（不能走面板 require_auth）

模板跑在无头浏览器里，它**没有面板的登录态**（那是另一个浏览器进程，不共享
cookie）。所以这几条不能走面板的 require_auth。这不是「忘了加权限」，是架构使然。
不过现在 `main.py:_template_route_allowed()` 已加来源校验：只认本机回环且无代理头
的请求，或已登录且有模板页权限的用户，不再无条件公开。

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
真正的边界仍是「面板别暴露到公网」，加上信息最小化（`/players` 只回玩家名和 UUID、
`/servers` 只回服务器名和 id，都不含密钥）；另外 `main.py:_template_route_allowed()`
已加来源校验（本机回环且无代理头，或已登录且有模板页权限），不再是无条件公开。

`/servers` 连形状检查都做不了：模板是**裸 GET** 去拿列表的（`yuki_playerlist` 就是），
带不了任何上下文。所以它只吐最小信息（服务器名、面板的服务器 id、在线与否）。
服务器 id 在面板里本来就不是秘密（它出现在上下文里、模板回传时也用），拿到它最多能
触发一次 PAPI/玩家查询 —— 和上面两条同级。

另外这几条 `/template/api/` 都只认**认识它的包**：包不存在或没装，返回 404，
不会去猜用户想干什么。
"""

import ast
import json
import math
import operator
import re
import urllib.error
import urllib.request
from urllib.parse import urlparse

from flask import Response, request

from .. import ctx, templates
from .common import fail, ok


# ======================================================================
# 模板包静态文件
# ======================================================================

def proxy_file(pid: str, path: str):
    """原样吐模板包里的文件。

    实现是手写 open+read 把文件字节包进 Response（不走 Flask 的 `send_file`）：
    Content-Type 要用 `templates.mime_of` 给的字符串 —— 说明见下面写头的注释；
    缓存策略也在这一个出口自己控制（见 Cache-Control）。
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
# 跨域代理（EasyBot 的 `/template/corsanywhere/<包id>/<完整URL>`）
# ======================================================================

#: 允许代取的域名白名单。**必须有白名单** —— 这条路由是公开的，
#: 没有白名单就等于给了任何人一台开放代理（拿面板去访问内网地址）。
#: 名单照 EasyBot 模板实际会用的那几个：Mojang 官方接口与皮肤站。
_CORS_ALLOWED_HOSTS = (
    "api.mojang.com",
    "sessionserver.mojang.com",
    "textures.minecraft.net",
    "minotar.net",
    "crafatar.com",
    "mc-heads.net",
)

#: 代取内容的大小上限。皮肤 JSON / PNG 都是几十 KB 级，5MB 足够；
#: 超过就判失败 —— 不然别人可以拿这条路由从大文件站点拖流量。
_CORS_MAX_BYTES = 5 * 1024 * 1024


class _CorsRedirectHandler(urllib.request.HTTPRedirectHandler):
    """跳转也要守白名单。

    urllib 默认会自动跟随 302。如果目标站点返回一个 `Location: http://内网/`，
    不检查就会绕过前面的 host 白名单（典型 SSRF 绕过）。这里在每一跳都重新
    校验 host，不在名单里直接拒绝。
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            host = (urlparse(newurl).hostname or "").lower()
        except ValueError:
            host = ""
        if host not in _CORS_ALLOWED_HOSTS:
            raise urllib.error.HTTPError(
                newurl, code, "redirect target not allowed", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_CORS_OPENER = urllib.request.build_opener(_CorsRedirectHandler)


def cors_anywhere(pid: str, url: str):
    """代模板去取外部资源（EasyBot 的跨域代理）。

    模板跑在无头浏览器里，直接 `fetch` 别人的接口会被 CORS 挡掉。EasyBot 提供了
    `/template/corsanywhere/<包id>/<完整URL>` 这条代理，玩家信息模板就靠它去
    Mojang 查正版皮肤 —— 没有这条，卡片里只能画出一个默认皮肤。

    ## 安全：域名白名单是必须的

    这条路由**公开**（无头浏览器没有面板登录态）。没有白名单的话，任何人都能
    拿面板当跳板去访问内网地址（`http://192.168.x.x/`）—— 这是典型的 SSRF。
    所以只放行上面那几个已知的公开域名，其余一律 403；302 跳转也逐跳校验。

    路径里的 `<url>` 会被 Flask 解码成完整网址（`https://api.mojang.com/...`）。
    """
    if templates.get_package(pid) is None:
        return Response("模板包不存在", status=404, mimetype="text/plain")

    target = str(url or "")
    if not target.startswith(("http://", "https://")):
        return Response("只支持 http/https", status=400, mimetype="text/plain")
    try:
        host = (urlparse(target).hostname or "").lower()
    except ValueError:
        host = ""
    if host not in _CORS_ALLOWED_HOSTS:
        return Response("这个域名不在允许列表里", status=403, mimetype="text/plain")

    try:
        req = urllib.request.Request(target, headers={
            "User-Agent": "WindmoonPanel/3.11 (template cors proxy)",
            "Accept": "*/*",
        })
        with _CORS_OPENER.open(req, timeout=12) as resp:
            data = resp.read(_CORS_MAX_BYTES + 1)
            ctype = resp.headers.get("Content-Type") or "application/octet-stream"
    except Exception as e:
        return Response(f"取不到资源：{type(e).__name__}: {e}",
                        status=502, mimetype="text/plain")
    if len(data) > _CORS_MAX_BYTES:
        return Response("资源太大", status=502, mimetype="text/plain")

    out = Response(data)
    out.headers["Content-Type"] = ctype
    out.headers["Cache-Control"] = "public, max-age=300"
    return out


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

    source = known_token or context
    server_id = str(source.get("from_server_token") or "")
    player = str(payload.get("playerName") or source.get("first_player_name") or "")
    server_name = str(source.get("server_name") or
                      (ctx.server_label(server_id) if server_id else ""))
    player_uuid = str(source.get("player_uuid") or "")

    # 先在本地换掉「不依赖服务器」的变量。这样即使那台服没装 PAPI、或者
    # expansion 暂时没加载，玩家名也不会显示成 `%player_name%`。
    local_text = _local_substitute(text, player, server_name, player_uuid)
    if not server_id:
        # 没有具体服务器时，剩下的变量查不了 —— 返回本地能换的那部分。
        return Response(local_text, mimetype="text/plain")

    body = ctx.papi_text(server_id, local_text, player)
    if body is None:
        return Response(local_text, mimetype="text/plain")
    # PAPI 对不认识的 expansion 会原样保留 `%xxx%`；名字类变量这边再兜一次。
    resolved = _local_substitute(body, player, server_name, player_uuid)
    # 服务器没装 MathExpansion 时 `%math_...%` 会被 PAPI 原样退回；这里自己算一遍。
    # 装了的话 PAPI 已经把 token 替换掉，正则自然不命中，行为不变。
    resolved = _resolve_math_tokens(resolved, server_id, player)
    return Response(resolved, mimetype="text/plain")


# 不依赖服务器就能替换的变量（对应 core/commands.py 里的 LOCAL_VARS，
# 但这里是给模板用的）。空值不替换，避免把变量换成空串后看不出是哪一项没解析。
def _local_substitute(text: str, player: str, server_name: str = "",
                      player_uuid: str = "") -> str:
    pairs = (
        ("%player_name%", player),
        ("%player%", player),
        ("%player_uuid%", player_uuid),
        ("%server_name%", server_name),
        ("%server%", server_name),
    )
    out = str(text or "")
    for key, value in pairs:
        if value:
            out = out.replace(key, str(value))
    return out


# ======================================================================
# `%math_...%` 兜底解析（服务器没装 MathExpansion 时用）
# ======================================================================
#
# EasyBot 模板里会写
# `%math_2:2_{ez-statistic_PLAY_ONE_MINUTE}/20/60/60%小时`。服务器装了
# MathExpansion 时 PAPI 会直接把它算掉；没装时原样退回，面板这边自己解析一遍，
# 免得用户看到一整串原文。math 扩展是服务端 jar，面板进程装不了也不该装，
# 所以只能在渲染前兜底，而不是启动时下载什么扩展包。
#
# 边界：只做白名单算术 + `{papi变量}`，任何一步失败都保留原文（模板宁可显示
# 原文，也不要因为一条变量抛 500 让整张图白掉）；数量/长度/轮数都有上限。

#: 单段文本最多处理多少个 math token；再多只处理前面这些，其余保留原文。
_MATH_MAX_TOKENS = 32
#: 单个表达式长度上限（含占位符名）。
_MATH_MAX_EXPR_LEN = 200
#: `{xxx}` 替换轮数上限（防 PAPI 返回值里又带 `{...}` 造成无限嵌套）。
_MATH_MAX_ROUNDS = 3
#: scale / round 的合法上限（小数位太多没意义，还会撑爆格式化结果）。
_MATH_MAX_DIGITS = 8
#: 幂运算指数绝对值上限（`9**99999999` 会把内存吃光，必须挡住）。
_MATH_MAX_POW = 64

#: `%math_<scale>:<round>_<expr>%` 或 `%math_<expr>%`（后者默认 scale=round=2）。
#: 表达式体 `(?:[^{}%]|\{[^{}]*\})+` 既允许数字/运算符/空白，也允许 `{papi变量}`，
#: 但**不含裸 `%`** —— `%` 既是取模也是 token 定界符，这里把它当定界符，
#: 保证正则不会贪婪地跨过多个 `%` 吃到下一条变量。代价是取模 `%` 不能写进
#: 表达式（它会被当成结束符）；AST 里仍保留 Mod 以支持今后换定界符的情况。
_MATH_TOKEN_RE = re.compile(
    r"%math_(?:(?P<scale>\d{1,3}):(?P<prec>\d{1,3})_)?"
    r"(?P<expr>(?:[^{}%]|\{[^{}]*\})+)%"
)
#: 表达式里待替换的 `{xxx}`（名字非空且不含花括号）。
_MATH_BRACE_RE = re.compile(r"\{([^{}]+)\}")
#: PAPI 返回值必须是纯数字：前后空白由调用方 strip，这里允许正负号和小数。
_MATH_NUMBER_RE = re.compile(r"[+-]?\d+(?:\.\d+)?")

_MATH_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_MATH_UNARYOPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


class _MathFail(Exception):
    """兜底解析里**预期**的失败（占位符离线、嵌套过深等）。

    这类失败保持原文即可，不必每次渲染都刷一条 warning —— 用户模板本来就可能
    引用服务器没装的统计项。真正意外的异常（语法、除零等）才走 `ctx.warn`。
    """


def _math_eval(expr: str):
    """用 AST 白名单算一个已替换掉 `{xxx}` 的表达式；失败直接抛异常。"""
    root = ast.parse(expr.strip(), mode="eval").body

    def walk(node):
        if isinstance(node, ast.Constant):
            # bool 是 int 的子类，但 True/False 不该出现在算术里；复数同理拒绝。
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                raise _MathFail("非法常量")
            return node.value
        if isinstance(node, ast.BinOp):
            fn = _MATH_BINOPS.get(type(node.op))
            if fn is None:
                raise _MathFail("非法运算符")
            left, right = walk(node.left), walk(node.right)
            # 指数过大会把内存/CPU 吃光（如 9**99999999），提前拦住。
            if type(node.op) is ast.Pow and abs(right) > _MATH_MAX_POW:
                raise _MathFail("指数过大")
            return fn(left, right)
        if isinstance(node, ast.UnaryOp):
            fn = _MATH_UNARYOPS.get(type(node.op))
            if fn is None:
                raise _MathFail("非法一元运算符")
            return fn(walk(node.operand))
        # Name / Attribute / Call / Subscript / Compare / 字符串 ... 一律拒绝。
        raise _MathFail("非法表达式节点")

    return walk(root)


def _resolve_math_tokens(text: str, server_id: str, player: str = "") -> str:
    """兜底解析文本里的 `%math_...%`，失败则对应 token 保持原文。

    `{xxx}` 一律构造 `%xxx%` 走 `ctx.papi_text` 复用现有桥链路；解析结果必须
    是纯数字，否则整条 token 保持原文（不做半解析）。全程不打印玩家名或完整
    表达式，只按异常类型记日志。
    """
    out = str(text or "")
    tokens = list(_MATH_TOKEN_RE.finditer(out))
    if not tokens:
        return out
    if len(tokens) > _MATH_MAX_TOKENS:
        ctx.warn(f"模板 math 变量过多（{len(tokens)} 个），只处理前 {_MATH_MAX_TOKENS} 个")
        tokens = tokens[:_MATH_MAX_TOKENS]

    # 倒序替换，避免前面的 token 被后面的替换影响定位。
    for token in reversed(tokens):
        whole = token.group(0)
        expr = token.group("expr")
        if len(expr) > _MATH_MAX_EXPR_LEN:
            continue
        scale_s, prec_s = token.group("scale"), token.group("prec")
        try:
            scale = int(scale_s) if scale_s is not None else 2
            prec = int(prec_s) if prec_s is not None else 2
            if not (0 <= scale <= _MATH_MAX_DIGITS and 0 <= prec <= _MATH_MAX_DIGITS):
                raise _MathFail("精度越界")

            # 逐轮把 `{xxx}` 换成 PAPI 返回的纯数字；新出现的 `{...}` 下一轮再处理。
            for _ in range(_MATH_MAX_ROUNDS):
                found = list(_MATH_BRACE_RE.finditer(expr))
                if not found:
                    break
                for brace in reversed(found):
                    name = brace.group(1)
                    value = ctx.papi_text(server_id, "%" + name + "%", player)
                    raw = "" if value is None else str(value).strip()
                    if not _MATH_NUMBER_RE.fullmatch(raw):
                        raise _MathFail("占位符未解析成数字")
                    expr = expr[:brace.start()] + raw + expr[brace.end():]
            else:
                if _MATH_BRACE_RE.search(expr):
                    raise _MathFail("嵌套替换超过上限")

            result = _math_eval(expr)
            # 防超大整数被格式化成几十万位的字符串。
            if isinstance(result, int) and result.bit_length() > 1024:
                raise _MathFail("数值过大")
            if not math.isfinite(result):
                raise _MathFail("结果非有限数")
            # 先按 prec 四舍五入，再按 scale 固定小数位（如 2/2 → "2.00"）。
            rounded = round(result, prec)
            if rounded == 0:  # 抹掉 -0.00 这种难看的尾巴
                rounded = 0.0
            rendered = f"{rounded:.{scale}f}"
        except _MathFail:
            continue  # 预期失败：整条 token 保持原文
        except Exception as e:
            # 语法错误 / 除零 / 溢出 / 递归过深等；只记异常类型，不含表达式与玩家。
            ctx.warn(f"模板 math 解析失败（{type(e).__name__}），已保留原文")
            continue
        out = out.replace(whole, rendered, 1)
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

    `is_online` 看**双向桥此刻有没有连上**（而不是服务器清单里那个状态上报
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
