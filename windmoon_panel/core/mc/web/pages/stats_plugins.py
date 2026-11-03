"""
插件概览页（服务器数据栏目）
==============================

看每台服务器上装了哪些插件、版本多少、开着还是关着。

页面形状是「三个数字 + 一张分布饼 + 一张可筛选的表」：

1. **表在浏览器里筛，不再回后端**。一个服务器最多几十个插件，跨服合并也就几百
   行 —— 为了切「只看已启用」再发一次请求不值当，还没输入完就过滤完更快。
   后端只按 `server` 过滤（那是数据源不同，必须回后端）。
2. **插件数据是整份覆盖的**。桥插件重连或重载会整份重报一次 `PLUGIN_LIST`，
   后端 `save_plugins` 先清空再写入，所以这里看到的一定是「最后一次上报的样子」，
   不存在「删掉的插件还留着」。
3. **没有版本号就显示「–」**。老插件、自己写的插件未必报 version，空字符串不
   等于「版本是空」，所以统一转成「–」。
4. **只有一台服的时候不画饼**。一个扇区的饼没有信息量，隐藏掉。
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

  var state = { server: 'all', filter: 'all', keyword: '' };
  var rows = [];      /* 服务端给的整份插件表，搜索 / 筛选都在这上面做 */
  var servers = [];   /* [{id, name, count}]，用于饼图和「服务器」列 */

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
    return typeof SC !== 'undefined' && SC && typeof SC.pie === 'function';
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
    var list = data.servers || [];
    box.innerHTML = '<div class="grid cols-auto" style="gap:12px">' +
      tile('插件总数', K.esc(String(total)), '跨服按 服务器 + 插件名 去重') +
      tile('已启用', K.esc(String(enabled))) +
      tile('已禁用', K.esc(String(Math.max(0, total - enabled)))) +
      tile('有数据的服务器', K.esc(String(list.length)) + ' 台') +
    '</div>';
  }

  /* ---------------- 分布饼 ---------------- */

  function renderPie(data) {
    var box = document.getElementById('mc-pl-chart');
    var wrap = document.getElementById('mc-pl-pie-wrap');
    if (!box) return;
    var list = (data.servers || []).filter(function (s) { return Number(s.count) > 0; });
    if (wrap) wrap.hidden = (list.length < 2);
    if (list.length < 2) { box.innerHTML = ''; return; }
    if (!scReady()) {
      box.innerHTML = '<p class="text-sm muted" style="padding:14px 0">图表库没加载</p>';
      return;
    }
    var items = list.map(function (s) {
      return { label: s.name || s.id, value: Number(s.count) || 0 };
    });
    SC.pie(box, { items: items, height: 200 });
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

  function paintNote() {
    var el = document.getElementById('mc-pl-note');
    if (el) el.hidden = (state.server !== 'all');
  }

  function fillServers(list) {
    var sel = document.getElementById('stats-server');
    if (!sel) return;
    list = list || [];
    sel.innerHTML = '<option value="all">全部服务器</option>' + list.map(function (s) {
      return '<option value="' + K.esc(s.id) + '">' + K.esc(s.name || s.id) + '</option>';
    }).join('');
    var exists = false;
    for (var i = 0; i < list.length; i++) {
      if (String(list[i].id) === String(state.server)) { exists = true; break; }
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
    return K.get(API.plugins, { server: state.server }).then(function (res) {
      if (!K.page()) return;
      if (!res.ok) { WM.toast(res.message || '插件数据读取失败', 'danger'); return; }
      var d = res.data || {};
      rows = d.items || [];
      servers = d.servers || [];
      renderTiles(d);
      renderPie(d);
      renderTable();
    }).catch(function (err) {
      if (K.page()) WM.toast((err && err.message) || '插件数据读取失败', 'danger');
    });
  }

  /* ---------------- 启动 ---------------- */

  try {
    var saved = localStorage.getItem(SERVER_KEY);
    if (saved) state.server = saved;
  } catch (e) {}
  paintNote();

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
    body = head("插件概览", "每台服务器装了哪些插件、版本多少、开着还是关着", actions=actions)

    body += ('<div id="mc-pl-note" class="hint" style="margin:-4px 0 12px">'
             '全部服务器：同一插件在多台服上各算一条。</div>')

    # 1) 数字
    body += card("概况", "来自桥插件最近一次上报；重载后整份覆盖。",
                 icon="puzzle-piece", body_id="mc-pl-now")

    # 2) 各服分布
    body += card("各服插件数", "只有一台服时这张图没有信息量，会自动隐藏。",
                 icon="server",
                 body='<div id="mc-pl-pie-wrap"><div id="mc-pl-chart"></div></div>')

    # 3) 列表
    tools = search_box("mc-list-q", "搜索插件 / 版本 / 服务器…")
    tools += seg([("all", "全部"), ("on", "已启用"), ("off", "已禁用")],
                 "状态", on="all", box_id="mc-pl-filter")
    body += card("插件列表", "筛选在浏览器里做，切状态不发请求。",
                 icon="list", actions=tools, body_id="mc-pl-table")

    return '<div id="mc-root"><style>%s</style>%s<script>%s%s</script></div>' % (
        STATS_CSS, body, STATS_JS, _JS)