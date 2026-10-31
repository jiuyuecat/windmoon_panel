"""
远程命令页
==========

面板上给服务器发命令，看回显 —— 对应 EasyBot 的「远程命令」页。

页面分三块：**控制台**（标题右侧的下拉框选服务器 → 输入命令 → 回显）、
**在线玩家**（点名字填进「变量解析玩家」）、**群聊触发规则**（群里发
「关键词 + 空格 + 命令」→ 去掉关键词后原样下发到规则选的服务器）。下发与结果都写进
`server_console` 表，切走再回来还在。

群聊触发规则是后来加回来的：规则 = 关键词 + 若干目标服务器 + 权限档，
和「自定义命令」分开存、分开编辑。自定义命令负责文本 / PAPI / 多账号那套完整
引擎；这里的规则只做最直白的控制台命令转发。

控制台按「增量追加」更新：页面打开时拉一次历史，之后每 3 秒只问 `after_id`
之后的新记录；有新行就追加到末尾，不整块重绘，也不刷新服务器列表/在线玩家。
定时器与页面隐藏的清理自己登记在 `WM.onPageCleanup` 里，换页不会留下多个轮询。
"""

from ..kit import ICON_LG, JS_KIT, card, head

_JS = r'''
(function () {
  'use strict';
''' + JS_KIT + r'''
  var root = document.getElementById('mc-root');
  if (!root) return;

  var API = {
    opt:    '/api/mc/admin/console/options',
    rulesSave: '/api/mc/admin/console/rules/save',
    run:    '/api/mc/admin/console/run',
    hist:   '/api/mc/admin/console',
    clear:  '/api/mc/admin/console/clear',
    players:'/api/mc/admin/bridge/players'
  };

  /* 与「自定义命令」页同一套四档权限 */
  var PERM_OPTS = [
    { v: '0', label: '所有人' },
    { v: '3', label: '已绑定的用户' },
    { v: '1', label: '群主及群管理员' },
    { v: '2', label: '仅群主' }
  ];

  var S = { data: null, sid: '', lines: [], rules: [], sending: false };
  var cmdHistory = [];
  var histIdx = -1;

  function servers() { return (S.data && S.data.servers) || []; }
  function onlineIds() { return (S.data && S.data.online) || []; }
  function isOnline(id) { return onlineIds().indexOf(String(id)) >= 0; }
  function nameOf(id) {
    var hit = String(id);
    servers().forEach(function (s) { if (String(s.id) === String(id)) hit = s.name; });
    return hit;
  }

  /* ---------------- 服务器下拉框 ---------------- */

  function paintServers() {
    var sel = document.getElementById('mc-con-srv');
    if (!sel) return;
    var list = servers();
    if (!list.length) {
      sel.innerHTML = '<option value="">还没有服务器</option>';
      sel.disabled = true;
      return;
    }
    sel.disabled = false;
    sel.innerHTML = list.map(function (s) {
      return '<option value="' + K.esc(s.id) + '">' +
        (isOnline(s.id) ? '● ' : '○ ') + K.esc(s.name) + '</option>';
    }).join('');
    if (!S.sid) {
      var first = list.filter(function (s) { return isOnline(s.id); })[0] || list[0];
      S.sid = String(first.id);
    }
    sel.value = S.sid;
  }

  document.getElementById('mc-con-srv').addEventListener('change', function () {
    S.sid = this.value;
    load(true);
    loadPlayers();
  });

  /* ---------------- 控制台 ---------------- */

  function lineHtml(l) {
    var out = l.kind === 'out';
    return '<div class="mono text-xs" style="padding:2px 0;display:flex;gap:8px">' +
      '<span class="muted shrink-0" style="width:66px">' + K.esc(K.ts(l.time, true).slice(11)) + '</span>' +
      '<span class="shrink-0" style="width:14px;color:' + (out ? 'var(--success)' : 'var(--primary)') + '">' +
        (out ? '&lt;' : '&gt;') + '</span>' +
      '<span class="shrink-0 muted" style="width:52px">' + K.esc(l.operator || '-') + '</span>' +
      '<span style="white-space:pre-wrap;word-break:break-all" class="grow">' +
        K.esc(l.content || '') + '</span></div>';
  }

  function paintOut(keepScroll) {
    var box = document.getElementById('mc-con-out');
    if (!S.lines.length) {
      WM.emptyInto(box, '还没有记录',
        '在下面输入一条命令，比如 list —— 结果会出现在这里。', 'terminal');
      return;
    }
    var nearBottom = box.scrollTop + box.clientHeight >= box.scrollHeight - 40;
    box.innerHTML = S.lines.map(lineHtml).join('');
    if (!keepScroll || nearBottom) box.scrollTop = box.scrollHeight;
  }

  function lastId() {
    return S.lines.length ? (Number(S.lines[S.lines.length - 1].id) || 0) : 0;
  }

  /* afterId > 0 时只取新行并追加；否则整块重画（打开页面 / 切换服务器 / 清空后） */
  function load(showLoading, afterId) {
    var box = document.getElementById('mc-con-out');
    if (!box) return Promise.resolve();
    if (showLoading && !S.lines.length) WM.loadingInto(box, '读取历史…');
    var sid = S.sid;
    var params = { server_id: sid, limit: 300 };
    if (afterId) params.after_id = afterId;
    return K.get(API.hist, params).then(function (res) {
      if (!K.page()) return;
      if (!res.ok) { WM.errorInto(box, res.message); return; }
      var lines = (res.data || {}).lines || [];
      if (!afterId) {
        S.lines = lines;
        paintOut(!showLoading);
        return;
      }
      // 请求期间用户可能切了服务器，旧服务器的行不能追加到新视图里
      if (S.sid !== sid || !lines.length) return;
      appendLines(lines);
    });
  }

  function appendLines(lines) {
    var box = document.getElementById('mc-con-out');
    if (!box) return;
    var nearBottom = box.scrollTop + box.clientHeight >= box.scrollHeight - 40;
    if (!S.lines.length) box.innerHTML = '';       // 去掉空态占位
    lines.forEach(function (l) {
      var tmp = document.createElement('div');
      tmp.innerHTML = lineHtml(l);
      box.appendChild(tmp.firstElementChild);
      S.lines.push(l);
    });
    // 只保留最近 300 条，页面开很久也不会越堆越长
    while (S.lines.length > 300) {
      S.lines.shift();
      if (box.firstElementChild) box.removeChild(box.firstElementChild);
    }
    if (nearBottom) box.scrollTop = box.scrollHeight;
  }

  function send() {
    var input = document.getElementById('mc-con-in');
    var command = (input.value || '').trim();
    if (!command) { input.focus(); return; }
    if (!S.sid) { WM.toast('先在「控制台」右边选一台服务器', 'danger'); return; }
    if (S.sending) return;
    S.sending = true;

    var body = {
      server_ids: [S.sid],
      command: command,
      player: (document.getElementById('mc-con-player').value || '').trim(),
      operator: '面板'
    };
    K.post(API.run, body).then(function (res) {
      if (!res.ok) {
        WM.toast(res.message || '下发失败', 'danger');
        // 拿得到部分结果（某几台下发过）就把回显追加出来，别让用户以为什么都没发生
        if (((res.data || {}).results || []).length) load(false, lastId());
        return;
      }
      cmdHistory.push(command);
      histIdx = cmdHistory.length;
      input.value = '';
      load(false, lastId());
    }).catch(function (err) {
      WM.toast((err && err.message) || '下发失败', 'danger');
    }).then(function () { S.sending = false; });
  }

  document.getElementById('mc-con-send').addEventListener('click', send);
  var input = document.getElementById('mc-con-in');
  input.addEventListener('keydown', function (e) {
    if (e.key === 'Enter') { send(); return; }
    // 上下键翻历史命令（和终端一样）
    if (e.key === 'ArrowUp' && cmdHistory.length) {
      histIdx = Math.max(0, histIdx - 1);
      input.value = cmdHistory[histIdx] || '';
      e.preventDefault();
    } else if (e.key === 'ArrowDown' && cmdHistory.length) {
      histIdx = Math.min(cmdHistory.length, histIdx + 1);
      input.value = cmdHistory[histIdx] || '';
      e.preventDefault();
    }
  });

  document.getElementById('mc-con-clear').addEventListener('click', function () {
    var label = S.sid ? ('「' + nameOf(S.sid) + '」的') : '全部服务器的';
    K.confirm({
      title: '清空控制台历史',
      body: '会删掉' + label + '命令记录（只看历史，不影响服务器上正在跑的东西）。',
      okText: '清空'
    }).then(function (yes) {
      if (!yes) return;
      K.post(API.clear, { server_id: S.sid })
        .then(function (res) {
          WM.toast(res.message, res.ok ? 'ok' : 'danger');
          if (res.ok) load(true);
        });
    });
  });

  /* ---------------- 在线玩家：点了就填进「变量解析玩家」 ---------------- */

  function loadPlayers() {
    var box = document.getElementById('mc-con-players');
    if (!S.sid) {
      box.innerHTML = '<p class="hint">先在「控制台」右边选一台服务器</p>';
      return;
    }
    // 先看这台在不在线：不在线后端会回 400，浏览器控制台就记一条红色报错
    // （这函数在换页时会跑，看着就像页面坏了）。这里拦下来给一句人话，请求都不用发。
    if (!isOnline(S.sid)) {
      box.innerHTML = '<p class="hint">这台服务器不在线，连上之后这里会显示它的在线玩家</p>';
      return;
    }
    WM.loadingInto(box, '查询中…');
    K.get(API.players, { server_id: S.sid }).then(function (res) {
      if (!K.page()) return;
      if (!res.ok) {
        box.innerHTML = '<p class="hint">' + K.esc(res.message) + '</p>';
        return;
      }
      var list = (res.data || {}).players || [];
      if (!list.length) { box.innerHTML = '<p class="hint">这台服务器上没人</p>'; return; }
      box.innerHTML = list.map(function (p) {
        var name = p.player_name || p.name || '';
        return '<button class="btn btn--sm" data-player="' + K.esc(name) + '" type="button">' +
          K.esc(name) + '</button>';
      }).join(' ');
    });
  }

  root.addEventListener('click', function (e) {
    var btn = e.target.closest('[data-player]');
    if (!btn) return;
    document.getElementById('mc-con-player').value = btn.dataset.player;
    WM.toast('命令里的 %变量% 将按「' + btn.dataset.player + '」解析', 'info');
  });

  /* ---------------- 群聊触发规则 ---------------- */

  function rulesBox() { return document.getElementById('mc-rules'); }

  function ruleHtml(rule, idx) {
    var has = (rule.servers || []).map(String);
    var chips = has.map(function (sid) {
      return '<span class="chip" data-srv-id="' + K.esc(sid) + '">' + K.esc(nameOf(sid)) +
        '<button type="button" data-unsrv="' + K.esc(sid) + '" title="移除这个服务器">&times;</button></span>';
    }).join('');
    var rest = servers().filter(function (s) { return has.indexOf(String(s.id)) < 0; });
    var addSel = '<select class="select select--sm" data-addsrv style="width:auto;max-width:180px">' +
      '<option value="">+ 添加服务器</option>' +
      rest.map(function (s) {
        return '<option value="' + K.esc(s.id) + '">' + K.esc(s.name) + '</option>';
      }).join('') + '</select>';
    var perm = String(rule.permission == null ? 1 : rule.permission);
    var perms = PERM_OPTS.map(function (o) {
      return '<option value="' + o.v + '"' + (o.v === perm ? ' selected' : '') + '>' +
        K.esc(o.label) + '</option>';
    }).join('');

    return '<div class="card" style="box-shadow:none;margin-bottom:10px" data-rule="' + idx + '">' +
      '<div class="card-body tight">' +
        '<div class="row gap-2 items-center wrap">' +
          '<input class="input grow" data-k="keyword" value="' + K.esc(rule.keyword || '') + '" ' +
            'placeholder="关键词，例如：原版服命令" title="群里发送：关键词 + 空格 + 命令" ' +
            'style="min-width:180px">' +
          '<select class="select select--sm" data-k="permission" style="width:auto">' + perms + '</select>' +
          '<button class="btn btn--sm btn--danger-ghost shrink-0" data-del-rule type="button" ' +
            'title="删除这条规则">' + K.icon('trash-o') + '</button>' +
        '</div>' +
        '<div class="row gap-1 wrap items-center" style="margin-top:8px">' +
          '<span class="hint shrink-0">服务器</span>' + chips + addSel +
        '</div>' +
      '</div></div>';
  }

  function paintRules() {
    var box = rulesBox();
    if (!box) return;
    if (!S.rules.length) {
      box.innerHTML = '<p class="text-sm muted" style="margin:0">还没有规则</p>';
      return;
    }
    box.innerHTML = S.rules.map(ruleHtml).join('');
  }

  /* 以 DOM 为准收规则：用户可能刚改完还没保存 */
  function collectRules() {
    var box = rulesBox();
    if (!box) return;
    var rows = box.querySelectorAll('[data-rule]');
    var out = [];
    Array.prototype.forEach.call(rows, function (row) {
      var idx = Number(row.dataset.rule);
      var base = S.rules[idx] || {};
      var kwEl = row.querySelector('[data-k="keyword"]');
      var permEl = row.querySelector('[data-k="permission"]');
      var servers_ = Array.prototype.map.call(row.querySelectorAll('[data-srv-id]'), function (chip) {
        return chip.dataset.srvId;
      });
      out.push({
        id: base.id || '',
        keyword: (kwEl.value || '').trim(),
        servers: servers_,
        permission: Number(permEl.value || 0)
      });
    });
    S.rules = out;
  }

  function addRule() {
    collectRules();
    S.rules.push({ id: '', keyword: '', servers: [], permission: 1 });
    paintRules();
    var rows = rulesBox() ? rulesBox().querySelectorAll('[data-rule]') : [];
    var last = rows.length ? rows[rows.length - 1].querySelector('[data-k="keyword"]') : null;
    if (last) last.focus();
  }

  if (rulesBox()) {
    rulesBox().addEventListener('click', function (e) {
      var del = e.target.closest('[data-del-rule]');
      if (del) {
        var delRow = del.closest('[data-rule]');
        collectRules();
        S.rules.splice(Number(delRow.dataset.rule), 1);
        paintRules();
        return;
      }
      var rm = e.target.closest('[data-unsrv]');
      if (!rm) return;
      var row = rm.closest('[data-rule]');
      var idx = Number(row.dataset.rule);
      collectRules();
      S.rules[idx].servers = (S.rules[idx].servers || []).filter(function (sid) {
        return String(sid) !== String(rm.dataset.unsrv);
      });
      paintRules();
    });

    rulesBox().addEventListener('change', function (e) {
      var sel = e.target.closest('[data-addsrv]');
      if (!sel || !sel.value) return;
      var row = sel.closest('[data-rule]');
      var idx = Number(row.dataset.rule);
      collectRules();
      S.rules[idx].servers = S.rules[idx].servers || [];
      if (S.rules[idx].servers.indexOf(sel.value) < 0) S.rules[idx].servers.push(sel.value);
      paintRules();
    });
  }

  var addRuleBtn = document.getElementById('mc-rule-add');
  if (addRuleBtn) addRuleBtn.addEventListener('click', addRule);
  var saveRuleBtn = document.getElementById('mc-rule-save');
  if (saveRuleBtn) saveRuleBtn.addEventListener('click', function () {
    var btn = this;
    collectRules();
    K.run(btn, function () {
      return K.post(API.rulesSave, { rules: S.rules }).then(function (res) {
        if (!res.ok) { WM.toast(res.message || '保存失败', 'danger'); return; }
        S.rules = ((res.data || {}).rules) || [];
        paintRules();
        WM.toast(res.message || '已保存', 'ok');
      });
    });
  });

  /* ---------------- 增量刷新与清理 ---------------- */

  // 每 3 秒只问「比最后一条更新的记录」，有新行就追加；页面隐藏 / 开着弹窗时跳过。
  // 换页时由 WM.onPageCleanup 统一清掉，来回切不会留下多个定时器。
  var pollTimer = setInterval(function () {
    if (document.hidden) return;
    if (document.querySelector('.overlay')) return;
    if (!document.getElementById('mc-con-out')) return;
    load(false, lastId());
  }, 3000);
  WM.onPageCleanup(function () { clearInterval(pollTimer); });

  K.get(API.opt).then(function (res) {
    if (!K.page()) return;
    if (!res.ok) { WM.errorInto(document.getElementById('mc-con-out'), res.message); return; }
    S.data = res.data || {};
    S.rules = S.data.rules || [];
    paintServers();
    paintRules();
    load(true);
    loadPlayers();
  });
})();
'''


def get_html() -> str:
    body = head("远程命令", "")
    # 控制台：服务器选择下拉框就放在标题右侧（标题行里，不再单占一张卡片）
    console = (
        '<div class="card">'
        '<div class="card-head">' + ICON_LG("terminal") +
        '<div class="grow row gap-2" style="min-width:0">'
        '<h3 style="white-space:nowrap">控制台</h3>'
        '<select class="select select--sm" id="mc-con-srv" '
        'style="width:auto;min-width:150px;max-width:230px"></select>'
        '</div>'
        '<div class="actions">'
        '<button class="btn btn--sm btn--danger-ghost" id="mc-con-clear" type="button">'
        '<svg class="ic ic-13"><use href="/static/icons.svg#i-trash-o"></use></svg>清空</button>'
        '</div></div>'
        '<div class="card-body">'
        '<div id="mc-con-out" class="mono text-xs" style="height:420px;overflow:auto;'
        'background:var(--surface-2);border-radius:8px;padding:10px"></div>'
        '<div class="row gap-2" style="margin-top:10px">'
        '<input class="input mono grow" id="mc-con-in" placeholder="输入命令，例如：list">'
        '<input class="input" id="mc-con-player" placeholder="变量用谁解析（选填）" style="width:180px">'
        '<button class="btn btn--primary" id="mc-con-send" type="button">发送</button>'
        '</div></div></div>'
    )
    players = card(
        "在线玩家", "",
        icon="users", tight=True,
        body='<div id="mc-con-players" class="card-body">—</div>',
    )
    body += ('<div class="grid" style="grid-template-columns:minmax(0,2fr) '
             'minmax(280px,1fr);gap:16px">'
             '<div>%s</div><div>%s</div></div>' % (console, players))
    rules = card(
        "群聊触发规则", "",
        icon="list",
        actions=(
            '<button class="btn btn--sm" id="mc-rule-add" type="button">+ 添加规则</button>'
            '<button class="btn btn--sm btn--primary" id="mc-rule-save" type="button">保存</button>'
        ),
        body='<div id="mc-rules"></div>',
    )
    body += '<div style="margin-top:16px">%s</div>' % rules
    return '<div id="mc-root">%s</div>\n<script>%s</script>' % (body, _JS)
