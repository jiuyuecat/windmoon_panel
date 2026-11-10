"""
插件概览页（服务器数据栏目）
==============================

看每台服务器上装了哪些插件、版本多少、开着还是关着。

页面形状是「三个数字 + 一张分布柱状图 + 一张可筛选的表」：

1. **表在浏览器里筛，不再回后端**。一个服务器最多几十个插件，跨服合并也就几百
   行 —— 为了切「只看已启用」再发一次请求不值当，还没输入完就过滤完更快。
   后端只按 `server` 过滤（那是数据源不同，必须回后端）。
2. **插件数据是整份覆盖的**。桥插件重连或重载会整份重报一次 `PLUGIN_LIST`，
   后端 `save_plugins` 先清空再写入，所以这里看到的一定是「最后一次上报的样子」，
   不存在「删掉的插件还留着」。
3. **没有版本号就显示「–」**。老插件、自己写的插件未必报 version，空字符串不
   等于「版本是空」，所以统一转成「–」。
4. **各服插件数固定按全部服务器统计**。那张柱状图的作用是横向比「哪台服装得多」，
   跟着右上角的选择器走就没有比较对象了，所以它不随选择变化、也一直显示。
"""

from ..kit import JS_KIT, card, head, search_box, seg
from ..stats_kit import STATS_CSS, STATS_JS

_JS = r'''
(function () {
  'use strict';
''' + JS_KIT + r'''
  var root = document.getElementById('mc-root');
  if (!root) return;

  var API = {
    meta: '/api/mc/admin/stats/meta',
    plugins: '/api/mc/admin/stats/plugins'
  };

  var SERVER_KEY = 'mc-stats-server';

  var state = { server: '', filter: 'all', keyword: '' };
  var rows = [];      /* 服务端给的整份插件表，搜索 / 筛选都在这上面做 */
  var servers = [];   /* [{id, name, count}]，用于柱状图和「服务器」列 */

  /* ---------------- 小工具 ---------------- */

  function pad2(n) { return (n < 10 ? '0' : '') + n; }

  function fmtTime(ts) {
    var n = Number(ts);
    if (!ts || !isFinite(n) || n <= 0) return '–';
    var d = new Date(n * 1000);
    if (isNaN(d.getTime())) return '–';
    return (d.getMonth() + 1) + '-' + pad2(d.getDate()) + ' ' +
           pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }

  function scReady() {
    return typeof SC !== 'undefined' && SC && typeof SC.bars === 'function';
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

  function renderTiles(data) {
    var box = document.getElementById('mc-pl-now');
    if (!box) return;
    var total = Number(data.total || 0);
    var enabled = Number(data.enabled || 0);
    box.innerHTML = '<div class="grid cols-auto" style="gap:12px">' +
      tile('插件总数', K.esc(String(total)), '跨服按 服务器 + 插件名 去重') +
      tile('已启用', K.esc(String(enabled))) +
      tile('已禁用', K.esc(String(Math.max(0, total - enabled)))) +
    '</div>';
  }

  /* ---------------- 分布柱状图 ---------------- */

  /* 环形图改成柱状图：各服插件数是「几个数对几个数」的比较，柱高比角度
     更容易看出差多少；环形图在服务器多的时候切片还会挤在一起。 */
  function renderBars(data) {
    var box = document.getElementById('mc-pl-chart');
    var wrap = document.getElementById('mc-pl-bar-wrap');
    if (!box) return;
    /* 这张卡一直显示：切换服务器时图内容不变（后端固定按全部服务器统计），
       只有一台服时它就是一根柱子，也不是没信息量 —— 至少能看出各服多少。 */
    var list = (data.servers || []).filter(function (s) { return Number(s.count) > 0; });
    if (wrap) wrap.hidden = false;
    if (!list.length) {
      box.innerHTML = '<p class="text-sm muted" style="padding:14px 0">还没有插件数据</p>';
      return;
    }
    if (!scReady()) {
      box.innerHTML = '<p class="text-sm muted" style="padding:14px 0">图表库没加载</p>';
      return;
    }
    var labels = list.map(function (s) { return s.name || s.id; });
    var values = list.map(function (s) { return Number(s.count) || 0; });
    /* 一服一色，颜色跟着服务器顺序取调色板；柱子之间靠 x 轴名字区分 */
    var colors = list.map(function (s, i) { return SC.COLORS[i % SC.COLORS.length]; });
    SC.bars(box, { labels: labels, values: values, colors: colors,
                   unit: ' 个', height: 220, yInt: true, showValues: true });
  }

  /* ---------------- 表 ---------------- */

  function match(row) {
    if (state.filter === 'on' && !row.enabled) return false;
    if (state.filter === 'off' && row.enabled) return false;
    if (!state.keyword) return true;
    var k = state.keyword.toLowerCase();
    return String(row.name || '').toLowerCase().indexOf(k) >= 0 ||
           String(row.version || '').toLowerCase().indexOf(k) >= 0 ||
           String(row.server_name || '').toLowerCase().indexOf(k) >= 0;
  }

  function renderTable() {
    var box = document.getElementById('mc-pl-table');
    if (!box) return;
    var list = rows.filter(match);
    if (!list.length) {
      box.innerHTML = '<p class="text-sm muted" style="padding:16px 0;text-align:center">' +
        (rows.length ? '没有匹配的插件' : '还没有插件数据（需要桥插件上报一次插件列表）') +
        '</p>';
      return;
    }
    var body = list.map(function (r) {
      var on = !!r.enabled;
      var badge = on
        ? '<span class="badge badge--ok">已启用</span>'
        : '<span class="badge">已禁用</span>';
      return '<tr>' +
        '<td class="muted">' + K.esc(r.server_name || r.server_id) + '</td>' +
        '<td><b>' + K.esc(r.name || '(未命名)') + '</b></td>' +
        '<td>' + K.esc(r.version ? r.version : '–') + '</td>' +
        '<td>' + badge + '</td>' +
        '<td class="muted">' + K.esc(fmtTime(r.updated_at)) + '</td>' +
      '</tr>';
    }).join('');
    box.innerHTML =
      '<div class="table-wrap"><table class="table"><thead><tr>' +
        '<th>服务器</th><th>插件</th><th>版本</th><th>状态</th><th>更新时间</th>' +
      '</tr></thead><tbody>' + body + '</tbody></table></div>' +
      '<p class="hint" style="margin-top:8px">共 ' + list.length + ' 条' +
      (list.length === rows.length ? '' : '（已筛选，总 ' + rows.length + ' 条）') + '</p>';
  }

  /* ---------------- 服务器选择器 ---------------- */

  /* 选择器只列具体服务器：插件清单是按服上报的，「全部」只是把几份清单拼在一起，
     看不出哪台服装了什么。 */
  function fillServers(list) {
    var sel = document.getElementById('stats-server');
    if (!sel) return;
    list = list || [];
    if (!list.length) {
      sel.innerHTML = '<option value="">暂无服务器</option>';
      return;
    }
    sel.innerHTML = list.map(function (s) {
      return '<option value="' + K.esc(s.id) + '">' + K.esc(s.name || s.id) + '</option>';
    }).join('');
    var exists = false;
    for (var i = 0; i < list.length; i++) {
      if (String(list[i].id) === String(state.server)) { exists = true; break; }
    }
    if (!exists) state.server = String(list[0].id);
    sel.value = state.server;
    sel.addEventListener('change', function () {
      state.server = sel.value || String(list[0].id);
      try { localStorage.setItem(SERVER_KEY, state.server); } catch (e) {}
      load();
    });
  }

  /* ---------------- 取数 ---------------- */

  function load() {
    if (!state.server) return Promise.resolve();
    return K.get(API.plugins, { server: state.server }).then(function (res) {
      if (!K.page()) return;
      if (!res.ok) { WM.toast(res.message || '插件数据读取失败', 'danger'); return; }
      var d = res.data || {};
      rows = d.items || [];
      servers = d.servers || [];
      renderTiles(d);
      renderBars(d);
      renderTable();
    }).catch(function (err) {
      if (K.page()) WM.toast((err && err.message) || '插件数据读取失败', 'danger');
    });
  }

  /* ---------------- 启动 ---------------- */

  try {
    var saved = localStorage.getItem(SERVER_KEY);
    if (saved && saved !== 'all') state.server = saved;
  } catch (e) {}

  K.segs('mc-pl-filter', function (v) {
    state.filter = v || 'all';
    renderTable();
  });

  K.search('mc-list-q', function (v) {
    state.keyword = (v || '').trim();
    renderTable();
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


def get_html() -> str:
    actions = (
        '<select class="input" id="stats-server" style="max-width:200px" aria-label="服务器"></select>'
    )
    body = head("插件概览", "", actions=actions)

    # 1) 数字
    body += card("概况", "", icon="puzzle-piece", body_id="mc-pl-now")

    # 2) 各服分布
    body += card("各服插件数", "", icon="server",
                 body='<div id="mc-pl-bar-wrap"><div id="mc-pl-chart"></div></div>')

    # 3) 列表
    tools = search_box("mc-list-q", "搜索插件 / 版本 / 服务器…")
    tools += seg([("all", "全部"), ("on", "已启用"), ("off", "已禁用")],
                 "状态", on="all", box_id="mc-pl-filter")
    body += card("插件列表", "", icon="list", actions=tools, body_id="mc-pl-table")

    return '<div id="mc-root"><style>%s</style>%s<script>%s%s</script></div>' % (
        STATS_CSS, body, STATS_JS, _JS)