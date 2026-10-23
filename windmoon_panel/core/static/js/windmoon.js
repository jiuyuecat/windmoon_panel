/* ==========================================================================
   Windmoon Panel · 公共前端库
   --------------------------------------------------------------------------
   插件页面各自抄了 3~7 份的 showToast / escHtml / fmtTime / 分页 / 开关 /
   群聊控制，全部收口到这里。

   页面被 AJAX 注入到 #content-container 后由 base.html 重建 <script> 执行，
   所以这里的一切都必须**幂等**：可以重复调用，不会重复挂监听器、不会报
   "Identifier already declared"。因此：
     - 全局只挂一个 WM 对象，不声明任何顶层 let/const 之外的变量；
     - 需要长期存在的监听器（document 级）用一次性标记位保护。
   ========================================================================== */
(function () {
  'use strict';
  if (window.WM) return;                       // 重复注入直接返回

  var ICON_URL = '/static/icons.svg';

  // 侧边栏的重载函数由 initShell 在运行时装进来。
  // 不能把 initShell 内部的 loadSidebar 直接写进下面的 WM 导出对象 —— 那是在
  // 外层作用域求值的，取不到内层函数，会抛 ReferenceError 把整个文件带崩
  // （表现是 window.WM 根本没赋上值，所有页面全白）。
  var sidebarReloader = null;
  function reloadSidebar() {
    return sidebarReloader ? sidebarReloader() : Promise.resolve([]);
  }

  /* ==================== 基础工具 ==================== */

  /** HTML 转义。任何外部数据（QQ 群名、用户昵称、漂流瓶内容）拼进 innerHTML
   *  之前都必须过这一道。 */
  function esc(s) {
    if (s === null || s === undefined) return '';
    return String(s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  /** 内联图标。name 用 Font Awesome 的旧名（refresh / trash-o / check-circle…），
   *  精灵文件里就是按这些名字生成的 symbol id。 */
  function icon(name, cls) {
    return '<svg class="ic ' + (cls || '') + '" aria-hidden="true">' +
           '<use href="' + ICON_URL + '#i-' + name + '"></use></svg>';
  }

  /** 时间格式化。接受 秒 / 毫秒 / ISO 字符串 / Date。 */
  function fmtTime(v, withSeconds) {
    if (v === null || v === undefined || v === '') return '-';
    var d;
    if (v instanceof Date) d = v;
    else if (typeof v === 'number') d = new Date(v < 1e12 ? v * 1000 : v);
    else if (/^\d+$/.test(String(v))) { var n = parseInt(v, 10); d = new Date(n < 1e12 ? n * 1000 : n); }
    else d = new Date(String(v).replace(' ', 'T'));
    if (isNaN(d.getTime())) return String(v);
    var p = function (n) { return String(n).padStart(2, '0'); };
    var s = d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) +
            ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
    return withSeconds ? s + ':' + p(d.getSeconds()) : s;
  }

  /** 秒 -> "1小时23分" */
  function fmtDur(sec) {
    sec = Math.max(0, Math.round(Number(sec) || 0));
    if (sec < 60) return sec + ' 秒';
    var m = Math.floor(sec / 60), h = Math.floor(m / 60), d = Math.floor(h / 24);
    if (d > 0) return d + ' 天 ' + (h % 24) + ' 小时';
    if (h > 0) return h + ' 小时 ' + (m % 60) + ' 分';
    return m + ' 分钟';
  }

  function el(tag, cls, html) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (html !== undefined) e.innerHTML = html;
    return e;
  }

  /* ==================== Toast ==================== */

  function toastHost() {
    var h = document.getElementById('wm-toasts');
    if (!h) { h = el('div', 'toast-host'); h.id = 'wm-toasts'; document.body.appendChild(h); }
    return h;
  }

  /** toast(msg, 'ok' | 'danger' | 'warn' | 'info') */
  function toast(msg, kind) {
    var k = kind || 'ok';
    var name = { ok: 'check-circle', danger: 'exclamation-circle',
                 warn: 'exclamation-triangle', info: 'info-circle' }[k] || 'check-circle';
    var node = el('div', 'toast toast--' + k,
      icon(name, 'ic-18') + '<span class="grow">' + esc(msg) + '</span>');
    node.setAttribute('role', 'status');
    toastHost().appendChild(node);
    setTimeout(function () {
      node.classList.add('out');
      setTimeout(function () { node.remove(); }, 200);
    }, 2800);
  }

  /* ==================== 模态框 / 确认框 ==================== */

  /* 开着的模态框的关闭函数。遮罩挂在 document.body 上（不在 content-container
     里），换页时 content.innerHTML 替换不掉它 —— 不主动关，弹窗会一直盖在新页面上，
     用户点哪儿都被遮罩接走，表现是「切了页但整个界面点不动」。
     所以开时登记、关时注销，换页前统一关掉（见 runPageCleanups）。 */
  var openModals = [];

  function closeOpenModals() {
    openModals.splice(0, openModals.length).forEach(function (close) {
      try { close(); } catch (e) { console.warn('关闭模态框失败', e); }
    });
  }

  /** modal({title, body, footer, size, onClose}) -> {el, close}
   *  body / footer 可以是 HTML 字符串或 DOM 节点。 */
  function modal(opt) {
    opt = opt || {};
    var ov = el('div', 'overlay');
    var box = el('div', 'modal' + (opt.size ? ' modal--' + opt.size : ''));
    box.setAttribute('role', 'dialog');
    box.setAttribute('aria-modal', 'true');

    var head = el('div', 'modal-head',
      (opt.icon ? icon(opt.icon, 'ic-18') : '') +
      '<h3>' + esc(opt.title || '') + '</h3>');
    var x = el('button', 'btn btn--ghost btn--icon', icon('times'));
    x.setAttribute('aria-label', '关闭');
    x.type = 'button';
    head.appendChild(x);
    box.appendChild(head);

    if (opt.body !== undefined && opt.body !== null && opt.body !== '') {
      var body = el('div', 'modal-body' + (opt.tight ? ' tight' : ''));
      if (typeof opt.body === 'string') body.innerHTML = opt.body; else body.appendChild(opt.body);
      box.appendChild(body);
    }
    if (opt.footer) {
      var foot = el('div', 'modal-foot');
      if (typeof opt.footer === 'string') foot.innerHTML = opt.footer; else foot.appendChild(opt.footer);
      box.appendChild(foot);
    }
    ov.appendChild(box);
    document.body.appendChild(ov);

    var closed = false;
    function close() {
      if (closed) return;
      closed = true;
      document.removeEventListener('keydown', onKey);
      ov.remove();
      var i = openModals.indexOf(close);
      if (i >= 0) openModals.splice(i, 1);
      if (opt.onClose) opt.onClose();
    }
    openModals.push(close);
    function onKey(e) { if (e.key === 'Escape') close(); }
    ov.addEventListener('click', function (e) {
      if (e.target === ov) close();                    // 点遮罩关，点内容不关
    });
    x.addEventListener('click', close);
    document.addEventListener('keydown', onKey);
    // 自动聚焦第一个输入框，键盘用户不用 Tab 找
    var first = box.querySelector('input, textarea, select');
    if (first) setTimeout(function () { first.focus(); }, 30);
    return { el: box, close: close };
  }

  /** 确认框，返回 Promise<boolean>。替代原生 confirm()。 */
  function confirm(opt) {
    if (typeof opt === 'string') opt = { body: opt };
    opt = opt || {};
    return new Promise(function (resolve) {
      var done = false;
      function finish(v) { if (!done) { done = true; resolve(v); } }

      // 按钮必须**在开壳之前**做好、当 footer 一起传进去。
      // 不能等 modal() 建完再往 .modal-foot 里塞：modal() 只在给了 footer 时
      // 才生成那个节点，没给的话 querySelector('.modal-foot') 拿到 null，
      // replaceWith 当场抛 TypeError —— 表现就是弹窗有标题、有正文，唯独
      // 一个按钮都没有，也就是「没地方点确认」。
      var foot = el('div', 'flex gap-2');
      var cancel = el('button', 'btn', esc(opt.cancelText || '取消'));
      cancel.type = 'button';
      var ok = el('button', 'btn ' + (opt.danger ? 'btn--danger' : 'btn--primary'),
                  esc(opt.okText || '确定'));
      ok.type = 'button';
      foot.appendChild(cancel); foot.appendChild(ok);

      var m = modal({
        title: opt.title || '确认操作',
        icon: opt.icon || (opt.danger ? 'exclamation-triangle' : 'info-circle'),
        size: 'sm',
        body: '<div class="text-sm muted">' + (opt.html || esc(opt.body || '')) + '</div>',
        footer: foot,
        onClose: function () { finish(false); },
      });
      cancel.addEventListener('click', function () { finish(false); m.close(); });
      ok.addEventListener('click', function () { finish(true); m.close(); });
      ok.focus();
    });
  }

  /* ==================== 请求 ==================== */

  /** fetch + JSON，并把各家不统一的响应契约归一：
   *    ok      = data.success ?? data.ok
   *    message = data.message ?? data.msg
   *  这样后端不用为了统一而改动（机器人代码也依赖着它们）。
   *  失败不抛异常，返回 {ok:false, message}，调用方少写 try/catch。 */
  function fetchJSON(url, opt) {
    opt = opt || {};
    var init = { method: opt.method || 'GET', headers: {} };
    if (opt.body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = typeof opt.body === 'string' ? opt.body : JSON.stringify(opt.body);
    }
    if (opt.form) init.body = opt.form;               // FormData，别设 Content-Type
    return fetch(url, init).then(function (r) {
      return r.text().then(function (t) {
        var data = {};
        try { data = t ? JSON.parse(t) : {}; } catch (e) {
          return { ok: false, status: r.status, message: r.ok ? '返回内容不是 JSON' : ('HTTP ' + r.status), raw: t };
        }
        // 有些接口（比如功能守卫的 toggle/reset）后端返回的是裸 null —— 因为对应的
        // Python 函数没有 return。把非对象一律当成空对象，调用方就不用到处判空。
        if (data === null || typeof data !== 'object') data = {};
        var ok = data.success !== undefined ? !!data.success
               : data.ok !== undefined ? !!data.ok : r.ok;
        var message = data.message !== undefined ? data.message
                    : data.msg !== undefined ? data.msg : '';
        return { ok: ok, status: r.status, message: message, data: data };
      });
    }).catch(function (e) {
      return { ok: false, status: 0, message: '网络错误: ' + (e && e.message ? e.message : e) };
    });
  }

  /** 给按钮加"进行中"状态，返回还原函数。避免每处都手写 innerHTML 保存/恢复。 */
  function busy(btn, text) {
    if (!btn) return function () {};
    var old = btn.innerHTML, wasDisabled = btn.disabled;
    btn.disabled = true;
    btn.innerHTML = icon('spinner', 'ic-spin') + ' ' + esc(text || '处理中...');
    return function () { btn.disabled = wasDisabled; btn.innerHTML = old; };
  }

  /* ==================== 状态占位 ==================== */

  function loadingInto(node, text) {
    if (node) node.innerHTML = '<div class="loading">' + icon('spinner', 'ic-spin ic-18') +
                               '<span>' + esc(text || '加载中...') + '</span></div>';
  }
  function emptyInto(node, text, sub, iconName) {
    if (!node) return;
    node.innerHTML = '<div class="empty">' + icon(iconName || 'inbox', 'ic-30') +
      '<b>' + esc(text || '暂无数据') + '</b>' +
      (sub ? '<p>' + esc(sub) + '</p>' : '') + '</div>';
  }
  function errorInto(node, text) {
    if (!node) return;
    node.innerHTML = '<div class="empty">' + icon('exclamation-circle', 'ic-30') +
      '<b style="color:var(--danger)">加载失败</b><p>' + esc(text || '') + '</p></div>';
  }

  /* ==================== 分页 ==================== */

  /** pagination({page, total, perPage, onChange}) -> DOM 节点，onChange(newPage) */
  function pagination(opt) {
    var perPage = opt.perPage || 20;
    var pages = Math.max(1, Math.ceil((opt.total || 0) / perPage));
    var page = Math.min(Math.max(1, opt.page || 1), pages);
    var wrap = el('div', 'pager');
    var mk = function (label, target, disabled, on) {
      var b = el('button', on ? 'on' : '', esc(label));
      b.type = 'button';
      b.disabled = !!disabled;
      if (!disabled && !on) b.addEventListener('click', function () { opt.onChange(target); });
      return b;
    };
    wrap.appendChild(mk('上一页', page - 1, page <= 1));
    var from = Math.max(1, page - 4), to = Math.min(pages, from + 8);
    from = Math.max(1, to - 8);
    for (var p = from; p <= to; p++) wrap.appendChild(mk(String(p), p, false, p === page));
    wrap.appendChild(mk('下一页', page + 1, page >= pages));
    return wrap;
  }

  /** 渲染一个「共 N 条 + 分页」的卡片页脚 */
  function pagerFoot(total, label) {
    var f = el('div', 'card-foot');
    f.appendChild(el('span', 'text-sm muted', esc(label || '') + '共 ' + (total || 0) + ' 条'));
    return f;
  }

  /* ==================== 主题 ==================== */
  /* 三态：'light' / 'dark' / 'auto'（跟随系统）。存的是**用户的选择**，
     实际生效的是 applyTheme 解析后的那个。这样「跟随系统」在系统切换时能跟上。 */

  var THEME_KEY = 'wm-theme';

  function storedTheme() {
    try {
      var t = localStorage.getItem(THEME_KEY);
      return (t === 'light' || t === 'dark') ? t : 'auto';
    } catch (e) { return 'auto'; }
  }
  function systemDark() {
    try { return window.matchMedia('(prefers-color-scheme: dark)').matches; }
    catch (e) { return false; }
  }
  function effectiveTheme() {
    var s = storedTheme();
    return s === 'auto' ? (systemDark() ? 'dark' : 'light') : s;
  }
  function syncToggles(eff) {
    document.querySelectorAll('[data-theme-toggle]').forEach(function (b) {
      b.title = eff === 'dark' ? '切换到浅色' : '切换到深色';
      var u = b.querySelector('use');
      if (u) u.setAttribute('href', ICON_URL + (eff === 'dark' ? '#i-sun-o' : '#i-moon-o'));
    });
    document.querySelectorAll('[data-theme-choice]').forEach(function (b) {
      b.classList.toggle('on', b.dataset.themeChoice === storedTheme());
    });
  }
  /** applyTheme('light' | 'dark' | 'auto')
   *  —— 不传参 = 按已存的选择重新解析（首屏、系统主题变化时用），**不落盘**。
   *
   *  这里必须区分「用户选的主题」和「当前该怎么显示」：只有前者才写
   *  localStorage。早先的实现是不管传没传都写，于是首屏那句 applyTheme()
   *  每次都把存的值冲成 'auto' —— 用户切了深色，一刷新就被重置回跟随系统，
   *  看着就像「切换主题没有保存」。 */
  function applyTheme(t) {
    var explicit = (t === 'light' || t === 'dark' || t === 'auto');
    if (explicit) {
      try { localStorage.setItem(THEME_KEY, t); } catch (e) {}
    }
    var s = explicit ? t : storedTheme();
    var eff = s === 'auto' ? (systemDark() ? 'dark' : 'light') : s;
    document.documentElement.setAttribute('data-theme', eff);
    syncToggles(eff);
  }
  function toggleTheme() {
    applyTheme(effectiveTheme() === 'dark' ? 'light' : 'dark');
  }

  // 「跟随系统」模式下，系统主题变了要跟着变
  try {
    window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', function () {
      if (storedTheme() === 'auto') applyTheme('auto');
    });
  } catch (e) { /* 老浏览器没有 addEventListener，忽略 */ }

  /* ==================== 群聊控制（共享组件） ==================== */
  /* 原来在 qqbot 管理页 / 彩票页 / 词云页 / 系统级 group_control 页各抄了一份，
     这里收成一份。用法：

         WM.groupControl(document.getElementById('gc'), 'qqbot');

     组件自己会拉群列表、渲染勾选、处理手动加群号和保存。 */

  function groupControl(container, feature, opt) {
    if (!container) return null;
    opt = opt || {};
    var api = opt.api || ('/api/group_control/' + encodeURIComponent(feature));
    var rows = [];

    container.innerHTML =
      '<div class="flex items-center between wrap gap-2 mb-3">' +
        '<div class="text-sm bold">启用的群</div>' +
        '<div class="flex gap-2">' +
          '<button class="btn btn--sm" data-gc-refresh type="button">' +
            icon('refresh', 'ic-13') + '重新拉取</button>' +
          '<button class="btn btn--sm btn--primary" data-gc-save type="button">保存</button>' +
        '</div>' +
      '</div>' +
      '<div data-gc-notice class="hidden mb-3"></div>' +
      '<div data-gc-list class="gc-list"></div>' +
      '<div class="mt-3 pt-3 flex gap-2" style="border-top:1px solid var(--border)">' +
        '<input class="input" data-gc-manual inputmode="numeric" placeholder="手动添加群号，例如 619473451">' +
        '<button class="btn" data-gc-add type="button">添加</button>' +
      '</div>' +
      '<p class="hint mt-2">未勾选任何群 = <b>本功能在所有群都不生效</b>。' +
        '保存后需要重载该插件才生效。</p>';

    var listEl = container.querySelector('[data-gc-list]');
    var noticeEl = container.querySelector('[data-gc-notice]');
    listEl.style.cssText = 'max-height:260px;overflow:auto;border:1px solid var(--border);' +
                           'border-radius:8px;padding:4px';

    function notice(text, kind) {
      if (!text) { noticeEl.classList.add('hidden'); return; }
      noticeEl.className = 'mb-3 alert alert--' + (kind || 'warn');
      noticeEl.innerHTML = icon(kind === 'warn' ? 'exclamation-triangle' : 'info-circle', 'ic-14') +
                           '<span>' + esc(text) + '</span>';
    }

    function render() {
      if (!rows.length) {
        emptyInto(listEl, '没有可选的群', '请用下面的输入框手动添加群号', 'users');
        return;
      }
      listEl.innerHTML = '';
      rows.forEach(function (row) {
        var label = el('label', 'check-row');
        var cb = el('input');
        cb.type = 'checkbox';
        cb.className = 'gc-check';
        cb.dataset.gid = row.id;
        cb.checked = !!row.picked;
        var span = el('span', 'name');
        var tail = '';
        if (row.source === 'configured') tail = ' <span class="badge badge--warn">不在群列表里</span>';
        else if (row.source === 'cached') tail = ' <span class="badge">来自缓存</span>';
        span.innerHTML = esc(row.id) + (row.name ? '（' + esc(row.name) + '）' : '') + tail;
        label.appendChild(cb);
        label.appendChild(span);
        listEl.appendChild(label);
      });
    }

    function load() {
      loadingInto(listEl, '正在拉取群列表...');
      notice('');
      fetchJSON(api).then(function (res) {
        if (!res.ok) { errorInto(listEl, res.message); return; }
        var d = res.data;
        rows = d.groups || [];
        // 已勾选但本轮没出现在候选里的，补进来 —— 否则保存时会被静默丢掉
        (d.selected || []).forEach(function (gid) {
          if (!rows.some(function (r) { return r.id === gid; })) {
            rows.push({ id: gid, name: '', picked: true, source: 'configured' });
          }
        });
        render();
        if (d.notice) notice(d.notice, 'warn');
      });
    }

    function collect() {
      var out = [];
      listEl.querySelectorAll('.gc-check').forEach(function (cb) {
        if (cb.checked) {
          var n = parseInt(cb.dataset.gid, 10);
          if (!isNaN(n)) out.push(n);
        }
      });
      return out;
    }

    function save() {
      var btn = container.querySelector('[data-gc-save]');
      var groups = collect();
      confirm({
        title: '保存群聊控制',
        body: groups.length ? '确认让本功能在这 ' + groups.length + ' 个群生效？'
                            : '确认保存为空？这样本功能在所有群都不生效。',
      }).then(function (yes) {
        if (!yes) return;
        var restore = busy(btn, '保存中...');
        fetchJSON(api, { method: 'POST', body: { groups: groups } }).then(function (res) {
          restore();
          if (res.ok) { toast(res.message || '已保存'); load(); }
          else toast(res.message || '保存失败', 'danger');
        });
      });
    }

    function addManual() {
      var input = container.querySelector('[data-gc-manual]');
      var raw = (input.value || '').trim();
      if (!/^\d+$/.test(raw)) { toast('群号必须是纯数字', 'danger'); return; }
      var gid = parseInt(raw, 10);
      var hit = null;
      rows.forEach(function (r) { if (r.id === gid) hit = r; });
      if (hit) hit.picked = true;
      else rows.push({ id: gid, name: '', picked: true, source: 'configured' });
      input.value = '';
      render();
    }

    container.querySelector('[data-gc-refresh]').addEventListener('click', load);
    container.querySelector('[data-gc-save]').addEventListener('click', save);
    container.querySelector('[data-gc-add]').addEventListener('click', addManual);
    container.querySelector('[data-gc-manual]').addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { e.preventDefault(); addManual(); }
    });

    load();
    return { reload: load, rows: function () { return rows; } };
  }

  /* ==================== 开关（纯 CSS，无需 JS） ==================== */
  /* 勾选态完全由 CSS 的 :checked 处理，所以这里**不需要**任何代码 ——
     原来每个页面手写的 updateToggleState() 统统删掉。

     结构可以是 <span class="switch"> 也可以是 <label>：能不能点中靠的是 CSS
     把 input 铺满整个开关（见 windmoon.css 的 .switch input），**不靠** label
     转发点击。全站绝大多数开关写的是 span，而 span 不会转发。 */

  /* ==================== 页面收尾 ==================== */
  /* 页面片段里的 setInterval / document 级监听器**不会**随 innerHTML 被替换而消失。
     不主动清，切几次页面就会有多个定时器在后台跑，然后对着已经不在 DOM 里的元素
     做操作报错。页面脚本用 WM.onPageCleanup(fn) 登记清理函数，框架在换页前统一执行。
     （队列用数组而不是单个槽位：qqbot 管理页那种折叠面板可能同时开着好几个子页。） */

  var pageCleanups = [];

  function onPageCleanup(fn) {
    if (typeof fn === 'function') pageCleanups.push(fn);
    return fn;
  }

  function runPageCleanups() {
    // 模态框挂在外壳外面（document.body），换页不会把它带走，先关掉
    closeOpenModals();
    var pending = pageCleanups.splice(0, pageCleanups.length);
    pending.forEach(function (fn) {
      try { fn(); } catch (e) { console.warn('页面清理失败', e); }
    });
  }

  /* ==================== 主面板外壳 ==================== */
  /* 侧边栏渲染 + hash 路由 + 用户信息 + 主题 + 窄屏抽屉。
     base.html 只留一个空壳，逻辑在这里，避免模板里堆 200 行脚本。 */

  function initShell() {
    var nav = document.getElementById('sidebar-nav');
    var content = document.getElementById('content-container');
    var DEFAULT_PAGE = 'dashboard';
    // #content-container 里**眼下真的渲染着**的是哪一页。loadContent 渲染成功才赋值，
    // 开始加载 / 加载失败时清空。navigateTo 靠它区分「首次加载」和「又点了一次当前项」。
    var shownPage = null;

    function getPageFromHash() {
      try { return decodeURIComponent(location.hash.replace(/^#\/?/, '')) || null; }
      catch (e) { return null; }
    }

    function setActive(page) {
      document.querySelectorAll('#sidebar-nav .nav-item').forEach(function (a) {
        a.classList.toggle('on', a.dataset.page === page);
      });
      var link = document.querySelector('#sidebar-nav .nav-item[data-page="' + page + '"]');
      // 命中的是二级项：把它所在的父项展开。不展开的话高亮藏在折叠里，
      // 侧边栏看着像什么都没选中。
      var parent = link && link.closest('.nav-parent');
      if (parent && !parent.classList.contains('open')) {
        parent.classList.add('open');
        var sub = parent.querySelector('.nav-sub');
        if (sub) sub.hidden = false;
        var head = parent.querySelector('.nav-item--parent');
        if (head) head.setAttribute('aria-expanded', 'true');
      }
      var crumb = document.getElementById('crumb');
      if (crumb) crumb.textContent = link ? link.dataset.name : '';
    }

    function executeScripts(root) {
      root.querySelectorAll('script').forEach(function (old) {
        var s = document.createElement('script');
        Array.prototype.forEach.call(old.attributes, function (a) { s.setAttribute(a.name, a.value); });
        s.textContent = old.textContent;
        old.parentNode.replaceChild(s, old);
      });
    }

    function loadContent(page) {
      runPageCleanups();      // 先让上一页收尾（清定时器 / 摘监听器）
      shownPage = null;       // 内容马上被换成「加载中」，DOM 里已经没有原来那页了
      content.setAttribute('aria-busy', 'true');
      loadingInto(content, '页面加载中...');
      fetch('/page/' + encodeURIComponent(page))
        .then(function (r) {
          return r.text().then(function (body) {
            if (r.ok) return body;
            // 4xx 时后端带的是一个 JSON 的 message（「你没有…插件的使用权限」之类），
            // 把它显示出来 —— 光一句 HTTP 403 没人看得懂发生了什么
            var msg = 'HTTP ' + r.status;
            try { msg = (JSON.parse(body) || {}).message || msg; } catch (e) {}
            throw new Error(msg);
          });
        })
        .then(function (html) {
          content.innerHTML = html;
          content.removeAttribute('aria-busy');
          executeScripts(content);
          content.scrollIntoView({ block: 'start' });
          window.scrollTo(0, 0);
          shownPage = page;     // 渲染成功，记下「现在 DOM 里是哪一页」
        })
        .catch(function (e) {
          content.removeAttribute('aria-busy');
          // 标题已经是「加载失败」，这里只放原因 —— 再写一遍「页面加载失败：」
          // 就成了「加载失败 / 页面加载失败：该页面只对管理员开放」
          errorInto(content, e.message);
        });
    }

    /* 跳页的公共入口。一条总规矩：**DOM 里已经渲染着这一页，就别再加载一遍** ——
       重新加载 = 重新 fetch + 重建 DOM + 重跑页面脚本，输入框里的内容、滚动位置、
       页面内的展开状态全被冲掉，而用户可能只是又点了一下同一个菜单项。
       能不能跳过看 shownPage：它只在 loadContent 渲染成功后才赋值，所以「还没渲染过」
       （首次加载）和「上次加载失败了」（loadContent 开头已清空）都照旧加载。 */
    function navigateTo(page, opts) {
      var updateHash = !opts || opts.updateHash !== false;
      if (!updateHash) {
        // hashchange 走这条。hash 变了不等于页要换：首屏 URL 上没有 hash 时，点一下
        // 当前项会把 hash 从空补成 #/dashboard（见下面的 else），要渲染的正是 DOM 里
        // 那一页，跳过即可（setActive 照旧，高亮不受影响）。
        if (shownPage !== page) loadContent(page);
        setActive(page);
        return;
      }
      var target = '#/' + page;
      if (location.hash === target) {
        // 这条分支有两位来客：①刷新时带着合法 hash 的**首次加载**（启动那句
        // navigateTo(hashPage, {updateHash: true}) 走的正是这里，hash 本来就是对的）；
        // ②用户又点了一次当前页。两位的 hash 长得一模一样，只能靠 shownPage 区分 ——
        // 不区分就是 ② 白刷一页，也就是这次报的 bug。
        if (shownPage !== page) loadContent(page);
        setActive(page);
      }
      else location.hash = target;                 // 交给 hashchange 统一处理，避免重复加载
    }

    /* ---- 二级菜单的开合状态 ---- */
    // 只记「用户手动开/关过哪些父项」。当前停在某个子页时一律展开，是另一条
    // 规则（见 parentNode / setActive），不写进这里 —— 否则翻页翻多了会把
    // localStorage 塞满一堆用户其实没动过的记录。

    var NAV_OPEN_KEY = 'wm-nav-open';

    function navOpenSet() {
      try {
        var v = JSON.parse(localStorage.getItem(NAV_OPEN_KEY) || '[]');
        return Array.isArray(v) ? v : [];
      } catch (e) { return []; }
    }
    function navSetOpen(page, on) {
      var set = navOpenSet().filter(function (p) { return p !== page; });
      if (on) set.push(page);
      try { localStorage.setItem(NAV_OPEN_KEY, JSON.stringify(set)); } catch (e) {}
    }

    /** 一个叶子条目（能点进去的页面）。 */
    function leafButton(item, extraClass) {
      var a = el('button', 'nav-item' + (extraClass ? ' ' + extraClass : ''));
      a.type = 'button';
      a.dataset.page = item.page;
      a.dataset.name = item.name;
      a.innerHTML = icon(String(item.icon || 'fa-cube').replace(/^fa-/, '')) +
                    '<span>' + esc(item.name) + '</span>';
      a.addEventListener('click', function () {
        navigateTo(item.page);
        closeDrawer();
      });
      return a;
    }

    /** 带子项的条目：默认整行是个开合按钮，不跳转（它是分组，不是一个页面）。
     *  但功能模块的分类总览（item.overview）自己也是一页：点它先跳过去并展开，
     *  已经停在该总览页时再点一次才是收合。「面板设置」那种纯分组不传 overview，
     *  行为不变。 */
    function parentNode(item, kids, activePage) {
      var wrap = el('div', 'nav-parent');
      var head = el('button', 'nav-item nav-item--parent');
      head.type = 'button';
      if (item.overview && item.page) {
        head.dataset.page = item.page;
        head.dataset.name = item.name;
      }
      head.innerHTML = icon(String(item.icon || 'fa-cube').replace(/^fa-/, '')) +
                       '<span>' + esc(item.name) + '</span>' +
                       icon('chevron-down', 'nav-caret');
      var list = el('div', 'nav-sub');
      kids.forEach(function (c) { list.appendChild(leafButton(c, 'nav-item--child')); });

      // 展开状态两头决定：用户手动开合的记在 localStorage；另外只要当前就停在
      // 某个子页上，一律强制展开 —— 否则刷新一次高亮就藏进折叠里了。
      function setOpen(on) {
        wrap.classList.toggle('open', on);
        list.hidden = !on;
        head.setAttribute('aria-expanded', on ? 'true' : 'false');
      }
      var onActive = kids.some(function (c) { return c.page === activePage; });
      setOpen(onActive || navOpenSet().indexOf(item.page) >= 0);
      head.addEventListener('click', function () {
        if (item.overview && item.page && getPageFromHash() !== item.page) {
          setOpen(true);
          navSetOpen(item.page, true);
          navigateTo(item.page);
          return;
        }
        var on = !wrap.classList.contains('open');
        setOpen(on);
        navSetOpen(item.page, on);
      });
      wrap.appendChild(head);
      wrap.appendChild(list);
      return wrap;
    }

    /** 按服务端给的分组渲染侧边栏。
     *  分组、组内顺序、哪一项被隐藏，全部由 /api/sidebar 决定 —— 布局是存在
     *  服务端的，前端不该自己再算一遍（否则改完布局得等所有浏览器各刷一次）。 */
    function buildMenu(groups) {
      var activePage = getPageFromHash();
      nav.innerHTML = '';
      (groups || []).forEach(function (group) {
        var items = (group.items || []).filter(function (it) { return !it.hidden; });
        if (!items.length) return;             // 整组都藏了就整组不画，别留个空标题
        var box = el('div', 'nav-group');
        if (group.label) box.appendChild(el('div', 'nav-label', esc(group.label)));
        items.forEach(function (item) {
          var kids = (item.children || []).filter(function (c) { return !c.hidden; });
          box.appendChild(kids.length ? parentNode(item, kids, activePage)
                                      : leafButton(item));
        });
        nav.appendChild(box);
      });
    }

    /** 拉侧边栏并渲染。返回一个 Promise，解析成分组数组。 */
    function loadSidebar() {
      return fetchJSON('/api/sidebar').then(function (res) {
        var groups = (res.data && res.data.groups) || [];
        buildMenu(groups);
        return groups;
      });
    }
    sidebarReloader = loadSidebar;      // 供 WM.reloadSidebar 用（见文件顶部说明）

    function visiblePages(groups) {
      var pages = [];
      (groups || []).forEach(function (g) {
        (g.items || []).forEach(function (it) {
          var kids = it.children || [];
          if (kids.length) {
            // 父项自己不是页面，能跳过去的是它底下那几项
            kids.forEach(function (c) { if (!c.hidden) pages.push(c.page); });
          } else if (!it.hidden) {
            pages.push(it.page);
          }
        });
      });
      return pages;
    }

    function openDrawer() {
      document.getElementById('sidebar').classList.add('open');
      if (!document.getElementById('wm-scrim')) {
        var s = el('div', 'scrim');
        s.id = 'wm-scrim';
        s.addEventListener('click', closeDrawer);
        document.body.appendChild(s);
      }
    }
    function closeDrawer() {
      document.getElementById('sidebar').classList.remove('open');
      var s = document.getElementById('wm-scrim');
      if (s) s.remove();
    }

    function loadUser() {
      fetchJSON('/api/user').then(function (res) {
        if (!res.ok) return;
        var name = res.data.username || '未知';
        var role = res.data.role === 'admin' ? '管理员' : '普通用户';
        var n = document.getElementById('current-username');
        if (n) n.textContent = name;
        var r = document.getElementById('current-role');
        if (r) r.textContent = role;
        var av = document.getElementById('current-avatar');
        if (av) av.textContent = name.slice(0, 2).toUpperCase();
        // 侧边栏里有哪些项由服务端按权限决定（/api/sidebar），这里不再自己藏东西 ——
        // 前端藏只是遮丑，直接敲 URL 照样进得去。
      });
    }

    document.getElementById('logout-btn').addEventListener('click', function () {
      confirm({ title: '退出登录', body: '确定要退出当前账号吗？' }).then(function (yes) {
        if (!yes) return;
        fetchJSON('/api/logout', { method: 'POST' }).then(function () {
          window.location.href = '/login';
        });
      });
    });
    document.querySelectorAll('[data-theme-toggle]').forEach(function (b) {
      b.addEventListener('click', toggleTheme);
    });
    var burger = document.getElementById('burger');
    if (burger) burger.addEventListener('click', openDrawer);
    document.querySelectorAll('[data-drawer-close]').forEach(function (b) {
      b.addEventListener('click', closeDrawer);
    });

    window.addEventListener('hashchange', function () {
      navigateTo(getPageFromHash() || DEFAULT_PAGE, { updateHash: false });
    });

    loadSidebar().then(function (groups) {
      var hashPage = getPageFromHash();
      var valid = hashPage && visiblePages(groups).indexOf(hashPage) >= 0;
      if (hashPage && !valid) history.replaceState(null, '', location.pathname + location.search);
      navigateTo(valid ? hashPage : DEFAULT_PAGE, { updateHash: !!valid });
    }).catch(function () {
      errorInto(nav, '侧边栏加载失败');
      content.innerHTML = '';
    });

    loadUser();
  }

  /* ==================== 复制 ==================== */

  /** 复制文本到剪贴板，返回 Promise<boolean>。
   *  navigator.clipboard 只在**安全上下文**（https 或 localhost）才有 ——
   *  面板常常跑在局域网 http 上，那里它是 undefined，所以必须有 execCommand 兜底，
   *  否则「复制」按钮点下去毫无反应。 */
  function copyText(text) {
    text = String(text == null ? '' : text);
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text).then(
        function () { return true; },
        function () { return legacyCopy(text); });
    }
    return Promise.resolve(legacyCopy(text));
  }

  function legacyCopy(text) {
    try {
      var ta = el('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.top = '-1000px';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      var ok = document.execCommand('copy');
      ta.remove();
      return ok;
    } catch (e) {
      return false;
    }
  }

  /* ==================== 导出 ==================== */

  window.WM = {
    esc: esc, icon: icon, el: el,
    toast: toast, modal: modal, confirm: confirm,
    fetchJSON: fetchJSON, busy: busy,
    copy: copyText,
    fmtTime: fmtTime, fmtDur: fmtDur,
    loadingInto: loadingInto, emptyInto: emptyInto, errorInto: errorInto,
    pagination: pagination, pagerFoot: pagerFoot,
    theme: { stored: storedTheme, effective: effectiveTheme, apply: applyTheme, toggle: toggleTheme },
    groupControl: groupControl,
    onPageCleanup: onPageCleanup,
    runPageCleanups: runPageCleanups,
    initShell: initShell,
    reloadSidebar: reloadSidebar,
    ICON_URL: ICON_URL,
  };

  // 首屏就把主题定好，避免闪一下白
  applyTheme();
})();
