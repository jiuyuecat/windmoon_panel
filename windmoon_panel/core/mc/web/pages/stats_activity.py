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

接口：
- `/api/mc/admin/stats/overview` —— 打开页面只发这一趟：此刻 + 当前玩家数 +
  在线趋势 + 概况磁贴 + 近 7 天 + 活跃概况表（响应里的 `activity` 字段）。
  后端带 30 秒内存缓存，二次访问直接命中。
- `/api/mc/admin/stats/activity` —— 只在切换对比期（前 1 / 3 / 7 天）时单独
  重取活跃概况表，同样的 30 秒缓存。
"""

from ..kit import card, seg
from ..stats_kit import STATS_CSS, STATS_JS
from .skeleton import skel_brief, skel_chart, skel_rows, skel_table, skel_tiles
from .stats_common import SERVER_SELECT_HTML, common_js, page_head

_JS = r"""
(function () {
  'use strict';
""" + common_js() + r"""
  var root = document.getElementById('mc-root');
  if (!root) return;

  var state = { server: 'all', compare: '7' };

  /* ---------------- 概览：此刻 ----------------
     跟仪表盘「数据简报」一样：不套外层卡片，十个数字直接平铺在页面上，
     每个数字自己带个框（.brief-item）。原来这里是「卡片里再套十个框」，
     两层边框叠在一起，多余。 */

  /* 峰值磁贴的标签带上时间：「历史最高在线（11-11 14:53）」一行，值单独一行。
     原来时间是塞在值下面的小字，两个数字挨着看容易连读成
     「3人 11-11 14:53」，反而认不出哪个是人数。 */
  function peakLabel(name, ts) {
    var t = fmtTime(ts);
    return t ? (name + '（' + t + '）') : name;
  }

  function renderNow(n, trends, insights) {
    n = n || {};
    trends = trends || {};
    insights = insights || {};
    var bp = n.best_peak || {};
    briefTiles('mc-ov-now', [
      ['当前在线', K.esc(f(n.online, 0, '人'))],
      ['活跃玩家', K.esc(f(n.regular_players, 0, '人'))],
      ['今日累计上线玩家', K.esc(f(n.today_players, 0, '人'))],
      [peakLabel('历史最高在线', bp.ts), K.esc(f(bp.value, 0, '人'))],
      ['累计玩家数', K.esc(f(n.total_players, 0, '人'))],
      ['已运行时长', K.esc(fmtSec(n.uptime))],
      ['上线次数', K.esc(f(n.sessions, 0))],
      ['平均每次在线', K.esc(fmtSec(n.avg_session))],
      ['人均游戏时长', K.esc(fmtSec(n.playtime_per_player))],
      ['总游戏时长', K.esc(fmtSec(n.playtime))],
      /* 下面这五个原在「玩家概况」卡里（3.13.2 并进顶部简报区）。
         「人均游戏时长」不搬 —— 上面那个是近 7 天窗口的，口径一致。 */
      ['挂机占比', K.esc(fmtPct(trends.afk_pct))],
      ['活跃玩家人均游戏时长', K.esc(fmtSec(trends.regular_playtime_avg))],
      ['活跃玩家挂机占比', K.esc(fmtPct(trends.regular_afk_pct))],
      ['新玩家转为活跃玩家', K.esc(f(insights.new_to_regular, 0))],
      ['活跃玩家转为不活跃', K.esc(f(insights.regular_to_inactive, 0))]
    ], 5);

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
     转活跃、活跃掉出活跃档两个数。玩家概况页删了，两块并进本页；后来
     独立成一张「玩家概况」卡，3.13.2 起又并回顶部简报区 —— 现在这一页
     顶部一排数字，下面全是图和表，不再单独占一张卡。

     「人均游戏时长」两边都有（这里算的是**全量**玩家人均，顶部简报里那个
     是**近 7 天**窗口的），口径不同，顶部那个和同区其它数同窗口，留它。 */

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

  /* ---------------- 活动：区间概况表（带变化列） ----------------
     原来这张表只有三列固定口径（30 天 / 7 天 / 24 小时）。3.13.2 起
     「近 7 天对比前 7 天」那张卡并进来 —— 末尾加一列「变化」，比的是
     「近 N 天」和「紧挨着的上一个 N 天」（N 由右上角切换，1/3/7 天）。 */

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

  /* 变化列的格式：秒要显示成「-1小时47分钟」而不是 -327531 */
  function blockDelta(r, cur, prev) {
    var c = cur ? cur[r.key] : null;
    var p = prev ? prev[r.key] : null;
    if (!isNum(c) || !isNum(p)) return '<span class="muted">–</span>';
    var d = Number(c) - Number(p);
    if (d === 0) return '<span class="muted">持平</span>';
    var up = d > 0;
    var color = up ? 'var(--ok)' : 'var(--danger)';
    var text;
    if (r.key === 'playtime' || r.key === 'playtime_per_day' || r.key === 'avg_session') {
      text = fmtSecSigned(d);
    } else if (r.key === 'retention') {
      text = (d > 0 ? '+' : '') + f(d, 1, '%');
    } else {
      text = (up ? '+' : '') + f(d, r.key === 'unique_per_day' || r.key === 'new_per_day' ? 1 : 0);
    }
    var pct = p ? '（' + (up ? '+' : '') + f((c - p) * 100 / p, 1) + '%）' : '';
    return '<span style="color:' + color + '">' + K.esc(text) + K.esc(pct) + '</span>';
  }

  function renderBlocks(d) {
    var box = document.getElementById('mc-av-blocks');
    if (!box) return;
    d = d || {};
    var numbers = d.numbers || {};
    var cur = d.compare_block || {};
    var prev = d.prev_block || {};
    var days = d.compare_days || 7;

    var headHtml = '<tr><th>指标</th>' + BLOCK_COLS.map(function (c) {
      return '<th>' + K.esc(c[1]) + '</th>';
    }).join('') + '<th>变化（对比前 ' + days + ' 天）</th></tr>';
    var bodyHtml = BLOCK_ROWS.map(function (r) {
      return '<tr><td>' + K.esc(r.label) + '</td>' + BLOCK_COLS.map(function (c) {
        var block = numbers[c[0]] || {};
        return '<td>' + K.esc(r.fmt(block[r.key])) + '</td>';
      }).join('') + '<td>' + blockDelta(r, cur, prev) + '</td></tr>';
    }).join('');
    /* 列宽比例写死（配合 .av-table 的 table-layout:fixed）：指标 20%、
       三列数据各 17%、变化列 29%（它的内容最长：「+3天11小时（+1629.6%）」）。
       切对比期只换数字，列框不动。 */
    box.innerHTML = '<div class="table-wrap"><table class="table av-table">' +
      '<colgroup><col style="width:20%"><col style="width:17%"><col style="width:17%">' +
      '<col style="width:17%"><col style="width:29%"></colgroup>' +
      '<thead>' + headHtml + '</thead><tbody>' + bodyHtml + '</tbody></table></div>';
  }

  /* ---------------- 取数 ---------------- */

  /* 打开页面只发一趟请求：/overview 的响应里已经带上活跃概况表的数据
     （后端字段 activity），概览和表格一帧画齐 —— 不再有「磁贴出来了、
     表格还是骨架」的半成品帧。对比期切换才单独请求 /activity。 */
  function loadAll() {
    return K.get(OVERVIEW_API, { server: state.server })
      .then(function (res) {
        if (!K.page()) return;
        if (!res.ok) { failed('概览数据', res); return; }
        var o = res.data || {};
        renderNow(o.numbers, o.trends, o.insights);
        drawOnline(o);
        drawCurrent(o);
        renderLast7(o.last7);
        if (o.activity) renderBlocks(o.activity);
      }).catch(function (err) {
        if (K.page()) WM.toast((err && err.message) || '概览数据读取失败', 'danger');
      });
  }

  /* 对比期切换：只影响活跃概况表的变化列，单独重取一次活跃概况。 */
  function loadActivity() {
    return K.get(ACTIVITY_API, { server: state.server, compare: state.compare })
      .then(function (res) {
        if (!K.page()) return;
        if (!res.ok) { failed('活动数据', res); return; }
        renderBlocks(res.data || {});
      }).catch(function (err) {
        if (K.page()) WM.toast((err && err.message) || '活动数据读取失败', 'danger');
      });
  }

  /* 统一的失败处理：提示一句，画面保持原样，绝不清成白屏 */
  function failed(tag, res) {
    if (!K.page()) return;
    WM.toast((res && res.message) || (tag + '读取失败'), 'danger');
  }

  /* ================= 接线 ================= */
  /* 统计区间与粒度切换已删：这一页固定「近 7 天」+ 按天，没有别的开关
     （服务器选择器除外）。 */

  /* 对比期切换：只影响活跃概况表的变化列，重取一次活跃概况即可。 */
  K.segs('mc-av-cmp', function (v) {
    state.compare = v || '7';
    loadActivity();
  });

  /* ================= 启动 ================= */

  initServerSelect(function (server) {
    state.server = server;
    loadAll();
  });
})();
"""


def get_html() -> str:
    # 统计区间（12h/24h/7d/30d/全部）与粒度（按天/按小时）选择器已删：
    # 这一页固定「近 7 天」+ 按天。页头右上角只剩服务器选择器。
    #
    # 对比期切换挂在「活跃概况」卡头右上角：决定变化列比的是「近 N 天」
    # 和「紧挨着的上一个 N 天」（N = 1 / 3 / 7 天）。
    cmp_seg = seg([("1", "对比前1天"), ("3", "对比前3天"), ("7", "对比前7天")],
                  "对比", on="7", box_id="mc-av-cmp")

    body = page_head("在线活动", actions=SERVER_SELECT_HTML)
    body += (
        '<div id="mc-ov-stale" class="hint" style="margin:-4px 0 12px" hidden></div>'
        # 「此刻」不套卡片：十五个数字直接平铺（.brief-item），跟仪表盘的
        # 「数据简报」同一套排法。原「玩家概况」卡的五个数也并进这一片。
        + '<div id="mc-ov-now" style="margin-bottom:16px">' + skel_brief(15, 5) + '</div>'
        # 「近 7 天」从原来「在线趋势」旁边挪上来，跟「当前玩家数」并排：
        # 两列都是「一眼看完的汇总」，高度也接近。
        + '<div class="grid cols-2" style="gap:12px">'
        + card("当前玩家数", "",
               icon="bar-chart", body_id="mc-ov-current", cls="card--stretch",
               body=skel_rows(5))
        + card("近 7 天", "", icon="calendar", body_id="mc-ov-last7",
               body=skel_tiles(6))
        + '</div>'
        # 在线玩家峰值柱状图：套一张卡（3.13.5 起）。
        # 之前为了去掉「两层边框」把它裸放，结果这根柱子孤零零挂在页面上，
        # 上下两张卡都有壳、就它没有，看着像没加载完。单位「人」也不用单独
        # 标了 —— 标题下面就是人数轴，卡片头那点位置留给标题。
        + card("在线玩家峰值", "", icon="bar-chart",
               body='<div id="mc-ov-players">' + skel_chart(190) + '</div>')
        # 「近 7 天对比前 7 天」卡删了：对比并进「活跃概况」表的变化列，
        # 右上角三个按钮选对比期（对比前 1 天 / 3 天 / 7 天）。
        + card("活跃概况", "", icon="tachometer",
               actions=cmp_seg, body_id="mc-av-blocks",
               body=skel_table(9, 5))
    )

    return '<div id="mc-root"><style>%s</style>%s<script>%s%s</script></div>' % (
        STATS_CSS, body, STATS_JS, _JS)
