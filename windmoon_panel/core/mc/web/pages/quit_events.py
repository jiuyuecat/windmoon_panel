"""
退群事件页
==========

有人在群里退出时做什么（EasyBot 的 `dp/quit_options.json`）：

  - 发一条消息（内容可自定义，占位符 `#member_id` QQ 号、`#names` 绑定的游戏名、
    `#group_name` 群名）
  - 顺手把这个 QQ 号名下的玩家**全部解绑**（`social_account_unbind_on_exit`）

每个群一张卡，设置只在卡片上编辑、当场保存。「复制到全部群」是把某个群**当前
填好的**设置原样套到所有群：弹窗只读确认、不能改值 —— 同一份设置只出现一个
能编辑的地方，要改就回卡片上改。
"""

from ..kit import JS_KIT, card, head

_JS = r'''
(function () {
  'use strict';
''' + JS_KIT + r'''
  var root = document.getElementById('mc-root');
  if (!root) return;

  var API = {
    list:    '/api/mc/admin/quit',
    save:    '/api/mc/admin/quit/save',
    saveAll: '/api/mc/admin/quit/save-all'
  };

  var PLACEHOLDERS = '#member_id #names #group_name';

  function load() {
    K.get(API.list).then(function (res) {
      if (!res.ok) { WM.errorInto(document.getElementById('mc-quit'), res.message); return; }
      paint((res.data || {}).groups || []);
    });
  }

  function paint(groups) {
    var box = document.getElementById('mc-quit');
    var hint = document.getElementById('mc-quit-hint');
    if (hint) {
      var on = groups.filter(function (g) { return g.send_quit_message || g.social_account_unbind_on_exit; }).length;
      hint.textContent = groups.length
        ? ('共 ' + groups.length + ' 个群，其中 ' + on + ' 个有退群处理')
        : '面板里还没有群';
    }
    if (!groups.length) {
      WM.emptyInto(box, '还没有群', '先去「群组管理」页从 QQ 刷新一下群列表。', 'sitemap');
      return;
    }
    box.innerHTML = groups.map(function (g) {
      var gid = K.esc(g.group_id);
      return '<div class="card" style="box-shadow:none;margin-bottom:10px" data-gid="' + gid + '">' +
        '<div class="card-body">' +
          '<div class="row gap-2 items-center wrap" style="margin-bottom:12px">' +
            K.avatar(g.name || g.group_id, '', 36) +
            '<div class="grow" style="min-width:0">' +
              '<b class="text-sm">' + K.esc(g.name || '(未取到群名)') + '</b>' +
              '<div class="hint"><code class="mono">' + gid + '</code>' +
                (g.member_count ? ' · ' + g.member_count + ' 人' : '') +
                (g.enabled ? '' : ' · <span class="badge">机器人已停用</span>') + '</div>' +
            '</div>' +
            '<button class="btn btn--sm" data-copy="' + gid + '" type="button">复制到全部群</button>' +
            '<button class="btn btn--sm btn--primary" data-save="' + gid + '" type="button">保存这个群</button>' +
          '</div>' +
          '<div class="grid cols-2" style="gap:12px 24px">' +
            '<div class="row between items-center">' +
              '<div><div class="text-sm">退群时发消息</div>' +
                '<p class="hint">关闭则只记录，不发群消息</p></div>' +
              '<span class="switch shrink-0"><input type="checkbox" data-f="send' + gid + '"' +
                (g.send_quit_message ? ' checked' : '') + '><i></i></span>' +
            '</div>' +
            '<div class="row between items-center">' +
              '<div><div class="text-sm">退群时解绑</div>' +
                '<p class="hint">把这人的玩家全部解绑（可能是误退，慎用）</p></div>' +
              '<span class="switch shrink-0"><input type="checkbox" data-f="unbind' + gid + '"' +
                (g.social_account_unbind_on_exit ? ' checked' : '') + '><i></i></span>' +
            '</div>' +
          '</div>' +
          '<div style="margin-top:12px">' +
            '<div class="row gap-2 items-center">' +
              '<label class="text-sm">消息内容</label>' +
              '<span class="hint">占位符 <code class="mono">' + PLACEHOLDERS + '</code></span>' +
            '</div>' +
            '<textarea class="input mt-1" data-f="msg' + gid + '" rows="2" ' +
              'placeholder="例如：#member_id 离开了，账号 #names 将自动解绑">' +
              K.esc(g.message || '') + '</textarea>' +
          '</div>' +
        '</div>' +
      '</div>';
    }).join('');
  }

  function field(gid, prefix) {
    return document.querySelector('[data-f="' + prefix + gid + '"]');
  }

  root.addEventListener('click', function (e) {
    var save = e.target.closest('[data-save]');
    if (save) {
      var gid = save.dataset.save;
      K.run(save, function () {
        return K.post(API.save, {
          group_id: gid,
          send_quit_message: field(gid, 'send').checked,
          social_account_unbind_on_exit: field(gid, 'unbind').checked,
          message: field(gid, 'msg').value
        }).then(function (res) {
          WM.toast(res.message, res.ok ? 'ok' : 'danger');
          if (res.ok) load();
        });
      });
      return;
    }

    /* 「复制到全部群」：先在卡片上配好、保存，再整份套用到所有群。
       弹窗只读确认，值取自卡片当下填的内容，不给改 —— 改值回卡片上改。 */
    var copyBtn = e.target.closest('[data-copy]');
    if (!copyBtn) return;
    var from = copyBtn.dataset.copy;
    var snapshot = {
      send_quit_message: field(from, 'send').checked,
      social_account_unbind_on_exit: field(from, 'unbind').checked,
      message: field(from, 'msg').value
    };
    K.formModal({
      title: '复制退群设置到全部群',
      icon: 'cubes', size: '',
      intro: '把上面这份设置原样应用到面板里的所有群（含这个群自己），其他群已配的退群设置会被覆盖。',
      fields: [
        { k: 'send', label: '退群时发消息', type: 'static',
          value: K.dot(snapshot.send_quit_message, '开', '关') },
        { k: 'unbind', label: '退群时解绑', type: 'static',
          value: K.dot(snapshot.social_account_unbind_on_exit, '开', '关') },
        { k: 'msg', label: '消息内容', type: 'static',
          value: snapshot.message
            ? '<div style="white-space:pre-wrap;word-break:break-word">' + K.esc(snapshot.message) + '</div>'
            : '<span class="muted">（空 —— 就算开了「发消息」也不会发出内容）</span>' }
      ],
      okText: '应用到全部群',
      onSubmit: function () {
        return K.post(API.saveAll, snapshot).then(function (res) {
          WM.toast(res.message, res.ok ? 'ok' : 'danger');
          if (res.ok) load();
          return res.ok;
        });
      }
    });
  });

  load();
})();
'''


def get_html() -> str:
    body = head("退群事件", "有人退群时发什么消息、要不要顺手解绑")
    body += card(
        "每个群的退群处理",
        "每个群独立设置，填完点「保存这个群」；配好一个群后可用「复制到全部群」把这三项原样套到所有群。",
        icon="sign-out",
        actions='<span class="hint" id="mc-quit-hint"></span>',
        body='加载中…',
        body_id='mc-quit',
    )
    return '<div id="mc-root">%s</div>\n<script>%s</script>' % (body, _JS)
