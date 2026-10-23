"""
图片模板页
==========

「扩展管理 → 图片模板」。EasyBot 的图片模板是一整套 Vue/Vite 应用（模板包里
自带 `index.html` 和一堆 `assets/`），不是一段 HTML 片段，所以面板这边按
「**托管 + 无头浏览器访问**」的方式跑：

    /template/proxy/<包id>/<文件>      公开路由，把包里的文件原样吐给浏览器
    /template/api/<包id>/options       模板读自己的配置
    /template/api/<包id>/placeholder   模板问 PAPI 变量
    /api/mc/admin/templates/...        这一页用的管理接口

页面上四块：

  1. **模板包列表**：装了哪些包、版本、模板数、已配关键词；上传 / 详情 / 关键词 /
     设置 / 预览 / 删除。
  2. **关键词**：哪个词触发哪个模板、在哪个服务器上生效。这是「图片模板」真正
     被用起来的入口 —— 配了词，玩家在群里发这个词就会收到图。
  3. **模板设置**：模板自带的设置页（`settings.path`）嵌在 iframe 里，那是模板
     自己的前端，面板只负责把文件吐给它。
  4. **试渲染**：选模板 + 填个玩家名，真渲染一张出来看效果。渲染器没配好时这里
     会说清楚该去哪配。

**内置卡片**（玩家信息卡 / 在线玩家列表）是面板自带的，不用装包，给「没配模板
但开了图片模式」的命令兜底；这一页也放了两个按钮可以直接试渲染看效果。
"""

from ..kit import ICON, JS_KIT, card, head, search_box

_JS = r'''
(function () {
  'use strict';
''' + JS_KIT + r'''
  var root = document.getElementById('mc-root');
  if (!root) return;

  var API = {
    list:     '/api/mc/admin/templates',
    install:  '/api/mc/admin/templates/install',
    del:      '/api/mc/admin/templates/delete',
    detail:   '/api/mc/admin/templates/detail',
    keywords: '/api/mc/admin/templates/keywords',
    kwSave:   '/api/mc/admin/templates/keywords/save',
    preview:  '/api/mc/admin/templates/preview',
    file:     '/api/mc/admin/templates/file'
  };

  /* 上传上限跟后端对齐（80MB）：本地先拦一道，省得传完才被拒 */
  var MAX_UPLOAD = 80 * 1024 * 1024;

  var S = { items: [], broken: [], renderer: {}, root: '', kw: '', servers: [] };

  /* 关键词弹窗里「每个模板一份」的那条配置（EasyBot 的结构），保存时要原样带回 */
  var KWC = {};

  function confOf(key) {
    return KWC[String(key)] || {};
  }

  function visible() {
    if (!S.kw) return S.items;
    var kw = S.kw.toLowerCase();
    return S.items.filter(function (p) {
      return (p.name + ' ' + p.id + ' ' + (p.authors || []).join(' ')).toLowerCase().indexOf(kw) >= 0;
    });
  }

  function find(id) {
    for (var i = 0; i < S.items.length; i++) {
      if (String(S.items[i].id) === String(id)) return S.items[i];
    }
    return null;
  }

  /* ---------------- 加载 ---------------- */

  function load() {
    return K.get(API.list).then(function (res) {
      if (!res.ok) { WM.errorInto(document.getElementById('mc-tpl-list'), res.message); return; }
      var d = res.data || {};
      S.items = d.items || [];
      S.broken = d.broken || [];
      S.renderer = d.renderer || {};
      S.root = d.root || '';
      paintRenderer();
      paint();
    });
  }

  function paintRenderer() {
    var box = document.getElementById('mc-tpl-render');
    var ok = !!(S.renderer && S.renderer.engine_effective);
    var engine = ok ? S.renderer.engine_effective : '不可用';
    var detail = ok
      ? (S.renderer.browser ? ('浏览器：' + K.esc(S.renderer.browser)) : '浏览器未指定') +
        ' · 并发 ' + (S.renderer.concurrency || 1)
      : '没有可用的渲染引擎，模板出不了图。多半是没装 Playwright（pip install playwright），' +
        '或没找到本机浏览器 —— 到「面板设置 → 系统设置 → 图片渲染」看具体原因。';
    box.innerHTML =
      '<div class="row gap-2 items-center">' +
        K.dot(ok, '渲染就绪', '渲染不可用') +
        '<span class="badge">' + K.esc(engine) + '</span>' +
        '<span class="hint grow">' + detail + '</span>' +
        '<a class="btn btn--sm" href="#settings_system">去配置</a>' +
      '</div>';
  }

  function paint() {
    var box = document.getElementById('mc-tpl-list');
    var hint = document.getElementById('mc-tpl-hint');
    var items = visible();
    if (hint) {
      hint.textContent = S.items.length
        ? ('共 ' + S.items.length + ' 个模板包' +
           (S.broken.length ? '，另有 ' + S.broken.length + ' 个目录认不出来' : ''))
        : '';
    }
    if (!items.length) {
      K.empty(box, S.kw
        ? { icon: 'search', title: '没有匹配的模板包', body: '换个关键词试试' }
        : { icon: 'cubes', title: '还没有模板包',
            body: '点右上角「上传模板包」把 EasyBot 那几套模板导进来（zip 压缩包）' });
    } else {
      box.innerHTML = items.map(row).join('');
    }
    paintBroken();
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

  function row(p) {
    var kwBadge = '';
    var kw = p.keywords || {};
    var n = 0;
    for (var k in kw) n += (kw[k] || []).length;
    kwBadge = n
      ? '<span class="badge badge--ok" title="已配关键词">' + n + ' 个触发词</span>'
      : '<span class="badge">未配触发词</span>';

    var tpls = (p.templates || []).map(function (t) {
      return '<span class="badge" title="' + K.esc(t.path) + '">' + K.esc(t.name) + '</span>';
    }).join(' ') || '<span class="hint">包里没有模板项</span>';

    var iconUrl = p.icon
      ? '<img src="/template/proxy/' + K.esc(p.id) + '/' + K.esc(p.icon.replace(/^\//, '')) +
        '" alt="" style="width:38px;height:38px;border-radius:8px;object-fit:contain;flex-shrink:0" onerror="this.remove()">'
      : '';

    return '<div class="card" style="box-shadow:none;margin-bottom:10px" data-pid="' + K.esc(p.id) + '">' +
      '<div class="card-body">' +
        '<div class="row gap-2 items-start">' +
          iconUrl +
          '<div class="grow" style="min-width:0">' +
            '<div class="row gap-2 items-center wrap">' +
              '<b>' + K.esc(p.name) + '</b>' +
              (p.version ? '<span class="badge">v' + K.esc(p.version) + '</span>' : '') +
              kwBadge +
            '</div>' +
            '<div class="hint" style="margin-top:2px">' +
              '<code class="mono">' + K.esc(p.id) + '</code>' +
              ((p.authors || []).length ? ' · ' + K.esc((p.authors || []).join('、')) : '') +
              ' · ' + fmtSize(p.size) + ' · 更新于 ' + K.esc(K.ts(p.mtime, false)) +
            '</div>' +
            (p.description ? '<p class="hint" style="margin-top:4px">' + K.esc(p.description) + '</p>' : '') +
            '<div class="row gap-1 wrap" style="margin-top:6px">' + tpls + '</div>' +
          '</div>' +
        '</div>' +
        '<div class="row gap-2 wrap" style="margin-top:10px">' +
          '<button class="btn btn--sm btn--primary" data-act="keywords" data-pid="' + K.esc(p.id) +
            '" type="button">关键词</button>' +
          '<button class="btn btn--sm" data-act="preview" data-pid="' + K.esc(p.id) +
            '" type="button">试渲染</button>' +
          '<button class="btn btn--sm" data-act="detail" data-pid="' + K.esc(p.id) +
            '" type="button">详情</button>' +
          (p.settings_path
            ? '<button class="btn btn--sm" data-act="settings" data-pid="' + K.esc(p.id) +
              '" type="button">模板设置</button>'
            : '') +
          '<button class="btn btn--sm btn--danger" data-act="del" data-pid="' + K.esc(p.id) +
            '" type="button" style="margin-left:auto">删除</button>' +
        '</div>' +
      '</div>' +
    '</div>';
  }

  function fmtSize(n) {
    if (n == null) return '–';
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
    return (n / 1024 / 1024).toFixed(1) + ' MB';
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
      '<input class="input mt-1" id="mc-tpl-file" type="file" accept=".zip,application/zip">' +
      '<p class="hint mt-1">就是模板包目录压成 zip：**压缩包根目录里**要有 ' +
      '<code class="mono">manifest.json</code>（别多套一层文件夹）。</p></div>' +
      '<div class="row between items-center" style="margin-top:14px">' +
        '<div><div class="text-sm">覆盖安装</div>' +
        '<p class="hint">同名包已存在时直接替换（包里的配置会保留）</p></div>' +
        '<span class="switch shrink-0"><input type="checkbox" id="mc-tpl-ow"><i></i></span>' +
      '</div>';

    var m = WM.modal({
      title: '上传模板包', icon: 'upload', size: '', body: body, footer: foot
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

  /* ---------------- 详情 ---------------- */

  function detail(pid) {
    K.get(API.detail, { id: pid }).then(function (res) {
      if (!res.ok) { WM.toast(res.message, 'danger'); return; }
      var p = (res.data || {}).item || {};
      var rows = (p.templates || []).map(function (t) {
        return '<div class="row gap-2" style="padding:6px 0">' +
          '<div class="grow" style="min-width:0">' +
            '<b class="text-sm">' + K.esc(t.name) + '</b>' +
            '<div class="hint"><code class="mono">' + K.esc(t.key) + '</code> · ' +
              K.esc(t.path) + (t.width ? ' · 宽 ' + t.width + 'px' : '') + '</div>' +
          '</div>' +
          (t.settings_allow && t.settings_path
            ? '<span class="badge">有设置页</span>' : '') +
        '</div>';
      }).join('') || '<p class="text-sm muted">包里没有模板项。</p>';

      var html =
        '<div class="grid cols-2" style="gap:10px 20px">' +
          K.field('包 id', p.id) + K.field('版本', p.version) +
          K.field('作者', (p.authors || []).join('、')) +
          K.field('标签', (p.tags || []).join('、')) +
          K.field('目录大小', fmtSize(p.size)) +
          K.field('依赖', (p.dependencies || []).join('、') || '无') +
        '</div>' +
        (p.description ? '<p class="hint" style="margin-top:10px">' + K.esc(p.description) + '</p>' : '') +
        '<h4 class="text-sm" style="margin:14px 0 4px">模板</h4>' + rows +
        '<p class="hint" style="margin-top:10px">目录：<code class="mono">' +
        K.esc(S.root) + '\\' + K.esc(p.folder) + '</code></p>';

      WM.modal({ title: '模板包 · ' + (p.name || pid), icon: 'cubes', size: 'lg', body: html });
    });
  }

  /* ---------------- 关键词 ---------------- */

  function kwModal(pid) {
    K.get(API.keywords, { id: pid }).then(function (res) {
      if (!res.ok) { WM.toast(res.message, 'danger'); return; }
      var d = res.data || {};
      var item = d.item || {};
      var tpls = d.templates || [];
      var servers = d.servers || [];
      if (!tpls.length) { WM.toast('这个包里没有模板项，配不了关键词', 'danger'); return; }

      /* 服务器清单是关键词行下拉框要用的，存下来给 kwRow 用（预览弹窗也用它） */
      S.servers = servers;
      KWC = {};
      (item.kvs || []).forEach(function (x) { KWC[String(x.key)] = x; });

      /* EasyBot 的结构是「每个模板一项，项里挂一串关键词，每个词带自己的服务器」。
         这里照这个结构画：模板一个区块，区块里每行一个词。 */
      var body = '<p class="text-sm muted" style="margin-bottom:12px">' +
        '玩家在群里发这些词就会收到对应的图。同一个词在不同服务器上可以各配一条 —— ' +
        '玩家在哪台服务器，就触发哪一台的那条。</p>' +
        tpls.map(function (t) {
          var conf = confOf(t.key);
          var words = conf.keywords || [];
          return '<div class="card" style="box-shadow:none;margin-bottom:12px" data-tpl="' + K.esc(t.key) + '">' +
            '<div class="card-body tight">' +
              '<div class="row gap-2 items-center" style="margin-bottom:8px">' +
                '<b class="text-sm">' + K.esc(t.name) + '</b>' +
                '<code class="mono hint">' + K.esc(t.key) + '</code>' +
                '<span class="hint grow" style="text-align:right">' +
                  (t.width ? '宽 ' + t.width + 'px' : '') + '</span>' +
                '<button class="btn btn--sm" data-add="' + K.esc(t.key) + '" type="button">加一个词</button>' +
              '</div>' +
              '<div data-words="' + K.esc(t.key) + '">' +
                (words.length ? words.map(function (w) {
                  return kwRow(t.key, w.token, w.key, w.is_regex);
                }).join('') : '<p class="hint">还没有触发词，这个模板暂时不会被触发。</p>') +
              '</div>' +
              '<p class="hint" style="margin-top:6px;border-top:1px solid var(--border);padding-top:6px">' +
                'EasyBot 的「指定他人 / 自定义角色」两个字段会原样保留，' +
                '面板目前不按它们做限制。</p>' +
            '</div>' +
          '</div>';
        }).join('');

      var foot = WM.el('div', 'flex gap-2');
      var cancel = WM.el('button', 'btn', '取消');
      cancel.type = 'button';
      var ok = WM.el('button', 'btn btn--primary', '保存关键词');
      ok.type = 'button';
      foot.appendChild(cancel); foot.appendChild(ok);

      var m = WM.modal({
        title: '关键词 · ' + (item.pid || pid), icon: 'magic', size: 'lg',
        body: body, footer: foot
      });
      cancel.addEventListener('click', m.close);

      /* 服务器下拉的选项直接写在行里（行是动态加的，用模板函数生成） */
      m.el.addEventListener('click', function (e) {
        var add = e.target.closest('[data-add]');
        if (add) {
          var key = add.dataset.add;
          var box = m.el.querySelector('[data-words="' + key + '"]');
          if (box.querySelector('.hint')) box.innerHTML = '';     // 去掉「还没有触发词」
          var div = document.createElement('div');
          div.innerHTML = kwRow(key, '', '', false);
          box.appendChild(div.firstChild);
          return;
        }
        var del = e.target.closest('[data-delword]');
        if (del) { del.closest('[data-word]').remove(); return; }
      });

      ok.addEventListener('click', function () {
        var kvs = [];
        Array.prototype.forEach.call(m.el.querySelectorAll('[data-tpl]'), function (block) {
          var key = block.dataset.tpl;
          var words = [];
          Array.prototype.forEach.call(block.querySelectorAll('[data-word]'), function (row) {
            var token = row.querySelector('[data-w="server"]').value;
            var text = row.querySelector('[data-w="kw"]').value.trim();
            var re = row.querySelector('[data-w="regex"]').checked;
            if (text) words.push({ token: token, key: text, is_regex: re });
          });
          var mtips = block.querySelector('[data-opt="mtips"]');
          var conf = confOf(key);
          kvs.push({
            key: key, keywords: words,
            specifyOther: !!conf.specifyOther,
            multipleAccountTips: mtips ? mtips.checked : !!conf.multipleAccountTips,
            customRoleId: conf.customRoleId || null
          });
        });
        K.run(ok, function () {
          return K.post(API.kwSave, { pid: pid, kvs: kvs }).then(function (res) {
            WM.toast(res.message, res.ok ? 'ok' : 'danger');
            if (res.ok) { m.close(); load(); }
          });
        });
      });
    });
  }

  function kwRow(key, token, text, isRegex) {
    var opts = ['<option value="">任何服务器</option>'].concat(
      (S.servers || []).map(function (s) {
        return '<option value="' + K.esc(s.id) + '"' +
          (String(s.id) === String(token) ? ' selected' : '') + '>' + K.esc(s.name) + '</option>';
      })).join('');
    return '<div class="row gap-2 items-center" data-word="1" style="margin-bottom:6px">' +
      '<select class="input" data-w="server" style="width:150px">' + opts + '</select>' +
      '<input class="input grow" data-w="kw" value="' + K.esc(text || '') +
        '" placeholder="触发词，例如 我的信息">' +
      '<label class="row gap-1 items-center shrink-0 text-sm">' +
        '<span class="switch"><input type="checkbox" data-w="regex"' +
          (isRegex ? ' checked' : '') + '><i></i></span>正则</label>' +
      '<button class="btn btn--sm btn--ghost btn--icon" data-delword="1" type="button" ' +
        'title="删掉这一条">' + K.icon('times') + '</button>' +
    '</div>';
  }

  /* ---------------- 模板设置（iframe） ---------------- */

  function settings(pid) {
    var p = find(pid);
    if (!p) return;
    var path = p.settings_path;
    if (!path) { WM.toast('这个包没有设置页', 'danger'); return; }
    var url = API.file + '?id=' + encodeURIComponent(pid) +
              '&path=' + encodeURIComponent(path.replace(/^\//, ''));
    var html =
      '<p class="text-sm muted" style="margin-bottom:8px">下面是模板自带的设置页，改完它自己会保存。' +
      '加载不出来说明这个模板的设置页依赖 EasyBot 的私有接口 —— 那就只能改模板源码。</p>' +
      '<iframe src="' + K.esc(url) + '" style="width:100%;height:60vh;border:1px solid var(--border);' +
      'border-radius:8px;background:#fff"></iframe>';
    WM.modal({ title: '模板设置 · ' + p.name, icon: 'sliders', size: 'lg', body: html });
  }

  /* ---------------- 试渲染 ---------------- */

  function preview(pid, builtinKey) {
    var p = pid === '__builtin__' ? { id: '__builtin__', name: '内置卡片',
        templates: [{ key: 'player_card', name: '玩家信息卡' },
                    { key: 'online_card', name: '在线玩家列表' }] } : find(pid);
    if (!p) return;
    var tpls = p.templates || [];
    if (!tpls.length) { WM.toast('这个包里没有模板项', 'danger'); return; }

    var body =
      '<div class="grid cols-2" style="gap:12px 16px">' +
        '<div><label class="text-sm">模板</label>' +
          '<select class="input mt-1" id="mc-pv-tpl">' +
            tpls.map(function (t) {
              return '<option value="' + K.esc(t.key) + '"' +
                (builtinKey && t.key === builtinKey ? ' selected' : '') + '>' +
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
      '<div id="mc-pv-out" style="margin-top:14px"></div>';

    var foot = WM.el('div', 'flex gap-2');
    var close = WM.el('button', 'btn', '关闭');
    close.type = 'button';
    var go = WM.el('button', 'btn btn--primary', '渲染');
    go.type = 'button';
    foot.appendChild(close); foot.appendChild(go);

    var m = WM.modal({
      title: '试渲染 · ' + (p.name || pid), icon: 'eye', size: 'lg',
      body: body, footer: foot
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
        WM.loadingInto(out, '正在渲染…（第一次会慢一点）');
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
              fmtSize(d.bytes) + ' · ' + K.esc(d.url || '') + '</span></div>' +
            '<div style="text-align:center;background:var(--surface-2);border-radius:8px;padding:12px">' +
              '<img src="data:image/png;base64,' + d.png + '" ' +
                'style="max-width:100%;border-radius:6px"></div>';
        });
      });
    }
    go.addEventListener('click', run);
    run();
  }

  /* ---------------- 事件 ---------------- */

  root.addEventListener('click', function (e) {
    var btn = e.target.closest('[data-act]');
    if (btn) {
      var pid = btn.dataset.pid;
      var act = btn.dataset.act;
      if (act === 'keywords') { kwModal(pid); return; }
      if (act === 'preview') { preview(pid); return; }
      if (act === 'detail') { detail(pid); return; }
      if (act === 'settings') { settings(pid); return; }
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
              if (res.ok) load();
            });
          });
        });
        return;
      }
      return;
    }
    var bi = e.target.closest('[data-builtin]');
    if (bi) { preview('__builtin__', bi.dataset.builtin); return; }
  });

  document.getElementById('mc-tpl-upload').addEventListener('click', upload);
  K.search('mc-tpl-search', function (v) { S.kw = (v || '').trim(); paint(); });

  load();
})();
'''


def get_html() -> str:
    body = head(
        "图片模板", "上传模板包、配触发词、试渲染一张看看效果",
        actions='<button class="btn btn--primary" id="mc-tpl-upload" type="button">'
                + ICON("upload") + ' 上传模板包</button>')

    body += card(
        "渲染器", "",
        icon="eye",
        body='<div id="mc-tpl-render" class="card-body tight">检查中…</div>',
    )

    body += '<div style="margin-top:16px">' + card(
        "模板包", "EasyBot 的模板包可以直接上传使用；模板跑在无头浏览器里",
        icon="cubes",
        actions=search_box("mc-tpl-search", "搜索包名 / 作者") +
                '<span class="hint" id="mc-tpl-hint"></span>',
        body='<div id="mc-tpl-list" class="card-body tight">加载中…</div>',
    ) + '</div>'

    body += '<div style="margin-top:16px" hidden id="mc-tpl-broken-card">' + card(
        "认不出的目录", "", icon="exclamation-triangle",
        body='<div id="mc-tpl-broken" class="card-body tight"></div>',
    ) + '</div>'

    body += '<div style="margin-top:16px">' + card(
        "内置卡片", "面板自带的简单卡片，不用装模板包 —— "
                    "命令开了「图片模式」但没配模板时会用它兜底",
        icon="magic",
        body='<div class="card-body tight">'
             '<div class="row gap-2 wrap">'
             '<button class="btn btn--sm" data-builtin="player_card" type="button">试渲染：玩家信息卡</button>'
             '<button class="btn btn--sm" data-builtin="online_card" type="button">试渲染：在线玩家列表</button>'
             '</div>'
             '<p class="hint" style="margin-top:8px">这两个卡片是面板自己拼的 HTML，'
             '跟模板包走的是同一套渲染服务。要让它们跟关键词联动，得自己写模板包。</p>'
             '</div>',
    ) + '</div>'

    return '<div id="mc-root">%s</div>\n<script>%s</script>' % (body, _JS)
