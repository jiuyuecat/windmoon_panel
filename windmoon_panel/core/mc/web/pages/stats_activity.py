"""
在线活动页（服务器数据栏目）
============================

原来这四块（在线活动 / 玩家概况 / 玩家会话 / 地理位置）是「玩家数据」页里的
四个 tab，现在拆成独立页面 —— 本文件是「在线活动」。

3.12.10 起「玩家概况」页删了，它的「当前玩家数」「玩家趋势」两块并进这一页：
数据从 `/overview` 接口一起取，前端不再单独发请求。

这一页的内容：此刻的实时数字、当前玩家数（五档分组）、玩家趋势、在线趋势折线、
近 7 天汇总、近 7 天对比前 7 天、四种视图的分布图、区间概况表。

用两个接口：
- `/api/mc/admin/stats/overview` —— 此刻 + 当前玩家数 + 趋势 + 近 7 天 + 对比（不随区间变）
- `/api/mc/admin/stats/activity` —— 分布视图 + 区间概况（随区间变）
"""

from ..kit import card, seg
from ..stats_kit import STATS_CSS, STATS_JS
from .stats_common import SERVER_SELECT_HTML, common_js, page_head

_JS = r"""
(function () {
  'use strict';
""" + common_js() + r"""
  var root = document.getElementById('mc-root');
  if (!root) return;

  var state = { server: 'all', range: '7d', view: 'day' };

  /* ---------------- 概览：此刻 ---------------- */

  function renderNow(n) {
    n = n || {};
    var lp = n.last_peak || {}, bp = n.best_peak || {};
    tiles('mc-ov-now', [
      ['当前在线', K.esc(f(n.online, 0, '人'))],
      ['活跃玩家', K.esc(f(n.regular_players, 0, '人'))],
      ['48 小时峰值', K.esc(f(lp.value, 0, '人')), fmtTime(lp.ts)],
      ['历史最高在线', K.esc(f(bp.value, 0, '人')), fmtTime(bp.ts)],
      ['累计玩家数', K.esc(f(n.total_players, 0, '人'))],
      ['已运行时长', K.esc(fmtSec(n.uptime))],
      ['上线次数', K.esc(f(n.sessions, 0))],
      ['平均每次在线', K.esc(fmtSec(n.avg_session))],
      ['人均游戏时长', K.esc(fmtSec(n.playtime_per_player))],
      ['总游戏时长', K.esc(fmtSec(n.playtime))]
    ]);

    /* 数据过期时给一句提示：面板还活着但桥上不来的时候，数字会一直是旧的 */
    var note = document.getElementById('mc-ov-stale');
    if (note) {
      if (n.stale) {
        note.hidden = false;
        note.textContent = '最近一次上报是 ' + (fmtTime(n.last_ts) || '很久以前') +
          '，桥插件可能没连上，上面的数字是那一刻的。';
      } else {
        note.hidden = true;
      }
    }
  }

  /* ---------------- 概览：在线趋势 ---------------- */

  function pointsOf(series, key) {
    var out = [];
    for (var i = 0; i < series.length; i++) {
      var y = (series[i] || {})[key];
      if (!isNum(y)) continue;
      out.push({ x: Number(series[i].ts), y: Number(y) });
    }
    return out;
  }

  /* 单张折线，画法跟性能页的小图一致：一条线、一个单位、4 条横向刻度

     高度用 'fill'（撑满卡片）而不是写死像素：这一行的卡片高度是由右边
     「近 7 天」那几个磁贴决定的（grid 默认 stretch，两列一样高），图写死
     高度就会在卡片下方留一大片空白。 */
  function drawTrend(d, range) {
    var box = document.getElementById('mc-ov-players');
    if (!box) return;
    if (!scReady()) { noChart(box); return; }
    var pts = pointsOf((d && d.series) || [], 'players');
    SC.line(box, {
      series: [{ name: '在线玩家', points: pts, color: 'var(--primary)' }],
      unit: '人',
      height: 'fill',
      yTicks: 4,
      yInt: true,
      /* 数据点是按小时的，中间有 29 小时的停机空档。不断开的话折线会从
         停机前一路连到停机后，看着像在线人数暴跌 —— 其实那段压根没数据。 */
      gapFactor: 3,
      xLabels: pts.map(function (p) { return axisLabel(p.x, range); })
    });
  }

  /* ---------------- 概览：当前玩家数（五档分组） ----------------
     横条列表比饼图好读 —— 五档的数值直接写在条尾，不用在扇形上估角度；
     分组名也不会被挤成竖排。 */

  /* 五档分组的显示名。接口的 `groups` 优先，没给就按契约写死。 */
  function groupLabels(d) {
    var g = (d && d.groups) || [];
    if (Object.prototype.toString.call(g) === '[object Array]' && g.length) return g;
    return ['不活跃', '偶尔上线', '经常上线', '活跃', '非常活跃'].slice();
  }

  function drawCurrent(d) {
    var box = document.getElementById('mc-ov-current');
    if (!box) return;
    var labels = groupLabels(d);
    var cur = (d && d.current) || {};
    /* 图上按「非常活跃 → 不活跃」排：越活跃越靠前，和图例顺序一致 */
    var order = [];
    for (var i = labels.length - 1; i >= 0; i--) order.push(i);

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
      var gi = order[ci];
      var v = cur[String(gi)];
      var n = isNum(v) ? Number(v) : 0;
      var pct = total ? (n / total * 100) : 0;
      var w = maxv ? (n / maxv * 100) : 0;
      rowsHtml +=
        '<div class="row items-center gap-2" style="padding:7px 0;border-top:1px solid var(--border)">' +
          '<span class="text-sm" style="width:74px;flex:none">' + K.esc(String(labels[gi])) + '</span>' +
          '<span style="flex:1 1 auto;height:8px;border-radius:4px;background:var(--border);overflow:hidden">' +
            '<i style="display:block;height:100%;width:' + w.toFixed(1) + '%;background:' +
              groupColor(gi) + '"></i>' +
          '</span>' +
          '<b class="text-sm" style="width:38px;flex:none;text-align:right">' + K.esc(f(n, 0)) + '</b>' +
          '<span class="hint" style="width:48px;flex:none;text-align:right">' +
            K.esc(pct.toFixed(1) + '%') + '</span>' +
        '</div>';
    }
    box.innerHTML = rowsHtml
      ? ('<div style="padding:2px 0 4px">' + rowsHtml + '</div>')
      : emptyBox('还没有玩家');
  }

  /* ---------------- 概览：趋势 + 流动 ----------------
     原来这两块在「玩家概况」页：趋势是时长/挂机的几个数，流动是新玩家
     转活跃、活跃掉出活跃档两个数。玩家概况页删了，两块并到这儿。

     「玩家总数」「活跃玩家」没有搬过来 —— 「此刻」卡里已经有了，
     同一页放两份一样的数字没意义。 */

  function drawTrends(d) {
    var box = document.getElementById('mc-ov-trends');
    if (!box) return;
    var t = (d && d.trends) || {};
    var ins = (d && d.insights) || {};
    box.innerHTML = '<div class="grid cols-auto" style="gap:12px">' +
      tile('人均游戏时长', fmtSec(t.playtime_avg)) +
      tile('挂机占比', fmtPct(t.afk_pct)) +
      tile('活跃玩家人均游戏时长', fmtSec(t.regular_playtime_avg)) +
      tile('活跃玩家挂机占比', fmtPct(t.regular_afk_pct)) +
      tile('新玩家转为活跃玩家', f(ins.new_to_regular, 0)) +
      tile('活跃玩家转为不活跃', f(ins.regular_to_inactive, 0)) +
    '</div>';
  }

  /* ---------------- 概览：近 7 天 ---------------- */

  function renderLast7(d) {
    d = d || {};
    tiles('mc-ov-last7', [
      ['上线玩家数', K.esc(f(d.unique_players, 0, '人'))],
      ['日均上线玩家数', K.esc(f(d.unique_per_day, 1))],
      ['新增玩家', K.esc(f(d.new_players, 0, '人'))],
      ['留存率', K.esc(f(d.retention, 1, '%'))],
      ['首次进服平均时长', K.esc(fmtSec(d.first_session_avg))],
      ['停机时长', K.esc(fmtSec(d.downtime))]
    ]);
  }

  /* ---------------- 概览：近 7 天 vs 前 7 天 ---------------- */

  /* 变化列按行的语义格式化：游戏时长是秒，要显示成「-1小时47分钟」而不是 -327531 */
  function fmtDelta(label, v) {
    if (!isNum(v)) return '–';
    if (label === '游戏时长') return fmtSecSigned(v);
    if (label === '平均延迟') return (v > 0 ? '+' : '') + f(v, 1, 'ms');
    return (v > 0 ? '+' : '') + f(v, 0);
  }

  /* 这一列的颜色按「涨了是好是坏」来定，不能一律「涨=绿、跌=红」。

     表里绝大多数指标都是涨了好（上线玩家数、游戏时长、上线次数），但
     **平均延迟涨了是坏事** —— 延迟高说明服务器卡/网络差。之前不区分，
     延迟涨了也染成绿色，看着像在报喜。

     方向由后端在 `good_when_up` 里给（加新指标时后端说了算，前端不用改）；
     老接口没这个字段时退回按名字判断。 */
  var BAD_WHEN_UP = { '平均延迟': true };

  function isBadWhenUp(row) {
    if (typeof row.good_when_up === 'boolean') return !row.good_when_up;
    return !!BAD_WHEN_UP[row.label];
  }

  function deltaHtml(row) {
    if (!isNum(row.delta)) return '<span class="muted">–</span>';
    var d = Number(row.delta);
    if (d === 0) return '<span class="muted">持平</span>';
    var up = d > 0;
    /* 涨了是坏事 → 涨红跌绿；否则涨绿跌红 */
    var good = isBadWhenUp(row) ? !up : up;
    var color = good ? 'var(--ok)' : 'var(--danger)';
    var text = fmtDelta(row.label, d);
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
    var headHtml = '<tr><th>指标</th><th class="right">前 7 天</th>' +
                   '<th class="right">近 7 天</th><th class="right">变化</th></tr>';
    var bodyHtml = rows.map(function (r) {
      return '<tr><td>' + K.esc(r.label) + '</td>' +
        '<td class="right">' + K.esc(fmtCell(r.label, r.prev)) + '</td>' +
        '<td class="right">' + K.esc(fmtCell(r.label, r.cur)) + '</td>' +
        '<td class="right">' + deltaHtml(r) + '</td></tr>';
    }).join('');
    box.innerHTML = '<div class="table-wrap"><table class="table"><thead>' + headHtml +
      '</thead><tbody>' + bodyHtml + '</tbody></table></div>';
  }

  /* ---------------- 活动：分布 ---------------- */

  var VIEWS = {
    day:      { t1: '每日上线玩家数', u1: '人', t2: '每日游戏时长', u2: '小时' },
    hour:     { t1: '时段分布（上线玩家数）', u1: '人' },
    calendar: { t1: '每日活跃日历', u1: '人' },
    punch:    { t1: '上线时间分布（星期 × 小时）', u1: '次' }
  };

  function setTitles(view) {
    var cfg = VIEWS[view] || VIEWS.day;
    var t1 = document.getElementById('mc-av-t1');
    var u1 = document.getElementById('mc-av-u1');
    if (t1) t1.textContent = cfg.t1;
    if (u1) u1.textContent = cfg.u1;
    var box2 = document.getElementById('mc-av-wrap2');
    if (box2) box2.hidden = !cfg.t2;
    /* 只有一张图的时候（日历 / 热力图），它要铺满整行 —— 否则右边空一半 */
    var grid = document.getElementById('mc-av-grid');
    if (grid) grid.style.gridTemplateColumns = cfg.t2 ? '' : 'minmax(0,1fr)';
    if (cfg.t2) {
      var t2 = document.getElementById('mc-av-t2');
      var u2 = document.getElementById('mc-av-u2');
      if (t2) t2.textContent = cfg.t2;
      if (u2) u2.textContent = cfg.u2;
    }
  }

  function drawActivity(view, series) {
    series = series || [];
    setTitles(view);
    var box1 = document.getElementById('mc-av-chart1');
    var box2 = document.getElementById('mc-av-chart2');
    if (!box1) return;

    if (!scReady()) { noChart(box1); if (box2) noChart(box2); return; }

    if (view === 'calendar') {
      var days = [];
      for (var i = 0; i < series.length; i++) {
        days.push({ ts: Number(series[i].ts), value: Number(series[i].value || 0) });
      }
      SC.calendar(box1, { days: days, height: 190, unit: ' 人' });
      if (box2) { box2.innerHTML = ''; }
      return;
    }

    if (view === 'punch') {
      var cells = [];
      for (var j = 0; j < series.length; j++) {
        cells.push({
          weekday: Number(series[j].weekday), hour: Number(series[j].hour),
          count: Number(series[j].count || 0)
        });
      }
      SC.punch(box1, { cells: cells, height: 200 });
      if (box2) { box2.innerHTML = ''; }
      return;
    }

    if (view === 'hour') {
      /* 补全 24 格：后端只给「有会话的小时」，缺的是真没人，补 0 */
      var byHour = {};
      for (var k = 0; k < series.length; k++) {
        byHour[Number(series[k].hour)] = Number(series[k].unique_players || 0);
      }
      var hl = [], hv = [];
      for (var h = 0; h < 24; h++) {
        hl.push(h + '时');
        hv.push(byHour[h] || 0);
      }
      SC.bars(box1, { labels: hl, values: hv, unit: '人', height: 200, color: 'var(--primary)',
                      yInt: true });
      if (box2) box2.innerHTML = '';
      return;
    }

    /* day */
    var labels = [], players = [], hours = [];
    for (var m = 0; m < series.length; m++) {
      labels.push(dayLabel(series[m].day));
      players.push(Number(series[m].unique_players || 0));
      hours.push(Number(series[m].playtime || 0) / 3600);
    }
    SC.bars(box1, { labels: labels, values: players, unit: '人', height: 200,
                    color: 'var(--primary)', yInt: true });
    if (box2) {
      SC.bars(box2, { labels: labels, values: hours, unit: ' 小时', height: 200,
                      color: 'var(--ok)' });
    }
  }

  /* ---------------- 活动：区间概况表 ---------------- */

  var BLOCK_ROWS = [
    { label: '上线玩家数',      key: 'unique_players',  fmt: function (v) { return f(v, 0); } },
    { label: '日均上线玩家数',  key: 'unique_per_day',  fmt: function (v) { return f(v, 1); } },
    { label: '新增玩家',      key: 'new_players',     fmt: function (v) { return f(v, 0); } },
    { label: '日均新增',      key: 'new_per_day',     fmt: function (v) { return f(v, 1); } },
    { label: '留存率',        key: 'retention',       fmt: function (v) { return f(v, 1, '%'); } },
    { label: '游戏时长',      key: 'playtime',        fmt: fmtSec },
    { label: '日均时长',      key: 'playtime_per_day', fmt: fmtSec },
    { label: '平均每次在线',      key: 'avg_session',     fmt: fmtSec },
    { label: '上线次数',        key: 'sessions',        fmt: function (v) { return f(v, 0); } }
  ];

  var BLOCK_COLS = [['30d', '30 天'], ['7d', '7 天'], ['24h', '24 小时']];

  function renderBlocks(numbers) {
    var box = document.getElementById('mc-av-blocks');
    if (!box) return;
    numbers = numbers || {};
    var headHtml = '<tr><th>指标</th>' + BLOCK_COLS.map(function (c) {
      return '<th class="right">' + K.esc(c[1]) + '</th>';
    }).join('') + '</tr>';
    var bodyHtml = BLOCK_ROWS.map(function (r) {
      return '<tr><td>' + K.esc(r.label) + '</td>' + BLOCK_COLS.map(function (c) {
        var block = numbers[c[0]] || {};
        return '<td class="right">' + K.esc(r.fmt(block[r.key])) + '</td>';
      }).join('') + '</tr>';
    }).join('');
    box.innerHTML = '<div class="table-wrap"><table class="table"><thead>' + headHtml +
      '</thead><tbody>' + bodyHtml + '</tbody></table></div>';
  }

  /* ---------------- 取数 ---------------- */

  function loadActivity() {
    return K.get(ACTIVITY_API, { server: state.server, range: state.range, view: state.view })
      .then(function (res) {
        if (!K.page()) return;
        if (!res.ok) { failed('活动数据', res); return; }
        var d = res.data || {};
        drawActivity(d.view || state.view, d.series);
        renderBlocks(d.numbers);
      }).catch(function (err) {
        if (K.page()) WM.toast((err && err.message) || '活动数据读取失败', 'danger');
      });
  }

  function loadOverview() {
    return K.get(OVERVIEW_API, { server: state.server, range: state.range })
      .then(function (res) {
        if (!K.page()) return;
        if (!res.ok) { failed('概览数据', res); return; }
        var o = res.data || {};
        renderNow(o.numbers);
        drawTrend(o, state.range);
        drawCurrent(o);
        drawTrends(o);
        renderLast7(o.last7);
        renderWeeks(o.weeks);
      }).catch(function (err) {
        if (K.page()) WM.toast((err && err.message) || '概览数据读取失败', 'danger');
      });
  }

  /* 统一的失败处理：提示一句，画面保持原样，绝不清成白屏 */
  function failed(tag, res) {
    if (!K.page()) return;
    WM.toast((res && res.message) || (tag + '读取失败'), 'danger');
  }

  function loadAll() {
    return Promise.all([loadOverview(), loadActivity()]);
  }

  /* ================= 接线 ================= */

  K.segs('mc-av-seg', function (v) {
    state.range = v || '7d';
    loadAll();
  });
  K.segs('mc-av-view', function (v) {
    state.view = v || 'day';
    loadActivity();
  });

  /* ================= 启动 ================= */

  initServerSelect(function (server) {
    state.server = server;
    loadAll();
  });
})();
"""


def _chart_box(cid: str, title: str, unit: str, *, wrap_id: str = "",
               title_id: str = "", unit_id: str = "", fill: bool = False) -> str:
    """一张图的外壳。三个 id 都给了就允许 JS 改标题（切视图时用）。

    fill=True：外壳跟着卡片一起长高，图撑满剩下的空间（不写死高度）。
    """
    return (
        '<div%s class="chart-box%s" style="border:1px solid var(--border);'
        'border-radius:10px;padding:10px 12px;min-width:0%s">'
        '<div class="row between items-center" style="margin-bottom:4px;gap:8px">'
        '<b class="text-sm" style="min-width:0"%s>%s</b>'
        '<span class="text-xs muted shrink-0"%s>%s</span>'
        '</div>'
        '<div id="%s"></div>'
        '</div>' % (
            (' id="%s"' % wrap_id) if wrap_id else "",
            " chart-box--fill" if fill else "",
            ";display:flex;flex-direction:column;height:100%" if fill else "",
            (' id="%s"' % title_id) if title_id else "", title,
            (' id="%s"' % unit_id) if unit_id else "", unit,
            cid)
    )


def get_html() -> str:
    # 视图按钮放在「分布」卡片的卡头里（只有那张图会跟着视图变）；
    # 区间按钮跟服务器选择器并排放页面右上角（性能页也是这个排法）：
    # 区间同时管着概览和分布两半页，放页头才不用滚回上面来切。
    view_seg = seg([("day", "按天"), ("hour", "按小时"), ("calendar", "日历"),
                    ("punch", "热力图")],
                   "视图", on="day", box_id="mc-av-view")
    range_seg = seg([("12h", "12 小时"), ("24h", "24 小时"), ("7d", "7 天"),
                      ("30d", "30 天"), ("all", "全部")],
                     "统计区间", on="7d", box_id="mc-av-seg")

    body = page_head("在线活动", actions=range_seg + SERVER_SELECT_HTML)
    body += (
        '<div id="mc-ov-stale" class="hint" style="margin:-4px 0 12px" hidden></div>'
        + card("此刻", "", icon="dashboard", body_id="mc-ov-now")
        # 「当前玩家数」「玩家趋势」原来在「玩家概况」页，那页删了，两块搬过来。
        # 两列并排：左边五条横条，右边六个磁贴，高度差不多齐。
        + '<div class="grid cols-2" style="gap:12px">'
        + card("当前玩家数", "",
               icon="bar-chart", body_id="mc-ov-current")
        + card("玩家趋势", "",
               icon="line-chart", body_id="mc-ov-trends")
        + '</div>'
        + '<div class="grid split-r" style="gap:12px">'
        + card("在线趋势", "",
               icon="line-chart",
               body=_chart_box("mc-ov-players", "在线玩家", "人", fill=True),
               cls="card--stretch")
        + card("近 7 天", "", icon="calendar", body_id="mc-ov-last7")
        + '</div>'
        + card("近 7 天对比前 7 天", "", icon="bar-chart", body_id="mc-ov-weeks")
        + card(
            "分布", "",
            icon="bar-chart", actions=view_seg,
            body='<div class="grid cols-2" id="mc-av-grid" style="gap:12px">%s%s</div>' % (
                _chart_box("mc-av-chart1", "每日上线玩家数", "人",
                           wrap_id="mc-av-wrap1", title_id="mc-av-t1", unit_id="mc-av-u1"),
                _chart_box("mc-av-chart2", "每日游戏时长", "小时",
                           wrap_id="mc-av-wrap2", title_id="mc-av-t2", unit_id="mc-av-u2")))
        + card("活跃概况", "", icon="tachometer", body_id="mc-av-blocks")
    )

    return '<div id="mc-root"><style>%s</style>%s<script>%s%s</script></div>' % (
        STATS_CSS, body, STATS_JS, _JS)
