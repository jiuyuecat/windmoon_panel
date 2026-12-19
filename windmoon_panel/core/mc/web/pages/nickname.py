"""
群名片更改页
============

玩家进服时，把他在 QQ 群里的名片改成游戏名（EasyBot `dp/robot.json` 的改名部分）。

五个原有开关没有一个是自解释的，尤其「放行」那两个 —— EasyBot 的主程序不开源，
语义只能从字段名推断，所以页面上把每个开关的效果写成一句话放在开关旁边
（「放行」= 这些人不改名片）。

另外新增了面板自有的「群聊消息检测」，独立于进服改名总开关：玩家每次在群里
发消息都校验名片，不匹配就改成游戏 ID。界面上把开关与匹配模式合并成一个
三档下拉（不更改 / 包含游戏 ID / 严格等于游戏 ID），保存时拆回后端原有的
checkOnGroupMessage 与 groupMessageMatchMode 两个字段，老配置自然兼容。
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
     '管理员的名片不动']
  ];

  /* 群聊消息检测：开关 + 匹配模式合并成一个三档下拉，省得先开开关再选模式。
     存回后端时拆成 checkOnGroupMessage（是否检测）+ groupMessageMatchMode（怎么比），
     后端字段不变，老配置（关+某模式 / 开+某模式）照常兼容。
     顺序就是下拉框顺序。 */
  var CHECK_MODES = [
    ['off', '不更改（关闭群聊消息检测）'],
    ['contains', '包含游戏 ID（前后缀随意）'],
    ['strict', '严格等于游戏 ID（不能有多余前后缀）']
  ];

  function load() {
    K.get(API.get).then(function (res) {
      if (!res.ok) { WM.errorInto(document.getElementById('mc-rn-form'), res.message); return; }
      var d = res.data || {};
      var c = d.config || {};
      /* 老配置：关 + 某模式 → off；开 + 某模式 → 对应模式。 */
      var checkMode = c.checkOnGroupMessage
        ? (c.groupMessageMatchMode === 'strict' ? 'strict' : 'contains')
        : 'off';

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
          '<div style="min-width:0"><div class="text-sm">群聊消息检测</div>' +
            '<p class="hint">玩家每次在群里发消息都检测群昵称（不区分大小写）。' +
            '不更改：关闭检测；包含：群昵称包含游戏 ID 就不改；' +
            '严格：群昵称必须严格等于游戏 ID 才不改。独立于上方「进服时修改群名片」总开关</p></div>' +
          '<select class="select shrink-0" id="mc-rn-check-mode" style="width:210px;max-width:48%">' +
            CHECK_MODES.map(function (m) {
              return '<option value="' + m[0] + '"' +
                (m[0] === checkMode ? ' selected' : '') + '>' + K.esc(m[1]) + '</option>';
            }).join('') +
          '</select>' +
        '</div>';
    });
  }

  document.getElementById('mc-rn-save').addEventListener('click', function () {
    var btn = this;
    var payload = {};
    TOGGLES.forEach(function (t) {
      var el = root.querySelector('[data-t="' + t[0] + '"]');
      if (el) payload[t[0]] = el.checked;
    });
    /* 三档下拉拆回后端的两个字段：off = 关检测；其余 = 开 + 对应模式。 */
    var checkEl = root.querySelector('#mc-rn-check-mode');
    if (checkEl) {
      var v = checkEl.value;
      payload.checkOnGroupMessage = v !== 'off';
      payload.groupMessageMatchMode = v === 'strict' ? 'strict' : 'contains';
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
