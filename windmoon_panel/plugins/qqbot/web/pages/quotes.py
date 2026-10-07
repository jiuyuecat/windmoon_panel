"""群语录管理页 —— 浏览、搜索、删除群语录，以及总开关与采集开关。"""


def _get_quotes_html():
    return '''
<div class="page-head">
  <div>
    <h1>群语录管理</h1>
    <p>自动收录的群聊金句</p>
  </div>
  <div class="actions">
    <button class="btn btn--sm" id="qt-refresh" type="button">
      <svg class="ic ic-13"><use href="/static/icons.svg#i-refresh"></use></svg>刷新
    </button>
  </div>
</div>

<div class="grid cols-2">
  <div class="card stat">
    <div class="top"><span class="label">语录总数</span>
      <span class="icon"><svg class="ic"><use href="/static/icons.svg#i-quote-left"></use></svg></span></div>
    <div class="value" id="qt-total">–</div>
  </div>
  <div class="card stat">
    <div class="top"><span class="label">贡献人数</span>
      <span class="icon"><svg class="ic"><use href="/static/icons.svg#i-users"></use></svg></span></div>
    <div class="value" id="qt-users">–</div>
  </div>
</div>

<!-- 设置 -->
<div class="card" style="margin-top:16px">
  <div class="card-head">
    <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-cog"></use></svg>
    <div><h3>语录设置</h3><p>关闭总开关后，采集开关也会一并失效</p></div>
  </div>
  <div class="card-body">
    <div class="grid cols-2">
      <label class="switch-row" style="cursor:pointer">
        <span class="switch"><input type="checkbox" id="qt-enabled"><i></i></span>
        <span class="txt"><b>启用群语录</b><span>关闭后不再收录新语录</span></span>
      </label>
      <label class="switch-row" style="cursor:pointer" id="qt-collect-row">
        <span class="switch"><input type="checkbox" id="qt-collect"><i></i></span>
        <span class="txt"><b>自动采集</b><span>把群里的消息自动收录成语录</span></span>
      </label>
    </div>
  </div>
</div>

<!-- 列表 -->
<div class="card">
  <div class="card-head">
    <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-quote-left"></use></svg>
    <div><h3>语录列表</h3><p id="qt-hint">按时间倒序</p></div>
    <div class="actions">
      <input class="input input--sm" id="qt-search" placeholder="搜索内容（服务端搜索）" style="width:200px">
    </div>
  </div>
  <div id="qt-list" class="card-body tight"></div>
  <div class="card-foot" id="qt-foot" hidden></div>
</div>

<script>
(function () {
  'use strict';
  var API = '/qqbot_api/quotes';
  var SET_API = '/qqbot_api/quotes_settings';
  var PER_PAGE = 20;
  var $ = function (id) { return document.getElementById(id); };

  var page = 1;
  var total = 0;

  function debounce(fn, ms) {
    var t = null;
    return function () {
      var args = arguments, self = this;
      clearTimeout(t);
      t = setTimeout(function () { fn.apply(self, args); }, ms);
    };
  }

  function render(rows) {
    var list = $('qt-list');
    if (!rows.length) {
      WM.emptyInto(list, $('qt-search').value ? '没有匹配的语录' : '暂无语录',
                   $('qt-search').value ? '换个关键词试试' : '群里说的话会自动收录到这里', 'quote-left');
      return;
    }
    list.innerHTML = rows.map(function (r) {
      return `
        <div class="list-item" style="align-items:flex-start">
          <div class="plugin-icon" style="background:var(--primary-soft);color:var(--primary)">
            <svg class="ic"><use href="/static/icons.svg#i-quote-left"></use></svg>
          </div>
          <div class="grow">
            <div style="white-space:pre-wrap;word-break:break-word">${WM.esc(r.content || '')}</div>
            <div class="flex gap-2 wrap mt-2">
              <span class="badge"><svg class="ic ic-13"><use href="/static/icons.svg#i-user"></use></svg>${WM.esc(r.uid || '-')}</span>
              <span class="badge"><svg class="ic ic-13"><use href="/static/icons.svg#i-users"></use></svg>${WM.esc(r.gid || '-')}</span>
              <span class="subtle text-xs">${WM.fmtTime(r.ts)}</span>
            </div>
          </div>
          <button class="btn btn--sm btn--danger-ghost shrink-0" data-del="${WM.esc(String(r.id))}" type="button">
            <svg class="ic ic-13"><use href="/static/icons.svg#i-trash-o"></use></svg>删除
          </button>
        </div>`;
    }).join('');
  }

  function renderFoot() {
    var foot = $('qt-foot');
    if (total <= PER_PAGE) { foot.hidden = true; return; }
    foot.hidden = false;
    foot.innerHTML = '';
    foot.appendChild(WM.el('span', 'text-sm muted', '共 ' + total + ' 条'));
    var pager = WM.pagination({
      page: page, total: total, perPage: PER_PAGE,
      onChange: function (p) { page = p; load(); },
    });
    pager.style.marginLeft = 'auto';
    foot.appendChild(pager);
  }

  function load(showLoading) {
    var list = $('qt-list');
    if (showLoading !== false) WM.loadingInto(list, '加载语录...');
    var q = $('qt-search').value.trim();
    var url = API + '?page=' + page + '&per_page=' + PER_PAGE + (q ? '&q=' + encodeURIComponent(q) : '');
    WM.fetchJSON(url).then(function (res) {
      if (!res.ok) { WM.errorInto(list, res.message); return; }
      var d = res.data;
      total = d.total || 0;
      $('qt-total').textContent = total;
      $('qt-users').textContent = (d.users == null ? '–' : d.users);
      $('qt-hint').textContent = q ? ('搜索「' + q + '」，命中 ' + total + ' 条') : '按时间倒序';
      render(d.rows || []);
      renderFoot();
    });
  }

  $('qt-list').addEventListener('click', function (e) {
    var btn = e.target.closest('[data-del]');
    if (!btn) return;
    WM.confirm({
      title: '删除语录', danger: true, okText: '删除',
      body: '确定删除这条语录？删除后无法恢复。',
    }).then(function (yes) {
      if (!yes) return;
      WM.fetchJSON(API, { method: 'DELETE', body: { id: parseInt(btn.dataset.del, 10) } })
        .then(function (res) {
          WM.toast(res.message || (res.ok ? '已删除' : '删除失败'), res.ok ? 'ok' : 'danger');
          if (res.ok) load();
        });
    });
  });

  $('qt-search').addEventListener('input', debounce(function () {
    page = 1;
    load(false);
  }, 300));

  $('qt-refresh').addEventListener('click', function () { load(); WM.toast('已刷新'); });

  /* ---------- 设置 ---------- */

  function paintSettings(d) {
    $('qt-enabled').checked = !!d.enabled;
    $('qt-collect').checked = !!d.collect;
    // 总开关关掉时采集开关没意义，置灰
    $('qt-collect').disabled = !d.enabled;
    $('qt-collect-row').style.opacity = d.enabled ? '1' : '.5';
  }

  function loadSettings() {
    WM.fetchJSON(SET_API).then(function (res) { if (res.ok) paintSettings(res.data); });
  }

  function saveSettings(patch, optimistic) {
    WM.fetchJSON(SET_API, { method: 'POST', body: patch }).then(function (res) {
      WM.toast(res.message || (res.ok ? '设置已保存' : '保存失败'), res.ok ? 'ok' : 'danger');
      if (res.ok) paintSettings(res.data && res.data.enabled !== undefined ? res.data : {
        enabled: $('qt-enabled').checked, collect: $('qt-collect').checked,
      });
      else loadSettings();
    });
    if (optimistic) paintSettings(optimistic);
  }

  $('qt-enabled').addEventListener('change', function () {
    saveSettings({ enabled: this.checked });
  });
  $('qt-collect').addEventListener('change', function () {
    saveSettings({ collect: this.checked });
  });

  page = 1;
  load();
  loadSettings();
})();
</script>
'''
