"""
绑定设置页
==========

EasyBot 的绑定验证码流程，配置面拆成两块：

  1. **全局规则**：绑定模式、验证码长度/字符集/有效期、一个 QQ 最多绑几个玩家、
     哪些服务器必须绑定才能进、是否允许自助解绑。
  2. **提示消息**：七条消息模板。这些是**直接发给玩家的**，包括带 §/& 颜色代码的
     游戏内提示，所以用大文本框编辑、原样保存，不做任何转义或格式化。

占位符是从 EasyBot 真实数据里抄的（#user #why #name #code #time <#social_account>），
每个输入框旁边都写着这一条支持哪些，省得猜。
"""

from ..kit import JS_KIT, card, head

_JS = r'''
(function () {
  'use strict';
''' + JS_KIT + r'''
  var root = document.getElementById('mc-root');
  if (!root) return;

  var API = {
    get:   '/api/mc/admin/bind',
    save:  '/api/mc/admin/bind/save',
    reset: '/api/mc/admin/bind/reset',
    queryGet:  '/api/mc/admin/bind/query',
    querySave: '/api/mc/admin/bind/query/save'
  };

  var S = { data: null, scope: 'global', target: '' };

  /* ---------------- 全局表单 ---------------- */

  function paintBasic(basic, modes) {
    var box = document.getElementById('mc-bind-basic');
    var modeOpts = Object.keys(modes.bind).map(function (k) {
      return { value: k, label: modes.bind[k] };
    });
    var codeOpts = Object.keys(modes.code).map(function (k) {
      return { value: k, label: modes.code[k] };
    });
    box.innerHTML =
      '<div class="grid cols-2" style="gap:16px 24px">' +
        '<div><label class="text-sm">绑定模式</label>' +
          '<select class="input mt-1" id="mc-bind-mode">' +
            modeOpts.map(function (o) {
              return '<option value="' + o.value + '"' +
                (String(o.value) === String(basic.mode) ? ' selected' : '') + '>' + o.label + '</option>';
            }).join('') +
          '</select>' +
          '<p class="hint mt-1">验证码模式：进服被拦下，踢出提示里带着码，玩家在群里发「绑定 &lt;码&gt;」；' +
            '游戏名模式：进服被拦下，提示玩家在群里发「绑定 &lt;游戏名&gt;」。</p></div>' +
        '<div><label class="text-sm">验证码长度</label>' +
          '<input class="input mt-1" id="mc-bind-len" type="number" min="3" max="8" value="' +
            (basic.code_length || 4) + '">' +
          '<p class="hint mt-1">3-8 位</p></div>' +
        '<div><label class="text-sm">验证码字符</label>' +
          '<select class="input mt-1" id="mc-bind-codemode">' +
            codeOpts.map(function (o) {
              return '<option value="' + o.value + '"' +
                (String(o.value) === String(basic.code_mode) ? ' selected' : '') + '>' + o.label + '</option>';
            }).join('') +
          '</select></div>' +
        '<div><label class="text-sm">验证码有效期（分钟）</label>' +
          '<input class="input mt-1" id="mc-bind-life" type="number" min="1" max="120" value="' +
            (basic.code_life_time || 5) + '"></div>' +
        '<div><label class="text-sm">一个 QQ 最多绑定几个玩家</label>' +
          '<input class="input mt-1" id="mc-bind-max" type="number" min="0" max="100" value="' +
            (basic.max_bind_count || 0) + '">' +
          '<p class="hint mt-1">0 = 不限制。超限时面板会拒绝绑定并说明原因。</p></div>' +
        '<div><label class="text-sm">绑定指令前缀</label>' +
          '<input class="input mt-1" id="mc-bind-prefix" value="' + K.esc(basic.general_prefix || '') + '" ' +
            'placeholder="留空则用「绑定」"></div>' +
        '<div style="grid-column:1/-1"><label class="text-sm">必须绑定才能进的服务器</label>' +
          '<div class="row gap-3 wrap mt-1" id="mc-bind-req">' +
            (S.data.servers.length
              ? S.data.servers.map(function (s) {
                  var on = (basic.bind_required_servers || []).indexOf(s.id) >= 0;
                  return '<label class="row gap-2 items-center text-sm" style="cursor:pointer">' +
                    '<span class="switch switch--sm"><input type="checkbox" data-req="' + K.esc(s.id) + '"' +
                      (on ? ' checked' : '') + '><i></i></span>' +
                    '<span>' + K.esc(s.name) + '</span></label>';
                }).join('')
              : '<span class="hint">面板里还没有服务器</span>') +
          '</div>' +
          '<p class="hint mt-1">勾上的服务器里，没绑定的玩家进服会被拦下并收到验证码。</p></div>' +
        '<div style="grid-column:1/-1"><div class="row between items-center">' +
          '<div><div class="text-sm">允许玩家自助解绑</div>' +
            '<p class="hint">关闭后只能由管理员在面板上解绑</p></div>' +
          '<span class="switch shrink-0"><input type="checkbox" id="mc-bind-allowunbind"' +
            (basic.allow_unbind ? ' checked' : '') + '><i></i></span>' +
        '</div></div>' +
      '</div>';
  }

  function paintMessages(msgs) {
    var box = document.getElementById('mc-bind-msgs');
    box.innerHTML = S.data.fields.map(function (f) {
      return '<div style="margin-bottom:14px">' +
        '<div class="row gap-2 items-center">' +
          '<label class="text-sm" for="mc-msg-' + f.key + '">' + K.esc(f.label) + '</label>' +
          (f.placeholders
            ? '<span class="hint">占位符 <code class="mono">' + K.esc(f.placeholders) + '</code></span>'
            : '') +
        '</div>' +
        '<textarea class="input mt-1" id="mc-msg-' + f.key + '" rows="' +
          (String(msgs[f.key] || '').length > 60 ? 6 : 3) + '">' +
          K.esc(msgs[f.key] || '') + '</textarea>' +
      '</div>';
    }).join('');
  }

  function load() {
    K.get(API.get).then(function (res) {
      if (!res.ok) { WM.errorInto(document.getElementById('mc-bind-basic'), res.message); return; }
      S.data = res.data || {};
      paintBasic(S.data.basic || {}, S.data.modes || {});
      paintMessages(S.data.messages || {});
      var c = document.getElementById('mc-bind-codecount');
      if (c) c.textContent = (S.data.code_stats || 0) + ' 个验证码还没过期';
    });
  }

  /* ---------------- 保存 ---------------- */

  function collectBasic() {
    var req = Array.prototype.map.call(
      root.querySelectorAll('[data-req]:checked'), function (el) { return el.dataset.req; });
    return {
      mode: Number(document.getElementById('mc-bind-mode').value),
      code_length: Number(document.getElementById('mc-bind-len').value),
      code_mode: Number(document.getElementById('mc-bind-codemode').value),
      code_life_time: Number(document.getElementById('mc-bind-life').value),
      max_bind_count: Number(document.getElementById('mc-bind-max').value),
      general_prefix: document.getElementById('mc-bind-prefix').value,
      allow_unbind: document.getElementById('mc-bind-allowunbind').checked,
      bind_required_servers: req
    };
  }

  function collectMessages() {
    var out = {};
    (S.data.fields || []).forEach(function (f) {
      var el = document.getElementById('mc-msg-' + f.key);
      if (el) out[f.key] = el.value;
    });
    return out;
  }

  document.getElementById('mc-bind-save-basic').addEventListener('click', function () {
    var btn = this;
    K.run(btn, function () {
      return K.post(API.save, { scope: 'global', basic: collectBasic() })
        .then(function (res) {
          WM.toast(res.message, res.ok ? 'ok' : 'danger');
          if (res.ok) load();
        });
    });
  });

  document.getElementById('mc-bind-save-msgs').addEventListener('click', function () {
    var btn = this;
    K.run(btn, function () {
      return K.post(API.save, { scope: 'global', messages: collectMessages() })
        .then(function (res) {
          WM.toast(res.message, res.ok ? 'ok' : 'danger');
          if (res.ok) load();
        });
    });
  });

  document.getElementById('mc-bind-reset').addEventListener('click', function () {
    K.confirm({
      title: '恢复绑定设置为默认',
      body: '会把上面两组设置恢复成出厂值（验证码模式、4 位数字字母、5 分钟有效…）。' +
            '玩家数据、绑定关系都不受影响。',
      okText: '恢复默认'
    }).then(function (yes) {
      if (!yes) return;
      K.post(API.reset).then(function (res) {
        WM.toast(res.message, res.ok ? 'ok' : 'danger');
        if (res.ok) load();
      });
    });
  });

  /* ---------------- 绑定查询 ---------------- */

  function qrow(id, title, desc, on) {
    return '<div><div class="row between items-center">' +
      '<div style="min-width:0"><div class="text-sm">' + K.esc(title) + '</div>' +
      '<p class="hint">' + K.esc(desc) + '</p></div>' +
      '<span class="switch shrink-0"><input type="checkbox" id="' + id + '"' +
        (on ? ' checked' : '') + '><i></i></span>' +
    '</div></div>';
  }

  function loadQuery() {
    K.get(API.queryGet).then(function (res) {
      var box = document.getElementById('mc-bq-form');
      if (!box) return;
      if (!res.ok) { WM.errorInto(box, res.message); return; }
      var c = (res.data || {}).config || {};
      box.innerHTML =
        '<div class="grid cols-2" style="gap:16px 24px">' +
          qrow('mc-bq-enable', '启用绑定查询',
               '关掉之后机器人不再响应群里的查询消息', c.enable !== false) +
          qrow('mc-bq-self', '允许玩家查自己',
               '关闭则只有白名单里的人能查', c.enable_self !== false) +
          '<div><label class="text-sm">触发前缀</label>' +
            '<input class="input mt-1" id="mc-bq-prefix" value="' + K.esc(c.prefix || '') + '" ' +
              'placeholder="绑定"><p class="hint mt-1">消息以它开头才当查询，避免误触发</p></div>' +
          '<div><label class="text-sm">查自己用的词</label>' +
            '<input class="input mt-1" id="mc-bq-qself" value="' + K.esc(c.q_self || '') + '" ' +
              'placeholder="我的绑定"></div>' +
          '<div><label class="text-sm">查别人用的词</label>' +
            '<input class="input mt-1" id="mc-bq-qother" value="' + K.esc(c.q_other || '') + '" ' +
              'placeholder="查询"><p class="hint mt-1">后面跟游戏名或 QQ 号</p></div>' +
          '<div style="grid-column:1/-1"><label class="text-sm">白名单</label>' +
            '<input class="input mt-1" id="mc-bq-allow" value="' +
              K.esc((c.allow_users || []).join(', ')) + '" ' +
              'placeholder="QQ 号，逗号分隔；留空 = 不限制">' +
            '<p class="hint mt-1">填了之后，只有这些人能用「查别人」</p></div>' +
        '</div>';
    });
  }

  document.getElementById('mc-bq-save').addEventListener('click', function () {
    var btn = this;
    K.run(btn, function () {
      var allow = document.getElementById('mc-bq-allow').value || '';
      return K.post(API.querySave, {
        enable: document.getElementById('mc-bq-enable').checked,
        enable_self: document.getElementById('mc-bq-self').checked,
        prefix: document.getElementById('mc-bq-prefix').value,
        q_self: document.getElementById('mc-bq-qself').value,
        q_other: document.getElementById('mc-bq-qother').value,
        allow_users: allow
      }).then(function (res) {
        WM.toast(res.message, res.ok ? 'ok' : 'danger');
        if (res.ok) loadQuery();
      });
    });
  });

  load();
  loadQuery();
})();
'''


def get_html() -> str:
    body = head(
        "绑定设置", "验证码规则、绑定上限、提示消息与群内查询配置",
        actions='<span class="hint" id="mc-bind-codecount"></span>'
                '<button class="btn btn--sm btn--danger-ghost" id="mc-bind-reset" type="button">'
                '<svg class="ic ic-13"><use href="/static/icons.svg#i-undo"></use></svg>恢复默认</button>'
    )
    body += card(
        "验证规则", "这些规则决定玩家怎么绑、能绑几个、多久失效",
        icon="key",
        actions='<button class="btn btn--sm btn--primary" id="mc-bind-save-basic" type="button">'
                '<svg class="ic ic-13"><use href="/static/icons.svg#i-save"></use></svg>保存</button>',
        body='<div id="mc-bind-basic">加载中…</div>',
    )
    body += '<div style="margin-top:16px">' + card(
        "提示消息", "发给玩家的原文，可以直接写颜色代码（§ 或 &）",
        icon="quote-left",
        actions='<button class="btn btn--sm btn--primary" id="mc-bind-save-msgs" type="button">'
                '<svg class="ic ic-13"><use href="/static/icons.svg#i-save"></use></svg>保存</button>',
        body='<div id="mc-bind-msgs">加载中…</div>',
    ) + '</div>'
    body += '<div style="margin-top:16px">' + card(
        "绑定查询", "玩家在群里查自己绑了哪些账号，以及触发词与白名单",
        icon="search",
        actions='<button class="btn btn--sm btn--primary" id="mc-bq-save" type="button">'
                '<svg class="ic ic-13"><use href="/static/icons.svg#i-save"></use></svg>保存</button>',
        body='<div id="mc-bq-form">加载中…</div>',
    ) + '</div>'
    return '<div id="mc-root">%s</div>\n<script>%s</script>' % (body, _JS)
