"""
自定义命令页
============

在群里发一个关键词，面板去服务器上干活，把结果发回群（EasyBot 的 `dp/command.json`）。

页面上三块：

  1. **命令列表**：每条命令一行 —— 关键词、类型、权限、目标服务器，配上编辑/复制/删除。
     复制是常用的：「总人数」在四台服务器上各有一条，配好一条再复制改服务器最快。
  2. **关键词匹配测试**：给一段群消息，看会命中哪些命令、以什么权限、发给哪几台服。
     **不会真的执行** —— 真跑一次就是真在服务器上执行命令，测试不该有那个副作用。
  3. **命令身份（自定义角色）**：权限档里的「自定义角色」用到的名单。放在这一页里
     而不单开侧边栏项，是因为它只在这个场景下有用（改命令权限时顺手就能建）。

命令的字段名照 EasyBot 原样（CommandName / Type / Scopes / RunOptions…），
迁移过来的数据能直接编辑保存回去。
"""

from ..kit import JS_KIT, card, head

_JS = r'''
(function () {
  'use strict';
''' + JS_KIT + r'''
  var root = document.getElementById('mc-root');
  if (!root) return;

  var API = {
    list:      '/api/mc/admin/commands',
    save:      '/api/mc/admin/commands/save',
    del:       '/api/mc/admin/commands/delete',
    dup:       '/api/mc/admin/commands/duplicate',
    test:      '/api/mc/admin/commands/test',
    roleSave:  '/api/mc/admin/roles/save',
    roleDel:   '/api/mc/admin/roles/delete'
  };

  var S = { data: null, items: [] };

  function servers() { return (S.data && S.data.servers) || []; }
  function roles() { return (S.data && S.data.roles) || []; }
  function serverName(id) {
    var hit = null;
    servers().forEach(function (s) { if (String(s.id) === String(id)) hit = s.name; });
    return hit || id;
  }
  function roleName(id) {
    var hit = null;
    roles().forEach(function (r) { if (String(r.id) === String(id)) hit = r.name; });
    return hit;
  }

  /* 一次请求同时拿到命令与角色（同一个接口），所以刷新就是重画两处 */
  function load() {
    return K.get(API.list).then(function (res) {
      if (!res.ok) { WM.errorInto(document.getElementById('mc-cmd-list'), res.message); return; }
      S.data = res.data || {};
      S.items = S.data.items || [];
      paint();
      paintRoles();
    });
  }

  function paint() {
    var box = document.getElementById('mc-cmd-list');
    var hint = document.getElementById('mc-cmd-hint');
    if (hint) {
      hint.textContent = '共 ' + S.items.length + ' 条命令 · 一次群消息最多触发 ' +
        (S.data.command_limit || 5) + ' 条';
    }
    if (!S.items.length) {
      WM.emptyInto(box, '还没有自定义命令',
        '点右上角「新建命令」加一条：给个关键词，选好服务器，群里发关键词就会执行。', 'magic');
      return;
    }
    box.innerHTML = S.items.map(function (c) {
      var type = String(c.Type || 0);
      var perm = String(c.Permissions || 0);
      var kw = (c.Scopes || []).map(function (sc) {
        var n = (sc.Servers || []).length;
        return '<span class="chip">' + K.esc(sc.KeyWord) +
          (sc.EnableRegex ? ' <span class="badge">正则</span>' : '') +
          '<span class="hint" style="margin-left:6px">' +
            (type === '0' ? '发群' : n + ' 台服') + '</span></span>';
      }).join(' ');

      var serversOf = {};
      (c.Scopes || []).forEach(function (sc) {
        (sc.Servers || []).forEach(function (s) { serversOf[s] = 1; });
      });
      var srv = Object.keys(serversOf).map(function (s) {
        return K.esc(serverName(s));
      }).join('、') || (type === '0' ? '（不需要服务器）' : '没有选服务器');

      return '<div class="list-item" style="padding:10px 0">' +
        '<div class="grow" style="min-width:0">' +
          '<div class="row gap-2 items-center wrap">' +
            '<b>' + K.esc(c.CommandName || '(未命名)') + '</b>' +
            K.badge((S.data.type_labels || {})[type] || '未知', '') +
            K.badge((S.data.perm_labels || {})[perm] || '未知', '') +
            (c.ImageMode ? K.badge('图片', 'ok') : '') +
            (c.CustomBindRequired ? K.badge('需绑定', '') : '') +
          '</div>' +
          '<div class="row gap-1 wrap" style="margin-top:6px">' + (kw || '<span class="hint">没有关键词</span>') + '</div>' +
          '<div class="hint" style="margin-top:4px">' + srv + '</div>' +
        '</div>' +
        '<div class="row gap-1">' +
          '<button class="btn btn--sm" data-edit="' + K.esc(c.id) + '" type="button">编辑</button>' +
          '<button class="btn btn--sm" data-dup="' + K.esc(c.id) + '" type="button">复制</button>' +
          '<button class="btn btn--sm btn--danger-ghost" data-del="' + K.esc(c.id) + '" type="button">删除</button>' +
        '</div>' +
      '</div>';
    }).join('');
  }

  root.addEventListener('click', function (e) {
    var btn = e.target.closest('[data-edit],[data-dup],[data-del]');
    if (!btn) return;
    var id = btn.dataset.edit || btn.dataset.dup || btn.dataset.del;
    if (btn.dataset.edit) { edit(item(id)); return; }
    if (btn.dataset.dup) {
      K.run(btn, function () {
        return K.post(API.dup, { id: id }).then(function (res) {
          WM.toast(res.message, res.ok ? 'ok' : 'danger');
          if (res.ok) load();
        });
      });
      return;
    }
    var row = item(id) || {};
    K.confirm({
      title: '删除命令',
      body: '「' + K.esc(row.CommandName || id) + '」会被删掉，群里发它的关键词不再有反应。',
      okText: '删除'
    }).then(function (yes) {
      if (!yes) return;
      K.post(API.del, { id: id }).then(function (res) {
        WM.toast(res.message, res.ok ? 'ok' : 'danger');
        if (res.ok) load();
      });
    });
  });

  function item(id) {
    var hit = null;
    S.items.forEach(function (c) { if (String(c.id) === String(id)) hit = c; });
    return hit;
  }

  /* ---------------- 编辑器 ---------------- */

  var T = { 0: '回复文本', 1: '执行命令', 2: '解析 PAPI 变量' };

  function scopeRow(sc, idx) {
    var id = 'mc-sc-' + idx;
    var chosen = {}; (sc.Servers || []).forEach(function (s) { chosen[s] = 1; });
    var boxes = servers().map(function (s) {
      return '<label class="row gap-1 items-center text-sm" style="cursor:pointer">' +
        '<span class="switch switch--sm"><input type="checkbox" data-srv="' + K.esc(s.id) + '"' +
          (chosen[s.id] ? ' checked' : '') + '><i></i></span>' +
        '<span>' + K.esc(s.name) + '</span></label>';
    }).join('') || '<span class="hint">面板里还没有服务器</span>';
    return '<div class="card" style="box-shadow:none;margin-bottom:10px" data-scope="' + idx + '">' +
      '<div class="card-body">' +
        '<div class="row gap-2 items-center">' +
          '<input class="input grow" data-k="kw" value="' + K.esc(sc.KeyWord || '') + '" ' +
            'placeholder="关键词，例如：总人数">' +
          '<label class="row gap-2 items-center text-sm shrink-0" style="cursor:pointer">' +
            '<span class="switch switch--sm"><input type="checkbox" data-k="regex"' +
              (sc.EnableRegex ? ' checked' : '') + '><i></i></span>正则</label>' +
          '<button class="btn btn--sm btn--danger-ghost" data-drop="' + idx + '" type="button">' +
            '<svg class="ic ic-13"><use href="/static/icons.svg#i-times"></use></svg></button>' +
        '</div>' +
        '<div class="hint" style="margin:8px 0 4px">这个关键词发到哪些服务器' +
          '（类型 0「回复文本」不需要选）</div>' +
        '<div class="row gap-3 wrap" data-k="servers">' + boxes + '</div>' +
      '</div></div>';
  }

  function edit(cmd) {
    cmd = cmd || {};
    var type = String(cmd.Type == null ? 0 : cmd.Type);
    var perm = String(cmd.Permissions == null ? 0 : cmd.Permissions);
    var perms = S.data.perm_labels || {};
    var scopes = (cmd.Scopes || []).slice();
    if (!scopes.length) scopes = [{ KeyWord: '', Servers: [], EnableRegex: false }];

    var runLines = ((cmd.RunOptions || {}).Commands || []).map(function (i) {
      return (i || {}).Command || '';
    }).join('\n');

    var html =
      '<div class="grid cols-2" style="gap:14px 20px">' +
        '<div style="grid-column:1/-1"><label class="text-sm">命令名</label>' +
          '<input class="input mt-1" id="mc-c-name" value="' + K.esc(cmd.CommandName || '') + '" ' +
            'placeholder="例如：总人数-大厅（只在面板上显示）"></div>' +
        '<div><label class="text-sm">类型</label>' +
          '<select class="input mt-1" id="mc-c-type">' +
            Object.keys(T).map(function (k) {
              return '<option value="' + k + '"' + (k === type ? ' selected' : '') + '>' + T[k] + '</option>';
            }).join('') +
          '</select><p class="hint mt-1" id="mc-c-typehint">' +
            K.esc((S.data.type_hints || {})[type] || '') + '</p></div>' +
        '<div><label class="text-sm">谁能用</label>' +
          '<select class="input mt-1" id="mc-c-perm">' +
            Object.keys(perms).map(function (k) {
              return '<option value="' + k + '"' + (k === perm ? ' selected' : '') + '>' +
                K.esc(perms[k]) + '</option>';
            }).join('') +
          '</select>' +
          '<div id="mc-c-rolebox" style="margin-top:8px"' + (perm === '3' ? '' : ' hidden') + '>' +
            '<select class="input" id="mc-c-role">' +
              '<option value="">（选一个角色）</option>' +
              roles().map(function (r) {
                return '<option value="' + K.esc(r.id) + '"' +
                  (String(r.id) === String(cmd.CustomRoleId || '') ? ' selected' : '') + '>' +
                  K.esc(r.name) + '（' + r.count + ' 人）</option>';
              }).join('') +
            '</select></div></div>' +
      '</div>' +

      '<div class="grid cols-2" style="gap:10px 20px;margin-top:14px">' +
        sw('mc-c-img', '图片模式', '把结果渲染成图片再发（渲染器配好之后生效）', cmd.ImageMode) +
        sw('mc-c-papi', '执行时先解析 PAPI', '命令里的 %变量% 交给服务器解析后再执行（类型 1）', cmd.EnablePapi) +
        sw('mc-c-bind', '要求先绑定', '没绑定游戏账号的人发关键词只收到提示', cmd.CustomBindRequired) +
        sw('mc-c-mtips', '多账号时 @ 发送者', '一个 QQ 绑了多个账号时会执行多次，用这个提示一下', cmd.MultipleAccountTips) +
        sw('mc-c-other', '允许指定他人', '允许在关键词后面写别人的游戏名来替他执行', cmd.SpecifyOther) +
        '<div><label class="text-sm">用几个绑定账号执行</label>' +
          '<input class="input mt-1" id="mc-c-macc" type="number" min="0" max="100" value="' +
            (cmd.MultipleAccounts == null ? 0 : cmd.MultipleAccounts) + '">' +
          '<p class="hint mt-1">0 = 全部绑定账号都执行一遍</p></div>' +
      '</div>' +

      '<h4 class="text-sm" style="margin:18px 0 6px">关键词</h4>' +
      '<div id="mc-c-scopes">' + scopes.map(scopeRow).join('') + '</div>' +
      '<button class="btn btn--sm" id="mc-c-addscope" type="button">' +
        '<svg class="ic ic-13"><use href="/static/icons.svg#i-plus"></use></svg>加一个关键词</button>' +

      '<div id="mc-c-fill" style="margin-top:18px">' +
        '<div data-t="0"' + (type === '0' ? '' : ' hidden') + '>' +
          '<label class="text-sm">要回复的文本</label>' +
          '<textarea class="input mt-1" id="mc-c-text" rows="4">' +
            K.esc((cmd.TextOptions || {}).Text || '') + '</textarea></div>' +
        '<div data-t="1"' + (type === '1' ? '' : ' hidden') + '>' +
          '<label class="text-sm">要执行的命令（一行一条）</label>' +
          '<textarea class="input mt-1" id="mc-c-runs" rows="4" ' +
            'placeholder="例如：litesignin click %player_name%">' + K.esc(runLines) + '</textarea></div>' +
        '<div data-t="2"' + (type === '2' ? '' : ' hidden') + '>' +
          '<label class="text-sm">PAPI 文本</label>' +
          '<textarea class="input mt-1" id="mc-c-papitext" rows="4" ' +
            'placeholder="例如：大厅玩家(%server_online%/%server_max_players%)：%playerlist_players_list%">' +
            K.esc((cmd.PapiOptions || {}).Text || '') + '</textarea></div>' +
        '<p class="hint mt-1">面板认识的变量：' +
          (S.data.local_vars || []).map(function (v) {
            return '<code class="mono">%' + v + '%</code>';
          }).join(' ') +
          '；其余 <code class="mono">%xxx%</code>（如 <code class="mono">%server_online%</code>）' +
          '原样留给服务器的 PlaceholderAPI。命令后面跟的参数用 <code class="mono">{arg}</code> 取。</p>' +
      '</div>';

    var m = WM.modal({
      title: cmd.id ? ('编辑命令 · ' + (cmd.CommandName || '')) : '新建命令',
      icon: 'magic', size: 'lg', body: html,
      footer: '<div class="flex gap-2">' +
        '<button class="btn" data-x="cancel" type="button">取消</button>' +
        '<button class="btn btn--primary" data-x="ok" type="button">保存</button></div>'
    });

    m.el.querySelector('[data-x="cancel"]').addEventListener('click', m.close);
    var typeSel = m.el.querySelector('#mc-c-type');
    typeSel.addEventListener('change', function () {
      var v = typeSel.value;
      Array.prototype.forEach.call(m.el.querySelectorAll('[data-t]'), function (el) {
        el.hidden = el.dataset.t !== v;
      });
      var h = m.el.querySelector('#mc-c-typehint');
      if (h) h.textContent = (S.data.type_hints || {})[v] || '';
    });
    var permSel = m.el.querySelector('#mc-c-perm');
    permSel.addEventListener('change', function () {
      m.el.querySelector('#mc-c-rolebox').hidden = permSel.value !== '3';
    });

    var scopeBox = m.el.querySelector('#mc-c-scopes');
    m.el.querySelector('#mc-c-addscope').addEventListener('click', function () {
      var div = document.createElement('div');
      div.innerHTML = scopeRow({}, 'new-' + Date.now());
      scopeBox.appendChild(div.firstChild);
    });
    m.el.addEventListener('click', function (e) {
      var drop = e.target.closest('[data-drop]');
      if (!drop) return;
      var all = scopeBox.querySelectorAll('[data-scope]');
      if (all.length <= 1) { WM.toast('至少要留一个关键词', 'danger'); return; }
      drop.closest('[data-scope]').remove();
    });

    m.el.querySelector('[data-x="ok"]').addEventListener('click', function () {
      var btn = this;
      var rawScopes = [];
      Array.prototype.forEach.call(scopeBox.querySelectorAll('[data-scope]'), function (row) {
        var kw = row.querySelector('[data-k="kw"]').value.trim();
        var regex = row.querySelector('[data-k="regex"]').checked;
        var srv = Array.prototype.map.call(
          row.querySelectorAll('[data-k="servers"] input:checked'),
          function (el) { return el.dataset.srv; });
        if (kw) rawScopes.push({ KeyWord: kw, Servers: srv, EnableRegex: regex });
      });
      if (!rawScopes.length) { WM.toast('至少要填一个关键词', 'danger'); return; }

      var payload = {
        id: cmd.id || '',
        CommandName: m.el.querySelector('#mc-c-name').value.trim(),
        Type: Number(typeSel.value),
        Permissions: Number(permSel.value),
        CustomRoleId: m.el.querySelector('#mc-c-role').value,
        ImageMode: m.el.querySelector('#mc-c-img').checked,
        EnablePapi: m.el.querySelector('#mc-c-papi').checked,
        CustomBindRequired: m.el.querySelector('#mc-c-bind').checked,
        MultipleAccountTips: m.el.querySelector('#mc-c-mtips').checked,
        SpecifyOther: m.el.querySelector('#mc-c-other').checked,
        MultipleAccounts: Number(m.el.querySelector('#mc-c-macc').value || 0),
        Scopes: rawScopes,
        TextOptions: { Text: m.el.querySelector('#mc-c-text').value },
        PapiOptions: { Text: m.el.querySelector('#mc-c-papitext').value },
        RunOptions: { Commands: m.el.querySelector('#mc-c-runs').value
          .split('\n').map(function (l) { return { Command: l.trim() }; })
          .filter(function (i) { return i.Command; }) }
      };
      if (!payload.CommandName) { WM.toast('命令名不能为空', 'danger'); return; }

      K.run(btn, function () {
        return K.post(API.save, payload).then(function (res) {
          WM.toast(res.message, res.ok ? 'ok' : 'danger');
          if (res.ok) { m.close(); load(); }
        });
      });
    });
  }

  function sw(id, label, hint, on) {
    return '<div class="row between items-center">' +
      '<div style="min-width:0"><div class="text-sm">' + K.esc(label) + '</div>' +
      '<p class="hint">' + K.esc(hint) + '</p></div>' +
      '<span class="switch shrink-0"><input type="checkbox" id="' + id + '"' +
        (on ? ' checked' : '') + '><i></i></span></div>';
  }

  document.getElementById('mc-cmd-new').addEventListener('click', function () { edit(null); });

  /* ---------------- 匹配测试 ---------------- */

  document.getElementById('mc-test-go').addEventListener('click', function () {
    var btn = this;
    var text = document.getElementById('mc-test-text').value.trim();
    if (!text) { WM.toast('请输入一段群消息', 'danger'); return; }
    K.run(btn, function () {
      return K.post(API.test, {
        text: text,
        uid: document.getElementById('mc-test-uid').value.trim(),
        role: document.getElementById('mc-test-role').value,
        is_admin: document.getElementById('mc-test-admin').checked
      }).then(function (res) {
        var box = document.getElementById('mc-test-out');
        if (!res.ok) { WM.errorInto(box, res.message); return; }
        var d = res.data || {};
        if (!(d.hits || []).length) {
          WM.emptyInto(box, '没有命中任何命令',
            '「' + K.esc(d.text) + '」不匹配任何一条命令的关键词。' +
            '注意关键词要**整条消息等于它**，或者「关键词 + 空格 + 参数」。', 'search');
          return;
        }
        var rows = d.hits.map(function (h) {
          var srv = (h.servers || []).map(function (s) {
            return K.esc(s.name) + (s.online ? '' : '（离线）');
          }).join('、') || '无需服务器';
          return '<div class="list-item" style="padding:8px 0">' +
            '<div class="grow" style="min-width:0">' +
              '<div class="row gap-2 items-center wrap"><b>' + K.esc(h.name) + '</b>' +
                K.badge(h.type_label, '') +
                K.badge(h.permission_label, '') +
                (h.allowed ? K.badge('会执行', 'ok') : K.badge('权限不足', 'danger')) +
              '</div>' +
              '<div class="hint">关键词「' + K.esc(h.keyword) + '」' +
                (h.arg ? ' · 参数「' + K.esc(h.arg) + '」' : '') +
                ' · ' + K.esc(h.describe || '') + '</div>' +
              '<div class="hint">目标：' + srv + '</div>' +
            '</div></div>';
        }).join('');
        box.innerHTML =
          '<p class="text-sm muted" style="margin:0 0 8px">命中 ' + d.hits.length +
            ' 条，其中 ' + d.will_run + ' 条会执行' +
            (d.truncated ? '（超出上限，实际只会跑前 ' + d.limit + ' 条）' : '') + '</p>' +
          '<div class="card" style="box-shadow:none"><div class="card-body tight">' + rows + '</div></div>';
      });
    });
  });
  document.getElementById('mc-test-text').addEventListener('keydown', function (e) {
    if (e.key === 'Enter') document.getElementById('mc-test-go').click();
  });

  /* ---------------- 角色 ---------------- */

  function paintRoles() {
    var box = document.getElementById('mc-role-list');
    var list = roles();
    if (!list.length) {
      WM.emptyInto(box, '还没有自定义角色',
        '角色是一份 QQ 号名单，用在命令的「自定义角色」权限档上。', 'user-shield');
      return;
    }
    box.innerHTML = list.map(function (r) {
      return '<div class="list-item" style="padding:8px 0">' +
        '<div class="grow" style="min-width:0">' +
          '<div class="row gap-2 items-center"><b class="text-sm">' + K.esc(r.name) + '</b>' +
            K.badge(r.count + ' 人', '') + '</div>' +
          '<div class="hint mono" style="word-break:break-all">' +
            K.esc((r.members || []).join('、') || '（空）') + '</div>' +
        '</div>' +
        '<button class="btn btn--sm" data-role-edit="' + K.esc(r.id) + '" type="button">编辑</button>' +
        '<button class="btn btn--sm btn--danger-ghost" data-role-del="' + K.esc(r.id) + '" type="button">删除</button>' +
      '</div>';
    }).join('');
  }

  function findRole(id) {
    var hit = null;
    roles().forEach(function (r) { if (String(r.id) === String(id)) hit = r; });
    return hit;
  }

  function roleModal(role) {
    role = role || {};
    K.formModal({
      title: role.id ? ('编辑角色 · ' + role.name) : '新建角色',
      icon: 'user-shield',
      intro: '角色就是一份 QQ 号名单。用在命令的「自定义角色」权限档上 —— ' +
             '比如只让几个管理在群里用某条命令。',
      fields: [
        { k: 'name', label: '角色名', value: role.name || '', placeholder: '例如：值班管理' },
        { k: 'members', label: 'QQ 号', type: 'textarea', rows: 4,
          value: (role.members || []).join('\n'),
          placeholder: '一行一个，也可以用逗号分隔', hint: '不在这个名单里的人用不了「自定义角色」档的命令' }
      ],
      onSubmit: function (v) {
        return K.post(API.roleSave, {
          id: role.id || '', name: v.name, members: v.members
        }).then(function (res) {
          WM.toast(res.message, res.ok ? 'ok' : 'danger');
          if (res.ok) load();
          return res.ok;
        });
      }
    });
  }

  document.getElementById('mc-role-new').addEventListener('click', function () { roleModal(null); });

  root.addEventListener('click', function (e) {
    var ed = e.target.closest('[data-role-edit]');
    if (ed) { roleModal(findRole(ed.dataset.roleEdit)); return; }
    var del = e.target.closest('[data-role-del]');
    if (!del) return;
    var role = findRole(del.dataset.roleDel) || {};
    K.confirm({
      title: '删除角色',
      body: '「' + K.esc(role.name || '') + '」会被删掉。用到这个角色的命令会变成谁都执行不了，' +
            '面板会告诉你哪些地方还在引用它。',
      okText: '删除'
    }).then(function (yes) {
      if (!yes) return;
      K.post(API.roleDel, { id: del.dataset.roleDel }).then(function (res) {
        WM.toast(res.message, res.ok ? 'ok' : 'danger');
        if (res.ok) load();
      });
    });
  });

  load();
})();
'''


def get_html() -> str:
    body = head(
        "自定义命令", "群里发个关键词，面板把结果（或图片）发回群",
        actions='<button class="btn btn--sm btn--primary" id="mc-cmd-new" type="button">'
                '<svg class="ic ic-13"><use href="/static/icons.svg#i-plus"></use></svg>新建命令</button>'
    )
    body += card(
        "命令列表", "", icon="magic",
        actions='<span class="hint" id="mc-cmd-hint"></span>',
        body='<div id="mc-cmd-list" class="card-body tight">加载中…</div>',
    )
    body += '<div style="margin-top:16px">' + card(
        "关键词匹配测试", "试试某句话会触发哪些命令 —— 只算匹配与权限，不会真的在服务器上执行",
        icon="flask",
        body='<div class="row gap-2 wrap" style="margin-bottom:10px">'
             '<input class="input" id="mc-test-text" placeholder="要测试的群消息，例如：总人数" '
             'style="flex:1;min-width:220px">'
             '<select class="input" id="mc-test-role" style="width:130px">'
             '<option value="member">普通成员</option>'
             '<option value="admin">群管理员</option>'
             '<option value="owner">群主</option></select>'
             '<input class="input" id="mc-test-uid" placeholder="QQ 号（选填）" style="width:150px">'
             '<label class="row gap-2 items-center text-sm" style="cursor:pointer">'
             '<span class="switch switch--sm"><input type="checkbox" id="mc-test-admin"><i></i></span>'
             '面板管理员</label>'
             '<button class="btn btn--sm btn--primary" id="mc-test-go" type="button">测试</button>'
             '</div><div id="mc-test-out"></div>',
    ) + '</div>'
    body += '<div style="margin-top:16px">' + card(
        "命令身份（自定义角色）", "一份 QQ 号名单，用在命令权限的「自定义角色」档上",
        icon="user-shield",
        actions='<button class="btn btn--sm" id="mc-role-new" type="button">'
                '<svg class="ic ic-13"><use href="/static/icons.svg#i-plus"></use></svg>新建角色</button>',
        body='<div id="mc-role-list" class="card-body tight">加载中…</div>',
    ) + '</div>'
    return '<div id="mc-root">%s</div>\n<script>%s</script>' % (body, _JS)
