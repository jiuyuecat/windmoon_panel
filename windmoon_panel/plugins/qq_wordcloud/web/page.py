# 词云管理后台页面。
#
# 用普通字符串而不是 f-string：下面的 JS 里满是 {}，f-string 会把它当成占位符。


def get_html():
    return '''
<div class="page-head">
  <div>
    <h1>词云管理</h1>
    <p>按群统计词频并生成每日词云图</p>
  </div>
  <div class="actions">
    <button class="btn btn--sm" id="wc-refresh" type="button">
      <svg class="ic ic-13"><use href="/static/icons.svg#i-refresh"></use></svg>刷新
    </button>
    <button class="btn btn--sm" id="wc-test" type="button">
      <svg class="ic ic-13"><use href="/static/icons.svg#i-flask"></use></svg>测试渲染
    </button>
  </div>
</div>

<!-- 生成设置 -->
<div class="card">
  <div class="card-head">
    <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-cloud"></use></svg>
    <div><h3>生成设置</h3><p id="wc-sched-hint">加载中…</p></div>
  </div>
  <div class="card-body">
    <div class="grid cols-3">
      <div class="field">
        <label for="wc-group">选择群</label>
        <select class="select" id="wc-group"></select>
        <p class="hint">只有「群聊控制」里勾选过的群才会出现在这里。</p>
      </div>
      <div class="field">
        <label>每日生成时间</label>
        <div class="flex gap-2 items-center">
          <input class="input" id="wc-hour" type="number" min="0" max="23" style="width:78px">
          <span class="muted">:</span>
          <input class="input" id="wc-minute" type="number" min="0" max="59" style="width:78px">
          <button class="btn" id="wc-sched-save" type="button">保存</button>
        </div>
        <p class="hint">到点自动为所有已启用的群生成当天词云。</p>
      </div>
      <div class="field">
        <label>操作</label>
        <div class="flex gap-2 wrap">
          <button class="btn btn--primary" id="wc-generate" type="button">
            <svg class="ic ic-13"><use href="/static/icons.svg#i-magic"></use></svg>立即生成
          </button>
          <button class="btn" id="wc-font" type="button">
            <svg class="ic ic-13"><use href="/static/icons.svg#i-font"></use></svg>字体信息
          </button>
        </div>
        <p class="hint" id="wc-font-hint">&nbsp;</p>
      </div>
    </div>
  </div>
</div>

<!-- 群聊控制 -->
<div class="card">
  <div class="card-head">
    <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-users"></use></svg>
    <div><h3>启用的群</h3><p>未勾选任何群 = 词云在所有群都不生效</p></div>
  </div>
  <div class="card-body"><div id="wc-gc"></div></div>
</div>

<!-- 屏蔽词 -->
<div class="card">
  <div class="card-head">
    <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-filter"></use></svg>
    <div><h3>屏蔽词</h3><p id="wc-block-hint">每个群各存一份，统计该群词频时会跳过这些词</p></div>
    <div class="actions">
      <button class="btn btn--sm btn--primary" id="wc-block-save" type="button">
        <svg class="ic ic-13"><use href="/static/icons.svg#i-save"></use></svg>保存
      </button>
    </div>
  </div>
  <div class="card-body">
    <div class="flex gap-2 mb-3">
      <input class="input" id="wc-block-new" placeholder="输入要屏蔽的词（只对当前选中的群生效），回车添加">
      <button class="btn" id="wc-block-add" type="button">添加</button>
    </div>
    <div class="flex gap-2 wrap" id="wc-block-list"></div>
  </div>
</div>

<!-- 预览 -->
<div class="card">
  <div class="card-head">
    <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-external-link"></use></svg>
    <div><h3>词云预览</h3><p id="wc-preview-hint">选一个群，点「立即生成」</p></div>
  </div>
  <div class="card-body" id="wc-preview" style="text-align:center"></div>
</div>

<script>
(function () {
  'use strict';
  var API = '/qq_wordcloud/api';
  var $ = function (id) { return document.getElementById(id); };

  var blockWords = [];
  var blockDirty = false;
  var lastImage = null;

  function currentGid() {
    var v = parseInt($('wc-group').value, 10);
    return isNaN(v) ? 0 : v;
  }

  /* ---------- 群与时间 ---------- */

  function loadSchedule() {
    WM.fetchJSON(API + '?action=schedule').then(function (res) {
      if (!res.ok) { $('wc-sched-hint').textContent = res.message || '读取失败'; return; }
      var d = res.data;
      $('wc-hour').value = d.hour;
      $('wc-minute').value = d.minute;
      $('wc-sched-hint').textContent =
        '每天 ' + String(d.hour).padStart(2, '0') + ':' + String(d.minute).padStart(2, '0') +
        ' 自动生成' + (d.last_run ? ' · 上次运行 ' + d.last_run : ' · 还没跑过');
    });
  }

  function loadGroups(keepSelection) {
    var sel = $('wc-group');
    var prev = keepSelection ? sel.value : '';
    WM.fetchJSON(API + '?action=groups').then(function (res) {
      var groups = (res.data && res.data.groups) || [];
      if (!groups.length) {
        sel.innerHTML = '<option value="">（还没有启用词云的群）</option>';
        return;
      }
      sel.innerHTML = groups.map(function (g) {
        return '<option value="' + g.id + '">' + WM.esc(g.id) +
               (g.name ? '（' + WM.esc(g.name) + '）' : '') + '</option>';
      }).join('');
      if (prev) sel.value = prev;
      loadBlockWords();
    });
  }

  /* ---------- 屏蔽词 ---------- */

  /** 下拉框里当前选中项的显示文字（群号 + 群名），用来在界面上说清楚「这是哪个群的」。 */
  function groupLabel(gid) {
    var sel = $('wc-group');
    for (var i = 0; i < sel.options.length; i++) {
      if (sel.options[i].value === String(gid)) return sel.options[i].textContent;
    }
    return gid ? String(gid) : '当前群';
  }

  function renderBlock() {
    var box = $('wc-block-list');
    var gid = currentGid();
    if (!gid) {
      $('wc-block-hint').textContent = '先在上面选一个群';
    } else {
      $('wc-block-hint').textContent = '当前编辑：' + groupLabel(gid) +
        ' · ' + (blockWords.length ? blockWords.length + ' 个词（只对该群生效）' : '还没有词');
    }
    if (!blockWords.length) {
      box.innerHTML = '<span class="hint">这个群还没有屏蔽词。加上「哈哈」「表情」这类高频无意义的词，词云会好看很多。</span>';
      return;
    }
    box.innerHTML = blockWords.map(function (w, i) {
      return '<span class="chip">' + WM.esc(w) +
             '<button type="button" data-drop="' + i + '" title="删除">' +
             '<svg class="ic ic-13"><use href="/static/icons.svg#i-times"></use></svg></button></span>';
    }).join('');
  }

  function markBlockDirty(on) {
    blockDirty = on;
    var b = $('wc-block-save');
    b.classList.toggle('btn--primary', on);
    b.classList.toggle('btn--danger', on);
  }

  var lastGid = 0;      // 上一次真正加载成功的群，取消切换时用它把下拉框拨回去

  function loadBlockWords() {
    var gid = currentGid();
    if (!gid) { blockWords = []; lastGid = 0; renderBlock(); return; }
    WM.fetchJSON(API + '?action=block_words&gid=' + gid).then(function (res) {
      if (!res.ok) { WM.emptyInto($('wc-block-list'), res.message); return; }
      blockWords = res.data.words || [];
      lastGid = gid;
      markBlockDirty(false);
      renderBlock();
    });
  }

  $('wc-block-list').addEventListener('click', function (e) {
    var b = e.target.closest('[data-drop]');
    if (!b) return;
    blockWords.splice(parseInt(b.dataset.drop, 10), 1);
    markBlockDirty(true);
    renderBlock();
  });

  function addBlock() {
    var input = $('wc-block-new');
    var v = (input.value || '').trim();
    if (!v) return;
    if (blockWords.some(function (w) { return String(w).toLowerCase() === v.toLowerCase(); })) {
      WM.toast('这个词已经在列表里了', 'warn');
      return;
    }
    blockWords.push(v);
    input.value = '';
    markBlockDirty(true);
    renderBlock();
    input.focus();
  }
  $('wc-block-add').addEventListener('click', addBlock);
  $('wc-block-new').addEventListener('keydown', function (e) {
    if (e.key === 'Enter') { e.preventDefault(); addBlock(); }
  });

  $('wc-block-save').addEventListener('click', function () {
    var gid = currentGid();
    if (!gid) { WM.toast('先选一个群', 'danger'); return; }
    var btn = $('wc-block-save');
    var restore = WM.busy(btn, '保存中...');
    WM.fetchJSON(API + '?action=block_words&gid=' + gid,
                 { method: 'POST', body: { words: blockWords } }).then(function (res) {
      restore();
      if (!res.ok) { WM.toast(res.message || '保存失败', 'danger'); return; }
      blockWords = res.data.words || blockWords;
      markBlockDirty(false);
      renderBlock();
      WM.toast(res.message || '已保存');
    });
  });

  /* ---------- 生成与预览 ---------- */

  function showImage(b64, hint) {
    lastImage = b64;
    $('wc-preview').innerHTML =
      '<img alt="词云" style="max-width:100%;border-radius:10px;border:1px solid var(--border)" src="data:image/png;base64,' + b64 + '">';
    $('wc-preview-hint').textContent = hint || '';
  }

  function generate() {
    var gid = currentGid();
    if (!gid) { WM.toast('先选一个群', 'danger'); return; }
    var btn = $('wc-generate');
    var restore = WM.busy(btn, '生成中...');
    $('wc-preview').innerHTML = '<div class="loading">' +
      '<svg class="ic ic-18 ic-spin"><use href="/static/icons.svg#i-spinner"></use></svg>' +
      '<span>正在生成词云，第一次可能稍慢…</span></div>';
    WM.fetchJSON(API + '?action=generate&gid=' + gid).then(function (res) {
      restore();
      if (!res.ok || !res.data.image) {
        WM.errorInto($('wc-preview'), res.message || '生成失败');
        $('wc-preview-hint').textContent = '';
        return;
      }
      showImage(res.data.image, '群 ' + gid + ' · 共统计 ' + (res.data.msg_count || 0) + ' 条消息');
      WM.toast('词云已生成');
    });
  }

  $('wc-generate').addEventListener('click', generate);

  $('wc-test').addEventListener('click', function () {
    var btn = $('wc-test');
    var restore = WM.busy(btn, '渲染中...');
    WM.fetchJSON(API + '?action=test').then(function (res) {
      restore();
      if (!res.ok || !res.data.image) { WM.toast(res.message || '测试失败', 'danger'); return; }
      showImage(res.data.image, '测试词云（样例数据，不读也不写你的词频文件）');
      WM.toast('测试渲染成功');
    });
  });

  $('wc-font').addEventListener('click', function () {
    WM.fetchJSON(API + '?action=font_metrics').then(function (res) {
      var d = res.data || {};
      var name = d.font_path ? String(d.font_path).split(/[\\\\/]/).pop() : '（未找到字体）';
      $('wc-font-hint').textContent = '字体：' + name;
      WM.toast(d.font_path ? ('使用字体 ' + name) : '没找到字体文件', d.font_path ? 'ok' : 'danger');
    });
  });

  /* ---------- 事件 ---------- */

  $('wc-sched-save').addEventListener('click', function () {
    var h = parseInt($('wc-hour').value, 10);
    var m = parseInt($('wc-minute').value, 10);
    if (isNaN(h) || h < 0 || h > 23) { WM.toast('小时要在 0-23 之间', 'danger'); return; }
    if (isNaN(m) || m < 0 || m > 59) { WM.toast('分钟要在 0-59 之间', 'danger'); return; }
    WM.fetchJSON(API + '?action=schedule', { method: 'POST', body: { hour: h, minute: m } })
      .then(function (res) {
        WM.toast(res.message || (res.ok ? '已保存' : '保存失败'), res.ok ? 'ok' : 'danger');
        if (res.ok) loadSchedule();
      });
  });

  $('wc-group').addEventListener('change', function () {
    var sel = this;
    if (!blockDirty) { loadBlockWords(); return; }
    WM.confirm({
      title: '切换群', danger: true, okText: '继续切换',
      body: '「' + groupLabel(lastGid) + '」的屏蔽词还没保存，切过去会丢掉改动。要继续吗？'
    }).then(function (yes) {
      if (yes) { markBlockDirty(false); loadBlockWords(); }
      // 取消时把下拉框拨回原来的群。不拨回去的话，界面显示的是新群，
      // 下面列的却还是旧群的词，看着像串了。
      else if (lastGid) { sel.value = String(lastGid); renderBlock(); }
    });
  });

  $('wc-refresh').addEventListener('click', function () {
    loadSchedule(); loadGroups(true);
    WM.toast('已刷新');
  });

  var gc = document.getElementById('wc-gc');
  if (gc) { gc.innerHTML = ''; WM.groupControl(gc, 'wordcloud'); }

  loadSchedule();
  loadGroups(false);
})();
</script>
'''
