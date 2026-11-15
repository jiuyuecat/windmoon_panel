"""
玩家会话页（服务器数据栏目）
==========================

原来这是「玩家数据」页的第三个 tab，现在拆成独立页面。

3.13.7 起「在线活动」页整页并进来：那一页的顶部简报（此刻的数字）和四张卡
（当前玩家数 / 近 7 天 / 在线玩家峰值 / 活跃概况）都搬到这一页最上面。理由是
两块内容有重复 —— 「上线次数」「总游戏时长」在这一页的「区间洞察」里已经有了
（字段叫「会话数」「游戏时长」），两处数字口径还不一样，看着别扭。

在线活动页的顶部简报同时删掉了四个数字：「当前在线」「累计玩家数」「上线次数」
「总游戏时长」。前两个跟这一页的会话视角没关系，后两个跟下面的「区间洞察」重复。

内容：概览（简报 + 四张卡）、会话日历（整月，看哪天人多）、区间洞察、
会话列表（本地分页）、世界时长。

数据来自两个接口：
- `/api/mc/admin/stats/overview` —— 概览那一块（带 30 秒缓存）
- `/api/mc/admin/stats/players?tab=sessions` —— 日历 / 洞察 / 列表 / 世界时长

两件值得写下来的事：

1. **日历和列表用两个不同区间**。日历固定整月，列表精确到选中的那一天
   （点日历格子就切过去）。都点「今天」时两者一致。

2. **「服务器在线天数」按日历天算**：分母是「从开服那天到今天的天数」，
   分子是「这段时间里真的开着的天数」（多台服取并集，同一天只算一次）。
   老口径拿「在线秒数 / 区间跨度×台数」当分母，5 台服 × 30 天 = 150 天，
   页面显示成「12天 / 150天 (8.4%)」——和服务器开了多久毫无关系。
"""

from ..kit import card, seg
from ..stats_kit import STATS_CSS, STATS_JS
from .skeleton import (skel_block, skel_chart, skel_rows,
                       skel_table, skel_tiles)
from .stats_common import SERVER_SELECT_HTML, common_js, page_head

_JS = r"""
(function () {
  'use strict';
""" + common_js() + r"""
  var root = document.getElementById('mc-root');
  if (!root) return;

  var state = { server: 'all', compare: '7' };

  var SES = { month: null, day: null, rows: [], page: 1 };

  /* ================= 概览：从在线活动页并进来的 =================
     顶部一排数字（简报）+ 四张卡。3.13.7 起从「在线活动」页搬过来，
     「在线活动」页整页删掉了。 */

  /* 峰值磁贴的标签带上时间：「历史最高在线（11-11 14:53）」一行，值单独一行。
     原来时间是塞在值下面的小字，两个数字挨着看容易连读成
     「3人 11-11 14:53」，反而认不出哪个是人数。 */
  function peakLabel(name, ts) {
    var t = fmtTime(ts);
    return t ? (name + '（' + t + '）') : name;
  }

  /* 顶部简报只剩两个数（3.13.7 起）：
       「历史最高在线」和「已运行时长」—— 这两个是「此刻」的服务器状态，
       跟下面按区间算的数字不是一回事，留在顶上。
       其余八个（「活跃玩家」「平均每次在线」「人均游戏时长」「挂机占比」
       「活跃玩家人均游戏时长」「活跃玩家挂机占比」「新玩家转为活跃玩家」
       「活跃玩家转为不活跃」）都搬进了「区间洞察」卡 —— 那些都是按
       近 7 天窗口算的，跟那一卡的其它数字同一个口径，放一起才对得上。 */
  /* 数据过期时给一句提示：面板还活着但桥上不来的时候，数字会一直是旧的。
     顶部简报删掉后这条提示还在（它挂在卡片区最上面），只是不再由
     renderNow 触发 —— 现在由 renderInsight 在画磁贴时顺带更新。 */
  function renderStale(n) {
    var note = document.getElementById('mc-ov-stale');
    if (!note) return;
    if (n && n.stale) {
      note.hidden = false;
      note.textContent = '最近一次上报是 ' + (fmtTime(n.last_ts) || '很久以前') +
        '，桥插件可能没连上，上面的数字是那一刻的。';
    } else {
      note.hidden = true;
    }
  }

  /* ---------------- 在线趋势（柱状图） ----------------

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
      /* 后端把「那天没上报」的天也补成 0 了，带 no_data 标记 ——
         标签后面缀上「（暂未上报）」，让人分得清「0 人」和「没数据」。
         柱子照样占位（高度 0），x 轴日期不会缺。 */
      var day = dayLabel(rows[i].ts);
      labels.push(rows[i].no_data ? (day + '（暂未上报）') : day);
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

  /* ---------------- 当前玩家数（五档分组） ----------------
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

  /* ---------------- 近 7 天 ---------------- */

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

  /* ---------------- 区间概况表（带变化列） ----------------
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

  /* 四列固定口径。3 天列是 3.13.7 加的（放在 7 天和 24 小时中间 ——
     7 天到 24 小时跨度太大，中间插一档更好看趋势）。 */
  var BLOCK_COLS = [['30d', '30 天'], ['7d', '7 天'], ['3d', '3 天'], ['24h', '24 小时']];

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
      text = (up ? '+' : '') + f(d, 1, '%');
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
    /* 列宽比例写死（配合 .av-table 的 table-layout:fixed）：
       指标 17% + 四列数据各 13%（共 52%）+ 变化列 31%
       （变化列内容最长：「+3天11小时（+1629.6%）」）。切对比期只换数字。 */
    box.innerHTML = '<div class="table-wrap"><table class="table av-table">' +
      '<colgroup><col style="width:17%"><col style="width:13%"><col style="width:13%">' +
      '<col style="width:13%"><col style="width:13%"><col style="width:31%"></colgroup>' +
      '<thead>' + headHtml + '</thead><tbody>' + bodyHtml + '</tbody></table></div>';
  }

  /* ================= 会话：日历 / 洞察 / 列表 / 世界时长 ================= */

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
    /* 把「这个月有几周」告诉 CSS（--ses-weeks）：日历要撑满卡片高度，
       每行的高度 = 100% / 周数。写死 6 的话 5 周的月份（比如 2 月）最后
       会空出一行；写死 5 的话 6 周的月份又会挤。 */
    box.style.setProperty('--ses-weeks', String(weeks));
    SC.calMonth(box, {
      cells: cells, weeks: weeks, max: maxN,
      weekNames: ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
    });
    fitCalendarRows(box, weeks);
  }

  /* 让日历的行铺满卡片高度。

     HTML table 的行不会按百分比均分（见 CSS 注释里那两条失败的路），所以
     直接算：tbody 的可用高度 ÷ 周数 = 每行高度，写成内联 px 塞给每个 td。

     为什么用 `requestAnimationFrame` 再算一次：`SC.calMonth` 刚写完
     innerHTML 时布局还没跑完，`getBoundingClientRect()` 拿到的是旧值。
     另外卡片高度由同一行右边的「活跃概况」决定，那一列的数据也是异步来的 ——
     所以窗口 resize / 数据刷新后都要重算（见下面的 ResizeObserver）。 */
  function fitCalendarRows(box, weeks) {
    if (!box) return;
    var apply = function () {
      var table = box.querySelector('.sc-mcal');
      var tbody = box.querySelector('.sc-mcal tbody');
      if (!table || !tbody) return;
      var rows = tbody.querySelectorAll('tr');
      if (!rows.length) return;
      /* 可用高度取**父容器**（.sc-wrap）的高度，不是表格自己的 ——
         表格高度是「内容撑出来的」，用它算会越算越小（第一次 396、
         第二次更小），永远追不上卡片。 */
      var host = box.querySelector('.sc-wrap') || box;
      var total = host.getBoundingClientRect().height;
      var thead = table.querySelector('thead');
      var headH = thead ? thead.getBoundingClientRect().height : 0;
      /* border-spacing: 3px —— 表头上方 3 + 每行之间 3 + 表格下方 3 */
      var spacing = 3;
      var avail = total - headH - spacing * (rows.length + 1);
      if (!(avail > 0)) return;
      var h = Math.max(34, Math.floor(avail / rows.length));
      for (var i = 0; i < rows.length; i++) {
        var tds = rows[i].children;
        for (var j = 0; j < tds.length; j++) {
          tds[j].style.height = h + 'px';
          var cell = tds[j].firstChild;
          if (cell) cell.style.height = h + 'px';
        }
      }
    };
    apply();
    /* 布局还没稳（刚写完 innerHTML）时下一帧再算一次 */
    if (window.requestAnimationFrame) window.requestAnimationFrame(apply);
  }

  /* ================= 区间洞察卡（一个容器，两个数据源） =================

     3.13.7 第三次重排：原来分两段、中间一条分隔线（上段 6 个区间数字 +
     下段 10 个活跃数字）。用户要求删掉分隔线、把「历史最高在线」挪到最前面
     （上线玩家数前面）、删掉「已运行时长」—— 分段就没有意义了，合成一段。

     15 个磁贴，顺序：
       历史最高在线（overview）         ← 用户要求放最前
       上线玩家数 / 新增玩家 / 会话数 /
       游戏时长 / 挂机时长 / 当天在线率（sessions 接口，跟着日历选中的那天走）
       活跃玩家 / 平均每次在线 / 人均游戏时长 /
       挂机占比 / 活跃玩家人均游戏时长 / 活跃玩家挂机占比 /
       新玩家转为活跃玩家 / 活跃玩家转为不活跃（overview，近 7 天 / 近 3 周）

     数据来自两个接口，到达顺序不定 —— 所以各自缓存（SES_INS / OV_DATA），
     谁到了都整段重画一次。先到的那个先画自己的部分，另一个到了补全。 */
  var SES_INS = null;   /* /players?tab=sessions 的 insights */
  var OV_DATA = null;   /* /overview 的响应（numbers / trends / insights） */

  function drawSessionInsights(d) {
    SES_INS = d.insights || {};
    var sel = d.selected || {};
    var title = document.getElementById('mc-ses-range');
    if (title) {
      title.textContent = fmtTs(sel.since) + ' → ' + fmtTs(sel.until);
    }
    renderInsight();
  }

  function renderInsight() {
    var box = document.getElementById('mc-ses-insight-body');
    if (!box) return;
    var ins = SES_INS || {};
    var n = (OV_DATA && OV_DATA.numbers) || {};
    var trends = (OV_DATA && OV_DATA.trends) || {};
    var gi = (OV_DATA && OV_DATA.insights) || {};
    var bp = n.best_peak || {};

    var html = '';
    if (OV_DATA) {
      html += tile(peakLabel('历史最高在线', bp.ts), f(bp.value, 0, '人'));
    }
    if (SES_INS) {
      /* 「当天在线率」：选中那一天服务器在线的时长占整天的比例（%）。
         多台服取并集（同一分钟两台服在报只算一分钟）。跟着日历选中的那天走。 */
      html +=
        tile('上线玩家数', f(ins.players, 0, '人')) +
        tile('新增玩家', f(ins.new_players, 0, '人')) +
        tile('会话数', f(ins.sessions, 0)) +
        tile('游戏时长', fmtSec(ins.playtime)) +
        tile('挂机时长', fmtSec(ins.afk) + (isNum(ins.afk_pct) ? ' (' + ins.afk_pct.toFixed(2) + '%)' : '')) +
        tile('当天在线率',
             isNum(ins.day_online_ratio) ? ins.day_online_ratio.toFixed(1) + '%' : '–');
    }
    if (OV_DATA) {
      html +=
        tile('活跃玩家', f(n.regular_players, 0, '人')) +
        tile('平均每次在线', fmtSec(n.avg_session)) +
        tile('人均游戏时长', fmtSec(n.playtime_per_player)) +
        tile('挂机占比', fmtPct(trends.afk_pct)) +
        tile('活跃玩家人均游戏时长', fmtSec(trends.regular_playtime_avg)) +
        tile('活跃玩家挂机占比', fmtPct(trends.regular_afk_pct)) +
        tile('新玩家转为活跃玩家', f(gi.new_to_regular, 0)) +
        tile('活跃玩家转为不活跃', f(gi.regular_to_inactive, 0));
    }
    box.innerHTML = html ? '<div class="grid ses-insight-grid" style="gap:10px">' + html + '</div>' : '';
    renderStale(n);
  }

  /* 会话列表本地分页：一次拿回来几百条，翻页不再发请求 */
  var SES_PAGE = 10;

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

    var cols = '<colgroup>' +
      '<col style="width:24%"><col style="width:15%"><col style="width:11%">' +
      '<col style="width:10%"><col style="width:9%"><col style="width:31%">' +
      '</colgroup>';
    var head = '<tr><th>玩家</th><th>开始时间</th><th>时长</th>' +
               '<th>挂机</th><th>世界</th><th>服务器</th></tr>';
    var body = slice.map(function (r) {
      var open = !Number(r.end);
      return '<tr>' +
        '<td><b>' + K.esc(r.name || '–') + '</b></td>' +
        '<td class="mono text-sm">' + K.esc(fmtTs(r.start)) + (open ? ' <span class="badge badge--ok">在线</span>' : '') + '</td>' +
        '<td>' + K.esc(fmtSec(r.duration)) + '</td>' +
        '<td>' + K.esc(fmtSec(r.afk)) + '</td>' +
        '<td>' + K.esc(r.world || '未知') + '</td>' +
        '<td class="text-sm muted">' + K.esc(r.server_name || '') + '</td>' +
      '</tr>';
    }).join('');
    box.innerHTML = '<div class="table-wrap"><table class="table ses-table">' +
      cols + '<thead>' + head + '</thead><tbody>' + body + '</tbody></table></div>';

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

  /* ================= 取数 ================= */

  /* 统一的失败处理：提示一句，画面保持原样，绝不清成白屏 */
  function failed(tag, res) {
    if (!K.page()) return;
    WM.toast((res && res.message) || (tag + '读取失败'), 'danger');
  }

  /* 概览：简报 + 四张卡。/overview 的响应里已经带上活跃概况表的数据
     （后端字段 activity），概览和表格一帧画齐 —— 不再有「磁贴出来了、
     表格还是骨架」的半成品帧。对比期切换才单独请求 /activity。 */
  function loadOverview() {
    return K.get(OVERVIEW_API, { server: state.server })
      .then(function (res) {
        if (!K.page()) return;
        if (!res.ok) { failed('概览数据', res); return; }
        var o = res.data || {};
        OV_DATA = o;
        renderInsight();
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

  function loadSessions() {
    var q = { tab: 'sessions', server: state.server };
    if (SES.month) q.month = SES.month;
    if (SES.day) q.day = SES.day;
    return K.get(API, q).then(function (res) {
      if (!K.page()) return;
      if (!res.ok) {
        failed('会话数据', res);
        return;
      }
      var d = res.data || {};
      SES.month = Number(d.month) || SES.month;
      drawSessionCalendar(d);
      drawSessionInsights(d);
      drawSessionList(d);
      drawSessionWorlds(d);
    }).catch(function (err) {
      if (K.page()) WM.toast((err && err.message) || '会话数据读取失败', 'danger');
    });
  }

  /* ================= 接线 ================= */

  /* 对比期切换：只影响活跃概况表的变化列，重取一次活跃概况即可。 */
  K.segs('mc-av-cmp', function (v) {
    state.compare = v || '7';
    loadActivity();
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
    var act = e.target.closest('#mc-ses-today, #mc-ses-thismonth, #mc-ses-prev, #mc-ses-next');
    if (!act) return;
    var today = Math.floor(new Date().setHours(0, 0, 0, 0) / 1000);
    if (act.id === 'mc-ses-today') {
      /* 今天：跳到本月，并选中今天那一天（列表/洞察只看这一天） */
      SES.month = monthStart(today);
      SES.day = today;
    } else if (act.id === 'mc-ses-thismonth') {
      /* 本月：跳到本月，但不选中具体哪一天 —— 日历高亮整月，
         下面的列表和区间洞察按整月算（跟换月翻页时的口径一致）。 */
      SES.month = monthStart(today);
      SES.day = null;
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

  /* 窗口尺寸变了要重算日历行高 —— 卡片高度由同一行右边的「活跃概况」
     决定，窄屏收成一列后高度关系整个变了。
     用 ResizeObserver 盯卡片本身（比 window.resize 准：侧边栏开合、
     字体变化也会触发）。 */
  (function watchCalendarSize() {
    var card = document.querySelector('.ses-cal-card');
    if (!card || typeof ResizeObserver === 'undefined') return;
    var lastW = 0, lastH = 0;
    new ResizeObserver(function () {
      var r = card.getBoundingClientRect();
      /* 只在尺寸真的变了才重算，避免自己的改动又触发自己（死循环） */
      if (Math.abs(r.width - lastW) < 1 && Math.abs(r.height - lastH) < 1) return;
      lastW = r.width; lastH = r.height;
      var box = document.getElementById('mc-ses-cal');
      if (box) fitCalendarRows(box, Number(box.style.getPropertyValue('--ses-weeks')) || 6);
    }).observe(card);
  })();

  initServerSelect(function (server) {
    state.server = server;
    loadOverview();
    loadSessions();
  });
})();
"""


_CSS = r"""
/* 日历卡撑满：同行的「活跃概况」是 9 行表，比日历高得多。
   不撑满的话日历格子只占上半截、下面空一大片（用户报的就是这个）。

   高度链路：`.card--stretch` 的 card-body（display:flex）→ `.sc-wrap`
   用 `flex:1` 拿确定高度 → `<table>` 用 `height:100%`。
   **行高不靠 CSS** —— HTML table 的行不会按百分比均分（试过
   `tr { height: calc(100%/6) }`：百分比相对 tbody 解析，第一行吃掉全部高度；
   `tbody { display:grid }`：tr 高度变 0 且把卡片撑爆）。行高由 JS 的
   `fitCalendarRows()` 算：可用高度 ÷ 周数，写成内联 px。 */
.ses-cal-card .card-body { min-height: 0; }
.ses-cal-card .sc-wrap { flex: 1; min-height: 0; display: flex; flex-direction: column; }
.ses-cal-card .sc-mcal { height: 100%; }
.ses-cal-card .sc-mcal td { padding: 0; }
.ses-cal-card .sc-mcal-cell { min-height: 34px; }

/* ---- 概览区三行，每行两列，比例各不相同 ----

   第一行：当前玩家数 | 世界时长
     左边那五档进度条不需要太宽，世界时长要放世界名 + 进度条 + 时长 + 百分比，
     给它多一点。

   第二行：在线玩家峰值（窄）| 近 7 天
     峰值图一周只有 7 根柱子，宽了每根柱子之间全是空；近 7 天是 2 列 × 3 行的
     磁贴，需要足够宽才不挤。

   第三行：会话日历（窄）| 活跃概况（宽）
     3.13.7 起对调（原来活跃概况在左）。日历固定窄 —— 它只有 7 列格子，
     宽了全是空；活跃概况是 9 行 × 5 列的表，给宽一点。 */
.ses-row-a { grid-template-columns: minmax(0, 1fr) minmax(0, 1.35fr); }
.ses-row-b { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
.ses-row-c { grid-template-columns: minmax(280px, 0.85fr) minmax(0, 1.15fr); }

@media (max-width: 1000px) {
  .ses-row-a, .ses-row-b, .ses-row-c { grid-template-columns: 1fr; }
}

/* 区间洞察卡：一段连续的磁贴流（15 个，4 列）。
   3.13.7 第三次重排删掉了原来两段之间的分隔线 —— 「历史最高在线」挪到
   最前面之后，两段的边界本来就不在行首了，一条断在磁贴中间的线画不出来。 */

/* 日历卡头的按钮区：月份 + 今天/本月/‹/› 挤在一行。
   卡片窄的时候（第三行右边那列）整行换到第二行，第一行留给「图标 + 标题」；
   卡片够宽时留在同一行。 */
.ses-cal-card .card-head { gap: 8px; flex-wrap: wrap; }
.ses-cal-card .card-head h3 { white-space: nowrap; }
.ses-cal-card .card-head > :last-child { margin-left: auto; }

/* 峰值图的「11-14（暂未上报）」标签很长 —— 连续两天没上报时，两个长标签
   会互相压住（.sc-xlab 是 nowrap，且按短日期 62px 一个预算位置）。
   放开换行、限宽：日期一行、「（暂未上报）」一行，相邻就不撞了。
   只作用于本页这张图，不动全局的 SC 库。 */
#mc-ov-players .sc-xlab { white-space: normal; text-align: center; max-width: 76px; }

/* 区间洞察的磁贴：卡现在是整行宽，磁贴排 4 列。
   15 个 = 4 + 4 + 4 + 3。 */
.ses-insight-grid { grid-template-columns: repeat(4, minmax(0, 1fr)); }
@media (max-width: 900px) { .ses-insight-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
@media (max-width: 620px) { .ses-insight-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }

/* 会话列表：时长、挂机改成左对齐（原来右对齐，数字看着飘在列中间）。
   列宽用固定布局 + colgroup 分配 —— 之前是自动布局，浏览器把多出来的宽度
   按比例摊给每一列，「开始时间」列被撑得很宽，「时长」被推到中间偏右，
   数字和标题离得远，看着像两个不相干的表格。 */
.ses-table { table-layout: fixed; }
.ses-table th, .ses-table td {
  padding: 11px 10px;
  overflow: hidden; text-overflow: ellipsis;
}
.ses-table th:nth-child(3), .ses-table td:nth-child(3) { padding-left: 0; }
.ses-table th:nth-child(4), .ses-table td:nth-child(4) { padding-left: 0; }
.ses-table td:first-child b { font-weight: 600; }
"""


def get_html() -> str:
    # 对比期切换挂在「活跃概况」卡头右上角：决定变化列比的是「近 N 天」
    # 和「紧挨着的上一个 N 天」（N = 1 / 3 / 7 天）。
    cmp_seg = seg([("1", "对比前1天"), ("3", "对比前3天"),
                   ("7", "对比前7天"), ("30", "对比前30天")],
                  "对比", on="7", box_id="mc-av-cmp")

    body = page_head("玩家会话", actions=SERVER_SELECT_HTML)
    body += (
        # ---- 概览（3.13.7 起从「在线活动」页并进来，排在最上面）----
        '<div id="mc-ov-stale" class="hint" style="margin:-4px 0 12px" hidden></div>'

        # 顶部简报整块删了（3.13.7 第二次重排）：原来那 11 个数字全搬进
        # 「区间洞察」卡 —— 先是八个按区间算的，最后「历史最高在线」
        # 和「已运行时长」也搬过去了。这一页顶部现在直接就是卡片。
        # ---- 第一行：当前玩家数 | 世界时长 ----
        # 世界时长从原来跟会话日历并排的位置挪上来，放到「当前玩家数」右边。
        + '<div class="grid ses-row-a" style="gap:12px">'
        + card("当前玩家数", "",
               icon="bar-chart", body_id="mc-ov-current", cls="card--stretch",
               body=skel_rows(5))
        + card("世界时长", "",
               icon="globe", body_id="mc-ses-worlds",
               body=skel_rows(4))
        + '</div>'
        # ---- 第二行：在线玩家峰值（窄）| 近 7 天 ----
        # 「近 7 天」从原来跟「当前玩家数」并排的位置挪到峰值右边；
        # 峰值卡变窄（柱子少，宽了每根柱子之间全是空）。
        + '<div class="grid ses-row-b" style="gap:12px">'
        + card("在线玩家峰值", "", icon="bar-chart",
               body='<div id="mc-ov-players">' + skel_chart(190) + '</div>')
        + card("近 7 天", "", icon="calendar", body_id="mc-ov-last7",
               body=skel_tiles(6))
        + '</div>'
        # ---- 第三行：区间洞察（整行，放在日历/活跃概况上面）----
        # 3.13.7 第二次重排：从最下面挪到这一行上面。
        # 卡内分两段：上面 6 个跟着日历选中的那天走（区间数字），下面 10 个是
        # 近 7 天 / 近 3 周口径的（活跃数字 + 历史最高在线 + 已运行时长）。
        # 两段来自两个接口，各自写自己的容器。
        + card("区间洞察", "", icon="tachometer",
               actions='<span class="hint" id="mc-ses-range"></span>',
               body='<div id="mc-ses-insight-body">' + skel_tiles(15) + '</div>')
        # ---- 第四行：会话日历 | 活跃概况 ----
        # 日历在左、活跃概况在右。
        # 「近 7 天对比前 7 天」卡删了：对比并进「活跃概况」表的变化列，
        # 右上角四个按钮选对比期（对比前 1 / 3 / 7 / 30 天）。
        # 日历卡加 card--stretch：同行的「活跃概况」是 9 行表、比较高，
        # 日历不撑满的话下面会空一大片（格子只占上半截）。
        + '<div class="grid ses-row-c" style="gap:12px">'
        + card("会话日历", "",
               icon="calendar",
               cls="ses-cal-card card--stretch",
               actions=('<div class="row gap-2 items-center">'
                        '<b class="text-sm" id="mc-ses-month"></b>'
                        '<button class="btn btn--sm" type="button" id="mc-ses-today">今天</button>'
                        # 注意：按钮 id 不能叫 `mc-ses-month` —— 上面那个月份标题
                        # 的 <b> 已经占了那个 id，getElementById 只会拿到先出现的
                        # 那一个（标题），按钮就点不动、文字也读错。
                        '<button class="btn btn--sm" type="button" id="mc-ses-thismonth">本月</button>'
                        '<button class="btn btn--sm" type="button" id="mc-ses-prev" aria-label="上个月">‹</button>'
                        '<button class="btn btn--sm" type="button" id="mc-ses-next" aria-label="下个月">›</button>'
                        '</div>'),
               body_id="mc-ses-cal",
               body=skel_block(220))
        + card("活跃概况", "", icon="tachometer",
               actions=cmp_seg, body_id="mc-av-blocks",
               body=skel_table(9, 5))
        + '</div>'
        + card("会话列表", "",
               icon="list", body_id="mc-ses-list", tight=True,
               body=skel_table(8, 4),
               foot='<div id="mc-ses-count" class="row items-center" '
                    'style="padding:8px 2px;gap:8px"></div>')
    )

    return '<div id="mc-root"><style>%s%s</style>%s<script>%s%s</script></div>' % (
        STATS_CSS, _CSS, body, STATS_JS, _JS)
