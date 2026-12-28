"""
上线状况页（服务器数据栏目）
==========================

2026-11-15 从「玩家会话」页拆出来的：那页的卡片分两类 —— 跟着会话日历
选中的那天走的（区间洞察 / 世界时长 / 会话列表），和固定窗口、跟日历
无关的（当前玩家数 / 在线玩家峰值 / 近 7 天 / 活跃玩家 / 活跃概况）。
用户要求把后者单独成页，于是这五张卡搬到这里，就是 3.13.7 并进玩家会话页
的「在线活动」页基本原样复活，外加后来加的「活跃玩家（近 30 天）」卡。

**口径**：这一页所有卡片都是固定窗口，不跟任何日历选择变 ——
  当前玩家数 / 活跃玩家卡：近 30 天活跃指数（窗口口径见 db.ACTIVITY_WINDOW）
  在线玩家峰值：近 7 天按天分桶
  近 7 天卡：8 个磁贴全部近 7 天（`_last7` + numbers.playtime_per_player）
  活跃概况表：30 天 / 7 天 / 3 天 / 24 小时四档 + 变化列（对比期右上角切）

数据来自两个接口（都带 30 秒缓存）：
- `/api/mc/admin/stats/overview` —— 除活跃概况外的全部
- `/api/mc/admin/stats/activity?compare=N` —— 活跃概况表（对比期切换才单独请求）
"""

from ..kit import card, seg
from .skeleton import skel_chart, skel_rows, skel_table, skel_tiles
from .stats_common import SERVER_SELECT_HTML, common_js, page_head

_JS = r"""
(function () {
  'use strict';
""" + common_js() + r"""
  var root = document.getElementById('mc-root');
  if (!root) return;

  var state = { server: 'all', compare: '7' };

  /* 数据过期时给一句提示：面板还活着但桥上不来的时候，数字会一直是旧的。
     由 renderLast7 在画磁贴时顺带更新。 */
  function renderStale(n) {
    var note = document.getElementById('mc-ov-stale');
    if (!note) return;
    if (n && n.stale) {
      note.hidden = false;
      note.textContent = '最近一次上报是 ' + (fmtTime(n.last_ts) || '很久以前') +
        '，桥插件可能没连上，上面的数字是那一刻的。';
    } else {
      note.hidden = true;
    }
  }

  /* ---------------- 在线玩家峰值（柱状图） ----------------

     按天分桶固定近 7 天。柱状图比折线好读 —— 这图大部分时间只有十几个点，
     中间停机的空档会把线拉成长斜线；柱子一眼就能比高低。 */

  /* 「11.10（周二）」—— 峰值图 x 轴用这个格式。
     跟 common_js 的 dayLabel（「11-10」）不同：这里要多带星期几，一眼能看出
     哪天是周末。日期和星期用「.」和全角括号连成一行，不换行。 */
  var WEEK_CN = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
  function peakDayLabel(ts) {
    var d = new Date(Number(ts) * 1000);
    if (isNaN(d.getTime())) return '';
    return (d.getMonth() + 1) + '.' + pad2(d.getDate()) + '（' + WEEK_CN[d.getDay()] + '）';
  }

  function drawOnline(d) {
    var box = document.getElementById('mc-ov-players');
    if (!box) return;
    if (!scReady()) { noChart(box); return; }
    var rows = (d && d.series) || [];
    var labels = [], vals = [];
    for (var i = 0; i < rows.length; i++) {
      /* 后端把「那天没上报」的天也补成 0 了，带 no_data 标记 ——
         日期照常显示，「（暂未上报）」另起一行写在下面（用 \n + CSS 的
         pre-line 换行），让人分得清「0 人」和「没数据」，又不把日期挤走。
         柱子照样占位（高度 0），x 轴日期不会缺。 */
      var day = peakDayLabel(rows[i].ts);
      labels.push(rows[i].no_data ? (day + '\n（暂未上报）') : day);
      vals.push(Number(rows[i].players || 0));
    }
    /* 按天看一周只有 7 根柱子，默认 240 的高度会显得又矮又胖；190 更紧凑。
       labelWidth：标签「11.10（周二）」实测宽 70px，默认预算 62px 会让相邻
       标签互相压住（实测间距 68px < 70px）。取 70 是实测出来的下限：
       绘图区约 514px / 70 = 7.3 → 7 根柱子都有标签，间距 73px 刚好不撞。
       （写 74 会算出 6 个、少画一天；写 62 会重叠。） */
    SC.bars(box, {
      labels: labels,
      values: vals,
      unit: '人',
      height: 190,
      color: 'var(--primary)',
      yInt: true,
      labelWidth: 70
    });
  }

  /* ---------------- 当前玩家数（五档分组） ----------------
     横条列表比饼图好读 —— 五档的数值直接写在条尾，不用在扇形上估角度；
     分组名也不会被挤成竖排。 */

  /* 五档分组的显示名。接口的 `groups` 优先，没给就按契约写死。 */
  function groupLabels(d) {
    var g = (d && d.groups) || [];
    if (Object.prototype.toString.call(g) === '[object Array]' && g.length) return g;
    return ['不活跃', '偶尔上线', '经常上线', '活跃', '非常活跃'].slice();
  }

  function drawCurrent(d) {
    var box = document.getElementById('mc-ov-current');
    if (!box) return;
    var labels = groupLabels(d);
    var cur = (d && d.current) || {};
    /* 图上按「非常活跃 → 不活跃」排：越活跃越靠前，和图例顺序一致 */
    var order = [];
    for (var i = labels.length - 1; i >= 0; i--) order.push(i);

    var total = 0, ci;
    for (ci = 0; ci < labels.length; ci++) {
      var tv = cur[String(ci)];
      if (isNum(tv)) total += Number(tv);
    }
    var maxv = 0;
    for (ci = 0; ci < labels.length; ci++) {
      var mv = cur[String(ci)];
      if (isNum(mv) && Number(mv) > maxv) maxv = Number(mv);
    }
    var rowsHtml = '';
    for (ci = 0; ci < order.length; ci++) {
      var gi = order[ci];
      var v = cur[String(gi)];
      var n = isNum(v) ? Number(v) : 0;
      var pct = total ? (n / total * 100) : 0;
      var w = maxv ? (n / maxv * 100) : 0;
      rowsHtml +=
        '<div class="row items-center gap-2" style="flex:1">' +
          /* 标签右对齐：各种字数的标签到进度条的距离一样宽 */
          '<span class="text-sm" style="width:74px;flex:none;text-align:right">' +
            K.esc(String(labels[gi])) + '</span>' +
          '<span style="flex:1 1 auto;height:8px;border-radius:4px;background:var(--border);overflow:hidden">' +
            '<i style="display:block;height:100%;width:' + w.toFixed(1) + '%;background:' +
              groupColor(gi) + '"></i>' +
          '</span>' +
          /* 人数、百分比左对齐：位数不同的数字起点一样，条尾到数字的缝一样宽 */
          '<b class="text-sm" style="width:40px;flex:none;text-align:left">' + K.esc(f(n, 0)) + '</b>' +
          '<span class="hint" style="width:56px;flex:none;text-align:left">' +
            K.esc(pct.toFixed(1) + '%') + '</span>' +
        '</div>';
    }
    box.innerHTML = rowsHtml
      /* 行用 flex:1 均分卡体高度（卡是 card--stretch）：旁边「近 7 天」多高，
         进度条就把间距拉开填满，不留底部空带。 */
      ? ('<div style="flex:1;min-height:0;display:flex;flex-direction:column;padding:2px 0 4px">'
         + rowsHtml + '</div>')
      : emptyBox('还没有玩家');
  }

  /* ---------------- 近 7 天 ---------------- */

  /* 6 个磁贴（3×2），全部近 7 天口径：
     上线玩家数 / 会话数 / 挂机占比、新增玩家 / 首次进服平均时长 / 人均游戏时长。
     「留存率」「日均上线玩家数」「停机时长」2026-11-17 随磁贴一起删
     （留存率的口径有毛病 —— 首段落在窗口后半段的新玩家会被自动算成留存）。
     活跃指数那 4 个在下面的「活跃玩家（近 30 天）」卡。 */
  function renderLast7(o) {
    o = o || {};
    var d = o.last7 || {};
    var n = o.numbers || {};
    tiles('mc-ov-last7', [
      ['上线玩家数', K.esc(f(d.unique_players, 0, '人'))],
      ['会话数', K.esc(f(d.sessions, 0))],
      ['挂机占比', fmtPct(d.afk_pct)],
      ['新增玩家', K.esc(f(d.new_players, 0, '人'))],
      ['首次进服平均时长', K.esc(fmtSec(d.first_session_avg))],
      ['人均游戏时长', K.esc(fmtSec(n.playtime_per_player))]
    ]);
    renderStale(n);
  }

  /* ---------------- 活跃玩家（近 30 天） ---------------- */

  /* 6 个磁贴（3×2）。前两个 + 中间两个挂在活跃指数上，指数的公式
     （db.activity_index）需要足够长的样本窗口 —— 7 天窗口下低频玩家大概率
     一段会话都抓不到，指数直接归零；「新转活 / 活转不活」的语义本来就是
     跨周期的。窗口 = db.ACTIVITY_WINDOW（2026-11-16 起 30 天，原 21 天）。
     同时在线玩家数是此刻各服在线人数之和（numbers.online_now，live 值）；
     挂机占比用 afk_pct_30（后端按 30 天窗口算的），跟卡标题同一个口径。 */
  function renderActive(o) {
    o = o || {};
    var n = o.numbers || {};
    var t = o.trends || {};
    var gi = o.insights || {};
    tiles('mc-on-active', [
      ['活跃玩家', K.esc(f(n.regular_players, 0, '人'))],
      ['活跃玩家人均游戏时长', K.esc(fmtSec(t.regular_playtime_avg))],
      ['同时在线玩家数', K.esc(f(n.online_now, 0, '人'))],
      ['新玩家转为活跃玩家', K.esc(f(gi.new_to_regular, 0))],
      ['活跃玩家转为不活跃', K.esc(f(gi.regular_to_inactive, 0))],
      ['挂机占比', fmtPct(o.afk_pct_30)]
    ]);
  }

  /* ---------------- 活跃概况表（带变化列） ----------------
     四列固定口径（30 天 / 7 天 / 3 天 / 24 小时）+ 末尾「变化」列，比的是
     「近 N 天」和「紧挨着的上一个 N 天」（N 由右上角切换，1/3/7/30 天）。 */

  var BLOCK_ROWS = [
    { label: '上线玩家数',      key: 'unique_players',  fmt: function (v) { return f(v, 0); } },
    { label: '日均上线玩家数',  key: 'unique_per_day',  fmt: function (v) { return f(v, 1); } },
    { label: '新增玩家',      key: 'new_players',     fmt: function (v) { return f(v, 0); } },
    { label: '日均新增',      key: 'new_per_day',     fmt: function (v) { return f(v, 1); } },
    { label: '游戏时长',      key: 'playtime',        fmt: fmtSec },
    { label: '日均时长',      key: 'playtime_per_day', fmt: fmtSec },
    { label: '平均每次在线',      key: 'avg_session',     fmt: fmtSec },
    { label: '上线次数',        key: 'sessions',        fmt: function (v) { return f(v, 0); } },
    /* 2026-12-04：窗口内同一时刻的最大在线人数（分钟级采样，多服按同一分钟
       求和）。和上面那张「在线玩家峰值」柱状图不是一回事 —— 那张是近 7 天
       每天一根柱子，这里是当前窗口的峰值。 */
    { label: '在线玩家峰值',    key: 'peak_players',    fmt: function (v) { return f(v, 0); },
      hint: '窗口内同一时刻的最大在线人数' }
  ];

  /* 四列固定口径。3 天列是 3.13.7 加的（放在 7 天和 24 小时中间 ——
     7 天到 24 小时跨度太大，中间插一档更好看趋势）。 */
  var BLOCK_COLS = [['30d', '30 天'], ['7d', '7 天'], ['3d', '3 天'], ['24h', '24 小时']];

  /* 变化列的格式：秒要显示成「-1小时47分钟」而不是 -327531 */
  function blockDelta(r, cur, prev) {
    var c = cur ? cur[r.key] : null;
    var p = prev ? prev[r.key] : null;
    if (!isNum(c) || !isNum(p)) return '<span class="muted">–</span>';
    var d = Number(c) - Number(p);
    if (d === 0) return '<span class="muted">持平</span>';
    var up = d > 0;
    var color = up ? 'var(--ok)' : 'var(--danger)';
    var text;
    if (r.key === 'playtime' || r.key === 'playtime_per_day' || r.key === 'avg_session') {
      text = fmtSecSigned(d);
    } else {
      text = (up ? '+' : '') + f(d, r.key === 'unique_per_day' || r.key === 'new_per_day' ? 1 : 0);
    }
    var pct = p ? '（' + (up ? '+' : '') + f((c - p) * 100 / p, 1) + '%）' : '';
    return '<span style="color:' + color + '">' + K.esc(text) + K.esc(pct) + '</span>';
  }

  function renderBlocks(d) {
    var box = document.getElementById('mc-av-blocks');
    if (!box) return;
    d = d || {};
    var numbers = d.numbers || {};
    var cur = d.compare_block || {};
    var prev = d.prev_block || {};
    var days = d.compare_days || 7;

    var headHtml = '<tr><th>指标</th>' + BLOCK_COLS.map(function (c) {
      return '<th>' + K.esc(c[1]) + '</th>';
    }).join('') + '<th>变化（对比前 ' + days + ' 天）</th></tr>';
    var bodyHtml = BLOCK_ROWS.map(function (r) {
      var label = r.hint
        ? '<div>' + K.esc(r.label) + '</div>' +
          '<div class="muted text-xs">' + K.esc(r.hint) + '</div>'
        : K.esc(r.label);
      return '<tr><td>' + label + '</td>' + BLOCK_COLS.map(function (c) {
        var block = numbers[c[0]] || {};
        return '<td>' + K.esc(r.fmt(block[r.key])) + '</td>';
      }).join('') + '<td>' + blockDelta(r, cur, prev) + '</td></tr>';
    }).join('');
    /* 列宽比例写死（配合 .av-table 的 table-layout:fixed）：
       指标 17% + 四列数据各 13%（共 52%）+ 变化列 31%
       （变化列内容最长：「+3天11小时（+1629.6%）」）。切对比期只换数字。 */
    box.innerHTML = '<div class="table-wrap"><table class="table av-table">' +
      '<colgroup><col style="width:17%"><col style="width:13%"><col style="width:13%">' +
      '<col style="width:13%"><col style="width:13%"><col style="width:31%"></colgroup>' +
      '<thead>' + headHtml + '</thead><tbody>' + bodyHtml + '</tbody></table></div>';
  }

  /* ================= 取数 ================= */

  /* 统一的失败处理：提示一句，画面保持原样，绝不清成白屏 */
  function failed(tag, res) {
    if (!K.page()) return;
    WM.toast((res && res.message) || (tag + '读取失败'), 'danger');
  }

  /* 概览：除活跃概况表外的全部卡。/overview 的响应里已经带上活跃概况表
     的数据（后端字段 activity），一帧画齐 —— 对比期切换才单独请求 /activity。 */
  function loadOverview() {
    return K.get(OVERVIEW_API, { server: state.server })
      .then(function (res) {
        if (!K.page()) return;
        if (!res.ok) { failed('概览数据', res); return; }
        var o = res.data || {};
        drawOnline(o);
        drawCurrent(o);
        renderLast7(o);
        renderActive(o);
        if (o.activity) renderBlocks(o.activity);
      }).catch(function (err) {
        if (K.page()) WM.toast((err && err.message) || '概览数据读取失败', 'danger');
      });
  }

  /* 对比期切换：只影响活跃概况表的变化列，单独重取一次活跃概况。 */
  function loadActivity() {
    return K.get(ACTIVITY_API, { server: state.server, compare: state.compare })
      .then(function (res) {
        if (!K.page()) return;
        if (!res.ok) { failed('活动数据', res); return; }
        renderBlocks(res.data || {});
      }).catch(function (err) {
        if (K.page()) WM.toast((err && err.message) || '活动数据读取失败', 'danger');
      });
  }

  /* ================= 接线 ================= */

  K.segs('mc-av-cmp', function (v) {
    state.compare = v || '7';
    loadActivity();
  });

  /* ================= 启动 ================= */

  initServerSelect(function (server) {
    state.server = server;
    loadOverview();
  });
})();
"""

_CSS = r"""
/* ---- 两行两列布局（2026-11-16 用户指定顺序）----
   第一行：近 7 天 | 活跃玩家（近 30 天）
     两张都是磁贴卡：各 6 个（3 列 × 2 行）。
   第二行：当前玩家数 | 在线玩家峰值
     五档进度条 + 峰值柱状图，各占一半。 */
.on-row-a { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
.on-row-b { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
@media (max-width: 1000px) {
  .on-row-a, .on-row-b { grid-template-columns: 1fr; }
}

/* 峰值图 x 轴标签：「11.10（周二）」比原来的「11-10」宽，没数据时还要在
   下面多一行「（暂未上报）」。.sc-xlab 默认 nowrap，这里放开换行并让
   标签按 pre-line 解析 \n（SC.xLabel 用 textContent 写入，\n 会原样保留）。

   **必须写 width: max-content**：标签是绝对定位的 shrink-to-fit 元素，最右
   那个（frac≈1）离容器右边缘只剩几个像素，可用宽度被压到很窄，pre-line
   就会在「11.16」和「（周一）」之间硬断行，变成三行。max-content 让标签
   先按内容取宽（不被容器边缘压），再由 max-width 兜上限。

   **字号 10.5px**：7 根柱子在半行宽卡里中心间距只有 68px，而 11px 的
   「11.10（周二）」实测宽 70px —— 会互相压住 2px。缩到 10.5px 后宽度约
   67px < 68px，7 个日期全显示且不重叠（全局 .sc-xlab 的 11px 不动）。 */
#mc-ov-players .sc-xlab {
  white-space: pre-line; text-align: center; line-height: 1.35;
  width: max-content; max-width: 80px;
  font-size: 10.5px;
}

/* 近 7 天卡 6 个磁贴：半行宽的卡里排 3 列（6 = 3×2 两整行）。
   窄屏退回 2 列。 */
#mc-ov-last7 .grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
@media (max-width: 1000px) { #mc-ov-last7 .grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }

/* 活跃玩家卡 6 个磁贴：同样 3 列 × 2 行。窄屏退回 2 列。 */
#mc-on-active .grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
@media (max-width: 1000px) { #mc-on-active .grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 620px) { #mc-on-active .grid { grid-template-columns: 1fr; } }
"""


def get_html() -> str:
    # 对比期切换挂在「活跃概况」卡头右上角：决定变化列比的是「近 N 天」
    # 和「紧挨着的上一个 N 天」（N = 1 / 3 / 7 / 30 天）。
    cmp_seg = seg([("1", "对比前1天"), ("3", "对比前3天"),
                   ("7", "对比前7天"), ("30", "对比前30天")],
                  "对比", on="7", box_id="mc-av-cmp")

    body = page_head("上线状况", actions=SERVER_SELECT_HTML)
    body += (
        # 桥断连提示：指标采样一停，这一页的数字会一直是旧的。
        '<div id="mc-ov-stale" class="hint" style="margin:-4px 0 12px" hidden></div>'

        # ---- 第一行：近 7 天 | 活跃玩家（近 30 天）----
        + '<div class="grid on-row-a" style="gap:12px">'
        + card("近 7 天", "", icon="calendar", body_id="mc-ov-last7",
               body=skel_tiles(6))
        + card("活跃玩家（近 30 天）", "", icon="users",
               body_id="mc-on-active", body=skel_tiles(6))
        + '</div>'
        # ---- 第二行：当前玩家数 | 在线玩家峰值 ----
        + '<div class="grid on-row-b" style="gap:12px">'
        + card("当前玩家数", "",
               icon="bar-chart", body_id="mc-ov-current", cls="card--stretch",
               body=skel_rows(5))
        + card("在线玩家峰值", "", icon="bar-chart",
               body='<div id="mc-ov-players">' + skel_chart(190) + '</div>')
        + '</div>'
        # ---- 活跃概况（整行）----
        + card("活跃概况", "", icon="tachometer",
               actions=cmp_seg, body_id="mc-av-blocks",
               body=skel_table(9, 6))
    )

    # 图表库 SC 与它的样式（stats-kit.js / stats-kit.css）由外壳 base.html 加载一次，
    # 片段里只带页面自己的样式和脚本 —— 全局 SC 在页面脚本执行前就已经在了。
    return '<div id="mc-root"><style>%s</style>%s<script>%s</script></div>' % (
        _CSS, body, _JS)
