"""
玩家会话页（服务器数据栏目）
==========================

原来这是「玩家数据」页的第三个 tab，现在拆成独立页面。

内容：会话日历（整月，看哪天人多）、区间洞察、会话列表（本地分页）、世界时长。

数据来自 `/api/mc/admin/stats/players?tab=sessions`。

两件值得写下来的事：

1. **日历和列表用两个不同区间**。日历固定整月，列表精确到选中的那一天
   （点日历格子就切过去）。都点「今天」时两者一致。

2. **多服时「在线时间」是各服相加**，分母也要跟着放大，否则会出现 400%。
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

  /* ================= 取数 ================= */

  function loadSessions() {
    var q = { tab: 'sessions', server: state.server };
    if (SES.month) q.month = SES.month;
    if (SES.day) q.day = SES.day;
    return K.get(API, q).then(function (res) {
      if (!K.page()) return;
      if (!res.ok) {
        WM.toast(res.message || '会话数据读取失败', 'danger');
        return;
      }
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

  /* ================= 接线 ================= */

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

  initServerSelect(function (server) {
    state.server = server;
    loadSessions();
  });
})();
"""


def get_html() -> str:
    body = page_head("玩家会话", actions=SERVER_SELECT_HTML)
    body += (
        '<div class="grid cols-2" style="gap:12px">'
        + card("会话日历", "",
               icon="calendar",
               actions=('<div class="row gap-2 items-center">'
                        '<b class="text-sm" id="mc-ses-month"></b>'
                        '<button class="btn btn--sm" type="button" id="mc-ses-today">今天</button>'
                        '<button class="btn btn--sm" type="button" id="mc-ses-prev" aria-label="上个月">‹</button>'
                        '<button class="btn btn--sm" type="button" id="mc-ses-next" aria-label="下个月">›</button>'
                        '</div>'),
               body_id="mc-ses-cal")
        + card("区间洞察", "", icon="tachometer",
               actions='<span class="hint" id="mc-ses-range"></span>',
               body_id="mc-ses-insight")
        + '</div>'
        + card("会话列表", "",
               icon="list", body_id="mc-ses-list", tight=True,
               foot='<div id="mc-ses-count" class="row items-center" '
                    'style="padding:8px 2px;gap:8px"></div>')
        + card("世界时长", "",
               icon="globe", body_id="mc-ses-worlds")
    )

    return '<div id="mc-root"><style>%s</style>%s<script>%s%s</script></div>' % (
        STATS_CSS, body, STATS_JS, _JS)
