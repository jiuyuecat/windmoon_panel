"""
自定义命令页
============

在群里发一个关键词，面板去服务器上干活，把结果发回群（EasyBot 的 `dp/command.json`）。

页面照 EasyBot 命令管理的样子做：每条命令一张**就地编辑的卡片**（头部按类型着色，
文本 = 绿 / 指令 = 蓝 / PAPI = 橙），卡片上直接改、点卡片里的「保存」才落库：

  - 顶部 标签页 切类型（文本 / 指令 / PAPI），内容区跟着换
  - 「权限与触发器」折叠区：有权限的用户（四档）+ 各开关 + 触发关键词（每条关键词
    可单独配目标服务器，服务器用小芯片增删）
  - 改过没保存的卡片头部亮「未保存」；刷新/重画前会先把 DOM 上的现状收回内存，
    别处触发的重画不会冲掉没保存的编辑
  - 右上角搜索按命令名 / 关键词过滤

权限档只开放四个（settings.COMMAND_PERMS）：所有人、已绑定的用户、群主及群管理员、
仅群主。自定义角色 / 仅面板管理员不再出现在命令编辑器里，但档位本身保留 ——
远程命令、群名片放行还在用角色档。

下面还留着两块：**关键词匹配测试**（只算匹配与权限，不真执行）和
**命令身份（自定义角色）**（给远程命令 / 群名片放行用的名单）。

命令的字段名照 EasyBot 原样（CommandName / Type / Scopes / RunOptions…），
迁移过来的数据能直接编辑保存回去。
"""

from ..kit import JS_KIT, card, head, search_box

_CSS = """
.mccmd-grid { columns: 22rem; column-gap: 14px; }
.mccmd-grid .mccmd { break-inside: avoid; margin: 0 0 14px; overflow: hidden; }
.mccmd-head { display: flex; align-items: center; gap: 8px; padding: 9px 12px; color: #fff; }
.mccmd-head .ic { width: 16px; height: 16px; flex: none; }
.mccmd-head.t0 { background: linear-gradient(135deg, #34d399, #059669); }
.mccmd-head.t1 { background: linear-gradient(135deg, #60a5fa, #2563eb); }
.mccmd-head.t2 { background: linear-gradient(135deg, #fb923c, #ea580c); }
.mccmd-name { flex: 1; min-width: 60px; background: transparent; border: 0; outline: none;
  color: #fff; font-weight: 600; font-size: 14px; padding: 2px 0; }
.mccmd-name::placeholder { color: rgba(255,255,255,.6); }
.mccmd-badge { flex: none; background: rgba(255,255,255,.22); border-radius: 6px;
  padding: 2px 8px; font-size: 11px; font-weight: 600; }
.mccmd-ic { flex: none; background: transparent; border: 0; color: #fff; opacity: .8;
  cursor: pointer; display: inline-flex; padding: 2px; }
.mccmd-ic:hover { opacity: 1; }
.mccmd-dirty { flex: none; display: none; background: rgba(255,255,255,.92); color: #b45309;
  border-radius: 6px; padding: 2px 7px; font-size: 10.5px; font-weight: 700; }
.mccmd.dirty .mccmd-dirty, .mccmd.newcard .mccmd-dirty { display: inline-block; }
.mccmd-tabs { display: flex; gap: 4px; background: var(--surface-2);
  border: 1px solid var(--border); border-radius: 8px; padding: 3px; }
.mccmd-tabs button { flex: 1; border: 0; background: none; padding: 6px 0;
  border-radius: 6px; color: var(--muted); font-size: 12.5px; cursor: pointer; }
.mccmd-tabs button.on { background: var(--surface); color: var(--text);
  box-shadow: var(--sh-sm); font-weight: 600; }
.mccmd-line { display: flex; gap: 6px; margin-bottom: 6px; }
.mccmd-line .input { flex: 1; min-width: 0; }
.mccmd-addline { width: 100%; border: 1px dashed var(--border);
  border-radius: var(--r-sm); background: none; padding: 6px; color: var(--muted);
  font-size: 12.5px; cursor: pointer; }
.mccmd-addline:hover { color: var(--text); border-color: var(--primary); }
.mccmd-fold { width: 100%; display: flex; align-items: center; gap: 6px; background: none;
  border: 0; border-top: 1px dashed var(--border); margin-top: 12px; padding: 10px 0 2px;
  color: var(--text); font-size: 13px; font-weight: 600; cursor: pointer; }
.mccmd-fold .arr { display: inline-flex; transition: transform .15s; }
.mccmd-fold.open .arr { transform: rotate(90deg); }
.mccmd-count { margin-left: auto; background: var(--surface-2);
  border: 1px solid var(--border); border-radius: 20px; padding: 1px 8px;
  font-size: 11px; color: var(--muted); }
.mccmd-foldbody { padding-top: 10px; }
.mccmd-sec { margin-bottom: 12px; }
.mccmd-lab { display: block; font-size: 12px; color: var(--muted); font-weight: 600;
  margin-bottom: 6px; }
.mccmd-perms { display: flex; width: 100%; }
.mccmd-perms button { flex: 1; padding: 5px 4px; font-size: 12px; white-space: nowrap; }
.mccmd-legacy { color: var(--warn) !important; }
.mccmd-txt { flex: none; background: var(--primary-soft); color: var(--primary);
  border-radius: 5px; padding: 2px 5px; font-size: 10.5px; font-weight: 700;
  letter-spacing: .4px; }
.mccmd-scope { border: 1px solid var(--border); border-radius: var(--r-sm);
  padding: 8px; margin-bottom: 8px; }
"""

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

  var TYPE_BADGE = { 0: '文本', 1: '指令', 2: 'PAPI' };
  var TYPE_ICON = { 0: 'font', 1: 'terminal', 2: 'link' };
  /* 编辑器只开放这四档（settings.COMMAND_PERMS）；老数据里万一还有 3/4，
     会追加一个「旧档位」段显示真实值，不会悄悄改掉 */
  var PERM_OPTS = [
    { v: '0', label: '所有人' },
    { v: '5', label: '已绑定的用户' },
    { v: '1', label: '群主及群管理员' },
    { v: '2', label: '仅群主' }
  ];

  var grid = document.getElementById('mc-cmd-list');

  function servers() { return (S.data && S.data.servers) || []; }
  function roles() { return (S.data && S.data.roles) || []; }
  function serverName(id) {
    var hit = null;
    servers().forEach(function (s) { if (String(s.id) === String(id)) hit = s.name; });
    return hit || id;
  }
  function item(id) {
    var hit = null;
    S.items.forEach(function (c) { if (String(c.id) === String(id)) hit = c; });
    return hit;
  }
  function updateHint(shown) {
    var hint = document.getElementById('mc-cmd-hint');
    if (!hint) return;
    var base = '共 ' + S.items.length + ' 条命令 · 一次群消息最多触发 ' +
      (S.data.command_limit || 5) + ' 条';
    hint.textContent = (shown != null && shown !== S.items.length)
      ? ('显示 ' + shown + ' / ' + base) : base;
  }

  /* ---------------- 读取 / 写回 ---------------- */

  function readScope(row) {
    return {
      KeyWord: row.querySelector('[data-k="kw"]').value,
      Servers: Array.prototype.map.call(row.querySelectorAll('[data-unsrv]'),
        function (b) { return b.dataset.unsrv; }),
      EnableRegex: row.querySelector('[data-k="regex"]').checked
    };
  }

  function readCard(card) {
    var g = function (s) { return card.querySelector(s); };
    var scopes = [];
    Array.prototype.forEach.call(card.querySelectorAll('[data-scope]'), function (row) {
      var sc = readScope(row);
      if (String(sc.KeyWord || '').trim()) scopes.push({
        KeyWord: String(sc.KeyWord).trim(), Servers: sc.Servers, EnableRegex: sc.EnableRegex });
    });
    var lines = Array.prototype.map.call(
      card.querySelectorAll('[data-f="runs"] .mccmd-line input'),
      function (el) { return el.value.trim(); }).filter(Boolean);
    var roleSel = g('[data-f="role"]');
    return {
      id: card.dataset.cid || '',
      CommandName: (g('[data-f="name"]').value || '').trim(),
      Type: Number(card.dataset.type || 0),
      Permissions: Number(card.dataset.perm || 0),
      CustomRoleId: roleSel ? roleSel.value : '',
      ImageMode: g('[data-f="img"]').checked,
      EnablePapi: g('[data-f="papi"]').checked,
      CustomBindRequired: g('[data-f="bind"]').checked,
      MultipleAccountTips: g('[data-f="mtips"]').checked,
      SpecifyOther: g('[data-f="other"]').checked,
      MultipleAccounts: Number((g('[data-f="macc"]') || {}).value || 0),
      Scopes: scopes,
      TextOptions: { Text: g('[data-f="text"]').value },
      PapiOptions: { Text: g('[data-f="papitext"]').value },
      RunOptions: { Commands: lines.map(function (c) { return { Command: c }; }) }
    };
  }

  /* DOM 上的卡片现状（含没保存的编辑），返回 [{payload, el}] */
  function collectDom() {
    return Array.prototype.map.call(grid.querySelectorAll('.mccmd'), function (card) {
      var p = readCard(card);
      p.__dirty = card.classList.contains('dirty') || card.classList.contains('newcard');
      return { payload: p, el: card };
    });
  }

  function markDirty(card) { card.classList.add('dirty'); }
  function updateCount(card) {
    var el = card.querySelector('.mccmd-count');
    if (el) el.textContent = card.querySelectorAll('[data-scope]').length;
  }

  /* ---------------- 渲染 ---------------- */

  function load() {
    return K.get(API.list).then(function (res) {
      if (!res.ok) { WM.errorInto(grid, res.message); return; }
      S.data = res.data || {};
      var fresh = S.data.items || [];
      var byId = {};
      fresh.forEach(function (c) { byId[String(c.id)] = c; });

      /* 正在编辑的内容以 DOM 为准（可能还没保存）；服务器新增的补在后面 */
      var merged = [], seen = {};
      collectDom().forEach(function (c) {
        var pid = String(c.payload.id || '');
        if (pid && byId[pid]) { seen[pid] = 1; merged.push(Object.assign({}, byId[pid], c.payload)); }
        else if (!pid) merged.push(c.payload);
      });
      fresh.forEach(function (c) { if (!seen[String(c.id)]) merged.push(c); });
      S.items = merged;
      paintRoles();
      paint();
    });
  }

  function sw(f, label, hint, on) {
    return '<div class="row between items-center">' +
      '<div style="min-width:0"><div class="text-sm">' + K.esc(label) + '</div>' +
      '<p class="hint">' + K.esc(hint) + '</p></div>' +
      '<span class="switch shrink-0"><input type="checkbox" data-f="' + f + '"' +
        (on ? ' checked' : '') + '><i></i></span></div>';
  }

  function lineHtml(v) {
    return '<div class="mccmd-line">' +
      '<input class="input input--sm mono" value="' + K.esc(v || '') + '" ' +
        'placeholder="/ litesignin click %player_name%">' +
      '<button class="btn btn--sm btn--ghost" data-rmline type="button" title="删掉这行">&minus;</button>' +
    '</div>';
  }

  function scopeHtml(sc) {
    var has = (sc.Servers || []).map(String);
    var chips = has.map(function (sid) {
      return '<span class="chip">' + K.esc(serverName(sid)) +
        '<button type="button" data-unsrv="' + K.esc(sid) + '" title="移除这个服务器">&times;</button></span>';
    }).join('');
    var rest = servers().filter(function (s) { return has.indexOf(String(s.id)) < 0; });
    var sel = '<select class="input input--sm" data-addsrv style="max-width:170px">' +
      '<option value="">+ 添加服务器</option>' +
      rest.map(function (s) {
        return '<option value="' + K.esc(s.id) + '">' + K.esc(s.name) + '</option>';
      }).join('') + '</select>';
    return '<div class="mccmd-scope" data-scope>' +
      '<div class="row gap-1 items-center">' +
        '<span class="mccmd-txt">TXT</span>' +
        '<input class="input grow" data-k="kw" value="' + K.esc(sc.KeyWord || '') + '" ' +
          'placeholder="关键词，例如：总人数">' +
        '<label class="row gap-1 items-center text-sm shrink-0" style="cursor:pointer" ' +
          'title="把关键词当正则用（不必整句相等）">' +
          '<span class="switch switch--sm"><input type="checkbox" data-k="regex"' +
            (sc.EnableRegex ? ' checked' : '') + '><i></i></span>正则</label>' +
        '<button class="btn btn--sm btn--danger-ghost" data-drop type="button" ' +
          'title="删掉这个关键词">' + K.icon('trash-o') + '</button>' +
      '</div>' +
      '<div class="row gap-1 wrap" style="margin-top:6px">' + chips + sel + '</div>' +
    '</div>';
  }

  function roleSelect(selected) {
    return '<select class="input" data-f="role" style="margin-top:8px">' +
      '<option value="">（选一个角色）</option>' +
      roles().map(function (r) {
        return '<option value="' + K.esc(r.id) + '"' +
          (String(r.id) === String(selected || '') ? ' selected' : '') + '>' +
          K.esc(r.name) + '（' + r.count + ' 人）</option>';
      }).join('') + '</select>';
  }

  function renderCard(c) {
    var type = String(c.Type == null ? 0 : c.Type);
    var perm = String(c.Permissions == null ? 0 : c.Permissions);
    var scopes = (c.Scopes && c.Scopes.length) ? c.Scopes
      : [{ KeyWord: '', Servers: [], EnableRegex: false }];
    var dirty = !!c.__dirty;
    var open = !c.id || dirty;
    var runs = ((c.RunOptions || {}).Commands || []).map(function (i) {
      return (i || {}).Command || '';
    });

    var tabs = [0, 1, 2].map(function (t) {
      return '<button type="button" data-tab="' + t + '"' +
        (String(t) === type ? ' class="on"' : '') + '>' + TYPE_BADGE[t] + '</button>';
    }).join('');

    var perms = PERM_OPTS.map(function (o) {
      return '<button type="button" data-p="' + o.v + '"' +
        (o.v === perm ? ' class="on"' : '') + '>' + o.label + '</button>';
    }).join('');
    if (!PERM_OPTS.some(function (o) { return o.v === perm; })) {
      perms += '<button type="button" data-p="' + K.esc(perm) + '" class="on mccmd-legacy">' +
        K.esc((S.data.perm_labels || {})[perm] || '权限档 ' + perm) + '</button>';
    }

    var vars = (S.data.local_vars || []).map(function (v) {
      return '<code class="mono">%' + K.esc(v) + '%</code>';
    }).join(' ');

    return '<div class="card mccmd' + (c.id ? '' : ' newcard') + (dirty ? ' dirty' : '') + '"' +
      ' data-cid="' + K.esc(c.id || '') + '" data-type="' + type + '" data-perm="' + K.esc(perm) + '">' +
      '<div class="mccmd-head t' + type + '">' +
        K.icon(TYPE_ICON[type] || 'magic') +
        '<input class="mccmd-name" data-f="name" value="' + K.esc(c.CommandName || '') + '" ' +
          'placeholder="命令名（必填）">' +
        '<span class="mccmd-dirty">未保存</span>' +
        (c.id ? '' : '<span class="mccmd-badge">新命令</span>') +
        '<span class="mccmd-badge" data-badge>' + (TYPE_BADGE[type] || '?') + '</span>' +
        '<button class="mccmd-ic" data-dup type="button" title="复制一条">' + K.icon('file-text-o') + '</button>' +
        '<button class="mccmd-ic" data-del type="button" title="删除">' + K.icon('trash-o') + '</button>' +
      '</div>' +
      '<div class="card-body">' +
        '<div class="mccmd-tabs">' + tabs + '</div>' +
        '<p class="hint" style="margin:8px 0" data-hint>' +
          K.esc((S.data.type_hints || {})[type] || '') + '</p>' +
        '<div data-tpane="0"' + (type === '0' ? '' : ' hidden') + '>' +
          '<textarea class="input" data-f="text" rows="4" placeholder="要回复的文本，可以用变量">' +
            K.esc((c.TextOptions || {}).Text || '') + '</textarea></div>' +
        '<div data-tpane="1"' + (type === '1' ? '' : ' hidden') + '>' +
          '<div data-f="runs">' + (runs.length ? runs.map(lineHtml).join('') : lineHtml('')) + '</div>' +
          '<button class="mccmd-addline" data-addline type="button">+ 添加命令</button></div>' +
        '<div data-tpane="2"' + (type === '2' ? '' : ' hidden') + '>' +
          '<textarea class="input" data-f="papitext" rows="4" ' +
            'placeholder="例如：大厅玩家(%server_online%/%server_max_players%)：%playerlist_players_list%">' +
            K.esc((c.PapiOptions || {}).Text || '') + '</textarea></div>' +
        '<p class="hint" style="margin-top:8px">面板变量：' + vars +
          '；其余 <code class="mono">%xxx%</code> 原样留给服务器的 PlaceholderAPI，' +
          '命令参数用 <code class="mono">{arg}</code> 取。</p>' +
        '<button class="mccmd-fold' + (open ? ' open' : '') + '" data-fold type="button">' +
          '<span class="arr">' + K.icon('chevron-right') + '</span>权限与触发器' +
          '<span class="mccmd-count">' + scopes.length + '</span></button>' +
        '<div class="mccmd-foldbody"' + (open ? '' : ' hidden') + '>' +
          '<div class="mccmd-sec"><label class="mccmd-lab">有权限的用户</label>' +
            '<div class="segmented mccmd-perms">' + perms + '</div>' +
            '<span data-rolebox' + (perm === '3' ? '' : ' hidden') + '>' +
              (perm === '3' ? roleSelect(c.CustomRoleId) : '') + '</span></div>' +
          '<div class="mccmd-sec grid cols-2" style="gap:10px 18px">' +
            sw('img', '图片模式', '把结果渲染成图片再发（渲染器配好之后生效）', c.ImageMode) +
            sw('papi', '执行时先解析 PAPI', '命令里的 %变量% 交给服务器解析后再执行（指令类）', c.EnablePapi) +
            sw('bind', '要求先绑定', '没绑定游戏账号的人发关键词只收到绑定提示', c.CustomBindRequired) +
            sw('mtips', '多账号时 @ 发送者', '一个 QQ 绑了多个账号会执行多次，用这个提示一下', c.MultipleAccountTips) +
            sw('other', '允许指定他人', '允许在关键词后面写别人的游戏名来替他执行', c.SpecifyOther) +
            '<div><label class="text-sm">用几个绑定账号执行</label>' +
              '<input class="input mt-1" data-f="macc" type="number" min="0" max="100" value="' +
                (c.MultipleAccounts == null ? 0 : c.MultipleAccounts) + '">' +
              '<p class="hint mt-1">0 = 全部绑定账号都执行一遍</p></div>' +
          '</div>' +
          '<div class="mccmd-sec">' +
            '<div class="row between items-center">' +
              '<label class="mccmd-lab" style="margin:0">触发关键词</label>' +
              '<button class="btn btn--sm btn--ghost" data-addscope type="button">' +
                K.icon('plus') + '加一个</button></div>' +
            '<p class="hint" style="margin:4px 0 8px">类型是「指令 / PAPI」时，' +
              '每个关键词要选下发到哪些服务器</p>' +
            '<div data-scopes>' + scopes.map(scopeHtml).join('') + '</div>' +
          '</div>' +
        '</div>' +
        '<div class="row between items-center" style="margin-top:12px">' +
          '<span class="hint" data-state></span>' +
          '<button class="btn btn--sm btn--primary" data-save type="button">保存</button></div>' +
      '</div>' +
    '</div>';
  }

  function paint() {
    if (!S.items.length) {
      WM.emptyInto(grid, '还没有自定义命令',
        '点右上角「新建命令」加一条：给个关键词，选好服务器，群里发关键词就会执行。', 'magic');
      updateHint();
      return;
    }
    grid.innerHTML = S.items.map(renderCard).join('');
    applyFilter();
  }

  /* ---------------- 交互 ---------------- */

  function setType(card, v) {
    card.dataset.type = v;
    Array.prototype.forEach.call(card.querySelectorAll('[data-tab]'), function (b) {
      b.classList.toggle('on', b.dataset.tab === v);
    });
    Array.prototype.forEach.call(card.querySelectorAll('[data-tpane]'), function (el) {
      el.hidden = el.dataset.tpane !== v;
    });
    var headEl = card.querySelector('.mccmd-head');
    headEl.classList.remove('t0', 't1', 't2');
    headEl.classList.add('t' + v);
    card.querySelector('[data-badge]').textContent = TYPE_BADGE[v] || '?';
    card.querySelector('[data-hint]').textContent = (S.data.type_hints || {})[v] || '';
    markDirty(card);
  }

  function currentRoleId(card) {
    var sel = card.querySelector('[data-f="role"]');
    if (sel) return sel.value;
    var it = item(card.dataset.cid);
    return it ? (it.CustomRoleId || '') : '';
  }

  function setPerm(card, btn) {
    card.dataset.perm = btn.dataset.p;
    Array.prototype.forEach.call(card.querySelectorAll('[data-p]'), function (b) {
      b.classList.toggle('on', b === btn);
    });
    var box = card.querySelector('[data-rolebox]');
    if (String(btn.dataset.p) === '3') {
      if (!box.firstChild) box.innerHTML = roleSelect(currentRoleId(card));
      box.hidden = false;
    } else {
      box.hidden = true;
    }
    markDirty(card);
  }

  function mutateScopeServers(card, row, sid, add) {
    var sc = readScope(row);
    sc.Servers = sc.Servers.map(String).filter(function (x) { return x !== String(sid); });
    if (add) sc.Servers.push(String(sid));
    var div = document.createElement('div');
    div.innerHTML = scopeHtml(sc);
    row.replaceWith(div.firstChild);
    markDirty(card);
  }

  grid.addEventListener('click', function (e) {
    var card = e.target.closest('.mccmd');
    if (!card) return;

    var tab = e.target.closest('[data-tab]');
    if (tab) { setType(card, tab.dataset.tab); return; }

    var p = e.target.closest('[data-p]');
    if (p) { setPerm(card, p); return; }

    if (e.target.closest('[data-fold]')) {
      var fbtn = card.querySelector('[data-fold]');
      fbtn.classList.toggle('open');
      card.querySelector('.mccmd-foldbody').hidden = !fbtn.classList.contains('open');
      return;
    }

    if (e.target.closest('[data-addline]')) {
      var runs = card.querySelector('[data-f="runs"]');
      var d1 = document.createElement('div');
      d1.innerHTML = lineHtml('');
      runs.appendChild(d1.firstChild);
      markDirty(card);
      return;
    }
    var rmline = e.target.closest('[data-rmline]');
    if (rmline) { rmline.closest('.mccmd-line').remove(); markDirty(card); return; }

    if (e.target.closest('[data-addscope]')) {
      var box = card.querySelector('[data-scopes]');
      var d2 = document.createElement('div');
      d2.innerHTML = scopeHtml({});
      box.appendChild(d2.firstChild);
      updateCount(card);
      markDirty(card);
      return;
    }
    var drop = e.target.closest('[data-drop]');
    if (drop) {
      if (card.querySelectorAll('[data-scope]').length <= 1) {
        WM.toast('至少要留一个关键词', 'danger');
        return;
      }
      drop.closest('[data-scope]').remove();
      updateCount(card);
      markDirty(card);
      return;
    }
    var unsrv = e.target.closest('[data-unsrv]');
    if (unsrv) { mutateScopeServers(card, unsrv.closest('[data-scope]'), unsrv.dataset.unsrv, false); return; }

    var save = e.target.closest('[data-save]');
    if (save) { saveCard(card, save); return; }

    var dup = e.target.closest('[data-dup]');
    if (dup) { dupCard(card, dup); return; }

    var del = e.target.closest('[data-del]');
    if (del) { delCard(card); return; }
  });

  grid.addEventListener('change', function (e) {
    var card = e.target.closest('.mccmd');
    if (!card) return;
    var sel = e.target.closest('[data-addsrv]');
    if (sel && sel.value) {
      mutateScopeServers(card, sel.closest('[data-scope]'), sel.value, true);
      return;
    }
    markDirty(card);
  });
  grid.addEventListener('input', function (e) {
    var card = e.target.closest('.mccmd');
    if (card) markDirty(card);
  });

  /* ---------------- 保存 / 复制 / 删除 / 新建 ---------------- */

  function saveCard(card, btn) {
    var p = readCard(card);
    if (!p.CommandName) { WM.toast('命令名不能为空', 'danger'); return; }
    if (!p.Scopes.length) { WM.toast('至少要填一个关键词', 'danger'); return; }
    if (p.Type === 1 && !p.RunOptions.Commands.length) {
      WM.toast('类型是「执行命令」，至少写一条命令', 'danger'); return;
    }
    if (p.Type === 2 && !p.PapiOptions.Text.trim()) {
      WM.toast('类型是「解析 PAPI 变量」，PAPI 文本不能为空', 'danger'); return;
    }
    if (p.Type !== 0 && !p.Scopes.some(function (s) { return s.Servers.length; })) {
      WM.toast('执行类命令至少要给一个关键词选服务器', 'danger'); return;
    }
    K.run(btn, function () {
      return K.post(API.save, p).then(function (res) {
        WM.toast(res.message, res.ok ? 'ok' : 'danger');
        if (!res.ok) return;
        var saved = res.data.item || {};
        saved.id = saved.id || saved.CommandId || p.id;
        var replaced = false;
        S.items = S.items.map(function (c) {
          if (String(c.id) === String(saved.id)) { replaced = true; return saved; }
          return c;
        });
        if (!replaced) S.items.push(saved);
        var div = document.createElement('div');
        div.innerHTML = renderCard(saved);
        card.replaceWith(div.firstChild);
        updateHint();
      });
    });
  }

  function dupCard(card, btn) {
    var id = card.dataset.cid;
    if (!id) { WM.toast('先保存这条命令，再复制', 'danger'); return; }
    K.run(btn, function () {
      return K.post(API.dup, { id: id }).then(function (res) {
        WM.toast(res.message, res.ok ? 'ok' : 'danger');
        if (!res.ok) return;
        var saved = res.data.item || {};
        saved.id = saved.id || saved.CommandId;
        S.items.push(saved);
        var div = document.createElement('div');
        div.innerHTML = renderCard(saved);
        grid.appendChild(div.firstChild);
        updateHint();
      });
    });
  }

  function delCard(card) {
    var id = card.dataset.cid;
    var name = card.querySelector('[data-f="name"]').value || '未命名';
    if (!id) { card.remove(); updateHint(); return; }
    K.confirm({
      title: '删除命令',
      body: '「' + K.esc(name) + '」会被删掉，群里发它的关键词不再有反应。',
      okText: '删除'
    }).then(function (yes) {
      if (!yes) return;
      K.post(API.del, { id: id }).then(function (res) {
        WM.toast(res.message, res.ok ? 'ok' : 'danger');
        if (!res.ok) return;
        card.remove();
        S.items = S.items.filter(function (c) { return String(c.id) !== String(id); });
        updateHint();
      });
    });
  }

  document.getElementById('mc-cmd-new').addEventListener('click', function () {
    if (!grid.querySelector('.mccmd')) grid.innerHTML = '';
    var draft = { id: '', CommandName: '', Type: 0, Permissions: 0,
      Scopes: [{ KeyWord: '', Servers: [], EnableRegex: false }],
      TextOptions: { Text: '' }, PapiOptions: { Text: '' }, RunOptions: { Commands: [] } };
    var div = document.createElement('div');
    div.innerHTML = renderCard(draft);
    var el = div.firstChild;
    grid.insertBefore(el, grid.firstChild);
    el.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    updateHint();
  });

  /* ---------------- 搜索过滤 ---------------- */

  function applyFilter() {
    var kwEl = document.getElementById('mc-cmd-q');
    var kw = ((kwEl && kwEl.value) || '').trim().toLowerCase();
    var n = 0;
    Array.prototype.forEach.call(grid.querySelectorAll('.mccmd'), function (card) {
      var p = readCard(card);
      var hay = (p.CommandName + ' ' +
        p.Scopes.map(function (s) { return s.KeyWord; }).join(' ')).toLowerCase();
      var show = !kw || hay.indexOf(kw) >= 0;
      card.style.display = show ? '' : 'none';
      if (show) n++;
    });
    updateHint(kw ? n : null);
  }
  K.search('mc-cmd-q', function () { applyFilter(); }, 180);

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

  /* ---------------- 命令身份（自定义角色） ---------------- */

  function paintRoles() {
    var box = document.getElementById('mc-role-list');
    var list = roles();
    if (!list.length) {
      WM.emptyInto(box, '还没有自定义角色',
        '角色是一份 QQ 号名单，用在远程命令、群名片放行的「自定义角色」权限档上。', 'user-shield');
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
      intro: '角色就是一份 QQ 号名单。用在远程命令、群名片放行的「自定义角色」权限档上 —— ' +
             '比如只让几个管理在面板上跑某条命令。',
      fields: [
        { k: 'name', label: '角色名', value: role.name || '', placeholder: '例如：值班管理' },
        { k: 'members', label: 'QQ 号', type: 'textarea', rows: 4,
          value: (role.members || []).join('\n'),
          placeholder: '一行一个，也可以用逗号分隔', hint: '不在这个名单里的人用不了「自定义角色」档的功能' }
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
      body: '「' + K.esc(role.name || '') + '」会被删掉。用到这个角色的远程命令 / 群名片放行会变成谁都执行不了，' +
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
        "自定义命令", "群里发个关键词，面板把结果（或图片）发回群；直接在卡片上改，改完点卡片里的「保存」",
        actions=search_box('mc-cmd-q', '搜索命令…') +
                '<span class="hint" id="mc-cmd-hint"></span>' +
                '<button class="btn btn--sm btn--primary" id="mc-cmd-new" type="button">'
                '<svg class="ic ic-13"><use href="/static/icons.svg#i-plus"></use></svg>新建命令</button>'
    )
    body += '<style>%s</style>' % _CSS
    body += '<div id="mc-cmd-list" class="mccmd-grid">加载中…</div>'
    body += '<div style="margin-top:4px">' + card(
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
        "命令身份（自定义角色）", "一份 QQ 号名单，用在远程命令、群名片放行的「自定义角色」权限档上",
        icon="user-shield",
        actions='<button class="btn btn--sm" id="mc-role-new" type="button">'
                '<svg class="ic ic-13"><use href="/static/icons.svg#i-plus"></use></svg>新建角色</button>',
        body='<div id="mc-role-list" class="card-body tight">加载中…</div>',
    ) + '</div>'
    return '<div id="mc-root">%s</div>\n<script>%s</script>' % (body, _JS)
