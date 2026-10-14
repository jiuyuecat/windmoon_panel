"""
群组管理页
==========

面板认识的 QQ 群，以及每个群的入群欢迎语。

**群是从 QQ 同步来的**，不是手填的：点「从 QQ 刷新」会调 OneBot 的
`get_group_list`，把机器人所在的群整批写进来（新增的默认启用）。
同步只更新名称、人数、头像 —— 启用开关和欢迎语是管理员的决定，
不能被一次刷新冲掉（`db.upsert_group` 里保证了这一点）。

欢迎语支持 EasyBot 的那套占位符（`#at` 会 @ 新成员、`#image(路径)` 会发图），
所以从 EasyBot 迁过来的欢迎语原样可用。
"""

from ..kit import JS_KIT, card, head, search_box

_JS = r'''
(function () {
  'use strict';
''' + JS_KIT + r'''
  var root = document.getElementById('mc-root');
  if (!root) return;

  var API = {
    list:    '/api/mc/admin/groups',
    update:  '/api/mc/admin/groups/update',
    del:     '/api/mc/admin/groups/delete',
    refresh: '/api/mc/admin/groups/refresh',
    members: '/api/mc/admin/groups/members'
  };

  var L = K.list({
    el: 'mc-groups', url: API.list, perPage: 500,
    loadingText: '正在读群列表…',
    empty: { title: '面板里还没有群', icon: 'sitemap',
             body: '点右上角「从 QQ 刷新」把机器人所在的群拉过来。' },
    row: function (g) {
      var welcome = (g.welcome || '').trim();
      return '<div class="list-item" data-gid="' + K.esc(g.group_id) + '" style="align-items:flex-start">' +
        K.avatar(g.name || g.group_id, g.avatar, 40) +
        '<div class="grow" style="min-width:0">' +
          '<div class="row gap-2 items-center wrap">' +
            '<b class="text-sm">' + K.esc(g.name || '(未取到群名)') + '</b>' +
            '<code class="mono text-xs muted">' + K.esc(g.group_id) + '</code>' +
            (g.enabled ? K.badge('已启用', 'ok') : K.badge('已停用')) +
            (g.quit && g.quit.send_quit_message ? K.badge('退群提醒') : '') +
            (g.quit && g.quit.social_account_unbind_on_exit ? K.badge('退群解绑') : '') +
          '</div>' +
          '<div class="hint mt-1">' +
            (g.member_count
              ? (g.member_count + (g.max_member_count ? ' / ' + g.max_member_count : '') + ' 人')
              : '人数未知') +
            ' · 最后同步 ' + K.esc(K.ago(g.updated_at)) +
          '</div>' +
          (welcome
            ? '<div class="text-xs muted mt-1" style="display:-webkit-box;-webkit-line-clamp:2;' +
              '-webkit-box-orient:vertical;overflow:hidden;white-space:pre-wrap">' +
              K.esc(welcome) + '</div>'
            : '<div class="hint mt-1">没有配置入群欢迎语</div>') +
        '</div>' +
        '<div class="row gap-2 shrink-0">' +
          '<button class="btn btn--sm" data-g="toggle" data-gid="' + K.esc(g.group_id) + '" type="button">' +
            (g.enabled ? '停用' : '启用') + '</button>' +
          '<button class="btn btn--sm" data-g="welcome" data-gid="' + K.esc(g.group_id) + '" type="button">欢迎语</button>' +
          '<button class="btn btn--sm" data-g="members" data-gid="' + K.esc(g.group_id) + '" type="button">成员</button>' +
          '<button class="btn btn--sm btn--ghost" data-g="del" data-gid="' + K.esc(g.group_id) + '" ' +
            'type="button" title="从面板移除"><svg class="ic ic-13"><use href="/static/icons.svg#i-trash-o"></use></svg></button>' +
        '</div>' +
      '</div>';
    },
    onData: function (d) {
      var hint = document.getElementById('mc-groups-hint');
      var qq = document.getElementById('mc-groups-qq');
      if (hint) {
        var on = d.items.filter(function (g) { return g.enabled; }).length;
        hint.textContent = d.items.length
          ? ('共 ' + d.items.length + ' 个群，启用 ' + on + ' 个')
          : '面板里还没有群';
      }
      if (qq) {
        qq.className = d.qq ? 'badge badge--ok' : 'badge badge--danger';
        qq.innerHTML = d.qq
          ? '<i class="dot dot-live"></i>QQ 已连接'
          : '<i class="dot"></i>QQ 未连接';
      }
    }
  });

  K.search('mc-groups-q', function (kw) { L.keyword(kw); });
  L.load(true);

  /* ---------------- 从 QQ 同步 ---------------- */

  document.getElementById('mc-groups-sync').addEventListener('click', function () {
    var btn = this;
    K.run(btn, function () {
      return K.post(API.refresh).then(function (res) {
        WM.toast(res.message, res.ok ? 'ok' : 'danger');
        if (res.ok) L.refresh();
      });
    });
  });

  /* ---------------- 动作 ---------------- */

  function findGroup(gid) {
    var rows = (L.state && L.state.rows) || [];
    for (var i = 0; i < rows.length; i++) {
      if (String(rows[i].group_id) === String(gid)) return rows[i];
    }
    return null;
  }

  function editWelcome(g) {
    var m = K.formModal({
      title: '入群欢迎语 · ' + (g.name || g.group_id),
      icon: 'gift', size: '',
      intro: '有人加群时机器人发的第一条消息。可用占位符：' +
             '<code class="mono">#at</code> 会 @ 新成员，' +
             '<code class="mono">#image(路径或网址)</code> 会发一张图。',
      fields: [{ k: 'welcome', label: '欢迎语', type: 'textarea', rows: 8,
                 value: g.welcome || '',
                 placeholder: '例如：#at 欢迎加入～\n有问题可以直接找管理反馈' }],
      onSubmit: function (v) {
        return K.post(API.update, { group_id: g.group_id, welcome: v.welcome })
          .then(function (res) {
            WM.toast(res.message, res.ok ? 'ok' : 'danger');
            if (res.ok) L.refresh();
            return res.ok;
          });
      }
    });
    return m;
  }

  function showMembers(g) {
    var m = WM.modal({
      title: '群成员 · ' + (g.name || g.group_id),
      icon: 'users',
      size: '', body: '<div id="mc-members">加载中…</div>',
      footer: '<div class="flex gap-2">' +
                '<span class="hint grow" id="mc-members-hint"></span>' +
                '<button class="btn btn--primary btn--sm" data-x="close" type="button">关闭</button>' +
              '</div>'
    });
    m.el.querySelector('[data-x="close"]').addEventListener('click', m.close);
    var box = m.el.querySelector('#mc-members');
    var hint = m.el.querySelector('#mc-members-hint');

    K.get(API.members, { group_id: g.group_id }).then(function (res) {
      if (!res.ok) { WM.errorInto(box, res.message); return; }
      var items = (res.data || {}).items || [];
      if (hint) {
        var admins = items.filter(function (x) { return x.role !== 'member'; }).length;
        hint.textContent = items.length + ' 人（管理员 ' + admins + '）';
      }
      if (!items.length) {
        WM.emptyInto(box, '拿不到成员列表', 'QQ 没连上，或者后端不支持这个接口', 'users');
        return;
      }
      var roleLabel = { owner: '群主', admin: '管理员', member: '成员' };
      box.innerHTML = items.map(function (u) {
        return '<div class="list-item" style="padding:6px 0">' +
          K.avatar(u.card || u.nickname, u.avatar_url, 30) +
          '<div class="grow" style="min-width:0">' +
            '<div class="text-sm">' + K.esc(u.card || u.nickname || u.user_id) + '</div>' +
            '<div class="hint">' + K.esc(u.user_id) +
              (u.nickname && u.card ? ' · 昵称 ' + K.esc(u.nickname) : '') + '</div>' +
          '</div>' +
          (u.role === 'member' ? '' : K.badge(roleLabel[u.role] || u.role,
            u.role === 'owner' ? 'warn' : 'ok')) +
        '</div>';
      }).join('');
    });
  }

  root.addEventListener('click', function (e) {
    var btn = e.target.closest('[data-g]');
    if (!btn) return;
    var g = findGroup(btn.dataset.gid);
    if (!g) return;
    var act = btn.dataset.g;

    if (act === 'toggle') {
      K.run(btn, function () {
        return K.post(API.update, { group_id: g.group_id, enabled: !g.enabled })
          .then(function (res) {
            WM.toast(res.message, res.ok ? 'ok' : 'danger');
            if (res.ok) L.refresh();
          });
      });
      return;
    }
    if (act === 'welcome') { editWelcome(g); return; }
    if (act === 'members') { showMembers(g); return; }
    if (act === 'del') {
      K.confirm({
        title: '从面板移除群',
        body: '把「' + K.esc(g.name || g.group_id) + '」从面板删掉。' +
              '机器人不会退群，只是面板不再管它（也不再有欢迎语和退群提醒）。' +
              '下次从 QQ 刷新又会回来。',
        okText: '移除'
      }).then(function (yes) {
        if (!yes) return;
        K.post(API.del, { group_id: g.group_id }).then(function (res) {
          WM.toast(res.message, res.ok ? 'ok' : 'danger');
          if (res.ok) L.refresh();
        });
      });
    }
  });
})();
'''


def get_html() -> str:
    body = head(
        "群组管理", "机器人所在的 QQ 群、入群欢迎语与成员",
        actions='<span class="badge" id="mc-groups-qq">–</span>'
                '<button class="btn btn--sm btn--primary" id="mc-groups-sync" type="button">'
                '<svg class="ic ic-13"><use href="/static/icons.svg#i-refresh"></use></svg>从 QQ 刷新</button>'
    )
    body += card(
        "群列表", "",
        icon="sitemap",
        actions=search_box("mc-groups-q", "搜群名或群号…"),
        body_id="mc-groups", tight=True,
        foot='<div id="mc-groups-foot" hidden></div>',
    )
    return '<div id="mc-root">%s</div>\n<script>%s</script>' % (body, _JS)
