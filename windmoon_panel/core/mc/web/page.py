"""「MC 服务器」管理页 —— 服务器清单、密钥、在线状态。

玩家反馈（原「玩家工单」）在 2.5.0 拆去了「扩展管理 → 玩家反馈」，这一页只留
和服务器本身有关的东西。数据接口没变（`/api/mc/admin/ticket/*` 还在），只是
页面上不再有那一块。

**桥接参数**也在 3.11.5 搬去了「玩家反馈」页（放在反馈列表上面）—— 双向桥是
收工单那条链路的入口，跟着工单放更顺路。

**转发设置**和**从 EasyBot 导入数据**在 3.12.10 搬去了「系统设置」页（图片
渲染卡下面）—— 它们是面板级配置，跟服务器清单摆一起反而不好找。数据接口没变
（`/api/mc/admin/settings`、`/api/mc/admin/about`）。
"""

from .kit import JS_KIT


def get_html():
    # 用 r''' 原样字符串：JS 字符串里的 \n 不能被 Python 先吃掉
    body = r'''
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

<!-- 「转发设置」和「从 EasyBot 导入数据」两张卡 3.12.10 搬去了
     「系统设置」页（图片渲染卡下面）—— 它们是面板级配置，跟服务器清单
     摆一起反而不好找。数据接口没变（/api/mc/admin/settings、/api/mc/admin/about）。 -->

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
    sDelete:  '/api/mc/admin/server/delete'
  };

  var S = { servers: [], settings: {} };
  var auto = null;   // SSE 订阅句柄（WM.stream），换页时由 onPageCleanup 自动关闭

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

  /* 已连接时长：本次桥连接持续了多久。
     离线 / 从来没连上过时后端给 null —— 显示「–」。
     用 WM.fmtDur 跟「最后上报」同一套时长格式（3天8小时 这种）。 */
  function connText(s) {
    if (!s.online || s.connected_ago == null) return '–';
    return WM.fmtDur(s.connected_ago);
  }

  function tpsText(v) {
    if (v == null || v < 0) return '–';
    return String(v);
  }

  /* 历史最高在线：这台服有史以来同一时刻最多的在线人数（含出现的时刻）。
     原来在「玩家会话」页的区间洞察里（多台服相加），现在每台服各显各的。
     统计库里还没有这台服的采样行时 value 是 0 —— 不显示这一行。 */
  function peakText(s) {
    var p = s.peak || {};
    if (!p.value) return '';
    return '<p class="hint mt-1">历史最高在线 <b>' + WM.esc(String(p.value)) +
      '</b> 人（' + WM.esc(WM.fmtTime(p.ts)) + '）</p>';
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
            // 历史最高在线单独一行 —— 跟「已连接」一样塞不进三列网格（内存
            // 文本太长会挤），一行一条反而读得清。
            peakText(s) +
            // 已连接时长单独一行 —— 三列网格塞不下第四格（内存文本太长会挤），
            // 而且它是连接状态信息，跟下面的版本 / MOTD 一样属于「一行一条」。
            '<p class="hint mt-1">已连接 ' + WM.esc(connText(s)) + '</p>' +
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

  /* ---------------- 拉取 ---------------- */

  function load() {
    if (!$('mc-servers')) { return; }   // SSE 由 onPageCleanup 统一关闭
    WM.fetchJSON(API.state).then(function (res) {
      // 请求发出后页面可能已经被换掉了，回调里再确认一次
      if (!$('mc-servers')) { return; }   // SSE 由 onPageCleanup 统一关闭
      if (!res.ok) { WM.toast(res.message || '读取失败', 'danger'); return; }
      S.servers = res.data.servers || [];
      /* settings 只留桥端口（密钥弹窗里拼 ws 地址要用），转发设置那张卡
         3.12.10 搬去了「系统设置」页。 */
      S.settings = res.data.settings || {};
      paintServers();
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
        load();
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
          .then(function (res) { WM.toast(res.message, res.ok ? 'ok' : 'danger'); if (res.ok) { m.close(); load(); } });
      };
      m.el.querySelector('[data-x="cancel"]').addEventListener('click', m.close);
      m.el.querySelector('[data-x="ok"]').addEventListener('click', doIt);
      input.addEventListener('keydown', function (e) { if (e.key === 'Enter') doIt(); });
      return;
    }

    if (act === 'toggle') {
      WM.fetchJSON(API.sUpdate, { method: 'POST', body: { id: id, action: 'toggle' } })
        .then(function (res) { WM.toast(res.message, res.ok ? 'ok' : 'danger'); load(); });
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
            load();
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
          .then(function (res) { WM.toast(res.message, res.ok ? 'ok' : 'danger'); load(); });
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

  $('mc-add').addEventListener('click', addServer);
  $('mc-refresh').addEventListener('click', function () { load(); WM.toast('已刷新'); });

  /* ---------------- 实时更新（SSE，3.13.8 起替代 10 秒轮询） ----------------

     原来每 10 秒拉一次 /api/mc/admin/state；现在订阅 mc-state 主题 ——
     桥上线 / 掉线 / 状态帧（30 秒一帧）/ 玩家进出都会即时推送一条信号，
     页面收到才拉接口。还有一个 15 秒的兜底信号（后台定时发，信号丢了也不
     会永远不刷）。「自动刷新」开关保留：关掉就是只手动刷新。 */

  auto = WM.stream('mc-state', {
    onEvent: function () {
      var el = document.getElementById('mc-auto');
      if (el && !el.checked) return;       // 自动刷新关着就只收不刷
      if (document.querySelector('.overlay')) return;   // 弹窗编辑中，别刷
      load();
    }
  });

  $('mc-auto').addEventListener('change', function () {
    WM.toast(this.checked ? '已开启自动刷新' : '已暂停自动刷新');
  });

  load();

})();
</script>
'''
    return body
