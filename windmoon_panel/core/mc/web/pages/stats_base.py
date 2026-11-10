"""
玩家概况页（服务器数据栏目）
==========================

原来这是「玩家数据」页的第二个 tab，现在拆成独立页面。

内容：玩家发展（各分组的周人数折线）、当前玩家数（五档横条）、
总体趋势、玩家流动（新玩家转活跃 / 活跃掉出活跃档）。

数据来自 `/api/mc/admin/stats/players?tab=base`。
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

  /* 五档分组的显示名。接口的 `groups` 优先，没给就按契约第 2 节写死。 */
  function groupLabels(d) {
    var g = d.groups;
    if (Object.prototype.toString.call(g) === '[object Array]' && g.length) return g;
    return ['不活跃', '偶尔上线', '经常上线', '活跃', '非常活跃'].slice();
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

  /* 图上按「非常活跃 → 不活跃」排：越活跃越靠前，和图例顺序一致 */
  function reversedIdx(n) {
    var out = [];
    for (var i = n - 1; i >= 0; i--) out.push(i);
    return out;
  }

  function drawBase(d) {
    var labels = groupLabels(d);
    var order = reversedIdx(labels.length);

    /* 玩家发展：每条线一个分组，横轴是周。折线能直接比「不同分组的人数
       各自怎么走」，堆叠柱只能看出总量。 */
    var box = document.getElementById('mc-base-dev');
    if (box) {
      if (!scReady()) {
        box.innerHTML = emptyBox('图表库没加载');
      } else {
        var sp = splitDevelopment(d.development);
        var series = [];
        for (var oi = 0; oi < order.length; oi++) {
          var gi = order[oi];
          var pts = [];
          for (var ri = 0; ri < sp.rows.length; ri++) {
            var g = sp.rows[ri][String(gi)];
            pts.push({ x: ri, y: isNum(g) ? Number(g) : 0 });
          }
          series.push({ name: String(labels[gi]), points: pts, color: groupColor(gi) });
        }
        SC.line(box, {
          series: series,
          unit: '人',
          height: 260,
          yTicks: 4,
          yInt: true,
          xLabels: sp.labels
        });
      }
    }

    /* 当前玩家数：各分组此刻多少人。横条列表比饼图好读 —— 五档的数值
       直接写在条尾，不用在扇形上估角度；分组名也不会被挤成竖排。 */
    var pbox = document.getElementById('mc-base-pie');
    if (pbox) {
      var cur = d.current || {};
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
        var gi2 = order[ci];
        var v2 = cur[String(gi2)];
        var n2 = isNum(v2) ? Number(v2) : 0;
        var pct = total ? (n2 / total * 100) : 0;
        var w = maxv ? (n2 / maxv * 100) : 0;
        rowsHtml +=
          '<div class="row items-center gap-2" style="padding:7px 0;border-top:1px solid var(--border)">' +
            '<span class="text-sm" style="width:74px;flex:none">' + K.esc(String(labels[gi2])) + '</span>' +
            '<span style="flex:1 1 auto;height:8px;border-radius:4px;background:var(--border);overflow:hidden">' +
              '<i style="display:block;height:100%;width:' + w.toFixed(1) + '%;background:' +
                groupColor(gi2) + '"></i>' +
            '</span>' +
            '<b class="text-sm" style="width:38px;flex:none;text-align:right">' + K.esc(f(n2, 0)) + '</b>' +
            '<span class="hint" style="width:48px;flex:none;text-align:right">' +
              K.esc(pct.toFixed(1) + '%') + '</span>' +
          '</div>';
      }
      pbox.innerHTML = rowsHtml
        ? ('<div style="padding:2px 0 4px">' + rowsHtml + '</div>')
        : emptyBox('还没有玩家');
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
        tile('活跃玩家挂机占比', fmtPct(t.regular_afk_pct), '只算活跃玩家') +
      '</div>';
    }

    var ibox = document.getElementById('mc-base-insights');
    if (ibox) {
      var ins = d.insights || {};
      ibox.innerHTML = '<div class="grid cols-auto" style="gap:12px">' +
        tile('新玩家转为活跃玩家', f(ins.new_to_regular, 0), '注册后活跃度达标的人数') +
        tile('活跃玩家转为不活跃', f(ins.regular_to_inactive, 0), '曾经活跃、现在掉出活跃档') +
      '</div>';
    }
  }

  /* ================= 取数 ================= */

  function load() {
    return K.get(API, { tab: 'base', server: state.server }).then(function (res) {
      if (!K.page()) return;
      if (!res.ok) {
        WM.toast(res.message || '玩家概况数据读取失败', 'danger');
        return;
      }
      drawBase(res.data || {});
    }).catch(function (err) {
      if (K.page()) WM.toast((err && err.message) || '玩家概况数据读取失败', 'danger');
    });
  }

  /* ================= 启动 ================= */

  initServerSelect(function (server) {
    state.server = server;
    load();
  });
})();
"""


def get_html() -> str:
    body = page_head("玩家概况", actions=SERVER_SELECT_HTML)
    body += (
        '<div class="grid cols-2" style="gap:12px">'
        + card("玩家发展", "每周五档分组的人数变化。",
               icon="bar-chart", body_id="mc-base-dev")
        + card("当前玩家数", "此刻五档分组各有多少人。",
               icon="bar-chart", body_id="mc-base-pie")
        + '</div>'
        # 趋势格子多、流动只有两格：3:2 分栏，流动挨在趋势右边，不单独占一行
        + '<div class="grid split-r" style="gap:12px">'
        + card("趋势", "总体与活跃玩家的时长、上线次数与挂机占比。",
               icon="line-chart", body_id="mc-base-trends")
        + card("流动", "分组之间的流动：新玩家转为活跃、老玩家掉档。",
               icon="refresh-cw", body_id="mc-base-insights")
        + '</div>'
    )

    return '<div id="mc-root"><style>%s</style>%s<script>%s%s</script></div>' % (
        STATS_CSS, body, STATS_JS, _JS)
