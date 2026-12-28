"""
自定义命令页
============

在群里发一个关键词，面板去服务器上干活，把结果发回群（EasyBot 的 `dp/command.json`）。

页面照 EasyBot 命令管理的样子做：每条命令一张**就地编辑的卡片**（头部按类型着色，
文本 = 绿 / 指令 = 蓝 / PAPI = 橙）或列表行；顶部可在平铺 / 列表之间切换、搜索、
管理字体、保存数据和撤销。命令卡片上直接改，点右上角「保存数据」才落库：

  - 顶部 标签页 切类型（文本 / 指令 / PAPI），内容区跟着换
  - 「权限与触发器」折叠区：有权限的用户（四档）+ 各开关 + 触发关键词（每条关键词
    可单独配目标服务器，服务器用小芯片增删）
  - 多账号模式改为「多账号全部执行」开关：开 = 每个账号各跑一遍，关 = 只用第 1 个
  - 点右上角「排序」进入排序模式（默认关）：平铺拖卡片头部，列表拖行首手柄；
    顺序点「保存数据」时一起保存
  - 改过没保存的卡片头部亮「未保存」，右上角「保存数据」亮起，一次把所有改动的
    卡片逐条提交；刷新/重画前会先把 DOM 上的现状收回内存，重画不会冲掉没保存的编辑
  - 「撤销」列出本次打开页面后的改动记录，可撤销到指定步骤

权限档只开放四个：所有人、已绑定的用户、群主及群管理员、仅群主。自定义角色 /
仅面板管理员等旧档位不再出现在命令编辑器里 —— 远程命令、群名片放行还在用角色档，
但角色名单的增删不在这页（页面下方原来自带的那两块「匹配测试 / 自定义角色」
已于 3.9.x 应用户要求删除）。

命令的字段名照 EasyBot 原样（CommandName / Type / Scopes / RunOptions…），
迁移过来的数据能直接编辑保存回去。
"""

from ..kit import ICON, JS_KIT
from ..perm_common import PERM_OPTS_JS

_CSS = """
/* 每一列是独立的纵向流：展开一张卡只把它这一列下面的卡往下推，
   其他列和整行都不动。列数由脚本按可用宽度算，窄屏自动减列。 */
.mccmd-headleft { display: flex; align-items: center; gap: 14px; flex-wrap: wrap; min-width: 0; }
.mccmd-title h1 { font-size: 21px; letter-spacing: -.2px; }
.mccmd-title p { color: var(--muted); font-size: 13px; margin-top: 3px; }
.mccmd-viewtoggle { display: inline-flex; padding: 3px; gap: 2px; background: var(--surface-2);
  border: 1px solid var(--border-strong); border-radius: var(--r-sm); }
.mccmd-viewbtn { border: 0; background: none; padding: 5px 8px; border-radius: 5px; color: var(--muted);
  display: inline-flex; align-items: center; justify-content: center; cursor: pointer; }
.mccmd-viewbtn:hover { color: var(--text); }
.mccmd-viewbtn.on { background: var(--surface); color: var(--text); box-shadow: var(--sh-sm); }
.mccmd-search { width: 260px; flex: none; }
.mccmd-search .ic { flex: none; }
.mccmd-noresult { margin-top: 16px; text-align: center; color: var(--muted); font-size: 13px; }
.mccmd-grid { display: flex; align-items: flex-start; gap: 14px; }
.mccmd-col { flex: 1 1 0; min-width: 0; display: flex; flex-direction: column; gap: 14px; }
.mccmd-grid .mccmd { margin: 0; overflow: hidden; }
.mccmd-head { display: flex; align-items: center; gap: 8px; padding: 9px 12px; color: #fff; cursor: default; }
.mccmd-grid.sorting .mccmd-head { cursor: grab; }
.mccmd-grid.sorting .mccmd-head:active { cursor: grabbing; }
#mc-cmd-sort.on { color: var(--primary); border-color: var(--primary); background: var(--primary-soft); }
/* 保存数据：没改动走 .btn 默认灰底；有未保存改动时整块变绿 */
#mc-cmd-save.dirty { background: var(--ok); border-color: var(--ok); color: var(--primary-fg); }
#mc-cmd-save.dirty:hover { background: var(--ok); border-color: var(--ok); filter: brightness(.94); }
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
.mccmd.dragging { opacity: .42; }
.mccmd.dragover { outline: 2px dashed var(--primary); outline-offset: -2px; }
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
.mccmd-txt { flex: none; background: var(--primary-soft); color: var(--primary);
  border-radius: 5px; padding: 2px 5px; font-size: 10.5px; font-weight: 700;
  letter-spacing: .4px; }
.mccmd-scope { border: 1px solid var(--border); border-radius: var(--r-sm);
  padding: 8px; margin-bottom: 8px; }

/* 列表模式 */
.mccmd-listing { overflow-x: auto; }
.mccmd-lcard { overflow: hidden; min-width: 820px; }
.mccmd-lhead, .mccmd-lrow {
  display: grid; grid-template-columns: minmax(240px, 2.2fr) 110px 150px minmax(180px, 1.6fr) 84px;
  gap: 14px; align-items: center; padding: 10px 18px;
}
.mccmd-lhead { background: var(--surface-2); border-bottom: 1px solid var(--border);
  color: var(--muted); font-size: 12px; font-weight: 600; }
.mccmd-lrow { border-bottom: 1px solid var(--border); }
.mccmd-lrow:last-child { border-bottom: 0; }
.mccmd-lrow.dirty { background: color-mix(in srgb, var(--warn-soft) 40%, transparent); }
.mccmd-lrow.dragging { opacity: .42; }
.mccmd-lrow.dragover { outline: 2px dashed var(--primary); outline-offset: -2px; }
.mccmd-lhandle { display: none; flex: none; width: 20px; height: 24px; align-items: center;
  justify-content: center; color: var(--muted); cursor: grab; border-radius: 4px; }
.mccmd-lhandle:active { cursor: grabbing; }
.mccmd-listing.sorting .mccmd-lhandle { display: inline-flex; }
.mccmd-listing.sorting .mccmd-lhandle:hover { color: var(--text); background: var(--surface-2); }
.mccmd-lname { display: flex; align-items: center; gap: 9px; min-width: 0; }
.mccmd-lname .ic { width: 17px; height: 17px; flex: none; color: var(--muted); }
.mccmd-lname .input { width: 100%; min-width: 0; }
.mccmd-lkw { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; min-width: 0; }
.mccmd-kw { display: inline-flex; padding: 2px 7px; border-radius: 4px; background: var(--surface-2);
  border: 1px solid var(--border); color: var(--text); font-size: 11.5px; white-space: nowrap; }
.mccmd-lops { display: flex; justify-content: flex-end; gap: 3px; }
.mccmd-lop { border: 0; background: none; color: var(--muted); padding: 4px; cursor: pointer;
  display: inline-flex; border-radius: 4px; }
.mccmd-lop:hover { color: var(--text); background: var(--surface-2); }
.mccmd-lop.danger:hover { color: var(--danger); background: var(--danger-soft); }
.mccmd-muted { color: var(--subtle); font-size: 12px; }

/* 撤销弹窗 */
.mccmd-undo-row { display: flex; align-items: center; gap: 12px; padding: 10px 0;
  border-bottom: 1px solid var(--border); }
.mccmd-undo-row:last-child { border-bottom: 0; }
.mccmd-undo-main { flex: 1; min-width: 0; }
.mccmd-undo-label { font-size: 13px; }
.mccmd-undo-time { color: var(--muted); font-size: 11.5px; margin-top: 3px; }

/* 字体管理 */
.mccmd-font-info { display: flex; align-items: flex-start; gap: 10px; padding: 14px;
  border-radius: var(--r-sm); background: var(--info-soft); color: var(--info); font-size: 12.5px; }
.mccmd-font-info .ic { margin-top: 1px; flex: none; }
.mccmd-font-info b { display: block; margin-bottom: 4px; }
.mccmd-font-preview { margin-top: 14px; padding: 30px 18px; border: 1px solid var(--border);
  border-radius: var(--r-sm); background: var(--surface-2); text-align: center; }
.mccmd-font-sample { font-family: 'WMCommandFont', system-ui, "Microsoft YaHei", sans-serif;
  font-size: 22px; line-height: 1.7; color: var(--text); }
.mccmd-font-meta { color: var(--muted); font-size: 12px; margin-top: 10px; }
.mccmd-font-del { color: var(--danger); border-color: var(--danger); background: transparent; }
.mccmd-font-del:hover { background: var(--danger-soft); }
"""

_JS = r'''
(function () {
  'use strict';
''' + JS_KIT + r'''
  var root = document.getElementById('mc-root');
  if (!root) return;

  var API = {
    list:       '/api/mc/admin/commands',
    save:       '/api/mc/admin/commands/save',
    del:        '/api/mc/admin/commands/delete',
    dup:        '/api/mc/admin/commands/duplicate',
    reorder:    '/api/mc/admin/commands/reorder',
    font:       '/api/mc/admin/commands/font',
    fontUpload: '/api/mc/admin/commands/font/upload',
    fontDelete: '/api/mc/admin/commands/font/delete',
    fontFile:   '/api/mc/admin/commands/font/file'
  };

  var TYPE_BADGE = { 0: '文本', 1: '指令', 2: 'PAPI' };
  var TYPE_ICON = { 0: 'font', 1: 'terminal', 2: 'link' };
''' + PERM_OPTS_JS + r'''
  var FIELD_LABELS = {
    name: '命令名', text: '文本内容', papitext: 'PAPI 文本',
    img: '图片模式', papi: 'PAPI 解析', macc: '多账号全部执行', other: '允许指定他人'
  };

  var S = {
    data: null, items: [], view: 'tile', q: '', sortMode: false,
    history: [], orderDirty: false, listDirty: {}, editSnapshot: null
  };
  try {
    if (localStorage.getItem('wm-mccmd-view') === 'list') S.view = 'list';
  } catch (e) {}

  var grid = document.getElementById('mc-cmd-list');
  var noresult = document.getElementById('mc-cmd-noresult');
  var saveBtn = document.getElementById('mc-cmd-save');
  var undoBtn = document.getElementById('mc-cmd-undo');
  var sortBtn = document.getElementById('mc-cmd-sort');

  function clone(v) { return JSON.parse(JSON.stringify(v)); }
  function servers() { return (S.data && S.data.servers) || []; }
  function serverName(id) {
    var hit = null;
    servers().forEach(function (s) { if (String(s.id) === String(id)) hit = s.name; });
    return hit || id;
  }
  function permLabel(v) {
    var hit = '所有人';
    PERM_OPTS.forEach(function (o) { if (String(o.v) === String(v)) hit = o.label; });
    return hit;
  }
  function typeLabel(v) { return TYPE_BADGE[Number(v) || 0] || '?'; }
  function searchText(c) {
    var bits = [c.CommandName || ''];
    (c.Scopes || []).forEach(function (s) { bits.push((s || {}).KeyWord || ''); });
    bits.push(typeLabel(c.Type), permLabel(c.Permissions));
    return bits.join(' ').toLowerCase();
  }
  function updateHeaderCount() {
    var el = document.getElementById('mc-cmd-total');
    if (el) el.textContent = String(S.items.length);
  }
  function updateSaveBtn() {
    var tileDirty = S.view === 'tile' &&
      grid.querySelectorAll('.mccmd.dirty, .mccmd.newcard').length > 0;
    var listDirty = S.view === 'list' &&
      (Object.keys(S.listDirty).length > 0 ||
       S.items.some(function (c) { return !c.id; }));
    if (saveBtn) {
      var dirty = S.orderDirty || tileDirty || listDirty;
      saveBtn.disabled = !dirty;
      saveBtn.classList.toggle('dirty', dirty);
    }
  }
  function updateUndoBtn() {
    if (undoBtn) undoBtn.disabled = S.history.length === 0;
  }
  function updateViewButtons() {
    Array.prototype.forEach.call(document.querySelectorAll('[data-view]'), function (b) {
      b.classList.toggle('on', b.dataset.view === S.view);
    });
  }
  function applySortMode() {
    var on = S.sortMode;
    grid.classList.toggle('sorting', on);
    if (S.view === 'tile') {
      Array.prototype.forEach.call(grid.querySelectorAll('.mccmd-head'), function (h) {
        h.setAttribute('draggable', on ? 'true' : 'false');
        h.title = on ? '拖动卡片可排序' : '点右上角「排序」后可拖动';
      });
    } else {
      Array.prototype.forEach.call(grid.querySelectorAll('[data-lrow]'), function (row) {
        var h = row.querySelector('[data-list-drag]');
        if (h) {
          h.setAttribute('draggable', on ? 'true' : 'false');
          h.title = on ? '拖动整行排序' : '点右上角「排序」后可拖动';
        }
      });
    }
    if (sortBtn) {
      sortBtn.classList.toggle('on', on);
      sortBtn.setAttribute('aria-pressed', on ? 'true' : 'false');
      sortBtn.title = on ? '排序已开启，点击关闭拖动排序' : '开启拖动排序';
    }
  }
  function toggleSortMode() {
    S.sortMode = !S.sortMode;
    applySortMode();
    WM.toast(S.sortMode
      ? (S.view === 'tile' ? '排序模式已开启：拖动卡片头部调整顺序'
                           : '排序模式已开启：拖动行首手柄调整顺序')
      : '排序模式已关闭', 'info');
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
    return {
      id: card.dataset.cid || '',
      CommandName: (g('[data-f="name"]').value || '').trim(),
      Type: Number(card.dataset.type || 0),
      Permissions: Number(card.dataset.perm || 0),
      ImageMode: g('[data-f="img"]').checked,
      EnablePapi: g('[data-f="papi"]').checked,
      MultiAccountTip: g('[data-f="tip"]').checked,
      SpecifyOther: g('[data-f="other"]').checked,
      MultipleAccounts: g('[data-f="macc"]').checked ? 1 : 0,
      Scopes: scopes,
      TextOptions: { Text: g('[data-f="text"]').value },
      PapiOptions: { Text: g('[data-f="papitext"]').value },
      RunOptions: { Commands: lines.map(function (c) { return { Command: c }; }) }
    };
  }

  function normalizePayload(c) {
    var scopes = (c.Scopes || []).map(function (sc) {
      return {
        KeyWord: String((sc || {}).KeyWord || '').trim(),
        Servers: ((sc || {}).Servers || []).map(String),
        EnableRegex: !!(sc || {}).EnableRegex
      };
    }).filter(function (sc) { return !!sc.KeyWord; });
    var runs = (((c.RunOptions || {}).Commands) || []).map(function (item) {
      return { Command: String((item || {}).Command || '').trim() };
    }).filter(function (item) { return !!item.Command; });
    return {
      id: String(c.id || c.CommandId || ''),
      CommandName: String(c.CommandName || '').trim(),
      Type: Number(c.Type || 0),
      Permissions: Number(c.Permissions || 0),
      ImageMode: !!c.ImageMode,
      EnablePapi: !!c.EnablePapi,
      MultiAccountTip: c.MultiAccountTip == null ? true : !!c.MultiAccountTip,
      SpecifyOther: !!c.SpecifyOther,
      MultipleAccounts: Number(c.MultipleAccounts || 0) === 1 ? 1 : 0,
      Scopes: scopes,
      TextOptions: { Text: String((c.TextOptions || {}).Text || '') },
      PapiOptions: { Text: String((c.PapiOptions || {}).Text || '') },
      RunOptions: { Commands: runs }
    };
  }

  function cleanItem(item) {
    var x = clone(item);
    delete x.__dirty;
    return x;
  }

  /* DOM 上的卡片现状（含没保存的编辑），按视觉顺序返回 [{payload, el}]。
     每张卡带 data-order，列是按 index 轮流放的，不能直接按 DOM 顺序读 ——
     那样会变成「第 1 列全部 → 第 2 列全部」，重画后顺序会翻。 */
  function orderedCards() {
    return Array.prototype.slice.call(grid.querySelectorAll('.mccmd')).sort(function (a, b) {
      return (Number(a.dataset.order) || 0) - (Number(b.dataset.order) || 0);
    });
  }

  function collectDom() {
    return orderedCards().map(function (card) {
      var p = readCard(card);
      p.__dirty = card.classList.contains('dirty') || card.classList.contains('newcard');
      return { payload: p, el: card };
    });
  }

  function currentItems() {
    if (S.view === 'tile') {
      return collectDom().map(function (x) { return x.payload; });
    }
    return clone(S.items);
  }

  function snapshotItems() {
    var arr = S.view === 'tile'
      ? collectDom().map(function (x) { return x.payload; })
      : clone(S.items);
    return arr.map(cleanItem);
  }

  function markDirty(card) {
    card.classList.add('dirty');
    updateSaveBtn();
  }

  function markListDirty(item, row) {
    if (item.id) S.listDirty[item.id] = true;
    else item.__dirty = true;
    if (row) row.classList.add('dirty');
    updateSaveBtn();
  }

  function updateCount(card) {
    var el = card.querySelector('.mccmd-count');
    if (el) el.textContent = card.querySelectorAll('[data-scope]').length;
  }

  /* ---------------- 撤销记录 ----------------
     每条记录保存「这次改动之前」的完整快照；撤销某一步会恢复到那一步之前，
     同时丢掉该步及之后的记录。只存在当前页面内存里，刷新即清空。 */
  var HISTORY_MAX = 50;

  function recordHistory(label, before) {
    S.history.push({
      label: label,
      time: Date.now(),
      before: JSON.parse(JSON.stringify(before))
    });
    if (S.history.length > HISTORY_MAX) S.history.shift();
    updateUndoBtn();
  }

  function recordBefore(label) {
    var before = snapshotItems();
    recordHistory(label, before);
    return before;
  }

  function recordFieldChange(target) {
    var before = S.editSnapshot;
    S.editSnapshot = null;
    if (!before) return;
    var now = snapshotItems();
    if (JSON.stringify(cleanItem(before)) === JSON.stringify(now)) return;
    recordHistory(changeLabel(target), before);
  }

  function changeLabel(target) {
    var row = target.closest('[data-lrow]');
    var card = target.closest('.mccmd');
    var name = row ? String((S.items[Number(row.dataset.order)] || {}).CommandName || '未命名')
                   : cardName(card);
    var f = target.dataset.f, k = target.dataset.k, lf = target.dataset.listField;
    if (lf === 'type') return '修改「' + name + '」类型';
    if (lf === 'perm') return '修改「' + name + '」权限';
    if (lf === 'name') return '修改「' + name + '」命令名';
    if (k === 'kw') return '修改「' + name + '」触发关键词';
    if (k === 'regex') return '修改「' + name + '」关键词匹配方式';
    if (target.matches('[data-addsrv]')) return '给「' + name + '」添加服务器';
    return '修改「' + name + '」' + (FIELD_LABELS[f] || '设置');
  }

  /* ---------------- 分列布局 ----------------
     用若干独立的纵向列代替 CSS grid：展开一张卡时，只有它所在列的下方卡片
     跟着往下走，其他列和上方卡片完全不动。列数按容器宽度算，卡片最小约
     22rem），窗口变宽变窄时重新分列，但不会重建卡片，展开状态和不保存的
     编辑都保留。 */
  var COL_MIN = 352, COL_GAP = 14, _cols = 0;

  function columnCount() {
    var w = grid.clientWidth || grid.offsetWidth || 0;
    return Math.max(1, Math.floor((w + COL_GAP) / (COL_MIN + COL_GAP)));
  }

  function rebuildColumns(n) {
    var cols = [];
    grid.innerHTML = '';
    for (var i = 0; i < n; i++) {
      var col = document.createElement('div');
      col.className = 'mccmd-col';
      grid.appendChild(col);
      cols.push(col);
    }
    _cols = n;
    return cols;
  }

  function reflow() {
    if (S.view !== 'tile' || !grid.querySelector('.mccmd')) return;
    var n = columnCount();
    if (n === _cols) return;
    var cards = orderedCards();
    var cols = rebuildColumns(n);
    cards.forEach(function (card, i) { cols[i % n].appendChild(card); });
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
      var cur = S.view === 'tile' ? collectDom().map(function (x) { return x.payload; }) : S.items;
      cur.forEach(function (c) {
        var pid = String(c.id || '');
        if (pid && byId[pid]) { seen[pid] = 1; merged.push(Object.assign({}, byId[pid], c)); }
        else if (!pid) merged.push(c);
      });
      fresh.forEach(function (c) { if (!seen[String(c.id)]) merged.push(c); });
      S.items = merged;
      S.history = [];
      paint();
    });
  }

  /* only：这个开关只在哪些模式下显示，写成类型值的字符串（"01" = Type 0 和 1；
     不填 = 一直显示）。「执行时先解析 PAPI」和「提示多账号」共用一个格位：
     PAPI 模式本来就要解析，那个开关在那儿没有意义，所以只在另外两种模式出现，
     PAPI 模式下换成提示开关。切换类型时由 setType 重新算显隐。 */
  function sw(f, label, on, title, only, curType) {
    var hidden = only && only.indexOf(curType) < 0;
    return '<div class="row between items-center"' +
      (only ? ' data-only="' + only + '"' : '') + (hidden ? ' hidden' : '') + '>' +
      '<div class="text-sm"' + (title ? ' title="' + K.esc(title) + '"' : '') + '>' +
        K.esc(label) + '</div>' +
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

  function renderCard(c, order) {
    var type = String(c.Type == null ? 0 : c.Type);
    var perm = String(c.Permissions == null ? 0 : c.Permissions);
    var macc = String(c.MultipleAccounts == null ? 0 : c.MultipleAccounts) === '1';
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

    return '<div class="card mccmd' + (c.id ? '' : ' newcard') + (dirty ? ' dirty' : '') + '"' +
      ' data-order="' + (order == null ? 0 : order) + '"' +
      ' data-cid="' + K.esc(c.id || '') + '" data-type="' + type + '" data-perm="' + K.esc(perm) + '"' +
      ' data-search="' + K.esc(searchText(c)) + '">' +
      '<div class="mccmd-head t' + type + '" draggable="false">' +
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
        '<div data-tpane="0"' + (type === '0' ? '' : ' hidden') + '>' +
          '<textarea class="input" data-f="text" rows="4" placeholder="要回复的文本，可以用变量">' +
            K.esc((c.TextOptions || {}).Text || '') + '</textarea></div>' +
        '<div data-tpane="1"' + (type === '1' ? '' : ' hidden') + '>' +
          '<div data-f="runs">' + (runs.length ? runs.map(lineHtml).join('') : lineHtml('')) + '</div>' +
          '<button class="mccmd-addline" data-addline type="button">+ 添加命令</button></div>' +
        '<div data-tpane="2"' + (type === '2' ? '' : ' hidden') + '>' +
          '<textarea class="input" data-f="papitext" rows="4" ' +
            'placeholder="例如：风月小镇#server服务器(%server_online%/%server_max_players%)：%playerlist_players_list%">' +
            K.esc((c.PapiOptions || {}).Text || '') + '</textarea></div>' +
        '<button class="mccmd-fold' + (open ? ' open' : '') + '" data-fold type="button">' +
          '<span class="arr">' + K.icon('chevron-right') + '</span>权限与触发器' +
          '<span class="mccmd-count">' + scopes.length + '</span></button>' +
        '<div class="mccmd-foldbody"' + (open ? '' : ' hidden') + '>' +
          '<div class="mccmd-sec"><label class="mccmd-lab">有权限的用户</label>' +
            '<div class="segmented mccmd-perms">' + perms + '</div></div>' +
          '<div class="mccmd-sec grid cols-2" style="gap:10px 18px">' +
            sw('img', '图片模式', c.ImageMode) +
            /* 「执行时先解析 PAPI」只在另外两种模式显示 —— PAPI 模式本来就要解析，
               那个开关在那儿没有意义。它在 DOM 里排在「提示多账号」前面，隐藏后
               提示开关正好落进它原来那个格位。 */
            sw('papi', '执行时先解析 PAPI', c.EnablePapi, '', '01', type) +
            sw('tip', '提示多账号', c.MultiAccountTip == null ? true : !!c.MultiAccountTip,
               '关闭后不再追加「输入 xxx 2 查看其他账号」那句提示', '2', type) +
            sw('macc', '多账号全部执行', macc,
               '开启后每个绑定账号各执行一次；关闭时只使用第 1 个账号') +
            sw('other', '允许指定他人', c.SpecifyOther) +
          '</div>' +
          '<div class="mccmd-sec">' +
            '<div class="row between items-center">' +
              '<label class="mccmd-lab" style="margin:0">触发关键词</label>' +
              '<button class="btn btn--sm btn--ghost" data-addscope type="button">' +
                K.icon('plus') + '加一个</button></div>' +
            '<div data-scopes>' + scopes.map(scopeHtml).join('') + '</div>' +
          '</div>' +
        '</div>' +
      '</div>' +
    '</div>';
  }

  function listRow(c, idx) {
    var type = String(c.Type == null ? 0 : c.Type);
    var perm = String(c.Permissions == null ? 0 : c.Permissions);
    var kws = (c.Scopes || []).map(function (s) { return String((s || {}).KeyWord || ''); })
      .filter(Boolean);
    var chips = kws.slice(0, 3).map(function (k) {
      return '<span class="mccmd-kw">' + K.esc(k) + '</span>';
    }).join('');
    if (kws.length > 3) chips += '<span class="mccmd-kw">+' + (kws.length - 3) + '</span>';
    if (!chips) chips = '<span class="mccmd-muted">—</span>';

    var typeOpts = [0, 1, 2].map(function (t) {
      return '<option value="' + t + '"' + (String(t) === type ? ' selected' : '') + '>' +
        TYPE_BADGE[t] + '</option>';
    }).join('');
    var permOpts = PERM_OPTS.map(function (o) {
      return '<option value="' + o.v + '"' + (o.v === perm ? ' selected' : '') + '>' +
        o.label + '</option>';
    }).join('');

    return '<div class="mccmd-lrow' + (c.__dirty ? ' dirty' : '') + '" data-lrow="1"' +
      ' data-order="' + idx + '" data-cid="' + K.esc(c.id || '') + '"' +
      ' data-search="' + K.esc(searchText(c)) + '">' +
      '<div class="mccmd-lname">' +
        '<span class="mccmd-lhandle" data-list-drag title="">' + K.icon('bars') + '</span>' +
        K.icon(TYPE_ICON[type] || 'magic') +
        '<input class="input input--sm" data-list-field="name" value="' + K.esc(c.CommandName || '') + '" ' +
          'placeholder="命令名（必填）"></div>' +
      '<select class="input input--sm" data-list-field="type">' + typeOpts + '</select>' +
      '<select class="input input--sm" data-list-field="perm">' + permOpts + '</select>' +
      '<div class="mccmd-lkw">' + chips + '</div>' +
      '<div class="mccmd-lops">' +
        '<button type="button" class="mccmd-lop" data-list-edit title="编辑">' + K.icon('edit') + '</button>' +
        '<button type="button" class="mccmd-lop danger" data-list-del title="删除">' + K.icon('trash-o') + '</button>' +
      '</div></div>';
  }

  function paintTile() {
    var n = columnCount();
    var cols = rebuildColumns(n);
    S.items.forEach(function (c, i) {
      var div = document.createElement('div');
      div.innerHTML = renderCard(c, i);
      cols[i % n].appendChild(div.firstChild);
    });
  }

  function paintList() {
    var rows = S.items.map(listRow).join('');
    grid.innerHTML = '<div class="card mccmd-lcard">' +
      '<div class="mccmd-lhead"><div>命令列表</div><div>类型</div><div>权限</div>' +
      '<div>触发关键词</div><div style="text-align:right">操作</div></div>' +
      rows + '</div>';
  }

  function applySearch() {
    var q = String(S.q || '').trim().toLowerCase();
    var nodes = grid.querySelectorAll('[data-search]');
    var any = false;
    Array.prototype.forEach.call(nodes, function (el) {
      var hit = !q || String(el.dataset.search || '').indexOf(q) >= 0;
      el.style.display = hit ? '' : 'none';
      if (hit) any = true;
    });
    if (noresult) noresult.hidden = !(S.items.length && !any && q);
  }

  function paint() {
    grid.className = S.view === 'list' ? 'mccmd-listing' : 'mccmd-grid';
    if (!S.items.length) {
      grid.innerHTML = '';
      _cols = 0;
      WM.emptyInto(grid, '还没有自定义命令',
        '点右上角「新建命令」加一条：给个关键词，选好服务器，群里发关键词就会执行。', 'magic');
      if (noresult) noresult.hidden = true;
    } else if (S.view === 'list') {
      paintList();
      applySearch();
    } else {
      paintTile();
      applySearch();
    }
    S.editSnapshot = null;
    updateHeaderCount();
    updateSaveBtn();
    updateUndoBtn();
    updateViewButtons();
    applySortMode();
  }

  /* ---------------- 视图 ---------------- */

  function setView(v) {
    if (v !== 'tile' && v !== 'list') return;
    if (v === S.view) { applySearch(); return; }
    var items = currentItems();
    if (S.view === 'list') {
      items.forEach(function (c) {
        if (!c.id || S.listDirty[c.id]) c.__dirty = true;
      });
      S.listDirty = {};
    }
    S.items = items;
    S.view = v;
    if (v === 'list') {
      /* 从平铺带过来的未保存卡：列表模式只认 listDirty，补登记一遍。 */
      S.listDirty = {};
      S.items.forEach(function (c) {
        if (!c.id || c.__dirty) {
          c.__dirty = true;
          if (c.id) S.listDirty[c.id] = true;
        }
      });
    }
    try { localStorage.setItem('wm-mccmd-view', v); } catch (e) {}
    paint();
  }

  function openCardAt(order) {
    setView('tile');
    setTimeout(function () {
      var card = grid.querySelector('.mccmd[data-order="' + order + '"]');
      if (!card) return;
      var fold = card.querySelector('[data-fold]');
      if (fold && !fold.classList.contains('open')) fold.click();
      card.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }, 0);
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
    /* 共用格位的两个开关：PAPI 模式显示「提示多账号」，另外两种显示「执行时先解析
       PAPI」。只是前端换脸，EnablePapi 的值原样留着，切回去还在。 */
    Array.prototype.forEach.call(card.querySelectorAll('[data-only]'), function (el) {
      el.hidden = el.dataset.only.indexOf(v) < 0;
    });
    markDirty(card);
  }

  function setPerm(card, btn) {
    card.dataset.perm = btn.dataset.p;
    Array.prototype.forEach.call(card.querySelectorAll('[data-p]'), function (b) {
      b.classList.toggle('on', b === btn);
    });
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

  function cardName(card) {
    if (!card) return '未命名';
    var el = card.querySelector('[data-f="name"]');
    return (el && el.value.trim()) || '未命名';
  }

  grid.addEventListener('click', function (e) {
    var listRowEl = e.target.closest('[data-lrow]');
    if (listRowEl) {
      var idx = Number(listRowEl.dataset.order);
      if (e.target.closest('[data-list-edit]')) { openCardAt(idx); return; }
      if (e.target.closest('[data-list-del]')) { delItem(idx); return; }
      return;
    }

    var card = e.target.closest('.mccmd');
    if (!card) return;

    var tab = e.target.closest('[data-tab]');
    if (tab) {
      recordBefore('切换「' + cardName(card) + '」类型');
      setType(card, tab.dataset.tab);
      return;
    }

    var p = e.target.closest('[data-p]');
    if (p) {
      recordBefore('修改「' + cardName(card) + '」权限');
      setPerm(card, p);
      return;
    }

    if (e.target.closest('[data-fold]')) {
      var fbtn = card.querySelector('[data-fold]');
      fbtn.classList.toggle('open');
      card.querySelector('.mccmd-foldbody').hidden = !fbtn.classList.contains('open');
      return;
    }

    if (e.target.closest('[data-addline]')) {
      recordBefore('给「' + cardName(card) + '」添加命令');
      var runs = card.querySelector('[data-f="runs"]');
      var d1 = document.createElement('div');
      d1.innerHTML = lineHtml('');
      runs.appendChild(d1.firstChild);
      markDirty(card);
      return;
    }
    var rmline = e.target.closest('[data-rmline]');
    if (rmline) {
      recordBefore('删除「' + cardName(card) + '」的一条命令');
      rmline.closest('.mccmd-line').remove();
      markDirty(card);
      return;
    }

    if (e.target.closest('[data-addscope]')) {
      recordBefore('给「' + cardName(card) + '」添加触发关键词');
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
      recordBefore('删除「' + cardName(card) + '」的触发关键词');
      drop.closest('[data-scope]').remove();
      updateCount(card);
      markDirty(card);
      return;
    }
    var unsrv = e.target.closest('[data-unsrv]');
    if (unsrv) {
      recordBefore('给「' + cardName(card) + '」移除服务器');
      mutateScopeServers(card, unsrv.closest('[data-scope]'), unsrv.dataset.unsrv, false);
      return;
    }

    var dup = e.target.closest('[data-dup]');
    if (dup) { dupCard(card, dup); return; }

    var del = e.target.closest('[data-del]');
    if (del) { delCard(card); return; }
  });

  grid.addEventListener('change', function (e) {
    var listRowEl = e.target.closest('[data-lrow]');
    if (listRowEl) {
      var item = S.items[Number(listRowEl.dataset.order)];
      if (!item) return;
      var lf = e.target.dataset.listField;
      if (lf === 'name') item.CommandName = e.target.value;
      if (lf === 'type') item.Type = Number(e.target.value || 0);
      if (lf === 'perm') item.Permissions = Number(e.target.value || 0);
      listRowEl.dataset.search = searchText(item);
      markListDirty(item, listRowEl);
      recordFieldChange(e.target);
      applySearch();
      return;
    }

    var card = e.target.closest('.mccmd');
    if (!card) return;
    var sel = e.target.closest('[data-addsrv]');
    if (sel && sel.value) {
      var before = S.editSnapshot || snapshotItems();
      mutateScopeServers(card, sel.closest('[data-scope]'), sel.value, true);
      recordHistory('给「' + cardName(card) + '」添加服务器', before);
      S.editSnapshot = null;
      return;
    }
    markDirty(card);
    recordFieldChange(e.target);
    applySearch();
  });

  grid.addEventListener('input', function (e) {
    var listRowEl = e.target.closest('[data-lrow]');
    if (listRowEl && e.target.dataset.listField === 'name') {
      var item = S.items[Number(listRowEl.dataset.order)];
      if (item) {
        item.CommandName = e.target.value;
        listRowEl.dataset.search = searchText(item);
        markListDirty(item, listRowEl);
      }
      return;
    }
    var card = e.target.closest('.mccmd');
    if (card) markDirty(card);
  });

  /* 拖动排序：排序模式开启后，平铺拖卡片头部，列表拖行首手柄。
     落点按「目标行/卡的上半 = 插到它前面，下半 = 插到它后面」算，
     from/to 都从同一份有序数组里取，往前拖和往后拖走的是同一套插入逻辑。 */
  var dragEl = null;
  function dragSelector() { return S.view === 'tile' ? '.mccmd' : '[data-lrow]'; }
  function orderedListRows() {
    return Array.prototype.slice.call(grid.querySelectorAll('[data-lrow]')).sort(function (a, b) {
      return (Number(a.dataset.order) || 0) - (Number(b.dataset.order) || 0);
    });
  }
  function moveAt(arr, from, to, after) {
    var insertAt = to + (after ? 1 : 0);
    var moved = arr.splice(from, 1)[0];
    if (from < insertAt) insertAt--;
    arr.splice(insertAt, 0, moved);
    return arr;
  }
  grid.addEventListener('dragstart', function (e) {
    var el = S.view === 'tile' ? e.target.closest('.mccmd') : e.target.closest('[data-lrow]');
    var ok = false;
    if (el && S.sortMode) {
      ok = S.view === 'tile'
        ? !!e.target.closest('.mccmd-head') && !e.target.closest('button')
        : !!e.target.closest('[data-list-drag]');
    }
    if (!ok) { e.preventDefault(); return; }
    dragEl = el;
    el.classList.add('dragging');
    try {
      e.dataTransfer.effectAllowed = 'move';
      e.dataTransfer.setData('text/plain', '');
    } catch (err) {}
  });
  grid.addEventListener('dragend', function () {
    if (dragEl) dragEl.classList.remove('dragging');
    dragEl = null;
    Array.prototype.forEach.call(grid.querySelectorAll('.dragover'), function (el) {
      el.classList.remove('dragover');
    });
  });
  grid.addEventListener('dragover', function (e) {
    if (!dragEl) return;
    var el = e.target.closest(dragSelector());
    if (!el || el === dragEl) return;
    e.preventDefault();
    el.classList.add('dragover');
  });
  grid.addEventListener('dragleave', function (e) {
    var el = e.target.closest(dragSelector());
    if (el) el.classList.remove('dragover');
  });
  grid.addEventListener('drop', function (e) {
    var target = e.target.closest(dragSelector());
    if (!dragEl || !target || target === dragEl) return;
    e.preventDefault();
    var before = snapshotItems();
    var els, arr, from, to;
    if (S.view === 'tile') {
      var dom = collectDom();
      els = dom.map(function (x) { return x.el; });
      arr = dom.map(function (x) { return x.payload; });
    } else {
      els = orderedListRows();
      arr = S.items.slice();
    }
    from = els.indexOf(dragEl);
    to = els.indexOf(target);
    if (from < 0 || to < 0) return;
    var rect = target.getBoundingClientRect();
    var after = e.clientY > rect.top + rect.height / 2;
    var movedItem = arr[from];
    S.items = moveAt(arr, from, to, after);
    S.orderDirty = true;
    paint();
    recordHistory('拖动「' + String((movedItem || {}).CommandName || '未命名') + '」排序', before);
    WM.toast('排序已调整，点「保存数据」生效', 'info');
  });

  /* 输入框的改动记录：pointerdown / focusin 先存改动前的快照。
     这两个挂在 document 上，不跟 #content-container 的 innerHTML 一起消失。以前
     没人摘：切去别的 MC 页面后它们还活着，而所有 MC 页面的根节点都叫 mc-root，
     `closest('#mc-root')` 照样命中 —— 每进一次本页就多挂一对，在别的页面上点输入框
     还会白跑一遍 snapshotItems()。用具名函数 + WM.onPageCleanup 在换页时摘掉。 */
  function onEditPointerDown(e) {
    if (!e.target.closest('#mc-root')) return;
    if (e.target.matches('input,textarea,select')) S.editSnapshot = snapshotItems();
  }
  function onEditFocusIn(e) {
    if (!e.target.closest('#mc-root')) return;
    if (!S.editSnapshot && e.target.matches('input,textarea,select')) {
      S.editSnapshot = snapshotItems();
    }
  }
  document.addEventListener('pointerdown', onEditPointerDown, true);
  document.addEventListener('focusin', onEditFocusIn);

  /* ---------------- 保存 / 复制 / 删除 / 新建 ---------------- */

  function validatePayload(p) {
    if (!p.CommandName) return '命令名不能为空';
    if (!p.Scopes.length) return '至少要填一个关键词';
    if (p.Type === 1 && !p.RunOptions.Commands.length) return '类型是「执行命令」，至少写一条命令';
    if (p.Type === 2 && !p.PapiOptions.Text.trim()) return '类型是「解析 PAPI 变量」，PAPI 文本不能为空';
    if (p.Type !== 0 && !p.Scopes.some(function (s) { return s.Servers.length; }))
      return '执行类命令至少要给一个关键词选服务器';
    return '';
  }

  function persistOrder() {
    var ids = S.items.map(function (c) { return String(c.id || ''); }).filter(Boolean);
    if (!ids.length) { S.orderDirty = false; return Promise.resolve(); }
    return K.post(API.reorder, { ids: ids }).then(function (res) {
      if (!res.ok) throw new Error(res.message || '保存排序失败');
      S.orderDirty = false;
    });
  }

  /* 全局保存：平铺模式收 DOM、列表模式收 listDirty；先整体验证，一条不合法就整批不动。 */
  function saveAll(btn) {
    var jobs = [];
    try {
      if (S.view === 'tile') {
        S.items = currentItems();
        var cards = orderedCards();
        cards.forEach(function (card, index) {
          if (!card.classList.contains('dirty') && !card.classList.contains('newcard')) return;
          var p = readCard(card);
          var err = validatePayload(p);
          if (err) throw new Error('「' + (p.CommandName || '未命名') + '」' + err);
          jobs.push({ card: card, payload: p, order: index });
        });
      } else {
        S.items.forEach(function (item, index) {
          if (item.id && !S.listDirty[String(item.id)]) return;
          var p = normalizePayload(item);
          var err = validatePayload(p);
          if (err) throw new Error('「' + (p.CommandName || '未命名') + '」' + err);
          jobs.push({ item: item, payload: p, order: index });
        });
      }
    } catch (err) {
      WM.toast((err && err.message) || '有命令没填完整', 'danger');
      return;
    }

    if (!jobs.length && !S.orderDirty) return;
    /* 不用 K.run：WM.busy 的 restore 会恢复「点之前」的 disabled 状态，
       保存成功后按钮本应继续保持禁用，会被它重新点亮。这里自己收尾。 */
    var restore = btn ? WM.busy(btn) : function () {};
    Promise.resolve().then(function () {
      var idx = 0;
      var savedCount = 0;
      function next() {
        if (idx >= jobs.length) return Promise.resolve();
        var job = jobs[idx];
        return K.post(API.save, job.payload).then(function (res) {
          if (!res.ok) throw new Error(res.message || '保存失败');
          var saved = res.data.item || {};
          saved.id = saved.id || saved.CommandId || job.payload.id;
          S.items[job.order] = saved;
          if (job.card) {
            var div = document.createElement('div');
            div.innerHTML = renderCard(saved, job.order);
            job.card.replaceWith(div.firstChild);
          }
          savedCount++;
          idx++;
          return next();
        });
      }
      return next().then(function () {
        if (S.orderDirty) return persistOrder();
      }).then(function () {
        if (S.view === 'tile') S.items = currentItems();
        S.listDirty = {};
        S.items.forEach(function (c) { delete c.__dirty; });
        if (S.view === 'list') paint();
        var msg = [];
        if (savedCount) msg.push('已保存 ' + savedCount + ' 条命令');
        if (msg.length) WM.toast(msg.join('，'), 'ok');
        else WM.toast('排序已保存', 'ok');
      });
    }).catch(function (err) {
      WM.toast((err && err.message) || '保存失败', 'danger');
    }).then(function () {
      restore();
      updateSaveBtn();
    });
  }
  saveBtn.addEventListener('click', function () { saveAll(this); });

  function dupCard(card, btn) {
    var id = card.dataset.cid;
    if (!id) { WM.toast('先保存这条命令，再复制', 'danger'); return; }
    var name = cardName(card);
    var before = snapshotItems();
    K.run(btn, function () {
      return K.post(API.dup, { id: id }).then(function (res) {
        WM.toast(res.message, res.ok ? 'ok' : 'danger');
        if (!res.ok) return;
        var saved = res.data.item || {};
        saved.id = saved.id || saved.CommandId;
        S.items = currentItems();
        S.items.push(saved);
        S.orderDirty = true;
        paint();
        recordHistory('复制「' + name + '」', before);
      });
    });
  }

  function delItem(index) {
    var item = S.items[index];
    if (!item) return;
    var name = item.CommandName || '未命名';
    WM.confirm({
      title: '删除命令',
      body: '「' + name + '」会被删掉，群里发它的关键词不再有反应。',
      okText: '删除', danger: true
    }).then(function (yes) {
      if (!yes) return;
      var before = snapshotItems();
      if (!item.id) {
        S.items.splice(index, 1);
        S.orderDirty = true;
        recordHistory('删除「' + name + '」', before);
        paint();
        return;
      }
      K.post(API.del, { id: item.id }).then(function (res) {
        WM.toast(res.message, res.ok ? 'ok' : 'danger');
        if (!res.ok) return;
        S.items.splice(index, 1);
        S.orderDirty = true;
        recordHistory('删除「' + name + '」', before);
        paint();
      });
    });
  }

  function delCard(card) {
    var index = Number(card.dataset.order);
    if (S.view === 'tile') {
      S.items = currentItems();
    }
    delItem(index);
  }

  function newCard() {
    if (S.view === 'list') setView('tile');
    var before = snapshotItems();
    var draft = { id: '', CommandName: '', Type: 0, Permissions: 0,
      ImageMode: false, EnablePapi: false, MultiAccountTip: true,
      MultipleAccounts: 0, SpecifyOther: false,
      Scopes: [{ KeyWord: '', Servers: [], EnableRegex: false }],
      TextOptions: { Text: '' }, PapiOptions: { Text: '' }, RunOptions: { Commands: [] } };
    S.items = currentItems();
    S.items.push(draft);
    S.orderDirty = true;
    paint();
    recordHistory('新建命令', before);
    setTimeout(function () {
      var cards = orderedCards();
      var last = cards[cards.length - 1];
      if (last) {
        var fold = last.querySelector('[data-fold]');
        if (fold && !fold.classList.contains('open')) fold.click();
        last.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        var input = last.querySelector('[data-f="name"]');
        if (input) input.focus();
      }
    }, 30);
  }
  document.getElementById('mc-cmd-new').addEventListener('click', newCard);

  /* ---------------- 撤销 ---------------- */

  function openUndo() {
    if (!S.history.length) { WM.toast('还没有可撤销的改动', 'info'); return; }
    var rows = [];
    for (var i = S.history.length - 1; i >= 0; i--) {
      var h = S.history[i];
      var time = new Date(h.time);
      var hh = ('0' + time.getHours()).slice(-2) + ':' +
               ('0' + time.getMinutes()).slice(-2) + ':' +
               ('0' + time.getSeconds()).slice(-2);
      rows.push('<div class="mccmd-undo-row"><div class="mccmd-undo-main">' +
        '<div class="mccmd-undo-label">' + K.esc(h.label) + '</div>' +
        '<div class="mccmd-undo-time">' + hh + '</div></div>' +
        '<button class="btn btn--sm" type="button" data-undo="' + i + '">撤销到这一步</button></div>');
    }
    var m = WM.modal({
      title: '撤销改动', icon: 'undo',
      // bodyHtml：HTML 列表；每行的 h.label（含命令名，来自后端）上面已经 K.esc 过
      bodyHtml: '<div class="mccmd-undo-list">' + rows.join('') + '</div>'
    });
    m.el.addEventListener('click', function (e) {
      var b = e.target.closest('[data-undo]');
      if (!b) return;
      var idx = Number(b.dataset.undo);
      m.close();
      applyUndo(idx);
    });
  }

  function applyUndo(index) {
    var entry = S.history[index];
    if (!entry) return;
    S.items = clone(entry.before).map(function (c) { c.__dirty = true; return c; });
    S.history = S.history.slice(0, index);
    S.listDirty = {};
    if (S.view === 'list') {
      S.items.forEach(function (c) { if (c.id) S.listDirty[c.id] = true; });
    }
    S.orderDirty = true;
    paint();
    WM.toast('已撤销：' + entry.label, 'ok');
  }
  undoBtn.addEventListener('click', openUndo);

  /* ---------------- 字体管理 ---------------- */

  function fontFormat(ext) {
    return { ttf: 'truetype', otf: 'opentype', woff: 'woff', woff2: 'woff2' }[ext] || 'truetype';
  }
  function fmtSize(n) {
    n = Number(n) || 0;
    if (n >= 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + ' MB';
    return Math.max(1, Math.round(n / 1024)) + ' KB';
  }

  function openFonts() {
    K.get(API.font).then(function (res) {
      if (!res.ok) { WM.toast(res.message || '读取字体失败', 'danger'); return; }
      var font = res.data.font || null;
      var body = '<div class="mccmd-font-info">' + K.icon('info-circle', 'ic-18') +
        '<div><b>关于字体</b>图片模式需要服务器端安装字体文件才能正常绘制文本。</div></div>' +
        '<div class="mccmd-font-preview"><style id="mc-font-face"></style>' +
        '<div class="mccmd-font-sample" id="mc-font-sample">你好，世界<br>' +
        'Hello World 1234567890<br>!@#$%^&amp;*()_+~</div></div>' +
        '<div class="mccmd-font-meta" id="mc-font-meta"></div>' +
        '<input type="file" id="mc-font-file" accept=".ttf,.otf" hidden>';
      var footer = '<button class="btn btn--sm" type="button" id="mc-font-upload">' +
        K.icon('upload') + '上传自定义字体 (.ttf)</button><span class="grow"></span>' +
        '<button class="btn btn--sm mccmd-font-del" type="button" id="mc-font-del">' +
        K.icon('trash-o') + '删除当前字体</button>';
      // bodyHtml：静态模板；字体名 / 大小走下面的 meta.textContent，不进 innerHTML
      var m = WM.modal({ title: '命令图片模式字体管理', icon: 'font', bodyHtml: body, footer: footer });
      var style = m.el.querySelector('#mc-font-face');
      var meta = m.el.querySelector('#mc-font-meta');
      var del = m.el.querySelector('#mc-font-del');
      var up = m.el.querySelector('#mc-font-upload');
      var file = m.el.querySelector('#mc-font-file');

      function apply(f) {
        if (!f) {
          style.textContent = '';
          meta.textContent = '当前使用系统字体。';
          del.disabled = true;
          return;
        }
        style.textContent = "@font-face { font-family: 'WMCommandFont'; src: url('" +
          API.fontFile + '?v=' + encodeURIComponent(f.uploaded_at || Date.now()) +
          "') format('" + fontFormat(f.ext) + "'); font-display: swap; }";
        meta.textContent = '当前字体：' + f.name + '（' + fmtSize(f.size) + '）';
        del.disabled = false;
      }
      apply(font);

      up.addEventListener('click', function () { file.click(); });
      file.addEventListener('change', function () {
        var f = file.files && file.files[0];
        if (!f) return;
        var fd = new FormData();
        fd.append('file', f);
        var restore = WM.busy(up, '上传中');
        WM.fetchJSON(API.fontUpload, { method: 'POST', form: fd }).then(function (r) {
          restore();
          if (!r.ok) { WM.toast(r.message || '上传失败', 'danger'); return; }
          apply(r.data.font || null);
          file.value = '';
          WM.toast('字体已上传', 'ok');
        });
      });
      del.addEventListener('click', function () {
        WM.confirm({
          title: '删除当前字体',
          body: '删除后命令图片会改用系统字体，已生成的图不受影响。',
          okText: '删除', danger: true
        }).then(function (yes) {
          if (!yes) return;
          K.post(API.fontDelete, {}).then(function (r) {
            WM.toast(r.message, r.ok ? 'ok' : 'danger');
            if (r.ok) apply(null);
          });
        });
      });
    });
  }
  document.getElementById('mc-cmd-font').addEventListener('click', openFonts);
  if (sortBtn) sortBtn.addEventListener('click', toggleSortMode);

  /* ---------------- 搜索 / 视图切换 / 页面生命周期 ---------------- */

  var qInput = document.getElementById('mc-cmd-q');
  if (qInput) qInput.addEventListener('input', function () {
    S.q = this.value;
    applySearch();
  });
  root.addEventListener('click', function (e) {
    var b = e.target.closest('[data-view]');
    if (b) { setView(b.dataset.view); }
  });

  /* 尺寸变化 → 重排。ResizeObserver 盯的是 grid 这个**本页的**元素：不 disconnect
     的话它跟 observer 对象一起活到进程结束（页面切走后 grid 已经不在 DOM 里，
     回调不会再触发，但引用链一直挂着整页的 S.items）；退路 window.resize 则是
     真的会在别的页面上继续触发 reflow。两种都登记到换页清理里。 */
  var gridObserver = null;
  if (window.ResizeObserver) {
    gridObserver = new ResizeObserver(reflow);
    gridObserver.observe(grid);
  } else {
    window.addEventListener('resize', reflow);
  }

  WM.onPageCleanup(function () {
    document.removeEventListener('pointerdown', onEditPointerDown, true);
    document.removeEventListener('focusin', onEditFocusIn);
    if (gridObserver) { gridObserver.disconnect(); gridObserver = null; }
    else window.removeEventListener('resize', reflow);
  });

  load();
})();
'''


def get_html() -> str:
    view_btns = (
        '<button class="mccmd-viewbtn on" type="button" data-view="tile" '
        'title="平铺模式" aria-label="平铺模式">' + ICON("th-large") + '</button>'
        '<button class="mccmd-viewbtn" type="button" data-view="list" '
        'title="列表模式" aria-label="列表模式">' + ICON("list") + '</button>'
    )
    actions = (
        '<button class="btn btn--sm" id="mc-cmd-sort" type="button" '
        'title="开启拖动排序" aria-pressed="false">'
        + ICON("bars") + '排序</button>'
        '<button class="btn btn--sm" id="mc-cmd-font" type="button">'
        + ICON("font") + '字体管理</button>'
        '<button class="btn btn--sm" id="mc-cmd-undo" type="button" disabled>'
        + ICON("undo") + '撤销</button>'
        '<button class="btn btn--sm" id="mc-cmd-save" type="button" disabled>'
        + ICON("save") + '保存数据</button>'
        '<button class="btn btn--sm btn--primary" id="mc-cmd-new" type="button">'
        + ICON("plus") + '新建命令</button>'
    )
    body = (
        '<div class="page-head mccmd-pagehead">'
        '<div class="mccmd-headleft"><div class="mccmd-title"><h1>自定义命令</h1>'
        '<p>全部命令：<span id="mc-cmd-total">0</span></p></div>'
        '<div class="mccmd-viewtoggle" role="group" aria-label="视图切换">' + view_btns + '</div>'
        '<div class="search mccmd-search">' + ICON("search") +
        '<input id="mc-cmd-q" type="search" placeholder="搜索命令…" autocomplete="off"></div>'
        '</div><div class="actions">' + actions + '</div></div>'
    )
    body += '<style>%s</style>' % _CSS
    body += '<div id="mc-cmd-list" class="mccmd-grid">加载中…</div>'
    body += '<div id="mc-cmd-noresult" class="mccmd-noresult" hidden>没有匹配的命令</div>'
    return '<div id="mc-root">%s</div>\n<script>%s</script>' % (body, _JS)
