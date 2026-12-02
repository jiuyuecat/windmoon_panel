import asyncio
import random
import json
import os

from .excel_recorder import get_recorder, get_passed_qqs

_core = None
logger = None
config = None
questions = None

pass_qq = set()
users = {}
pre_qq = set()

PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))

class UserState:
    def __init__(self, que_list: list, pass_score: int):
        self.que_list = que_list
        self.que_idx = 0
        self.score = 0
        self.pass_score = pass_score
        self.answers = []
        self.multi_selected = []
        self.last_pts = 0   # 上一题得分，得分行与下一题同一条消息发出

    def remaining_max(self) -> int:
        return sum(questions[self.que_list[i]]["score"] for i in range(self.que_idx + 1, len(self.que_list)))

    def can_pass(self) -> bool:
        return self.score + self.remaining_max() >= self.pass_score

    def already_passed(self) -> bool:
        return self.score >= self.pass_score

def load_config():
    with open(os.path.join(PLUGIN_DIR, "config.json"), "r", encoding="utf-8") as f:
        return json.load(f)

# ---- config.json 的 mtime 门控缓存 ----
# 私聊热路径上 load_ignore_qq / load_review_group 每条消息都要读配置，原来每次
# 调用都 open + json.load（一条消息最多重复解析 2-3 次）。仿 qqbot 的做法：
# 文件没变直接用内存副本，mtime 一变才重读 —— 「改完 config.json 立即生效」保得住。
_cfg_cache = {"mtime": None, "data": {}}


def _cached_config() -> dict:
    path = os.path.join(PLUGIN_DIR, "config.json")
    try:
        m = os.path.getmtime(path)
    except OSError:
        return {}
    if _cfg_cache["mtime"] != m:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            _cfg_cache["data"] = data if isinstance(data, dict) else {}
        except Exception:
            _cfg_cache["data"] = {}
        _cfg_cache["mtime"] = m
    return _cfg_cache["data"]


def load_ignore_qq():
    """从 config.json 读取忽略名单（这些 QQ 私聊 bot 不会触发答题）。
    mtime 门控缓存：文件没变不重复解析，文件一变自动重读，改完立即生效，无需重启。"""
    result = set()
    for q in _cached_config().get("quiz", {}).get("ignore_qq", []):
        try:
            result.add(int(q))
        except (ValueError, TypeError):
            pass
    return result

def load_review_group():
    """从 config.json 读取审核群群号集合（临时会话要从这些群发起才允许触发答题）。
    支持写单个群号或群号列表；mtime 门控缓存，改完 config.json 立即生效，无需重启。"""
    raw = _cached_config().get("quiz", {}).get("review_group")
    if not isinstance(raw, list):
        raw = [raw]
    result = set()
    for g in raw:
        try:
            result.add(int(g))
        except (ValueError, TypeError):
            pass
    return result


def _to_int(v):
    """能转成 int 就转，否则 None。"""
    try:
        return int(v)
    except (ValueError, TypeError):
        return None


def _source_gid(data):
    """从一条私聊事件里找出「来源群号」。

    **这里有两个坑，都踩过**：

    1) `ev.data` **不是原始 OneBot 报文**，而是事件总线 emit 时的 kwargs 字典。
       原始报文被塞在 `ev.data["data"]` 里。所以 `ev.data.get("group_id")` 永远
       是 None —— group_id 只在原始报文那一层。`sub_type` 能拿到只是因为它恰好
       也是 kwargs 之一，一度让人以为整个 ev.data 就是报文。

    2) OneBot 11 只规定了 `sub_type` 是 group/group_temp，**没有规定来源群号放在
       哪个字段**。各实现（NapCat / go-cqhttp / Lagrange）有的塞 `sender.group_id`，
       有的塞顶层 `group_id`，有的干脆不填。

    所以：先把两处字典的已知字段名都试一遍；还找不到，就在里面扫一遍，
    看哪个值**恰好等于**配置的审核群号。第 3 步限定了「必须等于我们自己配的群号」，
    私聊事件又很小，误判成别的群的可能性极低。
    """
    if not isinstance(data, dict):
        return 0

    raw = data.get("data")
    raw = raw if isinstance(raw, dict) else {}
    sender = data.get("sender") if isinstance(data.get("sender"), dict) else {}
    raw_sender = raw.get("sender") if isinstance(raw.get("sender"), dict) else {}

    dicts = [sender, raw_sender, data, raw]
    for src in dicts:
        for key in ("group_id", "source_group", "from_group",
                    "temp_source", "temp_source_group", "group"):
            gid = _to_int(src.get(key))
            if gid:
                return gid

    review = load_review_group()
    if not review:
        return 0
    for src in dicts:
        for key, val in src.items():
            if isinstance(val, (dict, list)):
                continue
            gid = _to_int(val)
            if gid and gid in review:
                return gid
    return 0


def load_questions():
    with open(os.path.join(PLUGIN_DIR, "questions.json"), "r", encoding="utf-8") as f:
        raw = json.load(f)["questions"]
    normalized = []
    for q in raw:
        choices = q.get("choices") or q.get("choice", [])
        normalized_choices = []
        correct_count = 0
        for c in choices:
            is_correct = c.get("correct") if "correct" in c else c.get("yes", False)
            if is_correct:
                correct_count += 1
            normalized_choices.append({
                "text": c.get("text") or c.get("cont", ""),
                "correct": is_correct
            })
        is_multi = q.get("multi") if "multi" in q else q.get("MChoice", False)
        if correct_count > 1:
            is_multi = True
        nq = {
            "title": q.get("title", ""),
            "content": q.get("content") or q.get("Content", ""),
            "multi": is_multi,
            "score": q.get("score") if "score" in q else q.get("scr", 1),
            "choices": normalized_choices
        }
        normalized.append(nq)
    return normalized

def random_questions(count: int) -> list:
    indices = list(range(len(questions)))
    random.shuffle(indices)
    return indices[:count]

def get_msg(key: str, **kwargs) -> str:
    messages = config.get("messages", {})
    template = messages.get(key, key)
    try:
        return template.format(**kwargs)
    except (KeyError, IndexError, ValueError, AttributeError) as e:
        # 模板占位符和参数对不上时原样返回模板，但不能再静默 ——
        # 以前裸 except 把拼错的占位符吞得一点痕迹都没有，排查全靠猜
        if logger:
            logger.warning(f"消息模板 {key} 格式化失败，原样返回: {type(e).__name__}: {e}")
        return template

def build_question(q: dict, num: int) -> str:
    messages = config.get("messages", {})
    if q["multi"]:
        text = f"第{num}题 多选: {q['title']}\n{q['content']}\n"
    else:
        text = f"第{num}题: {q['title']}\n{q['content']}\n"
    for i, c in enumerate(q["choices"]):
        text += f"{chr(65 + i)}. {c['text']}\n"
    if q["multi"]:
        text += messages.get("multi_hint", "(多选题，可直接输入如AB，或逐个选择后发送'确定'提交)")
    return text

async def _send_first_question(uid, state):
    """首题：发题不单独发「本题得分: 0分」那种零分行 —— 还没答题，那行是噪音。
    改成把开始语和第一题拼在一条消息里，后面每题仍是「得分行 + 题目」两段式。"""
    q = questions[state.que_list[0]]
    await _core.qq.send_private_msg(
        uid,
        get_msg("start", count=len(state.que_list), score=state.pass_score)
        + "\n\n" + build_question(q, 1))


def calc_multi_score(q: dict, selected: list) -> int:
    correct = [i for i, c in enumerate(q["choices"]) if c["correct"]]
    correct_count = len(correct)
    if correct_count == 0:
        return 0
    selected_set = set(selected)
    correct_set = set(correct)
    if selected_set - correct_set:
        return 0
    hit = len(selected_set & correct_set)
    return int(q["score"] * hit / correct_count)

def calc_single_score(q: dict, choice_idx: int) -> int:
    if q["choices"][choice_idx]["correct"]:
        return q["score"]
    return 0

def _quiz_conf() -> dict:
    """当前的 quiz 配置段。QQ 连接本身已归系统层，这里只剩答题相关的设置。
    走 _cached_config() 的 mtime 热缓存（和 load_ignore_qq / load_review_group
    同一条路），手改 config.json 的 question_count / pass_score / group
    不用重启就生效 —— 以前这里读的是 init 时读入内存的那份陈旧 config。"""
    return _cached_config().get("quiz", {})


def get_page_html():
    return """
<div class="page-head">
  <div>
    <h1>答题审核</h1>
    <p>QQ 私聊答题的实时状态、记录与文案</p>
  </div>
  <div class="actions">
    <label class="row gap-2 text-sm muted" style="cursor:pointer">
      <span class="switch switch--sm"><input type="checkbox" id="qz-auto" checked><i></i></span>
      实时监控
    </label>
    <button class="btn btn--sm" id="qz-refresh" type="button">
      <svg class="ic ic-13"><use href="/static/icons.svg#i-refresh"></use></svg>刷新
    </button>
  </div>
</div>

<div class="tabs" role="tablist">
  <button type="button" class="on" data-tab="status">状态监控</button>
  <button type="button" data-tab="records">答题记录</button>
  <button type="button" data-tab="settings">消息模板</button>
</div>

<!-- ===== 状态 ===== -->
<div data-pane="status" style="margin-top:16px">
  <div class="grid cols-3">
    <div class="card stat">
      <div class="top"><span class="label">已通过</span>
        <span class="icon" style="background:var(--ok-soft);color:var(--ok)">
          <svg class="ic"><use href="/static/icons.svg#i-check-circle"></use></svg></span></div>
      <div class="value" id="qz-pass">–</div>
    </div>
    <div class="card stat">
      <div class="top"><span class="label">正在答题</span>
        <span class="icon"><svg class="ic"><use href="/static/icons.svg#i-pencil"></use></svg></span></div>
      <div class="value" id="qz-active">–</div>
    </div>
    <div class="card stat">
      <div class="top"><span class="label">等待开始</span>
        <span class="icon" style="background:var(--warn-soft);color:var(--warn)">
          <svg class="ic"><use href="/static/icons.svg#i-clock-o"></use></svg></span></div>
      <div class="value" id="qz-pre">–</div>
    </div>
  </div>

  <div class="card">
    <div class="card-head">
      <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-cog"></use></svg>
      <div><h3>当前配置</h3><p id="qz-updated">读取中…</p></div>
    </div>
    <div class="card-body tight">
      <table class="table">
        <tbody>
          <tr><td class="muted">题目数量</td><td class="right" id="qz-que-count">–</td></tr>
          <tr><td class="muted">及格分数</td><td class="right" id="qz-pass-score">–</td></tr>
          <tr><td class="muted">目标群号</td><td class="right mono" id="qz-group">–</td></tr>
        </tbody>
      </table>
    </div>
  </div>

  <div class="card">
    <div class="card-head">
      <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-users"></use></svg>
      <div><h3>已通过用户</h3><p id="qz-pass-hint">&nbsp;</p></div>
      <div class="actions">
        <input class="input input--sm" id="qz-pass-filter" placeholder="筛选 QQ 号" style="width:150px">
      </div>
    </div>
    <div id="qz-pass-list" class="card-body tight"></div>
  </div>
</div>

<!-- ===== 记录 ===== -->
<div data-pane="records" hidden style="margin-top:16px">
  <div class="card">
    <div class="card-head">
      <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-file-text-o"></use></svg>
      <div><h3>答题记录表</h3><p id="qz-rec-hint">来自 答题记录.xlsx</p></div>
      <div class="actions">
        <button class="btn btn--sm" id="qz-rec-refresh" type="button">
          <svg class="ic ic-13"><use href="/static/icons.svg#i-refresh"></use></svg>刷新
        </button>
      </div>
    </div>
    <div id="qz-records" class="card-body tight"></div>
  </div>
</div>

<!-- ===== 消息模板 ===== -->
<div data-pane="settings" hidden style="margin-top:16px">
  <div class="card">
    <div class="card-head">
      <svg class="ic ic-18" style="color:var(--primary)"><use href="/static/icons.svg#i-quote-left"></use></svg>
      <div><h3>消息模板</h3><p>用户答题过程中收到的各类提示文案</p></div>
      <div class="actions">
        <button class="btn btn--sm btn--primary" id="qz-save" type="button">
          <svg class="ic ic-13"><use href="/static/icons.svg#i-save"></use></svg>保存配置
        </button>
      </div>
    </div>
    <div class="card-body" id="qz-settings"></div>
  </div>
</div>

<script>
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var timer = null;

  var LABELS = {
    welcome:        '收到私聊时的欢迎语',
    start:          '开始答题（可用 {count}、{score}）',
    already_passed: '已经通过过答题',
    score_line:     '每题结果（可用 {correct}）',
    multi_hint:     '多选题提示',
    multi_selected: '多选已选提示',
    invalid_option: '无效选项',
    pass_early:     '提前通过（可用 {score}）',
    pass_complete:  '答题完成并通过',
    fail_early:     '提前失败',
    fail_complete:  '答题完成未通过（可用 {score}）',
  };

  /* ---------- 状态 ---------- */

  function loadStatus() {
    // 页面可能已经被换掉，但定时器还在跑 —— 元素都没了就收手
    if (!document.getElementById('qz-pass')) { stopTimer(); return; }
    WM.fetchJSON('/quiz_status').then(function (res) {
      // 请求发出后页面可能已经被换掉了，回调里要再确认一次
      if (!document.getElementById('qz-pass')) { stopTimer(); return; }
      if (!res.ok) return;
      var d = res.data;
      $('qz-pass').textContent = d.pass_count;
      $('qz-active').textContent = d.active_count;
      $('qz-pre').textContent = d.pre_count;
      $('qz-que-count').textContent = d.que_count;
      $('qz-pass-score').textContent = d.pass_score;
      $('qz-group').textContent = d.group_id;
      $('qz-updated').textContent = '更新于 ' + new Date().toLocaleTimeString();
      renderPassList(d.pass_list || []);
    });
  }

  var passAll = [];
  function renderPassList(list) {
    passAll = list;
    var q = ($('qz-pass-filter').value || '').trim();
    var rows = q ? list.filter(function (x) { return String(x).indexOf(q) >= 0; }) : list;
    $('qz-pass-hint').textContent = q
      ? ('筛选出 ' + rows.length + ' / ' + list.length + ' 人')
      : ('共 ' + list.length + ' 人');

    var box = $('qz-pass-list');
    if (!rows.length) {
      WM.emptyInto(box, list.length ? '没有匹配的 QQ 号' : '还没有人通过', '', 'users');
      return;
    }
    box.innerHTML = rows.map(function (qq) {
      return '<div class="list-item">' +
        '<div class="plugin-icon" style="background:var(--ok-soft);color:var(--ok)">' +
        '<svg class="ic"><use href="/static/icons.svg#i-check"></use></svg></div>' +
        '<div class="grow"><div class="title mono">' + WM.esc(qq) + '</div></div>' +
        '<span class="badge badge--ok">已通过</span></div>';
    }).join('');
  }

  /* ---------- 记录 ---------- */

  function loadRecords() {
    WM.loadingInto($('qz-records'), '读取记录表...');
    WM.fetchJSON('/quiz_records').then(function (res) {
      if (!res.ok) { WM.errorInto($('qz-records'), res.message); return; }
      var d = res.data;
      var headers = d.headers || [], rows = d.rows || [];
      if (d.error) { WM.errorInto($('qz-records'), d.error); return; }
      if (!headers.length) {
        WM.emptyInto($('qz-records'), '还没有答题记录', '有人通过答题后这里会出现记录', 'file-text-o');
        return;
      }
      $('qz-rec-hint').textContent = '共 ' + rows.length + ' 条';
      $('qz-records').innerHTML =
        '<div class="table-wrap"><table class="table"><thead><tr>' +
        headers.map(function (h) { return '<th>' + WM.esc(h) + '</th>'; }).join('') +
        '</tr></thead><tbody>' +
        rows.map(function (r) {
          return '<tr>' + r.map(function (c) { return '<td>' + WM.esc(c) + '</td>'; }).join('') + '</tr>';
        }).join('') +
        '</tbody></table></div>';
    });
  }

  /* ---------- 消息模板 ---------- */

  function loadSettings() {
    WM.loadingInto($('qz-settings'), '读取配置...');
    WM.fetchJSON('/quiz_settings').then(function (res) {
      if (!res.ok) { WM.errorInto($('qz-settings'), res.message); return; }
      var msgs = res.data.messages || {};
      var keys = Object.keys(LABELS).filter(function (k) { return k in msgs; })
        .concat(Object.keys(msgs).filter(function (k) { return !(k in LABELS); }));
      if (!keys.length) { WM.emptyInto($('qz-settings'), '配置里没有消息模板'); return; }

      $('qz-settings').innerHTML = keys.map(function (k) {
        return '<div class="field mb-4">' +
          '<label for="qz-msg-' + WM.esc(k) + '">' + WM.esc(LABELS[k] || k) +
          ' <code class="mono">' + WM.esc(k) + '</code></label>' +
          '<textarea class="textarea" id="qz-msg-' + WM.esc(k) + '" data-key="' + WM.esc(k) +
          '" style="min-height:74px" spellcheck="false"></textarea></div>';
      }).join('');
      keys.forEach(function (k) {
        var el = document.getElementById('qz-msg-' + k);
        if (el) el.value = msgs[k] == null ? '' : msgs[k];
      });
    });
  }

  $('qz-save').addEventListener('click', function () {
    var messages = {};
    document.querySelectorAll('#qz-settings [data-key]').forEach(function (el) {
      messages[el.dataset.key] = el.value;
    });
    var btn = $('qz-save');
    var restore = WM.busy(btn, '保存中...');
    WM.fetchJSON('/quiz_settings', { method: 'POST', body: { messages: messages } })
      .then(function (res) {
        restore();
        WM.toast(res.message || (res.ok ? '已保存' : '保存失败'), res.ok ? 'ok' : 'danger');
      });
  });

  /* ---------- 标签页 ---------- */

  document.querySelectorAll('[data-tab]').forEach(function (b) {
    b.addEventListener('click', function () {
      document.querySelectorAll('[data-tab]').forEach(function (x) { x.classList.remove('on'); });
      b.classList.add('on');
      document.querySelectorAll('[data-pane]').forEach(function (p) {
        p.hidden = p.dataset.pane !== b.dataset.tab;
      });
      if (b.dataset.tab === 'records') loadRecords();
    });
  });

  /* ---------- 自动刷新（页面不可见时暂停） ---------- */

  function startTimer() {
    stopTimer();
    if ($('qz-auto').checked) {
      timer = setInterval(function () { if (!document.hidden) loadStatus(); }, 5000);
    }
  }
  function stopTimer() { if (timer) { clearInterval(timer); timer = null; } }

  function onVisibility() {
    if (document.hidden) stopTimer();
    else { loadStatus(); startTimer(); }
  }
  document.addEventListener('visibilitychange', onVisibility);

  $('qz-auto').addEventListener('change', function () {
    if (this.checked) startTimer(); else stopTimer();
  });
  $('qz-refresh').addEventListener('click', function () { loadStatus(); WM.toast('已刷新'); });
  $('qz-rec-refresh').addEventListener('click', loadRecords);
  $('qz-pass-filter').addEventListener('input', function () { renderPassList(passAll); });

  // 本页会被 AJAX 反复注入，旧的定时器与 document 级监听器要自己清
  if (window.__wmQuizCleanup) window.__wmQuizCleanup();
  window.__wmQuizCleanup = WM.onPageCleanup(function () {
    stopTimer();
    document.removeEventListener('visibilitychange', onVisibility);
  });

  loadStatus();
  loadSettings();
  startTimer();
})();
</script>
"""


def init(api_obj, coreapi_obj=None):
    global _core, logger, config, questions
    _core = coreapi_obj
    logger = api_obj.get_Logger()

    config = load_config()
    questions = load_questions()

    # 重启后从答题记录回灌已通过名单，避免已通过的人入群申请被拒
    try:
        passed = get_passed_qqs()
        pass_qq.update(passed)
        logger.info(f"已从答题记录回灌 {len(passed)} 个通过用户")
    except Exception as e:
        logger.warning(f"回灌通过名单失败: {e}")

    api_obj.register_AJAX_webpage(get_page_html(), "quiz_page")
    api_obj.register_sidebar("答题审核", "fa-question-circle", "quiz_page")

    api_obj.register_webpage(status_api, "/quiz_status", methods=['GET'])
    api_obj.register_webpage(records_api, "/quiz_records", methods=['GET'])
    api_obj.register_webpage(settings_api, "/quiz_settings", methods=['GET', 'POST'])

    # QQ 收发都走系统层那条共享连接（config/qqbot.yaml），本插件不再自带 WebSocket。
    #
    # 监听器**必须**在 init() 里注册：CoreAPI.on() 靠 current_plugin() 给监听器打
    # 插件归属标记，而那个上下文只在 loader 的 loading_plugin(...) 里有效。在别处注册
    # 的监听器卸载时摘不掉，热重载之后每条消息会被处理两遍。
    #
    # 这里用 `on(名字, 函数)` 而不是装饰器，因为处理函数定义在模块层（体积大，
    # 塞进 init 会看不清）—— 模块层的装饰器会在 import 时就执行，那时没有插件上下文。
    # 触发条件（审核群临时会话 / 好友 / 黑名单）在 _on_private_message 内部判断。
    _core.on("qq.private_message", _on_private_message)
    _core.on("qq.group_request", _on_group_request)

    logger.info("QQ答题审核初始化完成")

def status_api():
    from flask import jsonify
    # 面板「当前配置」显示的题数/及格线/群号也走 mtime 热缓存，和实际答题
    # 用的是同一份（_quiz_conf），手改 config.json 后刷新页面就能看到新值
    quiz_config = _quiz_conf()
    return jsonify({
        "pass_count": len(pass_qq),
        "active_count": len(users),
        "pre_count": len(pre_qq),
        "que_count": quiz_config.get("question_count", 10),
        "pass_score": quiz_config.get("pass_score", 8),
        "group_id": quiz_config.get("group", "-"),
        "pass_list": list(pass_qq)
    })

def records_api():
    from flask import jsonify
    from openpyxl import load_workbook
    
    excel_path = os.path.join(PLUGIN_DIR, "答题记录.xlsx")
    if not os.path.exists(excel_path):
        return jsonify({"headers": [], "rows": []})
    
    try:
        wb = load_workbook(excel_path, read_only=True)
        ws = wb.active
        
        headers = []
        rows = []
        
        for row_idx, row in enumerate(ws.iter_rows(values_only=True)):
            if row_idx == 0:
                headers = [str(cell) if cell else "" for cell in row]
            else:
                rows.append([str(cell) if cell else "" for cell in row])
        
        wb.close()
        return jsonify({"headers": headers, "rows": rows})
    except Exception as e:
        return jsonify({"headers": [], "rows": [], "error": str(e)})


def settings_api():
    global config
    from flask import jsonify, request
    
    if request.method == 'GET':
        return jsonify({"messages": config.get("messages", {})})
    else:
        try:
            data = request.get_json()
            if "messages" not in data:
                return jsonify({"success": False, "error": "无效数据"})
            # 读-改-写：保存前先读磁盘上的**最新**内容，只替换 messages 段再原子写回。
            # 不能把 init 时读入内存的整份 config 原样写回 —— 那会把运行中手改的
            # quiz 段（忽略名单/审核群/题数等）回滚成 init 时的旧值。
            # （模式同 qq_wordcloud 的 _save_schedule；core_api.write_json 是
            # tmp + fsync + os.replace 的原子写，写一半失败不会截断 config.json）
            path = os.path.join(PLUGIN_DIR, "config.json")
            try:
                with open(path, "r", encoding="utf-8") as f:
                    latest = json.load(f)
                if not isinstance(latest, dict):
                    raise ValueError("config.json 根节点不是对象")
            except (OSError, ValueError) as e:
                # 读不到最新配置就不动磁盘，免得把整个文件覆盖残
                return jsonify({"success": False,
                                "error": f"读不到最新配置，取消保存: {type(e).__name__}: {e}"})
            latest["messages"] = data["messages"]
            # mtime 一变，热路径上的 _cached_config 自动重读
            _core.write_json(path, latest)
            # 内存里的 messages 同步更新，get_msg 立刻用上新文案
            config["messages"] = data["messages"]
            return jsonify({"success": True})
        except Exception as e:
            return jsonify({"success": False, "error": str(e)})


def main(api_obj, coreapi_obj=None):
    # 逻辑全在 init() 里 —— 监听器必须在那里注册（原因见 init 的注释），
    # 这里保持和其它插件一致的空壳，loader 会依次调用 init 和 main。
    pass


async def _on_private_message(ev):
    """私聊消息：答题全在这里进行。

    事件由系统层连接广播（注册见 init()）。`ev.data` 是原始 OneBot 报文 ——
    is_valid_trigger() 要用里面的 sub_type 和 sender.group_id 判断
    「这条私聊是不是审核群发起的临时会话」，所以必须原样透传。
    """
    data = ev.data
    uid = ev.uid
    text = ev.cmd        # 系统层已做过 strip + upper，与原 .strip().upper() 等价
    logger.debug(f"私聊消息 - 用户: {uid}, 内容: {text}")

    # 忽略名单：指定 QQ 私聊不触发答题，直接静默跳过
    try:
        uid_int = int(uid)
    except (ValueError, TypeError):
        uid_int = None
    if uid_int is not None and uid_int in load_ignore_qq():
        logger.info(f"用户 {uid} 在忽略名单中，跳过答题")
        return

    if uid in pass_qq:
        await _core.qq.send_private_msg(uid, get_msg("already_passed"))
        return

    if uid in users:
        state = users[uid]
        q = questions[state.que_list[state.que_idx]]

        if q["multi"]:
            if text == "确定":
                pts = calc_multi_score(q, state.multi_selected)
                ans_str = "".join(chr(65 + i) for i in sorted(state.multi_selected)) or "无"
                state.answers.append((q["title"], ans_str, pts))
                state.score += pts
                state.last_pts = pts
                state.multi_selected = []
                await next_or_finish(uid, state)
            else:
                selected = []
                valid = set(chr(65 + i) for i in range(len(q["choices"])))
                for ch in text.replace(" ", ""):
                    if ch in valid:
                        idx = ord(ch) - 65
                        if idx not in selected:
                            selected.append(idx)
                        
                if len(selected) == 0:
                    await _core.qq.send_private_msg(uid, get_msg("invalid_option"))
                    return
                        
                if len(selected) > 1:
                    # 一条消息输入多个选项 = 立即提交。提交前要把逐选路径已经攒下的
                    # state.multi_selected 并进来（去重并集）—— 否则先点 A 再发 "BC"
                    # 时，A 会被这条消息丢掉，累计作废。提交后照旧清空。
                    merged = list(state.multi_selected)
                    for idx in selected:
                        if idx not in merged:
                            merged.append(idx)
                    pts = calc_multi_score(q, merged)
                    ans_str = "".join(chr(65 + i) for i in sorted(merged))
                    state.answers.append((q["title"], ans_str, pts))
                    state.score += pts
                    state.last_pts = pts
                    state.multi_selected = []
                    await next_or_finish(uid, state)
                else:
                    idx = selected[0]
                    if idx not in state.multi_selected:
                        state.multi_selected.append(idx)
                    selected_str = "".join(chr(65 + i) for i in sorted(state.multi_selected))
                    await _core.qq.send_private_msg(uid, get_msg("multi_selected", selected=selected_str))
        else:
            valid = "".join(chr(65 + i) for i in range(len(q["choices"])))
            if len(text) != 1 or text not in valid:
                await _core.qq.send_private_msg(uid, get_msg("invalid_option"))
                return
            idx = ord(text) - 65
            pts = calc_single_score(q, idx)
            state.answers.append((q["title"], text, pts))
            state.score += pts
            state.last_pts = pts
            await next_or_finish(uid, state)

    elif uid in pre_qq:
        pre_qq.remove(uid)
        # 题数与及格线现读配置：原本是连接时读一次的局部量，现在改成用的时候读，
        # 后台页改了配置不用重连就生效
        conf = _quiz_conf()
        que_count = conf.get("question_count", 10)
        pass_score = conf.get("pass_score", 8)
        que_list = random_questions(min(que_count, len(questions)))
        state = UserState(que_list, pass_score)
        users[uid] = state
        # 开始语和第一题拼在一条里发（首题没有上一题得分，不再单发一条零分行）
        await _send_first_question(uid, state)

    else:
        # ── 三级触发判断 ─────────────────────────────────────────────
        # 黑名单已在外层拦截（load_ignore_qq），这里只有非黑名单用户才进得来。
        #
        # NapCat 不同版本对临时会话的 sub_type 取值不统一：
        #   "group" / "group_temp"  →  审核群临时会话（非好友，点 bot 头像私聊）
        #   "friend"                →  好友私聊
        # 这两者由同一个字段推导，互斥 —— 所以「既是临时会话又是好友」不存在，
        # 不需要额外降级分支。
        sub = ev.data.get("sub_type", "")

        if sub in ("group", "group_temp"):
            src_gid = _source_gid(ev.data)
            if src_gid in load_review_group():
                # 审核群来的临时会话：任何消息都触发
                pre_qq.add(uid)
                await _core.qq.send_private_msg(uid, get_msg("welcome"))
                return

        # ── 好友私聊：仅「开始答题」触发 ────────────────────────────
        if text == "开始答题":
            pre_qq.add(uid)
            await _core.qq.send_private_msg(uid, get_msg("welcome"))
            return

        # ── 其余：忽略 ────────────────────────────────────────────
        # 把整条报文打出来：来源群号到底在哪个字段是随实现变的，
        # 猜字段不如直接看一条真实报文。走 debug —— 正常聊天里大量私聊
        # 都会落到这里，INFO 级别会把面板日志刷满。
        try:
            _raw_dump = json.dumps(ev.data, ensure_ascii=False)
        except Exception:
            _raw_dump = repr(ev.data)
        logger.debug(
            f"私聊未满足触发条件，忽略 | sub_type={sub} "
            f"来源群={_source_gid(ev.data)} 审核群={sorted(load_review_group())}\n"
            f"   原始报文: {_raw_dump}")
        return

async def _on_group_request(ev):
    """入群申请：通过答题的人直接放行，其余留给管理员手工处理。

    只认 `sub_type == "add"`（申请加群），且目标群是 config.json 里配的那个。
    """
    if ev.sub_type != "add" or ev.gid != _quiz_conf().get("group", 0):
        return
    uid = ev.uid
    if uid in pass_qq:
        await _core.qq.set_group_add_request(ev.flag, True)
        logger.info(f"同意入群: {uid}")
    else:
        logger.info(f"拒绝入群(等待操作): {uid}")

async def next_or_finish(uid, state: UserState):
    # 得分行（本题得分 + 当前得分）与下一题写在同一条消息里；
    # 提前通过/提前失败/答完这三条出路没有下一题，得分行改由 finish() 补在结论消息前面。
    if state.already_passed():
        await finish(uid, state, True, "提前达到及格分")
        return

    if not state.can_pass():
        await finish(uid, state, False, "分数不足无法通过")
        return

    state.que_idx += 1
    if state.que_idx >= len(state.que_list):
        passed = state.score >= state.pass_score
        await finish(uid, state, passed, "答题完成")
    else:
        q = questions[state.que_list[state.que_idx]]
        await _core.qq.send_private_msg(
            uid,
            get_msg("score_line", score=state.last_pts, total=state.score)
            + "\n\n" + build_question(q, state.que_idx + 1))

async def finish(uid, state: UserState, passed: bool, reason: str):
    # get_recorder() 也要在 try 里：xlsx 损坏时 ExcelRecorder 构造（load_workbook）
    # 就会抛异常 —— 放在 try 外面的话异常没人接，del users[uid] 走不到，
    # 这个用户会永远卡在「正在答题」里，重开答题都不行。
    try:
        recorder = get_recorder()
        # Excel 读写是阻塞操作，丢到线程执行，避免卡住事件循环；保存失败（如文件被占用）不影响主流程
        await asyncio.to_thread(recorder.record, str(uid), passed, state.score, state.answers)
    except Exception as e:
        logger.warning(f"写入答题记录失败: {e}")

    # 得分行+结论合成一条，和后面对题的消息保持同一个形状
    score_line = get_msg("score_line", score=state.last_pts, total=state.score)

    if passed:
        pass_qq.add(uid)
        if reason == "提前达到及格分":
            msg = get_msg("pass_early", score=state.score, group=_quiz_conf().get("group", 0))
        else:
            msg = get_msg("pass_complete", score=state.score, group=_quiz_conf().get("group", 0))
    else:
        if reason == "分数不足无法通过":
            msg = get_msg("fail_early", score=state.score)
        else:
            msg = get_msg("fail_complete", score=state.score)

    await _core.qq.send_private_msg(uid, score_line + "\n\n" + msg)

    del users[uid]
