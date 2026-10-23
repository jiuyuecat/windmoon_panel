"""
群服互通页
==========

一台服务器一张表：游戏里的聊天/死亡/进退发不发到群、群里的消息转不转进游戏、
跨服广播开不开、哪些词不许发（EasyBot 的 `dp/sync.json`）。

配置是**按服务器**存的（`sync.options[<server_id>]`），所以左边选服务器、右边改它
自己的那份 —— 「大厅消息」这种触发词只把消息发给大厅那台，不会串台。

页面上把二十来个字段按「游戏 → 群 / 群 → 游戏 / 跨服广播 / 违禁词」分成四块，
每一块在 EasyBot 的配置里本来就是一组开关。字段名全部原样保留，迁移过来的
配置改哪一项都能对得上。
"""

from ..kit import JS_KIT, card, head

_JS = r'''
(function () {
  'use strict';
''' + JS_KIT + r'''
  var root = document.getElementById('mc-root');
  if (!root) return;

  var API = {
    get:  '/api/mc/admin/sync',
    save: '/api/mc/admin/sync/save',
    test: '/api/mc/admin/sync/words'
  };

  var S = { data: null, sid: '', cfg: null };

  function server(id) {
    var hit = null;
    ((S.data && S.data.servers) || []).forEach(function (s) { if (String(s.id) === String(id)) hit = s; });
    return hit;
  }
  function isOnline(id) {
    return ((S.data && S.data.online) || []).indexOf(String(id)) >= 0;
  }

  function load(keepSid) {
    return K.get(API.get).then(function (res) {
      if (!K.page()) return;
      if (!res.ok) { WM.errorInto(document.getElementById('mc-sync-form'), res.message); return; }
      S.data = res.data || {};
      var list = S.data.servers || [];
      if (!keepSid || !server(S.sid)) S.sid = list.length ? String(list[0].id) : '';
      paintServers();
      paintForm();
    });
  }

  function paintServers() {
    var box = document.getElementById('mc-sync-servers');
    var list = (S.data && S.data.servers) || [];
    if (!list.length) {
      WM.emptyInto(box, '还没有服务器', '先去「MC 服务器」页加一台。', 'server');
      return;
    }
    box.innerHTML = list.map(function (s) {
      var on = String(s.id) === String(S.sid);
      var badges = [];
      if (s.enable_message) badges.push('聊天');
      if (s.enable_death) badges.push('死亡');
      if (s.enable_enter_exit) badges.push('进退');
      if (s.enable_sync_to_server) badges.push('群→服');
      if (s.enable_prohibited_word_detection) badges.push('违禁词');
      return '<div class="list-item" style="cursor:pointer;' +
          (on ? 'background:var(--surface-2)' : '') + '" data-sid="' + K.esc(s.id) + '">' +
        '<div class="grow" style="min-width:0">' +
          '<div class="row gap-2 items-center"><b class="text-sm">' + K.esc(s.name) + '</b>' +
            (isOnline(s.id) ? '<i class="dot dot-live"></i>' : '<i class="dot"></i>') + '</div>' +
          '<div class="hint">' + (badges.length ? badges.join(' · ') : '全部关闭') + '</div>' +
        '</div>' +
        (on ? K.icon('chevron-right') : '') +
      '</div>';
    }).join('');
  }

  root.addEventListener('click', function (e) {
    var item = e.target.closest('[data-sid]');
    if (!item) return;
    S.sid = item.dataset.sid;
    paintServers();
    paintForm();
  });

  /* ---------------- 表单 ---------------- */

  function sw(k, label, hint) {
    return '<div class="row between items-center">' +
      '<div style="min-width:0"><div class="text-sm">' + K.esc(label) + '</div>' +
      (hint ? '<p class="hint">' + K.esc(hint) + '</p>' : '') + '</div>' +
      '<span class="switch shrink-0"><input type="checkbox" data-k="' + k + '"' +
        (S.cfg[k] ? ' checked' : '') + '><i></i></span></div>';
  }

  function txt(k, label, hint, rows) {
    return '<div><label class="text-sm">' + K.esc(label) + '</label>' +
      '<input class="input mt-1" data-k="' + k + '" value="' + K.esc(S.cfg[k] || '') + '">' +
      (hint ? '<p class="hint mt-1">' + hint + '</p>' : '') + '</div>';
  }

  function area(k, label, hint, rows) {
    return '<div><label class="text-sm">' + K.esc(label) + '</label>' +
      '<textarea class="input mt-1" data-k="' + k + '" rows="' + (rows || 3) + '">' +
        K.esc(S.cfg[k] || '') + '</textarea>' +
      (hint ? '<p class="hint mt-1">' + hint + '</p>' : '') + '</div>';
  }

  function select(k, label, hint, options) {
    return '<div><label class="text-sm">' + K.esc(label) + '</label>' +
      '<select class="input mt-1" data-k="' + k + '">' + options.map(function (o) {
        return '<option value="' + K.esc(o.value) + '"' +
          (String(o.value) === String(S.cfg[k]) ? ' selected' : '') + '>' + K.esc(o.label) + '</option>';
      }).join('') + '</select>' +
      (hint ? '<p class="hint mt-1">' + hint + '</p>' : '') + '</div>';
  }

  function section(title, icon, body, desc) {
    return '<div style="margin-bottom:18px">' +
      '<div class="row gap-2 items-center" style="margin-bottom:8px">' +
        K.icon(icon, 'ic-13') + '<b class="text-sm">' + K.esc(title) + '</b>' +
        (desc ? '<span class="hint">' + K.esc(desc) + '</span>' : '') + '</div>' +
      body + '</div>';
  }

  var TYPES = [
    { value: 0, label: '全部消息（不要求触发词）' },
    { value: 1, label: '包含触发词的消息' },
    { value: 2, label: '以触发词开头的消息' }
  ];

  function paintForm() {
    var box = document.getElementById('mc-sync-form');
    var s = server(S.sid);
    if (!s) { WM.emptyInto(box, '先选一台服务器', '', 'server'); return; }
    // 渲染用一份拷贝：下面要把 notify_users 从内部 id 换成 QQ 号显示，直接改
    // S.data 里的对象会在下次切换服务器时读到已经被换过的值（字符串没有 map）。
    S.cfg = Object.assign({}, s, {
      notify_users: (s.notify_users || []).map(function (id) {
        return ((S.data.qq_of_user || {})[String(id)]) || String(id);
      }).join(', ')
    });

    var chosenGroups = {};
    (S.cfg.notify_groups || []).forEach(function (g) {
      var gid = String((g && g.group_id) || g || '').replace('qq.', '').split('.').pop();
      chosenGroups[gid] = 1;
    });
    var groupBoxes = ((S.data.groups) || []).map(function (g) {
      return '<label class="row gap-2 items-center text-sm" style="cursor:pointer">' +
        '<span class="switch switch--sm"><input type="checkbox" data-g="' + K.esc(g.group_id) + '"' +
          (chosenGroups[g.group_id] ? ' checked' : '') + '><i></i></span>' +
        '<span>' + K.esc(g.name || g.group_id) + '</span>' +
        '<code class="mono text-xs muted">' + K.esc(g.group_id) + '</code></label>';
    }).join('') || '<span class="hint">面板里还没有群，先去「群组管理」刷新一下</span>';

    // notify_users 存的是**社交账号内部 id**（后端按 id 反查 QQ 号发私聊），
    // 页面上要显示 QQ 号：能映射的换成 QQ，映射不到的把 id 原样显示 —— 后端会
    // 拒绝存不出来的值，这里显示原值能让用户看出「这条是脏数据」。

    box.innerHTML =
      section('游戏 → 群', 'arrow-up',
        '<div class="grid cols-2" style="gap:12px 22px">' +
          sw('enable_message', '同步聊天', '游戏里有人说话，转发到群') +
          sw('enable_death', '同步死亡消息', '') +
          sw('enable_enter_exit', '同步进退服', '有人进服/退服时发一条') +
          '<div></div>' +
          select('server_sync_type', '聊天触发方式', '决定哪些聊天会上群', TYPES) +
          txt('server_key_word', '聊天触发词', '「包含触发词」时去掉它再发；「以触发词开头」同理') +
          area('message_template', '聊天模板', '占位符 <code class="mono">#server_name #player_name #content</code>', 2) +
          area('death_template', '死亡模板', '占位符同上，<code class="mono">#content</code> 是死亡原因', 2) +
          area('join_template', '进服模板', '', 2) +
          area('exit_template', '退服模板', '', 2) +
        '</div>') +

      section('群 → 游戏', 'arrow-down',
        '<div class="grid cols-2" style="gap:12px 22px">' +
          sw('enable_sync_to_server', '同步群消息到游戏', '群里的消息发到服务器聊天栏') +
          select('sync_type', '群消息触发方式', '「全部消息」会把群里所有话都发进游戏', TYPES) +
          txt('key_word', '群消息触发词', '例如「大厅消息」') +
          area('group_to_server_template', '转发模板',
               '占位符 <code class="mono">#nick #content #group_name #player_name</code>' +
               '（<code class="mono">#player_name</code> 是发言人在游戏里的名字，没绑定时为空）', 2) +
          '<div style="grid-column:1/-1"><label class="text-sm">发到哪些群</label>' +
            '<div class="row gap-3 wrap mt-1">' + groupBoxes + '</div></div>' +
          '<div style="grid-column:1/-1">' + txt('notify_users', '顺带私聊这些 QQ',
               '填 QQ 号，逗号分隔；面板里没有记录的账号会被跳过', 1) + '</div>' +
        '</div>') +

      section('跨服广播', 'globe',
        '<p class="hint" style="margin:0 0 10px">' +
          '把一台服务器上的事广播到**其他在线服务器**的聊天栏。用 SEND_TO_CHAT 发送，' +
          '不会绕回来再广播一次。</p>' +
        '<div class="grid cols-2" style="gap:12px 22px">' +
          sw('enable_sync_message_to_server', '广播聊天', '') +
          sw('enable_sync_death_to_server', '广播死亡', '') +
          sw('enable_sync_join_to_server', '广播进服', '') +
          sw('enable_sync_exit_to_server', '广播退服', '') +
          area('notify_server_template', '广播模板（兜底）',
               '下面几个留空时用这条。占位符 <code class="mono">#server_name #player_name #content</code>', 2) +
          txt('sync_to_server_message_template', '聊天广播模板', '留空 = 用兜底模板') +
          txt('sync_to_server_death_template', '死亡广播模板', '') +
          txt('sync_to_server_join_template', '进服广播模板', '') +
          txt('sync_to_server_exit_template', '退服广播模板', '') +
        '</div>') +

      section('违禁词', 'shield',
        '<div class="grid cols-2" style="gap:12px 22px">' +
          sw('enable_prohibited_word_detection', '启用违禁词检测',
             '命中的消息不会同步（开了替换则打码后照发）') +
          sw('replace_prohibited_word', '命中就打码', '关掉 = 直接拦下这条消息') +
          sw('use_internal_prohibited_word_detection', '使用内置词库',
             '内置 ' + ((S.data.internal_words || []).length) + ' 个词（广告、辱骂、擦边）') +
          '<div></div>' +
          '<div style="grid-column:1/-1">' +
            area('custom_prohibited_words', '自定义违禁词',
                 '换行或逗号分隔。检测时会自动处理全角、空格、形近字符' +
                 '（「加 群」「加qun」这类都能认出来）', 4) + '</div>' +
        '</div>') +

      section('其它', 'sliders',
        '<div class="grid cols-2" style="gap:12px 22px">' +
          '<div><label class="text-sm">一次同步多少条群消息</label>' +
            '<input class="input mt-1" type="number" min="-1" data-k="sync_message_amount" value="' +
              (S.cfg.sync_message_amount == null ? -1 : S.cfg.sync_message_amount) + '">' +
            '<p class="hint mt-1">-1 = 不限制（内部仍有一次 5 条的兜底上限，防刷屏）</p></div>' +
        '</div>');
  }

  document.getElementById('mc-sync-save').addEventListener('click', function () {
    var btn = this;
    if (!S.sid) { WM.toast('先选一台服务器', 'danger'); return; }
    var cfg = {};
    root.querySelectorAll('#mc-sync-form [data-k]').forEach(function (el) {
      var k = el.dataset.k;
      if (el.type === 'checkbox') cfg[k] = !!el.checked;
      else if (el.type === 'number') cfg[k] = el.value === '' ? -1 : Number(el.value);
      else if (el.tagName === 'SELECT') cfg[k] = Number(el.value);
      else cfg[k] = el.value;
    });
    cfg.notify_groups = Array.prototype.map.call(
      root.querySelectorAll('#mc-sync-form [data-g]:checked'),
      function (el) { return el.dataset.g; });

    K.run(btn, function () {
      return K.post(API.save, { server_id: S.sid, config: cfg }).then(function (res) {
        WM.toast(res.message, res.ok ? 'ok' : 'danger');
        if (res.ok) load(true);
      });
    });
  });

  /* ---------------- 违禁词自检 ---------------- */

  document.getElementById('mc-sync-try').addEventListener('click', function () {
    var btn = this;
    var text = document.getElementById('mc-sync-word').value;
    if (!text.trim()) { WM.toast('先输入一句话', 'danger'); return; }
    K.run(btn, function () {
      return K.post(API.test, { server_id: S.sid, text: text }).then(function (res) {
        var box = document.getElementById('mc-sync-word-out');
        if (!res.ok) { WM.errorInto(box, res.message); return; }
        var d = res.data || {};
        if (!d.effective || !d.effective.enable_prohibited_word_detection) {
          box.innerHTML = '<p class="hint">这台服务器没开违禁词检测 —— 这句话会原样同步。</p>';
          return;
        }
        if (!(d.hits || []).length) {
          box.innerHTML = '<p class="hint">没有命中违禁词，会原样同步。</p>';
          return;
        }
        box.innerHTML = '<p class="text-sm">命中：<b>' + d.hits.map(K.esc).join('、') + '</b>' +
          (d.allowed
            ? '；已打码成：<code class="mono">' + K.esc(d.masked) + '</code>'
            : '；这条消息会被拦下（没开「命中就打码」）') + '</p>';
      });
    });
  });

  load(false);
})();
'''


def get_html() -> str:
    body = head(
        "群服互通", "游戏与 QQ 群之间的消息转发、跨服广播与违禁词",
        actions='<button class="btn btn--sm btn--primary" id="mc-sync-save" type="button">'
                '<svg class="ic ic-13"><use href="/static/icons.svg#i-save"></use></svg>保存这台服务器</button>'
    )
    body += '<div class="grid" style="grid-template-columns:minmax(200px,260px) minmax(0,1fr);gap:16px">'
    body += card("服务器", "每台服务器一份设置", icon="server", tight=True,
                 body='<div id="mc-sync-servers" style="max-height:420px;overflow:auto">加载中…</div>')
    body += '<div>' + card("互通设置", "", icon="cog",
                           body='<div id="mc-sync-form">加载中…</div>') + '</div>'
    body += '</div>'
    body += '<div style="margin-top:16px">' + card(
        "违禁词自检", "用当前选中的服务器设置试一句话，看会不会被拦、被打成什么样",
        icon="flask",
        actions='<div class="row gap-2">'
                '<input class="input" id="mc-sync-word" placeholder="要测试的一句话" style="width:240px">'
                '<button class="btn btn--sm btn--primary" id="mc-sync-try" type="button">测试</button></div>',
        body='<div id="mc-sync-word-out" class="card-body tight"></div>',
    ) + '</div>'
    return '<div id="mc-root">%s</div>\n<script>%s</script>' % (body, _JS)
