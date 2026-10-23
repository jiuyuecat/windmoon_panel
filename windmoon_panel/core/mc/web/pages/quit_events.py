"""
退群事件页
==========

有人在群里退出时做什么（EasyBot 的 `dp/quit_options.json`）：

  - 发一条消息（内容可自定义，占位符 `#member_id` QQ 号、`#names` 绑定的游戏名、
    `#group_name` 群名）
  - 顺手把这个 QQ 号名下的玩家**全部解绑**（`social_account_unbind_on_exit`）

「一键应用到全部」是有意保留的功能：新加群的时候逐个配太烦，多数人只想要一套统一策略。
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
      return '<div class="card" style="box-shadow:none;margin-bottom:10px" data-gid="' + K.esc(g.group_id) + '">' +
        '<div class="card-body">' +
          '<div class="row gap-2 items-center" style="margin-bottom:10px">' +
            K.avatar(g.name || g.group_id, '', 32) +
            '<div class="grow" style="min-width:0">' +
              '<b class="text-sm">' + K.esc(g.name || '(未取到群名)') + '</b>' +
              '<div class="hint"><code class="mono">' + K.esc(g.group_id) + '</code>' +
                (g.member_count ? ' · ' + g.member_count + ' 人' : '') +
                (g.enabled ? '' : ' · <span class="badge">机器人已停用</span>') + '</div>' +
            '</div>' +
            '<button class="btn btn--sm" data-load="' + K.esc(g.group_id) + '" type="button">载入设置</button>' +
          '</div>' +
          '<div class="grid cols-2" style="gap:12px 24px">' +
            '<div class="row between items-center">' +
              '<div><div class="text-sm">退群时发消息</div>' +
                '<p class="hint">关闭则只记录，不发群消息</p></div>' +
              '<span class="switch shrink-0"><input type="checkbox" data-f="send' + K.esc(g.group_id) + '"' +
                (g.send_quit_message ? ' checked' : '') + '><i></i></span>' +
            '</div>' +
            '<div class="row between items-center">' +
              '<div><div class="text-sm">退群时解绑</div>' +
                '<p class="hint">把这人的玩家全部解绑（可能是误退，慎用）</p></div>' +
              '<span class="switch shrink-0"><input type="checkbox" data-f="unbind' + K.esc(g.group_id) + '"' +
                (g.social_account_unbind_on_exit ? ' checked' : '') + '><i></i></span>' +
            '</div>' +
            '<div style="grid-column:1/-1">' +
              '<div class="row gap-2 items-center">' +
                '<label class="text-sm">消息内容</label>' +
                '<span class="hint">占位符 <code class="mono">' + PLACEHOLDERS + '</code></span>' +
              '</div>' +
              '<textarea class="input mt-1" data-f="msg' + K.esc(g.group_id) + '" rows="2" ' +
                'placeholder="例如：#member_id 离开了，账号 #names 将自动解绑">' +
                K.esc(g.message || '') + '</textarea>' +
            '</div>' +
          '</div>' +
          '<div class="row" style="margin-top:12px">' +
            '<button class="btn btn--sm btn--primary" data-save="' + K.esc(g.group_id) + '" type="button">保存这个群</button>' +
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

    /* 「载入设置」是给「先配好一个群、再复制到别的群」用的：
       把源群的三项设置填进弹出框，保存后写进目标群。 */
    var loadBtn = e.target.closest('[data-load]');
    if (!loadBtn) return;
    var from = loadBtn.dataset.load;
    K.formModal({
      title: '把这个群的设置复制到别的群',
      icon: 'cubes', size: '',
      intro: '当前群：<code class="mono">' + K.esc(from) + '</code>',
      fields: [
        { k: 'send', label: '退群时发消息', type: 'switch',
          value: field(from, 'send').checked },
        { k: 'unbind', label: '退群时解绑', type: 'switch',
          value: field(from, 'unbind').checked },
        { k: 'msg', label: '消息内容（占位符 ' + PLACEHOLDERS + '）',
          type: 'textarea', rows: 3, value: field(from, 'msg').value }
      ],
      okText: '复制到其他群',
      onSubmit: function (v) {
        return K.post(API.saveAll, {
          send_quit_message: v.send,
          social_account_unbind_on_exit: v.unbind,
          message: v.msg
        }).then(function (res) {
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
        "每个群的退群处理", "",
        icon="sign-out",
        actions='<span class="hint" id="mc-quit-hint"></span>',
        body='<div id="mc-quit" class="card-body">加载中…</div>',
    )
    return '<div id="mc-root">%s</div>\n<script>%s</script>' % (body, _JS)
