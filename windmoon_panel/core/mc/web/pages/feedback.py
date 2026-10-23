"""
玩家反馈页
==========

玩家在游戏里用 `/wm feedback` 提交的反馈。内部数据与接口仍叫「工单」
（`store.py` 的 tickets、`/api/mc/admin/ticket/*`）—— 那是历史名字，改数据层没必要；
**页面上**统一叫「玩家反馈」，因为它就是玩家反馈，不是客服工单。

从「MC 服务器」页拆出来的：那一页要塞服务器清单、密钥、在线状态、转发设置、桥接参数，
再叠一份反馈列表就太长了（而且反馈是天天要看的东西，值得自己一页）。

默认只看**待处理**的；处理完点一下「标记已处理」，没转发进群的可以「补发」。
"""

from ..kit import JS_KIT, card, head, seg

_JS = r'''
(function () {
  'use strict';
''' + JS_KIT + r'''
  var root = document.getElementById('mc-root');
  if (!root) return;

  var API = {
    list:     '/api/mc/admin/tickets',
    tUpdate:  '/api/mc/admin/ticket/update',
    tDelete:  '/api/mc/admin/ticket/delete',
    tForward: '/api/mc/admin/ticket/forward',
    tClear:   '/api/mc/admin/ticket/clear'
  };

  var filter = 'pending';
  var timer = null;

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

  /* ---------------- 自动刷新（页面隐藏时暂停） ---------------- */

  function startTimer() {
    stopTimer();
    var auto = document.getElementById('mc-fb-auto');
    if (auto && auto.checked) {
      timer = setInterval(function () {
        if (document.hidden) return;
        if (document.querySelector('.overlay')) return;    // 开着确认框时别刷
        L.refresh();
      }, 15000);
    }
  }
  function stopTimer() { if (timer) { clearInterval(timer); timer = null; } }

  var auto = document.getElementById('mc-fb-auto');
  if (auto) {
    auto.addEventListener('change', function () {
      if (this.checked) { startTimer(); WM.toast('已开启自动刷新'); }
      else { stopTimer(); WM.toast('已暂停自动刷新'); }
    });
  }

  function onVisibility() {
    if (document.hidden) stopTimer();
    else { L.refresh(); startTimer(); }
  }
  document.addEventListener('visibilitychange', onVisibility);

  // 本页会被反复注入（换页/重进）。旧定时器和 document 级监听器不会自己消失，
  // 必须显式清掉，否则来回切几次就会有好几个定时器同时在跑。
  if (window.__mcCleanup) window.__mcCleanup();
  window.__mcCleanup = WM.onPageCleanup(function () {
    stopTimer();
    document.removeEventListener('visibilitychange', onVisibility);
  });

  reload();          // 首次加载也把 filter 带上，别依赖服务端的默认值
  startTimer();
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
    body = head("玩家反馈", "玩家在游戏里用 /wm feedback 提交的反馈，处理完点一下「标记已处理」",
                actions)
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
