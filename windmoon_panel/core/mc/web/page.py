"""「MC 服务器」管理页 —— 服务器清单、密钥、在线状态、转发设置与桥接参数。

玩家反馈（原「玩家工单」）在 2.5.0 拆去了「扩展管理 → 玩家反馈」，这一页只留
和服务器本身有关的东西。数据接口没变（`/api/mc/admin/ticket/*` 还在），只是
页面上不再有那一块。
"""

from .kit import JS_KIT, card


# 「从 EasyBot 导入数据」卡的 JS。原先是一个自带一份 JS_KIT 的独立 <script> IIFE；
# 现在并入页面主脚本（见 get_html 尾部），作为内层 IIFE 共用同一份 K —— 主脚本的
# 自动刷新（K.autoTimer）本来就需要 K。它用到的变量（API / load / chip …）都在
# 自己的函数作用域里，和外层主脚本的同名变量互不影响。
_MIGRATE_JS = r'''
(function () {
  var root = document.getElementById('mc-mig-body');
  if (!root) return;

  var API = {
    about:  '/api/mc/admin/about',
    upload: '/api/mc/admin/migrate/upload?dry_run=1',
    run:    '/api/mc/admin/migrate/import'
  };

  root.innerHTML =
    '<div class="mig-head">' +
      '<div id="mc-mig-status" class="grow" style="min-width:0"></div>' +
      '<button class="btn btn--primary shrink-0" id="mc-mig-pick" type="button">' +
        '<svg class="ic ic-13"><use href="/static/icons.svg#i-upload"></use></svg>上传数据库' +
      '</button>' +
      '<input id="mc-mig-file" type="file" accept=".db,.sqlite,.db3,.zip" hidden>' +
    '</div>' +
    '<div id="mc-mig-result" style="margin-top:14px"></div>';

  var pick = document.getElementById('mc-mig-pick');
  var fileInput = document.getElementById('mc-mig-file');

  function paintStatus(st) {
    var box = document.getElementById('mc-mig-status');
    if (!box) return;
    if (st && st.migrated) {
      box.innerHTML = '<span class="badge badge--ok">已导入过</span>' +
        '<span class="hint" style="margin-left:8px">' + K.esc(K.ts(st.migrated_at)) +
        (st.source ? ' · ' + K.esc(st.source) : '') + '</span>';
    } else {
      box.innerHTML = '<span class="badge">未导入</span>';
    }
  }

  function chip(label, v) {
    return '<div class="mig-chip"><div class="text-xs muted">' + K.esc(label) + '</div>' +
      '<div class="bold" style="font-size:17px">' + (v == null ? '–' : K.esc(String(v))) + '</div></div>';
  }

  function paintResult(rep, message) {
    var box = document.getElementById('mc-mig-result');
    if (!box) return;
    var warn = (rep.warnings || []).length
      ? '<h4 class="text-sm" style="margin:14px 0 6px">需要留意</h4>' +
        rep.warnings.map(function (w) {
          return '<div class="hint" style="padding:2px 0">· ' + K.esc(w) + '</div>';
        }).join('')
      : '';
    box.innerHTML =
      '<div class="card" style="box-shadow:none"><div class="card-body">' +
        '<div class="row gap-2 items-center" style="margin-bottom:12px">' +
          '<span class="badge badge--ok">导入完成</span>' +
          '<span class="text-sm">' + K.esc(message || '') + '</span></div>' +
        '<div class="mig-chips">' +
          chip('新建服务器', (rep.servers || {}).created) +
          chip('社交账号', rep.social_accounts) +
          chip('玩家', rep.players) +
          chip('群组', rep.groups) +
          (rep.records ? chip('历史记录', rep.records) : '') +
        '</div>' +
        (rep.backup ? '<p class="hint" style="margin-top:12px">导入前已备份到 ' +
          K.esc(rep.backup) + '</p>' : '') +
        warn +
      '</div></div>';
  }

  function preview(plan, file) {
    var c = plan.counts || {};
    var records = c.PlayerRecords || 0;
    var bodyEl = document.createElement('div');
    bodyEl.innerHTML =
      '<div class="row gap-2 items-center" style="margin-bottom:14px">' +
        '<span class="badge badge--ok">已识别数据库</span>' +
        '<span class="text-sm truncate" title="' + K.esc(plan.name || file.name) + '">' +
          K.esc(plan.name || file.name) + '</span></div>' +
      '<div class="mig-chips">' +
        chip('服务器', c.ServerInfo) + chip('社交账号', c.SocialAccount) +
        chip('玩家', c.Player) + chip('群组', c.Group) + chip('历史记录', records) +
      '</div>' +
      (plan.has_dp ? '' : '<p class="hint" style="margin-top:12px">' +
        '只上传了数据库，没有 dp/ 配置；绑定设置、自定义命令等配置不会导入。</p>') +
      (records ? '<label class="row gap-2 items-center text-sm" style="margin-top:14px;cursor:pointer">' +
        '<span class="switch switch--sm"><input type="checkbox" id="mc-mig-records"><i></i></span>' +
        '<span>连历史记录一起导（' + records + ' 条，会慢）</span></label>' : '');

    var foot = document.createElement('div');
    foot.className = 'flex gap-2';
    var cancel = WM.el('button', 'btn', '取消'); cancel.type = 'button';
    foot.appendChild(cancel);
    var ok = WM.el('button', 'btn btn--primary', '开始导入'); ok.type = 'button';
    foot.appendChild(ok);

    var m = WM.modal({ title: '导入 EasyBot 数据', icon: 'database', size: 'lg',
                       body: bodyEl, footer: foot });
    cancel.addEventListener('click', m.close);
    ok.addEventListener('click', function () {
      var rec = bodyEl.querySelector('#mc-mig-records');
      var withRecords = !!(rec && rec.checked);
      var restore = WM.busy(ok, '导入中…');
      WM.fetchJSON(API.run, { method: 'POST',
        body: { token: plan.token, include_records: withRecords } }).then(function (res) {
        restore();
        if (!res.ok) { WM.toast(res.message || '导入失败', 'danger'); return; }
        m.close();
        paintResult(res.data.report || {}, res.message);
        paintStatus({ migrated: true, migrated_at: Math.floor(Date.now() / 1000),
                      source: plan.name || file.name });
        WM.toast(res.message || '导入完成', 'ok');
      });
    });
  }

  function upload(file) {
    var fd = new FormData();
    fd.append('file', file);
    var restore = WM.busy(pick, '上传中…');
    WM.fetchJSON(API.upload, { method: 'POST', form: fd }).then(function (res) {
      restore();
      if (!res.ok) { WM.toast(res.message || '上传失败', 'danger'); return; }
      preview(res.data || {}, file);
    });
  }

  pick.addEventListener('click', function () { fileInput.click(); });
  fileInput.addEventListener('change', function () {
    var file = this.files[0];
    this.value = '';
    if (file) upload(file);
  });

  K.get(API.about).then(function (res) {
    var box = document.getElementById('mc-mig-status');
    if (!box) return;
    if (!res.ok) { WM.errorInto(box, res.message); return; }
    paintStatus((res.data || {}).migration || {});
  });
})();
'''


def get_html():
    # 用 r''' 原样字符串：JS 字符串里的 \n 不能被 Python 先吃掉
    body = r'''
<style>
/* EasyBot 导入卡：状态 + 上传按钮一行；预览/结果是统一的统计小卡 */
.mig-head { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.mig-chips { display: grid; grid-template-columns: repeat(auto-fill, minmax(120px, 1fr)); gap: 8px; }
.mig-chip {
  background: var(--surface-2); border: 1px solid var(--border);
  border-radius: 8px; padding: 10px 14px;
}
</style>
<div id="mc-root">
<div class="page-head">
  <div>
    <h1>MC 服务器</h1>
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

<!-- 转发设置。它是本页第一张「兄弟不是 .card」的卡：#mc-servers 是个普通 div
     （卡片由 JS 画进它里面的网格），CSS 的 .card + .card 够不着这里，16px 上间距
     得自己带。2.5.0 把夹在中间的工单卡搬走时漏了这一条，两张卡就贴一起了。 -->
<div class="card" style="margin-top:16px">
  <div class="card-head">
    <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-sliders"></use></svg>
    <div><h3>转发设置</h3></div>
    <span class="badge" id="mc-qq-badge" style="margin-left:auto">–</span>
  </div>
  <div class="card-body">
    <div class="grid cols-2" style="gap:16px 24px">
      <div class="row between items-center">
        <div>
          <div class="text-sm">转发到 QQ 群</div>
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

<!-- 桥接参数。上一张就是 .card（转发设置），16px 由 CSS 的 .card + .card 给；
     行内那句 margin-top:16px 一直和它重复，顺手去掉，免得两个来源各写一份。 -->
<div class="card">
  <div class="card-head">
    <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-sliders"></use></svg>
    <div><h3>桥接参数</h3></div>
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
      <label class="text-sm" for="mc-tpl">反馈文本模板</label>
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

<!-- 从 EasyBot 导入数据。上一张就是 .card，16px 间距由 CSS 的 .card + .card 给。 -->
'''

    body += card(
        "从 EasyBot 导入数据",
        icon="download", body_id="mc-mig-body",
    )

    body += r'''
</div>

<script>
(function () {
  'use strict';
''' + JS_KIT + r'''
  var $ = function (id) { return document.getElementById(id); };

  var API = {
    state:    '/api/mc/admin/state',
    sAdd:     '/api/mc/admin/server/add',
    sUpdate:  '/api/mc/admin/server/update',
    sDelete:  '/api/mc/admin/server/delete',
    settings: '/api/mc/admin/settings'
  };

  var S = { servers: [], settings: {}, qqConnected: false };
  var auto = null;   // 自动刷新定时器（K.autoTimer），load() 里页面没了时停掉它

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

  /* 内存：后端给 MB，界面上大了就换 GB */
  function memText(m) {
    if (!m || !m.memory_used) return '–';
    function f(mb) {
      return mb >= 1024 ? (mb / 1024).toFixed(1) + ' GB' : Math.round(mb) + ' MB';
    }
    return f(m.memory_used) + (m.max_memory ? ' / ' + f(m.max_memory) : '');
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
            '<div class="grid cols-3" style="gap:12px">' +
              '<div><div class="text-xs muted">在线</div><div class="bold">' +
                (st.online == null ? '–' : WM.esc(String(st.online))) +
                '<span class="subtle text-xs">' + (st.max ? ' / ' + WM.esc(String(st.max)) : '') + '</span></div></div>' +
              '<div><div class="text-xs muted">TPS</div><div class="bold">' + WM.esc(tpsText(st.tps)) + '</div></div>' +
              '<div><div class="text-xs muted">内存</div><div class="bold">' + WM.esc(memText(s.memory)) + '</div></div>' +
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
    if (!$('mc-servers')) { if (auto) auto.stop(); return; }
    WM.fetchJSON(API.state).then(function (res) {
      // 请求发出后页面可能已经被换掉了，回调里再确认一次
      if (!$('mc-servers')) { if (auto) auto.stop(); return; }
      if (!res.ok) { WM.toast(res.message || '读取失败', 'danger'); return; }
      S.servers = res.data.servers || [];
      S.settings = res.data.settings || {};
      S.qqConnected = !!res.data.qq_connected;
      paintServers();
      paintSettings();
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
    // 主机名（MC 服不在同一台机器时用户自己换成面板 IP），端口取模块设置里的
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
        body: '将删除「' + s.name + '」及其密钥。已经收到的反馈会保留。'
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

  // 定时器与 visibilitychange 监听的换页清理由 K.autoTimer 自己登记，
  // 不再需要 window.__mcCleanup 这个和反馈页共用的全局键。
  auto = K.autoTimer(10000, function () { load(false); },
    function () {
      var el = document.getElementById('mc-auto');
      return !!el && el.checked;
    });

  $('mc-auto').addEventListener('change', function () {
    if (this.checked) { auto.start(); WM.toast('已开启自动刷新'); }
    else { auto.stop(); WM.toast('已暂停自动刷新'); }
  });

  load(true);
  auto.start();

''' + _MIGRATE_JS + r'''
})();
</script>
'''
    return body
