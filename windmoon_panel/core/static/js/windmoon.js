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

   「MC 服务器」各页的页面公共件 K（原来在 core/mc/web/kit.py 的 JS_KIT 字符串里，
   被十几个页面各自内联一份）也收在这里：WM.kit() 每次给页面一个新的实例，
   页面脚本开头一句 `var K = WM.kit();` 就行。外壳只加载本文件一次，K 就只传一次。
   ========================================================================== */
(function () {
  'use strict';
  if (window.WM) return;                       // 重复注入直接返回

  var ICON_URL = '/static/icons.svg';

  /* ---- 布局编辑模式（侧边栏） ----
     开关状态存 localStorage；真正的编辑器（渲染 / 拖动 / 保存）在 initShell 里，
     因为它要拿侧边栏容器 nav 和 loadSidebar。外层只留状态函数和 enter/exit 的
     转发壳 —— WM 导出对象在外层求值，直接引用 initShell 内层的函数会抛
     ReferenceError 把整个文件带崩。 */
  var LAYOUT_EDIT_KEY = 'wm-layout-edit';
  var layoutEditorImpl = null;      // initShell 运行时装进来 {enter, exit}

  /** 布局编辑模式是否开着。'1' = 开（系统设置页开关的落点）。 */
  function editEnabled() {
    try { return localStorage.getItem(LAYOUT_EDIT_KEY) === '1'; }
    catch (e) { return false; }
  }

  /** 编辑模式每次变化（不管从哪个入口）都广播 wm:layedit —— 系统设置页的
      「编辑侧边栏」按钮要跟着亮 / 灭，包括侧边栏里「退出编辑」的那一次。 */
  function fireLayEdit() {
    try {
      document.dispatchEvent(new CustomEvent('wm:layedit',
        { detail: { enabled: editEnabled() } }));
    } catch (e) { /* 老浏览器没有 CustomEvent 就算了，只是按钮状态不跟手 */ }
  }

  /** WM.layoutEditor.setEnabled(on)：写/删标记后立刻进入 / 退出编辑模式。
      initShell 还没跑过时只记状态，等 initShell 启动时按标记自动进入。 */
  function setEditEnabled(on) {
    try {
      if (on) localStorage.setItem(LAYOUT_EDIT_KEY, '1');
      else localStorage.removeItem(LAYOUT_EDIT_KEY);
    } catch (e) { /* localStorage 被禁只影响「刷新后还记得」，不影响本次 */ }
    fireLayEdit();
    if (!layoutEditorImpl) return;
    if (on) layoutEditorImpl.enter();
    else layoutEditorImpl.exit();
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

  /** 字节数 -> "1.5 GB"。null / undefined 显示 –（磁盘、内存的量都走它）。 */
  function fmtBytes(n) {
    if (n === null || n === undefined) return '–';
    var u = ['B', 'KB', 'MB', 'GB', 'TB'], i = 0, v = Number(n);
    while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
    return (v >= 100 || i === 0 ? Math.round(v) : v.toFixed(1)) + ' ' + u[i];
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

  /* 换页时 closeOpenModals() 会一口气关掉所有框：页面本身马上要被替换，把焦点
     还给一个马上就消失的元素没有意义（最后还是掉回 body），用这个标记跳过还焦。 */
  var skipFocusRestore = false;

  function closeOpenModals() {
    skipFocusRestore = true;
    try {
      openModals.splice(0, openModals.length).forEach(function (close) {
        try { close(); } catch (e) { console.warn('关闭模态框失败', e); }
      });
    } finally {
      skipFocusRestore = false;
    }
  }

  /* 焦点陷阱 / 还焦用来筛「现在真能聚焦」的元素：disabled 的、tabindex=-1 的、
     没布局（hidden / display:none）的都不算。 */
  var FOCUSABLE_SEL = 'a[href], button, input, select, textarea, [tabindex]';

  function focusablesIn(box) {
    return Array.prototype.filter.call(box.querySelectorAll(FOCUSABLE_SEL), function (n) {
      return !n.disabled && n.tabIndex >= 0 && n.getAttribute('tabindex') !== '-1' &&
             n.getClientRects().length > 0;
    });
  }

  /** modal({title, body | bodyHtml | text, footer, size, tight, onClose, icon})
   *  -> {el, close}
   *
   *  正文三选一（几个都给了就按这个顺序取第一个非空的）：
   *    body      DOM 节点，或 HTML 字符串。**字符串按 HTML 原样写进 innerHTML** ——
   *              这是历史兼容路径（插件文档里一直是「HTML 字符串或 DOM 节点」，
   *              第三方插件可能还在用，不能改默认值），所以拼进去的动态数据
   *              （用户名 / 服务器名 / 群名 / 玩家名…）必须先 esc()；
   *    bodyHtml  明确的 HTML 字符串。新代码要传 HTML 请用它 —— 名字就把
   *              「这是 HTML、数据要自己转义」写在脸上；
   *    text      纯文本，modal 自己转义，包一层 .text-sm。动态数据直接拼就行。
   *  footer 同 body：DOM 节点或 HTML 字符串（按钮排）。
   *
   *  焦点：开着时 Tab / Shift+Tab 只在最上面那层框里循环；关掉后把焦点还给打开
   *  它的元素 —— 以前关掉后焦点掉到 body，键盘用户得从页面顶部重新 Tab 一遍。 */
  function modal(opt) {
    opt = opt || {};
    var opener = document.activeElement;
    var ov = el('div', 'overlay');
    var box = el('div', 'modal' + (opt.size ? ' modal--' + opt.size : ''));
    box.setAttribute('role', 'dialog');
    box.setAttribute('aria-modal', 'true');
    box.setAttribute('tabindex', '-1');   // 框里没有可聚焦元素时焦点至少能落在框上

    var head = el('div', 'modal-head',
      (opt.icon ? icon(opt.icon, 'ic-18') : '') +
      '<h3>' + esc(opt.title || '') + '</h3>');
    var x = el('button', 'btn btn--ghost btn--icon', icon('times'));
    x.setAttribute('aria-label', '关闭');
    x.type = 'button';
    head.appendChild(x);
    box.appendChild(head);

    var hasText = opt.text !== undefined && opt.text !== null && opt.text !== '';
    var body = (opt.body !== undefined && opt.body !== null && opt.body !== '')
      ? opt.body : opt.bodyHtml;
    if (hasText) {
      var tbody = el('div', 'modal-body' + (opt.tight ? ' tight' : ''));
      var tpara = el('div', 'text-sm');
      tpara.textContent = String(opt.text);
      tbody.appendChild(tpara);
      box.appendChild(tbody);
    } else if (body !== undefined && body !== null && body !== '') {
      var bodyBox = el('div', 'modal-body' + (opt.tight ? ' tight' : ''));
      if (typeof body === 'string') bodyBox.innerHTML = body; else bodyBox.appendChild(body);
      box.appendChild(bodyBox);
    }
    if (opt.footer) {
      var foot = el('div', 'modal-foot');
      if (typeof opt.footer === 'string') foot.innerHTML = opt.footer; else foot.appendChild(opt.footer);
      box.appendChild(foot);
    }
    ov.appendChild(box);
    document.body.appendChild(ov);

    var closed = false;
    /* 还焦：打开者还在页面里才还；用户已经把焦点挪到框外别的元素上就不抢回来。 */
    function restoreFocus() {
      if (skipFocusRestore) return;
      if (!opener || opener === document.body || !document.body.contains(opener)) return;
      var cur = document.activeElement;
      if (cur && cur !== document.body && cur !== opener) return;
      try { opener.focus(); } catch (e) { /* 不可聚焦的元素就算了 */ }
    }
    function close() {
      if (closed) return;
      closed = true;
      document.removeEventListener('keydown', onKey);
      ov.remove();
      var i = openModals.indexOf(close);
      if (i >= 0) openModals.splice(i, 1);
      // 还焦要放在 onClose **之前**：onClose 里常常接着开下一个框（详情 → 编辑），
      // 那个框记下的「打开者」才是正确的元素；晚一步记下的就是 body 了
      restoreFocus();
      if (opt.onClose) opt.onClose();
    }
    openModals.push(close);
    function onKey(e) {
      if (e.key === 'Escape') { close(); return; }    // 行为不变：开着的框一起关
      if (e.key !== 'Tab') return;
      // 焦点循环只归最上面那层框管。下层框的处理器要是也插手，会把焦点从上层框里
      // 抢走（确认框叠在详情框上时按 Tab 就会跳到被盖住的那层去）
      if (openModals[openModals.length - 1] !== close) return;
      var list = focusablesIn(box);
      if (!list.length) { e.preventDefault(); box.focus(); return; }
      var first = list[0], last = list[list.length - 1], cur = document.activeElement;
      if (e.shiftKey) {
        if (cur === first || !box.contains(cur)) { e.preventDefault(); last.focus(); }
      } else if (cur === last || !box.contains(cur)) {
        e.preventDefault(); first.focus();
      }
    }
    ov.addEventListener('click', function (e) {
      if (e.target === ov) close();                    // 点遮罩关，点内容不关
    });
    x.addEventListener('click', close);
    document.addEventListener('keydown', onKey);
    // 自动聚焦第一个输入框，键盘用户不用 Tab 找
    var first = box.querySelector('input, textarea, select');
    if (first) setTimeout(function () { if (!closed) first.focus(); }, 30);
    return { el: box, close: close };
  }

  /** 确认框，返回 Promise<boolean>。替代原生 confirm()。
   *   body      **纯文本**，这里统一转义 —— 用户名、服务器名这类动态数据直接拼进来
   *             就行，不要先 esc()（会二次转义，显示成 &lt;…）；
   *   bodyHtml  HTML（动态数据自己 esc()）；`html` 是它的旧名，继续认。 */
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

      var html = opt.bodyHtml || opt.html || '';
      var m = modal({
        title: opt.title || '确认操作',
        icon: opt.icon || (opt.danger ? 'exclamation-triangle' : 'info-circle'),
        size: 'sm',
        bodyHtml: '<div class="text-sm muted">' + (html || esc(opt.body || '')) + '</div>',
        footer: foot,
        onClose: function () { finish(false); },
      });
      cancel.addEventListener('click', function () { finish(false); m.close(); });
      ok.addEventListener('click', function () { finish(true); m.close(); });
      ok.focus();
    });
  }

  /* ==================== 请求 ==================== */

  /* 登录态失效时的统一出口。
     面板是「外壳 + /page/* 注入」的单页结构：会话过期后，接口回 401，
     /page/* 会被 302 到 /login 并让 fetch 自动跟过去 —— 如果不拦，登录页
     HTML 就会被当成页面片段塞进 #content-container，出现「侧边栏还在、
     内容区变成登录框」的半登录状态。只能整页跳，把外壳一起清掉。 */
  var sessionRedirecting = false;

  function sessionExpired() {
    if (sessionRedirecting) return;
    sessionRedirecting = true;
    if (location.pathname === '/login') return;   // 已经在登录页，别自己跳自己
    // 带上当前地址，登录后回到原来那一页（login.html 只接受站内路径）
    var next = location.pathname + location.search + location.hash;
    location.href = '/login?next=' + encodeURIComponent(next);
  }

  /** 这次响应是不是「被重定向到了登录页」。会话过期时 /page/* 走的就是这条路。 */
  function isLoginRedirect(r) {
    if (!r.redirected) return false;
    try { return new URL(r.url, location.href).pathname === '/login'; }
    catch (e) { return /\/login(?:[?#]|$)/.test(r.url || ''); }
  }

  /** 主动确认一次登录态。401 由 fetchJSON 统一处理（整页跳登录页）。 */
  function checkSession() {
    if (sessionRedirecting) return;
    fetchJSON('/api/user');
  }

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
      // 会话过期：接口回 401，页面型接口会被重定向到登录页。
      // 统一整页跳回登录页，不再往下走 JSON 解析。
      if (r.status === 401 || isLoginRedirect(r)) {
        sessionExpired();
        return { ok: false, status: r.status, message: '登录已过期，请重新登录', data: {} };
      }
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

  /** pagination({page, total, perPage, onChange}) -> DOM 节点，onChange(newPage)
   *
   *  首尾两个按钮（首页 / 尾页）夹在「上一页」「下一页」外侧：会话列表有
   *  几百条、几十页的时候，光靠「上一页」要点很多下。处在边界上时按钮置灰
   *  （disabled），点了没反应。 */
  function pagination(opt) {
    var perPage = opt.perPage || 20;
    var pages = Math.max(1, Math.ceil((opt.total || 0) / perPage));
    var page = Math.min(Math.max(1, opt.page || 1), pages);
    var wrap = el('div', 'pager');
    var mk = function (label, target, disabled, on, title) {
      var b = el('button', on ? 'on' : '', esc(label));
      b.type = 'button';
      b.disabled = !!disabled;
      if (title) b.title = title;
      if (!disabled && !on) b.addEventListener('click', function () { opt.onChange(target); });
      return b;
    };
    wrap.appendChild(mk('首页', 1, page <= 1, false, '第一页'));
    wrap.appendChild(mk('上一页', page - 1, page <= 1));
    var from = Math.max(1, page - 4), to = Math.min(pages, from + 8);
    from = Math.max(1, to - 8);
    for (var p = from; p <= to; p++) wrap.appendChild(mk(String(p), p, false, p === page));
    wrap.appendChild(mk('下一页', page + 1, page >= pages));
    wrap.appendChild(mk('尾页', pages, page >= pages, false, '最后一页'));
    return wrap;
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
        '<input class="input" data-gc-manual inputmode="numeric" placeholder="手动添加群号，例如 123456789">' +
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

  /* ==================== 页面公共件 K ====================
     「MC 服务器」十几个页面共用的前端小工具集（请求 / 格式化 / 列表控制器 /
     表单弹窗 / 自动刷新定时器）。原来是一段 14.7KB 的 JS_KIT 字符串
     （core/mc/web/kit.py），每个页面各内联一份 —— 每切一页就重下一遍。
     现在外壳只加载本文件一次，页面脚本开头一句 `var K = WM.kit();` 就能用。

     为什么是「每页一个实例」而不是全局挂一个 K：K.page() 要回答「调用我的那一页
     还在不在」。所有 MC 页面的根节点都叫 id="mc-root"，只看这个 id 存不存在的话，
     从一页切到另一页时恒真，旧页面的回调会继续去动新页面的 DOM。所以每个页面在
     脚本开头（刚注入、DOM 还是自己的那一刻）调 WM.kit()，把当时的 root 存下来，
     之后比对元素引用 —— 同一个 #content-container 会反复换页，换页后根节点必是
     另一个元素。 */
  function createKit() {
    var root = document.getElementById('mc-root');
    var K = {};
    K.esc = WM.esc;

    /* 页面可能在请求返回前就被换掉（侧边栏点了别的页），回调里先探一下 */
    K.page = function () { return !!root && document.getElementById('mc-root') === root; };

    /* ---------- 请求 ---------- */
    K.get = function (url, params) {
      var q = [];
      for (var k in (params || {})) {
        var v = params[k];
        if (v === '' || v == null) continue;
        q.push(encodeURIComponent(k) + '=' + encodeURIComponent(v));
      }
      return WM.fetchJSON(url + (q.length ? (url.indexOf('?') < 0 ? '?' : '&') + q.join('&') : ''));
    };
    K.post = function (url, data) { return WM.fetchJSON(url, { method: 'POST', body: data || {} }); };

    /* 按钮防重复点击：K.run(btn, () => promise) */
    K.run = function (btn, fn) {
      if (btn && btn.disabled) return;
      var restore = btn ? WM.busy(btn) : function () {};
      Promise.resolve().then(fn).catch(function (err) {
        WM.toast((err && err.message) || '操作失败', 'danger');
      }).then(function () { restore(); });
    };

    /* ---------- 格式化 ---------- */
    K.ts = function (v, withTime) { return v ? WM.fmtTime(v, withTime !== false) : '–'; };
    K.ago = function (v) {
      if (!v) return '–';
      var d = typeof v === 'number' ? v : Math.floor(new Date(v.replace(' ', 'T')).getTime() / 1000);
      var s = Math.floor(Date.now() / 1000) - d;
      if (isNaN(s)) return '–';
      if (s < 5) return '刚刚';
      if (s < 0) return WM.fmtTime(v, false);
      return WM.fmtDur(s) + '前';
    };
    K.badge = function (text, kind, title) {
      return '<span class="badge' + (kind ? ' badge--' + kind : '') + '"' +
             (title ? ' title="' + K.esc(title) + '"' : '') + '>' + K.esc(text) + '</span>';
    };
    K.dot = function (on, onText, offText) {
      return on ? '<span class="badge badge--ok"><i class="dot dot-live"></i>' + K.esc(onText) + '</span>'
                : '<span class="badge"><i class="dot"></i>' + K.esc(offText) + '</span>';
    };
    K.icon = function (name, cls) {
      return '<svg class="ic ' + (cls || 'ic-13') + '"><use href="/static/icons.svg#i-' + name + '"></use></svg>';
    };

    /* 头像：底下永远垫一个首字母，图片加载成功后再盖上去。
       QQ 头像有防盗链，onerror 时直接移除图片，不会留个破图。 */
    K.avatar = function (name, url, size) {
      var s = size || 32;
      var txt = K.esc(String(name || '?').trim().slice(0, 1).toUpperCase() || '?');
      var st = 'width:' + s + 'px;height:' + s + 'px;border-radius:50%;flex-shrink:0';
      var base = '<span style="' + st + ';background:var(--surface-2);display:inline-flex;' +
                 'align-items:center;justify-content:center;font-weight:600;color:var(--text-2);' +
                 'font-size:' + Math.round(s * 0.42) + 'px">' + txt + '</span>';
      if (!url) return base;
      return '<span style="position:relative;display:inline-flex;' + st + '">' + base +
             '<img src="' + K.esc(url) + '" alt="" loading="lazy" style="position:absolute;inset:0;' +
             st + ';object-fit:cover" onerror="this.remove()"></span>';
    };

    /* ---------- 空态 / 分隔 ---------- */
    K.empty = function (box, opt) {
      opt = opt || {};
      WM.emptyInto(box, opt.title || '还没有数据', opt.body || '', opt.icon || 'inbox');
    };
    K.field = function (label, value) {
      return '<div><div class="text-xs muted">' + K.esc(label) + '</div>' +
             '<div style="word-break:break-all">' + (value == null || value === '' ? '–' : K.esc(String(value))) + '</div></div>';
    };

    /* ---------- 列表页控制器 ----------
       cfg: { el, foot, url, perPage, row(row), empty:{}, loadingText, onData(data, state) } */
    K.list = function (cfg) {
      var S = { rows: [], page: 1, total: 0, kw: '', extra: {}, loaded: false };
      var per = cfg.perPage || 30;

      function box() { return document.getElementById(cfg.el); }
      function foot() { return cfg.foot ? document.getElementById(cfg.foot) : null; }

      function paint() {
        var b = box();
        if (!b) return;
        if (!S.rows.length) {
          var filtered = S.kw || Object.keys(S.extra).length;
          K.empty(b, filtered
            ? { icon: 'search', title: '没有匹配的记录', body: '换个关键词或筛选条件试试' }
            : (cfg.empty || {}));
        } else {
          b.innerHTML = S.rows.map(cfg.row).join('');
        }
        var f = foot();
        if (!f) return;
        if (!S.rows.length || S.total <= per) { f.hidden = true; f.innerHTML = ''; return; }
        f.hidden = false;
        f.innerHTML = '';
        f.appendChild(WM.el('span', 'text-sm muted', '共 ' + S.total + ' 条'));
        var pager = WM.pagination({
          page: S.page, total: S.total, perPage: per,
          onChange: function (p) { S.page = p; load(false); }
        });
        pager.style.marginLeft = 'auto';
        f.appendChild(pager);
      }

      /* 列表加载期先摆几行骨架占位 —— 数据回来整块替换。比一行「加载中…」
         文字好读：占位行高跟真数据行接近，到位时页面不怎么跳。 */
      function skelRows(n) {
        var rows = '';
        for (var i = 0; i < (n || 6); i++) {
          rows += '<div class="sk-row" style="padding:11px 0">'
                + '<div class="sk" style="width:120px;flex:none"></div>'
                + '<div class="sk" style="flex:1"></div>'
                + '<div class="sk" style="width:64px;flex:none"></div>'
                + '</div>';
        }
        return '<div class="sk-table">' + rows + '</div>';
      }

      function load(showLoading) {
        var b = box();
        if (!b) return Promise.resolve();
        if (showLoading) {
          b.innerHTML = skelRows(cfg.skelRows);
        }
        var params = { page: S.page, limit: per };
        if (S.kw) params.q = S.kw;
        for (var k in S.extra) params[k] = S.extra[k];
        return K.get(cfg.url, params).then(function (res) {
          if (!box()) return;                       // 页面切走了，别再动 DOM
          if (!res.ok) { WM.errorInto(box(), res.message); return; }
          var d = res.data || {};
          S.rows = d.items || [];
          S.total = d.total == null ? S.rows.length : d.total;
          if (d.page) S.page = d.page;
          S.loaded = true;
          /* onData 在 paint() **之前**跑：回调常常是「把接口返回的字典存起来，
             让 row() 用得上」（比如活跃分组的名字）。晚一步的话首页那一帧
             就渲染不出来。 */
          if (cfg.onData) cfg.onData(d, S);
          paint();
        });
      }

      return {
        state: S,
        load: load,
        refresh: function () { return load(false); },
        reload: function () { S.page = 1; return load(false); },
        keyword: function (kw) { S.kw = (kw || '').trim(); S.page = 1; return load(false); },
        filter: function (k, v) {
          if (v === '' || v == null) delete S.extra[k]; else S.extra[k] = v;
          S.page = 1;
          return load(false);
        }
      };
    };

    /* 搜索框接线：输入防抖 + 回车立即触发 */
    K.search = function (inputId, run, delay) {
      var el = document.getElementById(inputId);
      if (!el) return;
      var t = null;
      el.addEventListener('input', function () {
        clearTimeout(t);
        t = setTimeout(function () { run(el.value); }, delay == null ? 320 : delay);
      });
      el.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') { clearTimeout(t); run(el.value); }
      });
      return el;
    };

    /* 分段按钮接线：点击切换 .on 并回调 value */
    K.segs = function (root, run) {
      var host = typeof root === 'string' ? document.getElementById(root) : root;
      if (!host) return;
      host.addEventListener('click', function (e) {
        var btn = e.target.closest('[data-seg]');
        if (!btn) return;
        var all = host.querySelectorAll('[data-seg]');
        for (var i = 0; i < all.length; i++) all[i].classList.remove('on');
        btn.classList.add('on');
        run(btn.dataset.seg);
      });
    };

    /* ---------- 表单弹窗 ----------
       fields: {k, label, type, value, hint, placeholder, options, rows, min, max, inputmode}
       type: text/number/textarea/select/switch/static/password
       intro 与 type=static 的 value 是**HTML**（要放 <code>、文件选择按钮这类东西），
       调用方拼动态数据进去要自己 K.esc；其余字段的 value / label / hint / placeholder
       都由这里统一转义。
       onSubmit(values, ctx) 返回：false=不关窗；Promise 解析 false=不关窗；其他=关闭 */
    K.formModal = function (cfg) {
      var fields = cfg.fields || [];
      function ctrl(f) {
        var v = f.value == null ? '' : f.value;
        var attrs = ' data-f="' + f.k + '"';
        if (f.type === 'switch') {
          return '<span class="switch shrink-0"><input type="checkbox"' + attrs + (v ? ' checked' : '') + '><i></i></span>';
        }
        if (f.type === 'select') {
          return '<select class="input"' + attrs + '>' + (f.options || []).map(function (o) {
            return '<option value="' + K.esc(o.value) + '"' +
                   (String(o.value) === String(v) ? ' selected' : '') + '>' + K.esc(o.label) + '</option>';
          }).join('') + '</select>';
        }
        if (f.type === 'textarea') {
          return '<textarea class="input"' + attrs + ' rows="' + (f.rows || 4) + '"' +
                 (f.placeholder ? ' placeholder="' + K.esc(f.placeholder) + '"' : '') + '>' +
                 K.esc(v) + '</textarea>';
        }
        if (f.type === 'static') return '<div class="text-sm">' + v + '</div>';
        return '<input class="input"' + attrs + ' type="' + (f.type || 'text') + '" value="' + K.esc(v) + '"' +
               (f.placeholder ? ' placeholder="' + K.esc(f.placeholder) + '"' : '') +
               (f.min != null ? ' min="' + f.min + '"' : '') +
               (f.max != null ? ' max="' + f.max + '"' : '') +
               (f.inputmode ? ' inputmode="' + f.inputmode + '"' : '') + '>';
      }
      var html = (cfg.intro ? '<p class="text-sm muted" style="margin-bottom:14px">' + cfg.intro + '</p>' : '') +
        fields.map(function (f) {
          if (f.type === 'switch') {
            return '<div class="row between items-center" style="margin-bottom:14px">' +
                   '<div style="min-width:0"><div class="text-sm">' + K.esc(f.label) + '</div>' +
                   (f.hint ? '<div class="hint">' + K.esc(f.hint) + '</div>' : '') + '</div>' +
                   ctrl(f) + '</div>';
          }
          return '<div style="margin-bottom:14px"><label class="text-sm">' + K.esc(f.label) + '</label>' +
                 '<div class="mt-1">' + ctrl(f) + '</div>' +
                 (f.hint ? '<p class="hint mt-1">' + K.esc(f.hint) + '</p>' : '') + '</div>';
        }).join('');
      var m = WM.modal({
        title: cfg.title, icon: cfg.icon || 'edit', size: cfg.size || '',
        bodyHtml: html,
        footer: '<div class="flex gap-2">' +
                '<button class="btn" data-x="cancel" type="button">取消</button>' +
                '<button class="btn btn--primary" data-x="ok" type="button">' + K.esc(cfg.okText || '保存') + '</button>' +
                '</div>'
      });
      function values() {
        var out = {};
        fields.forEach(function (f) {
          var el = m.el.querySelector('[data-f="' + f.k + '"]');
          if (!el || f.type === 'static') return;
          if (f.type === 'switch') out[f.k] = !!el.checked;
          else if (f.type === 'number') out[f.k] = el.value === '' ? null : Number(el.value);
          else out[f.k] = el.value;
        });
        return out;
      }
      var ok = m.el.querySelector('[data-x="ok"]');
      var cancel = m.el.querySelector('[data-x="cancel"]');
      if (cancel) cancel.addEventListener('click', m.close);
      ok.addEventListener('click', function () {
        var r;
        try {
          r = cfg.onSubmit(values(), { modal: m, close: m.close, el: m.el, btn: ok, values: values });
        } catch (err) { WM.toast((err && err.message) || '出错了', 'danger'); return; }
        if (r === false) return;
        if (r && typeof r.then === 'function') {
          var restore = WM.busy(ok, cfg.busyText || '保存中…');
          r.then(function (keepOpen) {
            restore();
            if (keepOpen !== false) m.close();
          }, function (err) {
            restore();
            WM.toast((err && err.message) || '保存失败', 'danger');
          });
          return;
        }
        m.close();
      });
      // 单行输入框里按回车 = 确定
      if (fields.length === 1 && !fields[0].type) {
        var only = m.el.querySelector('[data-f="' + fields[0].k + '"]');
        if (only) only.addEventListener('keydown', function (e) { if (e.key === 'Enter') ok.click(); });
      }
      return { el: m.el, close: m.close, values: values };
    };

    /* 危险操作确认。opt.body 是纯文本（WM.confirm 统一转义），动态数据直接拼 */
    K.confirm = function (opt) {
      return WM.confirm({
        title: opt.title, body: opt.body, danger: opt.danger !== false,
        okText: opt.okText || '删除'
      });
    };

    /* ---------- 自动刷新定时器 ----------
       K.autoTimer(ms, tick, enabled)：每 ms 毫秒跑一次 tick()。
       - 页面隐藏（document.hidden）或开着弹窗（.overlay）时跳过 tick；
       - visibilitychange：隐藏时停表，回到页面时先立刻 tick 一次再重启；
       - enabled() 为假时 start() 不启动（一般是读「自动刷新」开关的勾选态）；
       - 定时器与 visibilitychange 监听都登记进 WM.onPageCleanup，换页时统一清，
         调用方不用再自己挂 window.__mcXxxCleanup 全局键。
       返回 { start, stop }。 */
    K.autoTimer = function (ms, tick, enabled) {
      var timer = null;
      function stop() {
        if (timer) { clearInterval(timer); timer = null; }
      }
      function start() {
        stop();
        if (enabled && !enabled()) return;
        timer = setInterval(function () {
          if (document.hidden) return;
          if (document.querySelector('.overlay')) return;   // 正在编辑/开着确认框，别刷
          tick();
        }, ms);
      }
      function onVisibility() {
        if (document.hidden) stop();
        else { tick(); start(); }
      }
      document.addEventListener('visibilitychange', onVisibility);
      WM.onPageCleanup(function () {
        stop();
        document.removeEventListener('visibilitychange', onVisibility);
      });
      return { start: start, stop: stop };
    };

    return K;
  }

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

  /* ==================== SSE 订阅 ==================== */
  /* 面板 → 浏览器的实时推送（/api/stream，Server-Sent Events）。
     周期性轮询（仪表盘 1 秒 / MC 服务器页 10 秒 / 性能页 5 秒 / 日志页 2 秒 /
     远程命令页 3 秒 / 反馈页 15 秒）的延迟全是「两次轮询之间的空窗」，
     SSE 让数据一有变化就被推过来。

     WM.stream(topics, {onEvent, onOpen, onError})：
     - topics：逗号分隔的主题串（'sys' / 'mc-state' / 'perf' / 'log' /
       'console-out' / 'feedback'），普通用户订阅管理员主题会被后端静默忽略；
     - onEvent(topic, data)：每条更新回调，data 已 JSON.parse；
     - EventSource 自带断线重连（页面隐藏时不重连也能活，回来时数据已是最新 ——
       这正是推送比轮询好的地方：轮询空窗期错过的事件靠下一次轮询补，SSE 则
       每条事件都送到了）；
     - 连接登记进 WM.onPageCleanup，换页自动 close，不会留下一堆僵尸连接。 */
  function stream(topics, handlers) {
    handlers = handlers || {};
    var es = new EventSource('/api/stream?topics=' + encodeURIComponent(topics));
    var topicList = String(topics).split(',');
    topicList.forEach(function (topic) {
      es.addEventListener(topic, function (ev) {
        if (typeof handlers.onEvent !== 'function') return;
        var data = null;
        try { data = JSON.parse(ev.data); } catch (e) { data = null; }
        try { handlers.onEvent(topic, data); } catch (e) { console.warn('SSE 处理失败', topic, e); }
      });
    });
    if (typeof handlers.onOpen === 'function') es.onopen = handlers.onOpen;
    if (typeof handlers.onError === 'function') es.onerror = handlers.onError;
    // EventSource 遇到 HTTP 401（会话过期）会直接进入 CLOSED，不会自动重连；
    // 普通断网则是 CONNECTING 等待重连。只在 CLOSED 时确认一次登录态，
    // 失效就整页跳登录页，避免页面无声地不再刷新数据。
    es.addEventListener('error', function () {
      if (es.readyState === 2) checkSession();
    });
    onPageCleanup(function () { es.close(); });
    return es;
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
      /* 页面级 hash 只取第一段：#/mc_page_ext_template/<id>/detail 这类子路由
         仍然属于 mc_page_ext_template 这一页，由页面自己处理，别在这里被当成
         非法页面剥掉 hash。 */
      try {
        var page = location.hash.replace(/^#\/?/, '').split('/')[0];
        return decodeURIComponent(page) || null;
      } catch (e) { return null; }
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

    /* 请求序号 + 取消：快速连点 A → B 时，A 的响应可能比 B 的后到。不防的话 A 会
       把 B 的内容盖掉，而 B 登记的页面清理函数一条都没跑过（runPageCleanups 在
       B 开始加载时已经跑过一轮了），后面换页就会去清一个早就不存在的页面。
       规矩：只有「最新一次导航」的响应才允许渲染；旧请求能用 AbortController 掐掉
       就掐掉（省流量），没有 AbortController 的老浏览器退化为只比序号。 */
    var loadSeq = 0;
    var loadAbort = null;

    function loadContent(page) {
      runPageCleanups();      // 先让上一页收尾（清定时器 / 摘监听器）
      shownPage = null;
      var seq = ++loadSeq;
      if (loadAbort) { try { loadAbort.abort(); } catch (e) { /* 已经结束的请求掐不动，无所谓 */ } }
      loadAbort = null;
      var controller = null;
      try {
        if (typeof AbortController !== 'undefined') controller = new AbortController();
      } catch (e) { controller = null; }
      loadAbort = controller;
      content.setAttribute('aria-busy', 'true');
      // 旧页面留在屏幕上，等 /page/ 到了直接整块换掉 —— 中间不闪转圈、不闪
      // 通用占位。新页面 HTML 自带骨架（数据位置的灰块），切换后数据到位填充。
      // /page/ 本机十几毫秒，用户只感觉「唰」地换页。
      fetch('/page/' + encodeURIComponent(page), controller ? { signal: controller.signal } : {})
        .then(function (r) {
          // 会话过期：/page/* 被 302 到 /login，fetch 自动跟随，拿回来的是登录页
          // HTML。整页跳转，绝不能把它当片段注入内容区。
          if (r.status === 401 || isLoginRedirect(r)) {
            sessionExpired();
            throw new Error('登录已过期');
          }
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
          if (seq !== loadSeq) return;         // 已经被更新的导航取代，这份作废
          if (loadAbort === controller) loadAbort = null;
          content.innerHTML = html;
          content.removeAttribute('aria-busy');
          executeScripts(content);
          content.scrollIntoView({ block: 'start' });
          window.scrollTo(0, 0);
          shownPage = page;     // 渲染成功，记下「现在 DOM 里是哪一页」
          /* 页面入场动画：淡入 + 轻微上移（CSS 见 windmoon.css 的 .page-enter）。
             只做视觉，不碰 hash / shownPage / 脚本执行 / onPageCleanup。
             同一个 #content-container 会反复换页，先摘 class 再强制重排后挂回去，
             动画才能每次都重新播；不强制重排的话 class 一直在，浏览器不会重播。 */
          content.classList.remove('page-enter');
          void content.offsetWidth;   // 读一次布局属性触发重排，让动画能重新起跑
          content.classList.add('page-enter');
        })
        .catch(function (e) {
          if (seq !== loadSeq) return;         // 被取代的那次请求：出错也不画，别盖掉新页面
          if (loadAbort === controller) loadAbort = null;
          if (sessionRedirecting) return;   // 正在跳登录页，别再画错误占位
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

    /** 带子项的条目：整行是个开合按钮，不跳转 —— 它是分组，不是一个页面。
     *  「MC 服务器」下的几个分类都走这里。 */
    function parentNode(item, kids, activePage) {
      var wrap = el('div', 'nav-parent');
      var head = el('button', 'nav-item nav-item--parent');
      head.type = 'button';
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

    /* ==================== 布局编辑模式 ==================== */
    /* 系统设置页的开关走 WM.layoutEditor.setEnabled(on)。开启后 #sidebar-nav
       整个被换成布局编辑器：拖动调顺序、开关控制显示 / 隐藏、保存 /
       恢复默认；退出编辑才用 loadSidebar() 把正常菜单画回来。
       —— 编辑态下侧边栏**不是导航**：行是 div、不挂任何导航监听，点行不会
       跳页。渲染 / 拖动 / 保存逻辑搬自删掉的「布局管理」页。 */

    var layGroups = [];        // /api/admin/layout 的 groups（hidden 的条目也在）
    var layDirty = false;      // 有没保存的顺序 / 显隐改动 → 「保存布局」出现
    var layDrag = null;        // 拖动中的条目 {group, page}
    var layGen = 0;            // 进入 / 退出竞速防护：晚到的旧响应不许再渲染

    function enterEditMode() {
      var gen = ++layGen;
      fetchJSON('/api/admin/layout').then(function (res) {
        // 等待期间开关可能已被关掉（exitEditMode 已把正常导航画回去），
        // 别再把编辑器盖上去
        if (!editEnabled() || gen !== layGen) return;
        if (!res.ok || !(res.data && res.data.groups)) {
          // 非管理员（403）或拉取失败：撤掉开关标记，侧边栏维持普通导航。
          // 别递归调 setEditEnabled —— 那会再触发一次退出 / 重载。
          try { localStorage.removeItem(LAYOUT_EDIT_KEY); } catch (e) {}
          fireLayEdit();          // 系统设置页的按钮照着灭掉
          toast('只有管理员能编辑布局', 'danger');
          return;
        }
        layGroups = res.data.groups;
        layDirty = false;
        renderLayoutEditor();
      });
    }

    /** 退出编辑（编辑栏「退出编辑」按钮和 setEnabled(false) 都走这里）：
        清标记 → loadSidebar()，正常导航恢复。这里也广播一次 —— 侧边栏的
        「退出编辑」不经过 setEditEnabled，系统设置页的按钮靠它灭掉。 */
    function exitEditMode() {
      layGen++;
      try { localStorage.removeItem(LAYOUT_EDIT_KEY); } catch (e) {}
      layGroups = [];
      layDrag = null;
      layDirty = false;
      loadSidebar();
      fireLayEdit();
    }
    layoutEditorImpl = { enter: enterEditMode, exit: exitEditMode };

    /** 一行条目（父项和子项共用）。depth=1 时缩进，表示它是上一层某一项的子项。
        hidden 的条目也要渲染（开关不勾、行加 off）—— 否则藏过的条目就再也
        找不到地方恢复显示了。 */
    function layRow(it, containerKey, depth) {
      var required = it.required
        ? '<span class="badge" title="这一项不能隐藏，否则就没有入口把它放回来了">必显</span>'
        : '<label class="switch switch--sm shrink-0" title="显示 / 隐藏">' +
            '<input type="checkbox" data-vis="' + esc(it.page) + '"' +
            (it.hidden ? '' : ' checked') + '><i></i></label>';
      return '<div class="lay-item' + (depth ? ' lay-item--child' : '') +
          (it.hidden ? ' off' : '') + '" draggable="true"' +
          ' data-page="' + esc(it.page) + '" data-group="' + esc(containerKey) + '">' +
        icon('bars', 'ic-14 grip') +
        icon(String(it.icon || 'fa-cube').replace(/^fa-/, ''), 'ic-14') +
        '<span class="grow truncate lay-name">' + esc(it.name) + '</span>' +
        required +
      '</div>';
    }

    /** 把 #sidebar-nav 整个换成编辑器：顶部编辑栏 + 每组一个 lay-group。
        带子项的父页面和它的子项**平铺**在同一层（子项加 lay-item--child），
        不是嵌套 —— 这样 closest('.lay-item') 永远只命中自己那一行，拖动
        不用再判断层级（与旧「布局管理」页一致）。 */
    function renderLayoutEditor() {
      var bar = el('div', 'lay-editbar');
      var acts = el('div', 'lay-editbar-actions');
      var exit = el('button', 'btn btn--sm', icon('times', 'ic-13') + '退出');
      exit.type = 'button'; exit.id = 'lay-editor-exit';
      var reset = el('button', 'btn btn--sm', icon('undo', 'ic-13') + '恢复默认');
      reset.type = 'button'; reset.id = 'lay-editor-reset';
      var save = el('button', 'btn btn--sm btn--primary', icon('save', 'ic-13') + '保存');
      save.type = 'button'; save.id = 'lay-editor-save'; save.hidden = !layDirty;
      acts.appendChild(exit); acts.appendChild(reset); acts.appendChild(save);
      bar.appendChild(acts);

      var body = el('div');
      if (!layGroups.length) {
        body.appendChild(el('p', 'lay-empty', '没有可调整的栏目'));
      }
      layGroups.forEach(function (g) {
        var box = el('div', 'lay-group');
        if (g.label) box.appendChild(el('div', 'lay-group-label', esc(g.label)));
        var list = el('div', 'lay-list');
        var items = g.items || [];
        var rows = '';
        items.forEach(function (it) {
          rows += layRow(it, g.key, 0);
          var kids = it.children || [];
          kids.forEach(function (c) {
            rows += layRow(c, it.page, 1);
          });
        });
        list.innerHTML = rows;
        box.appendChild(list);
        body.appendChild(box);
      });

      nav.innerHTML = '';
      nav.appendChild(bar);
      nav.appendChild(body);
    }

    /** 取出某个「容器」底下的条目数组。容器既可能是一个分组 key（main / mc /
        plugin），也可能是插件注册的带子项父页面 —— 两种在编辑器里长得一样，
        都是「同一层里能互相挪动的一串」。 */
    function laySiblings(key) {
      for (var i = 0; i < layGroups.length; i++) {
        if (layGroups[i].key === key) return layGroups[i].items;
        var items = layGroups[i].items || [];
        for (var j = 0; j < items.length; j++) {
          var it = items[j];
          if (it.page === key && it.children) return it.children;
        }
      }
      return null;
    }

    function layIndexOf(list, page) {
      for (var i = 0; i < list.length; i++) { if (list[i].page === page) return i; }
      return -1;
    }

    /** 标脏：任何顺序 / 显隐变化都走这里，「保存布局」按钮随之出现。 */
    function layMarkDirty() {
      layDirty = true;
      var btn = document.getElementById('lay-editor-save');
      if (btn) btn.hidden = false;
    }

    /** 把 page 在它所在容器里挪到 targetPage 前面。targetPage 为空则挪到末尾。
        拖动 drop 走这一份逻辑。 */
    function layMove(containerKey, page, targetPage) {
      var list = laySiblings(containerKey);
      if (!list) return;
      var from = layIndexOf(list, page);
      if (from < 0) return;
      var moved = list.splice(from, 1)[0];
      var to = targetPage ? layIndexOf(list, targetPage) : -1;
      if (to < 0) to = list.length;
      list.splice(to, 0, moved);
      layMarkDirty();
      renderLayoutEditor();
    }

    /** 收集 order / hidden 并保存 —— 算法与旧「布局管理」页一致：order 的键
        既可以是分组 key，也可以是带子项的父页面，值都是它底下那串页面名。 */
    function saveLayout() {
      if (!layDirty) { toast('没有改动'); return; }
      var order = {}, hidden = [];
      layGroups.forEach(function (g) {
        var items = g.items || [];
        order[g.key] = items.map(function (it) { return it.page; });
        items.forEach(function (it) {
          if (it.hidden) hidden.push(it.page);
          if (it.children && it.children.length) {
            order[it.page] = it.children.map(function (c) { return c.page; });
            it.children.forEach(function (c) { if (c.hidden) hidden.push(c.page); });
          }
        });
      });
      var restore = busy(document.getElementById('lay-editor-save'), '保存中');
      fetchJSON('/api/admin/layout', { method: 'POST', body: { order: order, hidden: hidden } })
        .then(function (res) {
          restore();
          toast(res.message || (res.ok ? '布局已保存' : '保存失败'), res.ok ? 'ok' : 'danger');
          if (!res.ok) return;
          layGroups = (res.data && res.data.groups) || layGroups;
          layDirty = false;
          renderLayoutEditor();
          // 这里**不**调 loadSidebar：侧边栏眼下是编辑器，正常导航等退出编辑
          // 时由 exitEditMode() 重画。
        });
    }

    function resetLayout() {
      confirm({
        title: '恢复默认布局', danger: true, okText: '恢复默认',
        body: '会把侧边栏的顺序和显示/隐藏全部还原。'
      }).then(function (yes) {
        if (!yes) return;
        fetchJSON('/api/admin/layout/reset', { method: 'POST' }).then(function (res) {
          toast(res.message || (res.ok ? '已恢复默认布局' : '恢复失败'), res.ok ? 'ok' : 'danger');
          if (!res.ok) return;
          layGroups = (res.data && res.data.groups) || layGroups;
          layDirty = false;
          renderLayoutEditor();
        });
      });
    }

    /* ---- 编辑器的交互全挂在 nav 上委托：innerHTML 重渲染也不丢监听 ---- */

    nav.addEventListener('click', function (e) {
      if (e.target.closest('#lay-editor-save')) { saveLayout(); return; }
      if (e.target.closest('#lay-editor-reset')) { resetLayout(); return; }
      if (e.target.closest('#lay-editor-exit')) exitEditMode();
    });

    nav.addEventListener('change', function (e) {
      var cb = e.target.closest('[data-vis]');
      if (!cb) return;
      var row = cb.closest('.lay-item');
      var list = row ? laySiblings(row.dataset.group) : null;
      var idx = list ? layIndexOf(list, cb.dataset.vis) : -1;
      if (idx < 0) return;
      list[idx].hidden = !cb.checked;
      layMarkDirty();
      renderLayoutEditor();
    });

    /* ---- 拖动排序：只允许在同一 data-group 里挪，跨层不接 ---- */

    nav.addEventListener('dragstart', function (e) {
      var row = e.target.closest('.lay-item');
      if (!row) return;
      layDrag = { group: row.dataset.group, page: row.dataset.page };
      row.classList.add('dragging');
      if (e.dataTransfer) {
        e.dataTransfer.effectAllowed = 'move';
        try { e.dataTransfer.setData('text/plain', row.dataset.page); } catch (ignored) {}
      }
    });

    nav.addEventListener('dragend', function () {
      layDrag = null;
      nav.querySelectorAll('.lay-item.dragging, .lay-item.drop-target')
        .forEach(function (x) { x.classList.remove('dragging', 'drop-target'); });
    });

    nav.addEventListener('dragover', function (e) {
      var row = e.target.closest('.lay-item');
      if (!row || !layDrag) return;
      if (row.dataset.group !== layDrag.group) return;   // 跨层不接
      if (row.dataset.page === layDrag.page) return;
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';
      nav.querySelectorAll('.lay-item.drop-target')
        .forEach(function (x) { x.classList.remove('drop-target'); });
      row.classList.add('drop-target');
    });

    nav.addEventListener('drop', function (e) {
      var row = e.target.closest('.lay-item');
      if (!row || !layDrag) return;
      if (row.dataset.group !== layDrag.group) return;
      e.preventDefault();
      var src = layDrag;
      layDrag = null;
      row.classList.remove('drop-target');
      if (row.dataset.page !== src.page) layMove(src.group, src.page, row.dataset.page);
    });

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
        /* 窄屏时按钮里的名字被 CSS 藏了，名字改显示在下拉里 */
        var fn = document.getElementById('current-username-full');
        if (fn) fn.textContent = name;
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

    /* 顶栏用户菜单：点用户名弹出「角色 + 退出登录」，点外面 / Esc 收起。
       这些是 shell 级监听（不是页面级），不用登记进 onPageCleanups。 */
    var userMenuBtn = document.getElementById('user-menu-btn');
    var userMenuPop = document.getElementById('user-menu-pop');
    if (userMenuBtn && userMenuPop) {
      var closeUserMenu = function () {
        userMenuPop.hidden = true;
        userMenuBtn.setAttribute('aria-expanded', 'false');
      };
      userMenuBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        var willOpen = userMenuPop.hidden;
        userMenuPop.hidden = !willOpen;
        userMenuBtn.setAttribute('aria-expanded', String(willOpen));
      });
      document.addEventListener('click', function (e) {
        if (userMenuPop.hidden) return;
        if (userMenuPop.contains(e.target) || userMenuBtn.contains(e.target)) return;
        closeUserMenu();
      });
      document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape') closeUserMenu();
      });
    }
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
      /* 带子路由的 hash（如 #/mc_page_ext_template/<id>/detail）已经是页面自己
         的完整地址，别在这里把它改写成 #/<page>，否则刚打开就被打回列表。 */
      var hasSubroute = location.hash.replace(/^#\/?/, '').indexOf('/') >= 0;
      navigateTo(valid ? hashPage : DEFAULT_PAGE,
                 { updateHash: !!valid && !hasSubroute });
      // 上次退出前开着布局编辑模式的话，接着开。必须等这次 loadSidebar 落定再进：
      // 两边的 fetch 同时飞的话，晚到的那个会把先到的渲染整个盖掉。
      if (editEnabled()) enterEditMode();
    }).catch(function () {
      errorInto(nav, '侧边栏加载失败');
      content.innerHTML = '';
      // 普通菜单挂了但编辑模式开着，还是进编辑器 —— 它自己拉自己的数据
      if (editEnabled()) enterEditMode();
    });

    loadUser();

    /* 登录态心跳：页面挂着不动时（服务重启换了 secret、cookie 到期、账号被删）
       也应该自己回到登录页，而不是等用户点一下菜单才发现「未登录」。
       只在标签页可见时查，切回来时立刻补一次 —— 后台标签页的定时器本来也会
       被浏览器节流，靠 visibilitychange 保证「回来就看到真实状态」。 */
    setInterval(function () {
      if (!document.hidden) checkSession();
    }, 60000);
    document.addEventListener('visibilitychange', function () {
      if (!document.hidden) checkSession();
    });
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

  /* 只导出外部页面真正调用的键；icon / theme / runPageCleanups / ICON_URL
     纯内部使用（windmoon.js 自己的 toast/modal/换页收尾和图标渲染走局部引用），
     不再挂到 WM 上。kit 是「MC 服务器」各页的页面公共件 K 的工厂（见 createKit）。 */
  window.WM = {
    esc: esc, el: el,
    toast: toast, modal: modal, confirm: confirm,
    fetchJSON: fetchJSON, busy: busy,
    copy: copyText,
    fmtTime: fmtTime, fmtDur: fmtDur, fmtBytes: fmtBytes,
    loadingInto: loadingInto, emptyInto: emptyInto, errorInto: errorInto,
    pagination: pagination,
    groupControl: groupControl,
    onPageCleanup: onPageCleanup,
    stream: stream,
    kit: createKit,
    initShell: initShell,
    layoutEditor: { isEnabled: editEnabled, setEnabled: setEditEnabled },
  };

  // 首屏就把主题定好，避免闪一下白
  applyTheme();
})();
