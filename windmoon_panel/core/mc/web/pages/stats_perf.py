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

汇总表三列固定（30 天 / 7 天 / 24 小时），取接口 `numbers` 里的三档，
不随上方区间切换变化 —— 分段按钮只管曲线画多长。

4. **「实时」是 15 分钟窗口 + 5 秒轮询**。指标表本身一分钟一行，没有更细的
   颗粒度；这一档只是让当前这一分钟跟着桥上报告动起来。轮询带 `lite=1`，
   后端不重算三档汇总表，前端也保留上一次的表，不闪。
"""

from ..kit import JS_KIT, card, head, seg
from ..stats_kit import STATS_CSS, STATS_JS

_JS = r'''
(function () {
  'use strict';
''' + JS_KIT + r'''
  var root = document.getElementById('mc-root');
  if (!root) return;

  var API = {
    meta: '/api/mc/admin/stats/meta',
    perf: '/api/mc/admin/stats/performance'
  };

  /* 记住上次选的服务器，换页回来不用重选 */
  var SERVER_KEY = 'mc-stats-server';

  /* 每张小图的高度（px），交给 SC.line 的 opt.height */
  var CHART_H = 170;

  var state = { server: '', range: '30d' };

  /* 实时档：窗口由后端 range=realtime 决定（最近 15 分钟），前端定时重拉。
     指标本身一分钟一行，拉太勤不会多出新点；5 秒是让「当前这一分钟」跟着
     桥的上报走。轮询带 lite=1，三档汇总表不重算。 */
  var LIVE_MS = 5000;
  var liveTimer = null;
  /* 实时轮询连续失败时只弹一次错：5 秒一次的红色提示会盖满屏幕，
     等哪一轮成功再复位。 */
  var liveFail = false;

  /* ---------------- 格式化 ----------------
     null 与 0 必须分得清：0 是「真的是 0」，null 是「没采到」。
     所以判空用 isNum，别写 if (!v)。 */

  function isNum(v) {
    return v !== null && v !== undefined && v !== '' && isFinite(Number(v));
  }

  function f(v, digits, unit) {
    if (!isNum(v)) return '–';
    var n = Number(v);
    var s = digits ? n.toFixed(digits) : String(Math.round(n));
    return unit ? s + unit : s;
  }

  /* MB：超过 1024 换成 GB */
  function fmtMB(v) {
    if (!isNum(v)) return '–';
    var n = Number(v);
    if (Math.abs(n) >= 1024) {
      var g = n / 1024;
      return (Math.abs(g) >= 100 ? g.toFixed(0) : g.toFixed(1)) + 'GB';
    }
    return Math.round(n) + 'MB';
  }

  /* 秒 → 「3天4小时」 */
  function fmtSec(v) {
    if (!isNum(v)) return '–';
    var n = Math.max(0, Math.floor(Number(v)));
    if (n === 0) return '0秒';
    var d = Math.floor(n / 86400), h = Math.floor(n % 86400 / 3600);
    var m = Math.floor(n % 3600 / 60);
    if (d) return d + '天' + h + '小时';
    if (h) return h + '小时' + m + '分钟';
    if (m) return m + '分钟';
    return (n % 60) + '秒';
  }

  function pad2(n) { return (n < 10 ? '0' : '') + n; }

  /* x 轴刻度文案：一天以内的区间看钟点，长区间看月-日 */
  function axisLabel(ts, range) {
    var d = new Date(Number(ts) * 1000);
    if (isNaN(d.getTime())) return '';
    if (range === '24h' || range === '12h' || range === '1h' || range === 'realtime') {
      return pad2(d.getHours()) + ':' + pad2(d.getMinutes());
    }
    return pad2(d.getMonth() + 1) + '-' + pad2(d.getDate());
  }

  /* ---------------- 图表库可用性 ----------------
     SC 由 stats_kit.py 的 STATS_JS 提供。它要是没挂上（那文件还没生成/报错），
     这页不该整块炸掉，退化成一行提示。 */
  function scReady() {
    return typeof SC !== 'undefined' && SC && typeof SC.line === 'function';
  }

  /* ---------------- 「当前状态」数字网格 ---------------- */

  function tile(label, value, sub, extra) {
    return '<div style="border:1px solid var(--border);border-radius:10px;padding:11px 13px;' +
      'min-width:0">' +
      '<div class="text-xs muted">' + K.esc(label) + '</div>' +
      '<div style="font-size:19px;font-weight:600;line-height:1.35;margin-top:3px;word-break:break-all">' +
        value + '</div>' +
      (sub ? '<div class="hint">' + sub + '</div>' : '') +
      (extra || '') +
    '</div>';
  }

  function renderNow(n) {
    var box = document.getElementById('mc-perf-now');
    if (!box) return;
    n = n || {};

    /* 内存百分比条：上限缺失或为 0 时就只显示数字，不画条 */
    var pct = (isNum(n.ram_used) && isNum(n.ram_max) && Number(n.ram_max) > 0)
      ? Math.min(100, Number(n.ram_used) / Number(n.ram_max) * 100) : null;
    var barColor = pct == null ? 'var(--border)'
      : (pct >= 90 ? 'var(--danger)' : (pct >= 75 ? 'var(--warn)' : 'var(--primary)'));
    var memBar =
      '<div style="height:6px;border-radius:3px;background:var(--border);margin-top:7px;overflow:hidden">' +
        '<i style="display:block;height:100%;width:' + (pct == null ? 0 : pct.toFixed(1)) + '%;' +
          'background:' + barColor + '"></i>' +
      '</div>';

    box.innerHTML = '<div class="grid cols-auto" style="gap:12px">' +
      tile('已运行时长', K.esc(fmtSec(n.uptime))) +
      tile('当前在线', K.esc(f(n.online, 0, '人'))) +
      tile('历史最高在线', K.esc(f(n.max_players, 0, '人'))) +
      tile('TPS', K.esc(f(n.tps, 2))) +
      tile('CPU', K.esc(f(n.cpu, 1, '%'))) +
      tile('内存（已用 / 上限）', K.esc(fmtMB(n.ram_used) + ' / ' + fmtMB(n.ram_max)),
           pct == null ? '' : '占用 ' + pct.toFixed(1) + '%', memBar) +
      tile('磁盘剩余', K.esc(fmtMB(n.disk_free))) +
      tile('平均延迟', K.esc(f(n.ping_avg, 0, 'ms'))) +
      tile('CPU 温度', K.esc(f(n.cpu_temp, 1, '°C'))) +
    '</div>';
  }

  /* ---------------- 八张指标图 ----------------
     每张图：一个字段、一个单位、一种颜色。pick 返回 null 的点直接跳过，
     不补 0 —— 补 0 会把断线画成「掉到底」，那是两回事。
     数组顺序跟页面上摆的顺序一致（两列布局，一对一对看）。 */

  var CHARTS = [
    { id: 'players', title: '在线玩家', unit: '人', digits: 0, color: 'var(--primary)',
      pick: function (p) { return p.players; } },
    { id: 'ping', title: '平均延迟', unit: 'ms', digits: 0, color: 'var(--warn)',
      pick: function (p) { return p.ping_avg; } },
    { id: 'tps', title: 'TPS', unit: 'TPS', digits: 2, color: 'var(--ok)', max: 20,
      pick: function (p) { return p.tps; } },
    { id: 'mspt', title: 'MSPT', unit: 'ms', digits: 1, color: 'var(--warn)',
      pick: function (p) { return p.mspt; } },
    { id: 'cpu', title: 'CPU', unit: '%', digits: 1, color: 'var(--danger)', max: 100,
      pick: function (p) { return p.cpu; } },
    /* 温度不是所有平台都读得到：插件拿不到就不上报，这里 pick 返回 null，
       曲线断在那儿（不是画成 0 度）。 */
    { id: 'temp', title: 'CPU 温度', unit: '°C', digits: 1, color: 'var(--danger)',
      pick: function (p) { return p.cpu_temp; } },
    { id: 'ram', title: '内存占用', unit: 'MB', digits: 0, color: 'var(--primary)',
      pick: function (p) { return p.ram_used; } },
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
        /* 人数只能是整数：y 轴按整数步长走，别的指标（%、ms、MB）照旧 */
        yInt: c.digits === 0 && c.unit === '人',
        /* 标签跟点一一对应，中间跳过的空值不会把标签错位 */
        xLabels: pts.map(function (p) { return axisLabel(p.x, range); })
      };
      /* CPU 固定 0–100；TPS 原版上限 20 —— 但真出现更高的值也不裁掉 */
      if (c.id === 'cpu') opt.yMax = 100;
      if (c.id === 'tps') opt.yMax = maxY(pts, 20);
      SC.line(box, opt);
    }
  }

  /* ---------------- 汇总表 ----------------
     三列固定，取 numbers 的 30d / 7d / 24h。缺数据一律 null → 表里显示 –。 */

  var TABLE_ROWS = [
    { label: '平均在线',     key: 'players_avg',   fmt: function (v) { return f(v, 0); } },
    { label: '峰值在线',     key: 'players_max',   fmt: function (v) { return f(v, 0); } },
    { label: '平均 TPS',     key: 'tps_avg',       fmt: function (v) { return f(v, 2); } },
    { label: '最低 TPS',     key: 'tps_min',       fmt: function (v) { return f(v, 2); } },
    { label: '平均 CPU',     key: 'cpu_avg',       fmt: function (v) { return f(v, 1, '%'); } },
    { label: '最高 CPU',     key: 'cpu_max',       fmt: function (v) { return f(v, 1, '%'); } },
    { label: '平均内存',     key: 'ram_avg',       fmt: fmtMB },
    { label: '最高内存',     key: 'ram_max',       fmt: fmtMB },
    { label: '磁盘最低剩余', key: 'disk_free_min', fmt: fmtMB },
    { label: '平均延迟',     key: 'ping_avg',      fmt: function (v) { return f(v, 0, 'ms'); } },
    { label: '最高延迟',     key: 'ping_max',      fmt: function (v) { return f(v, 0, 'ms'); } },
    { label: '采样数',       key: 'samples',       fmt: function (v) { return f(v, 0); } },
    { label: '停机时长',     key: 'downtime',      fmt: fmtSec },
    { label: '低 TPS 时长（分钟）',  key: 'low_tps',       fmt: function (v) { return f(v, 0); } }
  ];

  var TABLE_COLS = [['30d', '30 天'], ['7d', '7 天'], ['24h', '24 小时']];

  function renderTable(numbers) {
    var box = document.getElementById('mc-perf-table');
    if (!box) return;
    numbers = numbers || {};

    var head_html = '<tr><th>指标</th>' + TABLE_COLS.map(function (c) {
      return '<th class="right">' + K.esc(c[1]) + '</th>';
    }).join('') + '</tr>';

    var body = TABLE_ROWS.map(function (r) {
      return '<tr><td>' + K.esc(r.label) + '</td>' + TABLE_COLS.map(function (c) {
        var bucket = numbers[c[0]] || {};
        return '<td class="right">' + K.esc(r.fmt(bucket[r.key])) + '</td>';
      }).join('') + '</tr>';
    }).join('');

    box.innerHTML = '<div class="table-wrap"><table class="table">' +
      '<thead>' + head_html + '</thead><tbody>' + body + '</tbody></table></div>';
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
      /* 实时轮询时后端不回 numbers，保留上次画好的汇总表 */
      if (d.numbers && d.numbers['24h']) renderTable(d.numbers);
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
    state.range = v || '30d';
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
    """一张小图的外壳：标题 + 单位 + 交给 SC.line 画的空盒子。"""
    return (
        '<div style="border:1px solid var(--border);border-radius:10px;padding:10px 12px;min-width:0">'
        '<div class="row between items-center" style="margin-bottom:4px;gap:8px">'
        '<b class="text-sm" style="min-width:0">%s</b>'
        '<span class="text-xs muted shrink-0">%s</span>'
        '</div>'
        '<div id="mc-chart-%s"></div>'
        '</div>' % (title, unit, cid)
    )


def get_html() -> str:
    # 页头：服务器选择器 + 区间分段按钮，两个都放右上角
    actions = (
        seg([("30d", "30 天"), ("7d", "7 天"), ("24h", "24 小时"),
               ("12h", "12 小时"), ("1h", "1 小时"), ("realtime", "实时")],
              "统计区间", on="30d", box_id="mc-perf-seg")
        + '<select class="input" id="stats-server" style="flex:none;width:170px" '
          'aria-label="服务器"></select>'
    )
    body = head("性能", "", actions=actions)

    # 1) 此刻的状态
    body += card("当前状态", "", icon="server", body_id="mc-perf-now")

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
        + _chart_box("ram", "内存占用", "MB")
        + _chart_box("disk", "磁盘剩余", "GB")
    )
    charts_body = '<div class="grid cols-2" style="gap:12px">%s</div>' % charts
    body += card("指标趋势", "", icon="bar-chart", body=charts_body)

    # 3) 三档区间汇总表
    body += card("性能表", "", icon="bar-chart", body_id="mc-perf-table")

    return '<div id="mc-root"><style>%s</style>%s<script>%s%s</script></div>' % (
        STATS_CSS, body, STATS_JS, _JS)
