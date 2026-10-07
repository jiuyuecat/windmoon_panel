import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# 薄聚合层：各后台页面已拆分到 pages/ 子包，这里 re-export 以保持
# main.py 的 `from web_pages import (...)` 接口不变。
from pages.forbidden_words import _get_forbidden_words_html
from pages.bottles import _get_bottles_html
from pages.quotes import _get_quotes_html
from pages.status import _get_status_html
from pages.penalty import _get_penalty_html

# 折叠面板的各节。icon 用 Font Awesome 的老名字，前端会映射到本地 SVG 精灵。
_SECTIONS = [
    ("forbidden_words", "违禁词管理", "关键词列表与智能检测配置", "ban"),
    ("bottles",         "漂流瓶管理", "查看与删除池中的漂流瓶",   "ship"),
    ("quotes",          "群语录管理", "查看与删除群语录记录",     "quote-left"),
    ("penalty",         "处罚记录",   "查看违禁词处罚历史",       "gavel"),
    ("status",          "QQBot 状态", "功能开关与熔断状态",       "heartbeat"),
]


def _get_management_html():
    """QQBot 管理主页 —— 把 5 个子页面折叠进一个页面。"""
    sections = "".join(
        f'''
      <div class="acc-item" data-feature="{key}">
        <button class="acc-head" type="button" aria-expanded="false">
          <svg class="ic"><use href="/static/icons.svg#i-{icon}"></use></svg>
          <div class="grow">
            <div class="bold text-sm">{title}</div>
            <div class="hint">{desc}</div>
          </div>
          <svg class="ic chev"><use href="/static/icons.svg#i-chevron-right"></use></svg>
        </button>
        <div class="acc-body"></div>
      </div>'''
        for key, title, desc, icon in _SECTIONS
    )

    return f'''
<div class="page-head">
  <div>
    <h1>QQBot 管理</h1>
    <p>违禁词、漂流瓶、群语录、处罚记录与运行状态</p>
  </div>
</div>

<!-- 群聊控制：实现由 WM.groupControl 提供，和其他插件页共用同一份 -->
<div class="card">
  <div class="card-head">
    <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-users"></use></svg>
    <div><h3>启用的群</h3><p>未勾选任何群 = QQBot 在所有群都不响应</p></div>
  </div>
  <div class="card-body"><div id="qb-gc"></div></div>
</div>

<div class="card">
  <div class="card-head">
    <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-sliders"></use></svg>
    <div><h3>功能管理</h3><p>点开任意一项展开，内容按需加载</p></div>
  </div>
  <div class="card-body">
    <div class="accordion">{sections}
    </div>
  </div>
</div>

<script>
(function () {{
    'use strict';

    // 群聊控制交给公共组件（这个页面是 AJAX 注入的，可能被注入多次，所以先清空）
    var gc = document.getElementById('qb-gc');
    if (gc && window.WM) {{ gc.innerHTML = ''; WM.groupControl(gc, 'qqbot'); }}

    var wrap = document.querySelector('.accordion');
    if (!wrap) return;

    var loaded = {{}};          // feature -> 是否已加载过内容

    wrap.addEventListener('click', function (e) {{
        var head = e.target.closest('.acc-head');
        if (!head) return;
        var item = head.parentElement;
        var body = item.querySelector('.acc-body');
        var feature = item.dataset.feature;

        if (item.classList.contains('open')) {{
            item.classList.remove('open');
            head.setAttribute('aria-expanded', 'false');
            body.innerHTML = '';
            delete loaded[feature];        // 收起后清掉，下次展开重新拉
            return;
        }}

        item.classList.add('open');
        head.setAttribute('aria-expanded', 'true');
        if (loaded[feature]) return;
        loaded[feature] = true;

        WM.loadingInto(body, '加载中...');
        fetch('/qqbot/api/page/' + encodeURIComponent(feature))
            .then(function (r) {{
                if (!r.ok) throw new Error('HTTP ' + r.status);
                return r.text();
            }})
            .then(function (html) {{
                body.innerHTML = html;
                // 注入的片段里带的 <script> 不会自动执行，要重建一遍
                body.querySelectorAll('script').forEach(function (old) {{
                    var s = document.createElement('script');
                    s.textContent = old.textContent;
                    old.parentNode.replaceChild(s, old);
                }});
            }})
            .catch(function (err) {{
                WM.errorInto(body, '加载失败：' + err.message);
                loaded[feature] = false;   // 失败要允许重试
            }});
    }});
}})();
</script>
'''
