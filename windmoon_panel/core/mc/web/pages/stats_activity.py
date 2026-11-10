"""
在线活动页（服务器数据栏目）
============================

原来这四块（在线活动 / 玩家概况 / 玩家会话 / 地理位置）是「玩家数据」页里的
四个 tab，现在拆成四个独立页面 —— 本文件是「在线活动」。

这一页的内容：此刻的实时数字、在线趋势折线、近 7 天汇总、近 7 天对比前 7 天、
四种视图的分布图、区间概况表、首次进服统计。

用两个接口：
- `/api/mc/admin/stats/overview` —— 此刻 + 趋势 + 近 7 天 + 对比（不随区间变）
- `/api/mc/admin/stats/activity` —— 分布视图 + 区间概况 + 首次进服（随区间变）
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
      ['已运行时长', K.esc(fmtSec(n.uptime))],
      ['48 小时峰值', K.esc(f(lp.value, 0, '人')), fmtTime(lp.ts)],
      ['历史最高在线', K.esc(f(bp.value, 0, '人')), fmtTime(bp.ts)],
      ['累计玩家数', K.esc(f(n.total_players, 0, '人'))],
      ['活跃玩家', K.esc(f(n.regular_players, 0, '人'))],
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

  /* ---------------- 概览：近 7 天 ---------------- */

  function renderLast7(d) {
    d = d || {};
    tiles('mc-ov-last7', [
      ['上线玩家数', K.esc(f(d.unique_players, 0, '人'))],
      ['日均上线玩家数', K.esc(f(d.unique_per_day, 1))],
      ['新增玩家', K.esc(f(d.new_players, 0, '人'))],
      ['留存率', K.esc(f(d.retention, 1, '%'))],
      ['平均 TPS', K.esc(f(d.avg_tps, 2))],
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

  function deltaHtml(row) {
    if (!isNum(row.delta)) return '<span class="muted">–</span>';
    var d = Number(row.delta);
    if (d === 0) return '<span class="muted">持平</span>';
    var up = d > 0;
    /* 平均延迟涨了不是好事，但这里只表达「涨/跌」，好坏交给读者判断 */
    var color = up ? 'var(--ok)' : 'var(--danger)';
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

  /* ---------------- 活动：首次进服 ---------------- */

  function renderInsights(d) {
    d = d || {};
    tiles('mc-av-insights', [
      ['首次进服时服务器人数', K.esc(f(d.first_join_online_avg, 1, '人'))],
      ['首次进服平均时长', K.esc(fmtSec(d.first_session_avg))],
      ['首次进服时长中位数', K.esc(fmtSec(d.first_session_median))],
      ['单人上线次数', K.esc(f(d.lone_joins, 0))],
      ['其中新玩家', K.esc(f(d.lone_new_joins, 0))]
    ]);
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
        renderInsights(d.insights);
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
    # 区间按钮放页面顶部（它同时管着概览和分布两半页）。
    view_seg = seg([("day", "按天"), ("hour", "按小时"), ("calendar", "日历"),
                    ("punch", "热力图")],
                   "视图", on="day", box_id="mc-av-view")
    range_seg = seg([("12h", "12 小时"), ("24h", "24 小时"), ("7d", "7 天"),
                      ("30d", "30 天"), ("all", "全部")],
                     "统计区间", on="7d", box_id="mc-av-seg")

    body = page_head("在线活动", actions=SERVER_SELECT_HTML)
    body += (
        '<div class="row items-center" style="justify-content:flex-end;margin:-6px 0 12px">'
        + range_seg +
        '</div>'
        + '<div id="mc-ov-stale" class="hint" style="margin:-4px 0 12px" hidden></div>'
        + card("此刻", "", icon="dashboard", body_id="mc-ov-now")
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
            body='<div class="grid cols-2" style="gap:12px">%s%s</div>' % (
                _chart_box("mc-av-chart1", "每日上线玩家数", "人",
                           title_id="mc-av-t1", unit_id="mc-av-u1"),
                _chart_box("mc-av-chart2", "每日游戏时长", "小时",
                           wrap_id="mc-av-wrap2", title_id="mc-av-t2", unit_id="mc-av-u2")))
        + card("活跃概况", "", icon="tachometer", body_id="mc-av-blocks")
        + card("首次进服", "", icon="user-plus", body_id="mc-av-insights")
    )

    return '<div id="mc-root"><style>%s</style>%s<script>%s%s</script></div>' % (
        STATS_CSS, body, STATS_JS, _JS)
