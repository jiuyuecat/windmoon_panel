# -*- coding: utf-8 -*-
"""
「服务器数据」栏目共享图表库
============================

**实现已经搬去静态文件**，由外壳 `core/templates/base.html` 在 `windmoon.js` 之后
加载一次、浏览器缓存住（`?v=` 带版本号）：

- `core/static/js/stats-kit.js`  —— 全局 `SC` 对象（原来这里的 `STATS_JS`，约 40KB）
- `core/static/css/stats-kit.css` —— `.sc-*` 样式（原来这里的 `STATS_CSS`，约 6KB）

以前五个统计页（上线状况 / 玩家会话 / 地理位置 / 性能状态 / 插件概览）各自把这两段
内联进页面片段，每切一页就重下 45KB，`/page/*` 因此有 70~110KB。现在片段里只剩
页面自己的 HTML / JS。**以后改图表库请直接改那两个静态文件。**

页面不再需要 import 本模块。这里只保留 `STATS_JS` / `STATS_CSS` 两个名字（惰性读
静态文件），给老的 `from ..stats_kit import STATS_CSS, STATS_JS` 写法兜底。

JS 侧在全局定义一个 `SC` 对象，提供五种图：

    SC.line(box, {series:[{name, points:[{x,y}], color}], yMax, yTicks, xLabels, unit, height})
    SC.bars(box, {labels, values, color, colors, unit, height, yInt})
    SC.stacked(box, {labels, series:[{name, values, color}], height})
    SC.calMonth(box, {cells:[{ts, inMonth, value, selected, today}], weeks})
    SC.china(box, {values:{省份key: count}, height})

`box` 既可以是 DOM 元素也可以是元素 id。省份 key 表挂在 `SC.PROVINCE_KEY`
（拼音 → 必须和 `core/static/china.svg` 里的 path id 完全一致）。

设计要点（为什么这么写）：

1. **文字一律不进被拉伸的 SVG**。折线 / 柱状 / 堆叠这三个图的坐标轴必须填满
   容器，只能 `preserveAspectRatio="none"`，于是 SVG 里的 `<text>` 会被
   非等比拉伸成一团糊。所以这三个图的 SVG 只画线条和色块，坐标轴文字用绝对定位
   的 HTML `<span>` 铺在 `.sc-layer` 上 —— 字号永远是 11px，怎么拉都不变形。
   地图则反过来用 `meet`（几何不能变形），文字留在 SVG 里也是清晰的。
2. **颜色只用 CSS 变量**（`--primary / --ok / --warn / --danger / --muted /
   --surface-2 / --border-strong / --chart-*`）。全文件唯一写死的颜色是地图
   无数据时的底色 `#D4E6F8`，因为要和 `china.svg` 里 `<g fill="#D4E6F8">` 对上。
3. **空数据不抛错、不留白框**：没有点 / 全 0 / 空数组一律居中显示「暂无数据」。
   地图是例外 —— 地图本身就是内容，没数据时照常画中国底图，再叠一个「暂无数据」小胶囊。
4. **每个函数先清空 box 再画**：页面切服务器 / 切区间会反复调同一个 box。
"""

from pathlib import Path

#: core/static/（本文件在 core/mc/web/ 下，往上三层就是 core/）
_STATIC_DIR = Path(__file__).resolve().parents[2] / "static"


def _read_static(rel: str) -> str:
    """读一个静态文件的内容。读不到给空串 —— 这两个名字只剩兼容用途，
    不值得让一次读文件失败把整个面板启动搞挂。"""
    try:
        return (_STATIC_DIR / rel).read_text(encoding="utf-8")
    except OSError:
        return ""


def __getattr__(name: str):
    """兼容旧用法：`from ..stats_kit import STATS_CSS, STATS_JS`。

    惰性求值（PEP 562）：只有真有人来取这两个名字时才读文件。
    新代码不要再内联它们 —— 外壳已经把静态文件加载好了，页面里直接用全局 `SC`。
    """
    if name == "STATS_JS":
        return _read_static("js/stats-kit.js")
    if name == "STATS_CSS":
        return _read_static("css/stats-kit.css")
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
