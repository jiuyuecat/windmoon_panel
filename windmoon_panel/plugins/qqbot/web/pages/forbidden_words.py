"""违禁词管理页 —— 关键词列表 + 检测总开关与匹配方式。"""


def _get_forbidden_words_html():
    return '''
<div class="page-head">
  <div>
    <h1>违禁词管理</h1>
    <p>命中关键词的消息会被撤回并按累计次数处罚</p>
  </div>
  <div class="actions">
    <button class="btn btn--sm" id="fw-refresh" type="button">
      <svg class="ic ic-13"><use href="/static/icons.svg#i-refresh"></use></svg>刷新
    </button>
    <button class="btn btn--sm btn--primary" id="fw-save" type="button">
      <svg class="ic ic-13"><use href="/static/icons.svg#i-save"></use></svg>保存关键词
    </button>
  </div>
</div>

<!-- 检测设置 -->
<div class="card">
  <div class="card-head">
    <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-shield"></use></svg>
    <div><h3>检测设置</h3><p>总开关与匹配方式</p></div>
  </div>
  <div class="card-body">
    <div class="flex between wrap gap-4" style="align-items:center">
      <label class="switch-row" style="cursor:pointer;min-width:260px">
        <span class="switch"><input type="checkbox" id="fw-enabled"><i></i></span>
        <span class="txt"><b>启用违禁词检测</b>
          <span>关掉后所有消息都不再检查，已有的处罚记录保留</span></span>
      </label>

      <div class="field">
        <label>匹配方式</label>
        <div class="segmented" role="group" aria-label="匹配方式">
          <button type="button" data-mode="keyword">关键词匹配</button>
          <button type="button" data-mode="full">全量匹配</button>
        </div>
        <p class="hint" id="fw-mode-hint">&nbsp;</p>
      </div>
    </div>
  </div>
</div>

<!-- 关键词列表 -->
<div class="card">
  <div class="card-head">
    <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-ban"></use></svg>
    <div><h3>关键词</h3><p id="fw-count">加载中…</p></div>
    <div class="actions">
      <input class="input input--sm" id="fw-search" placeholder="筛选已有关键词" style="width:170px">
    </div>
  </div>

  <div class="card-body" style="border-bottom:1px solid var(--border)">
    <label class="text-sm bold" for="fw-new" style="display:block;margin-bottom:6px">添加关键词</label>
    <div class="flex gap-2">
      <input class="input" id="fw-new" placeholder="输入后回车添加，例如：广告">
      <button class="btn" id="fw-add" type="button">
        <svg class="ic ic-13"><use href="/static/icons.svg#i-plus"></use></svg>添加
      </button>
    </div>
    <p class="hint mt-2">「关键词匹配」是子串匹配（内容里含有该词就命中）；
      「全量匹配」要求整条消息与关键词完全相同。改完记得保存。</p>
  </div>

  <div id="fw-list" class="card-body tight"></div>
</div>

<script>
(function () {
  'use strict';
  var WORDS_API = '/qqbot_api/forbidden_words';
  var SET_API = '/qqbot_api/forbidden_settings';
  var $ = function (id) { return document.getElementById(id); };

  var words = [];        // 当前的完整列表（保存时整个提交，后端是「整体替换」语义）
  var dirty = false;

  function markDirty(on) {
    dirty = on;
    var btn = $('fw-save');
    btn.classList.toggle('btn--primary', on);
    btn.classList.toggle('btn--danger', on);
  }

  function render() {
    var list = $('fw-list');
    $('fw-count').textContent = words.length ? (words.length + ' 个关键词') : '暂无关键词';

    var q = ($('fw-search').value || '').trim().toLowerCase();
    var rows = [];
    words.forEach(function (w, i) {
      if (q && String(w).toLowerCase().indexOf(q) < 0) return;
      rows.push({ w: w, i: i });
    });

    if (!rows.length) {
      WM.emptyInto(list, words.length ? '没有匹配的关键词' : '还没有关键词',
                   words.length ? '换个词试试' : '在上面输入框里添加第一条', 'ban');
      return;
    }

    list.innerHTML = rows.map(function (r) {
      return `
        <div class="list-item">
          <span class="badge" style="min-width:38px;justify-content:center">${r.i + 1}</span>
          <input class="input" data-word="${r.i}" value="${WM.esc(r.w)}"
                 style="flex:1" spellcheck="false">
          <button class="btn btn--sm btn--danger-ghost" data-drop="${r.i}" type="button" title="删除">
            <svg class="ic ic-13"><use href="/static/icons.svg#i-trash-o"></use></svg>删除
          </button>
        </div>`;
    }).join('');
  }

  function loadWords() {
    WM.loadingInto($('fw-list'), '加载关键词...');
    WM.fetchJSON(WORDS_API).then(function (res) {
      if (!res.ok) { WM.errorInto($('fw-list'), res.message); return; }
      words = (res.data.words || []).slice();
      markDirty(false);
      render();
    });
  }

  /* ---------- 检测设置 ---------- */

  var MODE_HINT = {
    keyword: '当前：内容里只要含有任一关键词就算命中。',
    full: '当前：只有整条消息与关键词完全一致才算命中。',
  };

  function paintMode(mode) {
    document.querySelectorAll('[data-mode]').forEach(function (b) {
      b.classList.toggle('on', b.dataset.mode === mode);
    });
    $('fw-mode-hint').textContent = MODE_HINT[mode] || '';
  }

  function loadSettings() {
    WM.fetchJSON(SET_API).then(function (res) {
      if (!res.ok) return;
      $('fw-enabled').checked = !!res.data.enabled;
      paintMode(res.data.mode === 'full' ? 'full' : 'keyword');
    });
  }

  function saveSettings(patch) {
    WM.fetchJSON(SET_API, { method: 'POST', body: patch }).then(function (res) {
      WM.toast(res.message || (res.ok ? '设置已保存' : '保存失败'), res.ok ? 'ok' : 'danger');
      if (!res.ok) loadSettings();
    });
  }

  $('fw-enabled').addEventListener('change', function () {
    saveSettings({ enabled: this.checked });
  });
  document.querySelectorAll('[data-mode]').forEach(function (b) {
    b.addEventListener('click', function () {
      paintMode(b.dataset.mode);
      saveSettings({ mode: b.dataset.mode });
    });
  });

  /* ---------- 关键词增删改 ---------- */

  function addWord() {
    var input = $('fw-new');
    var v = (input.value || '').trim();
    if (!v) return;
    if (words.some(function (w) { return String(w).toLowerCase() === v.toLowerCase(); })) {
      WM.toast('这个关键词已经在列表里了', 'warn');
      return;
    }
    words.push(v);
    input.value = '';
    markDirty(true);
    render();
    input.focus();
  }

  $('fw-add').addEventListener('click', addWord);
  $('fw-new').addEventListener('keydown', function (e) {
    if (e.key === 'Enter') { e.preventDefault(); addWord(); }
  });

  $('fw-list').addEventListener('click', function (e) {
    var btn = e.target.closest('[data-drop]');
    if (!btn) return;
    words.splice(parseInt(btn.dataset.drop, 10), 1);
    markDirty(true);
    render();
  });

  $('fw-list').addEventListener('input', function (e) {
    var inp = e.target.closest('[data-word]');
    if (!inp) return;
    words[parseInt(inp.dataset.word, 10)] = inp.value;
    markDirty(true);
  });

  $('fw-search').addEventListener('input', render);

  $('fw-refresh').addEventListener('click', function () {
    function doRefresh() {
      loadWords(); loadSettings();
      WM.toast('已刷新');
    }
    if (!dirty) { doRefresh(); return; }
    // 用面板自带的 WM.confirm（body 纯文本自动转义，风格也与后台一致），
    // 不用浏览器原生 confirm
    WM.confirm({
      title: '放弃未保存的改动？',
      body: '有未保存的改动，刷新会丢掉它们。继续？',
      danger: true, okText: '继续刷新'
    }).then(function (yes) { if (yes) doRefresh(); });
  });

  $('fw-save').addEventListener('click', function () {
    // 清理空行和重复项再提交，别把空字符串写进配置
    var seen = {};
    var clean = [];
    words.forEach(function (w) {
      var v = String(w == null ? '' : w).trim();
      if (!v) return;
      var k = v.toLowerCase();
      if (seen[k]) return;
      seen[k] = 1;
      clean.push(v);
    });
    if (clean.length !== words.length) WM.toast('已自动去掉空白项和重复项', 'warn');

    var btn = $('fw-save');
    var restore = WM.busy(btn, '保存中...');
    WM.fetchJSON(WORDS_API, { method: 'POST', body: { words: clean } }).then(function (res) {
      restore();
      if (!res.ok) { WM.toast(res.message || '保存失败', 'danger'); return; }
      words = clean;
      markDirty(false);
      render();
      WM.toast(res.message || '已保存');
    });
  });

  loadWords();
  loadSettings();
})();
</script>
'''
