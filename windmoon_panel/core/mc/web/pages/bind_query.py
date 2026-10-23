"""
绑定查询页
==========

「绑定查询」= 玩家在群里发一句话，机器人回他绑了哪些账号（EasyBot 的
bind_query_config.json）。配置面很小：开关、触发词、白名单。

页面上带一个**试查**面板 —— 输入 QQ 号或游戏名，直接走同一份数据查一遍。
真的在群里试要切到 QQ，这里能立刻确认「数据对不对、绑没绑上」。
"""

from ..kit import JS_KIT, card, head

_JS = r'''
(function () {
  'use strict';
''' + JS_KIT + r'''
  var root = document.getElementById('mc-root');
  if (!root) return;

  var API = {
    get:  '/api/mc/admin/bind/query',
    save: '/api/mc/admin/bind/query/save',
    run:  '/api/mc/admin/bind/query/do'
  };

  function load() {
    K.get(API.get).then(function (res) {
      if (!res.ok) { WM.errorInto(document.getElementById('mc-bq-form'), res.message); return; }
      var c = (res.data || {}).config || {};
      var box = document.getElementById('mc-bq-form');
      box.innerHTML =
        '<div class="grid cols-2" style="gap:16px 24px">' +
          row('mc-bq-enable', '启用绑定查询',
              '关掉之后机器人不再响应群里的查询消息', c.enable !== false) +
          row('mc-bq-self', '允许玩家查自己',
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

  function row(id, title, desc, on) {
    return '<div><div class="row between items-center">' +
      '<div style="min-width:0"><div class="text-sm">' + K.esc(title) + '</div>' +
      '<p class="hint">' + K.esc(desc) + '</p></div>' +
      '<span class="switch shrink-0"><input type="checkbox" id="' + id + '"' +
        (on ? ' checked' : '') + '><i></i></span>' +
    '</div></div>';
  }

  document.getElementById('mc-bq-save').addEventListener('click', function () {
    var btn = this;
    K.run(btn, function () {
      var allow = document.getElementById('mc-bq-allow').value || '';
      return K.post(API.save, {
        enable: document.getElementById('mc-bq-enable').checked,
        enable_self: document.getElementById('mc-bq-self').checked,
        prefix: document.getElementById('mc-bq-prefix').value,
        q_self: document.getElementById('mc-bq-qself').value,
        q_other: document.getElementById('mc-bq-qother').value,
        allow_users: allow
      }).then(function (res) {
        WM.toast(res.message, res.ok ? 'ok' : 'danger');
        if (res.ok) load();
      });
    });
  });

  /* ---------------- 试查 ---------------- */

  function tryQuery() {
    var input = document.getElementById('mc-bq-kw');
    var kw = (input.value || '').trim();
    if (!kw) { WM.toast('请输入 QQ 号或游戏名', 'danger'); input.focus(); return; }
    var box = document.getElementById('mc-bq-result');
    WM.loadingInto(box, '查询中…');
    K.post(API.run, { keyword: kw }).then(function (res) {
      if (!res.ok) { WM.errorInto(box, res.message); return; }
      var d = res.data || {};
      var players = d.players || [];
      var accounts = d.accounts || [];

      if (!d.hit) {
        WM.emptyInto(box, '没有查到绑定记录',
          '「' + K.esc(kw) + '」既不是面板里的 QQ 号，也不是任何一个玩家的游戏名。', 'search');
        return;
      }

      var head = accounts.map(function (a) {
        return '<div class="row gap-2 items-center" style="margin-bottom:8px">' +
          K.avatar(a.name || a.uuid, a.avatar_url, 32) +
          '<div><b class="text-sm">' + K.esc(a.name || '(未取到昵称)') + '</b>' +
          '<div class="hint">QQ ' + K.esc(a.uuid) + '</div></div></div>';
      }).join('');

      var rows = players.map(function (p) {
        return '<div class="list-item" style="padding:6px 0">' +
          '<div class="grow" style="min-width:0">' +
            '<div class="text-sm"><b>' + K.esc(p.name) + '</b>' +
              (p.uuid ? ' <code class="mono text-xs muted">' + K.esc(p.uuid) + '</code>' : '') +
            '</div>' +
            '<div class="hint">' +
              ((p.servers || []).length
                ? '归属：' + (p.servers || []).map(function (s) { return K.esc(s.name); }).join('、')
                : '没有归属服务器') +
            '</div>' +
          '</div></div>';
      }).join('');

      box.innerHTML = head +
        '<h4 class="text-sm" style="margin:10px 0 4px">匹配到的玩家（' + players.length + '）</h4>' +
        '<div class="card" style="box-shadow:none"><div class="card-body tight">' + rows + '</div></div>';
    });
  }

  document.getElementById('mc-bq-try').addEventListener('click', tryQuery);
  document.getElementById('mc-bq-kw').addEventListener('keydown', function (e) {
    if (e.key === 'Enter') tryQuery();
  });

  load();
})();
'''


def get_html() -> str:
    body = head(
        "绑定查询", "玩家在群里查自己绑了哪些账号",
        actions='<button class="btn btn--sm btn--primary" id="mc-bq-save" type="button">'
                '<svg class="ic ic-13"><use href="/static/icons.svg#i-save"></use></svg>保存</button>'
    )
    body += card(
        "查询规则", "触发词、权限与白名单",
        icon="search",
        body='<div id="mc-bq-form">加载中…</div>',
    )
    body += '<div style="margin-top:16px">' + card(
        "试查", "用面板里的数据实际查一遍，确认绑定关系对不对",
        icon="flask",
        actions='<div class="row gap-2">'
                '<input class="input" id="mc-bq-kw" placeholder="QQ 号或游戏名" style="width:200px">'
                '<button class="btn btn--sm btn--primary" id="mc-bq-try" type="button">查询</button></div>',
        body='<div id="mc-bq-result" class="card-body tight"></div>',
    ) + '</div>'
    return '<div id="mc-root">%s</div>\n<script>%s</script>' % (body, _JS)
