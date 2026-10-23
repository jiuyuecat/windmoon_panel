"""
群名片更改页
============

玩家进服时，把他在 QQ 群里的名片改成游戏名（EasyBot `dp/robot.json` 的改名部分）。

六个开关没有一个是自解释的，尤其「放行」那三个 —— EasyBot 的主程序不开源，
语义只能从字段名推断，所以页面上把每个开关的效果写成一句话放在旁边，
另加一个**判定预览**：给个游戏名，把「会不会改名、卡在哪个开关上」逐步列出来。

放行的含义是「这些人不改名片」。
"""

from ..kit import JS_KIT, card, head

_JS = r'''
(function () {
  'use strict';
''' + JS_KIT + r'''
  var root = document.getElementById('mc-root');
  if (!root) return;

  var API = {
    get:     '/api/mc/admin/rename',
    save:    '/api/mc/admin/rename/save',
    preview: '/api/mc/admin/rename/preview'
  };

  /* 每个开关的 id、标签、说明。顺序就是展示顺序。 */
  var TOGGLES = [
    ['enableModifyGroupNickName', '进服时修改群名片',
     '总开关。关掉之后下面所有设定都不生效'],
    ['forceModifyGroupNickName', '强制修改',
     '开启：无视玩家自己设的名片，直接用游戏名覆盖；关闭：只在对方没名片时改'],
    ['ignoreIfNameExists', '群里已有同名就跳过',
     '避免两个人抢同一个群名片。关闭后即使重名也照改'],
    ['renamePassOwner', '群主放行',
     '群主的名片不动'],
    ['renamePassAdmin', '管理员放行',
     '管理员的名片不动']
  ];

  function load() {
    K.get(API.get).then(function (res) {
      if (!res.ok) { WM.errorInto(document.getElementById('mc-rn-form'), res.message); return; }
      var d = res.data || {};
      var c = d.config || {};
      var roles = d.roles || [];

      var box = document.getElementById('mc-rn-form');
      box.innerHTML =
        TOGGLES.map(function (t) {
          return '<div class="row between items-center" style="padding:8px 0">' +
            '<div style="min-width:0"><div class="text-sm">' + K.esc(t[1]) + '</div>' +
              '<p class="hint">' + K.esc(t[2]) + '</p></div>' +
            '<span class="switch shrink-0"><input type="checkbox" data-t="' + t[0] + '"' +
              (c[t[0]] ? ' checked' : '') + '><i></i></span>' +
          '</div>';
        }).join('') +
        '<div style="padding:8px 0">' +
          '<label class="text-sm">自定义角色放行</label>' +
          '<select class="input mt-1" data-t="renamePassCustomRoleId">' +
            '<option value="">（不用角色放行）</option>' +
            (roles.length
              ? roles.map(function (r) {
                  return '<option value="' + K.esc(r.id) + '"' +
                    (String(c.renamePassCustomRoleId || '') === String(r.id) ? ' selected' : '') + '>' +
                    K.esc(r.name) + '（' + r.count + ' 人）</option>';
                }).join('')
              : '<option value="" disabled>还没有自定义角色，去「自定义命令」页里建</option>') +
          '</select>' +
          '<p class="hint mt-1">选中的角色里的人不改名片</p>' +
        '</div>' +
        (d.hint
          ? '<p class="hint" style="margin-top:12px;padding:10px;background:var(--surface-2);border-radius:8px">' +
            K.esc(d.hint) + '</p>'
          : '');
    });
  }

  document.getElementById('mc-rn-save').addEventListener('click', function () {
    var btn = this;
    var payload = {};
    TOGGLES.forEach(function (t) {
      var el = root.querySelector('[data-t="' + t[0] + '"]');
      if (el) payload[t[0]] = el.checked;
    });
    var roleSel = root.querySelector('[data-t="renamePassCustomRoleId"]');
    payload.renamePassCustomRoleId = roleSel ? roleSel.value : '';

    K.run(btn, function () {
      return K.post(API.save, payload).then(function (res) {
        WM.toast(res.message, res.ok ? 'ok' : 'danger');
        if (res.ok) { load(); preview(); }
      });
    });
  });

  /* ---------------- 判定预览 ---------------- */

  function preview() {
    var name = (document.getElementById('mc-rn-player').value || '').trim();
    var box = document.getElementById('mc-rn-preview');
    WM.loadingInto(box, '计算中…');
    K.get(API.preview, { player: name }).then(function (res) {
      if (!res.ok) { WM.errorInto(box, res.message); return; }
      var d = res.data || {};
      var steps = d.steps || [];
      box.innerHTML =
        '<div class="row gap-2 items-center" style="margin-bottom:10px">' +
          '<span class="text-sm">「' + K.esc(d.player) + '」进服时：</span>' +
          (d.card
            ? '<span class="badge badge--ok">群名片会改成 ' + K.esc(d.card) + '</span>'
            : '<span class="badge">不改名片</span>') +
        '</div>' +
        steps.map(function (s) {
          var mark = s.ok === null || s.ok === undefined
            ? '<svg class="ic ic-13 muted"><use href="/static/icons.svg#i-circle-o-notch"></use></svg>'
            : (s.ok
                ? '<svg class="ic ic-13" style="color:var(--ok,#22c55e)"><use href="/static/icons.svg#i-check"></use></svg>'
                : '<svg class="ic ic-13" style="color:var(--danger,#ef4444)"><use href="/static/icons.svg#i-times"></use></svg>');
          return '<div class="row gap-2 items-start" style="padding:4px 0">' + mark +
            '<div><div class="text-sm">' + K.esc(s.label) + '</div>' +
              '<div class="hint">' + K.esc(s.detail) + '</div></div></div>';
        }).join('');
    });
  }

  document.getElementById('mc-rn-check').addEventListener('click', preview);
  document.getElementById('mc-rn-player').addEventListener('keydown', function (e) {
    if (e.key === 'Enter') preview();
  });

  load();
  preview();
})();
'''


def get_html() -> str:
    body = head(
        "群名片更改", "玩家进服时把他的群名片改成游戏名",
        actions='<button class="btn btn--sm btn--primary" id="mc-rn-save" type="button">'
                '<svg class="ic ic-13"><use href="/static/icons.svg#i-save"></use></svg>保存</button>'
    )
    body += card(
        "规则", "每一项旁边的说明就是它的实际效果",
        icon="font",
        body='<div id="mc-rn-form">加载中…</div>',
    )
    body += '<div style="margin-top:16px">' + card(
        "判定预览", "拿一个游戏名走一遍规则，看会怎么处理",
        icon="flask",
        actions='<div class="row gap-2">'
                '<input class="input" id="mc-rn-player" placeholder="游戏名" style="width:180px">'
                '<button class="btn btn--sm btn--primary" id="mc-rn-check" type="button">试一下</button></div>',
        body='<div id="mc-rn-preview" class="card-body"></div>',
    ) + '</div>'
    return '<div id="mc-root">%s</div>\n<script>%s</script>' % (body, _JS)
