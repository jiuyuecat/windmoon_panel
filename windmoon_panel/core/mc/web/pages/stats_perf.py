"""
性能页（服务器数据栏目）
=========================

把 `server_metric` 里「一分钟一条」的记录摊成八张独立小图，再加一张三档区间的
汇总表，最上面一排是此刻的实时状态。

三件事值得写下来：

1. **只画服务端真正上报的字段**。契约第 2 节 `series` 的一个点包含
   `{ts, players, tps, mspt, cpu, ram_used, disk_free, ping_avg}` —— MSPT 是
   桥 3.0 直接上报的 tick 耗时，不是拿 TPS 反算的。早期版本因为接口没带
   mspt，这里曾用 `1000/tps` 充数；现在 `stats.metric_series` 已经带出
   `mspt_avg`，不要再改回去。

2. **八个单位不合轴**。TPS 是 0–20 的计数、CPU 是百分比、内存/磁盘是 MB、
   延迟/MSPT 是 ms —— 混在一张图里，量纲大的那条会把别的压成一条贴着底的
   直线，比不看还糟。所以每张图一个指标、一个单位，2 列网格排开，窄屏自动落成 1 列。

3. **「全部服务器」的数是各服平均**（契约第 3 节）。这跟单服的数不是一回事
   儿，所以 `server=all` 时在图上方挂一句小字说明，切到具体服务器就藏起来。

4. **「实时」是 15 分钟窗口 + 5 秒轮询**。指标表本身一分钟一行，没有更细的
   颗粒度；这一档只是让当前这一分钟跟着桥上报告动起来。轮询带 `lite=1`，
   后端不重算曲线，前端画面不闪。

3.12.12 起「当前状态」卡去掉了外层卡片（数字直接平铺，跟在线活动页的
「此刻」同一套 .brief-item 样式），「性能表」整张卡删除 —— 顶部区间汇总
的数字在在线活动页的「活跃概况」表里已经有一份，两处重复。区间分段按钮
的顺序也改成按时间从短到长：实时 / 1 小时 / 12 小时 / 24 小时 / 7 天 / 30 天。
"""

from ..kit import JS_KIT, card, head, seg
from ..stats_kit import STATS_CSS, STATS_JS
from .skeleton import SKELETON_CSS, skel_brief, skel_lines
from .stats_common import common_js

_JS = r'''
(function () {
  'use strict';
''' + JS_KIT + common_js() + r'''
  var root = document.getElementById('mc-root');
  if (!root) return;

  /* 公共段注入了一个字符串版 API（玩家数据接口），这里按本页自己的接口表
     覆盖掉；SERVER_KEY 也来自公共段（和其他统计页记在同一个 localStorage key）。 */
  var API = {
    meta: '/api/mc/admin/stats/meta',
    perf: '/api/mc/admin/stats/performance'
  };

  /* 每张小图的高度（px），交给 SC.line 的 opt.height */
  var CHART_H = 170;

  var state = { server: '', range: '24h' };

  /* 实时档：窗口由后端 range=realtime 决定（最近 15 分钟），前端定时重拉。
     指标本身一分钟一行，拉太勤不会多出新点；5 秒是让「当前这一分钟」跟着
     桥的上报走。轮询带 lite=1，三档汇总表不重算。 */
  var LIVE_MS = 5000;
  var liveTimer = null;
  /* 实时轮询连续失败时只弹一次错：5 秒一次的红色提示会盖满屏幕，
     等哪一轮成功再复位。 */
  var liveFail = false;

  /* ---------------- 格式化 ----------------
     isNum / f / fmtSec / pad2 / axisLabel / scReady 这些公共件由
     stats_common 的 common_js() 注入（拼接在文件顶部），不再各抄一份。
     约定没变：null 与 0 必须分得清 —— 0 是「真的是 0」，null 是「没采到」，
     所以判空一律用 isNum，别写 if (!v)。 */

  /* 统一按 GB 显示（内存 / 磁盘）。后端给的是 MB，这里换算。
     一律 GB 是因为面板自己就吃几百 MB~几 GB，MB 单位没有可读性。 */
  function fmtGB(v) {
    if (!isNum(v)) return '–';
    var g = Number(v) / 1024;
    if (!isFinite(g)) return '–';
    return (Math.abs(g) >= 100 ? g.toFixed(1) : g.toFixed(2)) + 'GB';
  }

  /* ---------------- 「当前状态」数字网格 ----------------
     跟在线活动页的「此刻」一样：不套外层卡片，八个数字直接平铺在页面上
     （.brief-item，样式在 windmoon.css）。四列两行：
     已运行时长 / 近七天停机时长 / TPS / MSPT
     CPU / CPU 温度 / 内存占用 / 磁盘剩余 */

  function renderNow(n) {
    n = n || {};
    /* value 已经 K.esc 过，这里不能再转义一次 */
    briefTiles('mc-perf-now', [
      ['已运行时长', K.esc(fmtSec(n.uptime))],
      ['近七天停机时长', K.esc(fmtSec(n.downtime_7d))],
      ['TPS', K.esc(f(n.tps, 2))],
      ['MSPT', K.esc(f(n.mspt, 1, 'ms'))],
      ['CPU', K.esc(f(n.cpu, 1, '%'))],
      ['CPU 温度', K.esc(f(n.cpu_temp, 1, '°C'))],
      ['内存占用', K.esc(fmtGB(n.ram_used) + ' / ' + fmtGB(n.ram_max))],
      ['磁盘剩余', K.esc(fmtGB(n.disk_free))]
    ], 4);
  }

  /* ---------------- 八张指标图 ----------------
     每张图：一个字段、一个单位、一种颜色。pick 返回 null 的点直接跳过，
     不补 0 —— 补 0 会把断线画成「掉到底」，那是两回事。
     数组顺序跟页面上摆的顺序一致（两列布局，一对一对看）。

     「在线玩家」「平均延迟」是例外（keepZero）：服务器没人时，这两样本来就
     是 0，不是「没数据」。旧口径把这类点跳过（null），线就断在那儿，
     图上留一大片空白，看着像面板坏了 —— 现在没人就画 0，线贴着底一直连着，
     「服务器还活着、就是没人」一眼看得出来。

     **图上画 0 ≠ 统计当 0。** 延迟缺失一律只发生在「没测到」的时候
     （服务器上没人，玩家客户端也就没延迟可报）。这里填 0 只是为了让线
     连着好看；真正的平均延迟由后端算 —— 那边的口径是**排除缺失**
     （`_avg` 只对非 None 求平均，_player_rows_merged / _province_buckets
     同理），页面上的「平均延迟 / 最小 / 最大」数字和地理位置页的省份
     平均延迟都不会把缺失算进去。 */
  var CHARTS = [
    { id: 'players', title: '在线玩家', unit: '人', digits: 0, color: 'var(--primary)',
      keepZero: true,
      pick: function (p) { return Number(p.players) || 0; } },
    { id: 'ping', title: '平均延迟', unit: 'ms', digits: 0, color: 'var(--warn)',
      keepZero: true,
      pick: function (p) { return isNum(p.ping_avg) ? Number(p.ping_avg) : 0; } },
    { id: 'tps', title: 'TPS', unit: 'TPS', digits: 2, color: 'var(--ok)',
      pick: function (p) { return p.tps; } },
    { id: 'mspt', title: 'MSPT', unit: 'ms', digits: 1, color: 'var(--warn)',
      pick: function (p) { return p.mspt; } },
    { id: 'cpu', title: 'CPU', unit: '%', digits: 1, color: 'var(--danger)',
      pick: function (p) { return p.cpu; } },
    /* 温度不是所有平台都读得到：插件拿不到就不上报，这里 pick 返回 null，
       曲线断在那儿（不是画成 0 度）。 */
    { id: 'temp', title: 'CPU 温度', unit: '°C', digits: 1, color: 'var(--danger)',
      pick: function (p) { return p.cpu_temp; } },
    /* 内存 / 磁盘一律 GB（后端给的是 MB，这里换算） */
    { id: 'ram', title: '内存占用', unit: 'GB', digits: 2, color: 'var(--primary)',
      pick: function (p) { return isNum(p.ram_used) ? Number(p.ram_used) / 1024 : null; } },
    { id: 'disk', title: '磁盘剩余', unit: 'GB', digits: 1, color: 'var(--muted)',
      pick: function (p) { return isNum(p.disk_free) ? Number(p.disk_free) / 1024 : null; } }
  ];

  function pointsOf(series, pick, digits) {
    var out = [];
    for (var i = 0; i < series.length; i++) {
      var y = pick(series[i] || {});
      if (!isNum(y)) continue;
      var v = Number(y);
      out.push({ x: Number(series[i].ts), y: digits ? Number(v.toFixed(digits)) : v });
    }
    return out;
  }

  function maxY(pts, fallback) {
    var m = null;
    for (var i = 0; i < pts.length; i++) if (m === null || pts[i].y > m) m = pts[i].y;
    return m === null ? fallback : Math.max(fallback, m);
  }

  function drawCharts(d, range) {
    var series = (d && d.series) || [];
    var ready = scReady();
    for (var i = 0; i < CHARTS.length; i++) {
      var c = CHARTS[i];
      var box = document.getElementById('mc-chart-' + c.id);
      if (!box) continue;
      if (!ready) {
        box.innerHTML = '<p class="text-sm muted" style="padding:18px 0;text-align:center">' +
          '图表库没加载，这里是原始数据：' + K.esc(c.title) + '</p>';
        continue;
      }
      var pts = pointsOf(series, c.pick, c.digits);
      var opt = {
        series: [{ name: c.title, points: pts, color: c.color }],
        unit: c.unit,
        height: CHART_H,
        yTicks: 4,
        /* 全 0 也画线（在线玩家 / 平均延迟那种「没人就是 0」的指标） */
        keepZero: !!c.keepZero,
        /* 停机几天的空档要断开：线从 0 直连到 5，看着像在线人数慢慢涨上去了。
           间隔超过「正常间隔 × 3」就断开（分钟档 3 分钟、小时档 3 小时、
           天档 3 天），中间那段服务器是关着的。 */
        gapFactor: 3,
        /* 人数只能是整数：y 轴按整数步长走，别的指标（%、ms、MB）照旧。
           keepZero 的两张图全是 0 时上限会算成 0，走整数轴才不会出现
           「0.5ms」这种小数刻度。 */
        yInt: c.keepZero || (c.digits === 0 && c.unit === '人'),
        /* 标签跟点一一对应，中间跳过的空值不会把标签错位 */
        xLabels: pts.map(function (p) { return axisLabel(p.x, range); })
      };
      /* CPU 固定 0–100；TPS 原版上限 20 —— 但真出现更高的值也不裁掉 */
      if (c.id === 'cpu') opt.yMax = 100;
      if (c.id === 'tps') opt.yMax = maxY(pts, 20);
      SC.line(box, opt);
    }
  }

  /* ---------------- 服务器选择器 ---------------- */

  /* 性能页只能选单台：每台服的 TPS/CPU/内存本来就不是一个量级，
     取平均出来的曲线没有意义，所以这里不放「全部服务器」。 */
  function fillServers(servers) {
    var sel = document.getElementById('stats-server');
    if (!sel) return;
    servers = servers || [];
    if (!servers.length) {
      sel.innerHTML = '<option value="">暂无服务器</option>';
      return;
    }
    sel.innerHTML = servers.map(function (s) {
      return '<option value="' + K.esc(s.id) + '">' + K.esc(s.name || s.id) + '</option>';
    }).join('');

    /* 上次选的那台可能已经删了，回落到第一台 */
    var exists = false;
    for (var i = 0; i < servers.length; i++) {
      if (String(servers[i].id) === String(state.server)) { exists = true; break; }
    }
    if (!exists) state.server = String(servers[0].id);
    sel.value = state.server;

    sel.addEventListener('change', function () {
      state.server = sel.value || String(servers[0].id);
      try { localStorage.setItem(SERVER_KEY, state.server); } catch (e) {}
      load();
    });
  }

  /* ---------------- 取数 ---------------- */

  function stopLive() {
    if (liveTimer) { clearTimeout(liveTimer); liveTimer = null; }
  }

  /* 实时档：上一轮请求结束才排下一轮，慢的时候不会堆请求 */
  function scheduleLive() {
    stopLive();
    if (state.range !== 'realtime' || !K.page()) return;
    liveTimer = setTimeout(function () {
      liveTimer = null;
      if (!K.page()) return;
      if (document.hidden) { scheduleLive(); return; }
      load(true);
    }, LIVE_MS);
  }

  function load(lite) {
    /* 还没选到具体服务器就先不发请求：性能页不接受「全部」，
       传空后端会按全部汇总，出来的数是各服平均，没有意义。 */
    if (!state.server) return Promise.resolve();
    stopLive();
    return K.get(API.perf, {
      server: state.server,
      range: state.range,
      lite: lite ? 1 : ''
    }).then(function (res) {
      if (!K.page()) return;
      if (!res.ok) {
        /* 失败不动画面：上一次的图还留在那儿，比清空有用。
           实时轮询失败不反复弹同一个错，等下一轮自己恢复。 */
        if (!lite || !liveFail) WM.toast(res.message || '性能数据读取失败', 'danger');
        liveFail = true;
        return;
      }
      liveFail = false;
      var d = res.data || {};
      renderNow(d.now);
      drawCharts(d, state.range);
    }).catch(function (err) {
      if (!lite || !liveFail) {
        WM.toast((err && err.message) || '性能数据读取失败', 'danger');
      }
      liveFail = true;
    }).then(function () {
      scheduleLive();
    });
  }

  /* ---------------- 启动 ---------------- */

  try {
    var saved = localStorage.getItem(SERVER_KEY);
    if (saved && saved !== 'all') state.server = saved;
  } catch (e) {}
  K.segs('mc-perf-seg', function (v) {
    state.range = v || '24h';
    load();
  });

  /* 切回标签页时立刻补一次，别等定时器 */
  function onVisibility() {
    if (!document.hidden && state.range === 'realtime') load();
  }
  document.addEventListener('visibilitychange', onVisibility);
  WM.onPageCleanup(function () {
    stopLive();
    document.removeEventListener('visibilitychange', onVisibility);
  });

  K.get(API.meta).then(function (res) {
    if (!K.page()) return;
    if (!res.ok) {
      WM.toast(res.message || '服务器列表读取失败', 'danger');
    } else {
      fillServers((res.data || {}).servers);
    }
    return load();
  }).catch(function (err) {
    if (K.page()) WM.toast((err && err.message) || '服务器列表读取失败', 'danger');
    load();
  });
})();
'''


def _chart_box(cid: str, title: str, unit: str) -> str:
    """一张小图的外壳：标题 + 单位 + 交给 SC.line 画的空盒子。

    盒子里先摆骨架占位 —— 图是折线，数据到位前是空的，占位让那一帧
    看得出「正在加载」。SC.line 画图时会清空容器，占位自动被替换掉。
    """
    return (
        '<div style="border:1px solid var(--border);border-radius:10px;padding:10px 12px;min-width:0">'
        '<div class="row between items-center" style="margin-bottom:4px;gap:8px">'
        '<b class="text-sm" style="min-width:0">%s</b>'
        '<span class="text-xs muted shrink-0">%s</span>'
        '</div>'
        '<div id="mc-chart-%s">%s</div>'
        '</div>' % (title, unit, cid, skel_lines(200))
    )


def get_html() -> str:
    # 页头：服务器选择器 + 区间分段按钮，两个都放右上角
    actions = (
        # 顺序按时间从短到长：实时 → 1 小时 → 12 小时 → 24 小时 → 7 天 → 30 天
        seg([("realtime", "实时"), ("1h", "1 小时"), ("12h", "12 小时"),
               ("24h", "24 小时"), ("7d", "7 天"), ("30d", "30 天")],
              "统计区间", on="24h", box_id="mc-perf-seg")
        + '<select class="input" id="stats-server" style="flex:none;width:170px" '
          'aria-label="服务器"></select>'
    )
    body = head("性能", "", actions=actions)

    # 1) 此刻的状态：不套卡片，八个数字直接平铺（.brief-item）
    body += ('<div id="mc-perf-now" style="margin-bottom:16px">'
             + skel_brief(8, 4) + '</div>')

    # 2) 八张独立小图：一张图一个单位，别混轴；顺序按「对儿」排，见 CHARTS 上方的注释
    # 两列布局，按对儿排：人数和延迟（体验）、MSPT 和 TPS（tick）、
    # CPU 和温度（同一个东西的负载和热度）、内存和磁盘（容量）压在最底下
    charts = (
        _chart_box("players", "在线玩家", "人")
        + _chart_box("ping", "平均延迟", "ms")
        + _chart_box("tps", "TPS", "TPS")
        + _chart_box("mspt", "MSPT", "ms")
        + _chart_box("cpu", "CPU", "%")
        + _chart_box("temp", "CPU 温度", "°C")
        + _chart_box("ram", "内存占用", "GB")
        + _chart_box("disk", "磁盘剩余", "GB")
    )
    charts_body = '<div class="grid cols-2" style="gap:12px">%s</div>' % charts
    body += card("指标趋势", "", icon="bar-chart", body=charts_body)

    # 3) 三档区间汇总表

    return '<div id="mc-root"><style>%s%s</style>%s<script>%s%s</script></div>' % (
        SKELETON_CSS, STATS_CSS, body, STATS_JS, _JS)
