"""
玩家数据页（服务器数据栏目）
============================

五个 tab，共用顶部一个服务器选择器：玩家概况 / 玩家留存 / 玩家列表 / 进服地址 / 地理位置。
接口都是 `/api/mc/admin/stats/players`，靠 `tab=` 区分形状（契约第 2 节）。

几件值得写下来的事：

1. **留存曲线在前端分桶**。接口给的是玩家明细 `players:[{uuid,name,register,
   last_seen,...}]`，没有预聚合的留存矩阵。所以这里按 `register` 落在哪一周把玩家
   分桶（周一为一周之始），再对每个注册周算「第 N 周还有登录的比例」。

   判定口径：`last_seen` 落在「注册周 + N 周」这一周之内才算第 N 周活跃。用
   `last_seen >= 该周起点` 会把「注册当天就再没上线」的人也算成后面每周都活跃 ——
   那是错的，所以必须双边夹紧。

   未来周不画（周还没过完就画会掉成 0，看着像留存崩了），只画单桶 ≥ 6 人的注册周，
   人太少的桶百分比就是噪声。

2. **图型选折线而不是柱**。横轴是「注册后第几周」这种连续序号，且要同时容纳多个
   注册周的多条曲线 —— 折线既能一条一条叠着比较「不同时期的注册玩家留存变好了还是
   变差了」，又不会被并排柱子挤成一片。柱子更适合横轴是互不相关的分类。

3. **进服地址是稀疏字典**。`series[i].addresses` 只含当天出现过的地址，直接
   `map` 出来长度对不齐。必须先按 `addresses`（已降序的地址名数组）补成完整矩阵，
   缺的填 0。

4. **地理库没装 ≠ 没有玩家**。`meta.geo_ready === false` 时显示「地理库下载中 /
   未安装」，绝不能落到空态里说「暂无数据」，那会让人以为服务器没人玩。

5. **null 和 0 分得清**。判空统一走 `isNum()`，0 显示 0，null 显示「–」。
"""

from ..kit import JS_KIT, card, head, search_box, seg
from ..stats_kit import STATS_CSS, STATS_JS

_JS = r'''
(function () {
  'use strict';
''' + JS_KIT + r'''
  var root = document.getElementById('mc-root');
  if (!root) return;

  var API = '/api/mc/admin/stats/players';
  var META_API = '/api/mc/admin/stats/meta';
  var SERVER_KEY = 'mc-stats-server';

  /* 分组颜色：SC.COLORS 可能还没挂上，留一组 CSS 变量兜底 */
  var GROUP_COLORS = ['var(--muted)', 'var(--info)', 'var(--warn)', 'var(--ok)', 'var(--primary)'];

  var state = { server: 'all', tab: 'base', meta: null, list: null };
  var views = {};

  /* ================= 格式化：null 与 0 必须分得清 ================= */

  function isNum(v) {
    return v !== null && v !== undefined && v !== '' && isFinite(Number(v));
  }

  /* 数字：null / NaN → 「–」，0 老老实实显示 0 */
  function f(v, digits, unit) {
    if (!isNum(v)) return '–';
    var n = Number(v);
    var s = digits ? n.toFixed(digits) : String(Math.round(n));
    return unit ? s + unit : s;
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

  /* 比率：接受 0.625 或 62.5 两种写法，一律显示成「62.5%」 */
  function fmtPct(v) {
    if (!isNum(v)) return '–';
    var n = Number(v);
    if (n > 0 && n <= 1) n = n * 100;
    return (Math.abs(n) >= 100 ? n.toFixed(0) : n.toFixed(1)) + '%';
  }

  /* unix 秒 → 本地时间；0 和 null 都当没有 */
  function fmtTs(v, withTime) {
    if (!isNum(v) || Number(v) <= 0) return '–';
    var d = new Date(Number(v) * 1000);
    if (isNaN(d.getTime())) return '–';
    function p2(n) { return (n < 10 ? '0' : '') + n; }
    var s = d.getFullYear() + '-' + p2(d.getMonth() + 1) + '-' + p2(d.getDate());
    if (withTime === false) return s;
    return s + ' ' + p2(d.getHours()) + ':' + p2(d.getMinutes());
  }

  function fmtIp(v) {
    if (v === null || v === undefined || v === '') return '–';
    return String(v);
  }

  /* 游戏名空着时别显示成空白，给个占位 */
  function nameOf(p) {
    var n = p && p.name;
    if (n === null || n === undefined || String(n).trim() === '') return '（未知玩家）';
    return String(n);
  }

  /* ================= 小表格 / 空态 ================= */

  function tableBox(headers, rows, align) {
    if (!rows || !rows.length) {
      return '<p class="text-sm muted" style="padding:14px 0;text-align:center">暂无数据</p>';
    }
    var th = headers.map(function (h, i) {
      return '<th' + ((align || [])[i] === 'right' ? ' class="right"' : '') + '>' + K.esc(h) + '</th>';
    }).join('');
    return '<div class="table-wrap"><table class="table"><thead><tr>' + th + '</tr></thead>' +
           '<tbody>' + rows.join('') + '</tbody></table></div>';
  }

  function cell(v, align) {
    return '<td' + (align === 'right' ? ' class="right"' : '') + '>' + v + '</td>';
  }

  function emptyBox(text) {
    return '<p class="text-sm muted" style="padding:20px 0;text-align:center">' + K.esc(text) + '</p>';
  }

  /* 图表库没挂上（stats_kit.py 还没落地 / 报错）时退化成一行提示，别整块炸 */
  function scReady() {
    return typeof SC !== 'undefined' && SC && typeof SC.line === 'function';
  }

  /* ================= 服务器选择器 ================= */

  function fillServers(servers) {
    var sel = document.getElementById('stats-server');
    if (!sel) return;
    servers = servers || [];
    sel.innerHTML = '<option value="all">全部服务器</option>' + servers.map(function (s) {
      return '<option value="' + K.esc(s.id) + '">' + K.esc(s.name || s.id) + '</option>';
    }).join('');

    /* 上次选的服可能已经被删了，回落到「全部服务器」 */
    var exists = false;
    for (var i = 0; i < servers.length; i++) {
      if (String(servers[i].id) === String(state.server)) { exists = true; break; }
    }
    if (state.server !== 'all' && !exists) state.server = 'all';
    sel.value = state.server;

    sel.addEventListener('change', function () {
      state.server = sel.value || 'all';
      try { localStorage.setItem(SERVER_KEY, state.server); } catch (e) {}
      loadTab(state.tab, true);
    });
  }

  /* ================= tab 记忆与切换 ================= */

  var TABS = ['base', 'retention', 'sessions', 'list', 'joinaddr', 'geo'];

  /* tab 记在 localStorage，不占 location.hash —— 面板外壳用 hash 记「打开的是哪一页」，
     这里再写 hash 会被外壳的 hashchange 当成页面名，跳到一个不存在的页面去。 */
  var TAB_KEY = 'mc-stats-tab';

  function savedTab() {
    try {
      var t = localStorage.getItem(TAB_KEY);
      return (t && TABS.indexOf(t) >= 0) ? t : null;
    } catch (e) { return null; }
  }

  /* 只切显示，不动已画好的内容 —— 切回来还是刚才那份画面 */
  function paintTab(t) {
    for (var i = 0; i < TABS.length; i++) {
      var el = document.getElementById('mc-stats-panel-' + TABS[i]);
      if (el) el.hidden = (TABS[i] !== t);
    }
    /* 高亮跟着状态走：从 localStorage 恢复的 tab 也要点亮对应的按钮 */
    var host = document.getElementById('mc-stats-tabs');
    if (host) {
      var btns = host.querySelectorAll('[data-seg]');
      for (var j = 0; j < btns.length; j++) {
        if (btns[j].dataset.seg === t) btns[j].classList.add('on');
        else btns[j].classList.remove('on');
      }
    }
  }

  function setTab(t) {
    state.tab = (TABS.indexOf(t) < 0) ? 'base' : t;
    try { localStorage.setItem(TAB_KEY, state.tab); } catch (e) {}
    paintTab(state.tab);
    loadTab(state.tab, false);
  }

  /* ================= 各 tab 的加载 ================= */

  function loadTab(t, force) {
    var v = views[t];
    if (!v) return Promise.resolve();
    if (v.done && !force) return Promise.resolve();   /* 已经画过就留着，切回来不重请求 */
    return v.load();
  }

  /* 统一的失败处理：提示一句，画面保持原样，绝不清成白屏 */
  function failed(tag, res) {
    if (!K.page()) return;
    WM.toast((res && res.message) || (tag + '读取失败'), 'danger');
  }

  /* ================= 通用数字格子 ================= */

  function tile(label, value, sub) {
    return '<div style="border:1px solid var(--border);border-radius:10px;padding:11px 13px;min-width:0">' +
      '<div class="text-xs muted">' + K.esc(label) + '</div>' +
      '<div style="font-size:19px;font-weight:600;line-height:1.35;margin-top:3px;word-break:break-all">' +
        K.esc(value) + '</div>' +
      (sub ? '<div class="hint">' + K.esc(sub) + '</div>' : '') +
    '</div>';
  }

  /* 分组徽章：只用在 windmoon.css 里真实存在的变体（badge--ok/warn/danger/info/primary），
     不存在的类名写了也是白写。顺序按 stats.ACTIVITY_GROUPS 固定。 */
  var GROUP_KIND = ['', 'info', 'warn', 'ok', 'primary'];

  function badgeKind(i) {
    return GROUP_KIND[i] === undefined ? '' : GROUP_KIND[i];
  }

  function groupBadge(label, idx) {
    var i = isNum(idx) ? Number(idx) : -1;
    return K.badge(label == null ? '未知' : label, badgeKind(i));
  }

  /* ================= 1. base 玩家概况 ================= */

  /* 五档分组的显示名。接口的 `groups` 优先，没给就按契约第 2 节写死。 */
  function groupLabels(d) {
    var g = d.groups;
    if (Object.prototype.toString.call(g) === '[object Array]' && g.length) return g;
    return ['不活跃', '偶尔上线', '经常上线', '活跃', '非常活跃'];
  }

  function groupColor(i) {
    var pal = (typeof SC !== 'undefined' && SC && SC.COLORS && SC.COLORS.length)
      ? SC.COLORS : GROUP_COLORS;
    return pal[i % pal.length];
  }

  /* development 可能是 [{week, groups}]，也可能是 {周: {组: 人数}}，两种都吃。
     横轴只留「月-日」：8 个完整日期在窄图里会挤成一排看不清。 */
  function shortWeek(v) {
    var s = String(v == null ? '' : v);
    var m = s.match(/^\d{4}-(\d{2}-\d{2})/);
    return m ? m[1] : s;
  }

  function splitDevelopment(dev) {
    var labels = [], rows = [];
    if (!dev) return { labels: labels, rows: rows };
    if (Object.prototype.toString.call(dev) === '[object Array]') {
      for (var i = 0; i < dev.length; i++) {
        var it = dev[i] || {};
        labels.push(shortWeek(it.week));
        rows.push(it.groups || {});
      }
    } else {
      for (var wk in dev) {
        labels.push(shortWeek(wk));
        rows.push(dev[wk] || {});
      }
    }
    /* 数据从新库开始记时，前面几周全是 0：裁掉开头这些空周，
       否则柱子全挤在右半边。中间的 0 保留（那周真没人）。 */
    var first = 0;
    while (first < rows.length - 1) {
      var total = 0;
      for (var gi in rows[first]) total += Number(rows[first][gi]) || 0;
      if (total > 0) break;
      first++;
    }
    return { labels: labels.slice(first), rows: rows.slice(first) };
  }

  /* 图上按「非常活跃 → 不活跃」排：越活跃越靠前，和图例顺序一致 */
  function reversedIdx(n) {
    var out = [];
    for (var i = n - 1; i >= 0; i--) out.push(i);
    return out;
  }

  function drawBase(d) {
    var labels = groupLabels(d);
    var order = reversedIdx(labels.length);

    /* 玩家发展：每条线一个分组，横轴是周。折线能直接比「不同分组的人数
       各自怎么走」，堆叠柱只能看出总量。 */
    var box = document.getElementById('mc-base-dev');
    if (box) {
      if (!scReady()) {
        box.innerHTML = emptyBox('图表库没加载');
      } else {
        var sp = splitDevelopment(d.development);
        var series = [];
        for (var oi = 0; oi < order.length; oi++) {
          var gi = order[oi];
          var pts = [];
          for (var ri = 0; ri < sp.rows.length; ri++) {
            var g = sp.rows[ri][String(gi)];
            pts.push({ x: ri, y: isNum(g) ? Number(g) : 0 });
          }
          series.push({ name: String(labels[gi]), points: pts, color: groupColor(gi) });
        }
        SC.line(box, {
          series: series,
          unit: '人',
          height: 260,
          yTicks: 4,
          yInt: true,
          xLabels: sp.labels
        });
      }
    }

    /* 当前玩家数：各分组此刻多少人。横条列表比饼图好读 —— 五档的数值
       直接写在条尾，不用在扇形上估角度；分组名也不会被挤成竖排。 */
    var pbox = document.getElementById('mc-base-pie');
    if (pbox) {
      var cur = d.current || {};
      var total = 0, ci;
      for (ci = 0; ci < labels.length; ci++) {
        var tv = cur[String(ci)];
        if (isNum(tv)) total += Number(tv);
      }
      var maxv = 0;
      for (ci = 0; ci < labels.length; ci++) {
        var mv = cur[String(ci)];
        if (isNum(mv) && Number(mv) > maxv) maxv = Number(mv);
      }
      var rowsHtml = '';
      for (ci = 0; ci < order.length; ci++) {
        var gi2 = order[ci];
        var v2 = cur[String(gi2)];
        var n2 = isNum(v2) ? Number(v2) : 0;
        var pct = total ? (n2 / total * 100) : 0;
        var w = maxv ? (n2 / maxv * 100) : 0;
        rowsHtml +=
          '<div class="row items-center gap-2" style="padding:7px 0;border-top:1px solid var(--border)">' +
            '<span class="text-sm" style="width:74px;flex:none">' + K.esc(String(labels[gi2])) + '</span>' +
            '<span style="flex:1 1 auto;height:8px;border-radius:4px;background:var(--border);overflow:hidden">' +
              '<i style="display:block;height:100%;width:' + w.toFixed(1) + '%;background:' +
                groupColor(gi2) + '"></i>' +
            '</span>' +
            '<b class="text-sm" style="width:38px;flex:none;text-align:right">' + K.esc(f(n2, 0)) + '</b>' +
            '<span class="hint" style="width:48px;flex:none;text-align:right">' +
              K.esc(pct.toFixed(1) + '%') + '</span>' +
          '</div>';
      }
      pbox.innerHTML = rowsHtml
        ? ('<div style="padding:2px 0 4px">' + rowsHtml + '</div>')
        : emptyBox('还没有玩家');
    }

    var tbox = document.getElementById('mc-base-trends');
    if (tbox) {
      var t = d.trends || {};
      tbox.innerHTML = '<div class="grid cols-auto" style="gap:12px">' +
        tile('玩家总数', f(t.total, 0), '去重后的历史玩家数') +
        tile('活跃玩家', f(t.regular, 0), '活跃指数 ≥ 2') +
        tile('人均游戏时长', fmtSec(t.playtime_avg), '全部玩家平均') +
        tile('挂机占比', fmtPct(t.afk_pct), '挂机时长占比') +
        tile('活跃玩家人均游戏时长', fmtSec(t.regular_playtime_avg), '只算活跃玩家') +
        tile('活跃玩家挂机占比', fmtPct(t.regular_afk_pct), '只算活跃玩家') +
      '</div>';
    }

    var ibox = document.getElementById('mc-base-insights');
    if (ibox) {
      var ins = d.insights || {};
      ibox.innerHTML = '<div class="grid cols-auto" style="gap:12px">' +
        tile('新玩家转为活跃玩家', f(ins.new_to_regular, 0), '注册后活跃度达标的人数') +
        tile('活跃玩家转为不活跃', f(ins.regular_to_inactive, 0), '曾经活跃、现在掉出活跃档') +
      '</div>';
    }
  }

  /* ================= 2. retention 玩家留存 =================
     前端分桶：register 落在哪一周，就是哪个「注册周」；
     第 N 周留存 = 该周注册的人里，last_seen 落在「注册周 + N 周」这一周之内的比例。 */

  var WEEK = 604800;

  /* 本地时区的周一 00:00 当成一周之始，跟面板别处按本地时区分桶保持一致 */
  function weekStart(ts) {
    var d = new Date(Number(ts) * 1000);
    if (isNaN(d.getTime())) return null;
    d.setHours(0, 0, 0, 0);
    var wd = (d.getDay() + 6) % 7;          /* 周一=0 … 周日=6 */
    d.setDate(d.getDate() - wd);
    return Math.floor(d.getTime() / 1000);
  }

  function fmtDay(ts) {
    return fmtTs(ts, false);
  }

  function buildRetention(players) {
    players = players || [];
    var now = Math.floor(Date.now() / 1000);
    var curWeek = weekStart(now);
    var buckets = {}, order = [];
    var i, p;

    for (i = 0; i < players.length; i++) {
      p = players[i] || {};
      var reg = Number(p.register);
      if (!isNum(reg) || reg <= 0) continue;
      var ws = weekStart(reg);
      if (ws === null) continue;
      if (!buckets[ws]) {
        buckets[ws] = { start: ws, members: [], known: 0, unknown: 0 };
        order.push(ws);
      }
      buckets[ws].members.push({
        uuid: p.uuid || '',
        name: nameOf(p),
        register: reg,
        last_seen: isNum(p.last_seen) ? Number(p.last_seen) : null,
        playtime: isNum(p.playtime) ? Number(p.playtime) : null,
        join_address: p.join_address,
        country: p.country
      });
      if (isNum(p.last_seen) && Number(p.last_seen) > 0) buckets[ws].known++;
      else buckets[ws].unknown++;
    }
    order.sort(function (a, b) { return a - b; });

    /* 人数太少的注册周不画：3 个人里走一个就是 33 个百分点的跳变，纯噪声。
       全都不达标（新服/新库）时退回「最近 12 周」，至少让人看见点什么。 */
    var MIN_COHORT = 6, MAX_SERIES = 8;
    var solid = order.filter(function (ws) { return buckets[ws].members.length >= MIN_COHORT; });
    var noisy = false;
    if (!solid.length) { solid = order.slice(-12); noisy = true; }
    /* 最多 8 条线：再多就成一团毛线，横轴也不可能对得齐 */
    var tooMany = solid.length > MAX_SERIES;
    var shown = tooMany ? solid.slice(-MAX_SERIES) : solid;
    var maxN = 0;
    var cohorts = [], series = [];

    for (i = 0; i < shown.length; i++) {
      var b = buckets[shown[i]];
      var n = curWeek === null ? 0 : Math.round((curWeek - b.start) / WEEK);
      if (n < 0) n = 0;
      if (n > maxN) maxN = n;

      /* 本周还没过完的第 0 周不算留存，其它周逐周数。
         lw = 这个桶里最晚一次 last_seen 落在第几周（0 起步，别拿人数当初始值）。 */
      var lw = 0;
      for (var m = 0; m < b.members.length; m++) {
        var ls = b.members[m].last_seen;
        var wn = (ls === null) ? -1 : Math.floor((ls - b.start) / WEEK);
        b.members[m]._wn = wn;
        if (ls !== null && wn > lw) lw = wn;
      }
      b.lw = lw;
      cohorts.push(b);
    }
    /* 所有人一起画时，横轴长度取各桶最大值 */
    for (i = 0; i < cohorts.length; i++) if (cohorts[i].lw > maxN) maxN = cohorts[i].lw;
    if (maxN > 26) maxN = 26;                                        /* 半年以上就不铺了 */

    for (i = 0; i < cohorts.length; i++) {
      var c = cohorts[i];
      var color = groupColor(i);
      var pts = [];
      for (var w = 0; w <= Math.min(maxN, c.lw); w++) {
        var hit = 0;
        for (var k = 0; k < c.members.length; k++) if (c.members[k]._wn === w) hit++;
        if (!c.members.length) continue;
        pts.push({ x: w, y: Number((hit / c.members.length * 100).toFixed(1)) });
      }
      series.push({ name: fmtDay(c.start) + '起（' + c.members.length + '人）', points: pts, color: color });
    }

    return {
      cohorts: buckets, order: order, shown: shown, series: series,
      maxN: maxN, tooMany: tooMany, noisy: noisy, total: players.length
    };
  }

  function drawRetention(d) {
    var sbox = document.getElementById('mc-retention-sum');
    if (sbox) {
      var t = d.trends || {};
      sbox.innerHTML = '<div class="grid cols-auto" style="gap:12px">' +
        tile('玩家总数', f(d.total, 0), '记录总数') +
        tile('注册周数', f(d.order.length, 0), d.tooMany ? '图上只画最近 12 周' : '全部画在图上') +
        tile('观察周数', f(d.maxN, 0), '注册后第几周') +
        tile('活跃玩家人均游戏时长', fmtSec(t.regular_playtime_avg), '同期趋势值') +
      '</div>';
    }

    var cbox = document.getElementById('mc-retention-chart');
    if (cbox) {
      if (!scReady()) {
        cbox.innerHTML = emptyBox('图表库没加载');
      } else if (!d.series.length) {
        cbox.innerHTML = emptyBox('这段时间还没有可用的注册记录');
      } else {
        SC.line(cbox, {
          series: d.series,
          unit: '%',
          height: 260,
          yMax: 100,
          yTicks: 4,
          xLabels: (function () {
            var out = [];
            for (var i = 0; i <= d.maxN; i++) out.push('第' + i + '周');
            return out;
          })()
        });
      }
    }

    var list = state.list;
    if (list) { list._data = d.players || []; list.reload(); }
  }

  /* 留存明细表用的本地分页列表 */
  function makeRetentionList() {
    var pager = { rows: [], page: 1, total: 0, kw: '' };
    var per = 30;

    function box() { return document.getElementById('mc-retention-table'); }
    function foot() { return document.getElementById('mc-retention-foot'); }

    function paint() {
      var b = box();
      if (!b) return;
      var rows = pager.rows;
      if (pager.kw) {
        var k = pager.kw.toLowerCase();
        rows = rows.filter(function (r) {
          return String(r.name || '').toLowerCase().indexOf(k) >= 0 ||
                 String(r.uuid || '').toLowerCase().indexOf(k) >= 0;
        });
      }
      pager.total = rows.length;

      if (!rows.length) {
        K.empty(b, pager.kw
          ? { icon: 'search', title: '没有匹配的玩家', body: '换个关键词试试' }
          : { icon: 'users', title: '还没有玩家', body: '玩家进服上报后就会出现在这里' });
      } else {
        var start = (pager.page - 1) * per;
        var page = rows.slice(start, start + per);
        b.innerHTML = page.map(function (p) {
          return '<div class="list-item">' +
            '<div class="grow" style="min-width:0">' +
              '<div class="row gap-2 items-center wrap">' +
                '<b class="text-sm">' + K.esc(nameOf(p)) + '</b>' +
                (p.uuid ? '<code class="mono text-xs muted">' + K.esc(p.uuid) + '</code>' : '') +
              '</div>' +
              '<div class="hint mt-1">注册 ' + K.esc(fmtTs(p.register)) +
                ' · 最后在线 ' + K.esc(fmtTs(p.last_seen)) + '</div>' +
            '</div>' +
            '<div class="text-sm shrink-0" style="text-align:right">' +
              K.esc(fmtSec(p.playtime)) +
              '<div class="hint">' + K.esc(fmtIp(p.join_address)) +
                ' · ' + K.esc(p.country || '未知') + '</div>' +
            '</div>' +
          '</div>';
        }).join('');
      }

      var ft = foot();
      if (!ft) return;
      if (!rows.length || pager.total <= per) { ft.hidden = true; ft.innerHTML = ''; return; }
      ft.hidden = false;
      ft.innerHTML = '';
      ft.appendChild(WM.el('span', 'text-sm muted', '共 ' + pager.total + ' 条'));
      var el = WM.pagination({
        page: pager.page, total: pager.total, perPage: per,
        onChange: function (p) { pager.page = p; paint(); }
      });
      el.style.marginLeft = 'auto';
      ft.appendChild(el);
    }

    return {
      state: pager,
      setData: function (rows) { pager.rows = rows || []; pager.page = 1; paint(); },
      keyword: function (kw) { pager.kw = String(kw || '').trim(); pager.page = 1; paint(); },
      reload: function () { pager.page = 1; paint(); }
    };
  }

  /* ================= 3. list 玩家列表 ================= */

  function listRow(p) {
    var idx = isNum(p.activity_index) ? Number(p.activity_index) : null;
    var grp = p.activity_group;
    var grpLabel = (grp === null || grp === undefined || grp === '') ? '未知'
      : (isNum(grp) ? (groupLabels({})[Number(grp)] || '未知') : String(grp));

    return '<div class="list-item" style="align-items:flex-start">' +
      '<div class="grow" style="min-width:0">' +
        '<div class="row gap-2 items-center wrap">' +
          '<b class="text-sm">' + K.esc(nameOf(p)) + '</b>' +
          groupBadge(grpLabel, isNum(grp) ? Number(grp) : -1) +
        '</div>' +
        (p.uuid ? '<div class="hint mono" style="word-break:break-all">' + K.esc(p.uuid) + '</div>' : '') +
        '<div class="hint mt-1">注册 ' + K.esc(fmtTs(p.registered)) +
          ' · 最后在线 ' + K.esc(fmtTs(p.last_seen)) + '</div>' +
      '</div>' +
      '<div class="shrink-0" style="text-align:right;min-width:74px">' +
        '<div class="text-sm"><b>' + K.esc(idx === null ? '–' : idx.toFixed(2)) + '</b>' +
          '<span class="hint"> 活跃指数</span></div>' +
        '<div class="hint">' + K.esc(fmtSec(p.playtime)) + ' · ' + K.esc(f(p.sessions, 0, ' 次')) + '</div>' +
      '</div>' +
      '<div class="shrink-0" style="text-align:right;min-width:92px">' +
        '<div class="text-sm">' + (p.country ? K.esc(p.country) : '未知') + '</div>' +
        '<div class="hint">延迟 ' + K.esc(f(p.ping_avg, 0)) + ' / ' +
          K.esc(f(p.ping_min, 0)) + ' / ' + K.esc(f(p.ping_max, 0)) + ' ms</div>' +
      '</div>' +
    '</div>';
  }

  /* ================= 4. joinaddr 进服地址 ================= */

  /* 稀疏字典 → 完整矩阵：以 addresses（已按次数降序）为列，缺的补 0 */
  function fillMatrix(series, addresses) {
    var labels = [];
    var matrix = [];
    var i, j;
    for (i = 0; i < addresses.length; i++) matrix.push([]);
    for (i = 0; i < series.length; i++) {
      var row = series[i] || {};
      labels.push(fmtDay(row.day));
      var addrs = row.addresses || {};
      for (j = 0; j < addresses.length; j++) {
        var v = addrs[addresses[j]];
        matrix[j].push(isNum(v) ? Number(v) : 0);
      }
    }
    return { labels: labels, matrix: matrix };
  }

  /* 地址名太长会把图例撑爆，截断到 22 个字符 */
  function shortAddr(a) {
    a = String(a == null ? '' : a);
    return a.length > 22 ? a.slice(0, 21) + '…' : a;
  }

  function drawJoinAddr(d) {
    var series = d.series || [];
    var addresses = d.addresses || [];
    var box = document.getElementById('mc-joinaddr-chart');
    var note = document.getElementById('mc-joinaddr-note');

    if (box) {
      if (!scReady()) {
        box.innerHTML = emptyBox('图表库没加载');
      } else if (!series.length || !addresses.length) {
        box.innerHTML = emptyBox('这段时间还没有进服地址记录');
      } else {
        /* 地址动辄几十上百个，全铺上去图例就是一面墙：取前 8 个，其余并成「其他」 */
        var TOP = 8;
        var top = addresses.slice(0, TOP);
        var m = fillMatrix(series, top);
        var stacks = [];
        var i;
        for (i = 0; i < top.length; i++) {
          stacks.push({ name: shortAddr(top[i]), values: m.matrix[i], color: groupColor(i) });
        }
        if (addresses.length > TOP) {
          var rest = [];
          for (var di = 0; di < m.labels.length; di++) {
            var sum = 0;
            for (var ai = TOP; ai < addresses.length; ai++) {
              var v = (series[di] || {}).addresses || {};
              var n = v[addresses[ai]];
              if (isNum(n)) sum += Number(n);
            }
            rest.push(sum);
          }
          stacks.push({ name: '其他 ' + (addresses.length - TOP) + ' 个地址', values: rest, color: 'var(--muted)' });
        }
        SC.stacked(box, { labels: m.labels, series: stacks, height: 260 });
        if (note) {
          note.textContent = '共 ' + addresses.length + ' 个地址，图上只画前 ' + Math.min(TOP, addresses.length) +
            ' 个，其余并成「其他」。每天出现的地址不一样，缺失的天按 0 补齐。';
        }
      }
    }

    var tbox = document.getElementById('mc-joinaddr-total');
    if (tbox) {
      var totals = d.totals || {};
      var keys = Object.keys(totals);
      keys.sort(function (a, b) { return Number(totals[b]) - Number(totals[a]); });
      tbox.innerHTML = tableBox(['地址', '次数'], keys.map(function (k) {
        return '<tr>' + cell('<code class="mono">' + K.esc(k) + '</code>') +
               cell(K.esc(f(totals[k], 0)), 'right') + '</tr>';
      }), ['', 'right']);
    }
  }

  /* ================= 5. geo 地理位置 ================= */

  /* 中文国名 → ISO2 小写；已经是两位码就直接用 */
  function iso2(country) {
    if (country === null || country === undefined) return null;
    var s = String(country).trim();
    if (!s) return null;
    var map = (typeof SC !== 'undefined' && SC && SC.COUNTRY_ISO) ? SC.COUNTRY_ISO : null;
    if (map && map[s]) return String(map[s]).toLowerCase();
    if (map) {
      for (var k in map) {
        if (String(map[k]).toLowerCase() === s.toLowerCase()) return String(map[k]).toLowerCase();
      }
    }
    if (s.length === 2) return s.toLowerCase();
    return null;
  }

  function drawGeo(countries) {
    countries = countries || [];
    var wbox = document.getElementById('mc-geo-map');
    var tip = document.getElementById('mc-geo-tip');
    var tbox = document.getElementById('mc-geo-table');

    /* 国家队列表照旧要显示，别因为地图没库就整块空掉 */
    if (tbox) {
      if (!countries.length) {
        tbox.innerHTML = emptyBox(
          (state.meta && state.meta.geo_ready === false)
            ? '地理库下载中 / 未安装，地理位置暂时为空'
            : '还没有带地理位置的上报记录');
      } else {
        tbox.innerHTML = tableBox(
          ['国家', '玩家数', '平均延迟', '最小延迟', '最大延迟'],
          countries.map(function (c) {
            return '<tr data-country="' + K.esc(c.country) + '" style="cursor:pointer">' +
              cell(K.esc(c.country || '未知')) +
              cell(K.esc(f(c.players, 0)), 'right') +
              cell(K.esc(f(c.ping_avg, 0, ' ms')), 'right') +
              cell(K.esc(f(c.ping_min, 0, ' ms')), 'right') +
              cell(K.esc(f(c.ping_max, 0, ' ms')), 'right') +
            '</tr>';
          }), ['', 'right', 'right', 'right', 'right']);
      }
    }

    if (wbox) {
      if (!countries.length) {
        wbox.innerHTML = (state.meta && state.meta.geo_ready === false)
          ? emptyBox('地理库下载中 / 未安装，地理位置暂时为空')
          : emptyBox('还没有带地理位置的上报记录');
      } else if (!scReady() || typeof SC.world !== 'function') {
        wbox.innerHTML = emptyBox('图表库没加载');
      } else {
        var values = {};
        var unresolved = [];
        for (var i = 0; i < countries.length; i++) {
          var c = countries[i] || {};
          var code = iso2(c.country);
          if (!code) { unresolved.push(c.country); continue; }
          values[code] = (values[code] || 0) + (isNum(c.players) ? Number(c.players) : 0);
        }
        SC.world(wbox, { values: values, height: 320 });
        if (tip) {
          tip.textContent = (unresolved.length
            ? '有 ' + unresolved.length + ' 个国家名没查到位图代码，未上色：' + unresolved.join('、')
            : '');
        }
      }
    }
  }

  function openCountry(country) {
    var body = '<div class="text-sm muted" style="margin-bottom:10px">正在读「' +
      K.esc(country) + '」的玩家…</div>';
    var m = WM.modal({
      title: country + ' · 玩家明细', icon: 'globe', body: body,
      footer: '<div class="flex gap-2"><button class="btn btn--primary btn--sm" data-x="close" type="button">关闭</button></div>'
    });
    m.el.querySelector('[data-x="close"]').addEventListener('click', m.close);

    K.get(API, { tab: 'geo', server: state.server, country: country }).then(function (res) {
      if (!K.page()) return;
      var box = m.el.querySelector('.modal-body') || m.el;
      if (!res.ok) {
        /* 打开着的弹窗里给个错提示，比关掉弹窗什么都看不到强 */
        box.innerHTML = '<p class="text-sm danger">' + K.esc(res.message || '读取失败') + '</p>';
        WM.toast(res.message || '读取失败', 'danger');
        return;
      }
      var players = (res.data || {}).players || [];
      if (!players.length) {
        box.innerHTML = emptyBox('这个国家还没有玩家明细');
        return;
      }
      box.innerHTML = tableBox(
        ['玩家', '游戏时长', '上线次数', '注册时间', '最后在线', '延迟'],
        players.map(function (p) {
          return '<tr>' +
            cell('<b>' + K.esc(nameOf(p)) + '</b>' +
                 (p.uuid ? ' <code class="mono text-xs muted">' + K.esc(p.uuid) + '</code>' : '')) +
            cell(K.esc(fmtSec(p.playtime)), 'right') +
            cell(K.esc(f(p.sessions, 0)), 'right') +
            cell(K.esc(fmtTs(p.registered || p.register))) +
            cell(K.esc(fmtTs(p.last_seen))) +
            cell(K.esc(f(p.ping_avg, 0, ' ms')), 'right') +
          '</tr>';
        }), ['', 'right', 'right', '', '', 'right']);
    }).catch(function (err) {
      if (K.page()) WM.toast((err && err.message) || '读取失败', 'danger');
    });
  }

  /* ================= 视图注册 ================= */

  views.base = {
    load: function () {
      return K.get(API, { tab: 'base', server: state.server }).then(function (res) {
        if (!K.page()) return;
        if (!res.ok) { failed('玩家概况数据', res); return; }
        views.base.done = true;
        drawBase(res.data || {});
      }).catch(function (err) {
        if (K.page()) WM.toast((err && err.message) || '玩家概况数据读取失败', 'danger');
      });
    }
  };

  views.retention = {
    load: function () {
      return K.get(API, { tab: 'retention', server: state.server }).then(function (res) {
        if (!K.page()) return;
        if (!res.ok) { failed('留存数据', res); return; }
        views.retention.done = true;
        var d = res.data || {};
        d.players = d.players || [];
        var built = buildRetention(d.players);
        built.trends = d.trends || {};
        built.total = d.players.length;
        drawRetention(built);
      }).catch(function (err) {
        if (K.page()) WM.toast((err && err.message) || '留存数据读取失败', 'danger');
      });
    }
  };

  /* ================= 2.5 sessions 玩家会话 =================
     左边日历（整月，看哪天人多）+ 区间洞察，右边会话列表 + 世界时长。

     日历和列表用两个不同区间：日历固定整月，列表精确到选中的那一天
     （点日历格子就切过去）。都点「今天」时两者一致。 */

  var SES = { month: null, day: null, data: null, rows: [], page: 1 };

  /* 本地时区当月 1 号 00:00 */
  function monthStart(ts) {
    var d = new Date(Number(ts) * 1000);
    d.setHours(0, 0, 0, 0);
    d.setDate(1);
    return Math.floor(d.getTime() / 1000);
  }

  function fmtMonth(ts) {
    var d = new Date(Number(ts) * 1000);
    if (isNaN(d.getTime())) return '';
    return d.getFullYear() + '年' + (d.getMonth() + 1) + '月';
  }

  function fmtDayNum(ts) {
    var d = new Date(Number(ts) * 1000);
    return isNaN(d.getTime()) ? '' : (d.getDate() + '日');
  }

  /* 会话日历：7 列，周一起始；格子按当天会话数上色 */
  function drawSessionCalendar(d) {
    var box = document.getElementById('mc-ses-cal');
    if (!box) return;
    var month = Number(d.month) || monthStart(Date.now() / 1000);
    SES.month = month;
    var byDay = {};
    var cal = d.calendar || [];
    var maxN = 0, i;
    for (i = 0; i < cal.length; i++) {
      byDay[String(Number(cal[i].day))] = cal[i];
      if (Number(cal[i].sessions) > maxN) maxN = Number(cal[i].sessions);
    }

    var head = document.getElementById('mc-ses-month');
    if (head) head.textContent = fmtMonth(month);

    if (!scReady()) { box.innerHTML = emptyBox('图表库没加载'); return; }

    /* 当月网格：从 1 号所在周的周一开始，铺到月末所在周的周日。
       下个月 1 号用 Date 自己算 —— 直接 month + 40 天再 setDate(1) 更省事，
       但 Date 构造器吃的是毫秒，秒值必须乘 1000，否则会得到 1970 年。 */
    var first = new Date(month * 1000);
    var offset = (first.getDay() + 6) % 7;
    var startTs = month - offset * 86400;
    var nextMonth = new Date(month * 1000);
    nextMonth.setDate(1);
    nextMonth.setMonth(nextMonth.getMonth() + 1);
    nextMonth.setHours(0, 0, 0, 0);
    var endTs = Math.floor(nextMonth.getTime() / 1000);
    var total = Math.round((endTs - startTs) / 86400);
    var weeks = Math.ceil(total / 7);
    var todayTs = Math.floor(new Date().setHours(0, 0, 0, 0) / 1000);

    var sel = SES.day ? Number(SES.day) : null;
    var cells = [];
    for (i = 0; i < weeks * 7; i++) {
      var ts = startTs + i * 86400;
      var rec = byDay[String(ts)] || null;
      cells.push({
        ts: ts,
        inMonth: ts >= month && ts < endTs,
        value: rec ? Number(rec.sessions) : 0,
        players: rec ? Number(rec.players) : 0,
        selected: sel !== null && ts === sel,
        today: ts === todayTs
      });
    }
    SC.calMonth(box, {
      cells: cells, weeks: weeks, max: maxN,
      weekNames: ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
    });
  }

  /* 秒 → 「4天」「1天21小时」：零的尾项不写，省得窄格子折行 */
  function shortSec(v) {
    if (!isNum(v)) return '–';
    var n = Math.max(0, Math.floor(Number(v)));
    if (!n) return '0秒';
    var d = Math.floor(n / 86400), h = Math.floor(n % 86400 / 3600);
    var m = Math.floor(n % 3600 / 60);
    if (d) return h ? d + '天' + h + '小时' : d + '天';
    if (h) return m ? h + '小时' + m + '分' : h + '小时';
    if (m) return m + '分';
    return (n % 60) + '秒';
  }

  /* 当天上线的玩家按活跃档分组：非常活跃 → 不活跃。
     活跃指数看的是最近三周每段会话时长，跟日期无关，所以这里表达的是
     「今天来的这些人各自在什么档」，不是「今天表现算什么档」。 */
  function groupRow(groups, names) {
    if (!groups || !groups.length) return '';
    var total = 0, i;
    for (i = 0; i < groups.length; i++) total += Number(groups[i]) || 0;
    if (!total) return '';
    var html = '';
    for (i = groups.length - 1; i >= 0; i--) {
      html += '<span class="row items-center gap-1" style="border:1px solid var(--border);' +
        'border-radius:999px;padding:2px 9px;font-size:12px">' +
        '<span class="muted">' + K.esc((names && names[i]) || '') + '</span>' +
        '<b>' + K.esc(String(Number(groups[i]) || 0)) + '</b></span>';
    }
    return '<div class="row items-center gap-2" style="margin-top:10px;flex-wrap:wrap">' +
      '<span class="hint">当天上线玩家的活跃档</span>' + html + '</div>';
  }

  function drawSessionInsights(d) {
    var box = document.getElementById('mc-ses-insight');
    if (!box) return;
    var ins = d.insights || {};
    var sel = d.selected || {};
    var title = document.getElementById('mc-ses-range');
    if (title) {
      title.textContent = fmtTs(sel.since) + ' → ' + fmtTs(sel.until);
    }
    /* 多服时「在线时间」是各服相加，分母也要跟着放大，否则会出现 400% */
    var nSrv = Number(ins.servers) || 1;
    var cap = shortSec(Number(ins.span || 0) * nSrv);
    box.innerHTML = '<div class="grid cols-auto" style="gap:12px">' +
      tile('上线玩家数', f(ins.players, 0, '人')) +
      tile('新增玩家', f(ins.new_players, 0, '人'), '区间内第一次进服') +
      tile('会话数', f(ins.sessions, 0)) +
      tile('游戏时长', fmtSec(ins.playtime)) +
      tile('人均时长', fmtSec(ins.avg_playtime), '按上线玩家平均') +
      tile('挂机时长', fmtSec(ins.afk) + (isNum(ins.afk_pct) ? ' (' + ins.afk_pct.toFixed(2) + '%)' : '')) +
      tile('服务器在线时间',
           shortSec(ins.uptime) + ' / ' + cap +
           (isNum(ins.uptime_pct) ? ' (' + ins.uptime_pct.toFixed(1) + '%)' : ''),
           nSrv > 1 ? nSrv + ' 台服合计' : '') +
    '</div>' + groupRow(ins.groups, ins.group_names);
  }

  /* 会话列表本地分页：一次拿回来几百条，翻页不再发请求 */
  var SES_PAGE = 25;

  function drawSessionList(d) {
    var box = document.getElementById('mc-ses-list');
    if (!box) return;
    var rows = d.sessions || [];
    SES.rows = rows;
    if (!rows.length) {
      box.innerHTML = emptyBox('这段时间还没有会话记录');
      var f0 = document.getElementById('mc-ses-count');
      if (f0) f0.textContent = '';
      return;
    }
    paintSessionPage(1);
  }

  function paintSessionPage(page) {
    var box = document.getElementById('mc-ses-list');
    if (!box) return;
    var rows = SES.rows || [];
    var total = rows.length;
    var pages = Math.max(1, Math.ceil(total / SES_PAGE));
    SES.page = Math.min(Math.max(1, page), pages);
    var slice = rows.slice((SES.page - 1) * SES_PAGE, SES.page * SES_PAGE);

    var head = '<tr><th>玩家</th><th>开始时间</th><th class="right">时长</th>' +
               '<th class="right">挂机</th><th>世界</th><th>服务器</th></tr>';
    var body = slice.map(function (r) {
      var open = !Number(r.end);
      return '<tr>' +
        '<td><b>' + K.esc(r.name || '–') + '</b></td>' +
        '<td class="mono text-sm">' + K.esc(fmtTs(r.start)) + (open ? ' <span class="badge badge--ok">在线</span>' : '') + '</td>' +
        '<td class="right">' + K.esc(fmtSec(r.duration)) + '</td>' +
        '<td class="right">' + K.esc(fmtSec(r.afk)) + '</td>' +
        '<td>' + K.esc(r.world || '未知') + '</td>' +
        '<td class="text-sm muted">' + K.esc(r.server_name || '') + '</td>' +
      '</tr>';
    }).join('');
    box.innerHTML = '<div class="table-wrap"><table class="table">' +
      '<thead>' + head + '</thead><tbody>' + body + '</tbody></table></div>';

    var foot = document.getElementById('mc-ses-count');
    if (!foot) return;
    foot.innerHTML = '';
    if (total <= SES_PAGE) {
      foot.textContent = '共 ' + total + ' 条';
      return;
    }
    var label = WM.el('span', 'text-sm muted', '共 ' + total + ' 条');
    foot.appendChild(label);
    var pager = WM.pagination({
      page: SES.page, total: total, perPage: SES_PAGE,
      onChange: function (p) { paintSessionPage(p); }
    });
    pager.style.marginLeft = 'auto';
    foot.appendChild(pager);
  }

  function drawSessionWorlds(d) {
    var box = document.getElementById('mc-ses-worlds');
    if (!box) return;
    var worlds = (d.worlds || []).filter(function (w) { return Number(w.playtime) > 0; });
    if (!worlds.length) {
      box.innerHTML = emptyBox('这段时间还没有世界时长记录');
      return;
    }
    /* 世界一般只有几个，横条列表比竖柱好读：名字能写全，数值直接标在条尾。
       世界名要等桥插件 3.0.1 起上报 world 字段，老数据里是空的，统一显示「未知」。 */
    var maxv = 0, i, total = 0;
    for (i = 0; i < worlds.length; i++) {
      var pv = Number(worlds[i].playtime) || 0;
      total += pv;
      if (pv > maxv) maxv = pv;
    }
    var html = '';
    for (i = 0; i < worlds.length; i++) {
      var w = worlds[i];
      var v = Number(w.playtime) || 0;
      var pct = total ? (v / total * 100) : 0;
      var wid = maxv ? (v / maxv * 100) : 0;
      var wname = String(w.world || '未知');
      html +=
        '<div class="row items-center gap-2" style="padding:8px 0;border-top:1px solid var(--border)">' +
          '<span class="text-sm" style="width:96px;flex:none;overflow:hidden;' +
            'text-overflow:ellipsis;white-space:nowrap" title="' + K.esc(wname) + '">' +
            K.esc(wname) + '</span>' +
          '<span style="flex:1 1 auto;height:8px;border-radius:4px;background:var(--border);overflow:hidden">' +
            '<i style="display:block;height:100%;width:' + wid.toFixed(1) + '%;background:var(--primary)"></i>' +
          '</span>' +
          '<b class="text-sm" style="width:96px;flex:none;text-align:right">' +
            K.esc(fmtSec(v)) + '</b>' +
          '<span class="hint" style="width:48px;flex:none;text-align:right">' +
            K.esc(pct.toFixed(1) + '%') + '</span>' +
        '</div>';
    }
    box.innerHTML = '<div style="padding:2px 0 4px">' + html + '</div>';
  }

  function loadSessions() {
    var q = { tab: 'sessions', server: state.server };
    if (SES.month) q.month = SES.month;
    if (SES.day) q.day = SES.day;
    return K.get(API, q).then(function (res) {
      if (!K.page()) return;
      if (!res.ok) { failed('会话数据', res); return; }
      views.sessions.done = true;
      var d = res.data || {};
      SES.data = d;
      SES.month = Number(d.month) || SES.month;
      drawSessionCalendar(d);
      drawSessionInsights(d);
      drawSessionList(d);
      drawSessionWorlds(d);
    }).catch(function (err) {
      if (K.page()) WM.toast((err && err.message) || '会话数据读取失败', 'danger');
    });
  }

  views.sessions = { load: loadSessions };

  views.list = {
    load: function () {
      if (!state.list) {
        state.list = K.list({
          el: 'mc-list-box', foot: 'mc-list-foot', url: API, perPage: 30,
          loadingText: '正在读玩家列表…',
          empty: { title: '还没有玩家', icon: 'users', body: '玩家进服上报后就会出现在这里' },
          row: listRow
        });
        state.list.state.extra.tab = 'list';
        state.list.state.extra.server = state.server;
      }
      state.list.state.extra.server = state.server;
      return state.list.load(true).then(function () { views.list.done = true; });
    },
    /** 服务器换了以后，列表要按新服重取 */
    refresh: function () {
      if (!state.list) return Promise.resolve();
      state.list.state.extra.server = state.server;
      return state.list.load(false);
    }
  };

  views.joinaddr = {
    load: function () {
      return K.get(API, { tab: 'joinaddr', server: state.server }).then(function (res) {
        if (!K.page()) return;
        if (!res.ok) { failed('进服地址数据', res); return; }
        views.joinaddr.done = true;
        drawJoinAddr(res.data || {});
      }).catch(function (err) {
        if (K.page()) WM.toast((err && err.message) || '进服地址数据读取失败', 'danger');
      });
    }
  };

  views.geo = {
    load: function () {
      return K.get(API, { tab: 'geo', server: state.server }).then(function (res) {
        if (!K.page()) return;
        if (!res.ok) { failed('地理数据', res); return; }
        views.geo.done = true;
        drawGeo((res.data || {}).countries);
      }).catch(function (err) {
        if (K.page()) WM.toast((err && err.message) || '地理数据读取失败', 'danger');
      });
    }
  };

  /* 换服务器：把各 tab 的「已画过」标记清掉，列表要连同状态一起刷 */
  function onServerChanged() {
    for (var i = 0; i < TABS.length; i++) views[TABS[i]].done = false;
    if (state.list) state.list.state.page = 1;
    loadTab(state.tab, true);
  }

  /* ================= 接线 ================= */

  /* tab 分段按钮：kit 的 seg() 生成的是 data-seg 按钮，所以统一走 K.segs 接线
     （它负责点谁亮谁 + 回调，别再自己绑一套 [data-tab] 的选择器） */
  K.segs('mc-stats-tabs', function (t) {
    setTab(t);
  });

  /* 国家列表行：点了看这个国家的玩家明细 */
  root.addEventListener('click', function (e) {
    var row = e.target.closest('[data-country]');
    if (row) openCountry(row.dataset.country);
  });

  /* 列表搜索：输入传 q */
  K.search('mc-list-q', function (kw) {
    if (state.list) state.list.keyword(kw);
  });

  /* 留存明细搜索（本地过滤） */
  K.search('mc-retention-q', function (kw) {
    if (state.list2) state.list2.keyword(kw);
  });

  /* 会话日历：点格子选那一天；三个按钮切月 / 回今天 */
  root.addEventListener('click', function (e) {
    var cell = e.target.closest('[data-day]');
    if (cell) {
      var ts = Number(cell.dataset.day);
      if (!isFinite(ts)) return;
      SES.day = ts;
      /* 点到别的月份的日子就跟着翻过去 */
      var ms = monthStart(ts);
      if (ms !== SES.month) SES.month = ms;
      loadSessions();
      return;
    }
    var act = e.target.closest('#mc-ses-today, #mc-ses-prev, #mc-ses-next');
    if (!act) return;
    var today = Math.floor(new Date().setHours(0, 0, 0, 0) / 1000);
    if (act.id === 'mc-ses-today') {
      SES.month = monthStart(today);
      SES.day = today;
    } else {
      var d = new Date((SES.month || monthStart(today)) * 1000);
      d.setDate(1);
      d.setMonth(d.getMonth() + (act.id === 'mc-ses-prev' ? -1 : 1));
      SES.month = Math.floor(d.getTime() / 1000);
      SES.day = null;            /* 换月时清掉选中的日子，回到「整月」 */
    }
    loadSessions();
  });

  /* ================= 启动 ================= */

  try {
    var saved = localStorage.getItem(SERVER_KEY);
    if (saved) state.server = saved;
  } catch (e) {}

  /* 本地分页的留存明细表 */
  state.list2 = makeRetentionList();

  var initial = savedTab() || 'base';
  state.tab = initial;
  paintTab(initial);

  /* 服务器选择器：等 meta 回来填；成功时顺带把它记进 state.meta（地理库状态要用） */
  var serverSel = document.getElementById('stats-server');
  if (serverSel) {
    serverSel.addEventListener('change', function () {
      state.server = serverSel.value || 'all';
      try { localStorage.setItem(SERVER_KEY, state.server); } catch (e) {}
      onServerChanged();
    });
  }

  K.get(META_API).then(function (res) {
    if (!K.page()) return;
    if (!res.ok) {
      WM.toast(res.message || '服务器列表读取失败', 'danger');
    } else {
      var d = res.data || {};
      state.meta = d;
      var sel = document.getElementById('stats-server');
      var servers = d.servers || [];
      if (sel) {
        sel.innerHTML = '<option value="all">全部服务器</option>' + servers.map(function (s) {
          return '<option value="' + K.esc(s.id) + '">' + K.esc(s.name || s.id) + '</option>';
        }).join('');
        var exists = false;
        for (var i = 0; i < servers.length; i++) {
          if (String(servers[i].id) === String(state.server)) { exists = true; break; }
        }
        if (state.server !== 'all' && !exists) state.server = 'all';
        sel.value = state.server;
      }
    }
    /* meta 失败也照常出数：服务器选择器保持「全部服务器」 */
    return loadTab(state.tab, true);
  }).catch(function (err) {
    if (!K.page()) return;
    WM.toast((err && err.message) || '服务器列表读取失败', 'danger');
    loadTab(state.tab, true);
  });

  /* tab 不用 hash，所以没有 hashchange 监听：外壳的 hash 只表示「打开的是哪一页」 */
})();
'''

# --------------------------------------------------------------------------
# 页面骨架
# --------------------------------------------------------------------------


def get_html() -> str:
    actions = (
        seg([("base", "玩家概况"), ("retention", "玩家留存"),
               ("sessions", "玩家会话"), ("list", "玩家列表"),
               ("joinaddr", "进服地址"), ("geo", "地理位置")],
              "玩家数据分栏", on="base", box_id="mc-stats-tabs")
        + '<select class="input" id="stats-server" style="flex:none;width:170px" '
          'aria-label="服务器"></select>'
    )
    body = head("玩家数据", "玩家概况、留存、列表、进服地址与地理位置", actions=actions)

    # ---- base 玩家概况 ----
    base = (
        '<div class="grid cols-2" style="gap:12px">'
        + card("玩家发展", "每周五档分组的人数变化。",
               icon="bar-chart", body_id="mc-base-dev")
        + card("当前玩家数", "此刻五档分组各有多少人。",
               icon="pie-chart", body_id="mc-base-pie")
        + '</div>'
        # 趋势格子多、流动只有两格：3:2 分栏，流动挨在趋势右边，不单独占一行
        + '<div class="grid split-r" style="gap:12px">'
        + card("趋势", "总体与活跃玩家的时长、上线次数与挂机占比。",
               icon="trending-up", body_id="mc-base-trends")
        + card("流动", "分组之间的流动：新玩家转为活跃、老玩家掉档。",
               icon="shuffle", body_id="mc-base-insights")
        + '</div>'
    )

    # ---- retention 玩家留存 ----
    retention = (
        card("留存曲线",
             "按注册周分组：横轴是注册后第几周，纵轴是那一周注册的人里当周还有登录的比例。"
             "只画注册人数 ≥ 6 的周，人太少时百分比没有参考价值。",
             icon="trending-up", body_id="mc-retention-chart")
        + card("同期概况", "", icon="bar-chart", body_id="mc-retention-sum")
        + card("留存明细", "每个玩家一条记录，搜索和翻页都在本地完成。",
               icon="users",
               actions=search_box("mc-retention-q", "搜玩家名 / UUID…"),
               body_id="mc-retention-table", tight=True,
               foot='<div id="mc-retention-foot" hidden></div>')
    )

    # ---- sessions 玩家会话 ----
    sessions = (
        '<div class="grid cols-2" style="gap:12px">'
        + card("会话日历", "点某一天就看那天的玩家数据与会话；格子颜色越深会话越多。",
               icon="calendar",
               actions=('<div class="row gap-2 items-center">'
                        '<b class="text-sm" id="mc-ses-month"></b>'
                        '<button class="btn btn--sm" type="button" id="mc-ses-today">今天</button>'
                        '<button class="btn btn--sm" type="button" id="mc-ses-prev" aria-label="上个月">‹</button>'
                        '<button class="btn btn--sm" type="button" id="mc-ses-next" aria-label="下个月">›</button>'
                        '</div>'),
               body_id="mc-ses-cal")
        + card("区间洞察", "选中那一天的玩家数据与会话合计；没选日子时按月算。", icon="tachometer",
               actions='<span class="hint" id="mc-ses-range"></span>',
               body_id="mc-ses-insight")
        + '</div>'
        + card("会话列表", "选中那一天的所有会话，按开始时间倒序。",
               icon="list", body_id="mc-ses-list", tight=True,
               foot='<div id="mc-ses-count" class="row items-center" '
         'style="padding:8px 2px;gap:8px"></div>')
        + card("世界时长", "这段时间里每个世界的游戏时长合计。",
               icon="globe", body_id="mc-ses-worlds")
    )

    # ---- list 玩家列表 ----
    list_body = card(
        "玩家列表", "活跃指数、分组、时长、上线次数、注册时间、最后在线、国家与延迟。",
        icon="users",
        actions=search_box("mc-list-q", "搜玩家名 / UUID…"),
        body_id="mc-list-box", tight=True,
        foot='<div id="mc-list-foot" hidden></div>',
    )

    # ---- joinaddr 进服地址 ----
    joinaddr = (
        card("进服地址分布",
             "按天堆叠。每天的地址不一定相同，缺失的天按 0 补齐；地址太多时只画次数最高的几个。",
             icon="map-pin", body_id="mc-joinaddr-chart")
        + card("总计", "整段时间里各地址出现的总次数，按次数降序。",
               icon="list", body_id="mc-joinaddr-total")
    )

    # ---- geo 地理位置 ----
    geo = (
        card("世界地图", "按玩家所属国家着色，颜色越深人越多。",
             icon="globe", body_id="mc-geo-map",
             foot='<div id="mc-geo-tip" class="hint"></div>')
        + card("国家列表", "点某一行看这个国家的玩家明细。",
               icon="list", body_id="mc-geo-table")
    )

    panels = ""
    for key, content in (("base", base), ("retention", retention),
                         ("sessions", sessions), ("list", list_body),
                         ("joinaddr", joinaddr), ("geo", geo)):
        panels += ('<div id="mc-stats-panel-%s"%s>%s</div>'
                   % (key, "" if key == "base" else " hidden", content))
    body += panels

    return '<div id="mc-root"><style>%s</style>%s<script>%s%s</script></div>' % (
        STATS_CSS, body, STATS_JS, _JS)
