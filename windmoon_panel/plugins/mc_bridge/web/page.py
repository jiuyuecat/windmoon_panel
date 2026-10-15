"""「MC 服务器」管理页 —— 服务器状态、玩家工单、密钥、转发设置与桥接参数。"""


def get_html():
    # 用 r''' 原样字符串：JS 字符串里的 \n 不能被 Python 先吃掉
    return r'''
<div id="mc-root">
<div class="page-head">
  <div>
    <h1>MC 服务器</h1>
    <p>服务器状态、玩家工单与 QQ 转发</p>
  </div>
  <div class="actions">
    <label class="row gap-2 text-sm muted" style="cursor:pointer">
      <span class="switch switch--sm"><input type="checkbox" id="mc-auto" checked><i></i></span>
      自动刷新
    </label>
    <button class="btn btn--sm" id="mc-refresh" type="button">
      <svg class="ic ic-13"><use href="/static/icons.svg#i-refresh"></use></svg>刷新
    </button>
    <button class="btn btn--sm btn--primary" id="mc-add" type="button">
      <svg class="ic ic-13"><use href="/static/icons.svg#i-plus"></use></svg>添加服务器
    </button>
  </div>
</div>

<!-- 服务器卡片 -->
<div id="mc-servers"></div>

<!-- 工单 -->
<div class="card" style="margin-top:16px">
  <div class="card-head">
    <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-ticket"></use></svg>
    <div><h3>玩家工单</h3><p id="mc-ticket-hint">加载中…</p></div>
    <div class="actions">
      <div class="segmented" role="group" aria-label="按处理状态筛选">
        <button type="button" class="on" data-filter="pending">未处理</button>
        <button type="button" data-filter="done">已处理</button>
        <button type="button" data-filter="all">全部</button>
      </div>
      <button class="btn btn--sm btn--danger-ghost" id="mc-clear" type="button">
        <svg class="ic ic-13"><use href="/static/icons.svg#i-trash-o"></use></svg>清空已处理
      </button>
    </div>
  </div>
  <div id="mc-tickets" class="card-body tight"></div>
  <div class="card-foot" id="mc-foot" hidden></div>
</div>

<!-- 转发设置 -->
<div class="card">
  <div class="card-head">
    <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-sliders"></use></svg>
    <div><h3>转发设置</h3><p>工单和上下线通知发到哪个 QQ 群</p></div>
    <span class="badge" id="mc-qq-badge" style="margin-left:auto">–</span>
  </div>
  <div class="card-body">
    <div class="grid cols-2" style="gap:16px 24px">
      <div class="row between items-center">
        <div>
          <div class="text-sm">转发到 QQ 群</div>
          <div class="hint">关闭后工单只留在面板，不再发群消息</div>
        </div>
        <span class="switch shrink-0"><input type="checkbox" id="mc-fwd-enabled"><i></i></span>
      </div>
      <div>
        <label class="text-sm" for="mc-group">转发群号</label>
        <input class="input mt-1" id="mc-group" type="text" inputmode="numeric" placeholder="例如 967257195">
      </div>
      <div>
        <div class="row between items-center">
          <div class="text-sm">服务器上线通知</div>
          <span class="switch shrink-0"><input type="checkbox" id="mc-notify-online"><i></i></span>
        </div>
        <div class="row between items-center mt-1" style="margin-top:12px">
          <div class="text-sm">服务器离线通知</div>
          <span class="switch shrink-0"><input type="checkbox" id="mc-notify-offline"><i></i></span>
        </div>
      </div>
    </div>
    <div class="row mt-1" style="margin-top:16px">
      <button class="btn btn--primary" id="mc-save" type="button">
        <svg class="ic ic-13"><use href="/static/icons.svg#i-save"></use></svg>保存设置
      </button>
    </div>
  </div>
</div>

<!-- 桥接参数 -->
<div class="card" style="margin-top:16px">
  <div class="card-head">
    <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-sliders"></use></svg>
    <div><h3>桥接参数</h3><p>双向 WS 桥的监听地址与心跳。改端口后会自动重启桥</p></div>
  </div>
  <div class="card-body">
    <div class="grid cols-2" style="gap:16px 24px">
      <div class="row between items-center">
        <div>
          <div class="text-sm">启用双向桥</div>
          <div class="hint">关掉后面板不再监听桥端口，MC 服务器将无法连接</div>
        </div>
        <span class="switch shrink-0"><input type="checkbox" id="mc-ws-enabled"><i></i></span>
      </div>
      <div>
        <label class="text-sm" for="mc-ws-port">监听端口</label>
        <input class="input mt-1" id="mc-ws-port" type="text" inputmode="numeric" placeholder="24770">
      </div>
      <div>
        <label class="text-sm" for="mc-ws-host">监听地址</label>
        <input class="input mt-1" id="mc-ws-host" type="text" placeholder="0.0.0.0">
        <div class="hint mt-1">0.0.0.0 = 所有网卡都收；填内网 IP 可限制只让本机网络连</div>
      </div>
      <div>
        <label class="text-sm" for="mc-hb">心跳超时（秒）</label>
        <input class="input mt-1" id="mc-hb" type="text" inputmode="numeric" placeholder="180">
        <div class="hint mt-1">超过这么久没收到心跳就当作掉线，最小 30 秒</div>
      </div>
    </div>
    <div class="mt-1" style="margin-top:16px">
      <label class="text-sm" for="mc-tpl">工单文本模板</label>
      <textarea class="input mt-1" id="mc-tpl" rows="4" style="width:100%;font-family:monospace"></textarea>
      <div class="hint mt-1">
        可用占位符：{time} {player} {server} {issue} {reported_by}
      </div>
    </div>
    <div class="row mt-1" style="margin-top:16px">
      <button class="btn btn--primary" id="mc-save-bridge" type="button">
        <svg class="ic ic-13"><use href="/static/icons.svg#i-save"></use></svg>保存并重启桥
      </button>
    </div>
  </div>
</div>

</div>

<script>
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };

  var API = {
    state:    '/api/mc/admin/state',
    sAdd:     '/api/mc/admin/server/add',
    sUpdate:  '/api/mc/admin/server/update',
    sDelete:  '/api/mc/admin/server/delete',
    tUpdate:  '/api/mc/admin/ticket/update',
    tDelete:  '/api/mc/admin/ticket/delete',
    tForward: '/api/mc/admin/ticket/forward',
    tClear:   '/api/mc/admin/ticket/clear',
    settings: '/api/mc/admin/settings'
  };
  var PER_PAGE = 20;

  var S = { servers: [], tickets: [], settings: {}, qqConnected: false };
  var filter = 'pending';
  var page = 1;
  var timer = null;

  /* ---------------- 服务器卡片 ---------------- */

  function serverBadge(s) {
    if (!s.ever_reported) return '<span class="badge">未上报</span>';
    if (s.online) return '<span class="badge badge--ok"><i class="dot dot-live"></i>在线</span>';
    return '<span class="badge badge--danger"><i class="dot"></i>离线</span>';
  }

  function agoText(s) {
    if (!s.ever_reported) return '还没有上报过';
    var secs = s.seen_ago;
    if (secs == null) return '最后上报 –';
    return '最后上报 ' + (secs < 5 ? '刚刚' : WM.fmtDur(secs) + '前');
  }

  function tpsText(v) {
    if (v == null || v < 0) return '–';
    return String(v);
  }

  function paintServers() {
    var box = $('mc-servers');
    if (!S.servers.length) {
      WM.emptyInto(box, '还没有添加服务器', '点右上角「添加服务器」生成密钥，填到服务器上的 WindmoonBridge 插件里', 'server');
      return;
    }
    box.innerHTML = '<div class="grid cols-auto">' + S.servers.map(function (s) {
      var st = s.status || {};
      var muted = s.online ? '' : ' style="opacity:.72"';
      var keyLine = '<div class="row gap-2 items-center mt-1">' +
          '<code class="mono text-xs truncate" style="flex:1" title="' + WM.esc(s.key || '') + '">' +
            WM.esc(s.key || '') + '</code>' +
          '<button class="btn btn--sm btn--ghost shrink-0" data-copykey="' + WM.esc(s.key || '') + '" type="button">复制</button>' +
        '</div>';
      var hint = s.ever_reported ? '' :
        '<p class="hint mt-1">还没收到上报 —— 把密钥填进服务器上的 <code class="mono">config.yml</code>，重启或 /wm reload</p>';
      return '' +
        '<div class="card"' + muted + '>' +
          '<div class="card-head">' +
            '<svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-server"></use></svg>' +
            '<div class="grow" style="min-width:0">' +
              '<h3 class="truncate" title="' + WM.esc(s.name || '') + '">' + WM.esc(s.name || '') +
                (s.enabled ? '' : ' <span class="badge">已停用</span>') + '</h3>' +
              '<p>' + WM.esc(agoText(s)) + '</p>' +
            '</div>' +
            serverBadge(s) +
          '</div>' +
          '<div class="card-body">' +
            '<div class="grid cols-2" style="gap:12px">' +
              '<div><div class="text-xs muted">在线</div><div class="bold">' +
                (st.online == null ? '–' : WM.esc(String(st.online))) +
                '<span class="subtle text-xs">' + (st.max ? ' / ' + WM.esc(String(st.max)) : '') + '</span></div></div>' +
              '<div><div class="text-xs muted">TPS</div><div class="bold">' + WM.esc(tpsText(st.tps)) + '</div></div>' +
            '</div>' +
            // 版本和 MOTD 各占一行 —— 塞进三列网格里会被挤成「Paper 1.2…」，等于没显示
            (st.version ? '<p class="hint mt-1 truncate" title="' + WM.esc(st.version) + '">' +
              WM.esc(st.version) + '</p>' : '') +
            (st.motd ? '<p class="hint truncate" title="' + WM.esc(st.motd) + '">' + WM.esc(st.motd) + '</p>' : '') +
            keyLine + hint +
          '</div>' +
          '<div class="card-foot">' +
            '<button class="btn btn--sm" data-act="rename" data-id="' + WM.esc(s.id) + '" type="button">重命名</button>' +
            '<button class="btn btn--sm" data-act="regenerate" data-id="' + WM.esc(s.id) + '" type="button">重新生成密钥</button>' +
            '<button class="btn btn--sm" data-act="toggle" data-id="' + WM.esc(s.id) + '" type="button">' +
              (s.enabled ? '停用' : '启用') + '</button>' +
            '<button class="btn btn--sm btn--danger-ghost" data-act="delete" data-id="' + WM.esc(s.id) + '" type="button" style="margin-left:auto">删除</button>' +
          '</div>' +
        '</div>';
    }).join('') + '</div>';
  }

  /* ---------------- 工单列表 ---------------- */

  var MATCH = {
    pending: function (t) { return !t.handled; },
    done: function (t) { return t.handled; },
    all: function () { return true; }
  };

  function filtered() {
    return S.tickets.filter(MATCH[filter] || MATCH.all);
  }

  function paintTickets() {
    var box = $('mc-tickets');
    var rows = filtered();
    var pending = S.tickets.filter(MATCH.pending).length;
    $('mc-ticket-hint').textContent = S.tickets.length
      ? ('共 ' + S.tickets.length + ' 条 · 未处理 ' + pending + ' 条')
      : '还没有收到工单';

    if (!rows.length) {
      WM.emptyInto(box, S.tickets.length ? '这一类里没有工单' : '还没有收到工单',
                   S.tickets.length ? '' : '玩家在游戏里用 /wm feedback 提交后会出现在这里', 'ticket');
      $('mc-foot').hidden = true;
      return;
    }

    var start = (page - 1) * PER_PAGE;
    var slice = rows.slice(start, start + PER_PAGE);

    box.innerHTML = slice.map(function (t) {
      var badge = t.handled
        ? '<span class="badge badge--ok" style="margin-top:2px">已处理</span>'
        : '<span class="badge badge--warn" style="margin-top:2px">待处理</span>';
      var fwd = t.forwarded ? ''
        : '<span class="badge badge--danger" title="' + WM.esc(t.forward_error || '未转发') + '">未转发</span>';
      var handledNote = t.handled && t.handled_at
        ? '<span class="subtle text-xs">' + WM.esc(WM.fmtTime(t.handled_at, true)) + ' 处理</span>' : '';
      return '<div class="list-item" style="align-items:flex-start">' +
          badge +
          '<div class="grow" style="min-width:0">' +
            '<div class="flex gap-2 wrap items-center">' +
              '<b class="text-sm">' + WM.esc(t.player || '-') + '</b>' +
              '<span class="badge">' + WM.esc(t.server || '-') + '</span>' +
              fwd +
              '<span class="subtle text-xs">' + WM.esc(WM.fmtTime(t.time, true)) + '</span>' +
              handledNote +
            '</div>' +
            '<div class="mt-1" style="word-break:break-word">' + WM.esc(t.issue || '') + '</div>' +
            '<div class="hint mt-1">上报自 ' + WM.esc(t.reported_by || '-') + '</div>' +
          '</div>' +
          '<div class="row gap-2 shrink-0">' +
            '<button class="btn btn--sm" data-t="handle" data-id="' + WM.esc(t.id) + '" data-val="' + (t.handled ? '0' : '1') + '" type="button">' +
              (t.handled ? '标记未处理' : '标记已处理') + '</button>' +
            (t.forwarded ? '' :
              '<button class="btn btn--sm" data-t="forward" data-id="' + WM.esc(t.id) + '" type="button">' +
              '<svg class="ic ic-13"><use href="/static/icons.svg#i-external-link"></use></svg>补发</button>') +
            '<button class="btn btn--sm btn--ghost" data-t="delete" data-id="' + WM.esc(t.id) + '" type="button" aria-label="删除">' +
              '<svg class="ic ic-13"><use href="/static/icons.svg#i-trash-o"></use></svg></button>' +
          '</div>' +
        '</div>';
    }).join('');

    var foot = $('mc-foot');
    if (rows.length <= PER_PAGE) { foot.hidden = true; return; }
    foot.hidden = false;
    foot.innerHTML = '';
    foot.appendChild(WM.el('span', 'text-sm muted', '共 ' + rows.length + ' 条'));
    var pager = WM.pagination({
      page: page, total: rows.length, perPage: PER_PAGE,
      onChange: function (p) { page = p; paintTickets(); }
    });
    pager.style.marginLeft = 'auto';
    foot.appendChild(pager);
  }

  /* ---------------- 设置表单 ---------------- */

  function paintSettings() {
    var c = S.settings || {};
    $('mc-fwd-enabled').checked = c.forward_enabled !== false;
    $('mc-group').value = c.forward_group || '';
    $('mc-notify-online').checked = c.notify_online !== false;
    $('mc-notify-offline').checked = c.notify_offline !== false;

    $('mc-ws-enabled').checked = c.ws_enabled !== false;
    $('mc-ws-port').value = c.ws_port || 24770;
    $('mc-ws-host').value = c.ws_host || '0.0.0.0';
    $('mc-hb').value = c.heartbeat_timeout || 180;
    $('mc-tpl').value = c.ticket_template || '';

    var badge = $('mc-qq-badge');
    if (S.qqConnected) {
      badge.className = 'badge badge--ok';
      badge.innerHTML = '<i class="dot dot-live"></i>QQ 已连接';
    } else {
      badge.className = 'badge badge--danger';
      badge.innerHTML = '<i class="dot"></i>QQ 未连接';
    }
  }

  /* ---------------- 拉取 ---------------- */

  function load(showLoading) {
    if (!$('mc-servers')) { stopTimer(); return; }
    if (showLoading) WM.loadingInto($('mc-tickets'), '加载中…');
    WM.fetchJSON(API.state).then(function (res) {
      // 请求发出后页面可能已经被换掉了，回调里再确认一次
      if (!$('mc-servers')) { stopTimer(); return; }
      if (!res.ok) { WM.errorInto($('mc-tickets'), res.message); return; }
      S.servers = res.data.servers || [];
      S.tickets = res.data.tickets || [];
      S.settings = res.data.settings || {};
      S.qqConnected = !!res.data.qq_connected;
      paintServers();
      paintSettings();
      paintTickets();
    });
  }

  /* ---------------- 服务器操作 ---------------- */

  function addServer() {
    var m = WM.modal({
      title: '添加服务器', icon: 'server', size: 'sm',
      body: '<label class="text-sm" for="mc-new-name">服务器名</label>' +
            '<input class="input mt-1" id="mc-new-name" placeholder="例如 原版服" maxlength="32">' +
            '<p class="hint mt-1">这个名字会显示在面板和 QQ 通知里，之后也能改。</p>',
      footer: '<div class="flex gap-2">' +
                '<button class="btn" data-x="cancel" type="button">取消</button>' +
                '<button class="btn btn--primary" data-x="ok" type="button">生成密钥</button>' +
              '</div>'
    });
    var input = m.el.querySelector('#mc-new-name');
    var submit = function () {
      var name = (input.value || '').trim();
      if (!name) { WM.toast('请先填服务器名', 'danger'); input.focus(); return; }
      WM.fetchJSON(API.sAdd, { method: 'POST', body: { name: name } }).then(function (res) {
        if (!res.ok) { WM.toast(res.message || '添加失败', 'danger'); return; }
        m.close();
        showKeyModal(res.data.server, true);
        load(false);
      });
    };
    m.el.querySelector('[data-x="cancel"]').addEventListener('click', m.close);
    m.el.querySelector('[data-x="ok"]').addEventListener('click', submit);
    input.addEventListener('keydown', function (e) { if (e.key === 'Enter') submit(); });
  }

  function showKeyModal(server, isNew) {
    // 插件侧只有一个地址：完整的双向桥 ws 地址。主机名取浏览器访问面板用的
    // 主机名（MC 服不在同一台机器时用户自己换成面板 IP），端口取插件设置里的
    // ws_port。**不能用 location.origin** —— 那个会带上网页端口，而网页端口是
    // Flask，不认 WebSocket 升级。
    var host = location.hostname || '127.0.0.1';
    var wsPort = (S.settings && S.settings.ws_port) || 24770;
    var url = 'ws://' + host + ':' + wsPort + '/mc/bridge';
    var snippet = 'bridge:\n  url: "' + url + '"\n  key: "' + server.key + '"';
    var body =
      '<p class="text-sm muted">把下面这段填进服务器上的 <code class="mono">plugins/WindmoonBridge/config.yml</code>：</p>' +
      '<pre class="console" style="margin:10px 0;white-space:pre-wrap">' + WM.esc(snippet) + '</pre>' +
      '<div class="row gap-2 items-center">' +
        '<code class="mono truncate" style="flex:1" title="' + WM.esc(server.key) + '">' + WM.esc(server.key) + '</code>' +
        '<button class="btn btn--sm" id="mc-key-copy" type="button">复制密钥</button>' +
      '</div>' +
      '<p class="hint mt-1">每台服务器一把密钥。' +
        '<code class="mono">bridge.url</code> 这一个地址就是双向桥地址，' +
        '端口是桥端口（<b>不是</b>你访问面板的网页端口，网页那个是 Flask 不认 WebSocket）。' +
        'MC 服不在面板这台机器上时，把 <code class="mono">ws://</code> 后面的主机名' +
        '换成面板的局域网 / 公网 IP。填错端口的表现是桥根本连不上，' +
        '状态上报、远程命令、绑定、群服互通会一起不好使。之后也能在服务器卡片上复制。</p>';
    var m = WM.modal({ title: isNew ? '服务器已添加' : '新的密钥', icon: 'key', body: body });
    var copyBtn = m.el.querySelector('#mc-key-copy');
    if (copyBtn) copyBtn.addEventListener('click', function () {
      WM.copy(server.key).then(function (ok) {
        WM.toast(ok ? '密钥已复制' : '复制失败，请手动选中', ok ? 'ok' : 'danger');
      });
    });
  }

  function serverAction(act, id) {
    var s = null;
    for (var i = 0; i < S.servers.length; i++) { if (S.servers[i].id === id) { s = S.servers[i]; break; } }
    if (!s) return;

    if (act === 'rename') {
      var m = WM.modal({
        title: '重命名服务器', icon: 'pencil', size: 'sm',
        body: '<input class="input" id="mc-rn" maxlength="32" value="' + WM.esc(s.name) + '">',
        footer: '<div class="flex gap-2">' +
                  '<button class="btn" data-x="cancel" type="button">取消</button>' +
                  '<button class="btn btn--primary" data-x="ok" type="button">保存</button>' +
                '</div>'
      });
      var input = m.el.querySelector('#mc-rn');
      var doIt = function () {
        var name = (input.value || '').trim();
        if (!name) { WM.toast('名字不能为空', 'danger'); return; }
        WM.fetchJSON(API.sUpdate, { method: 'POST', body: { id: id, action: 'rename', name: name } })
          .then(function (res) { WM.toast(res.message, res.ok ? 'ok' : 'danger'); if (res.ok) { m.close(); load(false); } });
      };
      m.el.querySelector('[data-x="cancel"]').addEventListener('click', m.close);
      m.el.querySelector('[data-x="ok"]').addEventListener('click', doIt);
      input.addEventListener('keydown', function (e) { if (e.key === 'Enter') doIt(); });
      return;
    }

    if (act === 'toggle') {
      WM.fetchJSON(API.sUpdate, { method: 'POST', body: { id: id, action: 'toggle' } })
        .then(function (res) { WM.toast(res.message, res.ok ? 'ok' : 'danger'); load(false); });
      return;
    }

    if (act === 'regenerate') {
      WM.confirm({
        title: '重新生成密钥', danger: true, okText: '重新生成',
        body: '「' + s.name + '」的旧密钥会立刻失效，服务器会一直上报失败，直到你更新 config.yml 并重启插件。'
      }).then(function (yes) {
        if (!yes) return;
        WM.fetchJSON(API.sUpdate, { method: 'POST', body: { id: id, action: 'regenerate' } })
          .then(function (res) {
            if (!res.ok) { WM.toast(res.message || '操作失败', 'danger'); return; }
            showKeyModal(res.data.server, false);
            load(false);
          });
      });
      return;
    }

    if (act === 'delete') {
      WM.confirm({
        title: '删除服务器', danger: true, okText: '删除',
        body: '将删除「' + s.name + '」及其密钥。已经收到的工单会保留。'
      }).then(function (yes) {
        if (!yes) return;
        WM.fetchJSON(API.sDelete, { method: 'POST', body: { id: id } })
          .then(function (res) { WM.toast(res.message, res.ok ? 'ok' : 'danger'); load(false); });
      });
    }
  }

  /* ---------------- 事件 ---------------- */

  $('mc-servers').addEventListener('click', function (e) {
    var copy = e.target.closest('[data-copykey]');
    if (copy) {
      WM.copy(copy.dataset.copykey).then(function (ok) {
        WM.toast(ok ? '密钥已复制' : '复制失败，请手动选中', ok ? 'ok' : 'danger');
      });
      return;
    }
    var btn = e.target.closest('[data-act]');
    if (btn) serverAction(btn.dataset.act, btn.dataset.id);
  });

  $('mc-tickets').addEventListener('click', function (e) {
    var btn = e.target.closest('[data-t]');
    if (!btn) return;
    var id = btn.dataset.id;
    var kind = btn.dataset.t;

    if (kind === 'handle') {
      WM.fetchJSON(API.tUpdate, { method: 'POST', body: { id: id, handled: btn.dataset.val === '1' } })
        .then(function (res) { WM.toast(res.message, res.ok ? 'ok' : 'danger'); load(false); });
    } else if (kind === 'forward') {
      WM.busy(btn, '发送中');
      WM.fetchJSON(API.tForward, { method: 'POST', body: { id: id } })
        .then(function (res) { WM.toast(res.message, res.ok ? 'ok' : 'danger'); load(false); });
    } else if (kind === 'delete') {
      WM.confirm({ title: '删除工单', danger: true, okText: '删除', body: '删除后不可恢复。' })
        .then(function (yes) {
          if (!yes) return;
          WM.fetchJSON(API.tDelete, { method: 'POST', body: { id: id } })
            .then(function (res) { WM.toast(res.message, res.ok ? 'ok' : 'danger'); load(false); });
        });
    }
  });

  document.querySelectorAll('[data-filter]').forEach(function (b) {
    b.addEventListener('click', function () {
      document.querySelectorAll('[data-filter]').forEach(function (x) { x.classList.remove('on'); });
      b.classList.add('on');
      filter = b.dataset.filter;
      page = 1;
      paintTickets();
    });
  });

  $('mc-clear').addEventListener('click', function () {
    WM.confirm({
      title: '清空已处理工单', danger: true, okText: '清空',
      body: '只清已标记为「已处理」的，未处理的会保留。'
    }).then(function (yes) {
      if (!yes) return;
      WM.fetchJSON(API.tClear, { method: 'POST', body: { mode: 'handled' } })
        .then(function (res) { WM.toast(res.message, res.ok ? 'ok' : 'danger'); page = 1; load(false); });
    });
  });

  $('mc-save').addEventListener('click', function () {
    var body = {
      forward_enabled: $('mc-fwd-enabled').checked,
      forward_group: ($('mc-group').value || '').trim(),
      notify_online: $('mc-notify-online').checked,
      notify_offline: $('mc-notify-offline').checked
    };
    WM.busy($('mc-save'), '保存中');
    WM.fetchJSON(API.settings, { method: 'POST', body: body }).then(function (res) {
      WM.toast(res.message, res.ok ? 'ok' : 'danger');
      if (res.ok) load(false);
    });
  });

  $('mc-save-bridge').addEventListener('click', function () {
    var body = {
      ws_enabled: $('mc-ws-enabled').checked,
      ws_port: ($('mc-ws-port').value || '').trim(),
      ws_host: ($('mc-ws-host').value || '').trim(),
      heartbeat_timeout: ($('mc-hb').value || '').trim(),
      ticket_template: $('mc-tpl').value
    };
    WM.busy($('mc-save-bridge'), '保存中');
    WM.fetchJSON(API.settings, { method: 'POST', body: body }).then(function (res) {
      WM.toast(res.message, res.ok ? 'ok' : 'danger');
      if (res.ok) load(false);
    });
  });

  $('mc-add').addEventListener('click', addServer);
  $('mc-refresh').addEventListener('click', function () { load(true); WM.toast('已刷新'); });

  /* ---------------- 自动刷新（页面隐藏或开着弹窗时暂停） ---------------- */

  function startTimer() {
    stopTimer();
    if ($('mc-auto').checked) {
      timer = setInterval(function () {
        if (document.hidden) return;
        if (document.querySelector('.overlay')) return;   // 正在编辑，别把界面刷掉
        load(false);
      }, 10000);
    }
  }
  function stopTimer() { if (timer) { clearInterval(timer); timer = null; } }

  function onVisibility() {
    if (document.hidden) stopTimer();
    else { load(false); startTimer(); }
  }
  document.addEventListener('visibilitychange', onVisibility);

  $('mc-auto').addEventListener('change', function () {
    if (this.checked) { startTimer(); WM.toast('已开启自动刷新'); }
    else { stopTimer(); WM.toast('已暂停自动刷新'); }
  });

  // 本页会被反复注入（换页/重进）。旧定时器和 document 级监听器不会自己消失，
  // 必须显式清掉，否则来回切几次就会有好几个定时器同时在跑。
  if (window.__mcCleanup) window.__mcCleanup();
  window.__mcCleanup = WM.onPageCleanup(function () {
    stopTimer();
    document.removeEventListener('visibilitychange', onVisibility);
  });

  load(true);
  startTimer();
})();
</script>
'''
