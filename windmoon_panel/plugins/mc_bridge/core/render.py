"""
出图挂钩
========

`core/commands.py` 与 `routes/commands.py` 里的 `render_or_empty(...)` 会到这里找
同名函数，**找不到就返回空串**，调用方降级成发文本。这样「没装渲染器」不会变成
「命令不能用」。

每个函数返回的是 **CQ 图片码里的那个 file 值**（`core/commands.py` 会拼成
`[CQ:image,file=...]`），不是 PNG 字节 —— 面板把图写到磁盘再给路径，比塞
base64 省内存（大图 base64 会把消息撑爆，QQ 那边也有限制）。

## 两条出图路线

1. **模板包**（EasyBot 那些 Vue 应用）：`templates.render_template(...)`，
   走「托管 + 无头浏览器访问」的路子。这是「图片模板」页里配的那些。

2. **内置卡片**（这个文件拼的 HTML）：面板自带的一张简单卡片，
   用于「用户没配任何模板但开了图片模式」的场合。**有它兜底，
   功能不至于因为没配模板就完全用不了。**

两条路都依赖面板系统级的渲染服务（`core/render.py`），没配好就返回空串。
"""

import os
import re
import time
import uuid
from typing import Optional

from . import ctx, templates

# 面板渲染服务把图写这里。放在插件 data 目录下，卸载插件时一起清掉。
_OUT_DIR_NAME = "render"

# 出图目录最多留多少个文件。渲染是「每次一个文件」的写法，不清会越积越多。
# 20 张够用：QQ 发图是读一次就完事，不需要长期留着。
_KEEP_FILES = 20

# Minecraft 的颜色代码（§a 这类）在网页里会显示成乱码方块，出图前要洗掉。
_MC_COLOR = re.compile(r"[§&][0-9a-fk-orA-FK-OR]")


# ======================================================================
# 工具
# ======================================================================

def strip_colors(text: str) -> str:
    """去掉 MC 的颜色代码。发给群里是文本时无所谓，**画进图里就是乱码**。"""
    return _MC_COLOR.sub("", str(text or ""))


def _out_dir() -> str:
    # 用 init 时抄下来的数据目录，别现问面板要 —— 出图是在请求线程 / 异步循环里
    # 发生的，那时候 `core_api.plugin_data_dir()` 已经拿不到上下文了。
    path = os.path.join(ctx.data_dir(), _OUT_DIR_NAME)
    if not os.path.isdir(path):
        os.makedirs(path, exist_ok=True)
    return path


def save_png(png: bytes, prefix: str = "card") -> str:
    """把 PNG 落盘，返回 CQ 图片码要用的 file 值。

    落盘而不是走 base64：OneBot 后端读本地文件最省事，也避免把几 MB 的
    base64 塞进消息体（QQ 对单条消息有大小限制，超了整条消息发不出去，
    表现是「图没发出来，连文字也没了」）。
    """
    if not png:
        return ""
    path = os.path.join(_out_dir(), f"{prefix}-{int(time.time())}-{uuid.uuid4().hex[:6]}.png")
    with open(path, "wb") as f:
        f.write(png)
    _prune()
    return f"file:///{path.lstrip('/')}"


def _prune() -> None:
    """只留最近的 `_KEEP_FILES` 个文件。"""
    try:
        directory = _out_dir()
        items = []
        for name in os.listdir(directory):
            full = os.path.join(directory, name)
            if os.path.isfile(full):
                items.append((os.path.getmtime(full), full))
        items.sort(reverse=True)
        for _mtime, full in items[_KEEP_FILES:]:
            try:
                os.remove(full)
            except OSError:
                pass
    except Exception:
        pass          # 清理失败不该影响出图本身


async def _render(html: str, *, width: int = 0, **kwargs) -> str:
    """渲染一段 HTML → 落盘 → 返回 file 值。**异步上下文里用。**"""
    service = ctx.render_service()
    if service is None:
        return ""
    png = await ctx.ablocking(service.render, html, width=width, **kwargs)
    return save_png(png)


def available() -> bool:
    """渲染器能不能用。给页面显示「图片模式是否真的有效」用。"""
    service = ctx.render_service()
    if service is None:
        return False
    return bool(service.status().get("engine_effective"))


# ======================================================================
# 内置卡片
# ======================================================================
# 一张卡片一套配色 —— 面板本身就是深色主题，这里跟着走，用户在群里看到的
# 图跟面板风格一致。字体用系统字体族，Linux 上会落到 Noto/文泉驿。

_CARD_CSS = """
  * { box-sizing: border-box; }
  body { margin:0; font-family: system-ui, "Microsoft YaHei", "PingFang SC",
         "Noto Sans CJK SC", sans-serif; background:transparent; }
  .card { background:#1f2430; color:#e8ecf3; border-radius:12px; padding:18px 20px;
          overflow:hidden; }
  .card.plain { background:#fff; color:#1f2430; }
  .hd { display:flex; align-items:center; gap:8px; margin-bottom:12px; }
  .title { font-size:16px; font-weight:600; }
  .tag { font-size:11px; padding:2px 8px; border-radius:999px;
         background:rgba(255,255,255,.12); color:#a9b4c6; }
  .row { display:flex; gap:10px; font-size:13px; line-height:1.7;
         padding:4px 0; border-bottom:1px solid rgba(255,255,255,.06); }
  .row:last-child { border-bottom:0; }
  .k { color:#8b97ab; flex:none; min-width:64px; }
  .v { white-space:pre-wrap; word-break:break-all; }
  .ft { margin-top:12px; font-size:11px; color:#6d788c; }
"""


def _page(body_html: str, css: str = "") -> str:
    return ("""<!DOCTYPE html>
<html><head><meta charset="utf-8">
<style>%s%s</style></head>
<body>%s</body></html>""" % (_CARD_CSS, css, body_html))


# ======================================================================
# 挂钩：命令回图（ImageMode）
# ======================================================================

async def command_card(cmd: dict = None, body: str = "", base: dict = None) -> str:
    """自定义命令的「图片模式」出图。

    优先用**模板包**：命令的 Scopes 里挑得出服务器，就找那个服务器上有配关键词
    的模板来渲染；没有就退回内置卡片。`body` 是命令已经跑出来的文本结果。
    """
    cmd = cmd or {}
    base = base or {}
    body = strip_colors(body)

    # 模板包优先：`MultipleAccountTips` 之类是 EasyBot 的字段，这里只借它的 key
    image = await _render_via_template(cmd, base, body)
    if image:
        return image

    where = str(base.get("server_name") or "").strip() or "服务器"
    rows = "".join(
        '<div class="row"><span class="v">%s</span></div>' % _esc(line)
        for line in (body or "（没有输出）").split("\n") if line.strip())
    html = _page(
        '<div class="card">'
        '<div class="hd"><span class="title">%s</span>'
        '<span class="tag">%s</span></div>%s'
        '<div class="ft">Windmoon Panel</div></div>'
        % (_esc(str(cmd.get("CommandName") or "命令结果")), _esc(where), rows))
    return await _render(html, width=520)


def pick_template_for(server_id: str) -> Optional[dict]:
    """挑一个「在这台服务器上配了关键词」的模板。挑不到返回 None。

    为什么按关键词挑：命令本身没有「用哪个模板出图」的字段（EasyBot 的
    command.json 里也没有），而关键词配置是**唯一**表达了「这个模板跟这台服务器
    有关」的地方 —— 按它挑是唯一有依据的选法。
    """
    server_id = str(server_id or "")
    if not server_id:
        return None
    packages, _broken = templates.list_packages()
    for pkg in packages:
        for item in templates.keywords_of(pkg["id"]):
            if not any(str(k.get("token") or "") == server_id
                       for k in (item.get("keywords") or [])):
                continue
            found = templates.get_template(pkg["id"], item.get("key"))
            if found:
                return {"pid": pkg["id"], "key": item["key"], "found": found}
    return None


async def _render_via_template(cmd: dict, base: dict, body: str) -> str:
    """找模板包渲染命令结果。找不到 / 渲染失败返回空串（调用方用内置卡片兜底）。"""
    picked = pick_template_for(str(base.get("server_id") or ""))
    if not picked:
        return ""
    context = templates.build_context(
        user_id=str(base.get("user_id") or ""),
        player_name=str(base.get("player_name") or ""),
        server_id=str(base.get("server_id") or ""), is_bind=True,
        extra={"command": str(cmd.get("CommandName") or ""), "output": body})
    try:
        png = await templates.arender_template(picked["pid"], picked["key"], context)
    except Exception as e:
        ctx.warn(f"[渲染] 模板出图失败，改用内置卡片: {type(e).__name__}: {e}")
        return ""
    return save_png(png, "cmd")


# ======================================================================
# 挂钩：远程命令控制台出图
# ======================================================================

async def console_card(title: str = "", command: str = "", operator: str = "",
                       results: list = None, lines: list = None) -> str:
    """远程命令的控制台回显图。"""
    results = results or []
    rows = []
    for r in results:
        ok_ = bool(r.get("success"))
        rows.append(
            '<div class="row"><span class="k">%s</span><span class="v">%s</span></div>'
            % (_esc(str(r.get("name") or "")),
               _esc(strip_colors(str(r.get("result") or ""))) or
               ('<span class="tag">成功</span>' if ok_ else '<span class="tag">失败</span>')))
    if not rows:
        for line in (lines or []):
            rows.append('<div class="row"><span class="v">%s</span></div>'
                        % _esc(strip_colors(line)))
    html = _page(
        '<div class="card">'
        '<div class="hd"><span class="title">%s</span>'
        '<span class="tag">%s</span></div>%s'
        '<div class="ft">Windmoon Panel</div></div>'
        % (_esc(strip_colors(title) or "远程命令"),
           _esc(strip_colors(operator) or "面板"),
           "".join(rows) or '<div class="row"><span class="v">（没有输出）</span></div>'))
    return await _render(html, width=640)


# ======================================================================
# 挂钩：玩家信息卡 / 在线列表（内置模板，供「图片模板」页一键启用）
# ======================================================================

async def player_card(player: dict = None, servers: list = None, extra: dict = None) -> str:
    """玩家信息卡：名字、UUID、绑定的 QQ、所在服务器、在线状态。"""
    player = player or {}
    extra = extra or {}
    rows = [
        ("玩家名", player.get("name") or ""),
        ("UUID", player.get("uuid") or "（未记录）"),
        ("绑定账号", extra.get("social") or "（未绑定）"),
        ("服务器", "、".join(str(s) for s in (servers or [])) or "（无）"),
        ("最后在线", extra.get("last_seen") or "—"),
    ]
    body = "".join('<div class="row"><span class="k">%s</span>'
                   '<span class="v">%s</span></div>' % (_esc(k), _esc(str(v)))
                   for k, v in rows)
    html = _page('<div class="card"><div class="hd"><span class="title">%s</span></div>%s'
                 '<div class="ft">Windmoon Panel</div></div>'
                 % (_esc(str(player.get("name") or "玩家信息")), body))
    return await _render(html, width=420)


async def online_card(server: str = "", players: list = None) -> str:
    """在线玩家列表卡。"""
    players = players or []
    rows = "".join('<div class="row"><span class="v">%s</span></div>' % _esc(str(p))
                   for p in players) or \
        '<div class="row"><span class="v">（没有人在线）</span></div>'
    html = _page(
        '<div class="card"><div class="hd"><span class="title">%s</span>'
        '<span class="tag">%d 人在线</span></div>%s'
        '<div class="ft">Windmoon Panel</div></div>'
        % (_esc(str(server) or "在线玩家"), len(players), rows))
    return await _render(html, width=420)


# ======================================================================

def _esc(text: str) -> str:
    return (str(text or "")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
