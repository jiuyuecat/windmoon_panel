# 由 web_pages.py 拆分而来（C2）：后台「bottles」页面 HTML/JS 生成

def _get_bottles_html():
    return '''
<style>
.bp-wrap {
    background: #fff;
    border-radius: 12px;
    box-shadow: 0 2px 12px rgba(0,0,0,0.08);
    padding: 28px;
    max-width: 960px;
    margin: 20px auto;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
}
.bp-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 20px;
    flex-wrap: wrap;
    gap: 12px;
}
.bp-header h3 {
    margin: 0;
    font-size: 20px;
    color: #1f2937;
    border-left: 4px solid #3b82f6;
    padding-left: 12px;
}
.bp-stats {
    display: flex;
    gap: 16px;
    align-items: center;
}
.bp-stat {
    font-size: 13px;
    color: #6b7280;
    background: #f9fafb;
    padding: 6px 14px;
    border-radius: 20px;
    border: 1px solid #e5e7eb;
}
.bp-stat b { color: #1f2937; }
.bp-toolbar {
    display: flex;
    gap: 10px;
    align-items: center;
    margin-bottom: 16px;
    flex-wrap: wrap;
}
.bp-search {
    flex: 1;
    min-width: 200px;
    padding: 8px 14px;
    border: 1px solid #d1d5db;
    border-radius: 8px;
    font-size: 13px;
    color: #374151;
    background: #fff;
    transition: border-color 0.2s, box-shadow 0.2s;
    box-sizing: border-box;
}
.bp-search:focus {
    outline: none;
    border-color: #3b82f6;
    box-shadow: 0 0 0 3px rgba(59,130,246,0.1);
}
.bp-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    padding: 8px 18px;
    border: none;
    border-radius: 8px;
    font-size: 13px;
    font-weight: 500;
    cursor: pointer;
    transition: all 0.15s;
    white-space: nowrap;
}
.bp-btn-primary {
    background: linear-gradient(135deg, #3b82f6 0%, #2563eb 100%);
    color: #fff;
    box-shadow: 0 4px 6px -1px rgba(37,99,235,0.2);
}
.bp-btn-primary:hover {
    transform: translateY(-1px);
    box-shadow: 0 6px 12px -2px rgba(37,99,235,0.25);
}
.bp-btn-primary:active { transform: translateY(0); }
.bp-btn-success {
    background: linear-gradient(135deg, #10b981 0%, #059669 100%);
    color: #fff;
    box-shadow: 0 4px 6px -1px rgba(5,150,105,0.2);
}
.bp-btn-success:hover {
    transform: translateY(-1px);
    box-shadow: 0 6px 12px -2px rgba(5,150,105,0.25);
}
.bp-btn-sm {
    padding: 5px 10px;
    font-size: 12px;
    border-radius: 6px;
}
.bp-btn-edit {
    background: #f3f4f6;
    color: #4b5563;
    border: 1px solid #e5e7eb;
}
.bp-btn-edit:hover { background: #e5e7eb; color: #1f2937; }
.bp-btn-del {
    background: #fef2f2;
    color: #ef4444;
    border: 1px solid #fecaca;
}
.bp-btn-del:hover { background: #fee2e2; color: #dc2626; }
.bp-btn-cancel {
    background: #f3f4f6;
    color: #6b7280;
    border: 1px solid #e5e7eb;
}
.bp-btn-cancel:hover { background: #e5e7eb; color: #374151; }
.bp-list {
    display: flex;
    flex-direction: column;
    gap: 10px;
}
.bp-card {
    background: #fff;
    border: 1px solid #e5e7eb;
    border-radius: 10px;
    padding: 16px 18px;
    transition: border-color 0.2s, box-shadow 0.2s;
}
.bp-card:hover {
    border-color: #bfdbfe;
    box-shadow: 0 2px 8px rgba(59,130,246,0.08);
}
.bp-card-top {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 12px;
}
.bp-card-meta {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    align-items: center;
}
.bp-tag {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: 12px;
    padding: 3px 10px;
    border-radius: 20px;
    font-weight: 500;
}
.bp-tag-gid {
    background: #eff6ff;
    color: #2563eb;
    border: 1px solid #bfdbfe;
}
.bp-tag-from {
    background: #f0fdf4;
    color: #16a34a;
    border: 1px solid #bbf7d0;
}
.bp-tag-picks {
    background: #fefce8;
    color: #ca8a04;
    border: 1px solid #fde68a;
}
.bp-tag-empty {
    background: #fef2f2;
    color: #dc2626;
    border: 1px solid #fecaca;
}
.bp-card-time {
    font-size: 12px;
    color: #9ca3af;
    white-space: nowrap;
    flex-shrink: 0;
}
.bp-card-text {
    margin-top: 10px;
    font-size: 14px;
    color: #374151;
    line-height: 1.6;
    word-break: break-all;
}
.bp-card-actions {
    display: flex;
    gap: 6px;
    margin-top: 12px;
    justify-content: flex-end;
}
.bp-card-id {
    font-size: 11px;
    color: #9ca3af;
    font-family: "SF Mono", Monaco, monospace;
    margin-top: 8px;
}
.bp-empty {
    text-align: center;
    padding: 60px 20px;
    color: #9ca3af;
    font-size: 14px;
}
.bp-empty i { font-size: 36px; display: block; margin-bottom: 12px; color: #d1d5db; }
.bp-toast {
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
.bp-toast.show { transform: translateX(0); }
.bp-toast-success { background: #ecfdf5; color: #059669; border: 1px solid #a7f3d0; }
.bp-toast-error { background: #fef2f2; color: #dc2626; border: 1px solid #fecaca; }

.bp-modal-overlay {
    display: none;
    position: fixed;
    top: 0; left: 0; right: 0; bottom: 0;
    background: rgba(0,0,0,0.45);
    backdrop-filter: blur(4px);
    z-index: 1000;
    align-items: center;
    justify-content: center;
    animation: bpFadeIn 0.2s ease;
}
.bp-modal-overlay.active { display: flex; }
@keyframes bpFadeIn { from { opacity: 0; } to { opacity: 1; } }
@keyframes bpSlideUp { from { transform: translateY(20px); opacity: 0; } to { transform: translateY(0); opacity: 1; } }
.bp-modal {
    background: #fff;
    border-radius: 14px;
    box-shadow: 0 20px 40px rgba(0,0,0,0.15);
    width: 100%;
    max-width: 480px;
    animation: bpSlideUp 0.25s ease;
}
.bp-modal-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 18px 22px;
    border-bottom: 1px solid #f3f4f6;
}
.bp-modal-head h4 { margin: 0; font-size: 16px; color: #1f2937; }
.bp-modal-close {
    width: 30px; height: 30px;
    border-radius: 8px; border: none;
    background: #f3f4f6; color: #6b7280;
    font-size: 18px; cursor: pointer;
    display: flex; align-items: center; justify-content: center;
    transition: all 0.15s;
}
.bp-modal-close:hover { background: #e5e7eb; color: #374151; }
.bp-modal-body { padding: 18px 22px; }
.bp-modal-foot {
    display: flex; justify-content: flex-end; gap: 10px;
    padding: 14px 22px 22px;
}
.bp-fg { margin-bottom: 14px; }
.bp-fg label {
    display: block; font-size: 13px; font-weight: 500;
    color: #4b5563; margin-bottom: 6px;
}
.bp-fg input, .bp-fg textarea {
    width: 100%; padding: 9px 12px;
    border: 1px solid #d1d5db; border-radius: 8px;
    font-size: 13px; color: #374151; background: #fff;
    box-sizing: border-box;
    transition: border-color 0.2s, box-shadow 0.2s;
    font-family: inherit;
}
.bp-fg input:focus, .bp-fg textarea:focus {
    outline: none; border-color: #3b82f6;
    box-shadow: 0 0 0 3px rgba(59,130,246,0.1);
}
.bp-fg textarea { resize: vertical; }
.bp-confirm-box { max-width: 360px; text-align: center; }
.bp-confirm-box .bp-modal-body { padding: 28px 24px 12px; }
.bp-confirm-box p { margin: 8px 0 0; color: #6b7280; font-size: 14px; }
.bp-confirm-icon {
    width: 48px; height: 48px;
    background: #fef2f2; color: #ef4444;
    border-radius: 50%;
    display: flex; align-items: center; justify-content: center;
    font-size: 22px; margin: 0 auto 12px;
}
.bp-filter-select {
    padding: 8px 12px;
    border: 1px solid #d1d5db;
    border-radius: 8px;
    font-size: 12px;
    color: #374151;
    background: #fff;
    cursor: pointer;
    transition: border-color 0.2s;
    outline: none;
}
.bp-filter-select:focus {
    border-color: #3b82f6;
    box-shadow: 0 0 0 3px rgba(59,130,246,0.1);
}
</style>
<div class="bp-wrap">
    <div class="bp-header">
        <h3><i class="fa fa-ship" style="margin-right:8px;font-size:18px;vertical-align:middle;"></i>漂流瓶管理</h3>
        <div class="bp-stats">
            <span class="bp-stat" id="bp-total">总计: <b>0</b></span>
            <span class="bp-stat" id="bp-available">可捡: <b>0</b></span>
        </div>
    </div>
    <div class="bp-toolbar">
        <input class="bp-search" id="bp-search" type="text" placeholder="搜索内容、发送者或群号..." />
        <button class="bp-btn bp-btn-primary" id="bp-refresh"><i class="fa fa-refresh"></i> 刷新</button>
        <button class="bp-btn bp-btn-success" id="bp-add-new"><i class="fa fa-plus"></i> 新增</button>
        <select id="bp-filter-mode" class="bp-filter-select" title="漂流瓶违禁词检测模式">
            <option value="in">检测: 关键词匹配</option>
            <option value="sf">检测: sensitive_filter</option>
            <option value="embedding">检测: Embedding</option>
            <option value="off">检测: 关闭</option>
        </select>
    </div>
    <div class="bp-list" id="bp-list"></div>
</div>
<div class="bp-toast" id="bp-toast"></div>

<div id="bp-editor" class="bp-modal-overlay">
    <div class="bp-modal">
        <div class="bp-modal-head">
            <h4 id="bp-editor-title">新增漂流瓶</h4>
            <button class="bp-modal-close" data-act="close-editor">&times;</button>
        </div>
        <div class="bp-modal-body">
            <div class="bp-fg">
                <label>群 ID</label>
                <input id="bp-e-gid" type="number" placeholder="输入群号" />
            </div>
            <div class="bp-fg">
                <label>发送者 QQ</label>
                <input id="bp-e-from" type="number" placeholder="输入QQ号" />
            </div>
            <div class="bp-fg">
                <label>内容</label>
                <textarea id="bp-e-text" rows="3" placeholder="漂流瓶内容..."></textarea>
            </div>
            <div class="bp-fg">
                <label>剩余捡取次数</label>
                <input id="bp-e-remaining" type="number" min="1" value="1" />
            </div>
        </div>
        <div class="bp-modal-foot">
            <button class="bp-btn bp-btn-cancel" data-act="close-editor">取消</button>
            <button class="bp-btn bp-btn-primary" data-act="save-bottle"><i class="fa fa-check"></i> 保存</button>
        </div>
    </div>
</div>

<div id="bp-del-modal" class="bp-modal-overlay">
    <div class="bp-modal bp-confirm-box">
        <div class="bp-modal-body">
            <div class="bp-confirm-icon"><i class="fa fa-exclamation"></i></div>
            <h4 style="margin:0 0 4px;color:#1f2937;">确认删除</h4>
            <p>此操作不可恢复</p>
        </div>
        <div class="bp-modal-foot" style="justify-content:center;padding-top:8px;">
            <button class="bp-btn bp-btn-cancel" data-act="close-del">取消</button>
            <button class="bp-btn bp-btn-del" data-act="confirm-del"><i class="fa fa-trash-o"></i> 确认删除</button>
        </div>
    </div>
</div>
<script>
(function(){
    var API = '/qqbot_api/bottles';
    var allBottles = [];
    var delTargetId = null;
    var editTargetId = null;
    var toastTimer = null;

    function showToast(msg, type) {
        var el = document.getElementById('bp-toast');
        el.innerText = msg;
        el.className = 'bp-toast bp-toast-' + (type || 'success') + ' show';
        clearTimeout(toastTimer);
        toastTimer = setTimeout(function(){ el.className = 'bp-toast'; }, 2500);
    }

    function fmtTime(ts) {
        if (!ts) return '';
        var d = new Date(ts * 1000);
        var pad = function(n){ return n < 10 ? '0' + n : n; };
        return d.getFullYear() + '-' + pad(d.getMonth()+1) + '-' + pad(d.getDate()) + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes());
    }

    function escHtml(s) {
        var d = document.createElement('div');
        d.appendChild(document.createTextNode(s));
        return d.innerHTML;
    }

    function render() {
        var list = document.getElementById('bp-list');
        var q = (document.getElementById('bp-search').value || '').toLowerCase();
        var filtered = allBottles;
        if (q) {
            filtered = allBottles.filter(function(b) {
                return (b.text || '').toLowerCase().indexOf(q) >= 0
                    || String(b.from || '').indexOf(q) >= 0
                    || String(b.gid || '').indexOf(q) >= 0;
            });
        }
        var total = allBottles.length;
        var avail = allBottles.filter(function(b){ return (b.remaining_picks || 0) > 0; }).length;
        document.getElementById('bp-total').innerHTML = '总计: <b>' + total + '</b>';
        document.getElementById('bp-available').innerHTML = '可捡: <b>' + avail + '</b>';
        if (!filtered.length) {
            list.innerHTML = '<div class="bp-empty"><i class="fa fa-inbox"></i>' + (q ? '没有匹配的漂流瓶' : '暂无漂流瓶') + '</div>';
            return;
        }
        var html = '';
        for (var i = 0; i < filtered.length; i++) {
            var b = filtered[i];
            var rp = b.remaining_picks || 0;
            var tagCls = rp > 0 ? 'bp-tag-picks' : 'bp-tag-empty';
            html += '<div class="bp-card">' +
                '<div class="bp-card-top">' +
                '<div class="bp-card-meta">' +
                '<span class="bp-tag bp-tag-gid"><i class="fa fa-users"></i> ' + (b.gid || '-') + '</span>' +
                '<span class="bp-tag bp-tag-from"><i class="fa fa-user"></i> ' + (b.from || '-') + '</span>' +
                '<span class="bp-tag ' + tagCls + '"><i class="fa fa-' + (rp > 0 ? 'hand-grab-o' : 'ban') + '"></i> ' + rp + '</span>' +
                '</div>' +
                '<span class="bp-card-time"><i class="fa fa-clock-o" style="margin-right:4px;"></i>' + fmtTime(b.time) + '</span>' +
                '</div>' +
                '<div class="bp-card-text">' + escHtml(b.text || '(空)') + '</div>' +
                '<div class="bp-card-id">ID: ' + escHtml(String(b.id || '')) + '</div>' +
                '<div class="bp-card-actions">' +
                '<button class="bp-btn bp-btn-sm bp-btn-edit" data-act="edit" data-id="' + escHtml(String(b.id||'')) + '"><i class="fa fa-pencil"></i> 编辑</button>' +
                '<button class="bp-btn bp-btn-sm bp-btn-del" data-act="del" data-id="' + escHtml(String(b.id||'')) + '"><i class="fa fa-trash-o"></i> 删除</button>' +
                '</div></div>';
        }
        list.innerHTML = html;
    }

    function loadBottles() {
        fetch(API).then(function(r){ return r.json(); }).then(function(d) {
            allBottles = d.bottles || [];
            allBottles.sort(function(a, b){ return (b.time||0) - (a.time||0); });
            render();
        }).catch(function(e){ showToast('加载失败: ' + e, 'error'); });
    }

    function openEditor(bottle) {
        editTargetId = bottle ? bottle.id : null;
        document.getElementById('bp-editor-title').innerText = bottle ? '编辑漂流瓶' : '新增漂流瓶';
        document.getElementById('bp-e-gid').value = bottle ? (bottle.gid || '') : '';
        document.getElementById('bp-e-from').value = bottle ? (bottle.from || '') : '';
        document.getElementById('bp-e-text').value = bottle ? (bottle.text || '') : '';
        document.getElementById('bp-e-remaining').value = bottle ? (bottle.remaining_picks || 1) : 1;
        document.getElementById('bp-editor').classList.add('active');
    }

    function closeEditor() {
        editTargetId = null;
        document.getElementById('bp-editor').classList.remove('active');
    }

    function saveBottle() {
        var payload = {
            gid: parseInt(document.getElementById('bp-e-gid').value) || 0,
            from: parseInt(document.getElementById('bp-e-from').value) || 0,
            text: document.getElementById('bp-e-text').value || '',
            remaining_picks: parseInt(document.getElementById('bp-e-remaining').value) || 1
        };
        var method, msg;
        if (editTargetId) {
            payload.id = editTargetId;
            method = 'PUT'; msg = '保存成功';
        } else {
            method = 'POST'; msg = '新增成功';
        }
        fetch(API, { method: method, headers: {'Content-Type':'application/json'}, body: JSON.stringify(payload) })
        .then(function(r){ return r.json(); }).then(function(d) {
            showToast(d.msg || msg, 'success');
            closeEditor();
            loadBottles();
        }).catch(function(e){ showToast('保存失败: ' + e, 'error'); });
    }

    function openDel(id) {
        delTargetId = id;
        document.getElementById('bp-del-modal').classList.add('active');
    }

    function closeDel() {
        delTargetId = null;
        document.getElementById('bp-del-modal').classList.remove('active');
    }

    function confirmDel() {
        if (!delTargetId) return;
        fetch(API, { method: 'DELETE', headers: {'Content-Type':'application/json'}, body: JSON.stringify({id: delTargetId}) })
        .then(function(r){ return r.json(); }).then(function(d) {
            showToast(d.msg || '删除成功', 'success');
            closeDel();
            loadBottles();
        }).catch(function(e){ showToast('删除失败: ' + e, 'error'); closeDel(); });
    }

    document.addEventListener('click', function(e) {
        var btn = e.target.closest ? e.target.closest('[data-act]') : null;
        if (!btn && e.target && e.target.getAttribute) {
            btn = e.target.getAttribute('data-act') ? e.target : null;
        }
        if (!btn) return;
        var act = btn.getAttribute('data-act');
        if (act === 'edit') {
            var eid = btn.getAttribute('data-id');
            var b = allBottles.find(function(x){ return String(x.id) === eid; });
            if (b) openEditor(b);
        } else if (act === 'del') {
            openDel(btn.getAttribute('data-id'));
        } else if (act === 'save-bottle') saveBottle();
        else if (act === 'close-editor') closeEditor();
        else if (act === 'close-del') closeDel();
        else if (act === 'confirm-del') confirmDel();
    });

    var searchInput = document.getElementById('bp-search');
    if (searchInput) searchInput.addEventListener('input', render);
    var refreshBtn = document.getElementById('bp-refresh');
    if (refreshBtn) refreshBtn.addEventListener('click', loadBottles);
    var addBtn = document.getElementById('bp-add-new');
    if (addBtn) addBtn.addEventListener('click', function(){ openEditor(null); });

    var edOverlay = document.getElementById('bp-editor');
    if (edOverlay) edOverlay.addEventListener('click', function(e){ if (e.target === this) closeEditor(); });
    var delOverlay = document.getElementById('bp-del-modal');
    if (delOverlay) delOverlay.addEventListener('click', function(e){ if (e.target === this) closeDel(); });

    // 漂流瓶违禁词检测模式
    var filterSelect = document.getElementById('bp-filter-mode');
    if (filterSelect) {
        fetch('/qqbot_api/bottle_filter_mode').then(function(r){ return r.json(); }).then(function(d){
            filterSelect.value = d.mode || 'in';
        }).catch(function(){});
        filterSelect.addEventListener('change', function(){
            fetch('/qqbot_api/bottle_filter_mode', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({mode: this.value})
            }).then(function(r){ return r.json(); }).then(function(d){
                showToast(d.msg || '保存成功', d.success !== false ? 'success' : 'error');
            }).catch(function(e){ showToast('保存失败: ' + e, 'error'); });
        });
    }

    loadBottles();
})();
</script>
'''
