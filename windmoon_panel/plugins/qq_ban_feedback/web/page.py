# 由 web_pages.py 拆分而来（C2）：后台「ban_feedback」页面 HTML/JS 生成

def get_html():
    return '''
<style>
.gc-row {
    display: flex; align-items: center; gap: 10px;
    padding: 8px 12px; border-radius: 6px; cursor: pointer;
}
.gc-row:hover { background: #f9fafb; }
.bf-wrap {
    background: #fff;
    border-radius: 12px;
    box-shadow: 0 2px 12px rgba(0,0,0,0.08);
    padding: 28px;
    max-width: 1080px;
    margin: 20px auto;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
}
.bf-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 24px;
    flex-wrap: wrap;
    gap: 12px;
}
.bf-header h3 {
    margin: 0;
    font-size: 20px;
    color: #1f2937;
    border-left: 4px solid #f59e0b;
    padding-left: 12px;
}
.bf-stats {
    display: flex;
    gap: 16px;
    align-items: center;
}
.bf-stat {
    font-size: 13px;
    color: #6b7280;
    background: #f9fafb;
    padding: 6px 14px;
    border-radius: 20px;
    border: 1px solid #e5e7eb;
}
.bf-stat b { color: #1f2937; }
.bf-toolbar {
    display: flex;
    gap: 10px;
    align-items: center;
    margin-bottom: 20px;
    flex-wrap: wrap;
}
.bf-search {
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
.bf-search:focus {
    outline: none;
    border-color: #f59e0b;
    box-shadow: 0 0 0 3px rgba(245,158,11,0.1);
}
.bf-filter-chips {
    display: flex;
    gap: 8px;
}
.bf-chip {
    padding: 6px 16px;
    border: 1px solid #e5e7eb;
    border-radius: 20px;
    font-size: 12px;
    font-weight: 500;
    cursor: pointer;
    transition: all 0.15s;
    background: #fff;
    color: #6b7280;
    user-select: none;
}
.bf-chip:hover { border-color: #fcd34d; color: #d97706; }
.bf-chip.active { background: #f59e0b; color: #fff; border-color: #f59e0b; }
.bf-btn {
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
.bf-btn-primary {
    background: linear-gradient(135deg, #f59e0b 0%, #d97706 100%);
    color: #fff;
    box-shadow: 0 4px 6px -1px rgba(217,119,6,0.2);
}
.bf-btn-primary:hover { transform: translateY(-1px); box-shadow: 0 6px 12px -2px rgba(217,119,6,0.25); }
.bf-btn-primary:active { transform: translateY(0); }
.bf-btn-ghost {
    background: #f3f4f6;
    color: #4b5563;
    border: 1px solid #e5e7eb;
}
.bf-btn-ghost:hover { background: #e5e7eb; color: #1f2937; }
.bf-btn-resolve {
    background: linear-gradient(135deg, #10b981 0%, #059669 100%);
    color: #fff;
    box-shadow: 0 4px 6px -1px rgba(5,150,105,0.2);
    padding: 6px 14px;
    font-size: 12px;
}
.bf-btn-resolve:hover { transform: translateY(-1px); box-shadow: 0 6px 12px -2px rgba(5,150,105,0.25); }
.bf-btn-sm { padding: 5px 10px; font-size: 12px; border-radius: 6px; }
.bf-card-list {
    display: flex;
    flex-direction: column;
    gap: 12px;
}
.bf-card {
    background: #fff;
    border: 1px solid #e5e7eb;
    border-radius: 12px;
    padding: 18px 20px;
    transition: border-color 0.2s, box-shadow 0.2s;
}
.bf-card:hover {
    border-color: #fde68a;
    box-shadow: 0 4px 12px rgba(245,158,11,0.08);
}
.bf-card.bf-resolved {
    opacity: 0.6;
    background: #f9fafb;
    border-color: #d1d5db;
}
.bf-card.bf-resolved:hover {
    opacity: 0.8;
    border-color: #9ca3af;
    box-shadow: none;
}
.bf-card-top {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 12px;
}
.bf-card-info {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    align-items: center;
}
.bf-tag {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: 12px;
    padding: 3px 10px;
    border-radius: 20px;
    font-weight: 600;
}
.bf-tag-player { background: #eff6ff; color: #2563eb; border: 1px solid #bfdbfe; }
.bf-tag-qq { background: #f0fdf4; color: #16a34a; border: 1px solid #bbf7d0; }
.bf-tag-gid { background: #f5f3ff; color: #7c3aed; border: 1px solid #ddd6fe; }
.bf-tag-id { background: #f3f4f6; color: #6b7280; border: 1px solid #e5e7eb; }
.bf-tag-resolved { background: #ecfdf5; color: #059669; border: 1px solid #a7f3d0; }
.bf-tag-pending { background: #fefce8; color: #ca8a04; border: 1px solid #fde68a; }
.bf-card-time {
    font-size: 12px;
    color: #9ca3af;
    white-space: nowrap;
    flex-shrink: 0;
}
.bf-bans-section {
    margin-top: 12px;
    padding: 12px 14px;
    background: #fef2f2;
    border: 1px solid #fecaca;
    border-radius: 8px;
}
.bf-bans-title {
    font-size: 12px;
    font-weight: 600;
    color: #dc2626;
    margin-bottom: 8px;
    display: flex;
    align-items: center;
    gap: 4px;
}
.bf-ban-item {
    font-size: 12px;
    color: #7f1d1d;
    padding: 4px 0;
    border-bottom: 1px solid #fee2e2;
    display: flex;
    gap: 8px;
    align-items: center;
}
.bf-ban-item:last-child { border-bottom: none; }
.bf-ban-type {
    font-weight: 600;
    min-width: 40px;
}
.bf-card-actions {
    margin-top: 12px;
    display: flex;
    justify-content: flex-end;
    gap: 8px;
}
.bf-resolve-info {
    margin-top: 12px;
    padding: 10px 14px;
    background: #ecfdf5;
    border: 1px solid #a7f3d0;
    border-radius: 8px;
    font-size: 13px;
    color: #065f46;
}
.bf-resolve-info .bf-resolve-label {
    font-weight: 600;
    font-size: 12px;
    color: #059669;
    margin-bottom: 4px;
}
.bf-empty {
    text-align: center;
    padding: 60px 20px;
    color: #9ca3af;
    font-size: 14px;
}
.bf-empty i { font-size: 40px; display: block; margin-bottom: 12px; color: #d1d5db; }
.bf-toast {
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
.bf-toast.show { transform: translateX(0); }
.bf-toast-success { background: #ecfdf5; color: #059669; border: 1px solid #a7f3d0; }
.bf-toast-error { background: #fef2f2; color: #dc2626; border: 1px solid #fecaca; }

.bf-modal-overlay {
    display: none;
    position: fixed;
    top: 0; left: 0; right: 0; bottom: 0;
    background: rgba(0,0,0,0.45);
    backdrop-filter: blur(4px);
    z-index: 1000;
    align-items: center;
    justify-content: center;
}
.bf-modal-overlay.active { display: flex; }
@keyframes bfSlideUp { from { transform: translateY(20px); opacity: 0; } to { transform: translateY(0); opacity: 1; } }
.bf-modal {
    background: #fff;
    border-radius: 14px;
    box-shadow: 0 20px 40px rgba(0,0,0,0.15);
    width: 100%;
    max-width: 480px;
    animation: bfSlideUp 0.25s ease;
}
.bf-modal-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 18px 22px;
    border-bottom: 1px solid #f3f4f6;
}
.bf-modal-head h4 { margin: 0; font-size: 16px; color: #1f2937; }
.bf-modal-close {
    width: 30px; height: 30px;
    border-radius: 8px; border: none;
    background: #f3f4f6; color: #6b7280;
    font-size: 18px; cursor: pointer;
    display: flex; align-items: center; justify-content: center;
    transition: all 0.15s;
}
.bf-modal-close:hover { background: #e5e7eb; color: #374151; }
.bf-modal-body { padding: 18px 22px; }
.bf-modal-foot {
    display: flex; justify-content: flex-end; gap: 10px;
    padding: 14px 22px 22px;
}
.bf-fg { margin-bottom: 14px; }
.bf-fg label {
    display: block; font-size: 13px; font-weight: 500;
    color: #4b5563; margin-bottom: 6px;
}
.bf-fg textarea {
    width: 100%; padding: 10px 14px;
    border: 1px solid #d1d5db; border-radius: 8px;
    font-size: 13px; color: #374151; background: #fff;
    box-sizing: border-box;
    resize: vertical;
    min-height: 80px;
    font-family: inherit;
    transition: border-color 0.2s, box-shadow 0.2s;
}
.bf-fg textarea:focus {
    outline: none; border-color: #10b981;
    box-shadow: 0 0 0 3px rgba(16,185,129,0.1);
}
</style>
<div class="bf-wrap">
    <div class="bf-header">
        <h3><i class="fa fa-exclamation-circle" style="margin-right:8px;font-size:18px;vertical-align:middle;"></i>误封反馈管理</h3>
        <div class="bf-stats">
            <span class="bf-stat">总计: <b id="bf-total">0</b></span>
            <span class="bf-stat">待处理: <b id="bf-pending">0</b></span>
            <span class="bf-stat">已解决: <b id="bf-resolved">0</b></span>
        </div>
    </div>
    <div class="bf-toolbar">
        <input class="bf-search" id="bf-search" type="text" placeholder="搜索玩家名、QQ号..." />
        <div class="bf-filter-chips">
            <span class="bf-chip active" data-filter="">全部</span>
            <span class="bf-chip" data-filter="pending">待处理</span>
            <span class="bf-chip" data-filter="resolved">已解决</span>
        </div>
        <button class="bf-btn bf-btn-primary" id="bf-refresh"><i class="fa fa-refresh"></i> 刷新</button>
    </div>
    <!-- 群聊控制 -->
    <div style="background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:20px 24px;margin-bottom:20px;">
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:12px;flex-wrap:wrap;gap:8px;">
            <div>
                <div style="font-size:15px;font-weight:600;color:#1f2937;"><i class="fa fa-users" style="margin-right:6px;"></i>启用的群</div>
                <div style="font-size:12px;color:#9ca3af;margin-top:2px;">未勾选任何群 = 误封反馈在所有群都不生效</div>
            </div>
            <div style="display:flex;gap:6px;">
                <button class="bf-btn" style="background:#f3f4f6;color:#4b5563;border:1px solid #e5e7eb;padding:6px 14px;font-size:12px;border-radius:6px;" id="bf-gc-refresh"><i class="fa fa-refresh"></i></button>
                <button class="bf-btn bf-btn-primary" style="padding:6px 14px;font-size:12px;border-radius:6px;" id="bf-gc-save"><i class="fa fa-check"></i> 保存</button>
            </div>
        </div>
        <div id="bf-gc-notice" style="display:none;"></div>
        <div id="bf-gc-list" style="max-height:200px;overflow:auto;border:1px solid #e5e7eb;border-radius:8px;padding:8px;">
            <div style="text-align:center;padding:16px;color:#9ca3af;font-size:13px;">加载中...</div>
        </div>
        <div style="display:flex;gap:8px;margin-top:10px;">
            <input id="bf-gc-manual" type="text" inputmode="numeric" placeholder="手动添加群号"
                   style="flex:1;padding:6px 10px;border:1px solid #d1d5db;border-radius:6px;font-size:13px;outline:none;" />
            <button class="bf-btn" style="background:#f3f4f6;color:#4b5563;border:1px solid #e5e7eb;padding:6px 14px;font-size:12px;border-radius:6px;" id="bf-gc-add"><i class="fa fa-plus"></i> 添加</button>
        </div>
    </div>
    <div class="bf-card-list" id="bf-list"></div>
</div>
<div class="bf-toast" id="bf-toast"></div>

<div id="bf-resolve-modal" class="bf-modal-overlay">
    <div class="bf-modal">
        <div class="bf-modal-head">
            <h4>标记为已解决</h4>
            <button class="bf-modal-close" data-act="close-resolve">&times;</button>
        </div>
        <div class="bf-modal-body">
            <div class="bf-fg">
                <label>解决结果 / 处理说明</label>
                <textarea id="bf-resolve-text" placeholder="请输入解决结果或处理说明..."></textarea>
            </div>
        </div>
        <div class="bf-modal-foot">
            <button class="bf-btn bf-btn-ghost" data-act="close-resolve">取消</button>
            <button class="bf-btn bf-btn-resolve" data-act="confirm-resolve"><i class="fa fa-check"></i> 确认解决</button>
        </div>
    </div>
</div>
<script>
(function(){
    var API = '/qq_ban_feedback/api/records';
    var RESOLVE_API = '/qq_ban_feedback/api/resolve';
    var GC_API = '/api/group_control/ban_feedback';
    var allRecords = [];
    var searchQuery = '';
    var statusFilter = '';
    var resolveTargetId = null;
    var toastTimer = null;

    function showToast(msg, type) {
        var el = document.getElementById('bf-toast');
        el.innerText = msg;
        el.className = 'bf-toast bf-toast-' + (type || 'success') + ' show';
        clearTimeout(toastTimer);
        toastTimer = setTimeout(function(){ el.className = 'bf-toast'; }, 2500);
    }

    function escHtml(s) {
        var d = document.createElement('div');
        d.appendChild(document.createTextNode(s));
        return d.innerHTML;
    }

    function fmtTime(ts) {
        if (!ts) return '-';
        var d = new Date(ts * 1000);
        var pad = function(n){ return n < 10 ? '0' + n : n; };
        return d.getFullYear() + '-' + pad(d.getMonth()+1) + '-' + pad(d.getDate()) + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes());
    }

    function fmtTimeISO(iso) {
        if (!iso) return '-';
        var d = new Date(iso);
        var pad = function(n){ return n < 10 ? '0' + n : n; };
        return d.getFullYear() + '-' + pad(d.getMonth()+1) + '-' + pad(d.getDate()) + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes());
    }

    function render() {
        var list = document.getElementById('bf-list');
        var filtered = allRecords;
        if (statusFilter === 'pending') filtered = filtered.filter(function(r){ return !r.resolved; });
        else if (statusFilter === 'resolved') filtered = filtered.filter(function(r){ return r.resolved; });
        if (searchQuery) {
            var q = searchQuery.toLowerCase();
            filtered = filtered.filter(function(r){
                return (r.player_name||'').toLowerCase().indexOf(q) >= 0
                    || String(r.qq||'').indexOf(q) >= 0;
            });
        }
        var total = allRecords.length;
        var pending = allRecords.filter(function(r){ return !r.resolved; }).length;
        var resolved = allRecords.filter(function(r){ return r.resolved; }).length;
        document.getElementById('bf-total').innerText = total;
        document.getElementById('bf-pending').innerText = pending;
        document.getElementById('bf-resolved').innerText = resolved;

        if (!filtered.length) {
            list.innerHTML = '<div class="bf-empty"><i class="fa fa-inbox"></i>' + (searchQuery || statusFilter ? '没有匹配的反馈记录' : '暂无误封反馈') + '</div>';
            return;
        }
        var html = '';
        for (var i = 0; i < filtered.length; i++) {
            var r = filtered[i];
            var cardCls = 'bf-card' + (r.resolved ? ' bf-resolved' : '');
            html += '<div class="' + cardCls + '">';
            html += '<div class="bf-card-top">';
            html += '<div class="bf-card-info">';
            html += '<span class="bf-tag bf-tag-id">#' + r.id + '</span>';
            html += '<span class="bf-tag bf-tag-player"><i class="fa fa-user"></i> ' + escHtml(r.player_name) + '</span>';
            html += '<span class="bf-tag bf-tag-qq"><i class="fa fa-envelope"></i> QQ: ' + r.qq + '</span>';
            html += '<span class="bf-tag bf-tag-gid"><i class="fa fa-users"></i> 群: ' + r.gid + '</span>';
            html += '<span class="bf-tag ' + (r.resolved ? 'bf-tag-resolved' : 'bf-tag-pending') + '">';
            html += '<i class="fa fa-' + (r.resolved ? 'check-circle' : 'clock-o') + '"></i> ';
            html += r.resolved ? '已解决' : '待处理';
            html += '</span>';
            html += '</div>';
            html += '<span class="bf-card-time"><i class="fa fa-clock-o" style="margin-right:4px;"></i>' + fmtTime(r.time) + '</span>';
            html += '</div>';
            // Bans snapshot
            if (r.bans_snapshot && r.bans_snapshot.length) {
                html += '<div class="bf-bans-section">';
                html += '<div class="bf-bans-title"><i class="fa fa-ban"></i> 反馈时生效封禁 (' + r.bans_snapshot.length + '条)</div>';
                for (var j = 0; j < r.bans_snapshot.length; j++) {
                    var b = r.bans_snapshot[j];
                    html += '<div class="bf-ban-item">';
                    html += '<span class="bf-ban-type">' + escHtml(b.type) + '</span>';
                    html += '<span>' + escHtml(b.reason || '无原因') + '</span>';
                    html += '<span style="color:#9ca3af;">by ' + escHtml(b.operator || 'Console') + '</span>';
                    html += '</div>';
                }
                html += '</div>';
            } else {
                html += '<div class="bf-bans-section" style="background:#f9fafb;border-color:#e5e7eb;">';
                html += '<div class="bf-bans-title" style="color:#9ca3af;"><i class="fa fa-info-circle"></i> 反馈时无生效封禁记录</div>';
                html += '</div>';
            }
            // Resolve info
            if (r.resolved) {
                html += '<div class="bf-resolve-info">';
                html += '<div class="bf-resolve-label"><i class="fa fa-check-circle"></i> 解决结果 (' + fmtTime(r.resolved_at) + ')</div>';
                html += escHtml(r.resolve_result || '无说明');
                html += '</div>';
            }
            // Actions
            if (!r.resolved) {
                html += '<div class="bf-card-actions">';
                html += '<button class="bf-btn bf-btn-resolve" data-act="resolve" data-id="' + r.id + '"><i class="fa fa-check"></i> 标记已解决</button>';
                html += '</div>';
            }
            html += '</div>';
        }
        list.innerHTML = html;
    }

    function loadRecords() {
        fetch(API).then(function(r){ return r.json(); }).then(function(d){
            allRecords = d.records || [];
            allRecords.sort(function(a,b){ return (b.time||0) - (a.time||0); });
            render();
        }).catch(function(e){ showToast('加载失败: ' + e, 'error'); });
    }

    function openResolve(id) {
        resolveTargetId = id;
        document.getElementById('bf-resolve-text').value = '';
        document.getElementById('bf-resolve-modal').classList.add('active');
        document.getElementById('bf-resolve-text').focus();
    }

    function closeResolve() {
        resolveTargetId = null;
        document.getElementById('bf-resolve-modal').classList.remove('active');
    }

    function confirmResolve() {
        if (!resolveTargetId) return;
        var result = document.getElementById('bf-resolve-text').value.trim();
        if (!result) { showToast('请输入解决结果', 'error'); return; }
        fetch(RESOLVE_API, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({id: resolveTargetId, result: result})
        }).then(function(r){ return r.json(); }).then(function(d){
            showToast(d.msg || '已标记解决', d.success !== false ? 'success' : 'error');
            closeResolve();
            loadRecords();
        }).catch(function(e){ showToast('操作失败: ' + e, 'error'); });
    }

    document.addEventListener('click', function(e) {
        var btn = e.target.closest ? e.target.closest('[data-act]') : null;
        if (!btn) return;
        var act = btn.getAttribute('data-act');
        if (act === 'resolve') openResolve(parseInt(btn.getAttribute('data-id')));
        else if (act === 'close-resolve') closeResolve();
        else if (act === 'confirm-resolve') confirmResolve();
    });

    var overlay = document.getElementById('bf-resolve-modal');
    if (overlay) overlay.addEventListener('click', function(e){ if (e.target === overlay) closeResolve(); });

    var chips = document.querySelectorAll('.bf-chip');
    for (var ci = 0; ci < chips.length; ci++) {
        chips[ci].addEventListener('click', function(){
            for (var j = 0; j < chips.length; j++) chips[j].classList.remove('active');
            this.classList.add('active');
            statusFilter = this.getAttribute('data-filter');
            render();
        });
    }

    var searchInput = document.getElementById('bf-search');
    var searchTimer = null;
    if (searchInput) searchInput.addEventListener('input', function(){
        clearTimeout(searchTimer);
        var val = this.value;
        searchTimer = setTimeout(function(){ searchQuery = val; render(); }, 300);
    });

    document.getElementById('bf-refresh').addEventListener('click', function(){ loadRecords(); showToast('已刷新', 'success'); });

    /* ---- 群聊控制 ---- */
    var gcRows = [];
    function gcRender() {
        var list = document.getElementById('bf-gc-list');
        if (!list) return;
        if (!gcRows.length) {
            list.innerHTML = '<div style="text-align:center;padding:16px;color:#9ca3af;font-size:13px;">没有可选的群。请用下面的输入框手动添加群号。</div>';
            return;
        }
        var h = '';
        for (var i = 0; i < gcRows.length; i++) {
            var r = gcRows[i];
            var name = r.name ? '（' + escHtml(r.name) + '）' : '';
            var tail = '';
            if (r.source === 'configured') tail = ' <span style="font-size:11px;color:#d97706;margin-left:4px;">已配置但不在群列表</span>';
            else if (r.source === 'cached') tail = ' <span style="font-size:11px;color:#9ca3af;margin-left:4px;">来自缓存</span>';
            h += '<label class="gc-row">';
            h += '<input type="checkbox" class="gc-cb" data-gid="' + r.id + '"' + (r.picked ? ' checked' : '') + ' style="width:16px;height:16px;" />';
            h += '<span style="font-size:13px;">' + escHtml(r.id) + name + tail + '</span></label>';
        }
        list.innerHTML = h;
    }
    function gcLoad() {
        var notice = document.getElementById('bf-gc-notice');
        if (notice) notice.style.display = 'none';
        fetch(GC_API).then(function(r){ return r.json(); }).then(function(d) {
            if (!d.success) { showToast(d.message || '群列表加载失败', 'error'); return; }
            gcRows = d.groups || [];
            gcRender();
            if (d.notice && notice) { notice.style.display = 'block'; notice.textContent = d.notice; notice.style.background = '#fef3c7'; notice.style.color = '#92400e'; notice.style.borderRadius = '6px'; notice.style.padding = '8px 12px'; notice.style.fontSize = '12px'; }
        }).catch(function(e) { showToast('群列表加载失败: ' + e, 'error'); });
    }
    function gcSave() {
        var cbs = document.querySelectorAll('.gc-cb');
        var groups = [];
        for (var i = 0; i < cbs.length; i++) { if (cbs[i].checked) groups.push(parseInt(cbs[i].dataset.gid)); }
        var tip = groups.length ? '确认让误封反馈在这 ' + groups.length + ' 个群生效？' : '确认保存为空？误封反馈将在所有群都不生效。';
        if (!confirm(tip)) return;
        fetch(GC_API, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({groups: groups})
        }).then(function(r){ return r.json(); }).then(function(d) {
            showToast(d.message || (d.success ? '已保存' : '保存失败'), d.success ? 'success' : 'error');
            if (d.success) gcLoad();
        }).catch(function(e) { showToast('保存失败: ' + e, 'error'); });
    }
    gcLoad();
    document.getElementById('bf-gc-refresh').addEventListener('click', function(){ gcLoad(); showToast('已刷新群列表', 'success'); });
    document.getElementById('bf-gc-save').addEventListener('click', function(){ gcSave(); });
    document.getElementById('bf-gc-add').addEventListener('click', function(){
        var input = document.getElementById('bf-gc-manual');
        var gid = parseInt(input.value);
        if (isNaN(gid) || gid <= 0) { showToast('请输入有效的群号', 'error'); return; }
        var exists = false;
        for (var i = 0; i < gcRows.length; i++) { if (gcRows[i].id === gid) { exists = true; gcRows[i].picked = true; break; } }
        if (!exists) gcRows.push({id: gid, name: '', source: 'configured', picked: true});
        gcRender();
        input.value = '';
    });

    loadRecords();
})();
</script>
'''
