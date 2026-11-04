"""
在线活动页（服务器数据栏目）
==============================

回答「人什么时候来、来多久、新来的第一眼看到多少人」。

四个视图共用一个 `#mc-av-*` 区域，一次只画一种：

* **按天** —— 上线玩家数柱状 + 游戏时长柱状（两个单位，两张图）；
* **按小时** —— 一天 24 格的分布，看玩家活跃在哪个时段；
* **日历** —— 最近一个月每天的热力块，缺哪天一眼能看出来；
* **热力图** —— 星期 × 小时，看「周末晚八点」这类规律。

三个写下来能省事儿的点：

1. **按小时视图必须把 24 个小时补全**。后端只返回「有会话的小时」，缺的小时是
   「真没人上线」而不是「没采到」—— 这里补 0，图才是完整的 24 格。
2. **日历 / 热力图不画坐标轴**。后端已经用本地时区把 `start_ts` 切成「哪一天」
   和「星期几 + 几点」，前端只负责上色，不再做一次时区换算。
3. **「首次进服」单独一张卡**。它统计的是新玩家第一次进服那一刻服务器上有几个
   人 —— 跟上面按区间的活跃度不是一回事，混在一起会被误读成区间指标。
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
    activity: '/api/mc/admin/stats/activity'
  };

  var SERVER_KEY = 'mc-stats-server';

  var state = { server: 'all', range: '30d', view: 'day' };

  /* ---------------- 格式化 ---------------- */

  function isNum(v) {
    return v !== null && v !== undefined && v !== '' && isFinite(Number(v));
  }

  function f(v, digits, unit) {
    if (!isNum(v)) return '–';
    var n = Number(v);
    var s = digits ? n.toFixed(digits) : String(Math.round(n));
    return unit ? s + unit : s;
  }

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

  function dayLabel(ts) {
    var d = new Date(Number(ts) * 1000);
    if (isNaN(d.getTime())) return '';
    return pad2(d.getMonth() + 1) + '-' + pad2(d.getDate());
  }

  function scReady() {
    return typeof SC !== 'undefined' && SC && typeof SC.bars === 'function';
  }

  function noChart(box) {
    if (box) {
      box.innerHTML = '<p class="text-sm muted" style="padding:18px 0;text-align:center">' +
        '图表库没加载，数据在下面的表格里</p>';
    }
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
      items.map(function (it) { return tile(it[0], it[1], it[2]); }).join('') + '</div>';
  }

  /* ---------------- 视图切换：识字 ---------------- */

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

  /* ---------------- 画图 ---------------- */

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
      SC.bars(box1, { labels: hl, values: hv, unit: '人', height: 200, color: 'var(--primary)' });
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
                    color: 'var(--primary)' });
    if (box2) {
      SC.bars(box2, { labels: labels, values: hours, unit: ' 小时', height: 200,
                      color: 'var(--ok)' });
    }
  }

  /* ---------------- 区间概况表 ---------------- */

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

  /* ---------------- 首次进服 ---------------- */

  function renderInsights(d) {
    d = d || {};
    tiles('mc-av-insights', [
      ['首次进服时服务器人数', K.esc(f(d.first_join_online_avg, 1, '人')),
       '进服那一小时的平均在线'],
      ['首次进服平均时长', K.esc(fmtSec(d.first_session_avg))],
      ['首次进服时长中位数', K.esc(fmtSec(d.first_session_median))],
      ['单人上线次数', K.esc(f(d.lone_joins, 0)),
       '进服时服务器上只有他一个'],
      ['其中新玩家', K.esc(f(d.lone_new_joins, 0))]
    ]);
  }

  /* ---------------- 服务器选择器 ---------------- */

  function paintNote() {
    var el = document.getElementById('mc-av-note');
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
    return K.get(API.activity, {
      server: state.server, range: state.range, view: state.view
    }).then(function (res) {
      if (!K.page()) return;
      if (!res.ok) { WM.toast(res.message || '活动数据读取失败', 'danger'); return; }
      var d = res.data || {};
      drawActivity(d.view || state.view, d.series);
      renderBlocks(d.numbers);
      renderInsights(d.insights);
    }).catch(function (err) {
      if (K.page()) WM.toast((err && err.message) || '活动数据读取失败', 'danger');
    });
  }

  /* ---------------- 启动 ---------------- */

  try {
    var saved = localStorage.getItem(SERVER_KEY);
    if (saved) state.server = saved;
  } catch (e) {}
  paintNote();

  K.segs('mc-av-view', function (v) {
    state.view = v || 'day';
    load();
  });
  K.segs('mc-av-seg', function (v) {
    state.range = v || '30d';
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


def _chart_box(cid: str, title: str, unit: str, *, wrap_id: str = "",
               title_id: str = "", unit_id: str = "") -> str:
    """一张图的外壳。三个 id 都给了就允许 JS 改标题（切视图时用）。"""
    return (
        '<div%s style="border:1px solid var(--border);border-radius:10px;'
        'padding:10px 12px;min-width:0">'
        '<div class="row between items-center" style="margin-bottom:4px;gap:8px">'
        '<b class="text-sm" style="min-width:0"%s>%s</b>'
        '<span class="text-xs muted shrink-0"%s>%s</span>'
        '</div>'
        '<div id="%s"></div>'
        '</div>' % (
            (' id="%s"' % wrap_id) if wrap_id else "",
            (' id="%s"' % title_id) if title_id else "", title,
            (' id="%s"' % unit_id) if unit_id else "", unit,
            cid)
    )


def get_html() -> str:
    actions = (
        '<select class="input" id="stats-server" style="max-width:200px" aria-label="服务器"></select>'
        + seg([("24h", "24 小时"), ("7d", "7 天"), ("30d", "30 天"), ("all", "全部")],
              "统计区间", on="30d", box_id="mc-av-seg")
    )
    body = head("在线活动", "人什么时候来、来多久、新来的第一眼看到多少人", actions=actions)

    body += ('<div id="mc-av-note" class="hint" style="margin:-4px 0 12px">'
             '全部服务器：上线记录按玩家去重合并，同一人在两台服上线只算一次。</div>')

    # 1) 分布图：视图切换放在卡片头上
    view_seg = seg([("day", "按天"), ("hour", "按小时"), ("calendar", "日历"),
                    ("punch", "热力图")],
                   "视图", on="day", box_id="mc-av-view")
    body += card(
        "分布", "四种图共用一块画布；区间由右上角按钮决定。",
        icon="bar-chart", actions=view_seg,
        body='<div class="grid cols-2" style="gap:12px">%s%s</div>' % (
            _chart_box("mc-av-chart1", "每日上线玩家数", "人",
                       title_id="mc-av-t1", unit_id="mc-av-u1"),
            _chart_box("mc-av-chart2", "每日游戏时长", "小时",
                       wrap_id="mc-av-wrap2", title_id="mc-av-t2", unit_id="mc-av-u2")))

    # 2) 区间概况
    body += card("活跃概况", "30 天 / 7 天 / 24 小时三档，不随上方区间切换变化。",
                 icon="tachometer", body_id="mc-av-blocks")

    # 3) 首次进服
    body += card("首次进服", "新玩家第一次进服时的情况；不随上方区间切换。",
                 icon="user-plus", body_id="mc-av-insights")

    return '<div id="mc-root"><style>%s</style>%s<script>%s%s</script></div>' % (
        STATS_CSS, body, STATS_JS, _JS)