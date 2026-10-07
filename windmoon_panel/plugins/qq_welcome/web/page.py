# 入群欢迎 —— 群列表 + 每群一条欢迎语的后台页面
#
# 用普通字符串而不是 f-string：这段 JS 里满是 {}，f-string 会被当成占位符。


def get_html():
    return '''
<div class="page-head">
  <div>
    <h1>入群欢迎</h1>
    <p>新人进群时发欢迎语，每个群可以单独写不同的文案</p>
  </div>
  <div class="actions">
    <button class="btn btn--sm" id="wc-refresh" type="button">
      <svg class="ic ic-13"><use href="/static/icons.svg#i-refresh"></use></svg>重新拉取群列表
    </button>
    <button class="btn btn--sm btn--primary" id="wc-save" type="button">
      <svg class="ic ic-13"><use href="/static/icons.svg#i-save"></use></svg>保存
    </button>
  </div>
</div>

<div class="card">
  <div class="card-head">
    <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-user-plus"></use></svg>
    <div><h3>按群设置</h3><p id="wc-hint">勾选要发欢迎语的群，并填写各自的文案</p></div>
  </div>

  <div class="card-body" style="border-bottom:1px solid var(--border)">
    <div id="wc-notice" class="alert alert--warn mb-3" hidden></div>
    <div id="wc-list"></div>
  </div>

  <div class="card-body" style="border-bottom:1px solid var(--border)">
    <label class="text-sm bold" for="wc-manual" style="display:block;margin-bottom:6px">手动添加群号</label>
    <div class="flex gap-2">
      <input class="input" id="wc-manual" inputmode="numeric" placeholder="例如 619473451">
      <button class="btn" id="wc-add" type="button">添加</button>
    </div>
    <p class="hint mt-2">群列表拉不到时（QQ 未连接）用得上。填了就在下面勾选它。</p>
  </div>

  <div class="card-body">
    <div class="hint stack" style="display:block">
      <p><svg class="ic ic-13"><use href="/static/icons.svg#i-info-circle"></use></svg>
         <strong>没勾选的群不会发欢迎语</strong>，包括以后新加入的群。</p>
      <p><svg class="ic ic-13"><use href="/static/icons.svg#i-code"></use></svg>
         文案里的 <code>{uid}</code> 会替换成新成员的 QQ 号；可以直接写 CQ 码，
         比如 <code>[CQ:at,qq={uid}]</code>。</p>
      <p><svg class="ic ic-13"><use href="/static/icons.svg#i-save"></use></svg>
         保存后立即生效，不用重载插件。</p>
    </div>
  </div>
</div>

<script>
(function () {
  'use strict';
  var API = '/qq_welcome/api/groups';
  var $ = function (id) { return document.getElementById(id); };
  var rows = [];

  function setNotice(text, kind) {
    var el = $('wc-notice');
    if (!text) { el.hidden = true; return; }
    el.hidden = false;
    el.className = 'alert alert--' + (kind || 'warn') + ' mb-3';
    el.innerHTML = '<svg class="ic ic-14"><use href="/static/icons.svg#i-' +
      (kind === 'warn' ? 'exclamation-triangle' : 'info-circle') + '"></use></svg><span></span>';
    el.querySelector('span').textContent = text;
  }

  function render() {
    var list = $('wc-list');
    if (!rows.length) {
      WM.emptyInto(list, '没有可选的群', '请用下面的输入框手动添加群号', 'users');
      return;
    }
    $('wc-hint').textContent = rows.filter(function (r) { return r.enabled; }).length +
      ' / ' + rows.length + ' 个群会发欢迎语';

    list.innerHTML = '';
    rows.forEach(function (row) {
      var wrap = WM.el('div', 'flex gap-3 wrap items-center');
      wrap.style.cssText = 'padding:8px 4px;border-bottom:1px solid var(--border)';

      var cb = WM.el('input');
      cb.type = 'checkbox';
      cb.className = 'wc-check';
      cb.dataset.gid = row.id;
      cb.checked = !!row.enabled;
      cb.style.cssText = 'width:15px;height:15px;accent-color:var(--primary);flex:none';

      var label = WM.el('div', 'text-sm truncate');
      label.style.cssText = 'width:210px;flex:none';
      var tail = '';
      if (row.source === 'configured') tail = ' <span class="badge badge--warn">不在群列表里</span>';
      else if (row.source === 'cached') tail = ' <span class="badge">来自缓存</span>';
      label.innerHTML = WM.esc(row.id) + (row.name ? '（' + WM.esc(row.name) + '）' : '') + tail;
      label.title = String(row.id) + (row.name ? ' ' + row.name : '');

      var input = WM.el('input', 'input wc-msg');
      input.type = 'text';
      input.style.cssText = 'flex:1;min-width:200px';
      input.placeholder = '欢迎语，例如 欢迎 [CQ:at,qq={uid}] 加入~';
      input.value = row.message || '';     // 文案是外部数据，用 value 不用 innerHTML
      input.dataset.gid = row.id;
      input.disabled = !cb.checked;

      cb.addEventListener('change', function () {
        input.disabled = !cb.checked;
        if (cb.checked && !input.value.trim()) input.focus();
      });

      wrap.appendChild(cb);
      wrap.appendChild(label);
      wrap.appendChild(input);
      list.appendChild(wrap);
    });
  }

  function load() {
    setNotice('');
    WM.loadingInto($('wc-list'), '拉取群列表...');
    WM.fetchJSON(API).then(function (res) {
      if (!res.ok) { WM.errorInto($('wc-list'), res.message); return; }
      rows = res.data.groups || [];
      render();
      if (res.data.notice) setNotice(res.data.notice, 'warn');
    });
  }

  function collect() {
    var out = [];
    var checks = document.querySelectorAll('.wc-check');
    for (var i = 0; i < checks.length; i++) {
      var gid = parseInt(checks[i].dataset.gid, 10);
      if (isNaN(gid)) continue;
      var input = document.querySelector('.wc-msg[data-gid="' + gid + '"]');
      var msg = input ? input.value.trim() : '';
      if (checks[i].checked && !msg) {
        WM.toast('群 ' + gid + ' 勾了启用但没写欢迎语', 'danger');
        return null;
      }
      out.push({ id: gid, enabled: checks[i].checked, message: msg });
    }
    return out;
  }

  function save() {
    var body = collect();
    if (body === null) return;
    var active = body.filter(function (r) { return r.enabled; }).length;

    WM.confirm({
      title: '保存欢迎语',
      body: active ? ('确认保存？这 ' + active + ' 个群会发欢迎语。')
                   : '确认保存？当前没有任何群启用，现在不会发欢迎语。',
    }).then(function (yes) {
      if (!yes) return;
      var btn = $('wc-save');
      var restore = WM.busy(btn, '保存中...');
      WM.fetchJSON(API, { method: 'POST', body: { groups: body } }).then(function (res) {
        restore();
        if (!res.ok) { WM.toast(res.message || '保存失败', 'danger'); return; }
        setNotice(res.message || '已保存', 'ok');
        load();
      });
    });
  }

  function addManual() {
    var input = $('wc-manual');
    var raw = (input.value || '').trim();
    if (!/^\\d+$/.test(raw)) { WM.toast('群号必须是纯数字', 'danger'); return; }
    var gid = parseInt(raw, 10);
    var existing = null;
    rows.forEach(function (r) { if (r.id === gid) existing = r; });
    if (existing) existing.enabled = true;
    else rows.push({ id: gid, name: '', source: 'configured', enabled: true, message: '' });
    input.value = '';
    render();
    var msg = document.querySelector('.wc-msg[data-gid="' + gid + '"]');
    if (msg) { msg.disabled = false; msg.focus(); }
  }

  function bind() {
    $('wc-refresh').addEventListener('click', load);
    $('wc-save').addEventListener('click', save);
    $('wc-add').addEventListener('click', addManual);
    $('wc-manual').addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { e.preventDefault(); addManual(); }
    });
    load();
  }

  // 本页是 AJAX 注入的，注入时 DOMContentLoaded 早已触发 —— 按 readyState 决定
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', bind);
  else bind();
})();
</script>
'''
