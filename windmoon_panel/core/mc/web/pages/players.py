"""
玩家管理页
==========

EasyBot 接管过来最实在的一页：1390 多个玩家，查人、看绑定、改归属都在这。

页面上只有一块：玩家列表（搜索 + 筛选 + 分页），点一行开详情。

**关于同名玩家**：真实数据里存在「同名不同 UUID」的人，也有「同一 UUID 改过名」
留下的两行（迁移时按 UUID 合并成了一行）。所以详情里会额外列出同名玩家，提醒
管理员「你点开的可能不是唯一那个」，并把各自的 UUID 和活跃时间摆出来。

**归属服务器**（`player_server` 表）是 EasyBot 里「这个玩家在哪些服玩过」的概念，
和「当前在线」不是一回事 —— 前者是历史累积，后者是实时状态。
"""

from ..kit import JS_KIT, card, head, search_box, seg

_CSS = r"""
/* 玩家列表行：三行信息，竖线分隔。
   每行内部用 flex + wrap，长了自动折行，不会把后面的内容顶飞。 */
.pm-row { align-items: flex-start; }
.pm-lines { display: flex; flex-direction: column; gap: 3px; }
.pm-line {
  display: flex; align-items: center; flex-wrap: wrap;
  gap: 6px; min-width: 0; font-size: 12.5px; line-height: 1.5;
}
.pm-name { font-weight: 600; font-size: 13.5px; }
.pm-sep { color: var(--border-strong); }
"""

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
    serverRemove: '/api/mc/admin/players/server/remove',
    options: '/api/mc/admin/options'
  };

  var OPTIONS = { servers: [] };

  /* 活跃分组的名字由接口一起返回（db.ACTIVITY_GROUPS）。
     K.list 的 onData 回调在 paint() **之后**才跑，首页那一帧会没有分组名 ——
     所以自己留一份，在 render 之前先取。 */
  var GROUPS = [];

  /* 活跃分组徽章。顺序跟 db.ACTIVITY_GROUPS 一致，
     变体只用 windmoon.css 里真实存在的 badge--ok/warn/danger/info/primary。 */
  var GROUP_KIND = ['', 'info', 'warn', 'ok', 'primary'];

  function groupBadge(label, idx) {
    var i = (typeof idx === 'number' && !isNaN(idx)) ? idx : -1;
    return K.badge(label == null ? '未知' : label,
                   GROUP_KIND[i] === undefined ? '' : GROUP_KIND[i]);
  }

  /* 秒 → 「1 小时16 分钟」。玩家列表用，按用户手写的样子来：
     小时和分钟之间不加空格，分钟前面有。 */
  function fmtDur(secs) {
    var s = Math.max(0, Math.floor(Number(secs) || 0));
    if (!s) return '0 分钟';
    var d = Math.floor(s / 86400);
    var h = Math.floor((s % 86400) / 3600);
    var m = Math.floor((s % 3600) / 60);
    if (d) return d + ' 天 ' + h + ' 小时';
    if (h) return h + ' 小时' + (m ? m + ' 分钟' : '');
    return m + ' 分钟';
  }

  /* ---------------- 列表 ---------------- */

  var L = K.list({
    el: 'mc-players', foot: 'mc-players-foot', url: API.list, perPage: 30,
    loadingText: '正在读玩家…',
    empty: { title: '还没有玩家', icon: 'users',
             body: '玩家进服上报后会自动出现在这里；也可以点右上角手动新建。' },
    /* 分组名在 paint() 之前拿到（见上面 GROUPS 的说明） */
    onData: function (d) { GROUPS = d.groups || []; },
    row: function (p) {
      var servers = p.servers || [];
      var grp = p.activity_group;
      var grpLabel = (typeof grp === 'number' && grp >= 0) ? GROUPS[grp] : null;
      var idx = (typeof p.activity_index === 'number') ? p.activity_index : null;
      var ping = (p.ping_avg === null || p.ping_avg === undefined)
        ? '–' : (Math.round(p.ping_avg) + ' ms');

      /* 第一行：名字 · QQ号 | 活跃分组 | 归属服务器 */
      var line1 =
        '<span class="pm-name">' + K.esc(p.name) + '</span>' +
        (p.social_uuid
          ? '<span class="pm-sep">|</span><span class="mono">' + K.esc(p.social_uuid) + '</span>'
          : '<span class="pm-sep">|</span>' + K.badge('未绑定')) +
        '<span class="pm-sep">|</span>' +
        (grpLabel ? groupBadge(grpLabel, grp) : '') +
        '<span class="pm-sep">|</span>' +
        (servers.length
          ? servers.map(function (s) { return K.badge(s.name); }).join(' ')
          : '<span class="hint">没有归属服务器</span>');

      /* 第二行：UID | 省份 · 延迟 */
      var line2 =
        '<span class="hint">UID ' + (p.uuid ? K.esc(p.uuid) : '–') + '</span>' +
        '<span class="pm-sep">|</span>' +
        '<span class="hint">' + K.esc(p.province || '未知') + ' · 延迟 ' + K.esc(ping) + '</span>';

      /* 第三行：最近活跃（上线时长）| 上线次数（活跃指数） */
      var line3 =
        '<span class="hint">最近活跃 ' + K.esc(K.ago(p.last_updated_at)) +
          ' （上线时长' + K.esc(fmtDur(p.playtime)) + '）</span>' +
        '<span class="pm-sep">|</span>' +
        '<span class="hint">上线 ' + K.esc(Number(p.sessions || 0)) + ' 次（活跃指数' +
          K.esc(idx === null ? '–' : idx.toFixed(2)) + '）</span>';

      return '<div class="list-item pm-row" data-id="' + K.esc(p.id) + '" data-act="open" style="cursor:pointer">' +
        K.avatar(p.name, '', 34) +
        '<div class="grow pm-lines" style="min-width:0">' +
          '<div class="pm-line">' + line1 + '</div>' +
          '<div class="pm-line">' + line2 + '</div>' +
          '<div class="pm-line">' + line3 + '</div>' +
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
    K.get(API.detail, { id: id, record_page: 1 }).then(function (res) {
      if (!root.isConnected) return;
      if (!res.ok) { WM.toast(res.message || '打不开详情', 'danger'); return; }
      var d = res.data || {};
      var p = d.player || {};
      var servers = d.servers || [];
      var sameName = d.same_name || [];
      var RECORD_LIMIT = 10;
      // 每个弹窗各自持有状态；关闭或后发请求都会使旧响应失效。
      var recState = { page: 1, total: 0, seq: 0, closed: false };

      function recordsAlive(seq) {
        return !recState.closed && root.isConnected && m.el.isConnected &&
          seq === recState.seq;
      }

      function paintRecords(data) {
        var records = data.records || [];
        recState.page = Number(data.record_page) || 1;
        recState.total = Math.max(0, Number(data.record_total) || 0);
        var box = m.el.querySelector('[data-player-records]');
        box.querySelector('[data-record-rows]').innerHTML = records.length ? records.map(function (r) {
          return '<div class="list-item" style="padding:9px 14px;align-items:flex-start">' +
            K.badge(r.type_label || '记录') +
            '<div class="grow" style="min-width:0">' +
              '<div class="text-sm" style="word-break:break-word;white-space:pre-wrap">' +
                K.esc(r.data || '（无内容）') + '</div>' +
              '<div class="hint">' + K.esc(r.server_name || r.server_id || '未知服务器') +
                ' · ' + K.esc(K.ts(r.time)) + '</div>' +
            '</div></div>';
        }).join('') : '<p class="text-sm muted" style="padding:10px 14px">还没有历史记录。</p>';
        var foot = box.querySelector('[data-record-foot]');
        foot.innerHTML = '';
        foot.appendChild(WM.el('span', 'text-sm muted', '共 ' + recState.total + ' 条'));
        if (recState.total > RECORD_LIMIT) {
          var pager = WM.pagination({
            page: recState.page, total: recState.total, perPage: RECORD_LIMIT,
            onChange: loadRecords
          });
          pager.style.marginLeft = 'auto';
          foot.appendChild(pager);
        }
      }

      function loadRecords(page) {
        if (recState.closed || !root.isConnected || !m.el.isConnected) return;
        var seq = ++recState.seq;
        var box = m.el.querySelector('[data-player-records]');
        box.setAttribute('aria-busy', 'true');
        K.get(API.detail, { id: id, record_page: page }).then(function (res) {
          if (!recordsAlive(seq)) return;
          box.setAttribute('aria-busy', 'false');
          if (!res.ok) { WM.toast(res.message || '读取记录失败', 'danger'); return; }
          // 不重建弹窗，也不重画玩家信息和归属列表（包括刚删除的归属）。
          paintRecords(res.data || {});
        }).catch(function () {
          if (!recordsAlive(seq)) return;
          box.setAttribute('aria-busy', 'false');
          WM.toast('读取记录失败，请重试', 'danger');
        });
      }

      /* 归属服务器：只读列表 + 每行一个删除按钮。记录由玩家进服时自动写入 */
      var srvBox = servers.length ? servers.map(function (s) {
        return '<div class="list-item" data-srv-row="' + K.esc(s.id) + '">' +
          K.icon('server', 'ic-14') +
          '<div class="grow" style="min-width:0">' +
            '<b class="text-sm">' + K.esc(s.name || s.id) + '</b>' +
            (s.exists === false ? ' <span class="badge">服务器已删除</span>' : '') +
          '</div>' +
          '<button class="btn btn--sm btn--ghost btn--icon" data-srv-del="' +
            K.esc(s.id) + '" type="button" title="删除归属">' +
            K.icon('trash') + '</button>' +
        '</div>';
      }).join('') : '<p class="text-sm muted" style="padding:10px 14px">还没有归属服务器。玩家进服后会自动记录。</p>';

      var body =
        '<div class="grid cols-2" style="gap:12px 24px">' +
          K.field('游戏名', p.name) +
          K.field('UUID', p.uuid || '（历史数据没有 UUID，按游戏名识别）') +
          K.field('绑定账号', p.social_uuid
            ? ((p.social_name || '未知昵称') + '（' + p.social_uuid + '）') : '未绑定') +
          '<div><div class="text-xs muted">最近活动</div>' +
            '<div style="word-break:break-all">' + K.esc(K.ts(p.last_updated_at)) + '</div>' +
            '<div class="hint">' + K.esc(K.ago(p.last_updated_at)) + '</div></div>' +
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
        '<div class="card" style="box-shadow:none"><div class="card-body tight" id="mc-player-srv-list">' +
          srvBox + '</div></div>' +
        '<h4 class="text-sm" style="margin:16px 0 6px">最近记录</h4>' +
        '<div class="card" data-player-records aria-busy="false" style="box-shadow:none">' +
          '<div class="card-body tight" data-record-rows></div>' +
          '<div class="card-foot"><div class="row items-center" data-record-foot ' +
            'style="padding:8px 2px;gap:8px;flex-wrap:wrap" aria-live="polite"></div></div>' +
        '</div>';

      // bodyHtml：HTML；玩家名 / UUID / IP 走 K.field（内部转义），其余动态位都已 K.esc。
      // 标题里的玩家名由 WM.modal 自己转义
      var m = WM.modal({
        title: p.name, icon: 'user', bodyHtml: body,
        onClose: function () { recState.closed = true; ++recState.seq; },
        footer: '<div class="flex gap-2 wrap">' +
          '<button class="btn btn--sm" data-x="edit" type="button">编辑</button>' +
          '<button class="btn btn--sm" data-x="bind" type="button">' +
            (p.social_account_id ? '换绑 QQ' : '绑定 QQ') + '</button>' +
          (p.social_account_id
            ? '<button class="btn btn--sm" data-x="unbind" type="button">解绑</button>' : '') +
          '<button class="btn btn--sm btn--danger-ghost" data-x="del" type="button">删除</button>' +
        '</div>'
      });

      paintRecords(d);

      /* 归属列表里的垃圾桶：删掉这一条归属，立即生效 */
      m.el.addEventListener('click', function (e) {
        var btn = e.target.closest('[data-srv-del]');
        if (!btn) return;
        var sid = btn.dataset.srvDel;
        K.run(btn, function () {
          return K.post(API.serverRemove, { id: id, server_id: sid }).then(function (res) {
            if (!res.ok) { WM.toast(res.message || '删除失败', 'danger'); return; }
            var rows = m.el.querySelectorAll('[data-srv-row]');
            Array.prototype.forEach.call(rows, function (row) {
              if (row.dataset.srvRow === sid) row.remove();
            });
            if (!m.el.querySelectorAll('[data-srv-row]').length) {
              var box = m.el.querySelector('#mc-player-srv-list');
              if (box) box.innerHTML =
                '<p class="text-sm muted" style="padding:10px 14px">还没有归属服务器。玩家进服后会自动记录。</p>';
            }
            WM.toast(res.message || '已删除该归属', 'ok');
            L.refresh();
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
          body: '删除「' + p.name + '」的档案与归属关系。历史记录会保留' +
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


  root.addEventListener('click', function (e) {
    var r = e.target.closest('[data-act="open"]');
    if (r) openDetail(r.dataset.id);
  });
})();
'''


def get_html() -> str:
    body = head(
        "玩家管理", "",
        actions='<button class="btn btn--sm btn--primary" id="mc-players-add" type="button">'
                '<svg class="ic ic-13"><use href="/static/icons.svg#i-user-plus"></use></svg>新建玩家</button>'
    )
    body += card(
        "全部玩家", "",
        icon="users",
        actions=(search_box("mc-players-q", "搜游戏名 / UUID / QQ…",
                            extra='<select class="input" id="mc-players-server" '
                                  'style="max-width:160px"></select>')
                 + seg([("", "全部"), ("bound", "已绑定"), ("unbound", "未绑定")],
                       "绑定状态", box_id="mc-players-seg")),
        body_id="mc-players", tight=True,
        foot='<div id="mc-players-foot" hidden></div>',
    )
    return '<div id="mc-root"><style>%s</style>%s\n<script>%s</script>' % (_CSS, body, _JS)
