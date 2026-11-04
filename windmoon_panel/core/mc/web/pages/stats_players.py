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

  var TABS = ['base', 'retention', 'list', 'joinaddr', 'geo'];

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

  function drawBase(d) {
    var labels = groupLabels(d);
    var box = document.getElementById('mc-base-dev');
    if (box) {
      if (!scReady()) {
        box.innerHTML = emptyBox('图表库没加载');
      } else {
        var sp = splitDevelopment(d.development);
        var series = [];
        for (var gi = 0; gi < labels.length; gi++) {
          var vals = [];
          for (var ri = 0; ri < sp.rows.length; ri++) {
            var g = sp.rows[ri][String(gi)];
            vals.push(isNum(g) ? Number(g) : 0);
          }
          series.push({ name: String(labels[gi]), values: vals, color: groupColor(gi) });
        }
        SC.stacked(box, { labels: sp.labels, series: series, height: 240 });
      }
    }

    var pbox = document.getElementById('mc-base-pie');
    if (pbox) {
      if (!scReady()) {
        pbox.innerHTML = emptyBox('图表库没加载');
      } else {
        var cur = d.current || {};
        var items = [];
        for (var pi = 0; pi < labels.length; pi++) {
          var cv = cur[String(pi)];
          items.push({
            label: String(labels[pi]),
            value: isNum(cv) ? Number(cv) : 0,
            color: groupColor(pi)
          });
        }
        SC.pie(pbox, { items: items, height: 240 });
      }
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
        tile('活跃玩家平均每次在线', fmtSec(t.regular_avg_session), '单次进服平均时长') +
        tile('活跃玩家挂机占比', fmtPct(t.regular_afk_pct), '只算活跃玩家') +
      '</div>';
    }

    var ibox = document.getElementById('mc-base-insights');
    if (ibox) {
      var ins = d.insights || {};
      ibox.innerHTML = '<div class="grid cols-2" style="gap:12px">' +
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
        '<select class="input" id="stats-server" style="max-width:200px" '
        'aria-label="服务器"></select>'
        + seg([("base", "玩家概况"), ("retention", "玩家留存"), ("list", "玩家列表"),
               ("joinaddr", "进服地址"), ("geo", "地理位置")],
              "玩家数据分栏", on="base", box_id="mc-stats-tabs")
    )
    body = head("玩家数据", "玩家概况、留存、列表、进服地址与地理位置", actions=actions)

    # ---- base 玩家概况 ----
    base = (
        '<div class="grid cols-2" style="gap:12px">'
        + card("人数变化", "每周五档分组的人数变化。",
               icon="bar-chart", body_id="mc-base-dev")
        + card("当前分布", "此刻五档分组各有多少人。",
               icon="pie-chart", body_id="mc-base-pie")
        + '</div>'
        + card("趋势", "总体与活跃玩家的时长、上线次数与挂机占比。",
               icon="trending-up", body_id="mc-base-trends")
        + card("流动", "分组之间的流动：新玩家转为活跃、老玩家掉档。",
               icon="shuffle", body_id="mc-base-insights")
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
    for key, content in (("base", base), ("retention", retention), ("list", list_body),
                         ("joinaddr", joinaddr), ("geo", geo)):
        panels += ('<div id="mc-stats-panel-%s"%s>%s</div>'
                   % (key, "" if key == "base" else " hidden", content))
    body += panels

    return '<div id="mc-root"><style>%s</style>%s<script>%s%s</script></div>' % (
        STATS_CSS, body, STATS_JS, _JS)
