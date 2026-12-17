"""
玩家反馈页
==========

玩家在游戏里用 `/wm feedback` 提交的反馈。内部数据与接口仍叫「工单」
（`store.py` 的 tickets、`/api/mc/admin/ticket/*`）—— 那是历史名字，改数据层没必要；
**页面上**统一叫「玩家反馈」，因为它就是玩家反馈，不是客服工单。

从「MC 服务器」页拆出来的：那一页要塞服务器清单、密钥、在线状态、转发设置，
再叠一份反馈列表就太长了（而且反馈是天天要看的东西，值得自己一页）。

**桥接参数**也搬到了这一页，放在反馈列表上面：双向桥是收工单这条链路的入口
（工单是插件通过它送上来的），配置放在反馈页比放在服务器页更顺路。

**转发设置**（连同服务器上线/离线通知）从「系统设置」页整张搬来，夹在桥接参数和
反馈列表之间：转发的群就是收玩家反馈用的，放一起才好配。

默认只看**待处理**的；处理完点一下「标记已处理」，没转发进群的可以「补发」。
"""

from ..kit import JS_KIT, card, head, seg

_JS = r'''
(function () {
  'use strict';
''' + JS_KIT + r'''
  var root = document.getElementById('mc-root');
  if (!root) return;

  var $ = function (id) { return document.getElementById(id); };

  var API = {
    list:     '/api/mc/admin/tickets',
    tUpdate:  '/api/mc/admin/ticket/update',
    tDelete:  '/api/mc/admin/ticket/delete',
    tForward: '/api/mc/admin/ticket/forward',
    tClear:   '/api/mc/admin/ticket/clear',
    bridge:   '/api/mc/admin/bridge/settings',
    save:     '/api/mc/admin/settings'
  };

  var filter = 'pending';

  var L = K.list({
    el: 'mc-fb', foot: 'mc-fb-foot', url: API.list, perPage: 20,
    loadingText: '正在读反馈…',
    empty: { title: '还没有反馈', icon: 'ticket',
             body: '玩家在游戏里用 /wm feedback 提交后会出现在这里。' },
    row: function (t) {
      var stateBadge = t.handled
        ? K.badge('已处理', 'ok')
        : K.badge('待处理', 'warn');
      // 没转发进群的单独标出来，鼠标悬停能看失败原因（多半是没配转发群）
      var fwd = t.forwarded ? ''
        : K.badge('未转发', 'danger', t.forward_error || '未转发');
      var handledNote = (t.handled && t.handled_at)
        ? '<span class="subtle text-xs">' + K.esc(K.ts(t.handled_at)) + ' 处理</span>' : '';
      return '<div class="list-item" style="align-items:flex-start">' +
          stateBadge +
          '<div class="grow" style="min-width:0">' +
            '<div class="flex gap-2 wrap items-center">' +
              '<b class="text-sm">' + K.esc(t.player || '-') + '</b>' +
              K.badge(t.server || '-') +
              fwd +
              '<span class="subtle text-xs">' + K.esc(K.ts(t.time)) + '</span>' +
              handledNote +
            '</div>' +
            '<div class="mt-1" style="word-break:break-word">' + K.esc(t.issue || '') + '</div>' +
            '<div class="hint mt-1">上报自 ' + K.esc(t.reported_by || '-') + '</div>' +
          '</div>' +
          '<div class="row gap-2 shrink-0">' +
            '<button class="btn btn--sm" data-t="handle" data-id="' + K.esc(t.id) + '" data-val="' +
              (t.handled ? '0' : '1') + '" type="button">' +
              (t.handled ? '标记未处理' : '标记已处理') + '</button>' +
            (t.forwarded ? '' :
              '<button class="btn btn--sm" data-t="forward" data-id="' + K.esc(t.id) + '" type="button">' +
              K.icon('external-link') + '补发</button>') +
            '<button class="btn btn--sm btn--ghost" data-t="delete" data-id="' + K.esc(t.id) +
              '" type="button" aria-label="删除">' + K.icon('trash-o') + '</button>' +
          '</div>' +
        '</div>';
    },
    onData: function (d, S) {
      // 卡片头那句「共 N 条 · 待处理 M 条」—— 数字来自服务端，**不跟着筛选变**
      // （它回答的是「总共收了多少、还有多少没处理」，不是「这一页有几条」）
      var hint = document.getElementById('mc-fb-hint');
      var counts = d.counts || {};
      var total = (counts.pending || 0) + (counts.done || 0);
      if (hint) {
        hint.textContent = total
          ? ('共 ' + total + ' 条 · 待处理 ' + (counts.pending || 0) + ' 条')
          : '还没有收到反馈';
      }
      // 一条都没有时说「还没有反馈」，别用列表控件的「没有匹配的记录」——
      // 那句话像是筛选条件的问题，会让人去找一个并不存在的筛选开关。
      if (!total && !S.rows.length) {
        K.empty(document.getElementById('mc-fb'), {
          icon: 'ticket', title: '还没有反馈',
          body: '玩家在游戏里用 /wm feedback 提交后会出现在这里。'
        });
      }
    }
  });

  /* 换筛选 = 重新拉。`K.list` 只把 S.extra 拼进请求，所以必须走 filter() 把筛选
     值递进去 —— 自己存个变量只换高亮不换请求，是这一页最容易犯的错。 */
  function reload() {
    return L.filter('filter', filter);
  }

  /* ---------------- 三个动作 ---------------- */

  root.addEventListener('click', function (e) {
    var btn = e.target.closest('[data-t]');
    if (btn) {
      var id = btn.dataset.id;
      var kind = btn.dataset.t;
      if (kind === 'handle') {
        K.post(API.tUpdate, { id: id, handled: btn.dataset.val === '1' }).then(function (res) {
          WM.toast(res.message, res.ok ? 'ok' : 'danger');
          if (res.ok) L.refresh();
        });
      } else if (kind === 'forward') {
        K.run(btn, function () {
          return K.post(API.tForward, { id: id }).then(function (res) {
            WM.toast(res.message, res.ok ? 'ok' : 'danger');
            if (res.ok) L.refresh();
          });
        });
      } else if (kind === 'delete') {
        K.confirm({ title: '删除这条反馈', danger: true, okText: '删除',
                    body: '删除后不可恢复。' }).then(function (yes) {
          if (!yes) return;
          K.post(API.tDelete, { id: id }).then(function (res) {
            WM.toast(res.message, res.ok ? 'ok' : 'danger');
            if (res.ok) L.refresh();
          });
        });
      }
      return;
    }

    if (e.target.closest('#mc-fb-clear')) {
      K.confirm({ title: '清空已处理', danger: true, okText: '清空',
                  body: '只清已标记为「已处理」的，待处理的会保留。' }).then(function (yes) {
        if (!yes) return;
        K.post(API.tClear, { mode: 'handled' }).then(function (res) {
          WM.toast(res.message, res.ok ? 'ok' : 'danger');
          if (res.ok) reload();
        });
      });
      return;
    }

    if (e.target.closest('#mc-fb-refresh')) {
      L.refresh();
      WM.toast('已刷新');
    }
  });

  K.segs('mc-fb-filter', function (v) {
    filter = v;
    reload();
  });

  /* ---------------- 桥接参数 ----------------
     这张卡从「MC 服务器」页搬来的：桥是收工单这条链路的入口，
     配置放在反馈页比放在服务器页顺路。桥**没有开关**，一直开着。 */

  function paintBridge(s) {
    var set = (s && s.settings) || {};
    $('mc-bs-port').value = set.ws_port || 24770;
    $('mc-bs-host').value = set.ws_host || '0.0.0.0';
    $('mc-bs-hb').value = set.heartbeat_timeout || 180;
    $('mc-bs-tpl').value = set.ticket_template || '';
    var badge = $('mc-bs-badge');
    if (badge) {
      if (s && s.running) {
        badge.className = 'badge badge--ok';
        badge.innerHTML = '<i class="dot dot-live"></i>运行中';
      } else {
        badge.className = 'badge badge--danger';
        badge.innerHTML = '<i class="dot"></i>未运行';
      }
    }
  }

  function loadBridge() {
    return K.get(API.bridge).then(function (res) {
      if (!K.page()) return;
      if (!res.ok) return;
      paintBridge(res.data || {});
      growTpl();
    });
  }

  // 模板框按内容自动增高：默认模板就是 5 行，写长了不能被截掉看不见。
  function growTpl() {
    var el = $('mc-bs-tpl');
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = (el.scrollHeight + 2) + 'px';
  }

  var tplInput = $('mc-bs-tpl');
  if (tplInput) tplInput.addEventListener('input', growTpl);

  var saveBridgeBtn = document.getElementById('mc-bs-save');
  if (saveBridgeBtn) {
    saveBridgeBtn.addEventListener('click', function () {
      var btn = this;
      K.run(btn, function () {
        return K.post(API.save, {
          ws_port: ($('mc-bs-port').value || '').trim(),
          ws_host: ($('mc-bs-host').value || '').trim(),
          heartbeat_timeout: ($('mc-bs-hb').value || '').trim(),
          ticket_template: $('mc-bs-tpl').value
        }).then(function (res) {
          WM.toast(res.message, res.ok ? 'ok' : 'danger');
          if (res.ok) loadBridge();
        });
      });
    });
  }

  /* ---------------- 转发设置 ----------------
     整张卡从「系统设置」页搬过来：转发的群就是收玩家反馈用的，服务器
     上线/离线通知跟着一起搬。GET/POST 共用 API.save（和桥接参数同一路径，
     各写自己的键，互不覆盖）：加载时 GET 填表单，保存成功后回填、不整页刷新。 */

  function paintForward(s) {
    var set = (s && s.settings) || {};
    var fwd = $('mc-fwd-enabled');
    if (!fwd) return;                       // 请求期间用户已经切页
    fwd.checked = set.forward_enabled !== false;
    $('mc-group').value = set.forward_group ? String(set.forward_group) : '';
    $('mc-notify-online').checked = set.notify_online !== false;
    $('mc-notify-offline').checked = set.notify_offline !== false;
  }

  function loadForward() {
    return K.get(API.save).then(function (res) {
      if (!K.page()) return;
      if (!res.ok) { WM.toast(res.message || '转发设置读取失败', 'danger'); return; }
      paintForward(res.data || {});
    });
  }

  var saveForwardBtn = $('mc-fwd-save');
  if (saveForwardBtn) {
    saveForwardBtn.addEventListener('click', function () {
      K.run(this, function () {
        return K.post(API.save, {
          forward_enabled: $('mc-fwd-enabled').checked,
          forward_group: ($('mc-group').value || '').trim(),
          notify_online: $('mc-notify-online').checked,
          notify_offline: $('mc-notify-offline').checked
        }).then(function (res) {
          WM.toast(res.message || (res.ok ? '转发设置已保存' : '保存失败'),
                   res.ok ? 'ok' : 'danger');
          if (res.ok) loadForward();        // 用服务端归一化后的值回填
        });
      });
    });
  }

  /* ---------------- 自动刷新（SSE，3.13.8 起替代 15 秒轮询） ---------------- */

  // 定时器与 visibilitychange 监听的换页清理由 K.autoTimer 自己登记，
  // 不再需要 window.__mcCleanup 这类全局键（那是和主页共用一个键的隐式耦合）。
  /* 现在走 SSE：工单有变化（玩家提交 / 状态更新）即时推信号，还有 15 秒
     兜底信号。「自动刷新」开关保留 —— 关掉就只收信号不刷。 */
  var auto = WM.stream('feedback', {
    onEvent: function () {
      var el = document.getElementById('mc-fb-auto');
      if (el && !el.checked) return;
      L.refresh();
    }
  });
  var autoSwitch = document.getElementById('mc-fb-auto');
  if (autoSwitch) {
    autoSwitch.addEventListener('change', function () {
      WM.toast(this.checked ? '已开启自动刷新' : '已暂停自动刷新');
    });
  }

  reload();          // 首次加载也把 filter 带上，别依赖服务端的默认值
  loadBridge();
  loadForward();
})();
'''


def get_html() -> str:
    actions = (
        '<label class="row gap-2 text-sm muted" style="cursor:pointer">'
        '<span class="switch switch--sm"><input type="checkbox" id="mc-fb-auto" checked><i></i></span>'
        '自动刷新</label>'
        '<button class="btn btn--sm" id="mc-fb-refresh" type="button">'
        '<svg class="ic ic-13"><use href="/static/icons.svg#i-refresh"></use></svg>刷新</button>'
    )
    body = head("玩家反馈", "",
                actions)
    # 桥接参数：三个短字段并排一行，模板文本框独占一行（它要宽），
    # 保存按钮贴着右上角 —— 比原来「两列网格 + 一堆小字」清爽。
    body += (
        '<div class="card">'
        '<div class="card-head">'
        '<svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-sliders"></use></svg>'
        '<div class="grow" style="min-width:0"><h3>桥接参数</h3></div>'
        '<span class="badge" id="mc-bs-badge" style="margin-left:auto">–</span>'
        '</div>'
        '<div class="card-body">'
        '<div class="grid cols-3" style="gap:12px 16px">'
        '<div>'
        '<label class="text-sm" for="mc-bs-port">监听端口</label>'
        '<input class="input mt-1" id="mc-bs-port" type="text" inputmode="numeric" placeholder="24770">'
        '</div>'
        '<div>'
        '<label class="text-sm" for="mc-bs-host">监听地址</label>'
        '<input class="input mt-1" id="mc-bs-host" type="text" placeholder="0.0.0.0">'
        '</div>'
        '<div>'
        '<label class="text-sm" for="mc-bs-hb">心跳超时（秒）</label>'
        '<input class="input mt-1" id="mc-bs-hb" type="text" inputmode="numeric" placeholder="180">'
        '</div>'
        '</div>'
        '<div style="margin-top:14px">'
        '<label class="text-sm" for="mc-bs-tpl">反馈文本模板</label>'
        '<textarea class="input mt-1" id="mc-bs-tpl" rows="5" '
        'style="width:100%;font-family:monospace;resize:vertical"></textarea>'
        '</div>'
        '<div class="row" style="margin-top:12px;justify-content:flex-end">'
        '<button class="btn btn--primary btn--sm" id="mc-bs-save" type="button">'
        '<svg class="ic ic-13"><use href="/static/icons.svg#i-save"></use></svg>保存并重启桥'
        '</button>'
        '</div>'
        '</div></div>'
    )
    # 转发设置：从「系统设置」页整张搬过来（转发的群就是收玩家反馈用的），
    # 服务器上线/离线通知跟着一起搬。四个控件 + 保存按钮，布局与桥接参数卡一致。
    body += (
        '<div class="card">'
        '<div class="card-head">'
        '<svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-sliders"></use></svg>'
        '<div class="grow" style="min-width:0"><h3>转发设置</h3></div>'
        '</div>'
        '<div class="card-body">'
        '<div class="grid cols-2" style="gap:14px 16px">'
        '<div class="row between items-center">'
        '<span class="text-sm">转发到 QQ 群</span>'
        '<span class="switch shrink-0"><input type="checkbox" id="mc-fwd-enabled"><i></i></span>'
        '</div>'
        '<div>'
        '<label class="text-sm" for="mc-group">转发群号</label>'
        '<input class="input mt-1" id="mc-group" type="text" inputmode="numeric" placeholder="例如 123456789">'
        '</div>'
        '</div>'
        '<div class="grid cols-2" style="gap:14px 16px;margin-top:14px">'
        '<div class="row between items-center">'
        '<span class="text-sm">服务器上线通知</span>'
        '<span class="switch shrink-0"><input type="checkbox" id="mc-notify-online"><i></i></span>'
        '</div>'
        '<div class="row between items-center">'
        '<span class="text-sm">服务器离线通知</span>'
        '<span class="switch shrink-0"><input type="checkbox" id="mc-notify-offline"><i></i></span>'
        '</div>'
        '</div>'
        '<div class="row" style="margin-top:16px;justify-content:flex-end">'
        '<button class="btn btn--primary btn--sm" id="mc-fwd-save" type="button">'
        '<svg class="ic ic-13"><use href="/static/icons.svg#i-save"></use></svg>保存设置'
        '</button>'
        '</div>'
        '</div></div>'
    )
    body += card(
        "反馈列表", "", icon="ticket",
        actions=(
            seg([("pending", "待处理"), ("done", "已处理"), ("all", "全部")],
                "filter", "pending", box_id="mc-fb-filter")
            + '<span class="hint" id="mc-fb-hint" style="margin:0 6px"></span>'
            + '<button class="btn btn--sm btn--danger-ghost" id="mc-fb-clear" type="button">'
            + '<svg class="ic ic-13"><use href="/static/icons.svg#i-trash-o"></use></svg>清空已处理</button>'
        ),
        body='加载中…', body_id='mc-fb', tight=True,
        foot=' ',          # 占位：让 card() 别加 hidden，分页器要往里放
    )
    body = body.replace('<div class="card-foot"> </div>',
                        '<div class="card-foot" id="mc-fb-foot" hidden></div>')
    assert 'id="mc-fb-foot"' in body, '卡片脚没接上'
    return '<div id="mc-root">%s</div>\n<script>%s</script>' % (body, _JS)
