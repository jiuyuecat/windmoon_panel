"""
mc_console 页面公共件：页头 HTML + 前端小工具集（JS）
=====================================================

mc_console 这轮要写十几个页面，全都是「列表 + 搜索 + 分页 + 详情弹窗 + 设置表单」
这几种形状。逐页重写一遍 JS 会有十几份几乎相同的分页逻辑，改一处漏三处，所以
公共部分集中放这里，页面只管描述自己的字段和行长什么样。

JS 里所有东西都挂在 `K` 上（`K.get` / `K.list` / `K.formModal` …），`K.esc` 就是
面板的 `WM.esc`。各页面外面统一包一层 IIFE，用 `K` 前先 `K.page()` 确认页面还活着。
"""

# --------------------------------------------------------------------------
# 页头
# --------------------------------------------------------------------------

ICON = lambda name: ('<svg class="ic ic-13"><use href="/static/icons.svg#i-%s"></use></svg>' % name)
ICON_LG = lambda name, size=18: ('<svg class="ic ic-%d" style="color:var(--primary)"><use href="/static/icons.svg#i-%s"></use></svg>' % (size, name))


def head(title: str, desc: str, actions: str = "") -> str:
    """页面顶部：标题 + 一句话说明 + 右侧动作按钮。"""
    return (
        '<div class="page-head"><div><h1>%s</h1><p>%s</p></div>'
        '<div class="actions">%s</div></div>' % (title, desc, actions)
    )


def card(title: str, desc: str = "", body: str = "", *, icon: str = "cube",
         actions: str = "", foot: str = "", body_id: str = "", tight: bool = False) -> str:
    """一张标准卡片。body 通常留空，由 JS 往里画。"""
    head_html = (
        '<div class="card-head">%s<div class="grow" style="min-width:0"><h3>%s</h3>%s</div>%s</div>'
        % (ICON_LG(icon), title, ('<p>%s</p>' % desc) if desc else "", actions)
    )
    body_html = '<div class="card-body%s"%s>%s</div>' % (
        " tight" if tight else "", (' id="%s"' % body_id) if body_id else "", body)
    foot_html = '<div class="card-foot"%s>%s</div>' % (
        "" if foot else " hidden", foot)
    return '<div class="card">%s%s%s</div>' % (head_html, body_html, foot_html)


def search_box(input_id: str, placeholder: str = "搜索…", extra: str = "") -> str:
    """卡片头里的搜索框（带放大镜图标）。"""
    return (
        '<div class="search"><svg class="ic ic-13"><use href="/static/icons.svg#i-search"></use></svg>'
        '<input id="%s" type="search" placeholder="%s" autocomplete="off"></div>%s'
        % (input_id, placeholder, extra)
    )


def seg(items, name: str = "", on: str = "", box_id: str = "") -> str:
    """分段筛选按钮组。items = [(value, label), …]，on 是默认选中项。

    给了 `box_id` 就用一层 div 包起来 —— `K.segs(id, run)` 要按 id 挂监听，
    而 `.segmented` 本身有 role/aria 属性，再通吃一个 id 会跟 aria-label 混在一起。
    """
    if not on and items:
        on = items[0][0]
    btns = "".join(
        '<button type="button" class="%s" data-seg="%s"%s>%s</button>'
        % ("on" if v == on else "", v, (' data-segname="%s"' % name) if name else "", label)
        for v, label in items)
    html = ('<div class="segmented" role="group"%s>%s</div>'
            % ((' aria-label="%s"' % name) if name else "", btns))
    return ('<div id="%s">%s</div>' % (box_id, html)) if box_id else html


# --------------------------------------------------------------------------
# 前端工具集
# --------------------------------------------------------------------------

JS_KIT = r"""
  /* ---------------- K: mc_console 页面公共件 ---------------- */
  var K = (function () {
    var K = {};
    K.esc = WM.esc;
    K.$ = function (id) { return document.getElementById(id); };

    /* 页面可能在请求返回前就被换掉（侧边栏点了别的页），回调里先探一下 */
    K.page = function () { return !!document.getElementById('mc-root'); };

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

    /* 失败就 toast 并返回 null，成功返回 data —— 省掉每处 if (!res.ok) 的样板 */
    K.must = function (p) {
      return p.then(function (res) {
        if (!res.ok) { WM.toast(res.message || '操作失败', 'danger'); return null; }
        if (res.message) WM.toast(res.message, 'ok');
        return res.data === undefined ? {} : res.data;
      });
    };

    /* 按钮防重复点击：K.run(btn, () => promise) */
    K.run = function (btn, fn) {
      if (btn && btn.disabled) return;
      var restore = btn ? WM.busy(btn) : function () {};
      Promise.resolve().then(fn).catch(function (err) {
        WM.toast((err && err.message) || '操作失败', 'danger');
      }).then(function () { restore(); });
    };

    /* ---------- 格式化 ---------- */
    K.num = function (v, dash) { return (v == null || v === '') ? (dash || '–') : String(v); };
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
    K.dur = function (secs) {
      if (secs == null || secs < 0) return '–';
      return WM.fmtDur(secs);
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

      function load(showLoading) {
        var b = box();
        if (!b) return Promise.resolve();
        if (showLoading) WM.loadingInto(b, cfg.loadingText || '加载中…');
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
          paint();
          if (cfg.onData) cfg.onData(d, S);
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
        },
        find: function (id, key) {
          key = key || 'id';
          for (var i = 0; i < S.rows.length; i++) {
            if (String(S.rows[i][key]) === String(id)) return S.rows[i];
          }
          return null;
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
        body: html,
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

    /* 危险操作确认 */
    K.confirm = function (opt) {
      return WM.confirm({
        title: opt.title, body: opt.body, danger: opt.danger !== false,
        okText: opt.okText || '删除'
      });
    };

    /* 设置行的开关：把后端值写进控件 */
    K.setSwitch = function (id, value) {
      var el = document.getElementById(id);
      if (el) el.checked = !!value;
    };
    K.setValue = function (id, value) {
      var el = document.getElementById(id);
      if (el) el.value = value == null ? '' : value;
    };
    /* 读一整片表单里的控件值：K.collect(['a','b'], ['c']) → {a:…, b:…, c:true} */
    K.collect = function (switches, values) {
      var out = {};
      (switches || []).forEach(function (id) {
        var el = document.getElementById(id);
        if (el) out[id] = !!el.checked;
      });
      (values || []).forEach(function (id) {
        var el = document.getElementById(id);
        if (!el) return;
        out[id] = el.type === 'number' ? (el.value === '' ? null : Number(el.value)) : el.value;
      });
      return out;
    };

    K.debounce = function (fn, ms) {
      var t = null;
      return function () {
        var args = arguments, self = this;
        clearTimeout(t);
        t = setTimeout(function () { fn.apply(self, args); }, ms == null ? 320 : ms);
      };
    };
    K.md5less = null;   // 占位：以前想给头像算 hash，最后用不上
    return K;
  })();
"""
