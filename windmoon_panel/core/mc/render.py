"""
出图挂钩
========

`core/mc/commands.py` 的图片模式经 `render_or_empty(...)` 调这里的 `command_card(...)`；
没装 / 没配渲染器时返回空串，调用方降级成发文本。这样「没装渲染器」不会变成
「命令不能用」。

每个函数返回的是 **CQ 图片码里的那个 file 值**（`core/mc/commands.py` 会拼成
`[CQ:image,file=...]`），不是 PNG 字节 —— 面板把图写到磁盘再给路径，比塞
base64 省内存（大图 base64 会把消息撑爆，QQ 那边也有限制）。

## 两条出图路线

1. **模板包**（EasyBot 那些 Vue 应用）：`templates.render_template(...)`，
   走「托管 + 无头浏览器访问」的路子。这是「图片模板」页里配的那些，
   由**关键词**触发（玩家在群里发配过的词）。

2. **内置卡片**（这个文件拼的 HTML）：自定义命令的「图片模式」用它 ——
   把命令的文本回显转成一张简单卡片图。它只吃命令输出，跟模板包无关
   （EasyBot 迁来的模板是给关键词查询设计的，不认命令输出，别再把它
   混进这条链路 —— 试过一次，出的是查询图，命令结果根本没显示）。

两条路都依赖面板系统级的渲染服务（`core/render.py`），没配好就返回空串。
"""

import os
import re
import time
import uuid

from . import ctx
from . import fonts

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
    # 发生的，那时候 `ctx.data_dir()` 已经拿不到上下文了。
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
    # 图片渲染（无头浏览器）走独立 render 线程池，不占数据库/QQ 用的 io 池。
    png = await ctx.ablocking(service.render, html, width=width,
                              pool="render", **kwargs)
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
# 样式照 EasyBot 的命令图片卡量出来的：宽度随内容收缩（最长行决定，
# 上限 1600），高度随内容涨；顶部 60px 命令名条，左下角程序署名、右下角
# 生图时间。颜色/字号是拿示例图逐像素量的（#252526 头条 / #1e1e1e 底 /
# 正文 #d4d4d4 / 页脚 #606060）。字体族名引用 fonts.FONT_FAMILY（用户上传的
# 「命令字体」），没有就落到系统字体族。

_CARD_CSS = """
  * { box-sizing: border-box; }
  body { margin:0; font-family: '%s', system-ui, "Microsoft YaHei",
         "PingFang SC", "Noto Sans CJK SC", sans-serif; background:transparent; }
  .mccard { width:max-content; max-width:1600px; background:#1e1e1e; color:#d4d4d4;
            border-radius:6px; overflow:hidden; }
  .mchead { height:60px; line-height:60px; padding:0 24px; background:#252526;
            text-align:center; font-size:20px; color:#cccccc;
            white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
  .mcbody { padding:10px 10px 0; font-size:35px; line-height:50px;
            white-space:pre-wrap; word-break:break-all; overflow-wrap:anywhere; }
  .mcfoot { display:flex; justify-content:space-between; gap:24px;
            padding:28px 16px 6px 14px; font-size:16px; line-height:22px;
            color:#606060; white-space:nowrap; }
  .mcfoot span { overflow:hidden; text-overflow:ellipsis; }
""" % fonts.FONT_FAMILY


def _page(body_html: str, css: str = "") -> str:
    # 自定义字体要在 _CARD_CSS 之前：@font-face 先声明，body 的 font-family
    # 才能立刻用上。没有字体时 command_font_css() 返回空串，等于没这段。
    return ("""<!DOCTYPE html>
<html><head><meta charset="utf-8">
<style>%s%s%s</style></head>
<body>%s</body></html>""" % (fonts.command_font_css(), _CARD_CSS, css, body_html))


# ======================================================================
# 挂钩：命令回图（ImageMode）
# ======================================================================

async def command_card(cmd: dict = None, body: str = "", base: dict = None) -> str:
    """自定义命令的「图片模式」出图：命令文本回显 → EasyBot 风格卡片图。

    只吃命令输出，不走模板包 —— 模板包由关键词触发，是另一条链路；把命令
    结果塞给查询模板只会出一张跟命令无关的图。`body` 是命令已经跑出来的
    文本结果。宽度由最长一行决定（上限 1600），高度按正文行数自动涨；
    selector 截 `.mccard` 元素本身，所以出图尺寸就是卡片尺寸，不带视口留白。
    scale 固定 1 —— 面板默认倍率是 2，不锁住的话同一张卡会变成 2048 宽，
    跟示例对不上。
    """
    cmd = cmd or {}
    base = base or {}
    body = strip_colors(body).replace("\r\n", "\n").replace("\r", "\n")
    if not body.strip():
        body = "（没有输出）"

    title = str(cmd.get("CommandName") or "").strip() or "命令结果"
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    html = _page(
        '<div class="mccard">'
        '<div class="mchead">%s</div>'
        '<div class="mcbody">%s</div>'
        '<div class="mcfoot"><span>Created by Windmoon Panel</span>'
        '<span>%s</span></div></div>'
        % (_esc(title), _esc(body), _esc(stamp)))
    return await _render(html, width=1600, scale=1,
                         selector=".mccard", omit_background=True)


# ======================================================================

def _esc(text: str) -> str:
    return (str(text or "")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
