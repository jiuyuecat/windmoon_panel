# -*- coding: utf-8 -*-
"""
服务器数据各页共用的骨架屏
==========================

**为什么需要**：这些页的骨架（HTML）比数据先到几十到几百毫秒。页面的容器
（磁贴区、图表区、表格区）在骨架里本来就是空的，数据要等页面脚本跑起来再发
XHR 才有 —— 中间那一帧看着像「页面坏在半路」，而不是「正在加载」。

给每块先摆一个跟最终形态差不多大的占位，数据回来时被 JS 整块替换掉。
占位尺寸按各页最终布局给，替换前后页面高度不跳。

用法：

    from .skeleton import skel_brief, skel_tiles, skel_rows, \\
        skel_chart, skel_table, skel_block

    body = card("在线玩家峰值", "", body='<div id="mc-ov-players">' +
                skel_chart(190) + '</div>')
    # 公共样式由 core/static/css/windmoon.css 与 stats-kit.css 在外壳加载一次
    return '<div id="mc-root"><style>%s</style>...' % (_CSS, ...)
"""

# --------------------------------------------------------------------------
# 样式
# --------------------------------------------------------------------------

# SKELETON_CSS 已挪到 core/static/css/windmoon.css（全站公共，含 Jinja 模板页）


# --------------------------------------------------------------------------
# 占位生成
# --------------------------------------------------------------------------

def skel_brief(count: int, cols: int = 5) -> str:
    """顶部数字简报的占位（count 个磁贴，cols 列）。

    cols 只影响列数；窄屏断点在 CSS 里跟 .brief-grid--cN 一致。
    """
    cells = ('<div class="sk-brief-item"><div class="sk"></div>'
             '<div class="sk sk-lbl"></div></div>')
    cls = 'sk-brief-grid' + ((' sk-brief-grid--c%d' % cols) if cols else '')
    return '<div class="%s">%s</div>' % (cls, cells * count)


def skel_tiles(count: int, flat: bool = False) -> str:
    """小磁贴的占位（count 个），两列。

    以前第二个参数是列数（1 / 2 / 3），3.13.7 起两个调用点都不再传 ——
    「区间洞察」改成 2 列 × 3 行、「近 7 天」本来就是 2 列 —— 于是这个
    参数成了死参数，配套的 `.sk-tile-grid--1` / `--3` CSS 也没人用了，
    一并删掉。

    `flat=True` 不套 `.sk-tile-grid` 外壳，直接吐 count 个 `.sk-tile` ——
    给「容器自己就是栅格」的场合用（区间洞察卡的两个分段：容器带
    `grid ses-insight-grid`，磁贴必须是它的直接子元素才排得对）。
    """
    cells = ('<div class="sk-tile"><div class="sk"></div>'
             '<div class="sk sk-lbl"></div></div>')
    if flat:
        return cells * count
    return '<div class="sk-tile-grid">%s</div>' % (cells * count)


def skel_rows(count: int) -> str:
    """「标签 + 进度条 + 数字」的行占位。"""
    rows = []
    for _ in range(count):
        rows.append('<div class="sk-row">'
                    '<div class="sk sk-lbl"></div>'
                    '<div class="sk sk-bar"></div>'
                    '<div class="sk sk-num"></div>'
                    '</div>')
    return ''.join(rows)


def skel_chart(height: int, bars: int = 7) -> str:
    """柱状图的占位：几条高低不一的竖块。"""
    heights = [40, 70, 95, 55, 85, 30, 65]
    cells = []
    for i in range(bars):
        h = heights[i % len(heights)]
        cells.append('<div class="sk" style="height:%d%%"></div>' % h)
    return ('<div class="sk-chart" style="height:%dpx">%s</div>'
            % (height, ''.join(cells)))


def skel_lines(height: int, rows: int = 3) -> str:
    """折线图的占位：几条横着的影子（每个系列一条）。"""
    rows_html = ('<div class="sk sk-line" style="width:%d%%"></div>'
                 % (95 - i * 12) for i in range(rows))
    return ('<div style="display:flex;flex-direction:column;gap:18px;'
            'justify-content:center;height:%dpx;padding:8px 0">%s</div>'
            % (height, ''.join(rows_html)))


def skel_table(rows: int, cols: int) -> str:
    """表格占位：rows 行，每行 cols 个灰块。"""
    out = []
    for _ in range(rows):
        cells = ''.join('<div class="sk" style="flex:%s"></div>'
                        % ('1.4' if i == 0 else '1') for i in range(cols))
        out.append('<div class="sk-tr">%s</div>' % cells)
    return '<div class="sk-table">' + ''.join(out) + '</div>'


def skel_block(min_height: int = 120) -> str:
    """一整块的占位（地图、日历这种没有固定形状的）。"""
    return '<div class="sk sk-block" style="min-height:%dpx"></div>' % min_height
