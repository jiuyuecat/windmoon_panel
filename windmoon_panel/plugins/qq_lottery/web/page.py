# 彩票管理后台页面。
#
# 用普通字符串而不是 f-string：下面的 JS 里满是 {}，f-string 会把它当成占位符。

REWARD_NAMES = {
    "forbidden_pass": "一等奖 · 免死金牌",
    "bottle_vip": "二等奖 · 漂流瓶 VIP",
    "auto_like": "三等奖 · 自动点赞",
}


def get_html():
    return '''
<div class="page-head">
  <div>
    <h1>彩票管理</h1>
    <p>群彩票的开奖设置、期数与奖品发放</p>
  </div>
  <div class="actions">
    <button class="btn btn--sm" id="ql-refresh" type="button">
      <svg class="ic ic-13"><use href="/static/icons.svg#i-refresh"></use></svg>刷新
    </button>
    <button class="btn btn--sm btn--danger" id="ql-draw" type="button">
      <svg class="ic ic-13"><use href="/static/icons.svg#i-gift"></use></svg>立即开奖
    </button>
  </div>
</div>

<!-- 开关与参数 -->
<div class="card">
  <div class="card-head">
    <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-ticket"></use></svg>
    <div><h3>功能设置</h3><p id="ql-rule-hint">&nbsp;</p></div>
  </div>
  <div class="card-body">
    <div class="grid cols-2">
      <label class="switch-row" style="cursor:pointer">
        <span class="switch"><input type="checkbox" id="ql-enabled"><i></i></span>
        <span class="txt"><b>启用彩票</b><span>关闭后群里无法购票，已有的票保留</span></span>
      </label>
      <div class="field">
        <label for="ql-interval">开奖间隔（天）</label>
        <div class="flex gap-2">
          <input class="input" id="ql-interval" type="number" min="1" max="30" style="width:120px">
          <button class="btn" id="ql-interval-save" type="button">保存</button>
        </div>
      </div>
    </div>
  </div>
</div>

<!-- 群聊控制 -->
<div class="card">
  <div class="card-head">
    <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-users"></use></svg>
    <div><h3>启用的群</h3><p>未勾选任何群 = 彩票在所有群都不生效</p></div>
  </div>
  <div class="card-body"><div id="ql-gc"></div></div>
</div>

<!-- 本期 -->
<div class="card">
  <div class="card-head">
    <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-ticket"></use></svg>
    <div><h3>本期彩票</h3><p id="ql-round-hint">加载中…</p></div>
    <div class="actions">
      <button class="btn btn--sm" id="ql-set-nums" type="button">
        <svg class="ic ic-13"><use href="/static/icons.svg#i-pencil"></use></svg>预设开奖号码
      </button>
      <button class="btn btn--sm" id="ql-clear-nums" type="button">恢复随机</button>
    </div>
  </div>
  <div class="card-body">
    <div class="flex items-center gap-3 wrap">
      <span class="text-sm muted">开奖号码</span>
      <div class="flex gap-2" id="ql-nums"></div>
    </div>
  </div>
  <div id="ql-tickets" class="card-body tight" style="border-top:1px solid var(--border)"></div>
</div>

<!-- 奖品 -->
<div class="card">
  <div class="card-head">
    <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-gift"></use></svg>
    <div><h3>奖品发放记录</h3><p id="ql-reward-hint">加载中…</p></div>
  </div>
  <div id="ql-rewards" class="card-body tight"></div>
</div>

<!-- 今日活跃 -->
<div class="card" id="ql-msgcard">
  <div class="card-head">
    <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-bar-chart"></use></svg>
    <div><h3>今日消息计数</h3><p id="ql-msg-hint">达到门槛才能购票</p></div>
  </div>
  <div id="ql-msgcounts" class="card-body tight"></div>
</div>

<script>
(function () {
  'use strict';
  var API = '/qq_lottery/api/admin';
  var $ = function (id) { return document.getElementById(id); };
  var state = null;

  function post(path, body) {
    return WM.fetchJSON(API + path, { method: 'POST', body: body || {} });
  }

  /* ---------- 头部开关与参数 ---------- */

  function paintConfig(cfg) {
    $('ql-enabled').checked = !!cfg.enabled;
    $('ql-interval').value = cfg.draw_interval_days || 1;
    $('ql-rule-hint').textContent =
      '每 ' + (cfg.draw_interval_days || 1) + ' 天 ' + (cfg.draw_hour || 21) + ':00 开奖 · ' +
      cfg.num_count + ' 个号码（1-' + cfg.num_range + '）· ' +
      '发满 ' + cfg.msg_threshold + ' 条消息可购票';
  }

  /* ---------- 本期 ---------- */

  function ball(n, ghost) {
    return '<div class="ball' + (ghost ? ' ball--ghost' : '') + '">' +
           (n == null ? '?' : String(n).padStart(2, '0')) + '</div>';
  }

  function paintRound(d) {
    var cfg = d.config || {};
    var rnd = d.current_round;
    var count = cfg.num_count || 5;

    if (!rnd) {
      $('ql-round-hint').textContent = '当前没有在售期数';
      $('ql-nums').innerHTML = '';
      WM.emptyInto($('ql-tickets'), '没有在售的期数', '新的一期会在开奖后自动创建', 'ticket');
      return;
    }

    var tickets = rnd.tickets || [];
    $('ql-round-hint').textContent = rnd.drawn
      ? ('第 ' + rnd.id + ' 期 · 已开奖 · ' + tickets.length + ' 张彩票')
      : ('第 ' + rnd.id + ' 期 · 售票中 · ' + tickets.length + ' 张彩票');

    // 号码：已开奖显示开奖结果，未开奖显示预设，都没有就显示待定
    var nums = rnd.drawn_nums || rnd.forced_nums || null;
    var box = $('ql-nums');
    if (nums && nums.length) {
      box.innerHTML = nums.map(function (n) { return ball(n); }).join('') +
        (rnd.forced_nums && !rnd.drawn ? '<span class="badge badge--warn">预设</span>' : '');
    } else {
      box.innerHTML = Array.from({ length: count }, function () { return ball(null, true); }).join('') +
        '<span class="hint">未预设，到时随机</span>';
    }
    $('ql-clear-nums').disabled = !rnd.forced_nums || rnd.drawn;
    $('ql-set-nums').disabled = rnd.drawn;

    if (!tickets.length) {
      WM.emptyInto($('ql-tickets'), '本期还没有人买票', '', 'ticket');
      return;
    }
    $('ql-tickets').innerHTML = tickets.map(function (t) {
      var prize = t.prize ? '<span class="badge badge--ok">' + WM.esc(t.prize) + '</span>' : '';
      return `
        <div class="list-item">
          <div class="plugin-icon"><svg class="ic"><use href="/static/icons.svg#i-ticket"></use></svg></div>
          <div class="grow">
            <div class="title">QQ ${WM.esc(t.uid)}</div>
            <div class="desc">群 ${WM.esc(t.gid)} · ${WM.fmtTime(t.bought_at)}${t.matches ? ' · 中 ' + t.matches + ' 个' : ''}</div>
          </div>
          <div class="flex gap-2 wrap">${(t.nums || []).map(function (n) { return ball(n); }).join('')}</div>
          ${prize}
        </div>`;
    }).join('');
  }

  /* ---------- 奖品 ---------- */

  var TYPE_NAMES = {
    forbidden_pass: '一等奖 · 免死金牌',
    bottle_vip: '二等奖 · 漂流瓶 VIP',
    auto_like: '三等奖 · 自动点赞',
  };

  function paintRewards(list) {
    $('ql-reward-hint').textContent = list.length ? (list.length + ' 条记录') : '暂无记录';
    if (!list.length) {
      WM.emptyInto($('ql-rewards'), '还没有发放过奖品', '', 'gift');
      return;
    }
    $('ql-rewards').innerHTML = list.map(function (r) {
      var st = r.used_up ? '<span class="badge">已使用</span>'
             : r.active ? '<span class="badge badge--ok">有效</span>'
             : '<span class="badge badge--danger">已过期</span>';
      return `
        <div class="list-item">
          <div class="plugin-icon" style="background:var(--warn-soft);color:var(--warn)">
            <svg class="ic"><use href="/static/icons.svg#i-gift"></use></svg>
          </div>
          <div class="grow">
            <div class="title">${WM.esc(TYPE_NAMES[r.type] || r.type)}</div>
            <div class="desc">QQ ${WM.esc(r.uid)}${r.nickname ? '（' + WM.esc(r.nickname) + '）' : ''}
              · 发放于 ${WM.fmtTime(r.granted_at)}
              ${r.expires_at ? ' · 到期 ' + WM.fmtTime(r.expires_at) : ''}</div>
          </div>
          ${st}
          <button class="btn btn--sm btn--danger-ghost shrink-0" data-revoke="${r.idx}" type="button">撤销</button>
        </div>`;
    }).join('');
  }

  /* ---------- 今日计数 ---------- */

  var MSG_PREVIEW = 30;     // 默认只列前 30 名，更多的点「显示全部」展开
  var msgExpanded = false;

  function paintMsgCounts(counts, threshold) {
    var box = $('ql-msgcounts');
    var foot = $('ql-msgcount-foot');
    var all = Object.keys(counts || {}).map(function (uid) {
      return { uid: uid, count: counts[uid] };
    }).sort(function (a, b) { return b.count - a.count; });

    if (!all.length) {
      WM.emptyInto(box, '今天还没有人发消息', '', 'bar-chart');
      if (foot) foot.remove();
      $('ql-msg-hint').textContent = '达到门槛才能购票';
      return;
    }

    var rows = msgExpanded ? all : all.slice(0, MSG_PREVIEW);
    $('ql-msg-hint').textContent = all.length > MSG_PREVIEW && !msgExpanded
      ? '达到门槛才能购票 · 共 ' + all.length + ' 人，下面是前 ' + MSG_PREVIEW + ' 名'
      : '达到门槛才能购票 · 共 ' + all.length + ' 人';

    box.innerHTML = rows.map(function (r) {
      var pct = Math.min(100, Math.round(r.count / Math.max(1, threshold) * 100));
      return `
        <div class="list-item">
          <span class="badge shrink-0" style="min-width:56px;justify-content:center">QQ ${WM.esc(r.uid)}</span>
          <div class="grow">
            <div class="meter" style="margin-top:0"><i style="width:${pct}%"></i></div>
          </div>
          <b class="text-sm shrink-0">${r.count} 条</b>
          ${r.count >= threshold ? '<span class="badge badge--ok">可购票</span>'
                                 : '<span class="badge">差 ' + (threshold - r.count) + ' 条</span>'}
        </div>`;
    }).join('');

    // 人比一屏多时给个展开/收起，否则第 31 名之后的人永远看不到
    if (all.length <= MSG_PREVIEW) { if (foot) foot.remove(); return; }
    if (!foot) {
      foot = WM.el('div', 'card-foot');
      foot.id = 'ql-msgcount-foot';
    }
    $('ql-msgcard').appendChild(foot);      // 重复 append 同一个节点只是挪位置，安全
    foot.innerHTML = '';
    var btn = WM.el('button', 'btn btn--sm',
                    msgExpanded ? '收起' : '显示全部 ' + all.length + ' 人');
    btn.type = 'button';
    btn.addEventListener('click', function () {
      msgExpanded = !msgExpanded;
      paintMsgCounts(counts, threshold);
    });
    foot.appendChild(btn);
  }

  /* ---------- 拉取 ---------- */

  function load(showLoading) {
    if (showLoading) {
      WM.loadingInto($('ql-tickets'), '加载中...');
      WM.loadingInto($('ql-rewards'), '加载中...');
      WM.loadingInto($('ql-msgcounts'), '加载中...');
    }
    WM.fetchJSON(API).then(function (res) {
      if (!res.ok) {
        WM.errorInto($('ql-tickets'), res.message);
        return;
      }
      state = res.data;
      paintConfig(state.config || {});
      paintRound(state);
      paintRewards(state.rewards || []);
      paintMsgCounts(state.msg_counts || {}, (state.config || {}).msg_threshold || 1);
    });
  }

  /* ---------- 事件 ---------- */

  $('ql-enabled').addEventListener('change', function () {
    var on = this.checked;
    post('/toggle', { enabled: on }).then(function (res) {
      WM.toast(res.message || (res.ok ? '已切换' : '操作失败'), res.ok ? 'ok' : 'danger');
      load(false);
    });
  });

  $('ql-interval-save').addEventListener('click', function () {
    var days = parseInt($('ql-interval').value, 10);
    if (isNaN(days) || days < 1 || days > 30) { WM.toast('间隔要在 1-30 天之间', 'danger'); return; }
    post('/interval', { days: days }).then(function (res) {
      WM.toast(res.message || (res.ok ? '已保存' : '保存失败'), res.ok ? 'ok' : 'danger');
      load(false);
    });
  });

  $('ql-set-nums').addEventListener('click', function () {
    var cfg = (state && state.config) || {};
    var count = cfg.num_count || 5, range = cfg.num_range || 25;
    var cur = (state.current_round && state.current_round.forced_nums) || [];
    var inputs = '';
    for (var i = 0; i < count; i++) {
      inputs += '<input class="input ql-num" type="number" min="1" max="' + range + '" ' +
                'value="' + (cur[i] == null ? '' : cur[i]) + '" style="width:72px">';
    }
    var body = '<div class="field"><label>开奖号码（' + count + ' 个，范围 1-' + range + '，不能重复）</label>' +
               '<div class="flex gap-2 wrap">' + inputs + '</div>' +
               '<p class="hint">留空 = 保持随机。填了就会按期开出你指定的号码。</p></div>';

    var foot = WM.el('div', 'flex gap-2');
    var cancel = WM.el('button', 'btn', '取消'); cancel.type = 'button';
    var save = WM.el('button', 'btn btn--primary', '保存'); save.type = 'button';
    foot.appendChild(cancel); foot.appendChild(save);

    var m = WM.modal({ title: '预设开奖号码', icon: 'pencil', body: body, footer: foot,
                       onClose: function () {} });
    cancel.addEventListener('click', m.close);
    save.addEventListener('click', function () {
      var nums = [];
      var bad = false;
      m.el.querySelectorAll('.ql-num').forEach(function (inp) {
        if (!inp.value.trim()) return;
        var n = parseInt(inp.value, 10);
        if (isNaN(n) || n < 1 || n > range) { bad = true; return; }
        nums.push(n);
      });
      if (bad) { WM.toast('号码必须在 1-' + range + ' 之间', 'danger'); return; }
      if (nums.length && nums.length !== count) {
        WM.toast('要么全部留空，要么填满 ' + count + ' 个号码', 'danger');
        return;
      }
      var req = nums.length ? post('/set_nums', { nums: nums }) : post('/clear_nums');
      req.then(function (res) {
        WM.toast(res.message || (res.ok ? '已保存' : '保存失败'), res.ok ? 'ok' : 'danger');
        if (res.ok) { m.close(); load(false); }
      });
    });
  });

  $('ql-clear-nums').addEventListener('click', function () {
    post('/clear_nums').then(function (res) {
      WM.toast(res.message || (res.ok ? '已恢复随机' : '操作失败'), res.ok ? 'ok' : 'danger');
      if (res.ok) load(false);
    });
  });

  $('ql-draw').addEventListener('click', function () {
    WM.confirm({
      title: '立即开奖', danger: true, okText: '开奖',
      body: '会按当前号码开奖并把奖品发给中奖用户，同时开启新一期。确定继续？',
    }).then(function (yes) {
      if (!yes) return;
      var btn = $('ql-draw');
      var restore = WM.busy(btn, '开奖中...');
      post('/draw').then(function (res) {
        restore();
        if (!res.ok) { WM.toast(res.message || '开奖失败', 'danger'); return; }
        var nums = (res.data.drawn_nums || []).map(function (n) { return '[' + n + ']'; }).join(' ');
        WM.toast('开奖完成：' + nums);
        load(false);
      });
    });
  });

  $('ql-rewards').addEventListener('click', function (e) {
    var btn = e.target.closest('[data-revoke]');
    if (!btn) return;
    WM.confirm({
      title: '撤销奖品', danger: true, okText: '撤销',
      body: '确定撤销这条奖品发放记录？此操作不可恢复。',
    }).then(function (yes) {
      if (!yes) return;
      post('/delete_reward', { idx: parseInt(btn.dataset.revoke, 10) }).then(function (res) {
        WM.toast(res.message || (res.ok ? '已撤销' : '操作失败'), res.ok ? 'ok' : 'danger');
        if (res.ok) load(false);
      });
    });
  });

  $('ql-refresh').addEventListener('click', function () { load(true); WM.toast('已刷新'); });

  // 群聊控制：功能名 lottery，与插件注册的一致
  var gc = document.getElementById('ql-gc');
  if (gc) { gc.innerHTML = ''; WM.groupControl(gc, 'lottery'); }

  load(true);
})();
</script>
'''
