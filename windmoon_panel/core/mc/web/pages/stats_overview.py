"""
服务器概览页（服务器数据栏目）
================================

一眼看全：此刻什么状态、这段时间的趋势、近七天怎么样、跟上周比是涨是跌。

写这个页面时的四个决定：

1. **在线人数和 TPS 分两张图画**。TPS 上限 20、在线人数几十上百，塞一张图里
   要么 TPS 贴着底看不见，要么把人数压成一根线。契约里 `series` 同时给了
   `players` 和 `tps`，但一张图只能有一个刻度。
2. **峰值分「上次」和「历史」两个数**。契约规定 `last_peak` 取最近 48 小时、
   `best_peak` 取全历史 —— 前者回答「这两天最多几个人」，后者回答「这台服最高
   光过多少人」，混成一个数就都答不准。
3. **`null` 不等于 0**。没采到（`null`）显示「–」，真的是 0 显示「0」。停机时长
   在样本不足时后端按契约返回 `null`，这里必须显示「–」而不是「0 秒」。
4. **「全部服务器」不是某一台**。多服时在线数相加、比率取平均，跟单服的数不是
   一回事，所以选「全部服务器」时在页头挂一句说明。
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
    overview: '/api/mc/admin/stats/overview'
  };

  /* 五个页面共用同一个 key：在性能页选了某台服，回概览还是那台 */
  var SERVER_KEY = 'mc-stats-server';

  var state = { server: 'all', range: '24h' };

  /* ---------------- 格式化 ----------------
     null / undefined / 空串一律算「没数」，不要写 if (!v)：0 是有效值。 */

  function isNum(v) {
    return v !== null && v !== undefined && v !== '' && isFinite(Number(v));
  }

  function f(v, digits, unit) {
    if (!isNum(v)) return '–';
    var n = Number(v);
    var s = digits ? n.toFixed(digits) : String(Math.round(n));
    return unit ? s + unit : s;
  }

  /* 秒数 → 「3天4小时」。0 显示「0秒」，null 显示「–」 */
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

  function fmtTime(ts) {
    if (!isNum(ts) || Number(ts) <= 0) return '';
    var d = new Date(Number(ts) * 1000);
    if (isNaN(d.getTime())) return '';
    return (d.getMonth() + 1) + '-' + pad2(d.getDate()) + ' ' +
           pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }

  /* x 轴刻度：短区间看钟点，长区间看月-日 */
  function axisLabel(ts, range) {
    var d = new Date(Number(ts) * 1000);
    if (isNaN(d.getTime())) return '';
    if (range === '12h' || range === '24h') {
      return pad2(d.getHours()) + ':' + pad2(d.getMinutes());
    }
    return pad2(d.getMonth() + 1) + '-' + pad2(d.getDate());
  }

  /* ---------------- 图表库可用性 ---------------- */
  function scReady() {
    return typeof SC !== 'undefined' && SC && typeof SC.line === 'function';
  }

  function noChart(box) {
    if (!box) return;
    box.innerHTML = '<p class="text-sm muted" style="padding:18px 0;text-align:center">' +
      '图表库没加载，数据在下面的表格里</p>';
  }

  /* ---------------- 数字卡 ---------------- */

  function tile(label, value, sub) {
    return '<div style="border:1px solid var(--border);border-radius:10px;padding:11px 13px;min-width:0">' +
      '<div class="text-xs muted">' + K.esc(label) + '</div>' +
      '<div style="font-size:19px;font-weight:600;line-height:1.35;margin-top:3px;word-break:break-all">' +
        value + '</div>' +
      (sub ? '<div class="hint">' + K.esc(sub) + '</div>' : '') +
    '</div>';
  }

  function tiles(boxId, items) {
    var box = document.getElementById(boxId);
    if (!box) return;
    box.innerHTML = '<div class="grid cols-auto" style="gap:12px">' +
      items.map(function (it) { return tile(it[0], it[1], it[2]); }).join('') +
    '</div>';
  }

  /* ---------------- 此刻 ---------------- */

  function renderNow(n) {
    n = n || {};
    var lp = n.last_peak || {}, bp = n.best_peak || {};
    var items = [
      ['当前在线', K.esc(f(n.online, 0, '人'))],
      ['连续在线时长', K.esc(fmtSec(n.uptime))],
      ['峰值（最近 48 小时）', K.esc(f(lp.value, 0, '人')), fmtTime(lp.ts)],
      ['历史最高在线', K.esc(f(bp.value, 0, '人')), fmtTime(bp.ts)],
      ['累计玩家', K.esc(f(n.total_players, 0, '人')), '去重后的历史玩家数'],
      ['普通玩家', K.esc(f(n.regular_players, 0, '人')), '活跃指数 ≥ 2'],
      ['会话数', K.esc(f(n.sessions, 0))],
      ['平均会话', K.esc(fmtSec(n.avg_session))],
      ['人均游戏时长', K.esc(fmtSec(n.playtime_per_player))],
      ['总游戏时长', K.esc(fmtSec(n.playtime))],
      ['玩家击杀', K.esc(f(n.player_kills, 0))],
      ['死亡次数', K.esc(f(n.deaths, 0))]
    ];
    tiles('mc-ov-now', items);

    /* 数据过期时给一句提示：面板还活着但桥上不来的时候，数字会一直是旧的 */
    var note = document.getElementById('mc-ov-stale');
    if (note) {
      if (n.stale) {
        note.hidden = false;
        note.textContent = '最近一次上报是 ' + (fmtTime(n.last_ts) || '很久以前') +
          '，桥插件可能没连上，下面的数字是那一刻的。';
      } else {
        note.hidden = true;
      }
    }
  }

  /* ---------------- 趋势 ---------------- */

  function pointsOf(series, key) {
    var out = [];
    for (var i = 0; i < series.length; i++) {
      var y = (series[i] || {})[key];
      if (!isNum(y)) continue;
      out.push({ x: Number(series[i].ts), y: Number(y) });
    }
    return out;
  }

  function maxY(pts, floor) {
    var m = null;
    for (var i = 0; i < pts.length; i++) if (m === null || pts[i].y > m) m = pts[i].y;
    return m === null ? floor : Math.max(floor, m);
  }

  function drawOne(id, title, pts, range, opt) {
    var box = document.getElementById(id);
    if (!box) return;
    if (!scReady()) { noChart(box); return; }
    var o = {
      series: [{ name: title, points: pts, color: (opt && opt.color) || 'var(--primary)' }],
      unit: (opt && opt.unit) || '',
      height: (opt && opt.height) || 200,
      yTicks: 4,
      yMax: (opt && opt.yMax) || null,
      area: !(opt && opt.noArea),
      xLabels: pts.map(function (p) { return axisLabel(p.x, range); })
    };
    SC.line(box, o);
  }

  function drawCharts(d, range) {
    var series = (d && d.series) || [];
    var players = pointsOf(series, 'players');
    var tps = pointsOf(series, 'tps');
    drawOne('mc-ov-players', '在线玩家', players, range,
            { color: 'var(--primary)', unit: '人', height: 210 });
    drawOne('mc-ov-tps', 'TPS', tps, range,
            { color: 'var(--ok)', unit: 'TPS', height: 210, yMax: maxY(tps, 20) });
  }

  /* ---------------- 近 7 天 ---------------- */

  function renderLast7(d) {
    d = d || {};
    tiles('mc-ov-last7', [
      ['独立玩家', K.esc(f(d.unique_players, 0, '人'))],
      ['日均独立玩家', K.esc(f(d.unique_per_day, 1))],
      ['新增玩家', K.esc(f(d.new_players, 0, '人'))],
      ['留存率', K.esc(f(d.retention, 1, '%')), '注册后一周内又上过线'],
      ['平均 TPS', K.esc(f(d.avg_tps, 2))],
      ['低 TPS 分钟', K.esc(f(d.low_tps, 0)), '1–15 TPS 的分钟数'],
      ['停机时长', K.esc(fmtSec(d.downtime)), '按分钟指标断档估算']
    ]);
  }

  /* ---------------- 本周 vs 上周 ---------------- */

  function deltaHtml(row) {
    if (!isNum(row.delta)) return '<span class="muted">–</span>';
    var d = Number(row.delta);
    if (d === 0) return '<span class="muted">持平</span>';
    var up = d > 0;
    /* 平均延迟涨了不是好事，但这里只表达「涨/跌」，好坏交给读者判断 */
    var color = up ? 'var(--ok)' : 'var(--danger)';
    var text = (up ? '+' : '') + (isNum(row.delta_pct)
      ? f(row.delta, Math.abs(d) < 10 ? 1 : 0) : f(row.delta, 0));
    var pct = isNum(row.delta_pct) ? '（' + (up ? '+' : '') + f(row.delta_pct, 1) + '%）' : '';
    return '<span style="color:' + color + '">' + K.esc(text) + K.esc(pct) + '</span>';
  }

  function fmtCell(label, v) {
    if (!isNum(v)) return '–';
    if (label === '游戏时长') return fmtSec(v);
    if (label === '平均延迟') return f(v, 1, 'ms');
    return f(v, 0);
  }

  function renderWeeks(w) {
    var box = document.getElementById('mc-ov-weeks');
    if (!box) return;
    w = w || {};
    var rows = w.rows || [];
    if (!rows.length) {
      box.innerHTML = '<p class="text-sm muted" style="padding:14px 0">暂无数据</p>';
      return;
    }
    var headHtml = '<tr><th>指标</th><th class="right">上周</th>' +
                   '<th class="right">本周</th><th class="right">变化</th></tr>';
    var bodyHtml = rows.map(function (r) {
      return '<tr><td>' + K.esc(r.label) + '</td>' +
        '<td class="right">' + K.esc(fmtCell(r.label, r.prev)) + '</td>' +
        '<td class="right">' + K.esc(fmtCell(r.label, r.cur)) + '</td>' +
        '<td class="right">' + deltaHtml(r) + '</td></tr>';
    }).join('');
    var range = '';
    if (w.current && w.current.start) {
      range = '本周从 ' + fmtTime(w.current.start) + ' 起算';
    }
    box.innerHTML = (range ? '<p class="hint" style="margin-bottom:8px">' + K.esc(range) + '</p>' : '') +
      '<div class="table-wrap"><table class="table"><thead>' + headHtml +
      '</thead><tbody>' + bodyHtml + '</tbody></table></div>';
  }

  /* ---------------- 服务器选择器 ---------------- */

  function paintNote() {
    var el = document.getElementById('mc-ov-note');
    if (el) el.hidden = (state.server !== 'all');
  }

  function fillServers(servers) {
    var sel = document.getElementById('stats-server');
    if (!sel) return;
    servers = servers || [];
    sel.innerHTML = '<option value="all">全部服务器</option>' + servers.map(function (s) {
      return '<option value="' + K.esc(s.id) + '">' + K.esc(s.name || s.id) + '</option>';
    }).join('');

    var exists = false;
    for (var i = 0; i < servers.length; i++) {
      if (String(servers[i].id) === String(state.server)) { exists = true; break; }
    }
    if (state.server !== 'all' && !exists) state.server = 'all';
    sel.value = state.server;
    paintNote();

    sel.addEventListener('change', function () {
      state.server = sel.value || 'all';
      try { localStorage.setItem(SERVER_KEY, state.server); } catch (e) {}
      paintNote();
      load();
    });
  }

  /* ---------------- 取数 ---------------- */

  function load() {
    return K.get(API.overview, { server: state.server, range: state.range }).then(function (res) {
      if (!K.page()) return;
      if (!res.ok) { WM.toast(res.message || '概览数据读取失败', 'danger'); return; }
      var d = res.data || {};
      renderNow(d.numbers);
      drawCharts(d, state.range);
      renderLast7(d.last7);
      renderWeeks(d.weeks);
    }).catch(function (err) {
      if (K.page()) WM.toast((err && err.message) || '概览数据读取失败', 'danger');
    });
  }

  /* ---------------- 启动 ---------------- */

  try {
    var saved = localStorage.getItem(SERVER_KEY);
    if (saved) state.server = saved;
  } catch (e) {}
  paintNote();

  K.segs('mc-ov-seg', function (v) {
    state.range = v || '24h';
    load();
  });

  K.get(API.meta).then(function (res) {
    if (!K.page()) return;
    if (!res.ok) WM.toast(res.message || '服务器列表读取失败', 'danger');
    else fillServers((res.data || {}).servers);
    return load();
  }).catch(function (err) {
    if (K.page()) WM.toast((err && err.message) || '服务器列表读取失败', 'danger');
    load();
  });
})();
'''


def _chart_box(cid: str, title: str, unit: str) -> str:
    """一张图的外壳：标题 + 单位 + 交给 SC.line 画的空盒子。"""
    return (
        '<div style="border:1px solid var(--border);border-radius:10px;padding:10px 12px;min-width:0">'
        '<div class="row between items-center" style="margin-bottom:4px;gap:8px">'
        '<b class="text-sm" style="min-width:0">%s</b>'
        '<span class="text-xs muted shrink-0">%s</span>'
        '</div>'
        '<div id="%s"></div>'
        '</div>' % (title, unit, cid)
    )


def get_html() -> str:
    actions = (
        '<select class="input" id="stats-server" style="max-width:200px" aria-label="服务器"></select>'
        + seg([("12h", "12 小时"), ("24h", "24 小时"), ("7d", "7 天"),
               ("30d", "30 天"), ("all", "全部")],
              "统计区间", on="24h", box_id="mc-ov-seg")
    )
    body = head("服务器概览", "此刻状态、在线趋势、近七天与本周对比", actions=actions)

    # 0) 「全部服务器」的说明 + 数据过期提示
    body += ('<div id="mc-ov-note" class="hint" style="margin:-4px 0 12px">'
             '全部服务器：在线人数为各服相加，TPS / 延迟等指标取平均。</div>'
             '<div id="mc-ov-stale" class="hint" style="margin:-4px 0 12px" hidden></div>')

    # 1) 此刻
    body += card("此刻", "来自最近一次上报；峰值分最近 48 小时与历史最高两个口径。",
                 icon="dashboard", body_id="mc-ov-now")

    # 2) 趋势：人数与 TPS 分开，避免混轴
    body += card(
        "在线趋势", "区间由右上角按钮决定；人数与 TPS 刻度不同，分两张图。",
        icon="line-chart",
        body='<div class="grid cols-2" style="gap:12px">%s%s</div>' % (
            _chart_box("mc-ov-players", "在线玩家", "人"),
            _chart_box("mc-ov-tps", "TPS", "TPS")))

    # 3) 近 7 天
    body += card("近 7 天", "独立玩家、新增、留存与稳定性；不随区间切换变化。",
                 icon="calendar", body_id="mc-ov-last7")

    # 4) 本周 vs 上周
    body += card("本周对比上周", "周一起算；延迟涨跌不代表好坏，自己判断。",
                 icon="bar-chart", body_id="mc-ov-weeks")

    return '<div id="mc-root"><style>%s</style>%s<script>%s%s</script></div>' % (
        STATS_CSS, body, STATS_JS, _JS)