"""
远程命令页
==========

面板上给服务器发命令，看回显 —— EasyBot 的「远程命令」页（配置存在
`dp/robot.json` 的 rconOptions）。

三块：

  1. **控制台**：选服务器（单台或多台）→ 输入命令 → 回显。下发与结果都写进
     `server_console` 表，切走再回来还在。
  2. **命令分组**：给服务器起个组名（「原版服指令」这种），一键把命令发给整组。
     真实数据里就是这么分的四组。
  3. **设置**：权限档、图片模式、回显群。

`permissions` / `custom_role_id` 是从 EasyBot 迁过来的字段，用来控制**群内触发**
远程命令的权限。EasyBot 的配置里没有触发词，我们无从得知它原本怎么触发，所以
面板这边只保留字段、**不接群内触发** —— 页面上把它们标成「未启用」，免得改了
半天没反应。要在群里执行命令，用「自定义命令」页配一条类型 1 的命令即可。

自动刷新只在控制台页可见且没弹窗时跑，并且跟着页面清理走（`WM.onPageCleanup`）——
不清理的话来回切几次就会有好几个定时器同时在拉历史。
"""

from ..kit import JS_KIT, card, head

_JS = r'''
(function () {
  'use strict';
''' + JS_KIT + r'''
  var root = document.getElementById('mc-root');
  if (!root) return;

  var API = {
    opt:    '/api/mc/admin/console/options',
    save:   '/api/mc/admin/console/options/save',
    run:    '/api/mc/admin/console/run',
    hist:   '/api/mc/admin/console',
    clear:  '/api/mc/admin/console/clear',
    players:'/api/mc/admin/bridge/players'
  };

  var S = { data: null, targets: [], lines: [], sending: false };
  var timer = null;
  var cmdHistory = [];
  var histIdx = -1;

  function servers() { return (S.data && S.data.servers) || []; }
  function onlineIds() { return (S.data && S.data.online) || []; }
  function isOnline(id) { return onlineIds().indexOf(String(id)) >= 0; }

  /* ---------------- 服务器选择 ---------------- */

  function paintServers() {
    var box = document.getElementById('mc-con-servers');
    var list = servers();
    if (!list.length) {
      WM.emptyInto(box, '还没有服务器',
        '先去「MC 服务器」页里加一台，再把密钥填进服务器的 config.yml。', 'server');
      return;
    }
    var groups = (S.data.config && S.data.config.keys) || [];
    var chips = groups.map(function (g) {
      var on = g.servers.length && g.servers.every(function (s) { return S.targets.indexOf(s) >= 0; });
      return '<button class="btn btn--sm' + (on ? ' btn--primary' : '') + '" data-group="' +
        K.esc(g.key) + '" type="button">' + K.esc(g.key) +
        ' <span class="hint">' + g.servers.length + ' 台</span></button>';
    }).join(' ');

    box.innerHTML =
      (chips ? '<div class="row gap-1 wrap" style="margin-bottom:8px">' + chips + '</div>' : '') +
      '<div class="row gap-1 wrap">' + list.map(function (s) {
        var on = S.targets.indexOf(String(s.id)) >= 0;
        return '<button class="btn btn--sm' + (on ? ' btn--primary' : '') +
          '" data-srv="' + K.esc(s.id) + '" type="button">' +
          (isOnline(s.id) ? '<i class="dot dot-live"></i>' : '<i class="dot"></i>') +
          K.esc(s.name) + '</button>';
      }).join('') + '</div>' +
      '<p class="hint mt-1" id="mc-con-target">' +
        (S.targets.length
          ? '将下发到：' + S.targets.map(nameOf).map(K.esc).join('、')
          : '点上面的服务器（或分组）选择目标，可以多选') + '</p>';
  }

  function nameOf(id) {
    var hit = String(id);
    servers().forEach(function (s) { if (String(s.id) === String(id)) hit = s.name; });
    return hit;
  }

  root.addEventListener('click', function (e) {
    var srv = e.target.closest('[data-srv]');
    if (srv) {
      var id = srv.dataset.srv;
      var at = S.targets.indexOf(id);
      if (at >= 0) S.targets.splice(at, 1); else S.targets.push(id);
      paintServers();
      load(true);
      return;
    }
    var grp = e.target.closest('[data-group]');
    if (!grp) return;
    var key = grp.dataset.group;
    var hit = null;
    ((S.data.config || {}).keys || []).forEach(function (g) { if (g.key === key) hit = g; });
    if (!hit) return;
    S.targets = hit.servers.slice();
    paintServers();
    load(true);
  });

  /* ---------------- 控制台 ---------------- */

  function load(showLoading) {
    var box = document.getElementById('mc-con-out');
    if (showLoading && !S.lines.length) WM.loadingInto(box, '读取历史…');
    var sid = S.targets.length === 1 ? S.targets[0] : '';
    return K.get(API.hist, { server_id: sid, limit: 300 }).then(function (res) {
      if (!K.page()) return;
      if (!res.ok) { WM.errorInto(box, res.message); return; }
      S.lines = (res.data || {}).lines || [];
      paintOut(!showLoading);
    });
  }

  function paintOut(keepScroll) {
    var box = document.getElementById('mc-con-out');
    if (!S.lines.length) {
      WM.emptyInto(box, '还没有记录',
        '在下面输入一条命令，比如 list —— 结果会出现在这里。', 'terminal');
      return;
    }
    var nearBottom = box.scrollTop + box.clientHeight >= box.scrollHeight - 40;
    box.innerHTML = S.lines.map(function (l) {
      var out = l.kind === 'out';
      return '<div class="mono text-xs" style="padding:2px 0;display:flex;gap:8px">' +
        '<span class="muted shrink-0" style="width:66px">' + K.esc(K.ts(l.time, true).slice(11)) + '</span>' +
        '<span class="shrink-0" style="width:14px;color:' + (out ? 'var(--success)' : 'var(--primary)') + '">' +
          (out ? '&lt;' : '&gt;') + '</span>' +
        '<span class="shrink-0 muted" style="width:52px">' + K.esc(l.operator || '-') + '</span>' +
        '<span style="white-space:pre-wrap;word-break:break-all" class="grow">' +
          K.esc(l.content || '') + '</span></div>';
    }).join('');
    if (!keepScroll || nearBottom) box.scrollTop = box.scrollHeight;
  }

  function send() {
    var input = document.getElementById('mc-con-in');
    var command = (input.value || '').trim();
    if (!command) { input.focus(); return; }
    if (!S.targets.length) { WM.toast('先选一台服务器（或一个分组）', 'danger'); return; }
    if (S.sending) return;
    S.sending = true;

    var body = {
      server_ids: S.targets,
      command: command,
      player: (document.getElementById('mc-con-player').value || '').trim(),
      operator: '面板'
    };
    K.post(API.run, body).then(function (res) {
      var out = document.getElementById('mc-con-out');
      if (!res.ok) {
        var d = res.data || {};
        if ((d.results || []).length) {
          WM.toast(res.message || '下发失败', 'danger');
          load(false);
          return;
        }
        WM.toast(res.message || '下发失败', 'danger');
        return;
      }
      cmdHistory.push(command);
      histIdx = cmdHistory.length;
      input.value = '';
      var d = res.data || {};
      if (d.forward_error) WM.toast(d.forward_error, 'warn');
      load(false);
    }).catch(function (err) {
      WM.toast((err && err.message) || '下发失败', 'danger');
    }).then(function () { S.sending = false; });
  }

  document.getElementById('mc-con-send').addEventListener('click', send);
  var input = document.getElementById('mc-con-in');
  input.addEventListener('keydown', function (e) {
    if (e.key === 'Enter') { send(); return; }
    // 上下键翻历史命令（和终端一样）
    if (e.key === 'ArrowUp' && cmdHistory.length) {
      histIdx = Math.max(0, histIdx - 1);
      input.value = cmdHistory[histIdx] || '';
      e.preventDefault();
    } else if (e.key === 'ArrowDown' && cmdHistory.length) {
      histIdx = Math.min(cmdHistory.length, histIdx + 1);
      input.value = cmdHistory[histIdx] || '';
      e.preventDefault();
    }
  });

  document.getElementById('mc-con-clear').addEventListener('click', function () {
    var label = S.targets.length === 1 ? ('「' + nameOf(S.targets[0]) + '」的') : '全部服务器的';
    K.confirm({
      title: '清空控制台历史',
      body: '会删掉' + label + '命令记录（只看历史，不影响服务器上正在跑的东西）。',
      okText: '清空'
    }).then(function (yes) {
      if (!yes) return;
      K.post(API.clear, { server_id: S.targets.length === 1 ? S.targets[0] : '' })
        .then(function (res) {
          WM.toast(res.message, res.ok ? 'ok' : 'danger');
          if (res.ok) load(true);
        });
    });
  });

  /* ---------------- 在线玩家：点了就填进「变量解析玩家」 ---------------- */

  function loadPlayers() {
    var box = document.getElementById('mc-con-players');
    if (S.targets.length !== 1) {
      box.innerHTML = '<p class="hint">选中**一台**服务器后可以看它的在线玩家</p>';
      return;
    }
    // 先看这台在不在线：不在线后端会回 400，浏览器控制台就记一条红色报错
    // （这函数在换页时会跑，看着就像页面坏了）。这里拦下来给一句人话，请求都不用发。
    if (!isOnline(S.targets[0])) {
      box.innerHTML = '<p class="hint">这台服务器不在线，连上之后这里会显示它的在线玩家</p>';
      return;
    }
    WM.loadingInto(box, '查询中…');
    K.get(API.players, { server_id: S.targets[0] }).then(function (res) {
      if (!K.page()) return;
      if (!res.ok) {
        box.innerHTML = '<p class="hint">' + K.esc(res.message) + '</p>';
        return;
      }
      var list = (res.data || {}).players || [];
      if (!list.length) { box.innerHTML = '<p class="hint">这台服务器上没人</p>'; return; }
      box.innerHTML = list.map(function (p) {
        var name = p.player_name || p.name || '';
        return '<button class="btn btn--sm" data-player="' + K.esc(name) + '" type="button">' +
          K.esc(name) + '</button>';
      }).join(' ');
    });
  }

  root.addEventListener('click', function (e) {
    var btn = e.target.closest('[data-player]');
    if (!btn) return;
    document.getElementById('mc-con-player').value = btn.dataset.player;
    WM.toast('命令里的 %变量% 将按「' + btn.dataset.player + '」解析', 'info');
  });

  /* ---------------- 设置与分组 ---------------- */

  function paintSettings() {
    var c = (S.data && S.data.config) || {};
    var perms = (S.data && S.data.perm_labels) || {};
    var roles = (S.data && S.data.roles) || [];
    var groups = (S.data && S.data.groups) || [];   // QQ 群（回显目标）

    var perm = String(c.permissions == null ? 1 : c.permissions);
    document.getElementById('mc-con-set').innerHTML =
      '<div class="row between items-center" style="margin-bottom:12px">' +
        '<div style="min-width:0"><div class="text-sm">结果渲染成图片</div>' +
        '<p class="hint">渲染器就绪后生效；没有渲染器时自动退回文本</p></div>' +
        '<span class="switch shrink-0"><input type="checkbox" id="mc-con-img"' +
          (c.image_mode ? ' checked' : '') + '><i></i></span></div>' +
      '<div style="margin-bottom:12px"><label class="text-sm">回显到 QQ 群</label>' +
        '<select class="input mt-1" id="mc-con-fwd">' +
          '<option value="0">（不回显）</option>' +
          groups.map(function (g) {
            return '<option value="' + K.esc(g.group_id) + '"' +
              (String(g.group_id) === String(c.forward_group || 0) ? ' selected' : '') + '>' +
              K.esc(g.name || g.group_id) + '（' + K.esc(g.group_id) + '）</option>';
          }).join('') +
        '</select><p class="hint mt-1">下发时把「命令 + 结果」发一份到这个群，留个记录</p></div>' +
      '<label class="text-sm">群内触发权限（未启用）</label>' +
      '<div class="row gap-2 mt-1">' +
        '<select class="input" id="mc-con-perm" disabled>' +
          Object.keys(perms).map(function (k) {
            return '<option value="' + k + '"' + (k === perm ? ' selected' : '') + '>' +
              K.esc(perms[k]) + '</option>';
          }).join('') +
        '</select>' +
        '<select class="input" id="mc-con-role" disabled>' +
          '<option value="">（不指定角色）</option>' +
          roles.map(function (r) {
            return '<option value="' + K.esc(r.id) + '"' +
              (String(r.id) === String(c.custom_role_id || '') ? ' selected' : '') + '>' +
              K.esc(r.name) + '</option>';
          }).join('') +
        '</select>' +
      '</div>' +
      '<p class="hint mt-1">这两项迁移自 EasyBot，用于「在群里直接执行命令」。' +
        'EasyBot 的配置里没有触发词，面板无从得知它原本怎么触发，所以**没有接群内触发**，' +
        '改这两项现在不会有任何效果。要在群里执行命令，用「自定义命令」页的类型 1。</p>' +
      '<button class="btn btn--sm btn--primary mt-2" id="mc-con-save" type="button">保存设置</button>';

    document.getElementById('mc-con-save').addEventListener('click', function () {
      var btn = this;
      K.run(btn, function () {
        return K.post(API.save, {
          image_mode: document.getElementById('mc-con-img').checked,
          forward_group: Number(document.getElementById('mc-con-fwd').value || 0)
        }).then(function (res) {
          WM.toast(res.message, res.ok ? 'ok' : 'danger');
          if (res.ok) load(true);
        });
      });
    });

    paintGroups();
  }

  function paintGroups() {
    var box = document.getElementById('mc-con-groups');
    var keys = ((S.data.config || {}).keys) || [];
    var ungrouped = (S.data.ungrouped || []).map(nameOf);
    var stale = (S.data.stale || []).length;
    if (!keys.length) {
      box.innerHTML = '<p class="hint">还没有分组。分组就是「一组服务器的名字」，' +
        '发命令时可以整组一起发。</p>';
      return;
    }
    box.innerHTML = keys.map(function (g, i) {
      return '<div class="list-item" style="padding:8px 0">' +
        '<div class="grow" style="min-width:0">' +
          '<div class="text-sm"><b>' + K.esc(g.key) + '</b> ' + K.badge(g.servers.length + ' 台', '') + '</div>' +
          '<div class="hint">' + (g.servers.map(nameOf).map(K.esc).join('、') || '（没有服务器）') + '</div>' +
        '</div>' +
        '<button class="btn btn--sm" data-grp-edit="' + i + '" type="button">编辑</button>' +
        '<button class="btn btn--sm btn--danger-ghost" data-grp-del="' + i + '" type="button">删除</button>' +
      '</div>';
    }).join('') +
    (ungrouped.length
      ? '<p class="hint mt-1">没分组的服务器：' + ungrouped.map(K.esc).join('、') + '</p>' : '') +
    (stale ? '<p class="hint mt-1">有 ' + stale + ' 个分组里的服务器已经删掉了，编辑一下可以清理</p>' : '');
  }

  function groupModal(idx) {
    var keys = ((S.data.config || {}).keys) || [];
    var g = idx == null ? { key: '', servers: [] } : keys[idx];
    var chosen = {}; (g.servers || []).forEach(function (s) { chosen[s] = 1; });
    var boxes = servers().map(function (s) {
      return '<label class="row gap-2 items-center text-sm" style="cursor:pointer">' +
        '<span class="switch switch--sm"><input type="checkbox" data-srv="' + K.esc(s.id) + '"' +
          (chosen[s.id] ? ' checked' : '') + '><i></i></span>' +
        '<span>' + K.esc(s.name) + '</span></label>';
    }).join('') || '<span class="hint">面板里还没有服务器</span>';

    K.formModal({
      title: idx == null ? '新建命令分组' : ('编辑分组 · ' + g.key),
      icon: 'folder',
      intro: '分组是「一组服务器的名字」。发命令时点分组名，就会下发到组里所有服务器。',
      fields: [
        { k: 'key', label: '分组名', value: g.key || '', placeholder: '例如：大厅指令' },
        { k: 'servers', label: '组里的服务器', type: 'static',
          value: '<div class="row gap-3 wrap">' + boxes + '</div>' }
      ],
      onSubmit: function (v, ctx2) {
        var picked = Array.prototype.map.call(
          ctx2.el.querySelectorAll('[data-srv]:checked'), function (el) { return el.dataset.srv; });
        var name = (v.key || '').trim();
        if (!name) { WM.toast('分组名不能为空', 'danger'); return false; }
        if (!picked.length) { WM.toast('至少要选一台服务器', 'danger'); return false; }
        var next = keys.slice();
        var item = { key: name, servers: picked };
        if (idx == null) next.push(item); else next[idx] = item;
        return K.post(API.save, { keys: next }).then(function (res) {
          WM.toast(res.message, res.ok ? 'ok' : 'danger');
          if (res.ok) load(true);
          return res.ok;
        });
      }
    });
  }

  document.getElementById('mc-con-grp-new').addEventListener('click', function () { groupModal(null); });

  root.addEventListener('click', function (e) {
    var ed = e.target.closest('[data-grp-edit]');
    if (ed) { groupModal(Number(ed.dataset.grpEdit)); return; }
    var del = e.target.closest('[data-grp-del]');
    if (!del) return;
    var idx = Number(del.dataset.grpDel);
    var keys = ((S.data.config || {}).keys) || [];
    var g = keys[idx] || {};
    K.confirm({
      title: '删除分组',
      body: '「' + K.esc(g.key || '') + '」会被删掉，服务器本身不受影响。',
      okText: '删除'
    }).then(function (yes) {
      if (!yes) return;
      var next = keys.slice();
      next.splice(idx, 1);
      K.post(API.save, { keys: next }).then(function (res) {
        WM.toast(res.message, res.ok ? 'ok' : 'danger');
        if (res.ok) load(true);
      });
    });
  });

  /* ---------------- 刷新与清理 ---------------- */

  function startTimer() {
    stopTimer();
    if (document.getElementById('mc-con-auto').checked) {
      timer = setInterval(function () {
        if (document.hidden) return;
        if (document.querySelector('.overlay')) return;   // 弹窗开着别动 DOM
        load(false);
      }, 5000);
    }
  }
  function stopTimer() { if (timer) { clearInterval(timer); timer = null; } }

  document.getElementById('mc-con-auto').addEventListener('change', startTimer);
  document.getElementById('mc-con-reload').addEventListener('click', function () { load(true); });

  function onVisibility() {
    if (document.hidden) stopTimer();
    else { load(false); startTimer(); }
  }
  document.addEventListener('visibilitychange', onVisibility);

  K.get(API.opt).then(function (res) {
    if (!K.page()) return;
    if (!res.ok) { WM.errorInto(document.getElementById('mc-con-out'), res.message); return; }
    S.data = res.data || {};
    var first = servers().filter(function (s) { return isOnline(s.id); })[0] || servers()[0];
    if (first) S.targets = [String(first.id)];
    paintServers();
    paintSettings();
    load(true);
    loadPlayers();
  });

  // 本页会被反复注入（换页/重进）。旧定时器和 document 级监听器不会自己消失，
  // 必须显式清掉，否则来回切几次就会有好几个定时器同时在拉历史。
  if (window.__mcConCleanup) window.__mcConCleanup();
  window.__mcConCleanup = WM.onPageCleanup(function () {
    stopTimer();
    document.removeEventListener('visibilitychange', onVisibility);
  });
})();
'''


def get_html() -> str:
    body = head(
        "远程命令", "给服务器下发命令并看回显，记录留在面板里",
        actions='<label class="row gap-2 text-sm muted" style="cursor:pointer">'
                '<span class="switch switch--sm"><input type="checkbox" id="mc-con-auto" checked><i></i></span>'
                '自动刷新</label>'
                '<button class="btn btn--sm" id="mc-con-reload" type="button">'
                '<svg class="ic ic-13"><use href="/static/icons.svg#i-refresh"></use></svg>刷新</button>'
    )
    body += card(
        "目标服务器", "可以选多台；点分组名则整组一起发",
        icon="server",
        body='<div id="mc-con-servers">加载中…</div>',
    )
    body += '<div class="grid" style="grid-template-columns:minmax(0,2fr) minmax(280px,1fr);gap:16px;margin-top:16px">'
    body += '<div>' + card(
        "控制台", "回车发送；↑ ↓ 翻用过的命令",
        icon="terminal",
        actions='<button class="btn btn--sm btn--danger-ghost" id="mc-con-clear" type="button">'
                '<svg class="ic ic-13"><use href="/static/icons.svg#i-trash-o"></use></svg>清空</button>',
        body='<div id="mc-con-out" class="mono text-xs" style="height:340px;overflow:auto;'
             'background:var(--surface-2);border-radius:8px;padding:10px"></div>'
             '<div class="row gap-2" style="margin-top:10px">'
             '<input class="input mono grow" id="mc-con-in" placeholder="输入命令，例如：list">'
             '<input class="input" id="mc-con-player" placeholder="变量用谁解析（选填）" style="width:180px">'
             '<button class="btn btn--primary" id="mc-con-send" type="button">发送</button>'
             '</div>',
    ) + '</div>'
    body += '<div>' + card(
        "在线玩家", "选中一台服务器后显示；点名字 = 命令里的 %变量% 按他解析",
        icon="users", tight=True,
        body='<div id="mc-con-players" class="card-body">—</div>',
    ) + '</div>'
    body += '</div>'
    body += '<div class="grid cols-2" style="gap:16px;margin-top:16px">'
    body += card(
        "命令分组", "把服务器分成一组一组，发命令时整组下发",
        icon="folder",
        actions='<button class="btn btn--sm" id="mc-con-grp-new" type="button">'
                '<svg class="ic ic-13"><use href="/static/icons.svg#i-plus"></use></svg>新建分组</button>',
        body='<div id="mc-con-groups" class="card-body tight">加载中…</div>',
    )
    body += card("设置", "回显与图片模式", icon="sliders",
                 body='<div id="mc-con-set">加载中…</div>')
    body += '</div>'
    return '<div id="mc-root">%s</div>\n<script>%s</script>' % (body, _JS)
