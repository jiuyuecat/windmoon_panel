"""
服务器数据 · 玩家数据几个页面共用的一部分
========================================

「在线活动 / 玩家会话 / 地理位置」现在是三个独立页面（侧边栏「服务器数据」
下各占一项），但它们共用同一套：

- **格式化函数**：null 与 0 必须分得清；秒 → 「3天4小时」；比率 → 「62.5%」
- **服务器选择器**：几个页面右上角那一个，选择结果记在同一个 localStorage key
- **分组配色**：五档活跃分组（不活跃 / 偶尔上线 / …）的颜色
- **取数接口地址**

所以这些放在这里，各页面 `from .stats_common import ...` 拿。

拆页面的理由：原来四个 tab 塞在一个 `stats_players.py` 里（1500 行），一个页面
要走 1500 行 JS 才能跑起来；拆开后每个页面的 HTML 各自独立，页面缓存
（`_PAGE_CACHE`）也只缓存用得上的那一份。

3.12.10 起「玩家概况」页删了：它的「当前玩家数」「玩家趋势」两块并进了
在线活动页，这几个页面就剩三个了。
"""

from ..kit import JS_KIT, head

#: 玩家数据几个页面共用的接口
API = "/api/mc/admin/stats/players"
META_API = "/api/mc/admin/stats/meta"
OVERVIEW_API = "/api/mc/admin/stats/overview"
ACTIVITY_API = "/api/mc/admin/stats/activity"

#: 服务器选择器的选择结果记在同一个 key 里 —— 几个页面共用一台服务器的选择
SERVER_KEY = "mc-stats-server"

#: 分组颜色：SC.COLORS 可能还没挂上，留一组 CSS 变量兜底
GROUP_COLORS = ["var(--muted)", "var(--info)", "var(--warn)", "var(--ok)", "var(--primary)"]


# --------------------------------------------------------------------------
# 公共 JS
# --------------------------------------------------------------------------

#: 各页面共用的 JS 片段（拼在页面自己的 JS 前面）。
#: 注意：里面不要出现 `var root = ...`、不要包 IIFE —— 由各页面自己收口。
#: 占位符用 `{{名字}}` 而不是 `%s` —— JS_KIT 里有 `border-radius:50%`，
#: 用 `%` 格式化会在那儿炸掉。
COMMON_JS = JS_KIT + r"""
  var API = '{{api}}';
  var META_API = '{{meta}}';
  var OVERVIEW_API = '{{overview}}';
  var ACTIVITY_API = '{{activity}}';
  var SERVER_KEY = '{{server_key}}';

  var GROUP_COLORS = [{{group_colors}}];

  /* ================= 格式化：null 与 0 必须分得清 ================= */

  function isNum(v) {
    return v !== null && v !== undefined && v !== '' && isFinite(Number(v));
  }

  /* 数字：null / NaN → 「–」，0 老老实实显示 0 */
  function f(v, digits, unit) {
    if (!isNum(v)) return '–';
    var n = Number(v);
    var s = digits ? n.toFixed(digits) : String(Math.round(n));
    return unit ? s + unit : s;
  }

  /* 秒 → 「3天4小时」 */
  function fmtSec(v) {
    if (!isNum(v)) return '–';
    var n = Math.max(0, Math.floor(Number(v)));
    if (n === 0) return '0秒';
    var d = Math.floor(n / 86400), h = Math.floor(n % 86400 / 3600);
    var m = Math.floor(n % 3600 / 60);
    if (d) return d + '天' + h + '小时';
    if (h) return h + '小时' + m + '分钟';
    if (m) return m + '分钟';
    return (n % 60) + '秒';
  }

  /* 带符号的秒 → 「+3天4小时」/「-1小时47分钟」。变化列用，负数不能被吃掉。 */
  function fmtSecSigned(v) {
    if (!isNum(v)) return '–';
    var n = Math.floor(Number(v));
    if (n === 0) return '0秒';
    var sign = n > 0 ? '+' : '-';
    var a = Math.abs(n);
    var d = Math.floor(a / 86400), h = Math.floor(a % 86400 / 3600);
    var m = Math.floor(a % 3600 / 60);
    if (d) return sign + d + '天' + h + '小时';
    if (h) return sign + h + '小时' + m + '分钟';
    if (m) return sign + m + '分钟';
    return sign + (a % 60) + '秒';
  }

  /* 比率：接受 0.625 或 62.5 两种写法，一律显示成「62.5%」 */
  function fmtPct(v) {
    if (!isNum(v)) return '–';
    var n = Number(v);
    if (n > 0 && n <= 1) n = n * 100;
    return (Math.abs(n) >= 100 ? n.toFixed(0) : n.toFixed(1)) + '%';
  }

  /* unix 秒 → 本地时间；0 和 null 都当没有 */
  function fmtTs(v, withTime) {
    if (!isNum(v) || Number(v) <= 0) return '–';
    var d = new Date(Number(v) * 1000);
    if (isNaN(d.getTime())) return '–';
    function p2(n) { return (n < 10 ? '0' : '') + n; }
    var s = d.getFullYear() + '-' + p2(d.getMonth() + 1) + '-' + p2(d.getDate());
    if (withTime === false) return s;
    return s + ' ' + p2(d.getHours()) + ':' + p2(d.getMinutes());
  }

  /* 「2026-11-08」：图轴用；fmtTs 的 yyyy-mm-dd 太长 */
  function fmtDay(ts) {
    return fmtTs(ts, false);
  }

  function pad2(n) { return (n < 10 ? '0' : '') + n; }

  /* 「11-08 20:30」：状态卡的时间副标题用；0 / null 显示空串（副标题没内容） */
  function fmtTime(ts) {
    if (!isNum(ts) || Number(ts) <= 0) return '';
    var d = new Date(Number(ts) * 1000);
    if (isNaN(d.getTime())) return '';
    return (d.getMonth() + 1) + '-' + pad2(d.getDate()) + ' ' +
           pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }

  function dayLabel(ts) {
    var d = new Date(Number(ts) * 1000);
    if (isNaN(d.getTime())) return '';
    return pad2(d.getMonth() + 1) + '-' + pad2(d.getDate());
  }

  /* 时间序列的 x 轴：短区间看钟点，长区间看月-日 */
  function axisLabel(ts, range) {
    var d = new Date(Number(ts) * 1000);
    if (isNaN(d.getTime())) return '';
    if (range === '12h' || range === '24h' || range === '1h' || range === 'realtime') {
      return pad2(d.getHours()) + ':' + pad2(d.getMinutes());
    }
    return pad2(d.getMonth() + 1) + '-' + pad2(d.getDate());
  }

  /* 游戏名空着时别显示成空白，给个占位 */
  function nameOf(p) {
    var n = p && p.name;
    if (n === null || n === undefined || String(n).trim() === '') return '（未知玩家）';
    return String(n);
  }

  /* ================= 小表格 / 空态 ================= */

  function tableBox(headers, rows, align) {
    if (!rows || !rows.length) {
      return '<p class="text-sm muted" style="padding:14px 0;text-align:center">暂无数据</p>';
    }
    var th = headers.map(function (h, i) {
      return '<th' + ((align || [])[i] === 'right' ? ' class="right"' : '') + '>' + K.esc(h) + '</th>';
    }).join('');
    return '<div class="table-wrap"><table class="table"><thead><tr>' + th + '</tr></thead>' +
           '<tbody>' + rows.join('') + '</tbody></table></div>';
  }

  function cell(v, align) {
    return '<td' + (align === 'right' ? ' class="right"' : '') + '>' + v + '</td>';
  }

  function emptyBox(text) {
    return '<p class="text-sm muted" style="padding:20px 0;text-align:center">' + K.esc(text) + '</p>';
  }

  /* 图表库没挂上（stats_kit.py 还没落地 / 报错）时退化成一行提示，别整块炸 */
  function scReady() {
    return typeof SC !== 'undefined' && SC && typeof SC.line === 'function';
  }

  function noChart(box) {
    if (!box) return;
    box.innerHTML = '<p class="text-sm muted" style="padding:18px 0;text-align:center">' +
      '图表库没加载，数据在下面的表格里</p>';
  }

  /* ================= 数字磁贴 ================= */

  function tile(label, value) {
    return '<div style="border:1px solid var(--border);border-radius:10px;padding:11px 13px;' +
      'min-width:0">' +
      '<div class="text-xs muted">' + K.esc(label) + '</div>' +
      '<div style="font-size:19px;font-weight:600;line-height:1.35;margin-top:3px;word-break:break-all">' +
        value + '</div>' +
    '</div>';
  }

  /* 活动页的数字卡：value 传进来时已经 K.esc 过，这里不能再转义一次 */
  function tileRaw(label, value) {
    return '<div style="border:1px solid var(--border);border-radius:10px;padding:11px 13px;' +
      'min-width:0">' +
      '<div class="text-xs muted">' + K.esc(label) + '</div>' +
      '<div style="font-size:19px;font-weight:600;line-height:1.35;margin-top:3px;word-break:break-all">' +
        value + '</div>' +
    '</div>';
  }

  function tiles(boxId, items) {
    var box = document.getElementById(boxId);
    if (!box) return;
    box.innerHTML = '<div class="grid cols-auto" style="gap:12px">' +
      items.map(function (it) { return tileRaw(it[0], it[1]); }).join('') + '</div>';
  }

  /* 数字简报：跟仪表盘「数据简报」同一套样式（.brief-item，在 windmoon.css）。
     外层不套卡片 —— 一排数字直接平铺在页面上，每个数字自己带个框。
     结构跟仪表盘一致：值在上、标签在下。

     cols 是列数（不给就按 CSS 的默认自适应）。数字多的时候指定成 3 列之类，
     每行三个、每行高一点，比一排五个更耐看。

     value 传进来时已经 K.esc 过，这里不能再转义一次。 */
  function briefTiles(boxId, items, cols) {
    var box = document.getElementById(boxId);
    if (!box) return;
    /* 列数用 class 切换而不是内联 style —— 内联 style 优先级最高，会盖掉
       CSS 里的窄屏断点，窄屏时五列就挤成一团了。 */
    var cls = cols ? (' brief-grid--c' + cols) : '';
    box.innerHTML = '<div class="brief-grid' + cls + '">' +
      items.map(function (it) {
        return '<div class="brief-item">' +
          '<div class="brief-val">' + it[1] + '</div>' +
          '<div class="brief-lbl">' + K.esc(it[0]) + '</div>' +
        '</div>';
      }).join('') + '</div>';
  }

  /* ================= 分组配色 ================= */

  function groupColor(i) {
    var pal = (typeof SC !== 'undefined' && SC && SC.COLORS && SC.COLORS.length)
      ? SC.COLORS : GROUP_COLORS;
    return pal[i % pal.length];
  }

  /* ================= 服务器选择器 ================= */

  /* 取服务器列表并填选择器；成功后回调 onReady(服务器列表)。
     这几个页面共用同一个 localStorage key，所以换个页面选择不会丢。 */
  function initServerSelect(onReady) {
    var saved = null;
    try { saved = localStorage.getItem(SERVER_KEY); } catch (e) {}
    var state = { server: saved || 'all' };

    var sel = document.getElementById('stats-server');
    if (sel) {
      sel.addEventListener('change', function () {
        state.server = sel.value || 'all';
        try { localStorage.setItem(SERVER_KEY, state.server); } catch (e) {}
        if (onReady) onReady(state.server);
      });
    }

    K.get(META_API).then(function (res) {
      if (!K.page()) return;
      if (!res.ok) {
        WM.toast(res.message || '服务器列表读取失败', 'danger');
      } else {
        var d = res.data || {};
        var servers = d.servers || [];
        if (sel) {
          sel.innerHTML = '<option value="all">全部服务器</option>' + servers.map(function (s) {
            return '<option value="' + K.esc(s.id) + '">' + K.esc(s.name || s.id) + '</option>';
          }).join('');
          var exists = false;
          for (var i = 0; i < servers.length; i++) {
            if (String(servers[i].id) === String(state.server)) { exists = true; break; }
          }
          if (state.server !== 'all' && !exists) state.server = 'all';
          sel.value = state.server;
        }
      }
      /* meta 失败也照常出数：服务器选择器保持「全部服务器」 */
      if (onReady) onReady(state.server, d);
    }).catch(function (err) {
      if (!K.page()) return;
      WM.toast((err && err.message) || '服务器列表读取失败', 'danger');
      if (onReady) onReady(state.server, null);
    });

    return state;
  }
"""


#: 页面右上角的服务器选择器（几个页面长得一样）
SERVER_SELECT_HTML = (
    '<select class="input" id="stats-server" style="flex:none;width:170px" '
    'aria-label="服务器"></select>'
)


def common_js() -> str:
    """把公共 JS 里的占位符填上。"""
    out = COMMON_JS
    for key, val in (
        ("api", API),
        ("meta", META_API),
        ("overview", OVERVIEW_API),
        ("activity", ACTIVITY_API),
        ("server_key", SERVER_KEY),
        ("group_colors", ", ".join("'%s'" % c for c in GROUP_COLORS)),
    ):
        out = out.replace("{{%s}}" % key, val)
    return out


def page_head(title: str, actions: str = "") -> str:
    """这几个页面统一的页头（标题 + 右上角动作区）。"""
    return head(title, "", actions=actions)
