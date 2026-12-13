"""违禁词处罚记录页 —— 浏览处罚历史，按类型筛选与服务端搜索。"""


def _get_penalty_html():
    return '''
<div class="page-head">
  <div>
    <h1>处罚记录</h1>
    <p>违禁词命中后的警告与禁言历史</p>
  </div>
  <div class="actions">
    <button class="btn btn--sm" id="pen-refresh" type="button">
      <svg class="ic ic-13"><use href="/static/icons.svg#i-refresh"></use></svg>刷新
    </button>
  </div>
</div>

<div id="pen-counters" class="grid cols-auto"></div>

<div class="card" style="margin-top:16px">
  <div class="card-head">
    <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-gavel"></use></svg>
    <div><h3>处罚历史</h3><p id="pen-hint">按时间倒序</p></div>
    <div class="actions">
      <div class="segmented" role="group" aria-label="按处罚类型筛选">
        <button type="button" class="on" data-action="">全部</button>
        <button type="button" data-action="警告">警告</button>
        <button type="button" data-action="禁言">禁言</button>
      </div>
      <input class="input input--sm" id="pen-search" placeholder="搜索 QQ / 群号 / 违规内容" style="width:220px">
    </div>
  </div>
  <div id="pen-list" class="card-body tight"></div>
  <div class="card-foot" id="pen-foot" hidden></div>
</div>

<script>
(function () {
  'use strict';
  var API = '/qqbot_api/penalty_records';
  var PER_PAGE = 20;
  var $ = function (id) { return document.getElementById(id); };

  var page = 1;
  var total = 0;
  var actionFilter = '';

  function debounce(fn, ms) {
    var t = null;
    return function () {
      var args = arguments, self = this;
      clearTimeout(t);
      t = setTimeout(function () { fn.apply(self, args); }, ms);
    };
  }

  function renderCounters(counters) {
    var box = $('pen-counters');
    var keys = Object.keys(counters || {});
    // 只显示还「活跃」的（一小时内且计数 > 0），过期的没参考价值
    var active = keys.filter(function (k) { return counters[k].active; });
    if (!active.length) { box.innerHTML = ''; box.style.display = 'none'; return; }
    box.style.display = '';

    box.innerHTML = active.map(function (k) {
      var c = counters[k];
      var parts = k.split('_');
      return `
        <div class="card stat">
          <div class="top"><span class="label">群 ${WM.esc(parts[0])} · QQ ${WM.esc(parts[1])}</span>
            <span class="icon"><svg class="ic"><use href="/static/icons.svg#i-exclamation-triangle"></use></svg></span>
          </div>
          <div class="value">${c.count}<small>次</small></div>
          <div class="foot">最近一次 ${WM.fmtTime(c.last_time)}</div>
        </div>`;
    }).join('');
  }

  function render(rows) {
    var list = $('pen-list');
    if (!rows.length) {
      WM.emptyInto(list, '没有符合条件的记录', '换个筛选条件或关键词试试', 'gavel');
      return;
    }
    list.innerHTML = rows.map(function (r) {
      var isMute = r.action === '禁言';
      var reset = !!r.reset_at;
      var style = reset ? 'opacity:.55' : '';
      return `
        <div class="list-item" style="align-items:flex-start;${style}">
          <div class="plugin-icon" style="background:var(--${isMute ? 'danger' : 'warn'}-soft);
               color:var(--${isMute ? 'danger' : 'warn'})">
            <svg class="ic"><use href="/static/icons.svg#i-${isMute ? 'shield' : 'exclamation-triangle'}"></use></svg>
          </div>
          <div class="grow">
            <div class="flex gap-2 wrap" style="align-items:center">
              <span class="badge ${isMute ? 'badge--danger' : 'badge--warn'}">${WM.esc(r.action || '-')}</span>
              ${r.mute_duration ? '<span class="badge">' + WM.fmtDur(r.mute_duration) + '</span>' : ''}
              <span class="badge">第 ${r.count || 1} 次</span>
              ${reset ? '<span class="badge">已重置</span>' : ''}
              <span class="subtle text-xs">${WM.fmtTime(r.time)}</span>
            </div>
            <div class="mt-2" style="white-space:pre-wrap;word-break:break-word">${WM.esc(r.violation || '')}</div>
            <div class="flex gap-2 wrap mt-2">
              <span class="badge"><svg class="ic ic-13"><use href="/static/icons.svg#i-user"></use></svg>${WM.esc(r.uid || '-')}</span>
              <span class="badge"><svg class="ic ic-13"><use href="/static/icons.svg#i-users"></use></svg>${WM.esc(r.gid || '-')}</span>
            </div>
          </div>
        </div>`;
    }).join('');
  }

  function renderFoot() {
    var foot = $('pen-foot');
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
    var list = $('pen-list');
    if (showLoading !== false) WM.loadingInto(list, '加载记录...');
    var q = $('pen-search').value.trim();
    var url = API + '?page=' + page + '&per_page=' + PER_PAGE
            + (q ? '&q=' + encodeURIComponent(q) : '')
            + (actionFilter ? '&action=' + encodeURIComponent(actionFilter) : '');
    WM.fetchJSON(url).then(function (res) {
      if (!res.ok) { WM.errorInto(list, res.message); return; }
      var d = res.data;
      total = d.total || 0;
      $('pen-hint').textContent = (q || actionFilter)
        ? ('筛选后 ' + total + ' 条') : '按时间倒序';
      renderCounters(d.counters || {});
      render(d.records || []);
      renderFoot();
    });
  }

  document.querySelectorAll('[data-action]').forEach(function (b) {
    b.addEventListener('click', function () {
      document.querySelectorAll('[data-action]').forEach(function (x) { x.classList.remove('on'); });
      b.classList.add('on');
      actionFilter = b.dataset.action;
      page = 1;
      load(false);
    });
  });

  $('pen-search').addEventListener('input', debounce(function () { page = 1; load(false); }, 300));
  $('pen-refresh').addEventListener('click', function () { page = 1; load(); WM.toast('已刷新'); });

  load();
})();
</script>
'''
