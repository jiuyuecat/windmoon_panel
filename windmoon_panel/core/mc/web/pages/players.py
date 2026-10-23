"""
玩家管理页
==========

EasyBot 接管过来最实在的一页：1390 多个玩家，查人、看绑定、改归属都在这。

页面上分两块：
  上：玩家列表（搜索 + 筛选 + 分页），点一行开详情
  下：实时在线玩家（直接问服务器要，不看快照表）

**关于同名玩家**：真实数据里存在「同名不同 UUID」的人，也有「同一 UUID 改过名」
留下的两行（迁移时按 UUID 合并成了一行）。所以详情里会额外列出同名玩家，提醒
管理员「你点开的可能不是唯一那个」，并把各自的 UUID 和活跃时间摆出来。

**归属服务器**（`player_server` 表）是 EasyBot 里「这个玩家在哪些服玩过」的概念，
和「当前在线」不是一回事 —— 前者是历史累积，后者是实时状态。
"""

from ..kit import JS_KIT, card, head, search_box, seg

_JS = r'''
(function () {
  'use strict';
''' + JS_KIT + r'''
  var root = document.getElementById('mc-root');
  if (!root) return;

  var API = {
    list:    '/api/mc/admin/players',
    detail:  '/api/mc/admin/players/detail',
    create:  '/api/mc/admin/players/create',
    update:  '/api/mc/admin/players/update',
    del:     '/api/mc/admin/players/delete',
    bind:    '/api/mc/admin/players/bind',
    unbind:  '/api/mc/admin/players/unbind',
    servers: '/api/mc/admin/players/servers',
    online:  '/api/mc/admin/players/online',
    options: '/api/mc/admin/options'
  };

  var OPTIONS = { servers: [] };

  /* ---------------- 列表 ---------------- */

  var L = K.list({
    el: 'mc-players', foot: 'mc-players-foot', url: API.list, perPage: 30,
    loadingText: '正在读玩家…',
    empty: { title: '还没有玩家', icon: 'users',
             body: '玩家进服上报后会自动出现在这里；也可以点右上角手动新建。' },
    row: function (p) {
      var servers = p.servers || [];
      return '<div class="list-item" data-id="' + K.esc(p.id) + '" data-act="open" style="cursor:pointer">' +
        K.avatar(p.name, '', 34) +
        '<div class="grow" style="min-width:0">' +
          '<div class="row gap-2 items-center wrap">' +
            '<b class="text-sm">' + K.esc(p.name) + '</b>' +
            (p.social_uuid
              ? '<code class="mono text-xs">' + K.esc(p.social_uuid) + '</code>'
              : K.badge('未绑定')) +
          '</div>' +
          '<div class="row gap-2 wrap" style="margin-top:4px">' +
            (servers.length
              ? servers.map(function (s) { return K.badge(s.name); }).join(' ')
              : '<span class="hint">没有归属服务器</span>') +
          '</div>' +
          '<div class="hint mt-1">UUID ' + (p.uuid ? K.esc(p.uuid) : '–') +
            ' · 最近活跃 ' + K.esc(K.ago(p.last_updated_at)) + '</div>' +
        '</div>' +
        K.icon('chevron-right', 'ic-13') +
      '</div>';
    }
  });

  K.search('mc-players-q', function (kw) { L.keyword(kw); });

  K.segs('mc-players-seg', function (v) {
    L.filter('bound', v === 'bound' ? '1' : (v === 'unbound' ? '0' : ''));
  });

  /* 服务器筛选的下拉框要等 /options 回来才能填 */
  function fillServerFilter() {
    var sel = document.getElementById('mc-players-server');
    if (!sel || sel.dataset.filled === '1') return;
    sel.dataset.filled = '1';
    sel.innerHTML = '<option value="">全部服务器</option>' +
      (OPTIONS.servers || []).map(function (s) {
        return '<option value="' + K.esc(s.id) + '">' + K.esc(s.name) + '</option>';
      }).join('');
    sel.addEventListener('change', function () { L.filter('server_id', sel.value); });
  }

  L.load(true);
  K.get(API.options).then(function (res) {
    if (!res.ok || !K.page()) return;
    OPTIONS = res.data || OPTIONS;
    fillServerFilter();
  });

  /* ---------------- 详情 ---------------- */

  function openDetail(id) {
    K.get(API.detail, { id: id }).then(function (res) {
      if (!res.ok) { WM.toast(res.message || '打不开详情', 'danger'); return; }
      var d = res.data || {};
      var p = d.player || {};
      var servers = d.servers || [];
      var records = d.records || [];
      var sameName = d.same_name || [];
      var total = d.record_total || records.length;

      var recRows = records.length ? records.map(function (r) {
        return '<div class="list-item" style="padding:6px 0">' +
          K.badge(r.type_label || '记录') +
          '<div class="grow" style="min-width:0">' +
            '<div class="text-sm" style="word-break:break-word">' +
              K.esc(r.data || '（无内容）') + '</div>' +
            '<div class="hint">' + K.esc(r.server_name || r.server_id || '未知服务器') +
              ' · ' + K.esc(K.ts(r.time)) + '</div>' +
          '</div></div>';
      }).join('') : '<p class="text-sm muted">还没有历史记录。</p>';

      var assigned = {};
      servers.forEach(function (s) { assigned[s.id] = true; });
      var all = OPTIONS.servers || [];
      var srvBox = all.length ? all.map(function (s) {
        return '<label class="row gap-2 items-center text-sm" style="padding:4px 0;cursor:pointer">' +
          '<span class="switch switch--sm"><input type="checkbox" data-srv="' + K.esc(s.id) + '"' +
            (assigned[s.id] ? ' checked' : '') + '><i></i></span>' +
          '<span>' + K.esc(s.name) + '</span>' +
          (s.enabled ? '' : '<span class="badge">已停用</span>') +
        '</label>';
      }).join('') : '<p class="text-sm muted">面板里还没有服务器。</p>';

      var body =
        '<div class="grid cols-2" style="gap:12px 24px">' +
          K.field('游戏名', p.name) +
          K.field('UUID', p.uuid || '（历史数据没有 UUID，按游戏名识别）') +
          K.field('绑定账号', p.social_uuid
            ? ((p.social_name || '未知昵称') + '（' + p.social_uuid + '）') : '未绑定') +
          K.field('最近活动', K.ts(p.last_updated_at) + '（' + K.ago(p.last_updated_at) + '）') +
          K.field('首次记录', K.ts(p.created_at)) +
          K.field('IP', p.ip_string || p.ip || '–') +
        '</div>' +
        (sameName.length
          ? '<div class="card" style="box-shadow:none;margin-top:14px"><div class="card-body">' +
            '<b class="text-sm">还有 ' + sameName.length + ' 个同名玩家</b>' +
            '<p class="hint" style="margin:4px 0 8px">' +
              '同一个游戏名对应了多个 UUID。真人可能只有一个（改名或换客户端会换 UUID），' +
              '也可能本来就是两个人。要合并的话，把下面这些 UUID 记下来，' +
              '保留一个、其余删掉即可。</p>' +
            sameName.map(function (s) {
              return '<div class="row gap-2 items-center" style="padding:4px 0">' +
                '<code class="mono text-xs">' + K.esc(s.uuid || '（无 UUID）') + '</code>' +
                '<span class="grow hint">最近活跃 ' + K.esc(K.ago(s.last_updated_at)) + '</span>' +
              '</div>';
            }).join('') +
            '</div></div>'
          : '') +
        '<h4 class="text-sm" style="margin:16px 0 6px">归属服务器</h4>' +
        '<div class="card" style="box-shadow:none"><div class="card-body">' + srvBox + '</div></div>' +
        '<h4 class="text-sm" style="margin:16px 0 6px">最近记录（共 ' + total + ' 条）</h4>' +
        '<div class="card" style="box-shadow:none"><div class="card-body tight">' + recRows + '</div></div>';

      var m = WM.modal({
        title: p.name, icon: 'user', body: body,
        footer: '<div class="flex gap-2 wrap">' +
          '<button class="btn btn--sm" data-x="edit" type="button">编辑</button>' +
          '<button class="btn btn--sm" data-x="bind" type="button">' +
            (p.social_account_id ? '换绑 QQ' : '绑定 QQ') + '</button>' +
          (p.social_account_id
            ? '<button class="btn btn--sm" data-x="unbind" type="button">解绑</button>' : '') +
          '<button class="btn btn--sm btn--danger-ghost" data-x="del" type="button">删除</button>' +
          '<button class="btn btn--primary btn--sm" data-x="save" type="button" ' +
            'style="margin-left:auto">保存归属</button>' +
        '</div>'
      });

      m.el.querySelector('[data-x="save"]').addEventListener('click', function () {
        var picked = Array.prototype.map.call(
          m.el.querySelectorAll('[data-srv]:checked'), function (el) { return el.dataset.srv; });
        K.run(this, function () {
          return K.post(API.servers, { id: id, servers: picked }).then(function (res) {
            WM.toast(res.message, res.ok ? 'ok' : 'danger');
            if (res.ok) { m.close(); L.refresh(); }
          });
        });
      });

      m.el.querySelector('[data-x="edit"]').addEventListener('click', function () {
        m.close();
        K.formModal({
          title: '编辑玩家', icon: 'pencil',
          fields: [
            { k: 'name', label: '游戏名', value: p.name },
            { k: 'uuid', label: 'UUID', value: p.uuid || '',
              hint: '玩家的稳定身份，改名也认这个。留空表示「按游戏名识别」' },
            { k: 'ip_string', label: 'IP / 备注', value: p.ip_string || p.ip || '' }
          ],
          onSubmit: function (v) {
            return K.post(API.update, { id: id, name: v.name, uuid: v.uuid,
                                       ip_string: v.ip_string }).then(function (res) {
              WM.toast(res.message, res.ok ? 'ok' : 'danger');
              if (!res.ok) return false;
              L.refresh();
              return true;
            });
          }
        });
      });

      m.el.querySelector('[data-x="bind"]').addEventListener('click', function () {
        m.close();
        K.formModal({
          title: '绑定 QQ', icon: 'link', size: 'sm',
          intro: '填对方的 QQ 号。面板里没有这个账号会自动建一个。',
          fields: [{ k: 'social', label: 'QQ 号', value: '', inputmode: 'numeric',
                     placeholder: '纯数字，例如 10001' }],
          onSubmit: function (v) {
            if (!v.social || !String(v.social).trim()) {
              WM.toast('请填 QQ 号', 'danger'); return false;
            }
            return K.post(API.bind, { id: id, social: String(v.social).trim() })
              .then(function (res) {
                WM.toast(res.message, res.ok ? 'ok' : 'danger');
                if (!res.ok) return false;
                L.refresh();
                return true;
              });
          }
        });
      });

      var unbindBtn = m.el.querySelector('[data-x="unbind"]');
      if (unbindBtn) unbindBtn.addEventListener('click', function () {
        K.post(API.unbind, { id: id }).then(function (res) {
          WM.toast(res.message, res.ok ? 'ok' : 'danger');
          if (res.ok) { m.close(); L.refresh(); }
        });
      });

      m.el.querySelector('[data-x="del"]').addEventListener('click', function () {
        K.confirm({
          title: '删除玩家',
          body: '删除「' + K.esc(p.name) + '」的档案与归属关系。历史记录会保留' +
                '（它按游戏名索引，删掉会连带影响以后同名的玩家）。',
          okText: '删除'
        }).then(function (yes) {
          if (!yes) return;
          K.post(API.del, { id: id }).then(function (res) {
            WM.toast(res.message, res.ok ? 'ok' : 'danger');
            if (res.ok) { m.close(); L.refresh(); }
          });
        });
      });
    });
  }

  /* ---------------- 新建 ---------------- */

  document.getElementById('mc-players-add').addEventListener('click', function () {
    K.formModal({
      title: '新建玩家', icon: 'user-plus',
      intro: '一般不用手动建 —— 玩家进服上报时会自动建档。这里用于补录或提前登记。',
      fields: [
        { k: 'name', label: '游戏名', value: '' },
        { k: 'uuid', label: 'UUID', value: '', placeholder: '可留空',
          hint: '填了就能避免重名/改名带来的混乱，建议填' },
        { k: 'ip', label: 'IP', value: '', placeholder: '可留空' }
      ],
      onSubmit: function (v) {
        if (!v.name || !String(v.name).trim()) {
          WM.toast('游戏名不能为空', 'danger'); return false;
        }
        return K.post(API.create, { name: String(v.name).trim(), uuid: v.uuid, ip: v.ip })
          .then(function (res) {
            WM.toast(res.message, res.ok ? 'ok' : 'danger');
            if (!res.ok) return false;
            L.reload();
            return true;
          });
      }
    });
  });

  /* ---------------- 实时在线 ---------------- */

  function loadOnline() {
    var box = document.getElementById('mc-online');
    if (!box) return;
    WM.loadingInto(box, '正在问服务器…');
    K.get(API.online).then(function (res) {
      if (!K.page()) return;
      if (!res.ok) { WM.errorInto(box, res.message); return; }
      var data = res.data || {};
      var items = data.items || [];
      var hint = document.getElementById('mc-online-hint');

      if (!data.bridge) {
        if (hint) hint.textContent = '';
        WM.emptyInto(box, '双向桥没启用',
          '在线玩家要实时问服务器，走的是双向 WebSocket。到「MC 服务器」页确认桥已启动。',
          'plug');
        return;
      }
      var total = items.reduce(function (n, it) { return n + (it.players || []).length; }, 0);
      if (hint) {
        hint.textContent = items.length
          ? (items.length + ' 台服务器在线，共 ' + total + ' 人')
          : '此刻没有服务器连着双向桥';
      }
      if (!items.length) {
        WM.emptyInto(box, '没有连上来的服务器',
          '插件升到 2.0 之后（/wm reload）会连上双向桥，这里就能看到实时在线玩家。',
          'plug');
        return;
      }
      box.innerHTML = items.map(function (it) {
        var players = it.players || [];
        var names = players.map(function (p) {
          var name = typeof p === 'string' ? p : (p.player_name || '');
          var uuid = (typeof p === 'object' && p.player_uuid) ? (' title="' + K.esc(p.player_uuid) + '"') : '';
          return '<span class="badge"' + uuid + '>' + K.esc(name) + '</span>';
        }).join(' ');
        return '<div style="padding:8px 0;border-bottom:1px solid var(--border)">' +
          '<div class="row gap-2 items-center">' + K.icon('server') +
            '<b class="text-sm">' + K.esc(it.server_name) + '</b>' +
            '<span class="hint">' + players.length + ' 人在线</span></div>' +
          '<div class="row gap-2 wrap" style="margin-top:6px">' +
            (names || '<span class="hint">服务器里没人</span>') + '</div>' +
        '</div>';
      }).join('');
    });
  }

  document.getElementById('mc-online-refresh').addEventListener('click', loadOnline);
  loadOnline();
  var timer = setInterval(function () { if (!K.page()) return; loadOnline(); }, 30000);
  WM.onPageCleanup(function () { clearInterval(timer); });

  root.addEventListener('click', function (e) {
    var r = e.target.closest('[data-act="open"]');
    if (r) openDetail(r.dataset.id);
  });
})();
'''


def get_html() -> str:
    body = head(
        "玩家管理", "玩家档案、绑定关系、归属服务器与历史记录",
        actions='<button class="btn btn--sm btn--primary" id="mc-players-add" type="button">'
                '<svg class="ic ic-13"><use href="/static/icons.svg#i-user-plus"></use></svg>新建玩家</button>'
    )
    body += card(
        "全部玩家", "点一行看详情。搜索支持游戏名、UUID、绑定的 QQ 号。",
        icon="users",
        actions=(search_box("mc-players-q", "搜游戏名 / UUID / QQ…",
                            extra='<select class="input" id="mc-players-server" '
                                  'style="max-width:160px"></select>')
                 + seg([("", "全部"), ("bound", "已绑定"), ("unbound", "未绑定")],
                       "绑定状态", box_id="mc-players-seg")),
        body_id="mc-players", tight=True,
        foot='<div id="mc-players-foot" hidden></div>',
    )
    body += '<div style="margin-top:16px">' + card(
        "实时在线玩家", "直接问服务器要的名单，不是缓存",
        icon="plug",
        actions='<span class="hint" id="mc-online-hint"></span>'
                '<button class="btn btn--sm" id="mc-online-refresh" type="button">'
                '<svg class="ic ic-13"><use href="/static/icons.svg#i-refresh"></use></svg>刷新</button>',
        body='<div id="mc-online" class="card-body tight"></div>',
    ) + '</div>'
    return '<div id="mc-root">%s</div>\n<script>%s</script>' % (body, _JS)
