"""
帮助图（`.帮助` 发的那张图）
==========================

HTML 模板在 `assets/help_image.html`，**渲染交给面板系统级的渲染服务**
（`core/render.py` 的 `RenderService`，走 playwright + 本机已有的 Chrome / Edge）。
和 mc_console 的图片模板、以及「面板设置 → 系统设置 → 图片渲染」里那个自检按钮，
用的是**同一个渲染器**。

这里原本自带两套渲染：一份 html2image 截图、一份 PIL 纯 Python 兜底。都删了。
渲染器属于面板全局设置，插件再各养一份「找浏览器 / 起进程 / 截图」的代码，
等于同一个东西有两个开关：在面板里关了、插件照样出图；插件这边出不来图，
也不知道该去哪儿配。现在只有一条路，配置也就只有一处。

代价说清楚：渲染服务不可用（没装 playwright / 没找到浏览器）时，这里就出不了图，
`.帮助` 退回纯文字帮助 —— 这条回退在 `features/handlers.py` 与 `main.py` 里本来就有，
不是新加的。面板缺什么包，系统设置页的「图片渲染」卡会直接写出来。

## 生成时机

**启动时渲染一次**，PNG 缓存在内存里，之后每次 `.帮助` 直接用
（`get_help_image_b64()` 读缓存）。出图要起一次无头浏览器，群里每求一次图就现渲
一次太贵；而帮助内容在面板重启之前不会变 —— 改了指令或渲染设置，重启面板生效。
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import base64
from collections import OrderedDict

_cached_png = None

_TEMPLATE_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "help_image.html")

# 视口宽度。模板里 `body` 左右各留 20px 内边距、容器固定 800px，加起来 840 ——
# 给窄了容器会被挤到换行变形。
_VIEWPORT_W = 840

# 出图像素倍率。2 倍在手机 / 高分屏上看才不发虚（与面板设置里的默认值一致）。
_SCALE = 2


# ============================================================
# 模板填充
# ============================================================

def _build_sections_html(registry):
    groups = OrderedDict()
    for entry in registry:
        groups.setdefault(entry.get("cat", "其他"), []).append(entry)

    icon_map = {
        "基础": "⚡", "漂流瓶": "🍶", "语录": "💬",
        "彩票": "🎰", "查询": "🔍", "管理员": "🛡️",
    }

    sections = []
    for cat, entries in groups.items():
        icon = icon_map.get(cat, "📌")
        rows = []
        for e in entries:
            tag_html = '<span class="cmd-tag">管理</span>' if e.get("admin") else ""
            rows.append(
                f'    <div class="cmd-item">'
                f'<span class="cmd-name">{e["cmd"]}</span>'
                f'<span class="cmd-desc">{e["desc"]}</span>'
                f'{tag_html}'
                f'</div>'
            )
        items_html = "\n".join(rows)
        sections.append(
            f'  <div class="section">\n'
            f'    <div class="section-title">{icon} {cat}</div>\n'
            f'    <div class="cmd-list">\n{items_html}\n    </div>\n'
            f'  </div>'
        )
    return "\n\n".join(sections)


# ============================================================
# 入口
# ============================================================

def init_help_image(registry, logger=None, core_api=None, force=False):
    """启动时调用一次：渲染帮助图并缓存到内存。

    `core_api` 是宿主的 CoreAPI（`init(api_obj, core_api_obj)` 的第二个参数），
    渲染服务挂在它上面。**返回是否成功**；失败不抛异常 —— 出不了图不该让插件起不来，
    记一条日志、返回 False 就够了，`.帮助` 会退回文字。

    已经缓存过就直接返回 True（`force=True` 可强制重渲）。
    """
    global _cached_png

    if _cached_png is not None and not force:
        return True

    if core_api is None:
        if logger:
            logger.warning("没拿到 core_api，无法调用面板渲染服务；.帮助 将退回文字帮助")
        return False

    try:
        with open(_TEMPLATE_PATH, "r", encoding="utf-8") as f:
            template = f.read()
    except OSError as e:
        if logger:
            logger.warning(f"帮助图模板读不到（{e}）；.帮助 将退回文字帮助")
        return False

    html = template.replace("{sections_html}", _build_sections_html(registry))

    try:
        # 同步渲染：init 跑在插件加载线程里（没有事件循环），可以直接等它。
        # 起一次浏览器大约一两秒，这是面板启动期间的一次性开销。
        _cached_png = core_api.render_html_sync(html, width=_VIEWPORT_W, scale=_SCALE)
    except Exception as e:
        _cached_png = None
        if logger:
            logger.warning(
                f"帮助图渲染失败（{e}）；.帮助 将退回文字帮助。"
                f"渲染器状态见「面板设置 → 系统设置 → 图片渲染」"
            )
        return False

    if logger:
        logger.info(f"帮助图已生成（面板渲染服务，{len(_cached_png)} bytes）")
    return True


def get_help_image_b64():
    """缓存的帮助图（base64）。没有就返回 None，调用方退回文字帮助。"""
    if _cached_png is None:
        return None
    return base64.b64encode(_cached_png).decode("utf-8")
