"""漂流瓶管理页 —— 查看、编辑、删除池中的漂流瓶。"""


def _get_bottles_html():
    return '''
<div class="page-head">
  <div>
    <h1>漂流瓶管理</h1>
    <p>查看和整理群里的漂流瓶</p>
  </div>
  <div class="actions">
    <select class="select select--sm" id="bp-filter-mode" style="width:auto"
            title="漂流瓶内容的违禁词检测模式">
      <option value="keyword">检测：关键词匹配</option>
      <option value="full">检测：全量匹配</option>
      <option value="off">检测：关闭</option>
    </select>
    <button class="btn btn--sm" id="bp-refresh" type="button">
      <svg class="ic ic-13"><use href="/static/icons.svg#i-refresh"></use></svg>刷新
    </button>
    <button class="btn btn--sm btn--primary" id="bp-add" type="button">
      <svg class="ic ic-13"><use href="/static/icons.svg#i-plus"></use></svg>新增
    </button>
  </div>
</div>

<div class="grid cols-2">
  <div class="card stat">
    <div class="top"><span class="label">漂流瓶总数</span>
      <span class="icon"><svg class="ic"><use href="/static/icons.svg#i-ship"></use></svg></span></div>
    <div class="value" id="bp-total">–</div>
  </div>
  <div class="card stat">
    <div class="top"><span class="label">还可被捡起</span>
      <span class="icon"><svg class="ic"><use href="/static/icons.svg#i-inbox"></use></svg></span></div>
    <div class="value" id="bp-avail">–</div>
  </div>
</div>

<div class="card" style="margin-top:16px">
  <div class="card-head">
    <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-ship"></use></svg>
    <div><h3>全部漂流瓶</h3><p id="bp-hint">按时间倒序</p></div>
    <div class="actions">
      <input class="input input--sm" id="bp-search" placeholder="搜索内容 / QQ / 群号" style="width:200px">
    </div>
  </div>
  <div id="bp-list" class="card-body tight"></div>
</div>

<script>
(function () {
  'use strict';
  var API = '/qqbot_api/bottles';
  var MODE_API = '/qqbot_api/bottle_filter_mode';
  var $ = function (id) { return document.getElementById(id); };
  var all = [];

  function render() {
    var list = $('bp-list');
    var q = ($('bp-search').value || '').trim().toLowerCase();

    var avail = all.filter(function (b) { return (b.remaining_picks || 0) > 0; }).length;
    $('bp-total').textContent = all.length;
    $('bp-avail').textContent = avail;

    var rows = all.filter(function (b) {
      if (!q) return true;
      return String(b.text || '').toLowerCase().indexOf(q) >= 0
          || String(b.from || '').indexOf(q) >= 0
          || String(b.gid || '').indexOf(q) >= 0;
    });

    $('bp-hint').textContent = q ? ('筛选出 ' + rows.length + ' / ' + all.length + ' 条') : '按时间倒序';

    if (!rows.length) {
      WM.emptyInto(list, q ? '没有匹配的漂流瓶' : '暂无漂流瓶',
                   q ? '换个关键词试试' : '点右上角「新增」手动加一个', 'ship');
      return;
    }

    list.innerHTML = rows.map(function (b) {
      var rp = b.remaining_picks || 0;
      var id = WM.esc(String(b.id == null ? '' : b.id));
      return `
        <div class="list-item" style="align-items:flex-start">
          <div class="plugin-icon" style="background:var(--info-soft);color:var(--info)">
            <svg class="ic"><use href="/static/icons.svg#i-ship"></use></svg>
          </div>
          <div class="grow">
            <div class="flex gap-2 wrap" style="align-items:center">
              <span class="badge"><svg class="ic ic-13"><use href="/static/icons.svg#i-users"></use></svg>${WM.esc(b.gid || '-')}</span>
              <span class="badge"><svg class="ic ic-13"><use href="/static/icons.svg#i-user"></use></svg>${WM.esc(b.from || '-')}</span>
              <span class="badge ${rp > 0 ? 'badge--ok' : ''}">剩余 ${rp} 次</span>
              <span class="subtle text-xs">${WM.fmtTime(b.time)}</span>
            </div>
            <div class="mt-2" style="white-space:pre-wrap;word-break:break-word">${WM.esc(b.text || '(空)')}</div>
            <div class="hint mt-1 mono">ID: ${id}</div>
          </div>
          <div class="flex gap-1 shrink-0">
            <button class="btn btn--sm" data-edit="${id}" type="button">
              <svg class="ic ic-13"><use href="/static/icons.svg#i-pencil"></use></svg>编辑</button>
            <button class="btn btn--sm btn--danger-ghost" data-del="${id}" type="button">
              <svg class="ic ic-13"><use href="/static/icons.svg#i-trash-o"></use></svg>删除</button>
          </div>
        </div>`;
    }).join('');
  }

  function load() {
    WM.loadingInto($('bp-list'), '加载漂流瓶中...');
    WM.fetchJSON(API).then(function (res) {
      if (!res.ok) { WM.errorInto($('bp-list'), res.message); return; }
      all = (res.data.bottles || []).slice().sort(function (a, b) {
        return (b.time || 0) - (a.time || 0);
      });
      render();
    });
  }

  /* ---------- 编辑 / 新增 ---------- */

  function openEditor(bottle) {
    var isNew = !bottle;
    var b = bottle || { gid: '', from: '', text: '', remaining_picks: 1 };
    var form = WM.el('div', 'stack');
    form.innerHTML = `
      <div class="grid cols-2">
        <div class="field"><label>群号</label>
          <input class="input" id="bp-e-gid" type="number" placeholder="输入群号"></div>
        <div class="field"><label>发送者 QQ</label>
          <input class="input" id="bp-e-from" type="number" placeholder="输入 QQ 号"></div>
      </div>
      <div class="field"><label>内容</label>
        <textarea class="textarea" id="bp-e-text" style="min-height:110px"
                  placeholder="漂流瓶内容..."></textarea></div>
      <div class="field"><label>剩余可捡次数</label>
        <input class="input" id="bp-e-remaining" type="number" min="1" value="1">
        <p class="hint">捡一次减一，减到 0 就没人能再捡到了。</p></div>`;
    form.querySelector('#bp-e-gid').value = b.gid === 0 ? '' : (b.gid || '');
    form.querySelector('#bp-e-from').value = b.from === 0 ? '' : (b.from || '');
    form.querySelector('#bp-e-text').value = b.text || '';
    form.querySelector('#bp-e-remaining').value = b.remaining_picks || 1;

    var foot = WM.el('div', 'flex gap-2');
    var cancel = WM.el('button', 'btn', '取消'); cancel.type = 'button';
    var save = WM.el('button', 'btn btn--primary', '保存'); save.type = 'button';
    foot.appendChild(cancel); foot.appendChild(save);

    var m = WM.modal({
      title: isNew ? '新增漂流瓶' : '编辑漂流瓶',
      icon: isNew ? 'plus' : 'pencil', body: form, footer: foot,
    });
    cancel.addEventListener('click', m.close);
    save.addEventListener('click', function () {
      var gid = parseInt(form.querySelector('#bp-e-gid').value, 10);
      var from = parseInt(form.querySelector('#bp-e-from').value, 10);
      var text = form.querySelector('#bp-e-text').value;
      var rp = parseInt(form.querySelector('#bp-e-remaining').value, 10);
      if (isNaN(gid) || isNaN(from)) { WM.toast('群号和 QQ 号必须填数字', 'danger'); return; }
      if (isNaN(rp) || rp < 1) rp = 1;

      var body = { gid: gid, from: from, text: text, remaining_picks: rp };
      var init = { method: isNew ? 'POST' : 'PUT' };
      if (!isNew) body.id = b.id;
      init.body = body;

      var restore = WM.busy(save, '保存中...');
      WM.fetchJSON(API, init).then(function (res) {
        restore();
        if (!res.ok) { WM.toast(res.message || '保存失败', 'danger'); return; }
        WM.toast(res.message || '已保存');
        m.close();
        load();
      });
    });
  }

  /* ---------- 事件（委托，列表重绘后不用重绑） ---------- */

  $('bp-list').addEventListener('click', function (e) {
    var btn = e.target.closest('button[data-edit],button[data-del]');
    if (!btn) return;

    if (btn.dataset.edit !== undefined) {
      var id = btn.dataset.edit;
      var hit = all.filter(function (b) { return String(b.id) === id; })[0];
      if (hit) openEditor(hit);
      return;
    }

    var did = btn.dataset.del;
    WM.confirm({
      title: '删除漂流瓶', danger: true, okText: '确认删除',
      body: '删除后无法恢复，确定继续？',
    }).then(function (yes) {
      if (!yes) return;
      WM.fetchJSON(API, { method: 'DELETE', body: { id: did } }).then(function (res) {
        WM.toast(res.message || (res.ok ? '已删除' : '删除失败'), res.ok ? 'ok' : 'danger');
        if (res.ok) load();
      });
    });
  });

  $('bp-search').addEventListener('input', render);
  $('bp-refresh').addEventListener('click', function () { load(); WM.toast('已刷新'); });
  $('bp-add').addEventListener('click', function () { openEditor(null); });

  // 检测模式
  function loadMode() {
    WM.fetchJSON(MODE_API).then(function (res) {
      if (res.ok && res.data.mode) $('bp-filter-mode').value = res.data.mode;
    });
  }
  $('bp-filter-mode').addEventListener('change', function () {
    var sel = this;
    WM.fetchJSON(MODE_API, { method: 'POST', body: { mode: sel.value } }).then(function (res) {
      if (res.ok) WM.toast(res.message || '检测模式已切换');
      else { WM.toast(res.message || '切换失败', 'danger'); loadMode(); }
    });
  });

  load();
  loadMode();
})();
</script>
'''
