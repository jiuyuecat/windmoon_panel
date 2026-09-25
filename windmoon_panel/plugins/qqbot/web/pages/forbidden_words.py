# 由 web_pages.py 拆分而来（C2）：后台「forbidden_words」页面 HTML/JS 生成

def _get_forbidden_words_html():
    return '''
<style>
.fw-wrap {
    background: #fff;
    border-radius: 12px;
    box-shadow: 0 2px 12px rgba(0,0,0,0.08);
    padding: 28px;
    max-width: 720px;
    margin: 20px auto;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
}
.fw-wrap h3 {
    margin: 0 0 20px 0;
    font-size: 20px;
    color: #1f2937;
    border-left: 4px solid #ef4444;
    padding-left: 12px;
}
.fw-input-row {
    display: flex;
    gap: 10px;
    margin-bottom: 20px;
}
.fw-input-row input {
    flex: 1;
    padding: 10px 14px;
    border: 1px solid #d1d5db;
    border-radius: 8px;
    font-size: 14px;
    color: #374151;
    background: #fff;
    transition: border-color 0.2s, box-shadow 0.2s;
    box-sizing: border-box;
}
.fw-input-row input:focus {
    outline: none;
    border-color: #ef4444;
    box-shadow: 0 0 0 3px rgba(239,68,68,0.1);
}
.fw-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    padding: 8px 16px;
    border: none;
    border-radius: 8px;
    font-size: 13px;
    font-weight: 500;
    cursor: pointer;
    transition: all 0.15s;
    white-space: nowrap;
}
.fw-btn-add {
    background: linear-gradient(135deg, #ef4444 0%, #dc2626 100%);
    color: #fff;
    box-shadow: 0 4px 6px -1px rgba(220,38,38,0.2);
}
.fw-btn-add:hover {
    transform: translateY(-1px);
    box-shadow: 0 6px 12px -2px rgba(220,38,38,0.25);
}
.fw-btn-add:active { transform: translateY(0); }
.fw-btn-edit {
    background: #f3f4f6;
    color: #4b5563;
    border: 1px solid #e5e7eb;
    padding: 5px 10px;
    font-size: 12px;
}
.fw-btn-edit:hover { background: #e5e7eb; color: #1f2937; }
.fw-btn-del {
    background: #fef2f2;
    color: #ef4444;
    border: 1px solid #fecaca;
    padding: 5px 10px;
    font-size: 12px;
}
.fw-btn-del:hover { background: #fee2e2; color: #dc2626; }
.fw-btn-save {
    background: #f0fdf4;
    color: #16a34a;
    border: 1px solid #bbf7d0;
    padding: 5px 10px;
    font-size: 12px;
}
.fw-btn-save:hover { background: #dcfce7; color: #15803d; }
.fw-btn-cancel {
    background: #f3f4f6;
    color: #6b7280;
    border: 1px solid #e5e7eb;
    padding: 5px 10px;
    font-size: 12px;
}
.fw-btn-cancel:hover { background: #e5e7eb; color: #374151; }
.fw-list-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 10px;
}
.fw-list-header span {
    font-size: 13px;
    color: #6b7280;
}
.fw-list {
    border: 1px solid #e5e7eb;
    border-radius: 10px;
    overflow: hidden;
    max-height: 420px;
    overflow-y: auto;
}
.fw-list::-webkit-scrollbar { width: 6px; }
.fw-list::-webkit-scrollbar-thumb { background: #d1d5db; border-radius: 3px; }
.fw-list::-webkit-scrollbar-track { background: transparent; }
.fw-item {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 12px 16px;
    border-bottom: 1px solid #f3f4f6;
    transition: background 0.15s;
}
.fw-item:last-child { border-bottom: none; }
.fw-item:hover { background: #fafafa; }
.fw-item-word {
    flex: 1;
    font-size: 14px;
    color: #374151;
    font-family: "SF Mono", Monaco, Inconsolata, "Fira Code", monospace;
    word-break: break-all;
    margin-right: 12px;
}
.fw-item-edit-input {
    flex: 1;
    padding: 5px 10px;
    border: 1px solid #ef4444;
    border-radius: 6px;
    font-size: 14px;
    color: #374151;
    font-family: "SF Mono", Monaco, Inconsolata, "Fira Code", monospace;
    margin-right: 12px;
    box-sizing: border-box;
    box-shadow: 0 0 0 3px rgba(239,68,68,0.1);
}
.fw-item-edit-input:focus { outline: none; }
.fw-item-actions {
    display: flex;
    gap: 6px;
    flex-shrink: 0;
}
.fw-empty {
    text-align: center;
    padding: 40px 20px;
    color: #9ca3af;
    font-size: 14px;
}
.fw-empty i { font-size: 28px; display: block; margin-bottom: 10px; color: #d1d5db; }
.fw-toast {
    position: fixed;
    top: 20px;
    right: 20px;
    padding: 12px 20px;
    border-radius: 8px;
    font-size: 13px;
    font-weight: 500;
    z-index: 9999;
    transform: translateX(120%);
    transition: transform 0.3s cubic-bezier(0.34, 1.56, 0.64, 1);
    box-shadow: 0 8px 24px rgba(0,0,0,0.12);
}
.fw-toast.show { transform: translateX(0); }
.fw-toast-success { background: #ecfdf5; color: #059669; border: 1px solid #a7f3d0; }
.fw-toast-error { background: #fef2f2; color: #dc2626; border: 1px solid #fecaca; }

/* ---- 检测设置（总开关 + 匹配方式） ---- */
.fw-settings {
    margin-top: 24px;
    border-top: 1px solid #f3f4f6;
    padding-top: 8px;
}
.fw-settings-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    padding: 14px 0;
    border-bottom: 1px solid #f9fafb;
}
.fw-settings-row:last-child { border-bottom: none; }
.fw-settings-label { display: flex; flex-direction: column; gap: 3px; }
.fw-settings-title { font-size: 14px; font-weight: 600; color: #374151; }
.fw-settings-desc { font-size: 12px; color: #9ca3af; line-height: 1.5; }
.fw-settings-ctl { display: flex; align-items: center; gap: 10px; flex-shrink: 0; }
.fw-settings-state { font-size: 13px; color: #6b7280; }
.fw-switch { position: relative; display: inline-block; width: 46px; height: 24px; cursor: pointer; }
.fw-switch input { display: none; }
.fw-slider {
    position: absolute;
    inset: 0;
    background: #d1d5db;
    border-radius: 24px;
    transition: background 0.2s;
}
.fw-slider::before {
    content: "";
    position: absolute;
    height: 18px;
    width: 18px;
    left: 3px;
    top: 3px;
    background: #fff;
    border-radius: 50%;
    transition: transform 0.2s;
}
.fw-switch input:checked + .fw-slider { background: #ef4444; }
.fw-switch input:checked + .fw-slider::before { transform: translateX(22px); }
.fw-mode-btn {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 2px;
    padding: 7px 14px;
    border: 2px solid #e5e7eb;
    border-radius: 10px;
    background: #fff;
    cursor: pointer;
    font-family: inherit;
    transition: all 0.15s;
}
.fw-mode-btn span { font-size: 13px; font-weight: 600; color: #6b7280; }
.fw-mode-btn small { font-size: 11px; color: #9ca3af; }
.fw-mode-btn:hover { border-color: #fca5a5; }
.fw-mode-btn.active {
    border-color: #ef4444;
    background: linear-gradient(135deg, #fef2f2 0%, #fee2e2 100%);
}
.fw-mode-btn.active span { color: #b91c1c; }
.fw-mode-btn.active small { color: #dc2626; }

</style>

<!-- 违禁词基础管理 -->
<div class="fw-wrap">
    <h3><i class="fa fa-ban" style="margin-right:8px;font-size:18px;vertical-align:middle;"></i>违禁词管理</h3>
    <div class="fw-input-row">
        <input id="fw-new-input" type="text" placeholder="输入新的违禁词..." />
        <button class="fw-btn fw-btn-add" id="fw-add-btn"><i class="fa fa-plus"></i> 添加</button>
    </div>
    <div class="fw-list-header">
        <span id="fw-count">共 0 个违禁词</span>
    </div>
    <div class="fw-list" id="fw-list"></div>

    <!-- 检测设置：总开关 + 匹配模式 -->
    <div class="fw-settings">
        <div class="fw-settings-row">
            <div class="fw-settings-label">
                <span class="fw-settings-title">违禁词检测</span>
                <span class="fw-settings-desc">关闭后群里不再检测、不撤回、不处罚</span>
            </div>
            <div class="fw-settings-ctl">
                <span class="fw-settings-state" id="fw-enabled-label">已启用</span>
                <label class="fw-switch">
                    <input type="checkbox" id="fw-enabled" checked />
                    <span class="fw-slider"></span>
                </label>
            </div>
        </div>
        <div class="fw-settings-row">
            <div class="fw-settings-label">
                <span class="fw-settings-title">匹配方式</span>
                <span class="fw-settings-desc">关键词：出现即算（「妈妈好」也中）；全量：整条消息必须完全等于违禁词</span>
            </div>
            <div class="fw-settings-ctl">
                <button class="fw-mode-btn active" id="fw-mode-keyword">
                    <span>关键词匹配</span><small>子串包含</small>
                </button>
                <button class="fw-mode-btn" id="fw-mode-full">
                    <span>全量匹配</span><small>整条相等</small>
                </button>
            </div>
        </div>
    </div>
</div>

<div class="fw-toast" id="fw-toast"></div>
<script>
(function(){
    var API = '/qqbot_api/forbidden_words';
    var SET_API = '/qqbot_api/forbidden_settings';
    var words = [];
    var settings = { enabled: true, mode: 'keyword' };
    var toastTimer = null;

    function showToast(msg, type) {
        var el = document.getElementById('fw-toast');
        el.innerText = msg;
        el.className = 'fw-toast fw-toast-' + (type || 'success') + ' show';
        clearTimeout(toastTimer);
        toastTimer = setTimeout(function(){ el.className = 'fw-toast'; }, 2500);
    }

    function escHtml(s) {
        var d = document.createElement('div');
        d.appendChild(document.createTextNode(s));
        return d.innerHTML;
    }

    /* ---- 违禁词基础管理 ---- */
    function render() {
        var list = document.getElementById('fw-list');
        var countEl = document.getElementById('fw-count');
        countEl.innerText = '共 ' + words.length + ' 个违禁词';
        if (!words.length) {
            list.innerHTML = '<div class="fw-empty"><i class="fa fa-shield"></i>暂无违禁词</div>';
            return;
        }
        var html = '';
        for (var i = 0; i < words.length; i++) {
            html += '<div class="fw-item" data-idx="' + i + '">' +
                '<span class="fw-item-word">' + escHtml(words[i]) + '</span>' +
                '<span class="fw-item-actions">' +
                '<button class="fw-btn fw-btn-edit" data-act="edit" data-idx="' + i + '"><i class="fa fa-pencil"></i> 编辑</button>' +
                '<button class="fw-btn fw-btn-del" data-act="del" data-idx="' + i + '"><i class="fa fa-trash-o"></i> 删除</button>' +
                '</span></div>';
        }
        list.innerHTML = html;
    }

    function loadWords() {
        fetch(API).then(function(r){ return r.json(); }).then(function(d){
            words = d.words || [];
            render();
        }).catch(function(e){ showToast('加载失败: ' + e, 'error'); });
    }

    function saveWords(msg) {
        fetch(API, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({words: words})
        }).then(function(r){ return r.json(); }).then(function(d){
            showToast(msg || d.msg || '保存成功', 'success');
        }).catch(function(e){ showToast('保存失败: ' + e, 'error'); });
    }

    function addWord() {
        var input = document.getElementById('fw-new-input');
        var val = input.value.trim();
        if (!val) { showToast('请输入违禁词', 'error'); return; }
        for (var i = 0; i < words.length; i++) {
            if (words[i].toUpperCase() === val.toUpperCase()) { showToast('该违禁词已存在', 'error'); return; }
        }
        words.push(val);
        input.value = '';
        render();
        saveWords('已添加: ' + val);
    }

    function startEdit(idx) {
        var item = document.querySelector('.fw-item[data-idx="' + idx + '"]');
        if (!item) return;
        var oldWord = words[idx];
        item.innerHTML = '<input class="fw-item-edit-input" type="text" value="' + escHtml(oldWord) + '" />' +
            '<span class="fw-item-actions">' +
            '<button class="fw-btn fw-btn-save" data-act="save" data-idx="' + idx + '"><i class="fa fa-check"></i> 保存</button>' +
            '<button class="fw-btn fw-btn-cancel" data-act="cancel"><i class="fa fa-times"></i> 取消</button>' +
            '</span>';
        var inp = item.querySelector('.fw-item-edit-input');
        inp.focus();
        inp.setSelectionRange(inp.value.length, inp.value.length);
        inp.addEventListener('keydown', function(e) {
            if (e.key === 'Enter') { doSave(idx, inp.value); }
            else if (e.key === 'Escape') { render(); }
        });
    }

    function doSave(idx, newVal) {
        newVal = newVal.trim();
        if (!newVal) { showToast('违禁词不能为空', 'error'); return; }
        for (var i = 0; i < words.length; i++) {
            if (i !== idx && words[i].toUpperCase() === newVal.toUpperCase()) {
                showToast('该违禁词已存在', 'error'); return;
            }
        }
        var changed = words[idx] !== newVal;
        words[idx] = newVal;
        render();
        if (changed) saveWords('已更新: ' + newVal);
    }

    function delWord(idx) {
        var removed = words.splice(idx, 1)[0];
        render();
        saveWords('已删除: ' + removed);
    }

    /* ---- 检测设置（总开关 + 匹配模式） ---- */
    function loadSettings() {
        fetch(SET_API).then(function(r){ return r.json(); }).then(function(d){
            settings.enabled = !!d.enabled;
            settings.mode = d.mode || 'keyword';
            renderSettings();
        }).catch(function(e){ showToast('设置加载失败: ' + e, 'error'); });
    }

    function renderSettings() {
        document.getElementById('fw-enabled').checked = settings.enabled;
        document.getElementById('fw-mode-keyword').classList.toggle('active', settings.mode === 'keyword');
        document.getElementById('fw-mode-full').classList.toggle('active', settings.mode === 'full');
        document.getElementById('fw-enabled-label').innerText = settings.enabled ? '已启用' : '已关闭';
    }

    function saveSettings(msg) {
        fetch(SET_API, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(settings)
        }).then(function(r){ return r.json(); }).then(function(d){
            showToast(d.success === false ? (d.msg || '保存失败') : (msg || '设置已保存'),
                      d.success === false ? 'error' : 'success');
        }).catch(function(e){ showToast('保存失败: ' + e, 'error'); });
    }

    document.getElementById('fw-enabled').addEventListener('change', function(){
        settings.enabled = this.checked;
        renderSettings();
        saveSettings(settings.enabled ? '违禁词检测已开启' : '违禁词检测已关闭');
    });

    document.getElementById('fw-mode-keyword').addEventListener('click', function(){
        if (settings.mode === 'keyword') return;
        settings.mode = 'keyword';
        renderSettings();
        saveSettings('已切换为关键词匹配');
    });

    document.getElementById('fw-mode-full').addEventListener('click', function(){
        if (settings.mode === 'full') return;
        settings.mode = 'full';
        renderSettings();
        saveSettings('已切换为全量匹配');
    });

    loadWords();
    loadSettings();
})();
</script>
'''
