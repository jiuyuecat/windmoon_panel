"""
社交账号页
==========

一列已绑定的 QQ 号。列表直接显示「绑了几个玩家」，因为管理员来这里多半是为了
两件事：找出某个人的 QQ 号，或者给某人解绑。

点一行开详情：这个 QQ 号绑的全部玩家、各自的归属服务器、以及「解绑 / 改昵称 /
刷新资料 / 删除」几个动作。删除和解绑是两个不同的语义，按钮上写清楚区别。
"""

from ..kit import JS_KIT, card, head, search_box

_JS = r'''
(function () {
  'use strict';
''' + JS_KIT + r'''
  var root = document.getElementById('mc-root');
  if (!root) return;

  var API = {
    list:   '/api/mc/admin/social',
    detail: '/api/mc/admin/social/detail',
    update: '/api/mc/admin/social/update',
    del:    '/api/mc/admin/social/delete',
    refresh:'/api/mc/admin/social/refresh',
    refreshAll: '/api/mc/admin/social/refresh-all'
  };

  var L = K.list({
    el: 'mc-social', foot: 'mc-social-foot', url: API.list, perPage: 30,
    loadingText: '正在读社交账号…',
    empty: { title: '还没有社交账号', icon: 'user-circle',
             body: '玩家在群里完成绑定后就会出现在这里。也可以从「玩家管理」里手动绑一个。' },
    row: function (a) {
      return '<div class="list-item" data-id="' + K.esc(a.id) + '" data-act="open" style="cursor:pointer">' +
        K.avatar(a.name || a.uuid, a.avatar_url, 36) +
        '<div class="grow" style="min-width:0">' +
          '<div class="row gap-2 items-center">' +
            '<b class="text-sm">' + K.esc(a.name || '(未取到昵称)') + '</b>' +
            '<code class="mono text-xs muted">' + K.esc(a.uuid) + '</code>' +
          '</div>' +
          '<div class="hint mt-1">' +
            (a.player_count
              ? '绑定了 ' + a.player_count + ' 个玩家'
              : '还没绑定任何玩家') +
            ' · 最近活动 ' + K.esc(K.ago(a.last_updated_at)) +
          '</div>' +
        '</div>' +
        (a.player_count ? K.badge('已绑定 ' + a.player_count, 'ok') : K.badge('未绑定')) +
        K.icon('chevron-right', 'ic-13') +
      '</div>';
    }
  });

  K.search('mc-social-q', function (kw) { L.keyword(kw); });
  L.load(true);

  /* ---------------- 一键刷新全部 QQ 资料 ----------------
     分批调接口：每次 20 个，按 id 往后推，直到 remaining 为 0。
     这样一个请求不会被几百个账号拖到超时，按钮上还能显示进度。 */
  var refreshAllBtn = document.getElementById('mc-social-refresh-all');

  function refreshAll() {
    if (!refreshAllBtn || refreshAllBtn.disabled) return;
    var total = 0, updated = 0, failed = 0;
    var oldHtml = refreshAllBtn.innerHTML;
    refreshAllBtn.disabled = true;

    function restore() {
      if (refreshAllBtn) { refreshAllBtn.disabled = false; refreshAllBtn.innerHTML = oldHtml; }
    }
    function paint(done) {
      if (!refreshAllBtn) return;
      refreshAllBtn.innerHTML = '<svg class="ic ic-13 ic-spin"><use href="/static/icons.svg#i-spinner"></use></svg> ' +
        (total ? done + ' / ' + total : done);
    }
    function step(afterId) {
      if (!document.getElementById('mc-social-refresh-all')) return Promise.resolve();
      return K.post(API.refreshAll, { after_id: afterId, limit: 20 }).then(function (res) {
        if (!res.ok) throw new Error(res.message || '刷新失败');
        var d = res.data || {};
        updated += d.updated || 0;
        failed += d.failed || 0;
        var remaining = d.remaining || 0;
        if (!total) total = updated + failed + remaining;
        paint(updated + failed);
        if (remaining > 0) return step(d.next_after_id || 0);
        restore();
        WM.toast('已刷新 ' + updated + ' 个账号' +
                 (failed ? '，' + failed + ' 个没取到资料' : ''),
                 failed ? 'warn' : 'ok');
        L.refresh();
      });
    }
    step(0).catch(function (e) {
      restore();
      WM.toast((e && e.message) || '刷新失败', 'danger');
    });
  }

  if (refreshAllBtn) refreshAllBtn.addEventListener('click', refreshAll);

  /* ---------------- 详情 ---------------- */

  function openDetail(id) {
    K.get(API.detail, { id: id }).then(function (res) {
      if (!res.ok) { WM.toast(res.message || '打不开详情', 'danger'); return; }
      var d = res.data || {};
      var a = d.account || {};
      var players = d.players || [];

      var rows = players.length ? players.map(function (p) {
        return '<div class="list-item">' +
          '<div class="grow" style="min-width:0">' +
            '<div class="row gap-2 items-center"><b class="text-sm">' + K.esc(p.name) + '</b>' +
              (p.uuid ? '<code class="mono text-xs muted">' + K.esc(p.uuid) + '</code>' : '') +
            '</div>' +
            '<div class="hint mt-1">' +
              ((p.servers || []).length
                ? '归属：' + (p.servers || []).map(function (s) { return K.esc(s.name); }).join('、')
                : '没有归属服务器') +
              ' · 最近活跃 ' + K.esc(K.ago(p.last_updated_at)) +
            '</div>' +
          '</div>' +
          '<button class="btn btn--sm btn--danger-ghost shrink-0" data-unbind="' + K.esc(p.id) + '" type="button">解绑</button>' +
        '</div>';
      }).join('') : '<p class="text-sm muted">这个账号还没有绑定任何玩家。</p>';

      var body =
        '<div class="row gap-3 items-center" style="margin-bottom:14px">' +
          K.avatar(a.name || a.uuid, a.avatar_url, 48) +
          '<div style="min-width:0">' +
            '<b>' + K.esc(a.name || '(未取到昵称)') + '</b>' +
            '<div class="hint">QQ ' + K.esc(a.uuid) + ' · 首次记录 ' + K.esc(K.ts(a.created_at)) + '</div>' +
          '</div>' +
        '</div>' +
        '<h4 class="text-sm" style="margin:0 0 8px">绑定的玩家（' + players.length + '）</h4>' +
        '<div class="card" style="box-shadow:none"><div class="card-body tight">' + rows + '</div></div>' +
        '<p class="hint" style="margin-top:10px">' +
          '「解绑」只断开玩家与这个 QQ 号的关联，账号本身还在；' +
          '「删除账号」会连账号一起删掉。' +
        '</p>';

      var m = WM.modal({
        title: '社交账号详情', icon: 'user-circle', body: body,
        footer: '<div class="flex gap-2 wrap">' +
                  '<button class="btn btn--sm" data-x="refresh" type="button">从 QQ 刷新资料</button>' +
                  '<button class="btn btn--sm" data-x="rename" type="button">改昵称</button>' +
                  '<button class="btn btn--sm btn--danger-ghost" data-x="del" type="button">删除账号</button>' +
                  '<button class="btn btn--primary btn--sm" data-x="close" type="button" style="margin-left:auto">关闭</button>' +
                '</div>'
      });

      m.el.querySelector('[data-x="close"]').addEventListener('click', m.close);

      m.el.querySelector('[data-x="refresh"]').addEventListener('click', function () {
        var btn = this;
        K.run(btn, function () {
          return K.post(API.refresh, { id: id }).then(function (res) {
            if (!res.ok) { WM.toast(res.message || '刷新失败', 'danger'); return; }
            WM.toast(res.message || '已更新', 'ok');
            m.close();
            L.refresh();
          });
        });
      });

      m.el.querySelector('[data-x="rename"]').addEventListener('click', function () {
        m.close();
        K.formModal({
          title: '改昵称', icon: 'pencil', size: 'sm',
          fields: [{ k: 'name', label: '昵称', value: a.name || '' }],
          onSubmit: function (v) {
            return K.post(API.update, { id: id, name: v.name }).then(function (res) {
              if (!res.ok) { WM.toast(res.message || '保存失败', 'danger'); return false; }
              WM.toast('已保存', 'ok');
              L.refresh();
              return true;
            });
          }
        });
      });

      m.el.querySelector('[data-x="del"]').addEventListener('click', function () {
        K.confirm({
          title: '删除社交账号',
          body: '删除 QQ ' + K.esc(a.uuid) + ' 的记录，它绑定的 ' + players.length +
                ' 个玩家会被解绑（玩家本身保留）。',
          okText: '删除账号'
        }).then(function (yes) {
          if (!yes) return;
          K.post(API.del, { id: id }).then(function (res) {
            WM.toast(res.message, res.ok ? 'ok' : 'danger');
            if (res.ok) { m.close(); L.refresh(); }
          });
        });
      });

      // 详情里的「解绑某个玩家」
      m.el.addEventListener('click', function (e) {
        var btn = e.target.closest('[data-unbind]');
        if (!btn) return;
        K.run(btn, function () {
          return K.post('/api/mc/admin/players/unbind', { id: btn.dataset.unbind })
            .then(function (res) {
              WM.toast(res.message, res.ok ? 'ok' : 'danger');
              if (res.ok) { m.close(); L.refresh(); }
            });
        });
      });
    });
  }

  root.addEventListener('click', function (e) {
    var row = e.target.closest('[data-act="open"]');
    if (row) openDetail(row.dataset.id);
  });
})();
'''


def get_html() -> str:
    body = head("社交账号", "已绑定的 QQ 号，以及各自绑了哪些玩家") + card(
        "全部社交账号",
        "列表按最近活动排序。点一行看详情、解绑或删除。",
        icon="user-circle",
        actions=('<button class="btn btn--sm" id="mc-social-refresh-all" type="button">' +
                 '<svg class="ic ic-13"><use href="/static/icons.svg#i-refresh"></use></svg>' +
                 '一键刷新 QQ 资料</button>' +
                 search_box("mc-social-q", "搜 QQ 号或昵称…")),
        body_id="mc-social", tight=True,
        foot='<div id="mc-social-foot" hidden></div>',
    )
    return '<div id="mc-root">%s</div>\n<script>%s</script>' % (body, _JS)
