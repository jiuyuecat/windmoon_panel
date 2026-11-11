# -*- coding: utf-8 -*-
"""
「服务器数据」栏目共享图表库
============================

和 `kit.py` 一样，这里只导出裸的 CSS / JS 字符串（**不含** `<style>` / `<script>`
标签），由页面自己塞进去：

    from ..stats_kit import STATS_CSS, STATS_JS
    return '<div id="mc-root"><style>%s</style>%s<script>%s</script></div>' % (
        STATS_CSS, body, STATS_JS)

JS 侧在全局（或页面 IIFE 内）定义一个 `SC` 对象，提供七种图：

    SC.line(box, {series:[{name, points:[{x,y}], color}], yMax, yTicks, xLabels, unit, height})
    SC.bars(box, {labels, values, color, colors, unit, height, yInt, showValues})
    SC.stacked(box, {labels, series:[{name, values, color}], height})
    SC.pie(box, {items:[{label, value, color}], height})
    SC.calendar(box, {days:[{ts, value}], weeks, height})
    SC.punch(box, {cells:[{weekday, hour, count}], height})
    SC.china(box, {values:{省份key: count}, height})

设计要点（为什么这么写）：

1. **文字一律不进被拉伸的 SVG**。折线 / 柱状 / 堆叠这三个图的坐标轴必须填满
   容器，只能 `preserveAspectRatio="none"`，于是 SVG 里的 `<text>` 会被
   非等比拉伸成一团糊。所以这三个图的 SVG 只画线条和色块，坐标轴文字用绝对定位
   的 HTML `<span>` 铺在 `.sc-layer` 上 —— 字号永远是 11px，怎么拉都不变形。
   饼图 / 日历 / 打卡 / 地图则反过来用 `meet`（几何不能变形），文字留在 SVG 里
   也是清晰的。
2. **颜色只用 CSS 变量**（`--primary / --ok / --warn / --danger / --muted /
   --surface-2 / --border-strong / --chart-*`）。全文件唯一写死的颜色是地图
   无数据时的底色 `#D4E6F8`，因为要和 `china.svg` 里 `<g fill="#D4E6F8">` 对上。
   注：契约里提到的 `--text-2` 在 `core/static/css/windmoon.css` 里并不存在，
   所以这里用 `--sc-text2: var(--text-2, var(--muted))` 兜一层，将来主题真加了
   `--text-2` 也能自动跟上。
3. **空数据不抛错、不留白框**：没有点 / 全 0 / 空数组一律居中显示「暂无数据」。
   地图是例外 —— 地图本身就是内容，没数据时照常画中国底图，再叠一个「暂无数据」小胶囊。
4. **每个函数先清空 box 再画**：页面切服务器 / 切区间会反复调同一个 box。
"""

import json

# --------------------------------------------------------------------------
# 中文省份名 → china.svg 的 `<path id>`
# --------------------------------------------------------------------------
# 34 个省级行政区，key 是拼音（北京 beijing、浙江 zhejiang……），必须和
# `core/static/china.svg` 里的 path id 完全一致。全称和常用简称都收：
# ip2region 两种写法都会出现（「广西」和「广西壮族自治区」）。
PROVINCE_KEY = {
    "北京市": "beijing", "北京": "beijing",
    "天津市": "tianjin", "天津": "tianjin",
    "河北省": "hebei", "河北": "hebei",
    "山西省": "shanxi", "山西": "shanxi",
    "内蒙古自治区": "neimenggu", "内蒙古": "neimenggu",
    "辽宁省": "liaoning", "辽宁": "liaoning",
    "吉林省": "jilin", "吉林": "jilin",
    "黑龙江省": "heilongjiang", "黑龙江": "heilongjiang",
    "上海市": "shanghai", "上海": "shanghai",
    "江苏省": "jiangsu", "江苏": "jiangsu",
    "浙江省": "zhejiang", "浙江": "zhejiang",
    "安徽省": "anhui", "安徽": "anhui",
    "福建省": "fujian", "福建": "fujian",
    "江西省": "jiangxi", "江西": "jiangxi",
    "山东省": "shandong", "山东": "shandong",
    "河南省": "henan", "河南": "henan",
    "湖北省": "hubei", "湖北": "hubei",
    "湖南省": "hunan", "湖南": "hunan",
    "广东省": "guangdong", "广东": "guangdong",
    "广西壮族自治区": "guangxi", "广西": "guangxi",
    "海南省": "hainan", "海南": "hainan",
    "重庆市": "chongqing", "重庆": "chongqing",
    "四川省": "sichuan", "四川": "sichuan",
    "贵州省": "guizhou", "贵州": "guizhou",
    "云南省": "yunnan", "云南": "yunnan",
    "西藏自治区": "xizang", "西藏": "xizang",
    "陕西省": "shaanxi", "陕西": "shaanxi",
    "甘肃省": "gansu", "甘肃": "gansu",
    "青海省": "qinghai", "青海": "qinghai",
    "宁夏回族自治区": "ningxia", "宁夏": "ningxia",
    "新疆维吾尔自治区": "xinjiang", "新疆": "xinjiang",
    "台湾省": "taiwan", "台湾": "taiwan",
    "香港特别行政区": "xianggang", "香港": "xianggang",
    "澳门特别行政区": "aomen", "澳门": "aomen",
}


# --------------------------------------------------------------------------
# CSS
# --------------------------------------------------------------------------

STATS_CSS = r"""
/* ==================== 服务器数据：共享图表库 SC ====================
   全部挂在 .sc- 前缀下，不碰面板既有的类名。颜色一律走 CSS 变量。 */
.sc-wrap { --sc-text2: var(--text-2, var(--muted)); position: relative; width: 100%;
           font-size: 12px; color: var(--text); }
.sc-wrap * { box-sizing: border-box; }
.sc-plot { position: relative; width: 100%; }
/* 撑满模式：plot 不写死高度，跟着父容器（flex:1）走。
   用于「卡片高度由同一行另一列决定」的场合 —— 图写死高度就会在卡片下方
   留一大片空白（在线趋势那张卡就是这样）。

   min-height 是兜底：窄屏（620px 断点）两列变一列时，卡片高度改由内容决定，
   `height:100%` 就没有参照了，不给下限图会塌成 0 高度（整张图看不见）。 */
.sc-plot--fill { height: 100%; min-height: 150px; }
/* 外壳（.chart-box--fill）撑满时，wrap 也要跟着撑满，否则 plot 的 100% 没有参照。
   min-height 兜底：窄屏两列变一列时卡片高度改由内容决定，100% 没有参照，
   图会塌成 0 高度（整张图看不见）—— 给个下限保证它还在。

   wrap 用纵向 flex：图例占了 wrap 的顶部，plot 只能占剩下的那截。
   plot 的 flex-basis 给 0：否则它那个 height:100% 会跟图例抢高度，把图例挤出去。 */
.chart-box--fill { display: flex; flex-direction: column; }
.chart-box--fill > div:last-child { flex: 1; min-height: 0; }
.chart-box--fill .sc-wrap { height: 100%; min-height: 150px;
                             display: flex; flex-direction: column; }
.chart-box--fill .sc-wrap > .sc-plot { flex: 1 1 0; min-height: 150px; }
/* SVG 本体：坐标轴图让它填满 plot（外面的 HTML 文字层负责挡拉伸）；
   地图 / 饼图 / 网格用 meet，几何不许变形 */
.sc-svg { display: block; }
/* 中国地图：省界给一条极细的边（non-scaling，缩放后粗细不变）。
   没有它，两个都没数据的省之间只剩抗锯齿的白缝，看着像一张纸被切开了。 */
.sc-svg.sc-china path { stroke: var(--border-strong); stroke-width: .7px;
                        stroke-opacity: .55; vector-effect: non-scaling-stroke;
                        stroke-linejoin: round; }
/* 地图上的省被鼠标指着时染淡绿。
   CSS 规则的优先级高于 SVG 的 presentation attribute（fill/fill-opacity），
   所以加这个 class 就盖住原来的色阶颜色，去掉 class 就自动还原 ——
   不用在 JS 里记着每个省原来的颜色。 */
.sc-svg.sc-china path.is-hover { fill: var(--ok); fill-opacity: .55; }

/* 绝对定位的 HTML 文字层：字号是 px，不会被 preserveAspectRatio 拉伸 */
.sc-layer { position: absolute; inset: 0; pointer-events: none; }
.sc-xlab, .sc-ylab { position: absolute; font-size: 11px; line-height: 1;
                     color: var(--sc-text2); white-space: nowrap; pointer-events: none; }
.sc-ylab { text-align: right; transform: translateY(50%); }
/* x 轴标签比 y 轴再淡一档：它是「参考」，不该跟数据抢视线 */
.sc-xlab { transform: translateX(-50%); color: var(--sc-text2); opacity: .82; }

/* 柱顶数值标签：字号 px，不会被 SVG 拉伸 */
.sc-vlab { position: absolute; font-size: 11px; line-height: 1; font-weight: 600;
            color: var(--text); white-space: nowrap; pointer-events: none;
            transform: translate(-50%, -100%); }

/* 图例 */
.sc-legend { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 16px;
             margin-bottom: 8px; font-size: 12px; color: var(--sc-text2); }
.sc-legend > span { display: inline-flex; align-items: center; white-space: nowrap; }
.sc-legend i { width: 10px; height: 10px; border-radius: 3px; margin-right: 6px; flex: none; }
.sc-legend--col { flex-direction: column; align-items: flex-start; gap: 7px;
                  margin: 0; min-width: 0; }
.sc-legend--col > span { white-space: normal; }
.sc-legend .sc-legend-val { color: var(--text); margin-left: 6px; }

/* 空态 */
.sc-empty { display: flex; align-items: center; justify-content: center; width: 100%;
            color: var(--muted); font-size: 12.5px; }
/* 撑满模式（跟图一样，父容器多高就多高） */
.sc-empty--fill { height: 100%; }
/* 叠在图上的小胶囊（地图没数据时用） */
.sc-ovl { position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%);
          padding: 4px 12px; border-radius: var(--r-sm, 8px); background: var(--surface-solid);
          border: 1px solid var(--border-strong); color: var(--muted); font-size: 12.5px;
          pointer-events: none; }

/* tooltip：position:fixed 的单例 div */
.sc-tip { position: fixed; left: 0; top: 0; z-index: 99999; display: none;
          padding: 5px 9px; border-radius: var(--r-sm, 8px); background: var(--surface-solid);
          border: 1px solid var(--border-strong); color: var(--text); font-size: 12px;
          line-height: 1.55; white-space: nowrap; box-shadow: var(--sh);
          pointer-events: none; }
.sc-tip .sc-tip-h { font-weight: 600; }
.sc-tip .sc-tip-r { display: flex; align-items: center; gap: 6px; }
.sc-tip .sc-tip-r i { width: 8px; height: 8px; border-radius: 2px; flex: none; }
.sc-tip .sc-tip-r b { font-weight: 600; margin-left: auto; padding-left: 12px; }

/* 折线 / 柱状 / 堆叠：网格线、坐标轴、悬浮热区
   网格线是「几乎看不见的实线」（不要虚线，虚线在深色主题下会抢视线）；
   0.35 的透明度够定位刻度又不会把图切成几块。折线图不画最底下那根 0 线
   （面积渐变正好淡出到那里，压一根线显脏），基线只留给柱状 / 堆叠。 */
.sc-svg .sc-gl { stroke: var(--border-strong); stroke-width: 1; stroke-opacity: .35;
                 pointer-events: none; }
.sc-svg .sc-axis { stroke: var(--border-strong); stroke-width: 1; pointer-events: none; }
.sc-svg .sc-hit { fill: transparent; }
.sc-svg .sc-bar { transition: fill-opacity .12s ease; }
.sc-svg .sc-bar:hover { fill-opacity: .78; }
/* 单点系列的圆点：它在 HTML 文字层里（不在 svg 内），所以不能写成
   `.sc-svg .sc-dot` —— 那样选择器根本不匹配，left/bottom 也不会生效。 */
.sc-dot { position: absolute; width: 7px; height: 7px; border-radius: 50%;
          transform: translate(-50%, 50%); }

/* 饼图：左边圆环，右边竖向图例 */
.sc-pie { display: flex; align-items: center; gap: 18px; flex-wrap: wrap; }
.sc-pie-svg { flex: none; }
.sc-pie .sc-legend { flex: 1 1 180px; margin: 0; }

/* 月历（会话页）：7 列格子，格子里写日期，可点 */
.sc-mcal { width: 100%; border-collapse: separate; border-spacing: 3px; table-layout: fixed; }
.sc-mcal th { font-size: 11px; font-weight: 500; color: var(--sc-text2);
              padding: 2px 0 5px; text-align: center; }
.sc-mcal th.sc-mcal-sun { color: var(--ok); }
.sc-mcal td { padding: 0; vertical-align: top; }
.sc-mcal-cell { display: flex; align-items: center; justify-content: center;
                min-height: 38px; border-radius: 6px; cursor: pointer;
                font-size: 11.5px; color: var(--text);
                border: 1px solid var(--border-strong); background: transparent;
                transition: border-color .12s ease, background .12s ease; }
.sc-mcal-cell:hover { border-color: var(--primary); }
.sc-mcal-cell.is-out { color: var(--muted); opacity: .45; }
.sc-mcal-cell.is-today { border-color: var(--primary); border-width: 1.5px; }
.sc-mcal-cell.is-on { border-color: var(--primary); border-width: 2px;
                      box-shadow: 0 0 0 2px var(--primary) inset; }

/* 日历贡献图（在线活动页）：行 = 周，列 = 星期，7 列铺满容器宽度。
   和会话页的月历（SC.calMonth）一样走 HTML table —— 表格天然横向铺满，
   格子是正方形，格子里写日期数字也清晰；SVG 那种「列 = 周」的贡献图在
   数据只有几天时会缩成左边一条窄带，右边全是空白。 */
.sc-dcal { width: 100%; border-collapse: separate; border-spacing: 3px; table-layout: fixed; }
.sc-dcal th { font-size: 11px; font-weight: 500; color: var(--sc-text2);
              padding: 2px 0 4px; text-align: center; }
.sc-dcal th.sc-dcal-sun { color: var(--ok); }
.sc-dcal td { padding: 0; vertical-align: top; }
/* 月份标签行：跨月时插一行占位 */
.sc-dcal-month td { padding: 6px 0 2px; font-size: 11px; font-weight: 600;
                     color: var(--sc-text2); }
/* 格子用 aspect-ratio 保持正方形：宽度由 table 均分，高度跟着宽度走。
   没有 aspect-ratio 时格子是扁的（宽 175 高 46），一排长条不像日历。
   格子边长上限由 JS 算（表格最大宽度 = 7 × 边长），所以这里不再限高。 */
.sc-dcal-cell { position: relative; display: flex; flex-direction: column;
                align-items: center; justify-content: center;
                aspect-ratio: 1 / 1; min-height: 42px;
                border-radius: 6px;
                font-size: 12px; color: var(--text);
                border: 1px solid var(--border-strong); background: transparent;
                transition: border-color .12s ease; }
.sc-dcal-cell:hover { border-color: var(--primary); }
.sc-dcal-cell.is-out { color: var(--muted); opacity: .4; }
.sc-dcal-cell.is-today { border-color: var(--primary); border-width: 1.5px; }
/* 人数标在格子右下角，日期数字在正中 —— 别叠在一起。
   格子底色是深浅不一的绿色，角标用固定颜色在最深的格子上会看不清，
   所以给格子加 data-deep 标记，深色格子里角标换成白字。 */
.sc-dcal-num { position: absolute; right: 4px; bottom: 2px; font-size: 10px;
               font-weight: 600; color: var(--text-2, var(--muted)); }
.sc-dcal-cell[data-deep="1"] .sc-dcal-num { color: #fff; }
.sc-dcal-cell[data-deep="1"] { color: #fff; }
.sc-dcal-cell.is-on { border-color: var(--primary); border-width: 2px;
                      box-shadow: 0 0 0 2px var(--primary) inset; }

/* 日历 / 打卡网格 */
.sc-grid-svg { display: block; width: 100%; }
.sc-cell { stroke: var(--border-strong); stroke-width: .5; }
.sc-cell:hover { stroke: var(--primary); stroke-width: 1; }
.sc-grid-text { font-size: 9px; fill: var(--sc-text2); }
.sc-legend-cells { display: flex; align-items: center; gap: 4px; margin-top: 6px;
                   font-size: 11px; color: var(--sc-text2); }
.sc-legend-cells i { width: 11px; height: 11px; border-radius: 2px; display: inline-block;
                     border: 1px solid var(--border-strong); }
"""


# --------------------------------------------------------------------------
# JS
# --------------------------------------------------------------------------

_STATS_JS_TMPL = r"""
/* ==================== SC：「服务器数据」共享图表库 ====================
   纯 SVG、零依赖。七种图 + 地图 + 分档配色。
   所有绘制函数都会先清空 box 再画，可以反复调用（切服务器 / 切区间）。 */
var SC = (function () {
  'use strict';

  var NS = 'http://www.w3.org/2000/svg';
  /* 折线 / 柱状 / 堆叠的边距：左边留给 y 轴刻度，下边留给 x 轴刻度 */
  var PAD = { l: 46, r: 12, t: 10, b: 20 };

  var SC = {};

  /* ---------------- 0. 常量 ---------------- */

  /* 地图里「没有数据」的省份底色。全文件唯一写死的颜色：必须和 china.svg
     里 <g fill="#D4E6F8"> 对上，不然没数据的省份和有数据但最浅的一档会分不清。 */
  SC.BASE = '#D4E6F8';

  /* 多序列回退色（全是面板 style.css 里已定义的变量，顺序即优先级） */
  SC.COLORS = ['var(--primary)', 'var(--ok)', 'var(--warn)', 'var(--danger)',
               'var(--chart-net)', 'var(--chart-cpu)', 'var(--chart-mem)', 'var(--muted)'];

  /* 5 档色阶的透明度（给日历 / 打卡 / 不支持 color-mix 的地图用） */
  SC.LEVEL_ALPHA = [0, 0.18, 0.4, 0.62, 0.82, 1];

  /* 地图深浅：能 color-mix 就直接混出渐变色，否则退回「单色 + fill-opacity」 */
  var MIX = (function () {
    try {
      return !!(window.CSS && CSS.supports &&
                CSS.supports('color', 'color-mix(in srgb, red 50%, blue)'));
    } catch (e) { return false; }
  })();
  var MIX_PCT = [0, 16, 36, 58, 80, 100];

  /* ---------------- 1. 小工具 ---------------- */

  /* box 既可以是 DOM 元素，也可以是元素 id */
  SC.pick = function (box) {
    if (!box) return null;
    if (typeof box === 'string') return document.getElementById(box);
    return box.nodeType === 1 ? box : null;
  };
  SC.el = function (tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  };
  SC.svgEl = function (tag) { return document.createElementNS(NS, tag); };
  SC.attr = function (el, map) {
    for (var k in map) { if (map[k] != null) el.setAttribute(k, String(map[k])); }
    return el;
  };
  SC.clear = function (box) { if (box) box.innerHTML = ''; };

  /* 数值显示：整数不给小数点，小数最多两位 */
  SC.num = function (v) {
    var n = Number(v);
    if (!isFinite(n)) return '\u2013';
    var a = Math.abs(n);
    if (a >= 1000) return String(Math.round(n));
    if (a >= 10) return String(Math.round(n * 10) / 10);
    return String(Math.round(n * 100) / 100);
  };
  /* 带单位：拉丁单位前面加空格，「人 / 次」这类中文单位直接接 */
  SC.fmt = function (v, unit) {
    var s = SC.num(v);
    if (!unit) return s;
    return s + (/^[A-Za-z(%]/.test(unit) ? ' ' : '') + unit;
  };

  SC.maxOf = function (arr) {
    var m = -Infinity;
    for (var i = 0; i < arr.length; i++) { if (arr[i] > m) m = arr[i]; }
    return m === -Infinity ? 0 : m;
  };
  SC.sum = function (arr) {
    var s = 0;
    for (var i = 0; i < arr.length; i++) { s += Number(arr[i]) || 0; }
    return s;
  };

  /* 只许整数的 y 轴（人数、次数这类量）：步长从 1/2/5/10… 里挑，
     不会出现「0.5 人」这种刻度。整数轴的最小段数是 3 段，值太小时抬上界。 */
  var INT_STEPS = [1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500,
                   1000, 2000, 2500, 5000, 10000, 20000, 50000, 100000];
  SC.intAxis = function (maxValue) {
    var v = Number(maxValue);
    if (!(v > 0)) v = 1;
    var step = INT_STEPS[INT_STEPS.length - 1], top = 0, i, k;
    for (i = 0; i < INT_STEPS.length; i++) {
      if (v / INT_STEPS[i] <= 6) { step = INT_STEPS[i]; break; }
    }
    top = Math.ceil(v / step - 1e-9) * step;
    if (top / step < 3) top = step * 3;
    var ticks = [];
    for (k = 0; k * step <= top + step * 1e-6; k++) ticks.push(k * step);
    return { top: top, ticks: ticks };
  };

  /* y 轴上界取整：1 / 2 / 2.5 / 5 / 10 × 10^n（照 dashboard.html 的 niceMax） */
  SC.niceMax = function (v) {
    if (!(v > 0)) return 1;
    var exp = Math.pow(10, Math.floor(Math.log10(v)));
    var n = v / exp;
    return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * exp;
  };

  /* 坐标轴：最大值 → { top, ticks }。刻度取整（步长 1/2/2.5/5/10 × 10^n），
     避免出现 6.67 / 13.3 / 33.3 这种读不出来的刻度。target 是想要的档数，
     实际落在 3~7 档之间。 */
  SC.axis = function (maxValue, target) {
    var v = Number(maxValue);
    if (!(v > 0)) v = 1;
    target = Math.max(4, Math.min(7, Number(target) || 5));
    var raw = v / (target - 1);
    var exp = Math.pow(10, Math.floor(Math.log10(raw)));
    var n = raw / exp;
    var step = (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * exp;
    var top = Math.ceil(v / step - 1e-9) * step;
    if (top / step < 3) { step /= 2; top = Math.ceil(v / step - 1e-9) * step; }
    if (top / step > 7) { step *= 2; top = Math.ceil(v / step - 1e-9) * step; }
    var ticks = [];
    for (var i = 0; i * step <= top + step * 1e-6; i++) ticks.push(i * step);
    return { top: top, ticks: ticks };
  };

  /* x 值显示：unix 秒 → 跨度小给 HH:mm，跨度大给 M-D；其它原样 */
  SC.xText = function (v, span) {
    if (typeof v === 'number' && v > 1e9) {
      var d = new Date(v * 1000);
      var p = function (n) { return (n < 10 ? '0' : '') + n; };
      if (span != null && span <= 172800) return p(d.getHours()) + ':' + p(d.getMinutes());
      return (d.getMonth() + 1) + '-' + p(d.getDate());
    }
    return v == null ? '' : String(v);
  };

  /* 稀疏取样：最多 max 个下标，首尾一定在内（避免刻度挤成一团） */
  SC.pickIdx = function (n, max) {
    var out = [], i;
    if (n <= max) { for (i = 0; i < n; i++) out.push(i); return out; }
    for (i = 0; i < max; i++) out.push(Math.round(i * (n - 1) / (max - 1)));
    return out.filter(function (v, k, a) { return k === 0 || v !== a[k - 1]; });
  };

  /* 抽稀 x 轴标签：按下标取样，再**按文字去重**。

     为什么必须按文字去重：时间序列的点常常比标签密得多 —— 「7 天」区间是
     每小时一个点（168 个），而标签是按天生成的（11-04、11-05…）。按下标
     抽出的 8 个点里好几个落在同一天，画出来就是一串「11-04 11-04 11-05」。
     这里把跟前面画过的文字相同的点丢掉，宁可少画几个也不要重复。 */
  SC.pickLabelIdx = function (n, max, texts) {
    var idxs = SC.pickIdx(n, max);
    if (!texts) return idxs;
    var seen = {}, out = [];
    for (var i = 0; i < idxs.length; i++) {
      var t = texts[idxs[i]];
      if (t == null || t === '') continue;
      var key = String(t);
      if (seen[key]) continue;
      seen[key] = true;
      out.push(idxs[i]);
    }
    return out;
  };

  /* x 轴标签最多画几个：按容器宽度算，每个标签至少留 ~62px。
     窄屏（两列变一列 / 弹窗里）不再把 8 个日期叠在一起。 */
  SC.labelCount = function (plot, cap) {
    var w = plot && plot.clientWidth ? plot.clientWidth : 0;
    if (!w) return cap || 8;                       /* 还没布局（隐藏 tab）就别乱猜 */
    var n = Math.floor(w / 62);
    return Math.max(2, Math.min(cap || 8, n));
  };

  /* 分档：0 = 无数据 / 无效值，1..5 由小到大 */
  SC.level = function (v, max) {
    var n = Number(v) || 0;
    if (!(n > 0)) return 0;
    var r = Number(max) > 0 ? n / max : 1;
    if (r > 0.8) return 5;
    if (r > 0.6) return 4;
    if (r > 0.4) return 3;
    if (r > 0.2) return 2;
    return 1;
  };
  /* 地图着色：0 返回 null（调用方保留底色 SC.BASE），其余按档给色 */
  SC.color = function (v, max) {
    var lv = SC.level(v, max);
    if (!lv) return null;
    return MIX
      ? ('color-mix(in srgb, var(--primary) ' + MIX_PCT[lv] + '%, ' + SC.BASE + ')')
      : 'var(--primary)';
  };
  /* 与 SC.color 配套的 fill-opacity：color-mix 可用时恒为 1（颜色已经够浅了） */
  SC.alpha = function (v, max) {
    return MIX ? 1 : SC.LEVEL_ALPHA[SC.level(v, max)];
  };
  /* 网格类（日历 / 打卡）取色：档位 → { fill, alpha } */
  SC.gridColor = function (v, max, color) {
    var lv = SC.level(v, max);
    if (!lv) return { fill: 'var(--surface-2)', alpha: 1, level: 0 };
    return { fill: color || 'var(--ok)', alpha: SC.LEVEL_ALPHA[lv], level: lv };
  };

  SC.colorOf = function (s, i) {
    return (s && s.color) || SC.COLORS[i % SC.COLORS.length];
  };

  /* ---------------- 2. 骨架：容器 / 图例 / 空态 / 文字层 ---------------- */

  SC.emptyInto = function (el, height, text) {
    SC.clear(el);
    var d = SC.el('div', 'sc-empty', text || '暂无数据');
    /* 'fill'：空态也跟着撑满父容器（跟图一样的填法） */
    if (height !== 'fill') d.style.height = (height || 240) + 'px';
    else d.classList.add('sc-empty--fill');
    el.appendChild(d);
  };
  /* 叠在已画内容上的空态小胶囊（地图用） */
  SC.overlay = function (host, text) {
    host.appendChild(SC.el('div', 'sc-ovl', text || '暂无数据'));
  };

  SC.frame = function (el, height) {
    var wrap = SC.el('div', 'sc-wrap');
    var plot = SC.el('div', 'sc-plot');
    /* height 传 'fill' 时不写死高度 —— 由 CSS 把 plot 撑满父容器。
       用在「卡片高度由旁边那列决定」的场合（比如在线趋势那张卡：右边
       「近 7 天」几个磁贴把整行撑高了，图写死高度就会在下面留一大片空白）。 */
    if (height !== 'fill') plot.style.height = (height || 240) + 'px';
    else plot.classList.add('sc-plot--fill');
    wrap.appendChild(plot);
    el.appendChild(wrap);
    return { wrap: wrap, plot: plot };
  };

  /* 图例：items = [{name, color, value}] */
  SC.legend = function (wrap, items, column) {
    if (!items || !items.length) return null;
    var box = SC.el('div', column ? 'sc-legend sc-legend--col' : 'sc-legend');
    items.forEach(function (it) {
      var s = SC.el('span');
      if (it.color) {
        var i = SC.el('i');
        i.style.background = it.color;
        s.appendChild(i);
      }
      s.appendChild(document.createTextNode(it.name == null ? '' : String(it.name)));
      if (it.value != null) {
        s.appendChild(SC.el('b', 'sc-legend-val', SC.num(it.value)));
      }
      box.appendChild(s);
    });
    wrap.insertBefore(box, wrap.firstChild);
    return box;
  };

  /* 坐标轴图的 SVG：填满 plot 区（preserveAspectRatio=none），文字另铺 HTML 层

     宽高必须显式给。SVG 带 viewBox 就有固有宽高比，绝对定位 + height:auto 时
     CSS 会把高度解析成固有高度（viewBox 是 1:1 → 高=宽），结果比绘图区高一大截，
     折线和面积填充直接溢出到下面的卡片上。所以这里用 calc 写死宽高。

     padT 是额外留的上边距（画柱顶数值时要多留一条标签的高度）。 */
  SC.plotArea = function (plot, padT) {
    var top = padT == null ? PAD.t : padT;
    var svg = SC.svgEl('svg');
    SC.attr(svg, {
      'class': 'sc-svg',
      'viewBox': '0 0 1000 1000',
      'preserveAspectRatio': 'none',
      'style': 'position:absolute;left:' + PAD.l + 'px;top:' + top + 'px;' +
               'width:calc(100% - ' + (PAD.l + PAD.r) + 'px);' +
               'height:calc(100% - ' + (top + PAD.b) + 'px);overflow:visible',
      'aria-hidden': 'true'
    });
    var layer = SC.el('div', 'sc-layer');
    plot.appendChild(svg);
    plot.appendChild(layer);
    return { svg: svg, layer: layer, top: top };
  };

  /* 从 plot 底边往上 frac（0=底、1=顶）处的位置。

     用 calc(百分比 + 像素) 表达，而不是「算好一个 px 值写死」：容器高度变了
     （卡片被同一行另一列撑高、窗口缩放）标签会自己跟上，不用重画一遍图。
     frac*H + PAD.b*(1-frac) - frac*t  ==  PAD.b + frac*(H - t - PAD.b) */
  SC.yBottom = function (frac, top) {
    var t = top == null ? PAD.t : top;
    var rest = PAD.b * (1 - frac) - frac * t;
    return 'calc(' + (frac * 100).toFixed(4) + '% + ' + rest.toFixed(2) + 'px)';
  };

  /* y 轴刻度文字：bottom 直接按百分比算（容器高度是定值），加 translateY(50%) 居中 */
  SC.yLabel = function (layer, height, frac, text, top) {
    var d = SC.el('div', 'sc-ylab', text);
    d.style.left = '0px';
    d.style.width = (PAD.l - 6) + 'px';
    d.style.bottom = SC.yBottom(frac, top);
    layer.appendChild(d);
    return d;
  };
  /* x 轴刻度文字：宽度是流式的，所以 left 用「px + %」拼出来，随容器缩放 */
  SC.xLabel = function (layer, frac, text) {
    var d = SC.el('div', 'sc-xlab', text);
    d.style.left = 'calc(' + (PAD.l - frac * (PAD.l + PAD.r)).toFixed(2) + 'px + ' +
                   (frac * 100).toFixed(4) + '%)';
    if (frac <= 0.0001) d.style.transform = 'translateX(0)';
    else if (frac >= 0.9999) d.style.transform = 'translateX(-100%)';
    d.style.top = 'calc(100% - ' + (PAD.b - 5) + 'px)';
    layer.appendChild(d);
    return d;
  };

  /* 柱顶数值标签：横向按 frac 定位，纵向按 fracY（0=底 1=顶）定位。
     用 top 而不是 bottom：文字高度是固定的，贴着柱顶往上排比从底往上算好控制。
     和坐标轴文字一样走 HTML 层，字号不会被 SVG 拉伸。 */
  SC.vLabel = function (layer, height, frac, fracY, text, top) {
    var t = top == null ? PAD.t : top;
    var d = SC.el('div', 'sc-vlab', text);
    d.style.left = 'calc(' + (PAD.l - frac * (PAD.l + PAD.r)).toFixed(2) + 'px + ' +
                   (frac * 100).toFixed(4) + '%)';
    /* 柱顶在 plot 里的 y（从上往下算），标签整体贴在它上面。
       纵向同样用百分比 + 像素，容器变高时标签自己跟上。 */
    var barTop = 'calc(' + ((1 - fracY) * 100).toFixed(4) + '% + ' +
                 (t - fracY * t).toFixed(2) + 'px)';
    d.style.top = 'calc(' + barTop + ' - 13px)';
    layer.appendChild(d);
    return d;
  };

  /* ---------------- 3. tooltip（单例，position:fixed） ---------------- */

  SC.tipEl = function () {
    if (!SC._tip) {
      SC._tip = SC.el('div', 'sc-tip');
      document.body.appendChild(SC._tip);
    }
    return SC._tip;
  };
  SC.tipShow = function (html, ev) {
    var d = SC.tipEl();
    d.innerHTML = html;
    d.style.display = 'block';
    SC.tipMove(ev);
  };
  SC.tipMove = function (ev) {
    var d = SC._tip;
    if (!d || d.style.display === 'none' || !ev) return;
    var w = d.offsetWidth, h = d.offsetHeight;
    var x = ev.clientX + 14, y = ev.clientY - h - 12;
    if (x + w > window.innerWidth - 6) x = ev.clientX - w - 14;
    if (x < 4) x = 4;
    if (y < 4) y = ev.clientY + 18;
    d.style.left = x + 'px';
    d.style.top = y + 'px';
  };
  SC.tipHide = function () { if (SC._tip) SC._tip.style.display = 'none'; };

  /* 把一块热区绑上 tooltip；make() 返回 HTML 字符串，每次移入时现算 */
  SC.tipBind = function (el, make) {
    el.addEventListener('mouseenter', function (ev) {
      var html;
      try { html = make(); } catch (e) { html = ''; }
      if (html) SC.tipShow(html, ev);
    });
    el.addEventListener('mousemove', SC.tipMove);
    el.addEventListener('mouseleave', SC.tipHide);
  };
  /* tooltip 内容拼装：标题 + 每行「色块 名字 值」 */
  SC.tipHtml = function (head, rows) {
    var out = head ? '<div class="sc-tip-h">' + head + '</div>' : '';
    out += (rows || []).map(function (r) {
      return '<div class="sc-tip-r">' +
             (r.color ? '<i style="background:' + r.color + '"></i>' : '') +
             (r.name ? '<span>' + r.name + '</span>' : '') +
             '<b>' + (r.text == null ? SC.num(r.value) : r.text) + '</b></div>';
    }).join('');
    return out;
  };

  /* ---------------- 4. 折线图 ---------------- */

  /* 渐变 id 自增：同一页可能同时有好几张折线图，id 撞了就会串色 */
  var GRAD_SEQ = 0;
  function gradId() { return 'scg' + (++GRAD_SEQ); }

  /* 控制点的 y 夹在 0..1000：smooth 时别让曲线冲出绘图区（overflow 是 visible） */
  function clampY(v) {
    return (v < 0 ? 0 : v > 1000 ? 1000 : v).toFixed(2);
  }

  /* 折线 / 面积的 d。pts 已经是 0..1000 的 viewBox 坐标。
     smooth 时按 Catmull-Rom 转三次贝塞尔，系数 0.2（标准值是 1/6≈0.167，
     再往上加就会在拐点处过冲，把线甩出刻度外）。

     gapAt(i)：第 i 个点之前要不要断开。返回 true 表示「这里没有数据、
     不该连起来」—— 时间序列中间停机的那段时间如果硬连一条直线，
     看起来就像在线人数一路暴跌，其实是压根没数据。

     返回 {d, segs}：d 是整条折线的 path，segs 是分段（每段 = 连续的一段点），
     面积填充按段分别闭合 —— 跨空档拉一条闭合线会填出一大片假的颜色。 */
  function linePath(pts, smooth, gapAt) {
    var n = pts.length, i, d = '', a, b, c, e;
    if (!n) return { d: '', segs: [] };
    var segs = [], cur = [pts[0]];
    for (i = 1; i < n; i++) {
      if (gapAt && gapAt(i)) { segs.push(cur); cur = [pts[i]]; continue; }
      cur.push(pts[i]);
    }
    segs.push(cur);

    for (var s = 0; s < segs.length; s++) {
      var seg = segs[s], m = seg.length;
      if (!m) continue;
      d += (d ? ' ' : '') + 'M ' + seg[0].x.toFixed(2) + ' ' + seg[0].y.toFixed(2);
      if (!smooth || m < 3) {
        for (i = 1; i < m; i++) d += ' L ' + seg[i].x.toFixed(2) + ' ' + seg[i].y.toFixed(2);
        continue;
      }
      for (i = 0; i < m - 1; i++) {
        a = seg[i > 0 ? i - 1 : 0];
        b = seg[i];
        c = seg[i + 1];
        e = seg[i + 2 < m ? i + 2 : m - 1];
        d += ' C ' + (b.x + (c.x - a.x) * 0.2).toFixed(2) + ' ' + clampY(b.y + (c.y - a.y) * 0.2) +
             ' ' + (c.x - (e.x - b.x) * 0.2).toFixed(2) + ' ' + clampY(c.y - (b.y - a.y) * 0.2) +
             ' ' + c.x.toFixed(2) + ' ' + c.y.toFixed(2);
      }
    }
    return { d: d, segs: segs };
  }


  /* opt: {series:[{name, points:[{x,y}], color}], yMax, yTicks, xLabels, unit,
           height, area, smooth, gapFactor}
     area   默认 true：画「线色 28% → 全透明」的垂直渐变面积
     smooth 默认 false：折线变平滑曲线
     height 传 'fill'：撑满父容器（卡片高度由旁边那列决定时用）
     gapFactor：相邻点间隔超过「最小间隔 × gapFactor 倍」就断开。0/不传 = 不断 */
  SC.line = function (box, opt) {
    var el = SC.pick(box);
    if (!el) return;
    opt = opt || {};
    /* height 传 'fill' = 撑满父容器（见 SC.frame）；其余情况是写死的像素高 */
    var height = opt.height || 240;

    var series = (opt.series || []).filter(function (s) {
      return s && s.points && s.points.length;
    });
    var all = [];
    series.forEach(function (s) {
      s.points.forEach(function (p) { all.push(Number(p.y) || 0); });
    });
    /* 没点 / 全 0 → 空态；有负数或全是 0 也算没数据 */
    if (!series.length || !all.length || SC.maxOf(all) <= 0) {
      SC.emptyInto(el, height, opt.emptyText);
      return;
    }

    SC.clear(el);
    var f = SC.frame(el, height);
    if (series.length > 1) {
      SC.legend(f.wrap, series.map(function (s, i) {
        return { name: s.name || ('系列' + (i + 1)), color: SC.colorOf(s, i) };
      }));
    }
    var A = SC.plotArea(f.plot);
    var want = Number(opt.yMax) > 0 ? Number(opt.yMax) : SC.maxOf(all);
    var axis = (opt.yInt && !(Number(opt.yMax) > 0))
      ? SC.intAxis(want) : SC.axis(want, opt.yTicks);
    var max = axis.top;
    var n = series[0].points.length;
    var span = null;
    if (typeof series[0].points[0].x === 'number' && typeof series[0].points[n - 1].x === 'number') {
      span = Math.abs(series[0].points[n - 1].x - series[0].points[0].x);
    }

    /* x 轴：有数值 x 就按真实值铺（留存曲线这种各系列长度不同的图，
       短的系列必须在自己的周数处收住，不能拉满整宽；时间序列的缺口也能如实反映）。
       没有数值 x 才退回按序号均分。 */
    var xMin = Infinity, xMax = -Infinity, xNumeric = true;
    series.forEach(function (s) {
      s.points.forEach(function (p) {
        var x = Number(p.x);
        if (!isFinite(x)) { xNumeric = false; return; }
        if (x < xMin) xMin = x;
        if (x > xMax) xMax = x;
      });
    });
    if (isFinite(Number(opt.xMin))) xMin = Number(opt.xMin);
    if (isFinite(Number(opt.xMax))) xMax = Number(opt.xMax);
    if (!xNumeric || !(xMax > xMin)) xNumeric = false;
    var xs = function (x, i, len) {
      if (xNumeric) return (Number(x) - xMin) / (xMax - xMin) * 1000;
      return len === 1 ? 500 : i * 1000 / (len - 1);
    };
    var yv = function (v) { return 1000 - Math.min(1, Math.max(0, (Number(v) || 0) / max)) * 1000; };

    /* y 轴：整齐的刻度线 + 左侧刻度值。
       最底下那根（0 线）跳过：面积渐变正好淡到那里，再压一根线会把
       「无边框」的观感破坏掉。柱状 / 堆叠才需要基线。 */
    for (var t = 0; t < axis.ticks.length; t++) {
      var frac = axis.ticks[t] / max;
      SC.yLabel(A.layer, height, frac, SC.fmt(axis.ticks[t], opt.unit));
      if (frac <= 0) continue;
      A.svg.appendChild(SC.attr(SC.svgEl('line'), {
        'class': 'sc-gl', x1: 0, x2: 1000, y1: 1000 - frac * 1000, y2: 1000 - frac * 1000,
        'vector-effect': 'non-scaling-stroke'
      }));
    }

    /* 每条线：渐变面积 + 折线；单点系列画一个 HTML 圆点（SVG 里会被拉成椭圆） */
    var useArea = opt.area !== false;
    var smooth = !!opt.smooth;
    /* 断档判定：相邻两点的 x 间隔超过「正常间隔的 gapFactor 倍」就断开，
       中间那段是没数据的时段，不该连一条直线 —— 连着看起来像在线人数暴跌。
       gapFactor 传 0 / 不传 = 不断开（原来的行为）。
       正常间隔取所有间隔里的最小值（时间序列一般是等间隔的）。 */
    var gapFactor = Number(opt.gapFactor) > 0 ? Number(opt.gapFactor) : 0;
    var minStep = Infinity;
    if (gapFactor && xNumeric && series[0].points.length > 1) {
      for (var g = 1; g < series[0].points.length; g++) {
        var step = Math.abs(Number(series[0].points[g].x) - Number(series[0].points[g - 1].x));
        if (step > 0 && step < minStep) minStep = step;
      }
    }
    var gapLimit = (gapFactor && isFinite(minStep)) ? minStep * gapFactor : 0;

    series.forEach(function (s, si) {
      var color = SC.colorOf(s, si);
      var pts = [], i, len = s.points.length;
      for (i = 0; i < len; i++) {
        pts.push({ x: xs(s.points[i].x, i, len), y: yv(s.points[i].y) });
      }
      /* 断点：第 i 个点之前断开（首点不判） */
      var gapAt = null;
      if (gapLimit > 0) {
        gapAt = function (idx) {
          var prev = Number(s.points[idx - 1].x), cur = Number(s.points[idx].x);
          return Math.abs(cur - prev) > gapLimit;
        };
      }
      if (len > 1) {
        var path = linePath(pts, smooth, gapAt);
        var d = path.d;
        if (useArea) {
          /* 每个系列一个独立 <defs><linearGradient>：不同颜色共用 def 会串色。
             x1/y1 → x2/y2 = 上 → 下，objectBoundingBox 下正好铺满这条线的
             包围盒，所以面积自然收在自己的 x 范围里（留存曲线各系列长短不一，
             短的不会拉满整宽）。

             面积按**段**分别闭合：断档处如果还连着，会填出一大片假的颜色。 */
          var gid = gradId();
          var defs = SC.svgEl('defs');
          var grad = SC.attr(SC.svgEl('linearGradient'), {
            id: gid, x1: 0, y1: 0, x2: 0, y2: 1
          });
          grad.appendChild(SC.attr(SC.svgEl('stop'), {
            offset: '0%', 'stop-color': color, 'stop-opacity': 0.28
          }));
          grad.appendChild(SC.attr(SC.svgEl('stop'), {
            offset: '100%', 'stop-color': color, 'stop-opacity': 0
          }));
          defs.appendChild(grad);
          A.svg.appendChild(defs);
          path.segs.forEach(function (seg) {
            if (seg.length < 2) return;
            var sd = 'M ' + seg[0].x.toFixed(2) + ' ' + seg[0].y.toFixed(2);
            for (var si2 = 1; si2 < seg.length; si2++) {
              sd += ' L ' + seg[si2].x.toFixed(2) + ' ' + seg[si2].y.toFixed(2);
            }
            /* 沿底边回到起点闭合 —— 面积是折线与基线之间的那块 */
            sd += ' L ' + seg[seg.length - 1].x.toFixed(2) + ' 1000 L ' +
                  seg[0].x.toFixed(2) + ' 1000 Z';
            A.svg.appendChild(SC.attr(SC.svgEl('path'), {
              d: sd, fill: 'url(#' + gid + ')', stroke: 'none', 'pointer-events': 'none'
            }));
          });
        }
        A.svg.appendChild(SC.attr(SC.svgEl('path'), {
          d: d, fill: 'none', stroke: color, 'stroke-width': 2,
          'stroke-linejoin': 'round', 'stroke-linecap': 'round',
          'vector-effect': 'non-scaling-stroke', 'pointer-events': 'none'
        }));
      } else {
        var dot = SC.el('i', 'sc-dot');
        dot.style.background = color;
        var fracX = xs(s.points[0].x, 0, 1) / 1000;
        dot.style.left = 'calc(' + (PAD.l - fracX * (PAD.l + PAD.r)).toFixed(2) + 'px + ' +
                         (fracX * 100).toFixed(4) + '%)';
        dot.style.bottom = SC.yBottom(1 - yv(s.points[0].y) / 1000);
        A.layer.appendChild(dot);
      }
    });

    /* x 轴刻度：个数跟着图宽走，避免挤成一团。按首条线每个点的真实 x 定位。
       标签按文字去重 —— 时间序列的点比标签密（「7 天」= 每小时一点、标签按天），
       不去重就会画出「11-04 11-04 11-05」这种一串重复。 */
    var labels = opt.xLabels || [];
    var labelTexts = [];
    for (var lt = 0; lt < n; lt++) {
      labelTexts.push(labels[lt] != null ? labels[lt]
        : SC.xText(series[0].points[lt].x, xNumeric ? (xMax - xMin) : span));
    }
    SC.pickLabelIdx(n, SC.labelCount(f.plot), labelTexts).forEach(function (i) {
      var frac = n === 1 ? 0.5 : xs(series[0].points[i].x, i, n) / 1000;
      if (labelTexts[i] !== '') SC.xLabel(A.layer, frac, labelTexts[i]);
    });

    /* 悬浮热区：每个 x 一条通高透明矩形，边界取相邻两点的中点 */
    var centers = [];
    for (var c = 0; c < n; c++) centers.push(xs(series[0].points[c].x, c, n));
    for (var k = 0; k < n; k++) {
      var x0 = k === 0 ? 0 : (centers[k - 1] + centers[k]) / 2;
      var x1 = k === n - 1 ? 1000 : (centers[k] + centers[k + 1]) / 2;
      var hot = SC.attr(SC.svgEl('rect'), {
        'class': 'sc-hit', x: Math.max(0, x0), y: 0,
        width: Math.max(1, Math.min(1000, x1) - Math.max(0, x0)), height: 1000,
        'pointer-events': 'all'
      });
      A.svg.appendChild(hot);
      SC.tipBind(hot, (function (idx) {
        return function () {
          var rows = [];
          series.forEach(function (s, si2) {
            var p = s.points[idx];
            if (!p) return;
            rows.push({
              color: SC.colorOf(s, si2),
              name: series.length > 1 ? (s.name || ('系列' + (si2 + 1))) : '',
              text: SC.fmt(p.y, opt.unit)
            });
          });
          return SC.tipHtml(SC.xText(series[0].points[idx].x, xNumeric ? (xMax - xMin) : span), rows);
        };
      })(k));
    }
  };

  /* ---------------- 5. 柱状图 ---------------- */

  /* opt: {labels, values, color, colors, unit, height, yInt, showValues} */
  SC.bars = function (box, opt) {
    var el = SC.pick(box);
    if (!el) return;
    opt = opt || {};
    /* height 传 'fill' = 撑满父容器 */
    var height = opt.height || 240;
    var labels = opt.labels || [];
    var vals = (opt.values || []).map(function (v) { return Number(v) || 0; });
    if (!vals.length || SC.maxOf(vals) <= 0) {
      SC.emptyInto(el, height, opt.emptyText);
      return;
    }

    SC.clear(el);
    var f = SC.frame(el, height);
    /* 画柱顶数值时多留一条标签的高度，否则最高的柱子顶上会顶出绘图区 */
    var showValues = !!opt.showValues;
    var A = SC.plotArea(f.plot, showValues ? PAD.t + 14 : PAD.t);
    var want = Number(opt.yMax) > 0 ? Number(opt.yMax) : SC.maxOf(vals);
    var axis = (opt.yInt && !(Number(opt.yMax) > 0))
      ? SC.intAxis(want) : SC.axis(want, opt.yTicks);
    var max = axis.top;
    var n = vals.length;
    var bw = 1000 / n;
    /* 单根 / 两根柱子时按比例算会宽得离谱，固定上限避免变成一大块色块 */
    var barW = Math.min(bw * 0.62, 90);
    var color = opt.color || 'var(--primary)';
    /* 可选：opt.colors[i] 逐柱指定颜色（分组配色那种「一柱一色」用） */
    var colorOf = function (i) {
      var c = opt.colors;
      return (c && c[i]) || color;
    };

    for (var t = 0; t < axis.ticks.length; t++) {
      var frac = axis.ticks[t] / max;
      A.svg.appendChild(SC.attr(SC.svgEl('line'), {
        'class': 'sc-gl', x1: 0, x2: 1000, y1: 1000 - frac * 1000, y2: 1000 - frac * 1000,
        'vector-effect': 'non-scaling-stroke'
      }));
      SC.yLabel(A.layer, height, frac, SC.fmt(axis.ticks[t], opt.unit), A.top);
    }
    /* 基线 */
    A.svg.appendChild(SC.attr(SC.svgEl('line'), {
      'class': 'sc-axis', x1: 0, x2: 1000, y1: 1000, y2: 1000, 'vector-effect': 'non-scaling-stroke'
    }));

    for (var i = 0; i < n; i++) {
      var h = Math.min(1, vals[i] / max) * 1000;
      var rect = SC.attr(SC.svgEl('rect'), {
        'class': 'sc-bar', x: (i * bw + (bw - barW) / 2).toFixed(2), y: (1000 - h).toFixed(2),
        width: barW.toFixed(2), height: Math.max(0.6, h).toFixed(2),
        fill: colorOf(i), rx: 1.5, 'pointer-events': 'all'
      });
      A.svg.appendChild(rect);
      SC.tipBind(rect, (function (idx) {
        return function () {
          return SC.tipHtml(labels[idx] != null ? String(labels[idx]) : '',
            [{ color: colorOf(idx), name: '', text: SC.fmt(vals[idx], opt.unit) }]);
        };
      })(i));
    }

    /* x 轴标签：按文字去重（时间序列的标签会重复，见 pickLabelIdx） */
    SC.pickLabelIdx(n, SC.labelCount(f.plot), labels).forEach(function (i) {
      var text = labels[i] != null ? String(labels[i]) : '';
      if (text !== '') SC.xLabel(A.layer, (i + 0.5) / n, text);
    });

    /* 柱顶数值：opt.showValues 为真时每根柱子顶上写数值。
       柱子太挤的时候隔几根写一个，免得标签叠在一起看不清。 */
    if (showValues) {
      var maxLabels = Math.max(2, Math.floor((f.plot.clientWidth || 600) / 46));
      var step = Math.max(1, Math.ceil(n / maxLabels));
      for (var vi = 0; vi < n; vi += step) {
        SC.vLabel(A.layer, height, (vi + 0.5) / n,
          Math.min(1, vals[vi] / max), SC.fmt(vals[vi], opt.unit), A.top);
      }
    }
  };

  /* ---------------- 6. 堆叠柱状图 ---------------- */

  /* opt: {labels, series:[{name, values, color}], unit, height} */
  SC.stacked = function (box, opt) {
    var el = SC.pick(box);
    if (!el) return;
    opt = opt || {};
    /* height 传 'fill' = 撑满父容器 */
    var height = opt.height || 240;
    var labels = opt.labels || [];
    var series = (opt.series || []).filter(function (s) { return s && s.values; });
    var n = 0;
    series.forEach(function (s) { n = Math.max(n, s.values.length); });
    var totals = [], any = 0, i, t;
    for (i = 0; i < n; i++) {
      t = 0;
      series.forEach(function (s) { t += Number(s.values[i]) || 0; });
      totals.push(t);
      any += t;
    }
    if (!series.length || !n || any <= 0) {
      SC.emptyInto(el, height, opt.emptyText);
      return;
    }

    SC.clear(el);
    var f = SC.frame(el, height);
    SC.legend(f.wrap, series.map(function (s, si) {
      return { name: s.name || ('系列' + (si + 1)), color: SC.colorOf(s, si) };
    }));
    var A = SC.plotArea(f.plot);
    var want = Number(opt.yMax) > 0 ? Number(opt.yMax) : SC.maxOf(totals);
    var axis = (opt.yInt && !(Number(opt.yMax) > 0))
      ? SC.intAxis(want) : SC.axis(want, opt.yTicks);
    var max = axis.top;
    var bw = 1000 / n;
    /* 同上：柱子再少也不让它撑成一块大色块 */
    var barW = Math.min(bw * 0.62, 90);

    for (t = 0; t < axis.ticks.length; t++) {
      var frac = axis.ticks[t] / max;
      A.svg.appendChild(SC.attr(SC.svgEl('line'), {
        'class': 'sc-gl', x1: 0, x2: 1000, y1: 1000 - frac * 1000, y2: 1000 - frac * 1000,
        'vector-effect': 'non-scaling-stroke'
      }));
      SC.yLabel(A.layer, height, frac, SC.fmt(axis.ticks[t], opt.unit));
    }

    for (i = 0; i < n; i++) {
      var base = 0;
      series.forEach(function (s, si) {
        var v = Number(s.values[i]) || 0;
        if (v <= 0) return;
        var color = SC.colorOf(s, si);
        var h = Math.min(1, v / max) * 1000;
        var y = 1000 - Math.min(1000, base + h);
        var rect = SC.attr(SC.svgEl('rect'), {
          'class': 'sc-bar', x: (i * bw + (bw - barW) / 2).toFixed(2), y: y.toFixed(2),
          width: barW.toFixed(2), height: h.toFixed(2), fill: color, 'pointer-events': 'all'
        });
        A.svg.appendChild(rect);
        base += h;
        SC.tipBind(rect, (function (col, name, idx, val, total) {
          return function () {
            return SC.tipHtml(labels[idx] != null ? String(labels[idx]) : '', [
              { color: col, name: name, text: SC.fmt(val, opt.unit) },
              { name: '合计', text: SC.fmt(total, opt.unit) }
            ]);
          };
        })(color, s.name || ('系列' + (si + 1)), i, v, totals[i]));
      });
    }

    /* x 轴标签：按文字去重（见 pickLabelIdx） */
    SC.pickLabelIdx(n, SC.labelCount(f.plot), labels).forEach(function (idx) {
      var text = labels[idx] != null ? String(labels[idx]) : '';
      if (text !== '') SC.xLabel(A.layer, (idx + 0.5) / n, text);
    });
  };

  /* ---------------- 7. 饼图（圆环） ---------------- */

  /* opt: {items:[{label, value, color}], height} */
  SC.pie = function (box, opt) {
    var el = SC.pick(box);
    if (!el) return;
    opt = opt || {};
    var height = opt.height || 240;
    var items = (opt.items || []).filter(function (it) {
      return it && Number(it.value) > 0;
    });
    if (!items.length) {
      SC.emptyInto(el, height, opt.emptyText);
      return;
    }

    SC.clear(el);
    var wrap = SC.el('div', 'sc-wrap');
    var row = SC.el('div', 'sc-pie');
    row.style.minHeight = height + 'px';
    wrap.appendChild(row);
    el.appendChild(wrap);

    var total = SC.sum(items.map(function (it) { return it.value; }));
    var size = Math.max(120, Math.min(height, 260));
    var R = 100, r = 58, cx = 100, cy = 100;
    var svg = SC.svgEl('svg');
    SC.attr(svg, {
      'class': 'sc-svg sc-pie-svg',
      viewBox: '0 0 200 200',
      preserveAspectRatio: 'xMidYMid meet',
      style: 'height:' + size + 'px;width:' + size + 'px;max-width:100%',
      'aria-hidden': 'true'
    });
    row.appendChild(svg);

    var pt = function (rad, a) {
      return [(cx + rad * Math.cos(a)).toFixed(3), (cy + rad * Math.sin(a)).toFixed(3)];
    };
    var a0 = -Math.PI / 2;
    items.forEach(function (it, i) {
      var color = it.color || SC.COLORS[i % SC.COLORS.length];
      var value = Number(it.value) || 0;
      var a1 = a0 + value / total * Math.PI * 2;
      var elSlice;
      if (items.length === 1) {
        /* 只有一个分类：整圆环。用「粗描边圆」而不是两个圆弧拼的 path ——
           圆弧起点和终点只差 0.01 时浏览器会画出一条缺口（顶部像被咬掉一块）。 */
        elSlice = SC.attr(SC.svgEl('circle'), {
          cx: cx, cy: cy, r: (R + r) / 2,
          fill: 'none', stroke: color, 'stroke-width': R - r
        });
      } else {
        var big = (a1 - a0) > Math.PI ? 1 : 0;
        var p1 = pt(R, a0), p2 = pt(R, a1), p3 = pt(r, a1), p4 = pt(r, a0);
        elSlice = SC.attr(SC.svgEl('path'), {
          d: 'M ' + p1[0] + ' ' + p1[1] + ' A ' + R + ' ' + R + ' 0 ' + big + ' 1 ' + p2[0] + ' ' +
             p2[1] + ' L ' + p3[0] + ' ' + p3[1] + ' A ' + r + ' ' + r + ' 0 ' + big + ' 0 ' +
             p4[0] + ' ' + p4[1] + ' Z',
          fill: color
        });
      }
      elSlice.setAttribute('class', 'sc-slice');
      elSlice.style.cursor = 'default';
      svg.appendChild(elSlice);
      SC.tipBind(elSlice, function () {
        return SC.tipHtml(it.label, [
          { color: color, name: '', text: SC.num(value) + '（' + (value / total * 100).toFixed(1) + '%）' }
        ]);
      });
      a0 = a1;
    });

    /* 右侧竖向图例：色块 + 名称 + 值 + 占比 */
    SC.legend(wrap, items.map(function (it, i) {
      return {
        name: (it.label == null ? '' : String(it.label)) + '  ' +
              (Number(it.value) / total * 100).toFixed(1) + '%',
        color: it.color || SC.COLORS[i % SC.COLORS.length],
        value: it.value
      };
    }), true);
  };

  /* ---------------- 8. 日历贡献图 ---------------- */

  var WEEK_CN = ['一', '二', '三', '四', '五', '六', '日'];
  var DAY_MS = 86400000;

  function dayStart(ts) {
    var d = new Date(ts * 1000);
    d.setHours(0, 0, 0, 0);
    return d;
  }
  function dayKey(d) { return d.getFullYear() * 10000 + (d.getMonth() + 1) * 100 + d.getDate(); }

  /* opt: {days:[{ts, value}], weeks, height} */
  SC.calendar = function (box, opt) {
    var el = SC.pick(box);
    if (!el) return;
    opt = opt || {};
    var days = (opt.days || []).filter(function (d) { return d && d.ts; });
    if (!days.length) {
      SC.emptyInto(el, opt.height || 150, opt.emptyText);
      return;
    }

    /* 按本地「天」聚合（面板时区，ts 是 unix 秒） */
    var byDay = {}, minD = null, maxD = null, i;
    days.forEach(function (d) {
      var key = dayStart(d.ts);
      var k = dayKey(key);
      byDay[k] = (byDay[k] || 0) + (Number(d.value) || 0);
      if (!minD || key < minD) minD = key;
      if (!maxD || key > maxD) maxD = key;
    });
    /* 起点对齐到 min 那一天所在周的周一 */
    var start = new Date(minD.getTime());
    var off = (start.getDay() + 6) % 7;          // 0=周一
    start.setDate(start.getDate() - off);
    /* 终点对齐到 max 那一天所在周的周日 —— 少这一步会漏掉最后一周 */
    var end = new Date(maxD.getTime());
    end.setDate(end.getDate() + (6 - ((end.getDay() + 6) % 7)));

    var spanDays = Math.round((end - start) / DAY_MS) + 1;
    var weeks = Number(opt.weeks) > 0 ? Math.floor(Number(opt.weeks))
      : Math.ceil(spanDays / 7);
    weeks = Math.max(1, Math.min(53, weeks));

    var max = SC.maxOf(Object.keys(byDay).map(function (k) { return byDay[k]; }));
    var todayTs = dayStart(Math.floor(Date.now() / 1000)).getTime();

    SC.clear(el);
    var wrap = SC.el('div', 'sc-wrap');
    el.appendChild(wrap);

    /* 用 table 而不是 SVG：7 列固定横向铺满容器，格子是正方形，
       格子里的日期数字清晰。SVG 那种「列 = 周」的贡献图在数据只有几天时
       只会画出一两列，缩在左边一条窄带里。

       表格最大宽度 = 7 × 格子边长上限（76px）。不限的话容器一宽，
       7 列均分下来每列 175px，格子跟着变成一排 175×175 的方块，一屏放不下
       几行。限宽之后表格居中，多出来的空间留在两侧。 */
    var MAX_CELL = 76;
    var availW = el.clientWidth || 640;
    var tblW = Math.min(availW, 7 * (MAX_CELL + 6));
    var table = SC.el('table', 'sc-dcal');
    table.style.maxWidth = tblW + 'px';
    table.style.margin = '0 auto';
    var thead = SC.el('thead');
    var hrow = SC.el('tr');
    WEEK_CN.forEach(function (n) {
      var th = SC.el('th', null, '周' + n);
      if (n === '日') th.className = 'sc-dcal-sun';
      hrow.appendChild(th);
    });
    thead.appendChild(hrow);
    table.appendChild(thead);

    var tbody = SC.el('tbody');
    var lastMonth = -1;
    for (var w = 0; w < weeks; w++) {
      /* 跨月就在这一行上方插一条月份标签 —— 表格没有 SVG 那种浮动标签，
         只能占一行。 */
      var firstDay = new Date(start.getTime() + w * 7 * DAY_MS);
      if (firstDay.getMonth() !== lastMonth) {
        lastMonth = firstDay.getMonth();
        var mrow = SC.el('tr', 'sc-dcal-month');
        var mcell = SC.el('td');
        mcell.colSpan = 7;
        mcell.textContent = (lastMonth + 1) + '月';
        mrow.appendChild(mcell);
        tbody.appendChild(mrow);
      }
      var tr = SC.el('tr');
      for (var d = 0; d < 7; d++) {
        var td = SC.el('td');
        var ts = start.getTime() + (w * 7 + d) * DAY_MS;
        var day = new Date(ts);
        /* 区间外的日子（起止那周的空白）画成灰格 */
        var inRange = ts >= minD.getTime() && ts <= maxD.getTime();
        var cell = SC.el('div', 'sc-dcal-cell', String(day.getDate()));
        if (!inRange) cell.className += ' is-out';
        if (ts === todayTs) cell.className += ' is-today';
        var v = byDay[dayKey(day)] || 0;
        if (max > 0 && v > 0) {
          var g = SC.gridColor(v, max, 'var(--ok)');
          cell.style.background = g.fill;
          cell.style.opacity = (0.3 + g.alpha * 0.7).toFixed(2);
          /* 深色格子里文字要换成白的，不然看不清 */
          if (g.level >= 4) cell.dataset.deep = '1';
        }
        if (v > 0) {
          cell.appendChild(SC.el('span', 'sc-dcal-num', String(v)));
        }
        cell.title = (day.getMonth() + 1) + '月' + day.getDate() + '日 ' +
                     v + (opt.unit || '');
        td.appendChild(cell);
        tr.appendChild(td);
      }
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    wrap.appendChild(table);

    /* 档位图例：少 → 多 */
    var lg = SC.el('div', 'sc-legend-cells');
    lg.appendChild(document.createTextNode('少'));
    for (i = 0; i <= 5; i++) {
      var gi = SC.el('i');
      var g2 = SC.gridColor(i === 0 ? 0 : max * (i / 5), max, 'var(--ok)');
      gi.style.background = g2.fill;
      gi.style.opacity = g2.alpha;
      lg.appendChild(gi);
    }
    lg.appendChild(document.createTextNode('多'));
    wrap.appendChild(lg);
  };

  /* ---------------- 8.5 月历（可点，会话页用） ----------------
     opt: {cells:[{ts, inMonth, value, players, selected, today}], weeks,
           weekNames, max, unit}
     跟 SC.calendar 的区别：这个是「一个月的方格」，7 列 × N 行，格子里写
     日期数字，能点、能高亮选中日和今天；SC.calendar 是 GitHub 那种一年长条。 */
  /* 「13日」——只给月历格子用，别跟页面里的日期格式混在一起 */
  function calDayText(ts) {
    var d = new Date(Number(ts) * 1000);
    return isNaN(d.getTime()) ? '' : (d.getDate() + '日');
  }

  SC.calMonth = function (box, opt) {
    var el = SC.pick(box);
    if (!el) return;
    opt = opt || {};
    var cells = opt.cells || [];
    var weeks = Math.max(1, Number(opt.weeks) || Math.ceil(cells.length / 7));
    var names = opt.weekNames || WEEK_CN.map(function (w) { return '周' + w; });
    var max = Number(opt.max) > 0 ? Number(opt.max) : 0;
    var unit = opt.unit || '';

    SC.clear(el);
    var wrap = SC.el('div', 'sc-wrap');
    el.appendChild(wrap);

    /* 用 table 而不是 SVG：格子里的日期数字要清晰、能点，HTML 最省事，
       也不会因为容器缩放把文字拉变形。 */
    var table = SC.el('table', 'sc-mcal');
    var thead = SC.el('thead');
    var hrow = SC.el('tr');
    names.forEach(function (n) {
      var th = SC.el('th', null, n);
      if (n === '周日') th.className = 'sc-mcal-sun';
      hrow.appendChild(th);
    });
    thead.appendChild(hrow);
    table.appendChild(thead);

    var tbody = SC.el('tbody');
    for (var w = 0; w < weeks; w++) {
      var tr = SC.el('tr');
      for (var d = 0; d < 7; d++) {
        var c = cells[w * 7 + d];
        var td = SC.el('td');
        if (!c) { tr.appendChild(td); continue; }
        var v = Number(c.value) || 0;
        var cell = SC.el('div', 'sc-mcal-cell', calDayText(c.ts));
        if (!c.inMonth) cell.className += ' is-out';
        if (c.today) cell.className += ' is-today';
        if (c.selected) cell.className += ' is-on';
        if (max > 0 && v > 0) {
          var g = SC.gridColor(v, max, 'var(--ok)');
          cell.style.background = g.fill;
          cell.style.opacity = (0.35 + g.alpha * 0.65).toFixed(2);
        }
        cell.dataset.day = c.ts;
        cell.title = calDayText(c.ts) + ' ' + v + ' 个会话' +
                     (Number(c.players) ? '，' + Number(c.players) + ' 人' : '');
        td.appendChild(cell);
        tr.appendChild(td);
      }
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    wrap.appendChild(table);
  };

  /* ---------------- 9. 打卡热力图（7 行 × 24 列） ---------------- */

  /* opt: {cells:[{weekday, hour, count}], height}  weekday 0=周一 */
  SC.punch = function (box, opt) {
    var el = SC.pick(box);
    if (!el) return;
    opt = opt || {};
    var height = opt.height || 150;
    var cells = (opt.cells || []).filter(function (c) { return c; });
    if (!cells.length) {
      SC.emptyInto(el, height, opt.emptyText);
      return;
    }

    var map = {}, max = 0, any = 0, i;
    cells.forEach(function (c) {
      var w = Math.max(0, Math.min(6, Math.floor(c.weekday)));
      var hh = Math.max(0, Math.min(23, Math.floor(c.hour)));
      var v = Number(c.count) || 0;
      var k = w + '_' + hh;
      map[k] = (map[k] || 0) + v;
      any += v;
    });
    if (any <= 0 && !cells.length) {
      SC.emptyInto(el, height, opt.emptyText);
      return;
    }
    for (var kk in map) { if (map[kk] > max) max = map[kk]; }

    var CW = 13, CH = 13, LBL_L = 22, LBL_T = 10, LBL_B = 14;
    var W = LBL_L + 24 * CW + 4;
    var H = LBL_T + 7 * CH + LBL_B;

    SC.clear(el);
    var wrap = SC.el('div', 'sc-wrap');
    var svg = SC.svgEl('svg');
    SC.attr(svg, {
      'class': 'sc-svg sc-grid-svg',
      viewBox: '0 0 ' + W + ' ' + H,
      preserveAspectRatio: 'xMinYMid meet',
      style: 'height:' + height + 'px',
      'aria-hidden': 'true'
    });
    wrap.appendChild(svg);
    el.appendChild(wrap);

    var txt = function (x, y, s, anchor) {
      var t = SC.svgEl('text');
      SC.attr(t, { x: x, y: y, 'class': 'sc-grid-text', 'text-anchor': anchor || 'start' });
      t.textContent = s;
      svg.appendChild(t);
    };

    for (var r = 0; r < 7; r++) {
      txt(LBL_L - 4, LBL_T + r * CH + 10, WEEK_CN[r], 'end');
      for (var c = 0; c < 24; c++) {
        var v = map[r + '_' + c] || 0;
        var gc = SC.gridColor(v, max, 'var(--primary)');
        var rect = SC.attr(SC.svgEl('rect'), {
          'class': 'sc-cell', x: LBL_L + c * CW + 1, y: LBL_T + r * CH + 1,
          width: 11, height: 11, rx: 2, fill: gc.fill, 'fill-opacity': gc.alpha
        });
        svg.appendChild(rect);
        var ttl = SC.svgEl('title');
        ttl.textContent = '周' + WEEK_CN[r] + ' ' + (c < 10 ? '0' : '') + c + ':00 ' + v +
                          (opt.unit || '');
        rect.appendChild(ttl);
      }
    }
    /* 小时刻度：0 / 6 / 12 / 18 */
    [0, 6, 12, 18].forEach(function (hh) {
      txt(LBL_L + hh * CW + 1, H - 4, hh + '时');
    });
    /* 档位图例 */
    var lg = SC.el('div', 'sc-legend-cells');
    lg.appendChild(document.createTextNode('少'));
    for (i = 0; i <= 5; i++) {
      var gi = SC.el('i');
      var g2 = SC.gridColor(i === 0 ? 0 : max * (i / 5), max, 'var(--primary)');
      gi.style.background = g2.fill;
      gi.style.opacity = g2.alpha;
      lg.appendChild(gi);
    }
    lg.appendChild(document.createTextNode('多'));
    wrap.appendChild(lg);
  };

  /* ---------------- 10. 中国地图 ---------------- */

  SC._chinaCache = null;     /* 解析好的 china.svg 根节点，只取一次 */
  SC._chinaReq = null;       /* 正在飞的请求，多个图同时画时共用 */

  SC.loadChina = function () {
    if (SC._chinaCache) return Promise.resolve(SC._chinaCache);
    if (SC._chinaReq) return SC._chinaReq;
    SC._chinaReq = fetch('/static/china.svg', { credentials: 'same-origin' })
      .then(function (res) {
        if (!res.ok) throw new Error('HTTP ' + res.status);
        return res.text();
      })
      .then(function (text) {
        var doc = new DOMParser().parseFromString(text, 'image/svg+xml');
        var root = doc && doc.documentElement;
        if (!root || root.nodeName.toLowerCase() !== 'svg') throw new Error('china.svg 解析失败');
        SC._chinaCache = root;
        return root;
      })
      .catch(function (err) { SC._chinaReq = null; throw err; });
    return SC._chinaReq;
  };

  /* 把 values 的键统一成 china.svg 的 path id。

     调用方（玩家数据页）已经把省份名解析成 key 了，这里直接认 key；
     顺手也收中文全称 / 简称（PROVINCE_KEY 里两种都有），省得调用方漏一步。
     注意别再用「加省/加市后缀」去猜 —— 「广西省」不是省名，硬拼会撞上别的省。 */
  SC.chinaValues = function (values) {
    var out = {};
    for (var k in (values || {})) {
      var n = Number(values[k]) || 0;
      if (!n) continue;
      var raw = String(k).trim();
      if (!raw) continue;
      var id = SC.PROVINCE_KEY[raw] || raw;
      out[id] = (out[id] || 0) + n;
    }
    return out;
  };

  /* 从 path 的 <desc> 里读中文名（只读不改，<desc> 原样保留） */
  SC.chinaName = function (p) {
    var d = p.getElementsByTagName('desc')[0];
    if (!d) return '';
    var n = d.getElementsByTagName('name')[0];
    return n ? n.textContent : '';
  };

  /* opt: {values:{省份key: count}, height, onProvinceClick} */
  SC.china = function (box, opt) {
    var el = SC.pick(box);
    if (!el) return;
    opt = opt || {};
    var height = opt.height || 360;
    var byId = SC.chinaValues(opt.values);

    SC.clear(el);
    var wrap = SC.el('div', 'sc-wrap');
    var holder = SC.el('div', 'sc-plot');
    holder.style.height = height + 'px';
    wrap.appendChild(holder);
    el.appendChild(wrap);

    SC.loadChina().then(function (root) {
      if (!document.body.contains(wrap)) return;      /* 页面已经切走了 */
      var svg = root.cloneNode(true);                  /* 深拷贝，<desc> 原样带过来 */
      SC.attr(svg, {
        'class': 'sc-svg sc-china',
        preserveAspectRatio: 'xMidYMid meet',          /* 地图不能拉伸，否则投影会变形 */
        style: 'display:block;width:100%;height:' + height + 'px'
      });
      var max = 0, any = false, k;
      for (k in byId) {
        if (byId[k] > max) max = byId[k];
        if (byId[k] > 0) any = true;
      }
      var paths = svg.getElementsByTagName('path');
      for (var i = 0; i < paths.length; i++) {
        var p = paths[i], id = p.getAttribute('id');
        /* 没有 id 的 path 直接跳过（南海诸岛那个装饰组里只有 rect/polyline，
           根本没进这个循环，这里留着是给以后加图的兜底）。 */
        if (!id) continue;
        var v = byId[id];
        if (v == null || v <= 0) {
          p.setAttribute('fill', SC.BASE);
          p.removeAttribute('fill-opacity');
        } else {
          var col = SC.color(v, max);
          p.setAttribute('fill', col || 'var(--primary)');
          p.setAttribute('fill-opacity', String(SC.alpha(v, max)));
        }
        var tip = SC.svgEl('title');                   /* hover：省名 + 人数 */
        tip.textContent = (SC.chinaName(p) || id) + ' ' + SC.num(v || 0) + ' 人';
        p.appendChild(tip);
      }
      holder.innerHTML = '';
      holder.appendChild(svg);
      if (!any) SC.overlay(holder, opt.emptyText || '暂无数据');

      /* 悬停高亮：把当前省染成淡绿，离开时还原原色。
         淡绿不用色阶那套（那套按人数深浅），这里只要一个「看得见这省被选中」
         的信号 —— 固定的浅绿，谁悬停都一样明显。

         用 class 而不是直接改 fill 属性：CSS 规则的优先级高于 SVG 的
         presentation attribute，所以加 class 就生效、去掉 class 就自动
         回到原来的色值（那个色值是按人数算出来的，记在属性上）。 */
      var hovered = null;
      function highlight(p) {
        if (hovered === p) return;
        if (hovered) hovered.classList.remove('is-hover');
        hovered = p;
        p.classList.add('is-hover');
      }
      function restore() {
        if (!hovered) return;
        hovered.classList.remove('is-hover');
        hovered = null;
      }
      svg.addEventListener('mouseover', function (e) {
        var t = e.target;
        if (t && t.tagName && t.tagName.toLowerCase() === 'path'
            && t.getAttribute('id')) highlight(t);
      });
      /* mouseout 在「从一个省移到另一个省」时也会先触发一次（还原旧省），
         紧接着 mouseover 再高亮新的 —— 顺序对，不会闪。
         但 path 里的 <title>（原生 tooltip）算 path 的子节点，鼠标移到它
         上面也会冒出 mouseout，那时不能还原 —— 用 relatedTarget 判断
         「鼠标还在不在这个 path 里」。 */
      svg.addEventListener('mouseout', function (e) {
        var t = e.target;
        if (!t || !t.tagName || t.tagName.toLowerCase() !== 'path') return;
        var rel = e.relatedTarget;
        if (rel && t.contains && t.contains(rel)) return;   /* 还在本省内 */
        restore();
      });
      svg.addEventListener('mouseleave', restore);

      /* 点击省份：回调给页面（省份列表点行是同一个动作）。
         path 的 id 是拼音 key（zhejiang），回调时把中文省名一起带上。 */
      if (typeof opt.onProvinceClick === 'function') {
        svg.style.cursor = 'pointer';
        svg.addEventListener('click', function (e) {
          var t = e.target;
          if (!t || !t.tagName || t.tagName.toLowerCase() !== 'path') return;
          var id = t.getAttribute('id');
          if (!id) return;
          opt.onProvinceClick(SC.chinaName(t) || id, id);
        });
      }
    }).catch(function () {
      if (!document.body.contains(wrap)) return;
      SC.clear(el);
      SC.emptyInto(el, height, '地图加载失败');
    });
  };

  /* ---------------- 11. 数据表：色阶 / 名称反查也一起挂出来 ---------------- */

  SC.PROVINCE_KEY = __PROVINCE_KEY__;

  return SC;
})();
"""

STATS_JS = _STATS_JS_TMPL.replace(
    "__PROVINCE_KEY__", json.dumps(PROVINCE_KEY, ensure_ascii=False))
