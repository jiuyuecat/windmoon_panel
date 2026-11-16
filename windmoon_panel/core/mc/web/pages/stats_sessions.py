"""
玩家会话页（服务器数据栏目）
==========================

原来这是「玩家数据」页的第三个 tab，现在拆成独立页面。

3.13.7 起「在线活动」页整页并进来过（顶部简报 + 四张卡）。2026-11-15 又按
「是否跟着会话日历变」拆开了：跟日历无关的固定窗口卡（当前玩家数 / 在线玩家
峰值 / 近 7 天 / 活跃玩家（近 30 天）/ 活跃概况）搬去了新页面「上线状况」
（`stats_online.py`）；这一页只留跟着日历走的东西。

内容：区间洞察（那天/那段的汇总数字）、世界时长、会话日历（整月，看哪天人多）、
会话列表（本地分页）。数据只来自一个接口：
- `/api/mc/admin/stats/players?tab=sessions` —— 日历 / 洞察 / 列表 / 世界时长

两件值得写下来的事：

1. **日历和列表用两个不同区间**。日历固定整月，列表精确到选中的那一天
   （点日历格子就切过去）。都点「今天」时两者一致。

2. **「服务器在线天数」按日历天算**：分母是「从开服那天到今天的天数」，
   分子是「这段时间里真的开着的天数」（多台服取并集，同一天只算一次）。
   老口径拿「在线秒数 / 区间跨度×台数」当分母，5 台服 × 30 天 = 150 天，
   页面显示成「12天 / 150天 (8.4%)」——和服务器开了多久毫无关系。
"""

from ..kit import card
from ..stats_kit import STATS_CSS, STATS_JS
from .skeleton import skel_block, skel_rows, skel_table, skel_tiles
from .stats_common import SERVER_SELECT_HTML, common_js, page_head

_JS = r"""
(function () {
  'use strict';
""" + common_js() + r"""
  var root = document.getElementById('mc-root');
  if (!root) return;

  var state = { server: 'all' };

  var SES = { month: null, day: null, rows: [], page: 1 };

  /* ================= 会话：日历 / 洞察 / 列表 / 世界时长 =================

     这一页的卡片全部跟着会话日历的选择走（选中的那天 / 那一段）。
     跟日历无关的固定窗口卡（当前玩家数 / 在线玩家峰值 / 近 7 天 /
     活跃玩家（近 30 天）/ 活跃概况）2026-11-15 拆去了「上线状况」页。 */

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
     另外卡片高度由同一行右边的「会话列表」决定，那一列的数据也是异步来的 ——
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
      /* 容器异常矮时**不要写行高**：这一行的高度由右边的会话列表撑出来，
         列表刚被换成空态（只剩一行提示文字）的那一帧，容器只有两百多像素，
         算出来的行高会撞 Math.max(34, …) 的下限被钉死在 34px —— 之后列表
         恢复 10 行、卡片重新变高，行高也涨不回来（用户报的「切回本月整张
         卡变小」）。这里保留上一次的行高，等列表画完 / ResizeObserver
         下次触发再按正常高度算。 */
      if (!(total > 300)) return;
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

  /* ================= 区间洞察卡（跟着日历选中的那天走） =================

     原来一段 15 个磁贴、两个数据源（/overview 的近 7 天 + sessions 接口的
     选中日）。这一轮重排：
       - 「历史最高在线」搬到「MC 服务器」页的服务器卡片上 —— 它是每台服
         自己的峰值（各自记各自的时刻），放在服务器清单里更对路；
       - 「平均每次在线」删除；
       - 其余 7 个近 7 天口径的并进上面「近 7 天」卡。
     现在只剩 6 个磁贴，全部是「日历选中的那一天 / 那一段」的区间数字，
     只来自 /players?tab=sessions 一个接口（到达顺序不再有先后问题）。 */
  var SES_INS = null;   /* /players?tab=sessions 的 insights */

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
    if (!box || !SES_INS) return;
    var ins = SES_INS;
    /* 4 个磁贴，2 列 × 2 行。原来还有「游戏时长」「挂机时长」「当天在线率」
       三个 —— 前两个跟「会话数」重复表达同一件事（点进去看列表更清楚），
       「当天在线率」和「停机时长」是同一数据源的正反面，只留更直观的停机时长。 */
    var html =
      tile('上线玩家数', f(ins.players, 0, '人')) +
      tile('新增玩家', f(ins.new_players, 0, '人')) +
      tile('会话数', f(ins.sessions, 0)) +
      tile('停机时长', fmtSec(ins.downtime));
    box.innerHTML = '<div class="grid ses-insight-grid" style="gap:10px">' + html + '</div>';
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
      '<col style="width:24%"><col style="width:17%"><col style="width:11%">' +
      '<col style="width:10%"><col style="width:9%"><col style="width:29%">' +
      '</colgroup>';
    var head = '<tr><th>玩家</th><th>开始时间</th><th>时长</th>' +
               '<th>挂机</th><th>世界</th><th>服务器</th></tr>';
    var body = slice.map(function (r) {
      var open = !Number(r.end);
      return '<tr>' +
        '<td><b>' + K.esc(r.name || '–') + '</b></td>' +
        /* 列表跟日历的月份走，年份不会跨 —— 「11-15 13:04」不带年份刚好放下
           （半行宽的卡里全格式「2026-11-15 13:04」会被截成「2026-11-1…」）。 */
        '<td class="mono text-sm">' + K.esc(fmtTime(r.start)) + (open ? ' <span class="badge badge--ok">在线</span>' : '') + '</td>' +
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
        '<div class="row items-center gap-2" style="padding:8px 0">' +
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
      /* 列表**先画**：日历卡是 card--stretch，高度由同一行右边的列表撑出来，
         而 fitCalendarRows() 读的正是容器当前高度。反过来的话，日历会按
         「上一帧」的高度算行高 —— 列表从 10 行变空态那一帧还算得对，但下一帧
         容器已经很矮，行高就会被钉在 34px 下限涨不回来（整张卡变小）。 */
      drawSessionList(d);
      drawSessionCalendar(d);
      drawSessionInsights(d);
      drawSessionWorlds(d);
    }).catch(function (err) {
      if (K.page()) WM.toast((err && err.message) || '会话数据读取失败', 'danger');
    });
  }


  /* ================= 接线 ================= */

  /* 会话日历：点格子选那一天；三个按钮切月 / 回今天 */
  root.addEventListener('click', function (e) {
    var cell = e.target.closest('[data-day]');
    if (cell) {
      var ts = Number(cell.dataset.day);
      if (!isFinite(ts)) return;
      /* 网格首尾那些灰色的「上个月/下个月」日子（.is-out）只用来补满 7 列，
         点了**不选中那一天**、只把日历翻到它所在的月份。原来点它会把那天
         设成选中日：既让列表变成空态（那些日子多半没有会话），又悄悄跳到
         相邻月份 —— 用户以为点的是「这个月的 29 号」，实际到了上个月。 */
      if (cell.classList.contains('is-out')) {
        var msOut = monthStart(ts);
        if (msOut !== SES.month) {
          SES.month = msOut;
          SES.day = null;          /* 翻月不选中，跟 ‹ › 按钮一个口径 */
          loadSessions();
        }
        return;
      }
      SES.day = ts;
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

  /* 窗口尺寸变了要重算日历行高 —— 卡片高度由同一行右边的「会话列表」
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
    loadSessions();
  });
})();
"""


_CSS = r"""
/* 日历卡撑满：同行的「会话列表」是 10 行表 + 分页，比日历高得多。
   不撑满的话日历格子只占上半截、下面空一大片（用户报的就是这个）。

   高度链路：`.card--stretch` 的 card-body（display:flex）→ `.sc-wrap`
   用 `flex:1` 拿确定高度 → `<table>` 用 `height:100%`。
   **行高不靠 CSS** —— HTML table 的行不会按百分比均分（试过
   `tr { height: calc(100%/6) }`：百分比相对 tbody 解析，第一行吃掉全部高度；
   `tbody { display:grid }`：tr 高度变 0 且把卡片撑爆）。行高由 JS 的
   `fitCalendarRows()` 算：可用高度 ÷ 周数，写成内联 px。 */
.ses-cal-card .card-body { min-height: 0; }
/* 空列表时的高度兜底：列表只剩一行「这段时间还没有会话记录」时，整行会塌到
   三百多像素，日历格子被压到 34px 下限。给日历卡一个最小高度，保证 6 行月份
   每格至少还有正常的高度（6 行 × 34px + 表头 + 间距 ≈ 260，这里留出余量）。 */
.ses-cal-card { min-height: 420px; }
.ses-cal-card .sc-wrap { flex: 1; min-height: 0; display: flex; flex-direction: column; }
.ses-cal-card .sc-mcal { height: 100%; }
.ses-cal-card .sc-mcal td { padding: 0; }
.ses-cal-card .sc-mcal-cell { min-height: 34px; }

/* ---- 两行两列 ----

   第一行：区间洞察 | 世界时长
     两张都跟着日历选中的那天走。洞察 6 个磁贴 3 列 × 2 行，
     世界时长要放世界名 + 进度条 + 时长 + 百分比，1:1 正好。

   第二行：会话日历（窄）| 会话列表（宽）
     日历固定窄 —— 它只有 7 列格子，宽了全是空；列表 6 列的表，给宽一点。
     列表 10 行 + 分页比日历高，日历卡靠 card--stretch 撑满同行高度。 */
.ses-row-a { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
.ses-row-b { grid-template-columns: minmax(280px, 0.85fr) minmax(0, 1.15fr); }

@media (max-width: 1000px) {
  .ses-row-a, .ses-row-b { grid-template-columns: 1fr; }
}

/* 区间洞察卡：6 个磁贴排 3 列 × 2 行。 */

/* 日历卡头的按钮区：月份 + 今天/本月/‹/› 挤在一行。
   卡片窄的时候（第二行左边那列）整行换到第二行，第一行留给「图标 + 标题」；
   卡片够宽时留在同一行。 */
.ses-cal-card .card-head { gap: 8px; flex-wrap: wrap; }
.ses-cal-card .card-head h3 { white-space: nowrap; }
.ses-cal-card .card-head > :last-child { margin-left: auto; }

/* 区间洞察的磁贴：4 个排 2 列 × 2 行。 */
.ses-insight-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }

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
    body = page_head("玩家会话", actions=SERVER_SELECT_HTML)
    body += (
        # ---- 第一行：区间洞察 | 世界时长 ----
        # 两张都跟着日历选中的那天走：洞察是那天的汇总数字，世界时长是
        # 那天各世界的时间分布。跟日历无关的卡 2026-11-15 拆去了「上线状况」页。
        '<div class="grid ses-row-a" style="gap:12px">'
        + card("区间洞察", "", icon="tachometer",
               actions='<span class="hint" id="mc-ses-range"></span>',
               body='<div id="mc-ses-insight-body">' + skel_tiles(4) + '</div>')
        + card("世界时长", "",
               icon="globe", body_id="mc-ses-worlds",
               body=skel_rows(4))
        + '</div>'
        # ---- 第二行：会话日历 | 会话列表 ----
        # 日历是控制器（点格子选那天），列表跟着那天走。列表 10 行 + 分页
        # 比日历高，日历卡 card--stretch 撑满（行高由 fitCalendarRows 算）。
        + '<div class="grid ses-row-b" style="gap:12px">'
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
        + card("会话列表", "",
               icon="list", body_id="mc-ses-list", tight=True,
               body=skel_table(8, 4),
               foot='<div id="mc-ses-count" class="row items-center" '
                    'style="padding:8px 2px;gap:8px"></div>')
        + '</div>'
    )

    return '<div id="mc-root"><style>%s%s</style>%s<script>%s%s</script></div>' % (
        STATS_CSS, _CSS, body, STATS_JS, _JS)
