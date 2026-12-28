"""
群组管理页
==========

面板认识的 QQ 群，以及每个群的入群欢迎语与退群事件。

**群是从 QQ 同步来的**，不是手填的：点「从 QQ 刷新」会调 OneBot 的
`get_group_list`，把机器人所在的群整批写进来（**新增的默认不启用**，见
`db.upsert_group`）。同步只更新名称、人数、头像 —— 启用开关、欢迎语是
管理员的决定，不能被一次刷新冲掉。

每行的按钮：

  - **启用**：面板是否在这个群工作。这是**群级白名单** —— 没启用的群、以及
    没同步进这个列表的群，绑定 / 自定义命令 / 群聊远程命令 / 图片模板关键词
    一律不响应（群服互通、欢迎语、退群事件有各自的开关，不受它管）。
    开着时按钮是绿色、字变「停用」，鼠标悬停变红 —— 提示再点一下就会关掉。
  - **退群事件 / 欢迎语**：弹窗里配置，配置过（开着或写了内容）按钮就是绿色。
    退群事件以前是独立页（3.9.5 起合并到这里）。

欢迎语支持 EasyBot 的那套占位符（`#at` 会 @ 新成员、`#image(路径)` 会发图），
从 EasyBot 迁过来的欢迎语原样可用；`#image` 的图片可以直接在弹窗里上传，
文件落在面板 data/mc/uploads/welcome/ 下（跟着数据目录走，更新面板不丢）。
"""

from ..kit import JS_KIT, card, head, search_box

_CSS = """
/* 群启用开关：开着 = 绿色，悬停 = 红（提醒再点一下就关）；配置类按钮绿色但不随悬停变色 */
.btn.mcg-on { background: var(--ok); border-color: var(--ok); color: #fff; }
.btn.mcg-on:hover { background: var(--danger); border-color: var(--danger); }
.btn.mcg-on.mcg-hold:hover { background: var(--ok); border-color: var(--ok); }
"""

_JS = r'''
(function () {
  'use strict';
''' + JS_KIT + r'''
  var root = document.getElementById('mc-root');
  if (!root) return;

  var API = {
    list:    '/api/mc/admin/groups',
    update:  '/api/mc/admin/groups/update',
    refresh: '/api/mc/admin/groups/refresh',
    upload:  '/api/mc/admin/groups/upload-image',
    quit:    '/api/mc/admin/quit',
    quitSave: '/api/mc/admin/quit/save',
    features: '/api/mc/admin/groups/features',
    featuresSave: '/api/mc/admin/groups/features/save'
  };

  var L = K.list({
    el: 'mc-groups', url: API.list, perPage: 500,
    loadingText: '正在读群列表…',
    empty: { title: '面板里还没有群', icon: 'sitemap',
             body: '点右上角「从 QQ 刷新」把机器人所在的群拉过来。' },
    row: function (g) {
      var welcome = (g.welcome || '').trim();
      var welOn = !!g.welcome_enabled && !!welcome;
      var quit = g.quit || {};
      var quitOn = !!(quit.send_quit_message || quit.social_account_unbind_on_exit ||
                      String(quit.message || '').trim());
      return '<div class="list-item" data-gid="' + K.esc(g.group_id) + '" style="align-items:flex-start">' +
        K.avatar(g.name || g.group_id, g.avatar, 40) +
        '<div class="grow" style="min-width:0">' +
          '<div class="row gap-2 items-center wrap">' +
            '<b class="text-sm">' + K.esc(g.name || '(未取到群名)') + '</b>' +
            '<code class="mono text-xs muted">' + K.esc(g.group_id) + '</code>' +
          '</div>' +
          '<div class="hint mt-1">' +
            (g.member_count
              ? (g.member_count + (g.max_member_count ? ' / ' + g.max_member_count : '') + ' 人')
              : '人数未知') +
            ' · 最后同步 ' + K.esc(K.ago(g.updated_at)) +
          '</div>' +
        '</div>' +
        '<div class="row gap-2 shrink-0">' +
          '<button class="btn btn--sm' + (g.enabled ? ' mcg-on' : '') + '" data-g="toggle" ' +
            'data-gid="' + K.esc(g.group_id) + '" type="button">' +
            (g.enabled ? '停用' : '启用') + '</button>' +
          /* 插件管理：这个群里要开哪些功能插件。群勾选统一收到这里，
             插件自己的页面不再各嵌一份（2026-11-16）。 */
          '<button class="btn btn--sm" data-g="plugins" ' +
            'data-gid="' + K.esc(g.group_id) + '" type="button">插件管理</button>' +
          '<button class="btn btn--sm' + (quitOn ? ' mcg-on mcg-hold' : '') + '" data-g="quit" ' +
            'data-gid="' + K.esc(g.group_id) + '" type="button">退群事件</button>' +
          '<button class="btn btn--sm' + (welOn ? ' mcg-on mcg-hold' : '') + '" data-g="welcome" ' +
            'data-gid="' + K.esc(g.group_id) + '" type="button">欢迎语</button>' +
        '</div>' +
      '</div>';
    },
    onData: function (d) {
      var qq = document.getElementById('mc-groups-qq');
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

  /* 插件管理弹窗：这个群里要开哪些功能插件。

     白名单本身按「功能」存在各插件 config.json 的 group_control 段里，
     但管理员是按群来配的 —— 这里列出**所有已注册的功能插件**，勾选后
     覆盖式写回（没勾的从该功能白名单里删掉这个群）。

     默认全关：新装的插件不会自动在群里开口，跟「空列表 = 全都不生效」
     的既有语义一致。 */
  function editPlugins(g) {
    K.get(API.features, { group_id: g.group_id }).then(function (res) {
      if (!res.ok) { WM.toast(res.message || '读取失败', 'danger'); return; }
      var feats = (res.data || {}).features || [];
      if (!feats.length) {
        WM.toast('还没有插件注册群聊控制', 'danger');
        return;
      }
      var body = '<div class="text-sm muted" style="margin-bottom:12px">' +
        '勾选要在这个群启用的功能。没勾的 = 不生效。</div>' +
        '<div style="display:flex;flex-direction:column;gap:2px">';
      for (var i = 0; i < feats.length; i++) {
        var f = feats[i];
        body +=
          '<label class="row between items-center" style="padding:10px 2px;cursor:pointer;' +
            (i ? 'border-top:1px solid var(--border)' : '') + '">' +
            '<span style="min-width:0">' +
              '<b class="text-sm">' + K.esc(f.title || f.feature) + '</b>' +
              '<span class="hint" style="margin-left:8px">' + K.esc(f.plugin) + '</span>' +
            '</span>' +
            '<span class="switch shrink-0"><input type="checkbox" data-feat="' +
              K.esc(f.feature) + '"' + (f.enabled ? ' checked' : '') + '><i></i></span>' +
          '</label>';
      }
      body += '</div>';

      // bodyHtml：HTML；功能名 / 插件名 / feature 标识上面都已 K.esc。标题里的群名
      // 由 WM.modal 自己转义（title 永远按文本处理）
      var m = WM.modal({
        title: '插件管理 · ' + (g.name || g.group_id),
        icon: 'puzzle-piece', bodyHtml: body, size: 'lg',
        footer: '<div class="flex gap-2">' +
                  '<button class="btn" data-x="cancel" type="button">取消</button>' +
                  '<button class="btn btn--primary" data-x="ok" type="button">保存</button>' +
                '</div>'
      });
      m.el.querySelector('[data-x="cancel"]').addEventListener('click', m.close);
      m.el.querySelector('[data-x="ok"]').addEventListener('click', function () {
        var picked = [];
        var boxes = m.el.querySelectorAll('[data-feat]');
        for (var j = 0; j < boxes.length; j++) {
          if (boxes[j].checked) picked.push(boxes[j].dataset.feat);
        }
        var btn = this;
        K.run(btn, function () {
          return K.post(API.featuresSave, { group_id: g.group_id, features: picked })
            .then(function (r) {
              WM.toast(r.message, r.ok ? 'ok' : 'danger');
              if (r.ok) m.close();
            });
        });
      });
    });
  }

  /* 欢迎语弹窗：开关 + 文本 + 上传图片（图片存进 data，自动插成 #image(路径)） */
  function editWelcome(g) {
    var m = K.formModal({
      title: '入群欢迎语 · ' + (g.name || g.group_id),
      icon: 'gift', size: '',
      intro: '有人加群时机器人发的第一条消息。可用占位符：' +
             '<code class="mono">#at</code> 会 @ 新成员；上传的图片会自动插成' +
             ' <code class="mono">#image(路径)</code>，也能手写。',
      fields: [
        { k: 'enabled', label: '启用欢迎语', type: 'switch',
          value: g.welcome_enabled !== false, hint: '关了就先不发，文字留着' },
        { k: 'welcome', label: '欢迎语', type: 'textarea', rows: 8,
          value: g.welcome || '',
          placeholder: '例如：#at 欢迎加入～\n有问题可以直接找管理反馈' },
        { k: 'upload', label: '上传图片', type: 'static',
          value: '<input type="file" id="mc-wel-file" accept=".png,.jpg,.jpeg,.gif,.webp" style="display:none">' +
                 '<button class="btn btn--sm" id="mc-wel-upload" type="button">上传图片</button>' +
                 ' <span class="hint" id="mc-wel-uphint">png / jpg / gif / webp，5MB 以内，' +
                 '传完自动在欢迎语末尾插一行 #image(路径)</span>' }
      ],
      onSubmit: function (v) {
        return K.post(API.update, { group_id: g.group_id, welcome: v.welcome,
                                    welcome_enabled: v.enabled })
          .then(function (res) {
            WM.toast(res.message, res.ok ? 'ok' : 'danger');
            if (res.ok) L.refresh();
            return res.ok;
          });
      }
    });
    var file = m.el.querySelector('#mc-wel-file');
    var upBtn = m.el.querySelector('#mc-wel-upload');
    var upHint = m.el.querySelector('#mc-wel-uphint');
    upBtn.addEventListener('click', function () { file.click(); });
    file.addEventListener('change', function () {
      var f = file.files && file.files[0];
      if (!f) return;
      var restore = WM.busy(upBtn, '上传中');
      var fd = new FormData();
      fd.append('file', f);
      WM.fetchJSON(API.upload, { method: 'POST', form: fd }).then(function (res) {
        restore();
        if (!res.ok) { WM.toast(res.message || '上传失败', 'danger'); return; }
        var ta = m.el.querySelector('[data-f="welcome"]');
        var tag = '#image(' + res.data.path + ')';
        ta.value = ta.value ? (ta.value.replace(/\s+$/, '') + '\n' + tag) : tag;
        upHint.textContent = '已上传 ' + res.data.name + '，欢迎语末尾已插入 #image';
        file.value = '';
      });
    });
    return m;
  }

  /* 退群事件弹窗：发消息 / 解绑 / 消息内容，配置存在 quit_options（按群） */
  function editQuit(g) {
    K.get(API.quit).then(function (res) {
      if (!res.ok) { WM.toast(res.message || '读取失败', 'danger'); return; }
      var groups = (res.data || {}).groups || [];
      var opt = {};
      groups.forEach(function (x) {
        if (String(x.group_id) === String(g.group_id)) opt = x;
      });
      K.formModal({
        title: '退群事件 · ' + (g.name || g.group_id),
        icon: 'sign-out', size: '',
        intro: '有人退出这个群时做什么。两条动作互相独立：发一条告别消息、' +
               '或把他名下的游戏账号全部解绑（可能是误退群，慎用）。',
        fields: [
          { k: 'send', label: '退群时发消息', type: 'switch',
            value: !!opt.send_quit_message, hint: '关闭则只记录，不发群消息' },
          { k: 'unbind', label: '退群时解绑', type: 'switch',
            value: !!opt.social_account_unbind_on_exit, hint: '把这人的玩家全部解绑' },
          { k: 'msg', label: '消息内容（占位符 #member_id #names #group_name）',
            type: 'textarea', rows: 4, value: opt.message || '',
            placeholder: '例如：#member_id 离开了，账号 #names 将自动解绑' }
        ],
        onSubmit: function (v) {
          return K.post(API.quitSave, { group_id: g.group_id,
            send_quit_message: v.send, social_account_unbind_on_exit: v.unbind,
            message: v.msg }).then(function (res) {
            WM.toast(res.message, res.ok ? 'ok' : 'danger');
            if (res.ok) L.refresh();
            return res.ok;
          });
        }
      });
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
    if (act === 'quit') { editQuit(g); return; }
    if (act === 'welcome') { editWelcome(g); return; }
    if (act === 'plugins') { editPlugins(g); return; }
  });
})();
'''


def get_html() -> str:
    body = head(
        "群组管理", "没启用的群不会响应绑定、命令和图片模板关键词",
        actions='<span class="badge" id="mc-groups-qq">–</span>'
                '<button class="btn btn--sm btn--primary" id="mc-groups-sync" type="button">'
                '<svg class="ic ic-13"><use href="/static/icons.svg#i-refresh"></use></svg>从 QQ 刷新</button>'
    )
    body += '<style>%s</style>' % _CSS
    body += card(
        "群列表", "",
        icon="sitemap",
        actions=search_box("mc-groups-q", "搜群名或群号…"),
        body_id="mc-groups", tight=True,
    )
    return '<div id="mc-root">%s</div>\n<script>%s</script>' % (body, _JS)
