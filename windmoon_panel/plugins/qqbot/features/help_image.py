import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import base64
import re
from collections import OrderedDict

_cached_png = None

_TEMPLATE_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "help_image.html")

_EMOJI_RE = re.compile(
    "["
    "\U0001F600-\U0001F64F"
    "\U0001F300-\U0001F5FF"
    "\U0001F680-\U0001F6FF"
    "\U0001F1E0-\U0001F1FF"
    "\U00002702-\U000027B0"
    "\U0000FE00-\U0000FE0F"
    "\U0000200D"
    "\U000025C0-\U000025FF"
    "\U00002600-\U000026FF"
    "\U00002700-\U000027BF"
    "\U0000231A-\U0000231B"
    "\U000023E9-\U000023F3"
    "\U000023F8-\U000023FA"
    "\U0001FA70-\U0001FAFF"
    "\U0001F900-\U0001F9FF"
    "]+",
    flags=re.UNICODE,
)


def _strip_emoji(text):
    return _EMOJI_RE.sub("", text).strip()


# ============================================================
# HTML 渲染路径（优先）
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


def _find_browser():
    candidates = [
        # Linux
        "/usr/bin/google-chrome-stable",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium-browser",
        "/usr/bin/chromium",
        "/snap/bin/chromium",
        "/usr/lib/chromium/chromium",
        "/usr/lib/chromium-browser/chromium-browser",
        "/usr/lib/google-chrome/google-chrome",
        # Windows
        os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
        # macOS
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    ]
    for p in candidates:
        if os.path.exists(p):
            return p
    return None


def _render_html(html_str):
    from html2image import Html2Image
    import tempfile

    browser = _find_browser()
    if not browser:
        raise FileNotFoundError("未找到浏览器")

    hti = Html2Image(
        output_path=tempfile.gettempdir(),
        browser_executable=browser,
        custom_flags=[
            "--disable-gpu",
            "--no-sandbox",
            "--disable-software-rasterizer",
            "--disable-extensions",
            "--disable-dev-shm-usage",
            "--hide-scrollbars",
            "--force-device-scale-factor=2",
            "--lang=zh-CN",
        ],
    )
    paths = hti.screenshot(html_str=html_str, save_as="qqbot_help.png", size=(800, 600))
    if not paths:
        raise RuntimeError("浏览器截图失败")

    png_path = paths[0]
    if not os.path.isabs(png_path):
        png_path = os.path.join(hti.output_path, png_path)
    if not os.path.exists(png_path):
        raise FileNotFoundError(f"截图文件不存在: {png_path}")

    with open(png_path, "rb") as f:
        return f.read()


# ============================================================
# PIL 纯 Python 兜底（无浏览器时）
# ============================================================

def _find_font():
    candidates = [
        # Linux
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "/usr/share/fonts/wqy-microhei/wqy-microhei.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
        "/usr/share/fonts/truetype/arphic/uming.ttc",
        # Windows
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        # macOS
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
    ]
    for p in candidates:
        if os.path.exists(p):
            return p
    return None


def _render_pil(registry):
    from PIL import Image, ImageDraw, ImageFont

    font_path = _find_font()
    if not font_path:
        raise FileNotFoundError("未找到中文字体，无法 PIL 渲染")

    # ===== 目标画布尺寸，自动算 BASE =====
    TARGET_W = 2400
    TARGET_H = 1400
    COLS = 3
    # =====================================

    # 反算 BASE 使内容刚好填满画布
    groups = OrderedDict()
    for entry in registry:
        groups.setdefault(entry.get("cat", "其他"), []).append(entry)

    max_entries = max(len(v) for v in groups.values())
    num_rows = -(-len(groups) // COLS)  # ceil div

    # BASE 使总高度 ≈ TARGET_H:  PAD*2 + header + rows*card_h + footer ≈ TARGET_H
    # card_h ≈ BASE*1.5*2 + BASE*5*max_entries  粗估
    # 解方程得 BASE
    est_h_per_row = 1.5 * 2 + 5.0 * max_entries  # 倍率和
    est_footer = 1.6 * 2 + 4.5 + 4.2 + 1.5 + 3.5 + 1.8 + 1.5
    BASE = int((TARGET_H - est_footer * 1) / (1.6 * 2 + est_h_per_row * num_rows + 1.0 * (num_rows - 1)))
    BASE = max(BASE, 10)  # 下限

    font_title  = ImageFont.truetype(font_path, int(BASE * 3.3))
    font_section= ImageFont.truetype(font_path, int(BASE * 1.6))
    font_cmd    = ImageFont.truetype(font_path, int(BASE * 1.5))
    font_desc   = ImageFont.truetype(font_path, int(BASE * 1.3))
    font_tag    = ImageFont.truetype(font_path, BASE)
    font_sub    = ImageFont.truetype(font_path, int(BASE * 1.15))
    font_warn   = ImageFont.truetype(font_path, int(BASE * 1.15))

    W           = TARGET_W
    PAD         = int(BASE * 1.6)
    CARD_PAD    = int(BASE * 1.5)       # 卡片内边距
    CARD_GAP    = int(BASE * 1.0)       # 卡片间距
    ITEM_H      = int(BASE * 5.0)       # 行高
    RADIUS      = int(BASE * 0.6)
    CONTAINER_W = W - PAD * 2
    CARD_W      = (CONTAINER_W - CARD_GAP * (COLS - 1)) // COLS

    # 强调色
    ACCENT_COLORS = [
        (130, 100, 230),  # 紫
        (80, 160, 240),   # 蓝
        (60, 200, 160),   # 绿
        (240, 170, 60),   # 橙
        (230, 80, 100),   # 红
        (180, 130, 220),  # 淡紫
    ]

    groups = OrderedDict()
    for entry in registry:
        groups.setdefault(entry.get("cat", "其他"), []).append(entry)

    # ---- 计算每个卡片高度 ----
    card_info = []
    for i, (cat, entries) in enumerate(groups.items()):
        h = CARD_PAD
        h += int(BASE * 3.5)            # 标题
        h += int(BASE * 0.5)            # 标题下间距
        h += ITEM_H * len(entries)       # 条目
        h += CARD_PAD                    # 底部内边距
        card_info.append((cat, entries, h, i))

    # ---- 行排布（先填满一行再换行） ----
    rows = []  # [(cards_in_row, row_height)]
    idx = 0
    while idx < len(card_info):
        row_cards = card_info[idx:idx + COLS]
        row_h = max(c[2] for c in row_cards)
        rows.append((row_cards, row_h))
        idx += COLS

    # ---- 计算总高度 ----
    header_h = PAD + int(BASE * 4.5) + int(BASE * 4.2) + int(BASE * 1.5)
    grid_h = sum(h for _, h in rows) + CARD_GAP * (len(rows) - 1)
    footer_h = int(BASE * 3.5) + int(BASE * 1.8) + int(BASE * 1.5) + PAD
    total_h = header_h + grid_h + footer_h

    # ---- 绘制 ----
    img = Image.new("RGB", (W, total_h), (15, 12, 41))
    draw = ImageDraw.Draw(img)

    for row_i in range(total_h):
        ratio = row_i / max(total_h - 1, 1)
        draw.line([(0, row_i), (W, row_i)], fill=(
            int(15 + 33 * ratio), int(12 + 31 * ratio), int(41 + 21 * ratio)))

    cx = W // 2
    cur_y = PAD

    # ---- Header ----
    title = "指令帮助"
    bb = draw.textbbox((0, 0), title, font=font_title)
    draw.text((cx - (bb[2]-bb[0])//2, cur_y), title, fill=(255,255,255), font=font_title)
    cur_y += int(BASE * 4.5)

    sub = "发送 .帮助 查看此列表"
    sb = draw.textbbox((0, 0), sub, font=font_sub)
    draw.text((cx - (sb[2]-sb[0])//2, cur_y), sub, fill=(180,180,200), font=font_sub)
    cur_y += int(BASE * 4.2)

    draw.line([(PAD, cur_y), (W-PAD, cur_y)], fill=(100,90,140), width=max(int(BASE*0.08),2))
    cur_y += int(BASE * 1.5)

    # ---- 网格卡片 ----
    grid_left = PAD

    for row_cards, row_h in rows:
        card_x = grid_left
        for cat, entries, card_h, cat_idx in row_cards:
            accent = ACCENT_COLORS[cat_idx % len(ACCENT_COLORS)]

            # 卡片背景
            _draw_rounded_rect(draw, card_x, cur_y, card_x + CARD_W, cur_y + row_h,
                               RADIUS, fill=(25, 22, 50), outline=(55, 50, 85))

            # 顶部强调线
            _draw_rounded_rect(draw, card_x, cur_y, card_x + CARD_W, cur_y + int(BASE * 0.35),
                               RADIUS, fill=accent)

            # 分类标题
            cy = cur_y + CARD_PAD
            draw.text((card_x + CARD_PAD, cy), cat, fill=accent, font=font_section)
            cy += int(BASE * 3.5) + int(BASE * 0.5)

            # 指令条目
            cmd_x = card_x + CARD_PAD

            for e in entries:
                cmd_text = e["cmd"]
                draw.text((cmd_x, cy + int(BASE * 1.5)), cmd_text,
                          fill=(167, 139, 250), font=font_cmd)
                # 描述紧跟指令名后面
                cbb = draw.textbbox((0, 0), cmd_text, font=font_cmd)
                desc_x = cmd_x + (cbb[2] - cbb[0]) + int(BASE * 1.2)
                draw.text((desc_x, cy + int(BASE * 1.6)), e["desc"],
                          fill=(190, 185, 215), font=font_desc)

                if e.get("admin"):
                    tag_text = "管理"
                    tbb = draw.textbbox((0, 0), tag_text, font=font_tag)
                    tag_w = (tbb[2] - tbb[0]) + int(BASE * 1.3)
                    tag_x = card_x + CARD_W - tag_w - CARD_PAD
                    ty1 = cy + int(BASE * 1.7)
                    ty2 = ty1 + int(BASE * 1.9)
                    _draw_rounded_rect(draw, tag_x, ty1, tag_x + tag_w, ty2,
                                       int(BASE * 0.4), fill=(60, 30, 10), outline=(200, 90, 20))
                    draw.text((tag_x + int(BASE * 0.6), ty1 + int(BASE * 0.1)),
                              tag_text, fill=(249, 135, 50), font=font_tag)

                cy += ITEM_H

            card_x += CARD_W + CARD_GAP

        cur_y += row_h + CARD_GAP

    # ---- Footer ----
    cur_y += int(BASE * 3.5)
    warn = "违禁词处罚：第1次警告 > 第2次禁言1分钟 > 之后每次+5分钟"
    wb = draw.textbbox((0, 0), warn, font=font_warn)
    draw.text((cx - (wb[2]-wb[0])//2, cur_y), warn, fill=(248,113,113), font=font_warn)
    cur_y += int(BASE * 1.8)

    note = "处罚计数每1小时自动重置"
    nb = draw.textbbox((0, 0), note, font=font_sub)
    draw.text((cx - (nb[2]-nb[0])//2, cur_y), note, fill=(140,135,160), font=font_sub)

    import io
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _draw_rounded_rect(draw, x1, y1, x2, y2, radius, fill=None, outline=None):
    r = min(radius, (x2 - x1) // 2, (y2 - y1) // 2)
    if fill:
        draw.rectangle([x1 + r, y1, x2 - r, y2], fill=fill)
        draw.rectangle([x1, y1 + r, x2, y2 - r], fill=fill)
        draw.pieslice([x1, y1, x1 + 2 * r, y1 + 2 * r], 180, 270, fill=fill)
        draw.pieslice([x2 - 2 * r, y1, x2, y1 + 2 * r], 270, 360, fill=fill)
        draw.pieslice([x1, y2 - 2 * r, x1 + 2 * r, y2], 90, 180, fill=fill)
        draw.pieslice([x2 - 2 * r, y2 - 2 * r, x2, y2], 0, 90, fill=fill)
    if outline:
        draw.arc([x1, y1, x1 + 2 * r, y1 + 2 * r], 180, 270, fill=outline, width=2)
        draw.arc([x2 - 2 * r, y1, x2, y1 + 2 * r], 270, 360, fill=outline, width=2)
        draw.arc([x1, y2 - 2 * r, x1 + 2 * r, y2], 90, 180, fill=outline, width=2)
        draw.arc([x2 - 2 * r, y2 - 2 * r, x2, y2], 0, 90, fill=outline, width=2)
        draw.line([x1 + r, y1, x2 - r, y1], fill=outline, width=2)
        draw.line([x1 + r, y2, x2 - r, y2], fill=outline, width=2)
        draw.line([x1, y1 + r, x1, y2 - r], fill=outline, width=2)
        draw.line([x2, y1 + r, x2, y2 - r], fill=outline, width=2)


# ============================================================
# 入口
# ============================================================

def init_help_image(registry, logger=None):
    """启动时调用：HTML 浏览器渲染优先，失败则 PIL 兜底"""
    global _cached_png

    # 尝试 1: HTML + 浏览器截图
    try:
        with open(_TEMPLATE_PATH, "r", encoding="utf-8") as f:
            template = f.read()
        sections_html = _build_sections_html(registry)
        html = template.replace("{sections_html}", sections_html)
        _cached_png = _render_html(html)
        if logger:
            logger.info(f"帮助图片已缓存 [HTML] ({len(_cached_png)} bytes)")
        return True
    except Exception as e:
        if logger:
            logger.info(f"HTML 渲染不可用 ({e})，尝试 PIL 兜底...")

    # 尝试 2: PIL 纯 Python 渲染
    try:
        _cached_png = _render_pil(registry)
        if logger:
            logger.info(f"帮助图片已缓存 [PIL] ({len(_cached_png)} bytes)")
        return True
    except Exception as e:
        if logger:
            logger.warning(f"PIL 渲染也失败: {e}，将回退文字帮助")
        _cached_png = None
        return False


def get_help_image_b64():
    if _cached_png is None:
        return None
    return base64.b64encode(_cached_png).decode("utf-8")
