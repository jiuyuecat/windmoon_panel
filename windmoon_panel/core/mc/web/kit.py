"""
mc_console 页面公共件：页头 HTML + 前端小工具集（JS）
=====================================================

mc_console 这轮要写十几个页面，全都是「列表 + 搜索 + 分页 + 详情弹窗 + 设置表单」
这几种形状。逐页重写一遍 JS 会有十几份几乎相同的分页逻辑，改一处漏三处，所以
公共部分集中放这里，页面只管描述自己的字段和行长什么样。

JS 里所有东西都挂在 `K` 上（`K.get` / `K.list` / `K.formModal` …），`K.esc` 就是
面板的 `WM.esc`。各页面外面统一包一层 IIFE，用 `K` 前先 `K.page()` 确认页面还活着。

**K 的实现已经不在本文件里了**：它并进了外壳的
`core/static/js/windmoon.js`（`WM.kit()`），外壳页只加载一次、浏览器能缓存。
以前那段 14.7KB 的 `JS_KIT` 被十几个页面各自内联进 `<script>`，每切一页就重下
一遍，页面片段因此白白多出 70~110KB。现在页面里拼的 `JS_KIT` 只是下面这一句
兼容壳：在自己的 IIFE 里绑定一个 K。老的写法（`''' + JS_KIT + r'''`）不用改。
"""

# --------------------------------------------------------------------------
# 页头
# --------------------------------------------------------------------------

ICON = lambda name: ('<svg class="ic ic-13"><use href="/static/icons.svg#i-%s"></use></svg>' % name)
ICON_LG = lambda name, size=18: ('<svg class="ic ic-%d" style="color:var(--primary)"><use href="/static/icons.svg#i-%s"></use></svg>' % (size, name))


def head(title: str, desc: str, actions: str = "", title_extra: str = "") -> str:
    """页面顶部：标题 + 一句话说明 + 右侧动作按钮。描述为空时不输出空段落。

    `title_extra` 会插在 `<h1>` 里、标题文字后面 —— 页面想在大标题旁边挂
    一个状态徽章时用，不用为此另起一行。
    """
    desc_html = ('<p>%s</p>' % desc) if desc else ""
    return (
        '<div class="page-head"><div><h1>%s%s</h1>%s</div>'
        '<div class="actions">%s</div></div>' % (title, title_extra, desc_html, actions)
    )


def card(title: str, desc: str = "", body: str = "", *, icon: str = "cube",
         actions: str = "", foot: str = "", body_id: str = "", tight: bool = False,
         cls: str = "", title_id: str = "") -> str:
    """一张标准卡片。body 通常留空，由 JS 往里画。

    cls 追加到卡片的 class 上（"card card--stretch"）。`card--stretch` 让卡片
    变成竖向 flex：卡片头固定，body 吃掉剩下的高度 —— 用于「高度由旁边那列
    决定、里面的图要跟着撑满」的场合。

    `title_id` 给标题 `<h3>` 挂个 id —— 页面要在 JS 里改标题（比如把数量写进
    标题里）时用。
    """
    head_html = (
        '<div class="card-head">%s<div class="grow" style="min-width:0"><h3%s>%s</h3>%s</div>%s</div>'
        % (ICON_LG(icon), (' id="%s"' % title_id) if title_id else "", title,
           ('<p>%s</p>' % desc) if desc else "", actions)
    )
    body_html = '<div class="card-body%s"%s>%s</div>' % (
        " tight" if tight else "", (' id="%s"' % body_id) if body_id else "", body)
    foot_html = '<div class="card-foot"%s>%s</div>' % (
        "" if foot else " hidden", foot)
    return '<div class="card%s">%s%s%s</div>' % (
        (" " + cls) if cls else "", head_html, body_html, foot_html)


def search_box(input_id: str, placeholder: str = "搜索…", extra: str = "") -> str:
    """卡片头里的搜索框（带放大镜图标）。"""
    return (
        '<div class="search"><svg class="ic ic-13"><use href="/static/icons.svg#i-search"></use></svg>'
        '<input id="%s" type="search" placeholder="%s" autocomplete="off"></div>%s'
        % (input_id, placeholder, extra)
    )


def seg(items, name: str = "", on: str = "", box_id: str = "") -> str:
    """分段筛选按钮组。items = [(value, label), …]，on 是默认选中项。

    给了 `box_id` 就用一层 div 包起来 —— `K.segs(id, run)` 要按 id 挂监听，
    而 `.segmented` 本身有 role/aria 属性，再通吃一个 id 会跟 aria-label 混在一起。
    `name` 只用作 aria-label（读屏用途）。
    """
    if not on and items:
        on = items[0][0]
    btns = "".join(
        '<button type="button" class="%s" data-seg="%s">%s</button>'
        % ("on" if v == on else "", v, label)
        for v, label in items)
    html = ('<div class="segmented" role="group"%s>%s</div>'
            % ((' aria-label="%s"' % name) if name else "", btns))
    return ('<div id="%s">%s</div>' % (box_id, html)) if box_id else html


# --------------------------------------------------------------------------
# 前端工具集
# --------------------------------------------------------------------------

#: 页面脚本里拼的「公共件」：现在只是一句绑定。
#:
#: K 的实现（请求 / 格式化 / 列表控制器 / 表单弹窗 / 自动刷新定时器）在
#: core/static/js/windmoon.js 的 createKit() 里，外壳页加载一次 windmoon.js 就有了。
#: 页面仍然按老写法把 JS_KIT 拼进自己的 IIFE —— 拼出来就是一句
#: `var K = WM.kit();`：给本页一个新实例，并把本页的 #mc-root 存进实例里
#: （K.page() 靠比对它判断「页面还在不在」）。
#:
#: 为什么不直接挂一个全局 K：所有 MC 页面的根节点都叫 mc-root，全局的 K 分不清
#: 「换页了」和「还在本页」，旧页面的回调会去动新页面的 DOM。
#:
#: `WM.kit` 不存在只会在一种情况发生：外壳是升级前打开的（内存里还是旧版
#: windmoon.js），页面片段已经是新版。这时给个明确提示让用户刷新，别让人对着
#: 一页骨架猜。
JS_KIT = r"""
  /* K：mc_console 页面公共件，实现见 windmoon.js 的 createKit() */
  var K = WM.kit ? WM.kit() : null;
  if (!K) WM.toast('面板已更新，请刷新页面后继续', 'warn');
"""
