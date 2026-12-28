"""
地理位置页（服务器数据栏目）
==========================

原来这是「玩家数据」页的最后一个 tab，现在拆成独立页面。

内容：中国地图（按省份上色）、省份列表（点行看玩家明细）、进服地址分布、
进服地址总计。右上角有时间档（今天 / 近三天 / 近七天 / 近一月 / 所有），
地图、省份列表、进服地址都跟着这个窗口切，弹窗明细也是同一窗口。

用两个接口（各自独立，失败也各自提示）：
- `/api/mc/admin/stats/players?tab=geo` —— 省份
- `/api/mc/admin/stats/players?tab=joinaddr` —— 进服地址

几件值得写下来的事：

1. **进服地址是稀疏字典**。`series[i].addresses` 只含当天出现过的地址，直接
   `map` 出来长度对不齐。必须先按 `addresses`（已降序的地址名数组）补成完整矩阵，
   缺的填 0。

2. **地理库没装 ≠ 没有玩家**。`meta.geo_ready === false` 时显示「地理库下载中 /
   未安装」，绝不能落到空态里说「暂无数据」，那会让人以为服务器没人玩。

3. **地理位置按省份聚合**。地图是中国地图，一个省一条 path（`SC.china`）；
   省份名由后端归一化（「广西」和「广西壮族自治区」会合并成同一条），前端只负责
   把中文省份名映射成地图 key 上色，映射不到的落在列表末尾的「未知」里。
"""

from ..kit import card, seg
from .skeleton import skel_block, skel_chart, skel_table
from .stats_common import SERVER_SELECT_HTML, common_js, page_head

_JS = r"""
(function () {
  'use strict';
""" + common_js() + r"""
  var root = document.getElementById('mc-root');
  if (!root) return;

  var state = { server: 'all', meta: null, range: '7d' };

  /* ================= 进服地址 ================= */

  /* 稀疏字典 → 完整矩阵：以 addresses（已按次数降序）为列，缺的补 0。
     x 轴标签由后端按时间档给好（天=「11-15」、周=「第一周」、月=「11月」），
     前端不再自己格式化日期。 */
  function fillMatrix(series, addresses) {
    var labels = [];
    var matrix = [];
    var i, j;
    for (i = 0; i < addresses.length; i++) matrix.push([]);
    for (i = 0; i < series.length; i++) {
      var row = series[i] || {};
      labels.push(String(row.label || ''));
      var addrs = row.addresses || {};
      for (j = 0; j < addresses.length; j++) {
        var v = addrs[addresses[j]];
        matrix[j].push(isNum(v) ? Number(v) : 0);
      }
    }
    return { labels: labels, matrix: matrix };
  }

  /* 地址名太长会把图例撑爆，截断到 22 个字符 */
  function shortAddr(a) {
    a = String(a == null ? '' : a);
    return a.length > 22 ? a.slice(0, 21) + '…' : a;
  }

  function drawJoinAddr(d) {
    var series = d.series || [];
    var addresses = d.addresses || [];
    var box = document.getElementById('mc-joinaddr-chart');

    if (box) {
      if (!scReady()) {
        box.innerHTML = emptyBox('图表库没加载');
      } else if (!series.length || !addresses.length) {
        box.innerHTML = emptyBox('这段时间还没有进服地址记录');
      } else {
        /* 地址动辄几十上百个，全铺上去图例就是一面墙：取前 8 个，其余并成「其他」 */
        var TOP = 8;
        var top = addresses.slice(0, TOP);
        var m = fillMatrix(series, top);
        var stacks = [];
        var i;
        for (i = 0; i < top.length; i++) {
          stacks.push({ name: shortAddr(top[i]), values: m.matrix[i], color: groupColor(i) });
        }
        if (addresses.length > TOP) {
          var rest = [];
          for (var di = 0; di < m.labels.length; di++) {
            var sum = 0;
            for (var ai = TOP; ai < addresses.length; ai++) {
              var v = (series[di] || {}).addresses || {};
              var n = v[addresses[ai]];
              if (isNum(n)) sum += Number(n);
            }
            rest.push(sum);
          }
          stacks.push({ name: '其他 ' + (addresses.length - TOP) + ' 个地址', values: rest, color: 'var(--muted)' });
        }
        SC.stacked(box, { labels: m.labels, series: stacks, height: 'fill' });
      }
    }

    var tbox = document.getElementById('mc-joinaddr-total');
    if (tbox) {
      var totals = d.totals || {};
      var keys = Object.keys(totals);
      keys.sort(function (a, b) { return Number(totals[b]) - Number(totals[a]); });
      tbox.innerHTML = tableBox(['地址', '次数'], keys.map(function (k) {
        return '<tr>' + cell('<code class="mono">' + K.esc(k) + '</code>') +
               cell(K.esc(f(totals[k], 0)), 'right') + '</tr>';
      }), ['', 'right']);
    }
  }

  /* ================= 地理位置 =================
     地图是中国地图（SC.china），一个省一条 path。省份名由后端归一化好
     （「广西」与「广西壮族自治区」是同一条），这里只把中文名映射成地图 key。 */

  function provinceKey(name) {
    var s = String(name === null || name === undefined ? '' : name).trim();
    if (!s) return null;
    var map = (typeof SC !== 'undefined' && SC && SC.PROVINCE_KEY) ? SC.PROVINCE_KEY : null;
    return (map && map[s]) || null;
  }

  function drawGeo(provinces) {
    provinces = provinces || [];
    var wbox = document.getElementById('mc-geo-map');
    var tbox = document.getElementById('mc-geo-table');

    /* 省份列表照旧要显示，别因为地图没库就整块空掉 */
    if (tbox) {
      if (!provinces.length) {
        tbox.innerHTML = emptyBox(
          (state.meta && state.meta.geo_ready === false)
            ? '地理库下载中 / 未安装，地理位置暂时为空'
            : '还没有带地理位置的上报记录');
      } else {
        tbox.innerHTML = tableBox(
          ['省份', '玩家数', '平均延迟', '最小延迟', '最大延迟'],
          provinces.map(function (c) {
            return '<tr data-province="' + K.esc(c.province) + '" style="cursor:pointer">' +
              cell(K.esc(c.province || '未知')) +
              cell(K.esc(f(c.players, 0)), 'right') +
              cell(K.esc(f(c.ping_avg, 0, ' ms')), 'right') +
              cell(K.esc(f(c.ping_min, 0, ' ms')), 'right') +
              cell(K.esc(f(c.ping_max, 0, ' ms')), 'right') +
            '</tr>';
          }), ['', 'right', 'right', 'right', 'right']);
      }
    }

    if (wbox) {
      if (!provinces.length) {
        wbox.innerHTML = (state.meta && state.meta.geo_ready === false)
          ? emptyBox('地理库下载中 / 未安装，地理位置暂时为空')
          : emptyBox('还没有带地理位置的上报记录');
      } else if (!scReady() || typeof SC.china !== 'function') {
        wbox.innerHTML = emptyBox('图表库没加载');
      } else {
        var values = {};
        for (var i = 0; i < provinces.length; i++) {
          var c = provinces[i] || {};
          var n = isNum(c.players) ? Number(c.players) : 0;
          /* 「未知」不是省份名，是「查不出省」的人（多半是海外 IP）：
             它在列表里单独一行，既不上图，也不算「省份名没查到位图」。 */
          if (c.province === '未知') continue;
          var key = provinceKey(c.province);
          if (!key) continue;
          values[key] = (values[key] || 0) + n;
        }
        SC.china(wbox, { values: values, height: 360,
                         /* 点地图上的省 = 点省份列表的那一行 */
                         onProvinceClick: function (name) { openProvince(name); } });
      }
    }
  }

  function openProvince(province) {
    var body = '<div class="text-sm muted" style="margin-bottom:10px">正在读「' +
      K.esc(province) + '」的玩家…</div>';
    // bodyHtml：HTML；省份名（后端给的，理论上可控）上面已 K.esc，标题由 WM.modal 转义
    var m = WM.modal({
      title: province + ' · 玩家明细', icon: 'globe', bodyHtml: body, size: 'xl',
      footer: '<div class="flex gap-2"><button class="btn btn--primary btn--sm" data-x="close" type="button">关闭</button></div>'
    });
    m.el.querySelector('[data-x="close"]').addEventListener('click', m.close);

    /* 明细跟省份列表同一个时间档 —— 列表说「近七天 5 人」，弹窗里也得是
       这 5 个人，不能一打开变成全历史名单。窗口模式下「注册时间」实际是
       「区间内首次进服」，列名跟着换。 */
    var ranged = state.range && state.range !== 'all';
    K.get(API, { tab: 'geo', server: state.server, province: province,
                 range: state.range }).then(function (res) {
      if (!K.page()) return;
      var box = m.el.querySelector('.modal-body') || m.el;
      if (!res.ok) {
        /* 打开着的弹窗里给个错提示，比关掉弹窗什么都看不到强 */
        box.innerHTML = '<p class="text-sm danger">' + K.esc(res.message || '读取失败') + '</p>';
        WM.toast(res.message || '读取失败', 'danger');
        return;
      }
      var players = (res.data || {}).players || [];
      if (!players.length) {
        box.innerHTML = emptyBox('这个省份还没有玩家明细');
        return;
      }
      box.innerHTML = tableBox(
        ['玩家', '游戏时长', '上线次数', ranged ? '首次进服' : '注册时间', '最后在线', '延迟'],
        players.map(function (p) {
          return '<tr>' +
            cell('<b>' + K.esc(nameOf(p)) + '</b>' +
                 (p.uuid ? ' <code class="mono text-xs muted">' + K.esc(p.uuid) + '</code>' : '')) +
            cell(K.esc(fmtSec(p.playtime)), 'right') +
            cell(K.esc(f(p.sessions, 0)), 'right') +
            cell(K.esc(fmtTs(p.registered))) +
            cell(K.esc(fmtTs(p.last_seen))) +
            cell(K.esc(f(p.ping_avg, 0, ' ms')), 'right') +
          '</tr>';
        }), ['', 'right', 'right', '', '', 'right']);
    }).catch(function (err) {
      if (K.page()) WM.toast((err && err.message) || '读取失败', 'danger');
    });
  }

  /* ================= 取数 ================= */

  /* 两个请求都带 range（今天 / 3d / 7d / 30d / all）—— 省份聚合和进服地址
     跟着右上角的时间档一起切。 */
  function load() {
    var geoReq = K.get(API, { tab: 'geo', server: state.server, range: state.range }).then(function (res) {
      if (!K.page()) return;
      if (!res.ok) {
        WM.toast(res.message || '地理数据读取失败', 'danger');
        return;
      }
      drawGeo((res.data || {}).provinces);
    }).catch(function (err) {
      if (K.page()) WM.toast((err && err.message) || '地理数据读取失败', 'danger');
    });

    var addrReq = K.get(API, { tab: 'joinaddr', server: state.server, range: state.range }).then(function (res) {
      if (!K.page()) return;
      if (!res.ok) {
        WM.toast(res.message || '进服地址数据读取失败', 'danger');
        return;
      }
      drawJoinAddr(res.data || {});
    }).catch(function (err) {
      if (K.page()) WM.toast((err && err.message) || '进服地址数据读取失败', 'danger');
    });

    return Promise.all([geoReq, addrReq]);
  }

  /* ================= 接线 ================= */

  /* 时间档切换：地图 / 省份列表 / 进服地址都跟着重取。
     按钮顺序从短到长，跟性能状态页的右上角同一套摆法。 */
  K.segs('mc-geo-seg', function (v) {
    state.range = v || '7d';
    load();
  });

  /* 省份列表行：点了看这个省份的玩家明细 */
  root.addEventListener('click', function (e) {
    var row = e.target.closest('[data-province]');
    if (row) openProvince(row.dataset.province);
  });

  /* ================= 启动 ================= */

  initServerSelect(function (server, meta) {
    state.server = server;
    state.meta = meta;
    load();
  });
})();
"""


def get_html() -> str:
    # 页头：时间档分段按钮 + 服务器选择器，都放右上角（跟性能状态页同款）。
    # 默认「近七天」—— 地图 / 省份列表 / 进服地址统一这一个窗口。
    actions = (
        seg([("today", "今天"), ("3d", "近三天"), ("7d", "近七天"),
             ("30d", "近一月"), ("all", "所有")],
            "统计区间", on="7d", box_id="mc-geo-seg")
        + SERVER_SELECT_HTML
    )
    body = page_head("地理位置", actions=actions)
    # 第一行：地图和进服地址分布并排。
    # 两张卡直接当网格项 —— 网格默认 stretch，同一行的卡片底边自动对齐。
    # 右边那张的图用 height='fill' 撑满卡片：地图高 360 多像素，图表写死 260
    # 的话右边卡片比左边矮一截，底边就错开了。
    join_chart = (
        '<div class="chart-box--fill" style="flex:1;min-height:0;display:flex;'
        'flex-direction:column"><div id="mc-joinaddr-chart">' + skel_chart(260) +
        '</div></div>'
    )
    body += (
        '<div class="grid cols-2" style="gap:12px">'
        + card("中国地图", "", icon="globe", body_id="mc-geo-map",
               body=skel_block(340))
        + card("进服地址分布", "", icon="globe", cls="card--stretch", body=join_chart)
        + '</div>'
    )
    # 第二行：省份列表和进服地址总计。省份列表长得多，这一行不拉齐高度
    # （align-items:start），否则「总计」下面会空一大块。
    body += (
        '<div class="grid cols-2" style="gap:12px;align-items:start">'
        + card("省份列表", "", icon="list", body_id="mc-geo-table",
               body=skel_table(8, 5))
        + card("总计", "", icon="list", body_id="mc-joinaddr-total",
               body=skel_table(6, 2))
        + '</div>'
    )

    # 图表库 SC 与它的样式（stats-kit.js / stats-kit.css）由外壳 base.html 加载一次，
    # 片段里只带页面自己的东西 —— 全局 SC 在页面脚本执行前就已经在了。
    return '<div id="mc-root">%s<script>%s</script></div>' % (body, _JS)
