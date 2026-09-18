import asyncio
import logging
import random
import json
import os

from .excel_recorder import get_recorder, get_passed_qqs

api = None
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
        self.max_possible = sum(questions[i]["score"] for i in que_list)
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

def load_ignore_qq():
    """从 config.json 读取忽略名单（这些 QQ 私聊 bot 不会触发答题）。
    每次调用都重新读取文件，方便手动改完 config.json 立即生效，无需重启。"""
    try:
        with open(os.path.join(PLUGIN_DIR, "config.json"), "r", encoding="utf-8") as f:
            cfg = json.load(f)
        result = set()
        for q in cfg.get("quiz", {}).get("ignore_qq", []):
            try:
                result.add(int(q))
            except (ValueError, TypeError):
                pass
        return result
    except Exception:
        return set()

def load_review_group():
    """从 config.json 读取审核群群号集合（临时会话要从这些群发起才允许触发答题）。
    支持写单个群号或群号列表；每次调用都重新读取文件，改完 config.json 立即生效，
    无需重启。未配置 review_group 时回退到 quiz.group，保持旧行为。"""
    try:
        with open(os.path.join(PLUGIN_DIR, "config.json"), "r", encoding="utf-8") as f:
            quiz_cfg = json.load(f).get("quiz", {})
    except Exception:
        return set()
    raw = quiz_cfg.get("review_group", quiz_cfg.get("group"))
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
    except:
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
    """当前的 quiz 配置段。QQ 连接本身已归系统层，这里只剩答题相关的设置。"""
    return (config or {}).get("quiz", {})


def get_page_html():
    return """
    <div class="container-fluid">
    <h4>
        <i class="bi bi-chat-square-text-fill"></i> 
        QQ答题审核系统 
        <span class="badge-bot ms-3"><i class="bi bi-arrow-repeat me-1"></i> 实时监控 · 5s更新</span>
    </h4>

    <div class="tab-content mt-4" id="quizTabContent">
        <!-- 状态监控 Tab -->
        <div class="tab-pane fade show active" id="status-pane" role="tabpanel">
            <div class="row g-4">
                <div class="col-md-6">
                    <div class="card h-100">
                        <div class="card-header">
                            <i class="bi bi-bar-chart-steps"></i> 实时统计
                        </div>
                        <div class="card-body">
                            <div class="stat-grid">
                                <div class="stat-item">
                                    <div class="stat-number" id="pass-count">0</div>
                                    <div class="stat-label"><i class="bi bi-check-circle-fill text-success me-1"></i>已通过</div>
                                </div>
                                <div class="stat-item">
                                    <div class="stat-number" id="active-count">0</div>
                                    <div class="stat-label"><i class="bi bi-pencil-square text-primary me-1"></i>正在答题</div>
                                </div>
                                <div class="stat-item">
                                    <div class="stat-number" id="pre-count">0</div>
                                    <div class="stat-label"><i class="bi bi-hourglass-split text-warning me-1"></i>等待开始</div>
                                </div>
                            </div>
                            <div class="footer-note mt-3">
                                <span><i class="bi bi-dot"></i> 自动刷新进行中</span>
                                <span><i class="bi bi-clock-history"></i> <span id="refresh-indicator">刚刚更新</span></span>
                            </div>
                        </div>
                    </div>
                </div>
                <div class="col-md-6">
                    <div class="card h-100">
                        <div class="card-header">
                            <i class="bi bi-sliders2"></i> 当前配置
                        </div>
                        <div class="card-body">
                            <div class="d-flex flex-wrap gap-4">
                                <div><span class="text-secondary">📋 题目数量</span> <br><span class="fs-3 fw-semibold" id="que-count">10</span></div>
                                <div><span class="text-secondary">🎯 及格分数</span> <br><span class="fs-3 fw-semibold" id="pass-score">8</span></div>
                                <div><span class="text-secondary">👥 目标群号</span> <br><span class="fs-5 fw-semibold" id="group-id">-</span></div>
                            </div>
                            <div class="mt-3 text-muted small">
                                <i class="bi bi-info-circle"></i> 配置通过后端同步
                            </div>
                        </div>
                    </div>
                </div>
            </div>

            <div class="row mt-4">
                <div class="col-12">
                    <div class="card">
                        <div class="card-header">
                            <i class="bi bi-people-fill"></i> 已通过用户列表
                            <span class="badge bg-light text-dark ms-2" id="pass-count-badge">0</span>
                        </div>
                        <div class="card-body p-0">
                            <div class="table-responsive" style="max-height: 320px; border-radius: 0 0 1.2rem 1.2rem;">
                                <table class="table table-hover align-middle mb-0" id="pass-table">
                                    <thead><tr><th><i class="bi bi-qq me-1"></i>QQ号</th></tr></thead>
                                    <tbody></tbody>
                                </table>
                            </div>
                            <div class="p-3 small text-muted border-top" id="pass-footer">
                                仅展示已通过用户，共 <span id="pass-total">0</span> 人
                            </div>
                        </div>
                    </div>
                </div>
            </div>
        </div>

        <!-- 答题记录 Tab -->
        <div class="tab-pane fade" id="records-pane" role="tabpanel">
            <div class="card">
                <div class="card-header">
                    <i class="bi bi-journal-text"></i> 答题记录表
                    <button class="btn btn-sm btn-primary ms-auto" onclick="refreshRecords()">
                        <i class="bi bi-arrow-clockwise me-1"></i>刷新
                    </button>
                </div>
                <div class="card-body p-0">
                    <div class="table-responsive" style="max-height: 500px; border-radius: 0;">
                        <table class="table table-striped table-bordered mb-0" id="records-table">
                            <thead id="records-header"></thead>
                            <tbody id="records-body"></tbody>
                        </table>
                    </div>
                    <div class="p-3 small text-muted d-flex justify-content-between align-items-center" id="records-info">
                        加载中...
                    </div>
                </div>
            </div>
        </div>

        <!-- 消息配置 Tab -->
        <div class="tab-pane fade" id="settings-pane" role="tabpanel">
            <div class="card">
                <div class="card-header">
                    <i class="bi bi-chat-dots-fill"></i> 消息模板设置
                    <button class="btn btn-sm btn-success ms-auto" onclick="saveSettings()">
                        <i class="bi bi-check-lg me-1"></i>保存配置
                    </button>
                </div>
                <div class="card-body" id="settings-form-container">
                    <div id="settings-form" class="list-limited" style="max-height: 600px; padding-right: 4px;"></div>
                    <p class="text-muted mt-3 small" id="settings-info">
                        <i class="bi bi-info-circle"></i> 编辑后点击保存，变量请参考标签说明
                    </p>
                </div>
            </div>
        </div>
    </div>
</div>

<style>
    /* 自定义微调：保证在嵌入页面中依然美观，不依赖外部链接 */
    body {
        background-color: #f8fafc;
        font-family: system-ui, -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', sans-serif;
    }
    .container-fluid {
        max-width: 1600px;
        margin: 0 auto;
        padding: 1.5rem 1.5rem;
    }
    h4 {
        font-weight: 600;
        color: #0a3b5c;
        display: flex;
        align-items: center;
        gap: 0.5rem;
        margin-bottom: 1.5rem;
        border-left: 5px solid #0d6efd;
        padding-left: 1rem;
    }
    h4 i {
        font-size: 2rem;
        color: #0d6efd;
    }
    .card {
        border: none;
        border-radius: 1.2rem;
        box-shadow: 0 10px 25px -5px rgba(0,0,0,0.05), 0 8px 10px -6px rgba(0,0,0,0.02);
        transition: transform 0.15s ease, box-shadow 0.2s;
        background: rgba(255,255,255,0.9);
        backdrop-filter: blur(2px);
        height: 100%;
    }
    .card:hover {
        box-shadow: 0 20px 30px -10px rgba(0,80,200,0.15);
    }
    .card-header {
        background-color: transparent;
        border-bottom: 1px solid rgba(0,0,0,0.05);
        font-weight: 600;
        font-size: 1.1rem;
        padding: 1rem 1.5rem;
        color: #1e4660;
        letter-spacing: -0.01em;
        display: flex;
        align-items: center;
        gap: 0.5rem;
    }
    .card-header i {
        font-size: 1.4rem;
        color: #0d6efd;
    }
    .card-body {
        padding: 1.5rem;
    }
    .stat-grid {
        display: flex;
        flex-wrap: wrap;
        gap: 1.2rem;
    }
    .stat-item {
        flex: 1 1 130px;
        background: #f9fcff;
        border-radius: 1.2rem;
        padding: 1rem 1rem;
        text-align: center;
        border: 1px solid rgba(13,110,253,0.1);
        transition: background 0.2s;
    }
    .stat-item:hover {
        background: #e7f1ff;
    }
    .stat-number {
        font-size: 2.2rem;
        font-weight: 700;
        line-height: 1.2;
        color: #0b5ed7;
    }
    .stat-label {
        font-size: 0.85rem;
        text-transform: uppercase;
        letter-spacing: 0.5px;
        color: #5f6c80;
    }
    .table-responsive {
        border-radius: 0.8rem;
        margin-top: 0.5rem;
        max-height: 400px;
        overflow-y: auto;
        border: 1px solid #e9edf2;
    }
    .table {
        margin-bottom: 0;
        font-size: 0.9rem;
    }
    .table thead th {
        position: sticky;
        top: 0;
        background-color: #f1f6fd;
        color: #1a4b75;
        font-weight: 500;
        border-bottom: 2px solid #d4deec;
        z-index: 10;
        padding: 0.85rem 0.75rem;
    }
    .table tbody td {
        padding: 0.75rem 0.75rem;
        vertical-align: middle;
        border-color: #edeff2;
    }
    .table tbody tr:hover td {
        background-color: #f6faff;
    }
    .msg-item {
        background: #fafdff;
        border-radius: 1rem;
        padding: 1rem 1.2rem;
        margin-bottom: 1rem;
        border: 1px solid #e2eaf2;
    }
    .msg-item label {
        font-weight: 600;
        color: #1a4b75;
        margin-bottom: 0.3rem;
        display: block;
        font-size: 0.95rem;
    }
    .msg-item small {
        color: #4d6a85;
        margin-top: 0.25rem;
        display: block;
        font-size: 0.8rem;
    }
    .msg-item textarea {
        border-radius: 0.8rem;
        border-color: #cbd5e1;
        background: white;
        font-size: 0.9rem;
        padding: 0.6rem 1rem;
        resize: vertical;
        min-height: 70px;
    }
    .msg-item textarea:focus {
        border-color: #0d6efd;
        box-shadow: 0 0 0 3px rgba(13,110,253,0.15);
    }
    .btn {
        border-radius: 0.7rem;
        padding: 0.45rem 1.2rem;
        font-weight: 500;
        transition: all 0.15s;
    }
    .btn-primary {
        background: #0d6efd;
        border: none;
    }
    .btn-primary:hover {
        background: #0b5ed7;
        transform: translateY(-1px);
        box-shadow: 0 10px 15px -5px #0b5ed7;
    }
    .btn-success {
        background: #1b9e5c;
        border: none;
    }
    .btn-success:hover {
        background: #168b4e;
        box-shadow: 0 8px 14px -6px #1b9e5c;
    }
    .badge-bot {
        background: #e5f2ff;
        color: #0554a5;
        padding: 0.4rem 0.9rem;
        border-radius: 2rem;
        font-size: 0.75rem;
        font-weight: 500;
    }
    .footer-note {
        font-size: 0.75rem;
        color: #8a9bb0;
        display: flex;
        justify-content: space-between;
        align-items: center;
        margin-top: 0.5rem;
    }
    .nav-tabs .nav-link {
        border: none;
        font-weight: 500;
        color: #4b6584;
        padding: 0.7rem 1.5rem;
        border-radius: 2rem 2rem 0 0;
        background: transparent;
    }
    .nav-tabs .nav-link.active {
        background: white;
        color: #0d6efd;
        font-weight: 600;
        box-shadow: 0 -2px 10px rgba(0,0,0,0.02);
        border-bottom: 3px solid #0d6efd;
    }
    .tab-content {
        background: transparent;
    }
    .list-limited {
        max-height: 300px;
        overflow-y: auto;
        border-radius: 0.8rem;
        scrollbar-width: thin;
    }
    .empty-message {
        color: #8899b0;
        text-align: center;
        padding: 2rem;
        font-style: italic;
    }
</style>

<script>
    // 工具函数：简单转义 HTML
    function escapeHtml(unsafe) {
        return unsafe
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#039;");
    }

    // 状态监控刷新
    function refreshStatus() {
        fetch('/quiz_status')
            .then(r => r.json())
            .then(data => {
                document.getElementById('pass-count').textContent = data.pass_count || 0;
                document.getElementById('active-count').textContent = data.active_count || 0;
                document.getElementById('pre-count').textContent = data.pre_count || 0;
                document.getElementById('que-count').textContent = data.que_count || 10;
                document.getElementById('pass-score').textContent = data.pass_score || 8;
                document.getElementById('group-id').textContent = data.group_id || '-';

                let tbody = document.querySelector('#pass-table tbody');
                let passList = data.pass_list || [];
                if (passList.length) {
                    tbody.innerHTML = passList.map(qq => '<tr><td><i class="bi bi-person-badge me-2 text-primary"></i>' + qq + '</td></tr>').join('');
                } else {
                    tbody.innerHTML = '<tr><td class="empty-message">暂无已通过用户</td></tr>';
                }

                document.getElementById('pass-total').textContent = passList.length;
                document.getElementById('pass-count-badge').textContent = passList.length;
                document.getElementById('refresh-indicator').innerHTML = '最后更新: ' + new Date().toLocaleTimeString();
            })
            .catch(() => {
                document.getElementById('refresh-indicator').innerHTML = '更新失败';
            });
    }

    refreshStatus();
    setInterval(refreshStatus, 5000);

    // 答题记录刷新
    function refreshRecords() {
        const infoEl = document.getElementById('records-info');
        infoEl.innerHTML = '<i class="bi bi-spinner spin me-1"></i>加载中...';
        fetch('/quiz_records')
            .then(r => r.json())
            .then(data => {
                if (data.error) {
                    infoEl.innerHTML = '<i class="bi bi-exclamation-triangle text-warning"></i> ' + escapeHtml(data.error);
                    return;
                }
                let header = document.getElementById('records-header');
                let body = document.getElementById('records-body');

                if (data.headers && data.headers.length) {
                    header.innerHTML = '<tr>' + data.headers.map(h => '<th>' + (h ? escapeHtml(h) : '') + '</th>').join('') + '</tr>';
                } else {
                    header.innerHTML = '<tr><th>记录</th></tr>';
                }

                if (data.rows && data.rows.length) {
                    body.innerHTML = data.rows.map(row =>
                        '<tr>' + row.map(cell => '<td>' + (cell ? escapeHtml(String(cell)) : '') + '</td>').join('') + '</tr>'
                    ).join('');
                    infoEl.innerHTML = '<i class="bi bi-database me-1"></i>共 ' + data.rows.length + ' 条记录';
                } else {
                    body.innerHTML = '<tr><td colspan="99" class="empty-message">✨ 暂无答题记录</td></tr>';
                    infoEl.innerHTML = '<i class="bi bi-inbox"></i> 暂无记录';
                }
            })
            .catch(err => {
                document.getElementById('records-info').innerHTML = '<i class="bi bi-bug"></i> 加载失败: ' + escapeHtml(err.message);
            });
    }

    // 消息配置加载
    const msgLabels = {
        'welcome': '欢迎消息',
        'start': '开始答题 (变量: {count}题数, {score}及格分)',
        'already_passed': '已通过提示',
        'score_line': '得分提示 (变量: {score}本题得分, {total}当前得分)',
        'multi_hint': '多选题提示',
        'multi_selected': '已选提示 (变量: {selected})',
        'invalid_option': '无效选项提示',
        'pass_early': '提前通过 (变量: {score}, {group})',
        'pass_complete': '答完通过 (变量: {score}, {group})',
        'fail_early': '提前失败 (变量: {score})',
        'fail_complete': '答完失败 (变量: {score})',
        'reject_reason': '拒绝入群原因'
    };

    function loadSettings() {
        fetch('/quiz_settings')
            .then(r => r.json())
            .then(data => {
                let form = document.getElementById('settings-form');
                let html = '';
                for (let key in msgLabels) {
                    let val = (data.messages && data.messages[key]) ? data.messages[key] : '';
                    let escapedVal = escapeHtml(val);
                    html += '<div class="msg-item">';
                    html += '<label for="msg-' + key + '"><i class="bi bi-chat me-1 text-primary"></i>' + msgLabels[key] + '</label>';
                    html += '<textarea class="form-control" id="msg-' + key + '" rows="2">' + escapedVal + '</textarea>';
                    if (msgLabels[key].includes('{')) {
                        let hint = msgLabels[key].match(/\\{.*?\\}/g);
                        if (hint) {
                            html += '<small>可用变量: ' + hint.join(' ') + '</small>';
                        }
                    }
                    html += '</div>';
                }
                form.innerHTML = html;
                document.getElementById('settings-info').innerHTML = '<i class="bi bi-check-circle"></i> 配置加载完成';
            })
            .catch(err => {
                document.getElementById('settings-info').innerHTML = '<i class="bi bi-exclamation-triangle"></i> 加载失败';
            });
    }

    function saveSettings() {
        let messages = {};
        for (let key in msgLabels) {
            let textarea = document.getElementById('msg-' + key);
            if (textarea) {
                messages[key] = textarea.value;
            }
        }
        document.getElementById('settings-info').innerHTML = '<i class="bi bi-cloud-upload"></i> 保存中...';
        fetch('/quiz_settings', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ messages: messages })
        })
        .then(r => r.json())
        .then(data => {
            if (data.success) {
                document.getElementById('settings-info').innerHTML = '<i class="bi bi-check-circle-fill text-success"></i> 保存成功';
            } else {
                document.getElementById('settings-info').innerHTML = '<i class="bi bi-x-circle-fill text-danger"></i> 保存失败: ' + (data.error || '');
            }
        })
        .catch(err => {
            document.getElementById('settings-info').innerHTML = '<i class="bi bi-bug"></i> 请求异常: ' + err.message;
        });
    }
</script>
    """



def init(api_obj, coreapi_obj=None):
    global api, _core, logger, config, questions
    api = api_obj
    _core = coreapi_obj
    logger = api.get_Logger()

    config = load_config()
    questions = load_questions()

    # 重启后从答题记录回灌已通过名单，避免已通过的人入群申请被拒
    try:
        passed = get_passed_qqs()
        pass_qq.update(passed)
        logger.info(f"已从答题记录回灌 {len(passed)} 个通过用户")
    except Exception as e:
        logger.warning(f"回灌通过名单失败: {e}")

    api.register_AJAX_webpage(get_page_html(), "quiz_page")
    api.register_sidebar("答题审核", "fa-question-circle", "quiz_page")

    api.register_webpage(status_api, "/quiz_status", methods=['GET'])
    api.register_webpage(records_api, "/quiz_records", methods=['GET'])
    api.register_webpage(settings_api, "/quiz_settings", methods=['GET', 'POST'])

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
    quiz_config = config.get("quiz", {})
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
            if "messages" in data:
                config["messages"] = data["messages"]
                config_path = os.path.join(PLUGIN_DIR, "config.json")
                with open(config_path, "w", encoding="utf-8") as f:
                    json.dump(config, f, ensure_ascii=False, indent=4)
                return jsonify({"success": True})
            return jsonify({"success": False, "error": "无效数据"})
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
                    pts = calc_multi_score(q, selected)
                    ans_str = "".join(chr(65 + i) for i in sorted(selected))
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
        # 猜字段不如直接看一条真实报文。
        try:
            _raw_dump = json.dumps(ev.data, ensure_ascii=False)
        except Exception:
            _raw_dump = repr(ev.data)
        logger.info(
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
    recorder = get_recorder()
    # Excel 读写是阻塞操作，丢到线程执行，避免卡住事件循环；保存失败（如文件被占用）不影响主流程
    try:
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
