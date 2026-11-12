"""
在线活动页（服务器数据栏目）
============================

原来这四块（在线活动 / 玩家概况 / 玩家会话 / 地理位置）是「玩家数据」页里的
四个 tab，现在拆成独立页面 —— 本文件是「在线活动」。

3.12.10 起「玩家概况」页删了，它的「当前玩家数」「玩家趋势」两块并进这一页：
数据从 `/overview` 接口一起取，前端不再单独发请求。

这一页的内容：此刻的实时数字、当前玩家数（五档分组）、近 7 天汇总、
玩家趋势（在线趋势柱状图）、玩家概况（时长/流动磁贴）、近 7 天对比
前 7 天、区间概况表。统计区间选择器已删 —— 这一页所有窗口统一
「近 7 天」，趋势图固定按天。

用两个接口：
- `/api/mc/admin/stats/overview` —— 此刻 + 当前玩家数 + 在线趋势 + 概况磁贴
  + 近 7 天 + 对比
- `/api/mc/admin/stats/activity` —— 区间概况（30天/7天/24小时三列固定口径）
"""

from ..kit import card
from ..stats_kit import STATS_CSS, STATS_JS
from .stats_common import SERVER_SELECT_HTML, common_js, page_head

_JS = r"""
(function () {
  'use strict';
""" + common_js() + r"""
  var root = document.getElementById('mc-root');
  if (!root) return;

  var state = { server: 'all' };

  /* ---------------- 概览：此刻 ---------------- */

  /* 峰值磁贴的标签带上时间：「历史最高在线（11-11 14:53）」一行，值单独一行。
     原来时间是塞在值下面的小字，两个数字挨着看容易连读成
     「3人 11-11 14:53」，反而认不出哪个是人数。 */
  function peakLabel(name, ts) {
    var t = fmtTime(ts);
    return t ? (name + '（' + t + '）') : name;
  }

  function renderNow(n) {
    n = n || {};
    var bp = n.best_peak || {};
    tiles('mc-ov-now', [
      ['当前在线', K.esc(f(n.online, 0, '人'))],
      ['活跃玩家', K.esc(f(n.regular_players, 0, '人'))],
      ['今日累计上线玩家', K.esc(f(n.today_players, 0, '人'))],
      [peakLabel('历史最高在线', bp.ts), K.esc(f(bp.value, 0, '人'))],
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

  /* ---------------- 概览：在线趋势（柱状图） ----------------

     原来是折线。折线在小屏幕上还行，但这图大部分时间只有十几个点，
     中间停机的空档会把线拉成一条长斜线，看不出「哪天人多」；柱子一眼
     就能比高低。固定按天分桶（后端分好再回来），粒度切换随 12h/24h
     区间选择器一起删了。 */

  function drawOnline(d) {
    var box = document.getElementById('mc-ov-players');
    if (!box) return;
    if (!scReady()) { noChart(box); return; }
    var rows = (d && d.series) || [];
    var labels = [], vals = [];
    for (var i = 0; i < rows.length; i++) {
      labels.push(dayLabel(rows[i].ts));
      vals.push(Number(rows[i].players || 0));
    }
    /* 按天看一周只有 7 根柱子，默认 240 的高度会显得又矮又胖；190 更紧凑 */
    SC.bars(box, {
      labels: labels,
      values: vals,
      unit: '人',
      height: 190,
      color: 'var(--primary)',
      yInt: true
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
        '<div class="row items-center gap-2" style="flex:1;border-top:1px solid var(--border)">' +
          /* 标签右对齐：各种字数的标签到进度条的距离一样宽 */
          '<span class="text-sm" style="width:74px;flex:none;text-align:right">' +
            K.esc(String(labels[gi])) + '</span>' +
          '<span style="flex:1 1 auto;height:8px;border-radius:4px;background:var(--border);overflow:hidden">' +
            '<i style="display:block;height:100%;width:' + w.toFixed(1) + '%;background:' +
              groupColor(gi) + '"></i>' +
          '</span>' +
          /* 人数、百分比左对齐：位数不同的数字起点一样，条尾到数字的缝一样宽 */
          '<b class="text-sm" style="width:40px;flex:none;text-align:left">' + K.esc(f(n, 0)) + '</b>' +
          '<span class="hint" style="width:56px;flex:none;text-align:left">' +
            K.esc(pct.toFixed(1) + '%') + '</span>' +
        '</div>';
    }
    box.innerHTML = rowsHtml
      /* 行用 flex:1 均分卡体高度（卡是 card--stretch）：旁边「近 7 天」多高，
         进度条就把间距拉开填满，不留底部空带。 */
      ? ('<div style="flex:1;min-height:0;display:flex;flex-direction:column;padding:2px 0 4px">'
         + rowsHtml + '</div>')
      : emptyBox('还没有玩家');
  }

  /* ---------------- 概览：趋势 + 流动（「玩家概况」卡） ----------------
     原来这两块在「玩家概况」页：趋势是时长/挂机的几个数，流动是新玩家
     转活跃、活跃掉出活跃档两个数。玩家概况页删了，两块并进本页；原来
     跟在趋势图下面，后来独立成卡（玩家趋势卡只留图）。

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
    return K.get(ACTIVITY_API, { server: state.server })
      .then(function (res) {
        if (!K.page()) return;
        if (!res.ok) { failed('活动数据', res); return; }
        var d = res.data || {};
        renderBlocks(d.numbers);
      }).catch(function (err) {
        if (K.page()) WM.toast((err && err.message) || '活动数据读取失败', 'danger');
      });
  }

  function loadOverview() {
    return K.get(OVERVIEW_API, { server: state.server })
      .then(function (res) {
        if (!K.page()) return;
        if (!res.ok) { failed('概览数据', res); return; }
        var o = res.data || {};
        renderNow(o.numbers);
        drawOnline(o);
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
  /* 统计区间与粒度切换已删：这一页固定「近 7 天」+ 按天，没有别的开关
     （服务器选择器除外）。 */

  /* ================= 启动 ================= */

  initServerSelect(function (server) {
    state.server = server;
    loadAll();
  });
})();
"""


def _chart_box(cid: str, title: str, unit: str) -> str:
    """一张图的外壳：左上标题、右上单位、下面画布。"""
    return (
        '<div class="chart-box" style="border:1px solid var(--border);'
        'border-radius:10px;padding:10px 12px;min-width:0">'
        '<div class="row between items-center" style="margin-bottom:4px;gap:8px">'
        '<b class="text-sm" style="min-width:0">%s</b>'
        '<span class="text-xs muted shrink-0">%s</span>'
        '</div>'
        '<div id="%s"></div>'
        '</div>' % (title, unit, cid)
    )


def get_html() -> str:
    # 统计区间（12h/24h/7d/30d/全部）与粒度（按天/按小时）选择器已删：
    # 这一页固定「近 7 天」+ 按天。页头右上角只剩服务器选择器。

    body = page_head("在线活动", actions=SERVER_SELECT_HTML)
    body += (
        '<div id="mc-ov-stale" class="hint" style="margin:-4px 0 12px" hidden></div>'
        + card("此刻", "", icon="dashboard", body_id="mc-ov-now")
        # 「近 7 天」从原来「在线趋势」旁边挪上来，跟「当前玩家数」并排：
        # 两列都是「一眼看完的汇总」，高度也接近。
        + '<div class="grid cols-2" style="gap:12px">'
        + card("当前玩家数", "",
               icon="bar-chart", body_id="mc-ov-current", cls="card--stretch")
        + card("近 7 天", "", icon="calendar", body_id="mc-ov-last7")
        + '</div>'
        # 「玩家趋势」卡只剩在线趋势柱状图；时长/流动磁贴挪到下面独立成卡
        # （原「每日游戏时长」的位置），下面两卡都是纯数据。
        + card("玩家趋势", "",
               icon="line-chart", body=_chart_box("mc-ov-players", "在线玩家峰值", "人"))
        # 左宽右窄：左边磁贴是数格子，右边对比表的数字列窄一点就够。
        + '<div class="grid split-r" style="gap:12px">'
        + card("玩家概况", "", icon="users", body_id="mc-ov-trends")
        + card("近 7 天对比前 7 天", "", icon="bar-chart", body_id="mc-ov-weeks")
        + '</div>'
        + card("活跃概况", "", icon="tachometer", body_id="mc-av-blocks")
    )

    return '<div id="mc-root"><style>%s</style>%s<script>%s%s</script></div>' % (
        STATS_CSS, body, STATS_JS, _JS)
