"""
分类总览页
==========

面板的侧边栏要求一级项自己也得有页面，所以每个分类都配一个总览页。
内容就是「这个分类下有哪些页」+ 几个关键数字 —— 点进来不至于看到一片空白，
也顺便成了最顺手的入口。

数字是异步拉的（`/api/mc/admin/options`），拉不到就显示 `–`：
总览页不该因为某个子系统没起来就打不开。
"""

from ..kit import JS_KIT, head  # noqa: F401

# 每个分类想显示的数字：key → (标签, db.stats() 里的键)
STAT_HINTS = {
    "mc_page_data": [("玩家", "players"), ("已绑定", "players_bound"),
                     ("社交账号", "socials"), ("群组", "groups")],
    "mc_page_bind": [("已绑定玩家", "players_bound"), ("待用验证码", "codes"),
                     ("社交账号", "socials")],
    "mc_page_core": [("群组", "groups"), ("已启用机器人", "groups_enabled"),
                     ("历史记录", "records")],
    "mc_page_soft": [("玩家", "players"), ("历史记录", "records")],
}

_JS = r'''
(function () {
  'use strict';
''' + JS_KIT + r'''
  var root = document.getElementById('mc-root');
  if (!root) return;

  /* 卡片点一下 = 点侧边栏里对应那一项。直接改 hash 也行，但那样侧边栏的
     高亮/展开要靠 hashchange 兜一圈；点侧边栏项是它本来的用法，最稳。 */
  root.addEventListener('click', function (e) {
    var card = e.target.closest('[data-page]');
    if (!card) return;
    e.preventDefault();
    var page = card.dataset.page;
    var link = document.querySelector('#sidebar-nav .nav-item[data-page="' + page + '"]');
    if (link) { link.click(); return; }
    location.hash = '#' + page;      // 侧边栏里没有（被布局隐藏了）时的兜底
  });

  K.get('/api/mc/admin/options').then(function (res) {
    if (!res.ok || !K.page()) return;
    var stats = (res.data || {}).stats || {};
    Array.prototype.forEach.call(root.querySelectorAll('[id^="mc-stat-"]'), function (el) {
      var v = stats[el.id.replace('mc-stat-', '')];
      if (v != null) el.textContent = v;
    });
  });
})();
'''


def get_html(node: dict) -> str:
    kids = node.get("children") or []
    stats = STAT_HINTS.get(node["page"]) or []

    cards = "".join(
        '<a class="card" href="#%s" data-page="%s" style="text-decoration:none">'
        '<div class="card-body">'
        '<div class="row gap-2 items-center">'
        '<svg class="ic ic-18" style="color:var(--primary)">'
        '<use href="/static/icons.svg#i-%s"></use></svg>'
        '<b>%s</b>'
        '<svg class="ic ic-13" style="margin-left:auto;opacity:.5">'
        '<use href="/static/icons.svg#i-chevron-right"></use></svg>'
        '</div>'
        '<p class="hint" style="margin:8px 0 0">%s</p>'
        '</div></a>'
        % (c["page"], c["page"], c["icon"].replace("fa-", "", 1),
           c["name"], c.get("desc") or "")
        for c in kids)

    stat_html = "".join(
        '<div class="card"><div class="card-body">'
        '<div class="text-xs muted">%s</div>'
        '<div class="bold" id="mc-stat-%s" style="font-size:22px;margin-top:4px">–</div>'
        '</div></div>' % (label, key)
        for label, key in stats)

    body = '<div class="page-head"><div><h1>%s</h1><p>%s</p></div></div>' % (
        node["name"], node.get("desc") or "")
    if stat_html:
        body += '<div class="grid cols-auto">%s</div>' % stat_html
    if cards:
        body += ('<div style="margin-top:%dpx">'
                 '<div class="grid cols-auto">%s</div></div>'
                 % (16 if stat_html else 0, cards))

    return '<div id="mc-root">%s</div>\n<script>%s</script>' % (body, _JS)
