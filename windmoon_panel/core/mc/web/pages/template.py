"""
图片模板页
==========

「扩展管理 → 图片模板」。EasyBot 的图片模板是一整套 Vue/Vite 应用（模板包里
自带 `index.html` 和一堆 `assets/`），不是一段 HTML 片段，所以面板这边按
「**托管 + 无头浏览器访问**」的方式跑：

    /template/proxy/<包id>/<文件>      公开前缀（过来源校验），把包里的文件原样吐给浏览器
    /template/api/<包id>/options       模板读自己的配置
    /template/api/<包id>/placeholder   模板问 PAPI 变量
    /api/mc/admin/templates/...        这一页用的管理接口

页面照 EasyBot 的三段式做：

  1. **列表**：每个包一张卡（图标、名称、版本、说明、标签、作者），右上角是
     上传模板包。
  2. **详情**：一个包的头部（图标/名称/版本/说明/作者/模板数/标签）+ 每个子模板
     一段（关键词规则、行为配置、权限配置）。
  3. **设置**：模板自带的设置页（`settings.path`）**整页**嵌进来 —— 它是模板
     自己的前端（面板只负责把文件吐给它），所以走的是 `/template/proxy/`，
     不是面板自己的静态文件。

## 设置页为什么必须走 /template/proxy/

模板包里的 JS 是**从 URL 里正则提取自己的包 id**的（`/template/proxy/([^/]+)/`），
拿不到 id 就找不到自己的 `/template/api/<id>/options`，读不到已保存的配置 ——
表现是设置页一片空白、或者每次保存都存到别的地方去。所以 iframe 的 src 必须是
`/template/proxy/<包id>/<设置页路径>`，一个字符都不能换。

命令开了「图片模式」但没配到模板时会用**兜底卡片**出图（render.py 代码拼的
简单卡片，不是模板包），那部分没有页面入口，页面上就不再展示它了。
"""

from ..kit import ICON, JS_KIT, head, search_box
from ..perm_common import PERM_OPTS_JS

_CSS = """
/* ---------- 列表 ---------- */
.mctpl-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: 14px; }
/* 全局的 .card + .card 会顺手给网格里第二张起的卡片加 margin-top —— 网格自己
   有 gap，再叠一个上边距就会让后几张整体下沉、顶边和第一张对不齐。 */
.mctpl-grid > .card + .card { margin-top: 0; }
/* 标题右侧的渲染状态：徽章和「去配置」排在一行，不另占一行 */
.mctpl-render-badge { display: inline-flex; align-items: center; gap: 8px;
  vertical-align: middle; margin-left: 8px; }
.mctpl-card { display: flex; flex-direction: column; overflow: hidden; cursor: pointer; }
.mctpl-card .card-body { flex: 1; display: flex; flex-direction: column; gap: 8px; }
.mctpl-ico { width: 56px; height: 56px; border-radius: 10px; object-fit: contain;
  flex: none; background: var(--surface-2); }
.mctpl-ico-ph { width: 56px; height: 56px; border-radius: 10px; flex: none;
  display: flex; align-items: center; justify-content: center;
  background: var(--surface-2); color: var(--muted); }
.mctpl-title { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.mctpl-title b { font-size: 14.5px; }
.mctpl-desc { color: var(--muted); font-size: 12.5px; line-height: 1.5; }
.mctpl-foot { display: flex; align-items: center; gap: 8px; padding: 10px 14px;
  border-top: 1px solid var(--border); color: var(--muted); font-size: 12.5px; }
.mctpl-foot .grow { min-width: 0; overflow: hidden; text-overflow: ellipsis;
  white-space: nowrap; }

/* ---------- 详情 ---------- */
.mctpl-bar { display: flex; align-items: center; gap: 10px; margin-bottom: 14px; }
.mctpl-bar .btn { margin-left: 0; }
.mctpl-hero { display: flex; gap: 16px; align-items: flex-start; }
.mctpl-hero .grow { min-width: 0; }
.mctpl-badges { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 8px; }
.mctpl-sub { border-top: 1px solid var(--border); padding: 16px 0 0; margin-top: 16px; }
.mctpl-sub-h { display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
  margin-bottom: 10px; }
.mctpl-sub-h h3 { font-size: 14.5px; }
.mctpl-rule { border: 1px solid var(--border); border-radius: var(--r-sm);
  padding: 10px 12px; margin-bottom: 10px; background: var(--surface-2); }
.mctpl-rule-h { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; }
.mctpl-rule-h b { font-size: 13px; }
.mctpl-kwrow { display: flex; gap: 8px; align-items: center; margin-bottom: 8px; }
.mctpl-kwrow .input { flex: 1; min-width: 0; }
.mctpl-kwrow select.input { flex: none; width: 110px; }
.mctpl-kwrow select.input.wide { width: 180px; }
.mctpl-kwrow .btn { flex: none; }
.mctpl-grid2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px 18px;
  margin: 10px 0; }
.mctpl-sw { display: flex; align-items: center; gap: 8px; font-size: 13px; }
.mctpl-ops { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 10px; }

/* ---------- 设置页 ---------- */
.mctpl-frame { width: 100%; height: calc(100vh - 190px); min-height: 520px;
  border: 1px solid var(--border); border-radius: var(--r-sm); background: #fff;
  display: block; }
@media (max-width: 720px) {
  .mctpl-grid2 { grid-template-columns: 1fr; }
  .mctpl-frame { height: 70vh; }
}
"""

_JS = r'''
(function () {
  'use strict';
''' + JS_KIT + r'''
  var root = document.getElementById('mc-root');
  if (!root) return;

  /* ---- 面包屑：三个视图都渲染完整层级，首级 Windmoon Panel 为普通文本，
     其余各级（含末级）都可点 ----
     外壳的 .crumb 在 base.html 里，#crumb 由 windmoon.js 的 setActive() 写成当前
     菜单名。这里按 S.view 把整条路径写进 .crumb：
       list     Windmoon Panel / 图片模板
       detail   Windmoon Panel / 图片模板 / <模板名>
       settings Windmoon Panel / 图片模板 / <模板名> / 配置
     末级用 aria-current="page" 标记「当前页」，但仍是 <a> 不是死链 <b>：
     点击时重新进入本视图。换页时由 cleanup 还原默认 HTML，setActive 才能写 #crumb。 */
  var shellCrumb = document.querySelector('.crumb');
  var shellCrumbHTML = shellCrumb ? shellCrumb.innerHTML : '';

  function syncShellCrumb() {
    if (!shellCrumb) return;
    /* 详情/配置视图才有 S.cur（list/back/删除分支会把它清空）；列表视图只到
       「图片模板」。模板名和 id 统一从 S.cur 读，详情那条把 id 写进 data-pid。
       href 带真实 hash 子路由（三种视图不同，便于复制/分享），点击仍走本页委托。 */
    var p = (S.view === 'detail' || S.view === 'settings') ? S.cur : null;
    var html = '<span>Windmoon Panel</span><span>/</span>' +
      '<a href="' + K.esc(PAGE_HASH) + '" data-wmaction="entry"' +
        (S.view === 'list' ? ' aria-current="page"' : '') + '>图片模板</a>';
    if (p) {
      var pid = encodeURIComponent(p.id);
      html += '<span>/</span>' +
        '<a href="' + K.esc(PAGE_HASH + '/' + pid + '/detail') + '" data-wmaction="detail" data-pid="' +
          K.esc(p.id) + '"' + (S.view === 'detail' ? ' aria-current="page"' : '') + '>' +
          K.esc(p.name) + '</a>';
      if (S.view === 'settings') {
        html += '<span>/</span><a href="' + K.esc(PAGE_HASH + '/' + pid + '/settings') +
          '" data-wmaction="settings" data-pid="' + K.esc(p.id) +
          '" aria-current="page">配置</a>';
      }
    }
    shellCrumb.innerHTML = html;
  }

  /* 点面包屑：先把 action / pid 读出来再动 DOM。href 现在是真正的 hash 子路由，
     但这里仍 preventDefault 并走 setRoute —— 由 hashchange 在本页内切换视图，不整页
     刷新（直接改 hash 既能前进后退，也能复制地址分享）。
     首级 Windmoon Panel 是普通 <span>，没有 data-wmaction，不进这个委托。 */
  function onShellCrumbClick(e) {
    var a = e.target.closest && e.target.closest('[data-wmaction]');
    if (!a) return;
    var action = a.getAttribute('data-wmaction');
    var pid = a.getAttribute('data-pid');
    e.preventDefault();
    if (action === 'entry') {
      S.kw = '';                          // 入口 = 清掉筛选，全新进入列表
      var input = document.getElementById('mc-tpl-search');
      if (input) input.value = '';
      setRoute('list');
    } else if (action === 'detail') {
      setRoute('detail', pid || (S.cur && S.cur.id));
    } else if (action === 'settings') {
      var target = (S.cur && String(S.cur.id) === String(pid)) ? S.cur : find(pid);
      if (!target) return;
      var from = S.settingsFrom;          // 重进配置时保留来源，别把「返回详情」弄丢
      setRoute('settings', target.id, S.setPath);
      S.settingsFrom = from;
    }
  }
  if (shellCrumb) shellCrumb.addEventListener('click', onShellCrumbClick);
  WM.onPageCleanup(function () {
    if (shellCrumb) {
      shellCrumb.removeEventListener('click', onShellCrumbClick);
      shellCrumb.innerHTML = shellCrumbHTML;
    }
  });

  /* ---- hash 子路由 ----
     hash 现在带上视图与模板 id，但切换仍在本页内完成（不整页刷新）：
       #/mc_page_ext_template                    列表
       #/mc_page_ext_template/<id>/detail        详情
       #/mc_page_ext_template/<id>/settings      配置

     外壳 windmoon.js 的全局 hashchange 会把「整段 hash」当页面名去 /page/ 加载，
     子路由 hash 落到它手里就会 404 并把本页冲掉。所以这里在捕获阶段拦下**本页**
     的子路由 hash（stopImmediatePropagation），别的 hash（侧边栏换页）照旧放行。 */
  var PAGE_HASH = '#/mc_page_ext_template';
  var PAGE_PATH = 'mc_page_ext_template';
  var pendingSetPath = null;   // tsettings 带的子模板路径：hash 不含路径，只用于本次进入

  function routeHash(view, pid) {
    if (view === 'list' || !pid) return PAGE_HASH;
    return PAGE_HASH + '/' + encodeURIComponent(pid) + '/' + view;
  }

  function decodeSeg(s) {
    try { return decodeURIComponent(s); } catch (e) { return null; }
  }

  /* location.hash → {view, pid}。只认两种子路由，其它（含非法编码）一律回落 list。 */
  function routeFromHash() {
    var raw = window.location.hash || '';
    var path = raw.charAt(0) === '#' ? raw.slice(1) : raw;
    if (path.charAt(0) === '/') path = path.slice(1);
    var segs = path.split('/');
    if (segs[0] !== PAGE_PATH) return { view: 'list', pid: null };
    if (segs.length === 1) return { view: 'list', pid: null };
    if (segs.length !== 3) return { view: 'list', pid: null };
    var view = segs[2];
    if (view !== 'detail' && view !== 'settings') return { view: 'list', pid: null };
    var pid = decodeSeg(segs[1]);
    if (!pid) return { view: 'list', pid: null };
    return { view: view, pid: pid };
  }

  /* 全页唯一的 location.hash 写入点：hash 变了交给 hashchange → applyRoute；
     hash 没变（例如点当前页的面包屑）就直接 applyRoute，别漏掉重绘。 */
  function setRoute(view, pid, path) {
    var target = routeHash(view, pid);
    if (target !== window.location.hash) {
      if (view === 'settings') pendingSetPath = path || null;
      window.location.hash = target;
    } else {
      applyRoute({ view: view, pid: pid, path: path });
    }
  }

  function onHashChange(e) {
    var h = window.location.hash || '';
    var mine = (h === PAGE_HASH || h.indexOf(PAGE_HASH + '/') === 0);
    var path = pendingSetPath;
    pendingSetPath = null;
    if (!mine) return;                  // 侧边栏换页等：交回外壳路由
    if (e && e.stopImmediatePropagation) e.stopImmediatePropagation();
    var route = routeFromHash();
    if (path) route.path = path;
    applyRoute(route);
  }
  window.addEventListener('hashchange', onHashChange, true);
  WM.onPageCleanup(function () {
    window.removeEventListener('hashchange', onHashChange, true);
  });

  /* 只改内部状态 + 重绘，绝不写 hash（写 hash 只在 setRoute 一处）。
     当前视图/模板与路由一致时只 paint()，避免重复拉 keywords 或重建 iframe。 */
  function applyRoute(route) {
    route = route || routeFromHash();
    var view = route.view;
    var pid = route.pid;
    if (view !== 'list') {
      var p = find(pid);
      if (!p) { view = 'list'; pid = null; }   // 找不到模板就回落列表
    }
    if (view === 'list') {
      S.view = 'list';
      S.cur = null;
      paint();
      return;
    }
    var same = (S.view === view && S.cur && String(S.cur.id) === String(pid));
    if (view === 'detail') {
      if (same) paint();                 // 同一模板已在详情：只重绘，不重复拉 keywords
      else openDetail(pid);
      return;
    }
    // settings
    if (same) {
      /* 同一模板已经在配置页：如果这次路由带了子模板路径（面包屑/深链接），
         更新后重绘；否则保持 S.setPath，别让正在加载的 iframe 被重建。 */
      if (route.path && route.path !== S.setPath) S.setPath = route.path;
      paint();
    }
    else openSettings(pid, route.path);
  }

  var API = {
    list:     '/api/mc/admin/templates',
    install:  '/api/mc/admin/templates/install',
    del:      '/api/mc/admin/templates/delete',
    export:   '/api/mc/admin/templates/export',
    keywords: '/api/mc/admin/templates/keywords',
    kwSave:   '/api/mc/admin/templates/keywords/save',
    preview:  '/api/mc/admin/templates/preview'
  };

  /* 上传上限跟后端对齐（80MB）：本地先拦一道，省得传完才被拒 */
  var MAX_UPLOAD = 80 * 1024 * 1024;
''' + PERM_OPTS_JS + r'''

  var S = {
    items: [], broken: [], renderer: {}, root: '', kw: '',
    view: 'list',           /* list | detail | settings */
    cur: null,              /* 当前包对象 */
    kvs: {},                /* 模板 key → {keywords, specifyOther, multipleAccountTips, permission} */
    servers: [], dirty: false
  };

  /* ---------------- 工具 ---------------- */

  function find(id) {
    for (var i = 0; i < S.items.length; i++) {
      if (String(S.items[i].id) === String(id)) return S.items[i];
    }
    return null;
  }

  function fmtSize(n) {
    if (n == null) return '–';
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
    return (n / 1024 / 1024).toFixed(1) + ' MB';
  }

  function iconUrl(p, size) {
    if (!p.icon) return '';
    return '<img class="mctpl-ico" style="width:' + size + 'px;height:' + size + 'px" src="/template/proxy/' +
      K.esc(p.id) + '/' + K.esc(String(p.icon).replace(/^\//, '')) +
      '" alt="" onerror="this.remove()">';
  }

  function iconPh(size) {
    return '<div class="mctpl-ico-ph" style="width:' + size + 'px;height:' + size + 'px">' +
      K.icon('cubes', 'ic-20') + '</div>';
  }

  /* 这个包能不能进设置页、进哪一页。

     包级 `settings.path` 有三种写法：真路径（`index.html`）、`/`（表示
     「本包没有独立设置页」）、空。有些包的设置页挂在**子模板**上
     （`/player_options`），那种情况包级是 `/`、子模板里才有真路径。

     返回空字符串 = 没有设置页。 */
  function settingsPathOf(p) {
    if (!p) return '';
    if (p.settings_allow && p.settings_path && p.settings_path !== '/') {
      return String(p.settings_path);
    }
    var tpls = p.templates || [];
    for (var i = 0; i < tpls.length; i++) {
      var t = tpls[i];
      if (t.settings_allow && t.settings_path && t.settings_path !== '/') {
        return String(t.settings_path);
      }
    }
    return '';
  }

  /* 设置页候选路径。真实路径可能挂在包级，也可能只挂在某个子模板上
     （玩家信息模板就是包级 `/`、子模板 `/player_options`）；`/` 表示「没有
     独立设置页」而不是路径，必须排除。按顺序去重，让 paintSettings 逐个探测，
     挑第一个真正能打开的——这样即使 manifest 写错/写空也不会白屏。 */
  function settingsCandidatePaths(p, preferred) {
    var out = [], seen = {};
    function add(x) {
      x = String(x || '').trim();
      if (!x || x === '/') return;
      var key = x.replace(/^\/+/, '');
      if (!key || seen[key]) return;
      seen[key] = 1;
      out.push(x);
    }
    add(preferred);
    if (p) {
      add(p.settings_path);
      (p.templates || []).forEach(function (t) { add(t.settings_path); });
    }
    return out;
  }

  function visible() {
    if (!S.kw) return S.items;
    var kw = S.kw.toLowerCase();
    return S.items.filter(function (p) {
      return (p.name + ' ' + p.id + ' ' + (p.authors || []).join(' ')).toLowerCase().indexOf(kw) >= 0;
    });
  }

  /* ---------------- 加载 ---------------- */

  function load() {
    return K.get(API.list).then(function (res) {
      if (!res.ok) { WM.errorInto(document.getElementById('mc-tpl-body'), res.message); return; }
      var d = res.data || {};
      S.items = d.items || [];
      S.broken = d.broken || [];
      S.renderer = d.renderer || {};
      S.root = d.root || '';
      paintRenderer();
      /* 按当前 hash 还原视图（刷新 / 直接打开深链接 / 安装删除后重载都走这里），
         别固定回列表。 */
      applyRoute(routeFromHash());
    });
  }

  /* 下载模板包：走原生 fetch 而不是 K.get/WM.fetchJSON —— 后者只解析 JSON，
     收不了二进制。同站点相对路径自动带登录 cookie；出错时用后端 JSON 里的
     message 弹中文 toast，成功则 res.blob() 交给隐藏的 <a download> 落盘。 */
  function downloadName(res) {
    var cd = res.headers.get('Content-Disposition') || '';
    var m = /filename\*=UTF-8''([^;]+)/i.exec(cd);
    if (m) {
      try { return decodeURIComponent(m[1].trim().replace(/^"|"$/g, '')); } catch (e) {}
    }
    m = /filename="?([^";]+)"?/i.exec(cd);
    return m ? m[1].trim() : 'template.zip';
  }

  function downloadTemplate(btn) {
    var pid = btn.dataset.pid;
    K.run(btn, function () {
      return fetch(API.export + '?id=' + encodeURIComponent(pid)).then(function (res) {
        if (!res.ok) {
          return res.text().then(function (t) {
            var msg = '';
            try { var d = JSON.parse(t); msg = d.message || d.msg || ''; } catch (e) {}
            throw new Error(msg || ('下载失败（HTTP ' + res.status + '）'));
          });
        }
        var name = downloadName(res);
        return res.blob().then(function (blob) {
          var objUrl = URL.createObjectURL(blob);
          var a = document.createElement('a');
          a.href = objUrl;
          a.download = name;
          document.body.appendChild(a);
          a.click();
          a.remove();
          setTimeout(function () { URL.revokeObjectURL(objUrl); }, 1000);
          WM.toast('模板包已开始下载', 'ok');
        });
      });
    });
  }

  function paintRenderer() {
    var box = document.getElementById('mc-tpl-render-badge');
    if (!box) return;
    var ok = !!(S.renderer && S.renderer.engine_effective);
    var detail = ok
      ? (S.renderer.browser ? ('浏览器：' + S.renderer.browser) : '浏览器未指定') +
        ' · 并发 ' + (S.renderer.concurrency || 1)
      : '没有可用的渲染引擎，模板出不了图。多半是没装 Playwright（pip install playwright），' +
        '或没找到本机浏览器 —— 到「系统设置 → 图片渲染」看具体原因。';
    box.innerHTML = K.dot(ok, '渲染就绪', '渲染不可用') +
      (ok ? '' : '<a class="btn btn--sm" href="#settings_system">去配置</a>');
    /* 引擎和浏览器路径放进 title，页面不再单独占一行。 */
    box.title = detail;
  }

  /* ---------------- 视图 ---------------- */

  function paint() {
    var body = document.getElementById('mc-tpl-body');
    if (!body) return;
    /* 详情/设置视图里没有列表，搜索框、页面大标题都用不上 —— 藏掉。
       标题里挂着渲染状态徽章，右上角的上传按钮也跟着头部一起藏；
       这样「模板详情」那条 bar 就顶到最上面。 */
    var toolbar = document.getElementById('mc-tpl-toolbar');
    if (toolbar) toolbar.hidden = (S.view !== 'list');
    var pageHead = root.querySelector('.page-head');
    if (pageHead) pageHead.hidden = (S.view !== 'list');
    if (S.view !== 'list') {
      var broken = document.getElementById('mc-tpl-broken-card');
      if (broken) broken.hidden = true;
    }
    syncShellCrumb();   // 面包屑跟随视图：任何切换都不会留下上一条
    if (S.view === 'detail') { paintDetail(); return; }
    if (S.view === 'settings') { paintSettings(); return; }
    paintList(body);
  }

  /* ---------- 列表 ---------- */

  function paintList(body) {
    var hint = document.getElementById('mc-tpl-hint');
    var items = visible();
    if (hint) {
      hint.textContent = S.items.length
        ? ('共 ' + S.items.length + ' 个模板包' +
           (S.broken.length ? '，另有 ' + S.broken.length + ' 个目录认不出来' : ''))
        : '';
    }
    if (!items.length) {
      body.innerHTML = '';
      K.empty(body, S.kw
        ? { icon: 'search', title: '没有匹配的模板包', body: '换个关键词试试' }
        : { icon: 'cubes', title: '还没有模板包',
            body: '点右上角「上传模板包」把 EasyBot 那几套模板导进来（zip 压缩包）' });
    } else {
      body.innerHTML = '<div class="mctpl-grid">' + items.map(pkgCard).join('') + '</div>';
    }
    paintBroken();
  }

  function pkgCard(p) {
    var tags = (p.tags || []).map(function (t) {
      return '<span class="badge badge--primary">' + K.esc(t) + '</span>';
    }).join('');
    var nTpl = (p.templates || []).length;
    var hasSettings = !!settingsPathOf(p);
    return '<div class="card mctpl-card" data-pid="' + K.esc(p.id) + '">' +
      '<div class="card-body">' +
        '<div class="row gap-3 items-start" style="align-items:flex-start">' +
          (p.icon ? iconUrl(p, 56) : iconPh(56)) +
          '<div class="grow" style="min-width:0">' +
            '<div class="mctpl-title"><b>' + K.esc(p.name) + '</b>' +
              (p.version ? '<span class="badge">v' + K.esc(p.version) + '</span>' : '') +
              '<span class="badge">' + nTpl + ' 个模板</span>' +
            '</div>' +
            (p.description ? '<div class="mctpl-desc" style="margin-top:4px">' +
              K.esc(p.description) + '</div>' : '') +
            (tags ? '<div class="mctpl-badges">' + tags + '</div>' : '') +
          '</div>' +
        '</div>' +
      '</div>' +
      '<div class="mctpl-foot">' +
        '<span class="grow">' + K.esc((p.authors || []).join('、') || p.id) + '</span>' +
        '<button class="btn btn--sm btn--ghost btn--icon" data-act="keywords" data-pid="' + K.esc(p.id) +
          '" type="button" title="关键词与权限">' + K.icon('magic') + '</button>' +
        (hasSettings
          ? '<button class="btn btn--sm btn--ghost btn--icon" data-act="settings" data-pid="' + K.esc(p.id) +
            '" type="button" title="模板设置">' + K.icon('sliders') + '</button>' : '') +
        '<button class="btn btn--sm btn--ghost btn--icon" data-act="download" data-pid="' + K.esc(p.id) +
          '" type="button" title="下载模板包">' + K.icon('download') + '</button>' +
        '<button class="btn btn--sm btn--ghost btn--icon" data-act="detail" data-pid="' + K.esc(p.id) +
          '" type="button" title="模板详情">' + K.icon('chevron-right') + '</button>' +
      '</div>' +
    '</div>';
  }

  function paintBroken() {
    var wrap = document.getElementById('mc-tpl-broken-card');
    var box = document.getElementById('mc-tpl-broken');
    if (!wrap || !box) return;
    if (!S.broken.length) { wrap.hidden = true; box.innerHTML = ''; return; }
    wrap.hidden = false;
    box.innerHTML =
      '<p class="hint" style="margin-bottom:6px">这些目录放在模板目录里，但没有能读懂的 ' +
      '<code class="mono">manifest.json</code>，面板不会加载它们（不是模板包？）：</p>' +
      S.broken.map(function (b) {
        return '<div class="row gap-2 text-sm"><code class="mono">' + K.esc(b.folder) +
          '</code><span class="muted grow">' + K.esc(b.reason) + '</span></div>';
      }).join('') +
      '<p class="hint" style="margin-top:6px">目录位置：<code class="mono">' +
      K.esc(S.root) + '</code></p>';
  }

  /* ---------- 详情 ---------- */

  function openDetail(pid) {
    /* 面包屑那条已经把当前 id 写进 data-pid。S.items 万一还没加载完 / 被重载，
       find() 会落空——原来这里直接 return，就是「点了详情没反应（看着像回列表）」
       的根因之一；现在用 S.cur 兜底（id 必须对得上，绝不打开错的模板）。 */
    var p = find(pid) || (S.cur && String(S.cur.id) === String(pid) ? S.cur : null);
    if (!p) return;
    S.cur = p;
    S.view = 'detail';
    S.dirty = false;
    paint();   // 先同步切到详情视图，不用等关键词请求回来
    K.get(API.keywords, { id: pid }).then(function (res) {
      if (!res.ok) { WM.toast(res.message, 'danger'); return; }
      var d = res.data || {};
      S.servers = d.servers || [];
      S.kvs = {};
      ((d.item || {}).kvs || []).forEach(function (x) {
        S.kvs[String(x.key)] = {
          keywords: (x.keywords || []).map(function (w) {
            return { token: String(w.token || ''), key: String(w.key || ''), is_regex: !!w.is_regex };
          }),
          specifyOther: !!x.specifyOther,
          multipleAccountTips: x.multipleAccountTips !== false,
          permission: Number(x.permission || 0)
        };
      });
      (d.templates || []).forEach(function (t) {
        if (!S.kvs[String(t.key)]) {
          S.kvs[String(t.key)] = { keywords: [], specifyOther: false,
            multipleAccountTips: true, permission: 0 };
        }
      });
      paint();
    });
  }

  function paintDetail() {
    var body = document.getElementById('mc-tpl-body');
    var p = S.cur;
    if (!body || !p) return;

    var tags = (p.tags || []).map(function (t) {
      return '<span class="badge badge--primary">' + K.esc(t) + '</span>';
    }).join('');
    var tpls = p.templates || [];

    body.innerHTML =
      '<div class="mctpl-bar">' +
        '<button class="btn btn--sm" data-act="back" type="button">' +
          K.icon('arrow-left') + '模板详情</button>' +
        '<div class="grow"></div>' +
        '<button class="btn btn--sm" data-act="savekw" type="button"' +
          (S.dirty ? '' : ' disabled') + '>保存</button>' +
        (settingsPathOf(p)
          ? '<button class="btn btn--sm" data-act="settings" data-pid="' + K.esc(p.id) +
            '" type="button">' + K.icon('sliders') + '配置</button>' : '') +
        '<button class="btn btn--sm btn--danger" data-act="del" data-pid="' + K.esc(p.id) +
          '" type="button">' + K.icon('trash') + '删除</button>' +
      '</div>' +
      '<div class="card"><div class="card-body">' +
        '<div class="mctpl-hero">' +
          (p.icon ? iconUrl(p, 72) : iconPh(72)) +
          '<div class="grow">' +
            '<div class="mctpl-title"><b style="font-size:17px">' + K.esc(p.name) + '</b>' +
              (p.version ? '<span class="badge">v' + K.esc(p.version) + '</span>' : '') +
            '</div>' +
            (p.description ? '<div class="mctpl-desc" style="margin-top:4px">' +
              K.esc(p.description) + '</div>' : '') +
            '<div class="mctpl-badges">' +
              '<span class="badge">模板: ' + tpls.length + '</span>' +
              '<span class="badge">依赖: ' + ((p.dependencies || []).length || '无') + '</span>' +
              (tags || '') +
            '</div>' +
            '<div class="hint" style="margin-top:8px">作者: ' +
              K.esc((p.authors || []).join('、') || '–') + ' · ' + fmtSize(p.size) +
              ' · 更新于 ' + K.esc(K.ts(p.mtime, false)) + '</div>' +
          '</div>' +
        '</div>' +
      '</div></div>' +
      tpls.map(function (t, i) { return subBlock(p, t, i); }).join('');
  }

  function subBlock(p, t, idx) {
    var conf = S.kvs[String(t.key)] || { keywords: [], specifyOther: false,
      multipleAccountTips: true, permission: 0 };
    var permOpts = PERM_OPTS.map(function (o) {
      return '<option value="' + o.v + '"' +
        (String(o.v) === String(conf.permission) ? ' selected' : '') + '>' + o.label + '</option>';
    }).join('');

    return '<div class="mctpl-sub">' +
      '<div class="mctpl-sub-h">' +
        '<span class="badge">子模板 #' + (idx + 1) + '</span>' +
        '<h3>' + K.esc(t.name) + '</h3>' +
        '<code class="mono hint">' + K.esc(t.key) + '</code>' +
        '<div class="grow"></div>' +
        '<span class="badge">查询模式</span>' +
        '<span class="badge">' + (t.width ? t.width + 'px' : '自动宽度') + '</span>' +
        (t.settings_allow && t.settings_path ? '<span class="badge badge--ok">支持设置</span>' : '') +
      '</div>' +
      '<div class="mctpl-rule" data-tpl="' + K.esc(t.key) + '">' +
        '<div class="mctpl-rule-h"><b>关键词规则</b>' +
          '<span class="hint grow">玩家在群里发这些词就会收到对应的图</span>' +
          '<button class="btn btn--sm" data-addkw="' + K.esc(t.key) + '" type="button">' +
            K.icon('plus') + '添加关键词</button>' +
        '</div>' +
        '<div data-kwlist="' + K.esc(t.key) + '">' +
          (conf.keywords.length
            ? conf.keywords.map(function (w) { return kwRow(t.key, w); }).join('')
            : '<p class="hint">还没有触发词，这个模板暂时不会被触发。</p>') +
        '</div>' +
        '<div class="mctpl-grid2">' +
          '<label class="mctpl-sw"><span class="switch"><input type="checkbox" data-opt="other" data-tpl="' +
            K.esc(t.key) + '"' + (conf.specifyOther ? ' checked' : '') + '><i></i></span>' +
            '允许指定他人</label>' +
          '<label class="mctpl-sw"><span class="switch"><input type="checkbox" data-opt="mtips" data-tpl="' +
            K.esc(t.key) + '"' + (conf.multipleAccountTips ? ' checked' : '') + '><i></i></span>' +
            '多账号提示</label>' +
        '</div>' +
        '<div class="row gap-2 items-center">' +
          '<span class="text-sm muted" style="flex:none">权限配置</span>' +
          '<select class="input" data-opt="perm" data-tpl="' + K.esc(t.key) + '" ' +
            'style="max-width:220px">' + permOpts + '</select>' +
        '</div>' +
      '</div>' +
      '<div class="mctpl-ops">' +
        '<button class="btn btn--sm" data-act="preview" data-pid="' + K.esc(p.id) +
          '" data-key="' + K.esc(t.key) + '" type="button">' + K.icon('eye') + '渲染预览</button>' +
        (t.settings_allow && t.settings_path
          ? '<button class="btn btn--sm" data-act="tsettings" data-pid="' + K.esc(p.id) +
            '" data-path="' + K.esc(t.settings_path) + '" type="button">' +
            K.icon('sliders') + '配置</button>' : '') +
        '<button class="btn btn--sm" data-act="timing" data-pid="' + K.esc(p.id) +
          '" data-key="' + K.esc(t.key) + '" type="button">' + K.icon('clock') + '渲染时机</button>' +
      '</div>' +
    '</div>';
  }

  function kwRow(tplKey, w) {
    var srvOpts = ['<option value="">不指定服务器</option>'].concat(
      (S.servers || []).map(function (s) {
        return '<option value="' + K.esc(s.id) + '"' +
          (String(s.id) === String(w.token) ? ' selected' : '') + '>' + K.esc(s.name) + '</option>';
      })).join('');
    var typeOpts = '<option value="plain"' + (w.is_regex ? '' : ' selected') + '>普通</option>' +
                   '<option value="regex"' + (w.is_regex ? ' selected' : '') + '>正则</option>';
    return '<div class="mctpl-kwrow" data-kwrow>' +
      '<input class="input" data-kw="text" value="' + K.esc(w.key || '') +
        '" placeholder="触发词，例如 我的信息">' +
      '<select class="input" data-kw="type">' + typeOpts + '</select>' +
      '<select class="input wide" data-kw="server">' + srvOpts + '</select>' +
      '<button class="btn btn--sm btn--ghost btn--icon" data-delkw type="button" title="删掉这一条">' +
        K.icon('times') + '</button>' +
    '</div>';
  }

  function markDirty() {
    S.dirty = true;
    var btn = document.querySelector('[data-act="savekw"]');
    if (btn) btn.disabled = false;
  }

  function collectKvs() {
    var out = [];
    Object.keys(S.kvs).forEach(function (key) {
      var conf = S.kvs[key];
      var words = [];
      Array.prototype.forEach.call(
        document.querySelectorAll('[data-kwlist="' + key + '"] [data-kwrow]'), function (row) {
          var text = (row.querySelector('[data-kw="text"]').value || '').trim();
          if (!text) return;
          words.push({
            token: row.querySelector('[data-kw="server"]').value,
            key: text,
            is_regex: row.querySelector('[data-kw="type"]').value === 'regex'
          });
        });
      out.push({
        key: key,
        keywords: words,
        specifyOther: !!conf.specifyOther,
        multipleAccountTips: !!conf.multipleAccountTips,
        permission: Number(conf.permission || 0)
      });
    });
    return out;
  }

  function saveKeywords(btn) {
    var p = S.cur;
    if (!p) return;
    K.run(btn, function () {
      return K.post(API.kwSave, { pid: p.id, kvs: collectKvs() }).then(function (res) {
        WM.toast(res.message, res.ok ? 'ok' : 'danger');
        if (!res.ok) return;
        S.dirty = false;
        if (btn) btn.disabled = true;
        /* 保存后重新拉一遍：服务端会丢掉认不出的服务器/模板 key，
           重画一次才能把真实结果反映到页面上。 */
        return load().then(function () { openDetail(p.id); });
      });
    });
  }

  /* ---------- 设置页 ---------- */

  function openSettings(pid, path) {
    var p = find(pid);
    if (!p) return;
    S.settingsFrom = S.view;      // 从详情点进来的，返回时回详情
    S.cur = p;
    S.view = 'settings';
    S.setPath = path || settingsPathOf(p);
    /* 即使没有路径也照常 paint()：由 paintSettings 给出可见的中文错误提示。
       以前这里 toast 完就 return，视图状态已经是 settings 却没重绘，
       内容区就停在上一屏（或直接是一整块白底），看起来像「点配置没反应」。 */
    paint();
  }

  function paintSettings() {
    var body = document.getElementById('mc-tpl-body');
    var p = S.cur;
    if (!body || !p) return;
    /* 一次重绘一个 token：探测是异步的，期间用户可能切走/重进，旧结果必须丢弃。 */
    var token = S.settingsToken = (S.settingsToken || 0) + 1;
    var cands = settingsCandidatePaths(p, S.setPath);

    function showError(msg, tried) {
      WM.errorInto(body, msg + (tried.length ? '（已尝试：' + tried.join('、') + '）' : ''));
      var bar = document.createElement('div');
      bar.className = 'mctpl-ops';
      bar.innerHTML = '<button class="btn btn--sm" data-act="back" type="button">' +
        K.icon('arrow-left') + '返回详情</button>';
      body.appendChild(bar);
    }

    if (!cands.length) {
      showError('这个模板没有配置设置页，无法打开配置。', []);
      return;
    }

    WM.loadingInto(body, '正在加载设置页…');
    var tried = [];
    function tryNext(i) {
      if (token !== S.settingsToken) return;   // 视图已经切走，丢弃旧请求
      if (i >= cands.length) {
        showError('设置页加载失败：模板文件不存在或网络错误。', tried);
        return;
      }
      /* iframe 的 src 必须是 /template/proxy/<包id>/<路径>：模板自己的 JS 从
         URL 里正则提取包 id，才能读到自己的 /template/api/<id>/options。
         用同源请求带 cookie 探测（已登录且有模板页权限、或本机回环也可），确认能取到非空内容再塞 iframe；否则
         404 页在 iframe 里往往就是一整块白，用户看不到任何提示。 */
      var rel = String(cands[i]).replace(/^\/+/, '');
      var url = '/template/proxy/' + encodeURIComponent(p.id) + '/' + rel;
      tried.push(rel);
      fetch(url, { credentials: 'same-origin' }).then(function (res) {
        if (!res.ok) { tryNext(i + 1); return; }
        return res.text().then(function (txt) {
          if (!txt || !txt.trim()) { tryNext(i + 1); return; }
          if (token !== S.settingsToken || S.view !== 'settings' ||
              !S.cur || String(S.cur.id) !== String(p.id)) return;
          S.setPath = cands[i];   // 记住真正打开的路径，面包屑再进时直接复用
          /* 面包屑仍由 paint() → syncShellCrumb() 统一渲染，这里只放 iframe。 */
          body.innerHTML = '<iframe class="mctpl-frame" src="' + K.esc(url) +
            '" title="模板设置"></iframe>';
        });
      }).catch(function () { tryNext(i + 1); });
    }
    tryNext(0);
  }

  /* ---------------- 上传 ---------------- */

  function upload() {
    var foot = WM.el('div', 'flex gap-2');
    var cancel = WM.el('button', 'btn', '取消');
    cancel.type = 'button';
    var ok = WM.el('button', 'btn btn--primary', '上传安装');
    ok.type = 'button';
    foot.appendChild(cancel);
    foot.appendChild(ok);

    var body =
      '<div><label class="text-sm">模板包（zip）</label>' +
      '<input class="input mt-1" id="mc-tpl-file" type="file" accept=".zip,.ezimg,application/zip">' +
      '<p class="hint mt-1">就是模板包目录压成 zip：**压缩包根目录里**要有 ' +
      '<code class="mono">manifest.json</code>（别多套一层文件夹）。' +
      '也支持 EasyBot 的 .ezimg 模板包，上传后自动转换。</p></div>' +
      '<div class="row between items-center" style="margin-top:14px">' +
        '<div><div class="text-sm">覆盖安装</div>' +
        '<p class="hint">同名包已存在时直接替换（包里的配置会保留）</p></div>' +
        '<span class="switch shrink-0"><input type="checkbox" id="mc-tpl-ow"><i></i></span>' +
      '</div>';

    // bodyHtml：静态模板，没有动态数据
    var m = WM.modal({
      title: '上传模板包', icon: 'upload', size: '', bodyHtml: body, footer: foot
    });
    cancel.addEventListener('click', m.close);

    ok.addEventListener('click', function () {
      var input = m.el.querySelector('#mc-tpl-file');
      var file = input.files && input.files[0];
      if (!file) { WM.toast('先选一个 zip 文件', 'danger'); return; }
      if (file.size > MAX_UPLOAD) {
        WM.toast('文件超过 ' + (MAX_UPLOAD / 1048576) + 'MB，装不了', 'danger');
        return;
      }
      var overwrite = m.el.querySelector('#mc-tpl-ow').checked;
      K.run(ok, function () {
        return readBase64(file).then(function (b64) {
          return K.post(API.install, { zip: b64, overwrite: overwrite });
        }).then(function (res) {
          var d = (res.data || {});
          if (res.ok && d.conflict && !overwrite) {
            /* 同名包已存在：问一句再覆盖。后端特意回 200 + conflict 而不是 4xx，
               就是为了让这里能先问、而不是先弹一个红色的错。 */
            return WM.confirm({
              title: '模板包已存在',
              body: '「' + (d.name || d.id) + '」已经装过了。要覆盖安装吗？',
              okText: '覆盖安装', danger: true
            }).then(function (yes) {
              if (!yes) return false;
              m.el.querySelector('#mc-tpl-ow').checked = true;
              return K.post(API.install, { zip: b64, overwrite: true }).then(function (r2) {
                WM.toast(r2.message, r2.ok ? 'ok' : 'danger');
                if (r2.ok) { m.close(); load(); }
                return false;
              });
            });
          }
          WM.toast(res.message, res.ok ? 'ok' : 'danger');
          if (res.ok) { m.close(); load(); }
        });
      });
    });
  }

  function readBase64(file) {
    return new Promise(function (resolve, reject) {
      var fr = new FileReader();
      fr.onload = function () { resolve(String(fr.result || '')); };
      fr.onerror = function () { reject(new Error('读文件失败')); };
      fr.readAsDataURL(file);
    });
  }

  /* ---------------- 试渲染 ---------------- */

  function preview(pid, key) {
    var p = find(pid);
    if (!p) return;
    var tpls = p.templates || [];
    if (!tpls.length) { WM.toast('这个包里没有模板项', 'danger'); return; }
    if (key) {
      var hit = tpls.filter(function (t) { return String(t.key) === String(key); })[0];
      if (!hit) key = '';
    }

    var body =
      '<div class="grid cols-2" style="gap:12px 16px">' +
        '<div><label class="text-sm">模板</label>' +
          '<select class="input mt-1" id="mc-pv-tpl">' +
            tpls.map(function (t) {
              return '<option value="' + K.esc(t.key) + '"' +
                (String(t.key) === String(key) ? ' selected' : '') + '>' +
                K.esc(t.name) + '（' + K.esc(t.key) + '）</option>';
            }).join('') +
          '</select></div>' +
        '<div><label class="text-sm">服务器</label>' +
          '<select class="input mt-1" id="mc-pv-srv">' +
            '<option value="">不指定</option>' +
            (S.servers || []).map(function (s) {
              return '<option value="' + K.esc(s.id) + '">' + K.esc(s.name) + '</option>';
            }).join('') +
          '</select></div>' +
        '<div><label class="text-sm">玩家名（用于 %player_name% 这类变量）</label>' +
          '<input class="input mt-1" id="mc-pv-name" placeholder="留空则按未绑定渲染"></div>' +
        '<div><label class="text-sm">QQ 号（可选）</label>' +
          '<input class="input mt-1" id="mc-pv-uid" placeholder="用于 from_user_id"></div>' +
      '</div>' +
      '<div id="mc-pv-out" style="margin-top:14px">' +
        '<p class="hint" style="text-align:center;padding:24px 0">' +
        '填好参数后，点右下角「渲染」开始出图</p></div>';

    var foot = WM.el('div', 'flex gap-2');
    var close = WM.el('button', 'btn', '关闭');
    close.type = 'button';
    var go = WM.el('button', 'btn btn--primary', '渲染');
    go.type = 'button';
    foot.appendChild(close); foot.appendChild(go);

    // bodyHtml：HTML；模板 key / 名称、服务器 id / 名称上面都已 K.esc，标题由 WM.modal 转义
    var m = WM.modal({
      title: '渲染预览 · ' + (p.name || pid), icon: 'eye', size: 'lg',
      bodyHtml: body, footer: foot
    });
    close.addEventListener('click', m.close);

    function run() {
      var out = m.el.querySelector('#mc-pv-out');
      var payload = {
        pid: pid,
        key: m.el.querySelector('#mc-pv-tpl').value,
        server_id: m.el.querySelector('#mc-pv-srv').value,
        player_name: m.el.querySelector('#mc-pv-name').value.trim(),
        user_id: m.el.querySelector('#mc-pv-uid').value.trim()
      };
      K.run(go, function () {
        WM.loadingInto(out, '正在渲染…');
        return K.post(API.preview, payload).then(function (res) {
          if (!res.ok) { WM.errorInto(out, res.message); return; }
          var d = res.data || {};
          if (!d.png) {
            WM.errorInto(out, d.message || '渲染失败');
            return;
          }
          out.innerHTML =
            '<div class="row gap-2 items-center" style="margin-bottom:8px">' +
              '<span class="badge badge--ok">渲染成功</span>' +
              '<span class="hint">' + K.esc(d.engine || '') + ' · ' +
              fmtSize(d.bytes) + '</span></div>' +
            '<div style="text-align:center;background:var(--surface-2);border-radius:8px;padding:12px">' +
              '<img src="data:image/png;base64,' + d.png + '" ' +
                'style="max-width:100%;border-radius:6px"></div>';
        });
      });
    }
    go.addEventListener('click', run);
  }

  /* ---------------- 渲染时机 ---------------- */

  function timing(pid, key) {
    var p = find(pid);
    if (!p) return;
    // bodyHtml：静态说明文字，没有动态数据（标题里的包名由 WM.modal 转义）
    WM.modal({
      title: '渲染时机 · ' + (p.name || pid), icon: 'clock', size: '',
      bodyHtml: '<p class="text-sm muted">模板的出图时机由「关键词」决定：玩家在群里' +
        '发出命中关键词的消息时，模板立刻渲染并把图发回群里。</p>' +
        '<p class="text-sm muted" style="margin-top:10px">渲染在面板的无头浏览器里进行，' +
        '通常 1~3 秒出图；模板自带的变量（如 %player_name%）会在出图时向对应服务器' +
        '的 PlaceholderAPI 查询。</p>'
    });
  }

  /* ---------------- 事件 ---------------- */

  root.addEventListener('click', function (e) {
    /* 列表里点卡片正文 = 进详情（只有列表视图有卡片） */
    if (S.view === 'list') {
      var card = e.target.closest('.mctpl-card');
      if (card && !e.target.closest('button')) { setRoute('detail', card.dataset.pid); return; }
    }

    var add = e.target.closest('[data-addkw]');
    if (add) {
      var key = add.dataset.addkw;
      var box = document.querySelector('[data-kwlist="' + key + '"]');
      if (!box) return;
      var hint = box.querySelector('.hint');
      if (hint) hint.remove();
      box.insertAdjacentHTML('beforeend', kwRow(key, { token: '', key: '', is_regex: false }));
      markDirty();
      return;
    }

    var del = e.target.closest('[data-delkw]');
    if (del) {
      del.closest('[data-kwrow]').remove();
      markDirty();
      return;
    }

    var btn = e.target.closest('[data-act]');
    if (btn) {
      var pid = btn.dataset.pid;
      var act = btn.dataset.act;
      if (act === 'download') { downloadTemplate(btn); return; }
      if (act === 'detail') { setRoute('detail', pid); return; }
      if (act === 'keywords') { setRoute('detail', pid); return; }
      if (act === 'settings') { setRoute('settings', pid); return; }
      if (act === 'tsettings') { setRoute('settings', pid, btn.dataset.path); return; }
      if (act === 'preview') { preview(pid, btn.dataset.key); return; }
      if (act === 'timing') { timing(pid, btn.dataset.key); return; }
      if (act === 'savekw') { saveKeywords(btn); return; }
      if (act === 'back') {
        if (S.view === 'settings' && S.settingsFrom === 'detail' && S.cur) {
          setRoute('detail', S.cur.id);
        } else {
          setRoute('list');
        }
        return;
      }
      if (act === 'del') {
        var p = find(pid);
        K.confirm({
          title: '删除模板包',
          body: '「' + ((p && p.name) || pid) + '」连同它的关键词与设置都会被删掉，' +
                '文件从磁盘上移除。这个操作不能撤销。',
          okText: '删除'
        }).then(function (yes) {
          if (!yes) return;
          K.run(btn, function () {
            return K.post(API.del, { id: pid }).then(function (res) {
              WM.toast(res.message, res.ok ? 'ok' : 'danger');
              if (res.ok) { setRoute('list'); load(); }
            });
          });
        });
        return;
      }
      return;
    }
  });

  root.addEventListener('input', function (e) {
    if (e.target.closest('[data-kwrow]')) markDirty();
  });

  root.addEventListener('change', function (e) {
    var el = e.target;
    var opt = el.getAttribute && el.getAttribute('data-opt');
    if (!opt) return;
    var key = el.getAttribute('data-tpl');
    var conf = S.kvs[key];
    if (!conf) return;
    if (opt === 'other') conf.specifyOther = !!el.checked;
    else if (opt === 'mtips') conf.multipleAccountTips = !!el.checked;
    else if (opt === 'perm') conf.permission = Number(el.value || 0);
    markDirty();
  });

  document.getElementById('mc-tpl-upload').addEventListener('click', upload);
  K.search('mc-tpl-search', function (v) { S.kw = (v || '').trim(); paint(); });

  load();
})();
'''


def get_html() -> str:
    body = head(
        "图片模板", "",
        actions='<button class="btn btn--primary" id="mc-tpl-upload" type="button">'
                + ICON("upload") + ' 上传模板包</button>',
        title_extra='<span class="mctpl-render-badge" id="mc-tpl-render-badge"></span>')

    body += '<div id="mc-tpl-body"></div>'

    body += '<div style="margin-top:16px" hidden id="mc-tpl-broken-card"><div class="card">' \
            '<div class="card-head"><div class="grow"><h3>认不出的目录</h3></div></div>' \
            '<div id="mc-tpl-broken" class="card-body tight"></div></div></div>'

    # 搜索框挂在列表视图里（详情/设置视图不需要），所以放在 body 容器外面、
    # 由 JS 控制显示与否。
    body = body.replace(
        '<div id="mc-tpl-body"></div>',
        '<div class="row gap-2 items-center wrap" id="mc-tpl-toolbar" '
        'style="margin-bottom:14px">' + search_box("mc-tpl-search", "搜索包名 / 作者") +
        '<span class="hint" id="mc-tpl-hint"></span></div>'
        '<div id="mc-tpl-body"></div>')

    return ('<style>%s</style>\n<div id="mc-root">%s</div>\n<script>%s</script>'
            % (_CSS, body, _JS))
