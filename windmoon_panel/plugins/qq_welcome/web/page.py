# 入群欢迎 —— 群列表 + 每群一条欢迎语的后台页面
#
# 用普通字符串而不是 f-string：这段 JS 里满是 {}，f-string 会被当成占位符。


def get_html():
    return '''
<div class="space-y-6">
    <div>
        <h2 class="text-2xl font-bold text-dark">入群欢迎</h2>
        <p class="text-gray-500 mt-1">新人进群时发欢迎语，每个群可以单独写不同的文案</p>
    </div>

    <div class="bg-white rounded-xl shadow-sm p-6 border border-gray-100">
        <div class="flex items-center justify-between mb-4 flex-wrap gap-2">
            <h3 class="text-lg font-semibold text-dark">按群设置</h3>
            <div class="flex items-center space-x-2">
                <button id="wc-refresh" class="px-3 py-1.5 text-sm rounded-lg bg-gray-100 text-gray-700 hover:bg-gray-200 transition-all-300">
                    <i class="fa fa-refresh mr-1"></i>重新拉取群列表
                </button>
                <button id="wc-save" class="px-4 py-1.5 text-sm rounded-lg bg-primary text-white hover:bg-primary/90 transition-all-300">
                    保存
                </button>
            </div>
        </div>

        <div id="wc-notice" class="hidden text-sm rounded-lg px-3 py-2 mb-4"></div>

        <div id="wc-list" class="space-y-2 max-h-[55vh] overflow-auto border border-gray-100 rounded-lg p-3">
            <div class="text-center py-6 text-gray-400 text-sm">加载中...</div>
        </div>

        <div class="mt-4 pt-4 border-t border-gray-100">
            <label class="block text-sm font-medium text-gray-700 mb-2">手动添加群号</label>
            <div class="flex space-x-2">
                <input id="wc-manual" type="text" inputmode="numeric" placeholder="例如 619473451"
                       class="flex-1 px-3 py-2 border border-gray-300 rounded-lg shadow-sm text-sm focus:outline-none focus:ring-2 focus:ring-primary/50 focus:border-primary">
                <button id="wc-add" class="px-4 py-2 text-sm rounded-lg bg-gray-100 text-gray-700 hover:bg-gray-200 transition-all-300">添加</button>
            </div>
            <p class="text-xs text-gray-500 mt-2">群列表拉不到时（QQ 未连接）用得上。</p>
        </div>

        <div class="mt-4 text-xs text-gray-500 space-y-1">
            <p><i class="fa fa-info-circle mr-1"></i>
               <strong>没勾选的群不会发欢迎语</strong> —— 包括以后新加入的群。</p>
            <p><i class="fa fa-code mr-1"></i>
               文案里的 <code class="px-1 bg-gray-100 rounded">{uid}</code> 会替换成新成员的 QQ 号；
               可以直接写 CQ 码，比如 <code class="px-1 bg-gray-100 rounded">[CQ:at,qq={uid}]</code>。</p>
            <p><i class="fa fa-save mr-1"></i>保存后立即生效，不用重载插件。</p>
        </div>
    </div>
</div>

<script>
(function() {
var API = '/qq_welcome/api/groups';
var rows = [];

function esc(s) {
    var d = document.createElement('div');
    d.textContent = s == null ? '' : String(s);
    return d.innerHTML;
}

function setNotice(text, kind) {
    var el = document.getElementById('wc-notice');
    if (!el) return;
    if (!text) { el.classList.add('hidden'); return; }
    el.className = 'text-sm rounded-lg px-3 py-2 mb-4 ' + (kind === 'warn'
        ? 'bg-amber-50 text-amber-700 border border-amber-200'
        : 'bg-blue-50 text-blue-700 border border-blue-200');
    el.textContent = text;
}

function render() {
    var list = document.getElementById('wc-list');
    if (!list) return;
    if (!rows.length) {
        list.innerHTML = '<div class="text-center py-6 text-gray-400 text-sm">没有可选的群。请用下面的输入框手动添加群号。</div>';
        return;
    }
    list.innerHTML = '';
    rows.forEach(function(row) {
        var wrap = document.createElement('div');
        wrap.className = 'flex items-center gap-3 px-2 py-2 rounded-lg hover:bg-gray-50';

        var cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.className = 'wc-check w-4 h-4 flex-shrink-0 rounded border-gray-300 text-primary focus:ring-primary/50';
        cb.checked = !!row.enabled;
        cb.dataset.gid = row.id;

        var label = document.createElement('div');
        label.className = 'w-56 flex-shrink-0 text-sm text-dark truncate';
        var tail = '';
        if (row.source === 'configured') {
            tail = ' <span class="text-xs text-amber-600">不在群列表里</span>';
        } else if (row.source === 'cached') {
            tail = ' <span class="text-xs text-gray-400">来自缓存</span>';
        }
        label.innerHTML = esc(row.id) + (row.name ? '（' + esc(row.name) + '）' : '') + tail;
        label.title = String(row.id) + (row.name ? ' ' + row.name : '');

        var input = document.createElement('input');
        input.type = 'text';
        input.className = 'wc-msg flex-1 px-3 py-1.5 border border-gray-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-primary/50 focus:border-primary';
        input.placeholder = '欢迎语，例如 欢迎 [CQ:at,qq={uid}] 加入~';
        input.value = row.message || '';
        input.dataset.gid = row.id;

        // 文案是外部数据（用户自己写的），用 value 而不是 innerHTML
        cb.addEventListener('change', function() {
            input.disabled = !cb.checked;
            if (cb.checked && !input.value.trim()) input.focus();
        });
        input.disabled = !cb.checked;

        wrap.appendChild(cb);
        wrap.appendChild(label);
        wrap.appendChild(input);
        list.appendChild(wrap);
    });
}

function load() {
    setNotice('', '');
    fetch(API).then(function(r) { return r.json(); }).then(function(res) {
        if (!res.success) { setNotice(res.message || '加载失败', 'warn'); return; }
        rows = res.groups || [];
        render();
        if (res.notice) setNotice(res.notice, 'warn');
    }).catch(function(e) { setNotice('加载失败: ' + e.message, 'warn'); });
}

function collect() {
    var out = [];
    var checks = document.querySelectorAll('.wc-check');
    for (var i = 0; i < checks.length; i++) {
        var gid = parseInt(checks[i].dataset.gid, 10);
        if (isNaN(gid)) continue;
        var input = document.querySelector('.wc-msg[data-gid="' + gid + '"]');
        var msg = input ? input.value.trim() : '';
        if (checks[i].checked && !msg) {
            alert('群 ' + gid + ' 勾了启用但没写欢迎语');
            return null;
        }
        out.push({ id: gid, enabled: checks[i].checked, message: msg });
    }
    return out;
}

function save() {
    var body = collect();
    if (body === null) return;
    var active = body.filter(function(r) { return r.enabled; }).length;
    if (!confirm(active ? '确认保存？这 ' + active + ' 个群会发欢迎语。'
                        : '确认保存？没有任何群启用，现在不会发欢迎语。')) return;

    var btn = document.getElementById('wc-save');
    btn.disabled = true;
    btn.innerHTML = '<i class="fa fa-spinner fa-spin mr-1"></i> 保存中...';
    fetch(API, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ groups: body })
    }).then(function(r) { return r.json(); }).then(function(res) {
        if (!res.success) { alert(res.message || '保存失败'); return; }
        setNotice(res.message || '已保存', '');
        load();
    }).catch(function() { alert('保存失败'); }).finally(function() {
        btn.disabled = false;
        btn.textContent = '保存';
    });
}

function addManual() {
    var input = document.getElementById('wc-manual');
    if (!input) return;
    var raw = (input.value || '').trim();
    if (!/^\\d+$/.test(raw)) { alert('群号必须是纯数字'); return; }
    var gid = parseInt(raw, 10);
    var existing = null;
    for (var i = 0; i < rows.length; i++) { if (rows[i].id === gid) existing = rows[i]; }
    if (existing) {
        existing.enabled = true;
    } else {
        rows.push({ id: gid, name: '', source: 'configured', enabled: true, message: '' });
    }
    input.value = '';
    render();
    var cb = document.querySelector('.wc-check[data-gid="' + gid + '"]');
    if (cb) cb.checked = true;
    var msg = document.querySelector('.wc-msg[data-gid="' + gid + '"]');
    if (msg) { msg.disabled = false; msg.focus(); }
}

function bindWelcome() {
    var b = document.getElementById('wc-refresh');
    if (b) b.addEventListener('click', load);
    b = document.getElementById('wc-save');
    if (b) b.addEventListener('click', save);
    b = document.getElementById('wc-add');
    if (b) b.addEventListener('click', addManual);
    var manual = document.getElementById('wc-manual');
    if (manual) manual.addEventListener('keydown', function(e) {
        if (e.key === 'Enter') { e.preventDefault(); addManual(); }
    });
    load();
}

// 本页是 AJAX 注入的，注入时 DOMContentLoaded 早已触发 —— 按 readyState 决定
if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bindWelcome);
} else {
    bindWelcome();
}
})();
</script>
'''
