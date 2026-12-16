"""
群名片更改页
============

玩家进服时，把他在 QQ 群里的名片改成游戏名（EasyBot `dp/robot.json` 的改名部分）。

五个原有开关没有一个是自解释的，尤其「放行」那两个 —— EasyBot 的主程序不开源，
语义只能从字段名推断，所以页面上把每个开关的效果写成一句话放在开关旁边
（「放行」= 这些人不改名片）。

另外新增了面板自有的「群聊消息检测」开关与匹配模式（包含 / 严格等于），
独立于进服改名总开关：玩家每次在群里发消息都校验名片，不匹配就改成游戏 ID。
"""

from ..kit import JS_KIT, card, head

_JS = r'''
(function () {
  'use strict';
''' + JS_KIT + r'''
  var root = document.getElementById('mc-root');
  if (!root) return;

  var API = {
    get:  '/api/mc/admin/rename',
    save: '/api/mc/admin/rename/save'
  };

  /* 每个开关的 id、标签、说明。顺序就是展示顺序。 */
  var TOGGLES = [
    ['enableModifyGroupNickName', '进服时修改群名片',
     '总开关。关掉之后下面「进服时」的设定都不生效（不影响下方的群聊消息检测）'],
    ['forceModifyGroupNickName', '强制修改',
     '开启：无视玩家自己设的名片，直接用游戏名覆盖；关闭：只在对方没名片时改'],
    ['ignoreIfNameExists', '群里已有同名就跳过',
     '避免两个人抢同一个群名片。关闭后即使重名也照改'],
    ['renamePassOwner', '群主放行',
     '群主的名片不动'],
    ['renamePassAdmin', '管理员放行',
     '管理员的名片不动'],
    ['checkOnGroupMessage', '群聊消息检测',
     '玩家每次在群里发消息都检测：按下方匹配模式比对群昵称与游戏 ID（不区分大小写），不匹配就改成游戏 ID。独立于「进服时修改群名片」总开关']
  ];

  /* 群聊消息检测的匹配模式。顺序就是下拉框顺序。 */
  var MATCH_MODES = [
    ['contains', '包含游戏 ID（前后缀随意）'],
    ['strict', '严格等于游戏 ID（不能有多余前后缀）']
  ];

  function load() {
    K.get(API.get).then(function (res) {
      if (!res.ok) { WM.errorInto(document.getElementById('mc-rn-form'), res.message); return; }
      var d = res.data || {};
      var c = d.config || {};
      var mode = c.groupMessageMatchMode === 'strict' ? 'strict' : 'contains';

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
        '<div class="row between items-center" style="padding:8px 0">' +
          '<div style="min-width:0"><div class="text-sm">群聊消息匹配模式</div>' +
            '<p class="hint">不区分大小写。包含：群昵称包含游戏 ID 就不改；' +
            '严格：群昵称必须严格等于游戏 ID 才不改，否则改成游戏 ID</p></div>' +
          '<select class="select shrink-0" id="mc-rn-match-mode" style="width:180px;max-width:48%">' +
            MATCH_MODES.map(function (m) {
              return '<option value="' + m[0] + '"' +
                (m[0] === mode ? ' selected' : '') + '>' + K.esc(m[1]) + '</option>';
            }).join('') +
          '</select>' +
        '</div>';

      var cb = box.querySelector('[data-t="checkOnGroupMessage"]');
      var sel = box.querySelector('#mc-rn-match-mode');
      function syncMode() { if (sel) sel.disabled = !(cb && cb.checked); }
      if (cb) cb.addEventListener('change', syncMode);
      syncMode();
    });
  }

  document.getElementById('mc-rn-save').addEventListener('click', function () {
    var btn = this;
    var payload = {};
    TOGGLES.forEach(function (t) {
      var el = root.querySelector('[data-t="' + t[0] + '"]');
      if (el) payload[t[0]] = el.checked;
    });
    var modeEl = root.querySelector('#mc-rn-match-mode');
    if (modeEl) {
      payload.groupMessageMatchMode = modeEl.value === 'strict' ? 'strict' : 'contains';
    }

    K.run(btn, function () {
      return K.post(API.save, payload).then(function (res) {
        WM.toast(res.message, res.ok ? 'ok' : 'danger');
        if (res.ok) load();
      });
    });
  });

  load();
})();
'''


def get_html() -> str:
    body = head(
        "群名片更改", "",
        actions='<button class="btn btn--sm btn--primary" id="mc-rn-save" type="button">'
                '<svg class="ic ic-13"><use href="/static/icons.svg#i-save"></use></svg>保存</button>'
    )
    body += card(
        "规则", "",
        icon="font",
        body='<div id="mc-rn-form">加载中…</div>',
    )
    return '<div id="mc-root">%s</div>\n<script>%s</script>' % (body, _JS)
