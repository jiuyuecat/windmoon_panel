"""QQBot 状态监控页 —— 连接健康度、功能熔断开关、错误记录。"""


def _get_status_html():
    return '''
<div class="page-head">
  <div>
    <h1>QQBot 状态</h1>
    <p>连接健康度、功能熔断与错误记录</p>
  </div>
  <div class="actions">
    <label class="row gap-2 text-sm muted" style="cursor:pointer">
      <span class="switch switch--sm"><input type="checkbox" id="st-auto" checked><i></i></span>
      自动刷新
    </label>
    <button class="btn btn--sm" id="st-refresh" type="button">
      <svg class="ic ic-13"><use href="/static/icons.svg#i-refresh"></use></svg>刷新
    </button>
  </div>
</div>

<!-- 健康横幅 -->
<div class="card" id="st-banner">
  <div class="card-body flex items-center gap-3 wrap">
    <div class="plugin-icon" id="st-banner-icon" style="width:40px;height:40px">
      <svg class="ic ic-20"><use href="/static/icons.svg#i-heartbeat"></use></svg>
    </div>
    <div class="grow">
      <div class="bold" id="st-banner-title">读取中…</div>
      <div class="hint" id="st-banner-desc">&nbsp;</div>
    </div>
    <span class="badge" id="st-banner-badge">–</span>
  </div>
</div>

<!-- 统计 -->
<div class="grid cols-4" style="margin-top:16px" id="st-stats"></div>

<!-- 功能开关 -->
<div class="card">
  <div class="card-head">
    <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-sliders"></use></svg>
    <div><h3>功能开关</h3><p>连续报错达到阈值会自动熔断，可手动恢复</p></div>
  </div>
  <div id="st-features" class="card-body tight"></div>
</div>

<!-- 错误记录 -->
<div class="card">
  <div class="card-head">
    <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-bug"></use></svg>
    <div><h3>错误记录</h3><p id="st-err-hint">最近 500 条</p></div>
    <div class="actions">
      <div class="segmented" role="group" aria-label="按事故等级筛选">
        <button type="button" class="on" data-level="">全部</button>
        <button type="button" data-level="P0">P0</button>
        <button type="button" data-level="P1">P1</button>
        <button type="button" data-level="P2">P2</button>
        <button type="button" data-level="P3">P3</button>
      </div>
      <button class="btn btn--sm btn--danger-ghost" id="st-clear" type="button">
        <svg class="ic ic-13"><use href="/static/icons.svg#i-trash-o"></use></svg>清空
      </button>
    </div>
  </div>
  <div id="st-errors" class="card-body tight"></div>
  <div class="card-foot" id="st-foot" hidden></div>
</div>

<script>
(function () {
  'use strict';
  var API = '/qqbot_api/bot_status';
  var PER_PAGE = 15;
  var $ = function (id) { return document.getElementById(id); };

  var errors = [];        // 全量错误（后端一次给全，最多 500 条）
  var levelFilter = '';
  var page = 1;
  var timer = null;

  /* ---------- 健康横幅 ---------- */

  function paintBanner(d) {
    var box = $('st-banner'), icon = $('st-banner-icon'), badge = $('st-banner-badge');
    var title = $('st-banner-title'), desc = $('st-banner-desc');

    if (d.connected) {
      box.style.borderColor = 'var(--ok)';
      icon.style.background = 'var(--ok-soft)'; icon.style.color = 'var(--ok)';
      title.textContent = '连接正常';
      badge.className = 'badge badge--ok';
      badge.innerHTML = '<i class="dot dot-live"></i>已连接';
    } else {
      box.style.borderColor = 'var(--danger)';
      icon.style.background = 'var(--danger-soft)'; icon.style.color = 'var(--danger)';
      title.textContent = '未连接';
      badge.className = 'badge badge--danger';
      badge.innerHTML = '<i class="dot"></i>已断开';
    }

    var parts = ['已运行 ' + (d.uptime || '–')];
    if (d.last_connected_at) parts.push('最近连接 ' + WM.fmtTime(d.last_connected_at));
    if (d.last_disconnected_at) parts.push('最近断开 ' + WM.fmtTime(d.last_disconnected_at));
    desc.textContent = parts.join(' · ');
  }

  function paintStats(d) {
    var items = [
      { label: '重连次数', value: d.reconnect_count || 0, icon: 'refresh' },
      { label: '累计错误', value: d.error_count || 0, icon: 'bug',
        tone: (d.error_count || 0) > 0 ? 'danger' : null },
      { label: '当前错误', value: (d.errors || []).length, icon: 'exclamation-circle',
        tone: (d.errors || []).length > 0 ? 'warn' : null },
      { label: '运行时长', value: d.uptime_seconds ? WM.fmtDur(d.uptime_seconds) : '–',
        icon: 'clock-o', small: true },
    ];
    $('st-stats').innerHTML = items.map(function (it) {
      var tone = it.tone ? 'var(--' + it.tone + ')' : 'var(--primary)';
      var bg = it.tone ? 'var(--' + it.tone + '-soft)' : 'var(--primary-soft)';
      return `
        <div class="card stat">
          <div class="top"><span class="label">${it.label}</span>
            <span class="icon" style="background:${bg};color:${tone}">
              <svg class="ic"><use href="/static/icons.svg#i-${it.icon}"></use></svg></span>
          </div>
          <div class="value" style="${it.small ? 'font-size:19px' : ''}">${WM.esc(String(it.value))}</div>
        </div>`;
    }).join('');
  }

  /* ---------- 功能开关 ---------- */

  var STATUS_MAP = {
    ok:       { text: '正常',   cls: 'badge--ok' },
    disabled: { text: '已停用', cls: '' },
    tripped:  { text: '已熔断', cls: 'badge--danger' },
  };

  function paintFeatures(list) {
    var box = $('st-features');
    if (!list || !list.length) {
      WM.emptyInto(box, '没有注册任何功能守卫', '', 'sliders');
      return;
    }
    box.innerHTML = list.map(function (f) {
      var st = STATUS_MAP[f.status] || STATUS_MAP.ok;
      // 「恢复」只对已熔断的功能有意义，其余情况不显示 —— 一排永远灰着的按钮纯属噪音
      var resetBtn = f.circuit_open
        ? `<button class="btn btn--sm shrink-0" data-reset="${WM.esc(f.name)}" type="button">
             <svg class="ic ic-13"><use href="/static/icons.svg#i-undo"></use></svg>恢复
           </button>`
        : '';
      return `
        <div class="list-item">
          <label class="switch shrink-0" title="启用/停用">
            <input type="checkbox" data-toggle="${WM.esc(f.name)}" ${f.enabled ? 'checked' : ''}>
            <i></i>
          </label>
          <div class="grow">
            <div class="title flex gap-2 items-center wrap">
              ${WM.esc(f.label || f.name)}
              <span class="badge ${st.cls}">${st.text}</span>
            </div>
            <div class="desc">${WM.esc(f.desc || '')}</div>
            <div class="hint mt-1">
              调用 ${f.total_calls || 0} 次 · 错误 ${f.total_errors || 0} 次 ·
              近 ${Math.round((f.window_sec || 0) / 60)} 分钟内 ${f.recent_errors || 0} 次
              （达到 ${f.error_threshold} 次熔断）
              ${f.last_error ? ' · 最后错误：' + WM.esc(f.last_error) : ''}
            </div>
          </div>
          ${resetBtn}
        </div>`;
    }).join('');
  }

  /* ---------- 错误列表 ---------- */

  function filtered() {
    return levelFilter ? errors.filter(function (e) { return e.incident_level === levelFilter; })
                       : errors;
  }

  function paintErrors() {
    var box = $('st-errors');
    var rows = filtered();
    $('st-err-hint').textContent = levelFilter
      ? ('等级 ' + levelFilter + '：' + rows.length + ' 条') : ('共 ' + errors.length + ' 条');

    if (!rows.length) {
      WM.emptyInto(box, errors.length ? '该等级没有记录' : '没有错误记录',
                   errors.length ? '' : '一切正常', 'check-circle');
      $('st-foot').hidden = true;
      return;
    }

    var start = (page - 1) * PER_PAGE;
    var slice = rows.slice(start, start + PER_PAGE);

    box.innerHTML = slice.map(function (e) {
      var danger = e.danger_level === '高危' ? 'badge--danger'
                 : e.danger_level === '中危' ? 'badge--warn' : '';
      return `
        <div class="acc-item" style="border-color:var(--border)">
          <div class="list-item" style="align-items:flex-start">
            <span class="badge ${danger}" style="margin-top:2px">${WM.esc(e.incident_level || '-')}</span>
            <div class="grow">
              <div class="flex gap-2 wrap items-center">
                <b class="text-sm">${WM.esc(e.context || '-')}</b>
                <span class="badge">${WM.esc(e.error_type || '-')}</span>
                <span class="subtle text-xs">${WM.fmtTime(e.time, true)}</span>
              </div>
              <div class="mt-1" style="word-break:break-word">${WM.esc(e.message || '')}</div>
            </div>
            ${e.traceback ? `<button class="btn btn--sm btn--ghost shrink-0" data-tb="${e.id}" type="button">堆栈</button>` : ''}
          </div>
          <div class="acc-body" data-tb-body="${e.id}" hidden style="padding:0">
            <pre class="console" style="max-height:320px;margin:0">${WM.esc(e.traceback || '')}</pre>
          </div>
        </div>`;
    }).join('');

    var foot = $('st-foot');
    if (rows.length <= PER_PAGE) { foot.hidden = true; return; }
    foot.hidden = false;
    foot.innerHTML = '';
    foot.appendChild(WM.el('span', 'text-sm muted', '共 ' + rows.length + ' 条'));
    var pager = WM.pagination({
      page: page, total: rows.length, perPage: PER_PAGE,
      onChange: function (p) { page = p; paintErrors(); },
    });
    pager.style.marginLeft = 'auto';
    foot.appendChild(pager);
  }

  /* ---------- 拉取 ---------- */

  function load(showLoading) {
    // 页面可能已经被换掉，但定时器还在跑 —— 元素都没了就什么都别做
    if (!document.getElementById('st-banner')) { stopTimer(); return; }
    if (showLoading) {
      WM.loadingInto($('st-features'), '加载中...');
      WM.loadingInto($('st-errors'), '加载中...');
    }
    WM.fetchJSON(API).then(function (res) {
      // 请求发出后页面可能已经被换掉了，回调里要再确认一次
      if (!document.getElementById('st-banner')) { stopTimer(); return; }
      if (!res.ok) {
        $('st-banner-title').textContent = '状态读取失败';
        WM.errorInto($('st-errors'), res.message);
        return;
      }
      var d = res.data;
      paintBanner(d);
      paintStats(d);
      paintFeatures(d.features || []);
      errors = d.errors || [];
      paintErrors();
    });
  }

  /* ---------- 事件 ---------- */

  $('st-errors').addEventListener('click', function (e) {
    var btn = e.target.closest('[data-tb]');
    if (!btn) return;
    var body = document.querySelector('[data-tb-body="' + CSS.escape(btn.dataset.tb) + '"]');
    if (body) body.hidden = !body.hidden;
  });

  $('st-features').addEventListener('change', function (e) {
    var cb = e.target.closest('[data-toggle]');
    if (!cb) return;
    var name = cb.dataset.toggle;
    WM.fetchJSON('/qqbot_api/feature/toggle', { method: 'POST', body: { name: name, enabled: cb.checked } })
      .then(function (res) {
        if (!res.ok) { WM.toast(res.message || '操作失败', 'danger'); }
        else WM.toast((cb.checked ? '已启用 ' : '已停用 ') + name);
        load(false);
      });
  });

  $('st-features').addEventListener('click', function (e) {
    var btn = e.target.closest('[data-reset]');
    if (!btn) return;
    var name = btn.dataset.reset;
    WM.confirm({ title: '恢复熔断', body: '确定恢复「' + name + '」的熔断状态？' }).then(function (yes) {
      if (!yes) return;
      WM.fetchJSON('/qqbot_api/feature/reset', { method: 'POST', body: { name: name } })
        .then(function (res) {
          WM.toast(res.message || (res.ok ? '已恢复' : '操作失败'), res.ok ? 'ok' : 'danger');
          load(false);
        });
    });
  });

  document.querySelectorAll('[data-level]').forEach(function (b) {
    b.addEventListener('click', function () {
      document.querySelectorAll('[data-level]').forEach(function (x) { x.classList.remove('on'); });
      b.classList.add('on');
      levelFilter = b.dataset.level;
      page = 1;
      paintErrors();
    });
  });

  $('st-clear').addEventListener('click', function () {
    WM.confirm({
      title: '清空错误记录', danger: true, okText: '清空',
      body: '将删除全部错误记录，此操作不可恢复。',
    }).then(function (yes) {
      if (!yes) return;
      WM.fetchJSON('/qqbot_api/bot_status/clear', { method: 'POST' }).then(function (res) {
        WM.toast(res.message || (res.ok ? '已清空' : '清空失败'), res.ok ? 'ok' : 'danger');
        load(false);
      });
    });
  });

  $('st-refresh').addEventListener('click', function () { load(true); WM.toast('已刷新'); });

  /* ---------- 自动刷新（页面不可见时暂停） ---------- */

  function startTimer() {
    stopTimer();
    if ($('st-auto').checked) {
      timer = setInterval(function () { if (!document.hidden) load(false); }, 5000);
    }
  }
  function stopTimer() { if (timer) { clearInterval(timer); timer = null; } }

  function onVisibility() {
    if (document.hidden) stopTimer();
    else { load(false); startTimer(); }
  }
  document.addEventListener('visibilitychange', onVisibility);

  $('st-auto').addEventListener('change', function () {
    if (this.checked) { startTimer(); WM.toast('已开启自动刷新'); }
    else { stopTimer(); WM.toast('已暂停自动刷新'); }
  });

  // 本页会被反复注入（换页 / 折叠面板重复展开）。旧定时器要立刻停掉，
  // 否则每展开一次就多一个 5 秒轮询，越堆越多。
  if (window.__wmStatusCleanup) window.__wmStatusCleanup();
  window.__wmStatusCleanup = WM.onPageCleanup(function () {
    stopTimer();
    document.removeEventListener('visibilitychange', onVisibility);
  });

  load(true);
  startTimer();
})();
</script>
'''
