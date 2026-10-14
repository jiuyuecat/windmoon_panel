"""
绑定设置页
==========

EasyBot 的绑定验证码流程，配置面拆成三块：

  1. **全局规则**：绑定模式、验证码长度/字符集/有效期、一个 QQ 最多绑几个玩家、
     哪些服务器必须绑定才能进、是否允许自助解绑。
  2. **提示消息**：七条消息模板。这些是**直接发给玩家的**，包括带 §/& 颜色代码的
     游戏内提示，所以用大文本框编辑、原样保存，不做任何转义或格式化。
  3. **按服务器 / 按群的覆盖**：消息模板可以针对某台服务器或某个群单独覆盖
     （EasyBot 的 server_messages / group_messages）。只列覆盖过的目标，
     不覆盖就沿用全局 —— 覆盖表里留一条空记录会让游戏里显示空白，所以清空 = 删掉。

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
    code:  '/api/mc/admin/bind/code',
    players: '/api/mc/admin/players'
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
      paintOverrides();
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

  /* ---------------- 覆盖 ---------------- */

  function paintOverrides() {
    var box = document.getElementById('mc-bind-overrides');
    var srv = S.data.server_messages || {};
    var grp = S.data.group_messages || {};
    var srvNames = {}; (S.data.servers || []).forEach(function (s) { srvNames[s.id] = s.name; });
    var grpNames = {}; (S.data.groups || []).forEach(function (g) { grpNames[g.group_id] = g.name; });

    function list(table, names, kind) {
      var keys = Object.keys(table);
      if (!keys.length) {
        return '<p class="hint">没有' + (kind === 'server' ? '服务器' : '群') + '级别的覆盖</p>';
      }
      return keys.map(function (k) {
        var n = Object.keys(table[k] || {}).length;
        return '<div class="list-item" style="padding:6px 0">' +
          '<div class="grow" style="min-width:0">' +
            '<div class="text-sm">' + K.esc(names[k] || k) + '</div>' +
            '<div class="hint"><code class="mono">' + K.esc(k) + '</code> · 覆盖了 ' + n + ' 条消息</div>' +
          '</div>' +
          '<button class="btn btn--sm" data-ov="edit" data-kind="' + kind + '" data-target="' + K.esc(k) + '" ' +
            'type="button">编辑</button>' +
          '<button class="btn btn--sm btn--danger-ghost" data-ov="clear" data-kind="' + kind + '" ' +
            'data-target="' + K.esc(k) + '" type="button">清除</button>' +
        '</div>';
      }).join('');
    }

    box.innerHTML =
      '<div class="grid cols-2" style="gap:24px">' +
        '<div><h4 class="text-sm" style="margin:0 0 8px">按服务器覆盖</h4>' +
          list(srv, srvNames, 'server') + '</div>' +
        '<div><h4 class="text-sm" style="margin:0 0 8px">按群覆盖</h4>' +
          list(grp, grpNames, 'group') + '</div>' +
      '</div>';
  }

  function editOverride(kind, target) {
    var table = (kind === 'server' ? S.data.server_messages : S.data.group_messages) || {};
    var current = table[target] || {};
    var fields = (S.data.fields || []).map(function (f) {
      return { k: f.key, label: f.label + (f.placeholders ? '（' + f.placeholders + '）' : ''),
               type: 'textarea', rows: 3, value: current[f.key] || '',
               hint: '留空 = 用全局默认' };
    });
    K.formModal({
      title: (kind === 'server' ? '服务器' : '群') + '覆盖 · ' + target,
      icon: 'sliders', okText: '保存覆盖',
      intro: '只填需要改的那几条，留空的条目会跟着全局走。',
      fields: fields,
      onSubmit: function (v) {
        return K.post(API.save, { scope: kind, target: target, messages: v }).then(function (res) {
          WM.toast(res.message, res.ok ? 'ok' : 'danger');
          if (res.ok) load();
          return res.ok;
        });
      }
    });
  }

  root.addEventListener('click', function (e) {
    var btn = e.target.closest('[data-ov]');
    if (!btn) return;
    var kind = btn.dataset.kind, target = btn.dataset.target;
    if (btn.dataset.ov === 'edit') { editOverride(kind, target); return; }
    if (btn.dataset.ov === 'clear') {
      K.confirm({
        title: '清除覆盖',
        body: '「' + K.esc(target) + '」上覆盖的消息会被删掉，改用全局模板。',
        okText: '清除'
      }).then(function (yes) {
        if (!yes) return;
        K.post(API.save, { scope: kind, target: target, messages: {} }).then(function (res) {
          WM.toast(res.message, res.ok ? 'ok' : 'danger');
          if (res.ok) load();
        });
      });
    }
  });

  /* ---------------- 手动发码 ---------------- */

  // 玩家搜索：输入即查（防抖），选中后记住 id/名字，发码时按 id 走 ——
  // 同名玩家在真实数据里是存在的，按名字发码会发错人。
  var pick = { id: 0, name: '' };
  var timer = null;
  var input = document.getElementById('mc-issue-name');
  var listBox = document.getElementById('mc-issue-list');

  function paintResults(rows) {
    if (!rows.length) { listBox.innerHTML = '<p class="hint">没有匹配的玩家</p>'; return; }
    listBox.innerHTML = rows.map(function (p) {
      var bound = p.social_account_id ? '已绑定' : '未绑定';
      return '<div class="list-item" style="padding:6px 0;cursor:pointer" data-pid="' + p.id + '" ' +
        'data-pname="' + K.esc(p.name) + '">' +
        '<div class="grow" style="min-width:0"><div class="text-sm">' + K.esc(p.name) + '</div>' +
        '<div class="hint"><code class="mono">' + K.esc(p.uuid || '无 UUID') + '</code> · ' + bound + '</div></div>' +
        '<span class="btn btn--sm">选它</span></div>';
    }).join('');
  }

  input.addEventListener('input', function () {
    var q = input.value.trim();
    pick = { id: 0, name: '' };
    clearTimeout(timer);
    if (!q) { listBox.innerHTML = '<p class="hint">输入游戏名开始搜索</p>'; return; }
    timer = setTimeout(function () {
      K.get(API.players, { q: q, limit: 8 }).then(function (res) {
        if (!res.ok) { listBox.innerHTML = '<p class="hint">' + K.esc(res.message) + '</p>'; return; }
        paintResults((res.data && res.data.items) || []);
      });
    }, 250);
  });

  listBox.addEventListener('click', function (e) {
    var item = e.target.closest('[data-pid]');
    if (!item) return;
    pick = { id: Number(item.dataset.pid), name: item.dataset.pname };
    input.value = pick.name;
    listBox.innerHTML = '<p class="hint">已选中「' + K.esc(pick.name) + '」，点「生成验证码」</p>';
  });

  document.getElementById('mc-issue-go').addEventListener('click', function () {
    if (!pick.id) { WM.toast('先在上面的搜索框里选中一个玩家', 'danger'); return; }
    var qq = document.getElementById('mc-issue-qq').value.trim();
    var btn = this;
    K.run(btn, function () {
      return K.post(API.code, { player_id: pick.id, social: qq }).then(function (res) {
        var out = document.getElementById('mc-issue-out');
        if (!res.ok) { WM.toast(res.message, 'danger'); out.innerHTML = ''; return; }
        var d = res.data || {};
        out.innerHTML =
          '<div class="list-item" style="padding:8px 0">' +
            '<div class="grow"><div class="mono" style="font-size:20px;letter-spacing:2px">' +
              K.esc(d.code) + '</div>' +
            '<div class="hint">' + K.esc(d.message || '') + '</div></div></div>';
        WM.toast('已生成验证码 ' + d.code, 'ok');
        load();
      });
    });
  });

  load();
})();
'''


def get_html() -> str:
    body = head(
        "绑定设置", "验证码规则、绑定上限，以及发给玩家的每一条提示",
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
        "按服务器 / 按群覆盖", "只改个别地方的提示，不动全局",
        icon="sliders",
        body='<div id="mc-bind-overrides">加载中…</div>',
    ) + '</div>'
    body += '<div style="margin-top:16px">' + card(
        "手动发验证码", "玩家名字打不对、或管理员当面帮忙时用这个。生成的码带 QQ 号，"
                       "玩家可以在游戏内输入 /wm bind &lt;码&gt; 完成绑定",
        icon="key",
        body='<div class="grid cols-2" style="gap:16px 24px">'
             '<div><label class="text-sm">游戏名</label>'
             '<input class="input mt-1" id="mc-issue-name" placeholder="输入游戏名搜索">'
             '<div id="mc-issue-list" class="mt-1"><p class="hint">输入游戏名开始搜索</p></div></div>'
             '<div><label class="text-sm">QQ 号（选填）</label>'
             '<input class="input mt-1" id="mc-issue-qq" placeholder="留空则这张码只能在群里用">'
             '<p class="hint mt-1">填了 QQ 号，码就绑定了那个 QQ，玩家在游戏内输码即可完成；'
             '不填则这张码要在群里发「绑定 码」，由群消息认人。</p>'
             '<button class="btn btn--sm btn--primary mt-2" id="mc-issue-go" type="button">'
             '<svg class="ic ic-13"><use href="/static/icons.svg#i-key"></use></svg>生成验证码</button>'
             '<div id="mc-issue-out" class="mt-2"></div></div></div>',
    ) + '</div>'
    return '<div id="mc-root">%s</div>\n<script>%s</script>' % (body, _JS)
