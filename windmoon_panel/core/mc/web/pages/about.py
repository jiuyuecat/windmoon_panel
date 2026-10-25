"""
软件信息页
==========

一眼看出面板装的是哪个版本、数据存在哪、有多少条。所有数字都是现查的。
桥 / QQ / 服务器的连接状态在各自的页面里看（仪表盘也有简报）。

顺带把**从 EasyBot 导入**放在这里 —— 它是一次性的维护动作，不该在侧边栏单开一项。
流程是两步：先「扫描」（只读，看看会导入多少条），确认无误再「执行导入」。
执行时默认**先备份**面板自己的库，83 万条历史记录默认不导（要导得勾上）。
"""

from ..kit import JS_KIT, card, head

_JS = r'''
(function () {
  'use strict';
''' + JS_KIT + r'''
  var root = document.getElementById('mc-root');
  if (!root) return;

  var API = {
    about:  '/api/mc/admin/about',
    scan:   '/api/mc/admin/migrate/scan',
    run:    '/api/mc/admin/migrate/run',
    status: '/api/mc/admin/migrate'
  };

  function dot(ok, onText, offText) {
    return ok
      ? '<span class="badge badge--ok"><i class="dot dot-live"></i>' + K.esc(onText) + '</span>'
      : '<span class="badge badge--danger"><i class="dot"></i>' + K.esc(offText) + '</span>';
  }

  function paint(d) {
    var panel = d.panel || {}, db = d.db || {}, counts = db.counts || {};

    /* 环境信息 */
    var files = (d.config_files || []).map(function (f) {
      return '<div class="row gap-2" style="padding:3px 0">' +
        '<span class="hint" style="min-width:80px">' + K.esc(f.name) + '</span>' +
        '<code class="mono text-xs" style="word-break:break-all">' + K.esc(f.path) + '</code></div>';
    }).join('');

    var env =
      '<div class="grid cols-2" style="gap:12px 24px">' +
        K.field('面板版本', panel.version) +
        K.field('Python', panel.python) +
        K.field('系统', panel.platform) +
        K.field('启动时间', K.ts(panel.started_at)) +
        K.field('数据库大小', counts.db_size != null ? fmtSize(counts.db_size) : '–') +
      '</div>' +
      '<h4 class="text-sm" style="margin:14px 0 6px">数据统计</h4>' +
      '<div class="grid cols-auto" style="gap:10px">' +
        chip('玩家', counts.players) + chip('已绑定', counts.players_bound) +
        chip('社交账号', counts.socials) + chip('群组', counts.groups) +
        chip('历史记录', counts.records) + chip('待用验证码', counts.codes) +
      '</div>' +
      '<h4 class="text-sm" style="margin:14px 0 6px">文件位置</h4>' + files;

    document.getElementById('mc-about-env').innerHTML = env;

    paintMigrate(d.migration || {});
  }

  function chip(label, v) {
    return '<div class="card" style="box-shadow:none"><div class="card-body" style="padding:10px">' +
      '<div class="text-xs muted">' + K.esc(label) + '</div>' +
      '<div class="bold" style="font-size:18px">' + (v == null ? '–' : v) + '</div>' +
    '</div></div>';
  }

  function fmtSize(n) {
    if (n == null) return '–';
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
    return (n / 1024 / 1024).toFixed(1) + ' MB';
  }

  /* ---------------- 导入 ---------------- */

  function paintMigrate(st) {
    var box = document.getElementById('mc-about-migrate');
    var counts = (st.counts || {});
    var head = st.migrated
      ? '<div class="row gap-2 items-center" style="margin-bottom:10px">' +
          '<span class="badge badge--ok">已导入过</span>' +
          '<span class="hint">' + K.esc(K.ts(st.migrated_at)) +
            (st.source ? ' · 来源 ' + K.esc(st.source) : '') + '</span>' +
        '</div>'
      : '<p class="hint" style="margin-bottom:10px">还没有从 EasyBot 导入过数据。' +
        '先点「扫描」看看会导入什么。</p>';

    box.innerHTML = head +
      '<div class="row gap-2 wrap items-center">' +
        '<button class="btn btn--sm btn--primary" id="mc-mig-scan" type="button">' +
          '<svg class="ic ic-13"><use href="/static/icons.svg#i-search"></use></svg>扫描</button>' +
        '<input class="input" id="mc-mig-path" style="flex:1;min-width:200px" ' +
          'placeholder="EasyBot 目录（留空自动找）" value="' + K.esc(st.source || '') + '">' +
      '</div>' +
      '<div id="mc-mig-result" style="margin-top:12px"></div>';
  }

  function scan() {
    var box = document.getElementById('mc-mig-result');
    var path = document.getElementById('mc-mig-path').value;
    WM.loadingInto(box, '正在扫描…');
    K.post(API.scan, { path: path }).then(function (res) {
      if (!res.ok) { WM.errorInto(box, res.message); return; }
      var d = res.data || {};
      var c = d.counts || {};
      box.innerHTML =
        '<div class="card" style="box-shadow:none"><div class="card-body">' +
          '<div class="row gap-2 items-center" style="margin-bottom:8px">' +
            '<span class="badge badge--ok">找到了</span>' +
            '<code class="mono text-xs" style="word-break:break-all">' + K.esc(d.db) + '</code>' +
          '</div>' +
          '<div class="grid cols-auto" style="gap:8px">' +
            chip('服务器', c.ServerInfo) + chip('社交账号', c.SocialAccount) +
            chip('玩家', c.Player) + chip('群组', c.Group) +
            chip('历史记录', c.PlayerRecords) +
          '</div>' +
          '<div class="row gap-2 items-center" style="margin-top:12px">' +
            '<label class="row gap-2 items-center text-sm" style="cursor:pointer">' +
              '<span class="switch switch--sm"><input type="checkbox" id="mc-mig-records"><i></i></span>' +
              '<span>连历史记录一起导（' + (c.PlayerRecords || 0) + ' 条，会慢）</span>' +
            '</label>' +
            '<button class="btn btn--sm btn--primary" id="mc-mig-run" type="button" ' +
              'style="margin-left:auto">开始导入</button>' +
          '</div>' +
        '</div></div>';
      document.getElementById('mc-mig-run').addEventListener('click', function () {
        runImport(document.getElementById('mc-mig-records').checked);
      });
    });
  }

  function runImport(withRecords) {
    var path = document.getElementById('mc-mig-path').value;
    var body = '把 EasyBot 的玩家、社交账号、群组和配置导入面板' +
      (withRecords ? '，并且连全部历史记录一起导' : '（历史记录不导）') +
      '。导入前会自动备份面板当前的数据库。这个操作可以重复执行，不会产生重复数据。';
    K.confirm({
      title: '确认导入', body: body, danger: false, okText: '开始导入'
    }).then(function (yes) {
      if (!yes) return;
      var box = document.getElementById('mc-mig-result');
      var btn = document.getElementById('mc-mig-run');
      WM.loadingInto(box, withRecords
        ? '正在导入（历史记录多，会久一点）…'
        : '正在导入…');
      K.post(API.run, { path: path, include_records: withRecords }).then(function (res) {
        if (!res.ok) { WM.errorInto(box, res.message); return; }
        var rep = res.data.report || {};
        var warn = (rep.warnings || []).length
          ? '<h4 class="text-sm" style="margin:12px 0 4px">需要留意的地方</h4>' +
            rep.warnings.map(function (w) {
              return '<div class="hint" style="padding:2px 0">· ' + K.esc(w) + '</div>';
            }).join('')
          : '';
        box.innerHTML =
          '<div class="card" style="box-shadow:none"><div class="card-body">' +
            '<div class="row gap-2 items-center" style="margin-bottom:8px">' +
              '<span class="badge badge--ok">导入完成</span>' +
              '<span class="text-sm">' + K.esc(res.message || '') + '</span></div>' +
            '<div class="grid cols-auto" style="gap:8px">' +
              chip('新建服务器', (rep.servers || {}).created) +
              chip('社交账号', rep.social_accounts) +
              chip('玩家', rep.players) +
              chip('群组', rep.groups) +
              (rep.records ? chip('历史记录', rep.records) : '') +
            '</div>' +
            (rep.backup ? '<p class="hint" style="margin-top:10px">导入前已备份到 ' +
              K.esc(rep.backup) + '</p>' : '') +
            warn +
          '</div></div>';
        WM.toast(res.message || '导入完成', 'ok');
        load();      // 刷新上面的统计
      });
    });
  }

  root.addEventListener('click', function (e) {
    if (e.target.closest('#mc-mig-scan')) scan();
  });

  /* ---------------- 主流程 ---------------- */

  function load() {
    K.get(API.about).then(function (res) {
      if (!res.ok) { WM.errorInto(document.getElementById('mc-about-env'), res.message); return; }
      paint(res.data || {});
    });
  }

  load();
})();
'''


def get_html() -> str:
    body = head("软件信息", "版本、数据统计，以及从 EasyBot 导入")
    body += card(
        "运行环境", "面板、核心模块与数据库",
        icon="info-circle", body_id="mc-about-env",
    )
    body += '<div style="margin-top:16px">' + card(
        "从 EasyBot 导入数据", "把老面板的玩家、社交账号、群组和配置搬过来",
        icon="download", body_id="mc-about-migrate",
    ) + '</div>'
    return '<div id="mc-root">%s</div>\n<script>%s</script>' % (body, _JS)
