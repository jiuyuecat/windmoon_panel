# 由 web_pages.py 拆分而来（C2）：后台「ban_query」页面 HTML/JS 生成

def _get_ban_query_html():
    return '''
<style>
.bq-wrap {
    background: #fff;
    border-radius: 12px;
    box-shadow: 0 2px 12px rgba(0,0,0,0.08);
    padding: 28px;
    max-width: 960px;
    margin: 20px auto;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
}
.bq-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 24px;
    flex-wrap: wrap;
    gap: 12px;
}
.bq-header h3 {
    margin: 0;
    font-size: 20px;
    color: #1f2937;
    border-left: 4px solid #6366f1;
    padding-left: 12px;
}
.bq-search-bar {
    display: flex;
    gap: 10px;
    margin-bottom: 24px;
}
.bq-search-input {
    flex: 1;
    padding: 12px 16px;
    border: 2px solid #e5e7eb;
    border-radius: 10px;
    font-size: 14px;
    color: #374151;
    background: #fff;
    transition: border-color 0.2s, box-shadow 0.2s;
    box-sizing: border-box;
}
.bq-search-input:focus {
    outline: none;
    border-color: #6366f1;
    box-shadow: 0 0 0 3px rgba(99,102,241,0.1);
}
.bq-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    padding: 10px 24px;
    border: none;
    border-radius: 10px;
    font-size: 14px;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.15s;
    white-space: nowrap;
}
.bq-btn-primary {
    background: linear-gradient(135deg, #6366f1 0%, #4f46e5 100%);
    color: #fff;
    box-shadow: 0 4px 6px -1px rgba(79,70,229,0.2);
}
.bq-btn-primary:hover {
    transform: translateY(-1px);
    box-shadow: 0 6px 12px -2px rgba(79,70,229,0.25);
}
.bq-btn-primary:active { transform: translateY(0); }
.bq-btn-primary:disabled {
    opacity: 0.5;
    cursor: not-allowed;
    transform: none;
}
.bq-stats-row {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
    gap: 12px;
    margin-bottom: 20px;
}
.bq-stat-card {
    background: #fff;
    border: 1px solid #e5e7eb;
    border-radius: 10px;
    padding: 16px;
    text-align: center;
}
.bq-stat-value {
    font-size: 28px;
    font-weight: 700;
    color: #1f2937;
    font-variant-numeric: tabular-nums;
}
.bq-stat-label {
    font-size: 12px;
    color: #9ca3af;
    margin-top: 4px;
}
.bq-stat-card.active .bq-stat-value { color: #ef4444; }
.bq-stat-card.removed .bq-stat-value { color: #10b981; }
.bq-stat-card.expired .bq-stat-value { color: #9ca3af; }
.bq-section-title {
    font-size: 15px;
    font-weight: 700;
    color: #374151;
    margin: 20px 0 12px;
    display: flex;
    align-items: center;
    gap: 8px;
}
.bq-section-title i { color: #6366f1; }
.bq-card-list {
    display: flex;
    flex-direction: column;
    gap: 10px;
}
.bq-card {
    background: #fff;
    border: 1px solid #e5e7eb;
    border-radius: 12px;
    padding: 16px 20px;
    transition: border-color 0.2s, box-shadow 0.2s;
    position: relative;
    overflow: hidden;
}
.bq-card:hover {
    border-color: #c7d2fe;
    box-shadow: 0 4px 12px rgba(99,102,241,0.08);
}
.bq-card.bq-card-active { border-left: 4px solid #ef4444; }
.bq-card.bq-card-removed { border-left: 4px solid #10b981; }
.bq-card.bq-card-expired { border-left: 4px solid #d1d5db; }
.bq-card-top {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 12px;
}
.bq-card-meta {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    align-items: center;
}
.bq-tag {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: 12px;
    padding: 3px 10px;
    border-radius: 20px;
    font-weight: 600;
}
.bq-tag-ban { background: #fef2f2; color: #dc2626; border: 1px solid #fecaca; }
.bq-tag-mute { background: #fffbeb; color: #d97706; border: 1px solid #fde68a; }
.bq-tag-warn { background: #eff6ff; color: #2563eb; border: 1px solid #bfdbfe; }
.bq-tag-kick { background: #f5f3ff; color: #7c3aed; border: 1px solid #ddd6fe; }
.bq-tag-active { background: #fef2f2; color: #dc2626; border: 1px solid #fecaca; }
.bq-tag-removed { background: #ecfdf5; color: #059669; border: 1px solid #a7f3d0; }
.bq-tag-expired { background: #f3f4f6; color: #9ca3af; border: 1px solid #e5e7eb; }
.bq-card-time {
    font-size: 12px;
    color: #9ca3af;
    white-space: nowrap;
    flex-shrink: 0;
}
.bq-card-reason {
    margin-top: 10px;
    font-size: 14px;
    color: #374151;
    line-height: 1.6;
    background: #f9fafb;
    border-radius: 8px;
    padding: 10px 14px;
}
.bq-card-detail {
    margin-top: 10px;
    font-size: 12px;
    color: #6b7280;
    display: flex;
    gap: 16px;
    flex-wrap: wrap;
}
.bq-card-detail span {
    display: inline-flex;
    align-items: center;
    gap: 4px;
}
.bq-card-detail i { color: #9ca3af; }
.bq-card-removal {
    margin-top: 10px;
    padding: 8px 12px;
    background: #ecfdf5;
    border: 1px solid #a7f3d0;
    border-radius: 8px;
    font-size: 12px;
    color: #059669;
    display: flex;
    align-items: center;
    gap: 6px;
}
.bq-empty {
    text-align: center;
    padding: 60px 20px;
    color: #9ca3af;
    font-size: 14px;
}
.bq-empty i { font-size: 40px; display: block; margin-bottom: 12px; color: #d1d5db; }
.bq-placeholder {
    text-align: center;
    padding: 80px 20px;
    color: #9ca3af;
}
.bq-placeholder i { font-size: 48px; display: block; margin-bottom: 16px; color: #e5e7eb; }
.bq-placeholder p { font-size: 15px; margin: 0; }
.bq-loading {
    text-align: center;
    padding: 40px 20px;
    color: #6b7280;
}
.bq-loading i { font-size: 28px; display: block; margin-bottom: 12px; color: #6366f1; animation: bqSpin 1s linear infinite; }
@keyframes bqSpin { from { transform: rotate(0deg); } to { transform: rotate(360deg); } }
.bq-toast {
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
.bq-toast.show { transform: translateX(0); }
.bq-toast-success { background: #ecfdf5; color: #059669; border: 1px solid #a7f3d0; }
.bq-toast-error { background: #fef2f2; color: #dc2626; border: 1px solid #fecaca; }
</style>
<div class="bq-wrap">
    <div class="bq-header">
        <h3><i class="fa fa-shield" style="margin-right:8px;font-size:18px;vertical-align:middle;"></i>封禁查询</h3>
    </div>
    <div class="bq-search-bar">
        <input class="bq-search-input" id="bq-search" type="text" placeholder="输入玩家名查询封禁记录..." />
        <button class="bq-btn bq-btn-primary" id="bq-query-btn"><i class="fa fa-search"></i> 查询</button>
    </div>
    <div id="bq-result">
        <div class="bq-placeholder"><i class="fa fa-search"></i><p>输入玩家名开始查询</p></div>
    </div>
</div>
<div class="bq-toast" id="bq-toast"></div>
<script>
(function(){
    var API = '/qqbot_api/ban_query';
    var toastTimer = null;

    function showToast(msg, type) {
        var el = document.getElementById('bq-toast');
        el.innerText = msg;
        el.className = 'bq-toast bq-toast-' + (type || 'success') + ' show';
        clearTimeout(toastTimer);
        toastTimer = setTimeout(function(){ el.className = 'bq-toast'; }, 2500);
    }

    function escHtml(s) {
        var d = document.createElement('div');
        d.appendChild(document.createTextNode(s));
        return d.innerHTML;
    }

    function fmtTime(iso) {
        if (!iso) return '-';
        var d = new Date(iso);
        var pad = function(n){ return n < 10 ? '0' + n : n; };
        return d.getFullYear() + '-' + pad(d.getMonth()+1) + '-' + pad(d.getDate()) + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes());
    }

    var typeMap = {BAN:'bq-tag-ban', MUTE:'bq-tag-mute', WARN:'bq-tag-warn', KICK:'bq-tag-kick'};
    var typeLabel = {BAN:'🔨 封禁', MUTE:'🔇 禁言', WARN:'⚠️ 警告', KICK:'👢 踢出'};
    var statusMap = {active:'bq-tag-active', removed:'bq-tag-removed', expired:'bq-tag-expired'};
    var statusLabel = {active:'生效中', removed:'已撤销', expired:'已过期', permanent:'永久'};

    function doQuery() {
        var name = document.getElementById('bq-search').value.trim();
        if (!name) { showToast('请输入玩家名', 'error'); return; }
        var result = document.getElementById('bq-result');
        result.innerHTML = '<div class="bq-loading"><i class="fa fa-spinner"></i>正在查询 ' + escHtml(name) + '...</div>';
        fetch(API + '?name=' + encodeURIComponent(name))
        .then(function(r){ return r.json(); })
        .then(function(d) {
            if (!d.success) { result.innerHTML = '<div class="bq-empty"><i class="fa fa-exclamation-circle"></i>' + escHtml(d.msg || '查询失败') + '</div>'; return; }
            if (!d.records || !d.records.length) {
                result.innerHTML = '<div class="bq-empty"><i class="fa fa-check-circle" style="color:#10b981;"></i>玩家 ' + escHtml(name) + ' 暂无处罚记录</div>';
                return;
            }
            var stats = d.stats || {};
            var html = '';
            // Stats
            html += '<div class="bq-stats-row">';
            html += '<div class="bq-stat-card"><div class="bq-stat-value">' + (stats.total||0) + '</div><div class="bq-stat-label">总处罚</div></div>';
            html += '<div class="bq-stat-card active"><div class="bq-stat-value">' + (stats.active||0) + '</div><div class="bq-stat-label">生效中</div></div>';
            html += '<div class="bq-stat-card removed"><div class="bq-stat-value">' + (stats.removed||0) + '</div><div class="bq-stat-label">已撤销</div></div>';
            html += '<div class="bq-stat-card"><div class="bq-stat-value">' + (stats.ban||0) + '</div><div class="bq-stat-label">封禁</div></div>';
            html += '<div class="bq-stat-card expired"><div class="bq-stat-value">' + (stats.expired||0) + '</div><div class="bq-stat-label">已过期</div></div>';
            html += '</div>';
            // Cards
            html += '<div class="bq-section-title"><i class="fa fa-list"></i> 处罚记录 (' + d.records.length + ')</div>';
            html += '<div class="bq-card-list">';
            for (var i = 0; i < d.records.length; i++) {
                var r = d.records[i];
                var cardCls = 'bq-card';
                if (r.removed) cardCls += ' bq-card-removed';
                else if (r.status === 'active' || r.status === 'permanent') cardCls += ' bq-card-active';
                else cardCls += ' bq-card-expired';
                html += '<div class="' + cardCls + '">';
                html += '<div class="bq-card-top">';
                html += '<div class="bq-card-meta">';
                html += '<span class="bq-tag ' + (typeMap[r.type]||'') + '">' + (typeLabel[r.type]||r.type) + '</span>';
                html += '<span class="bq-tag ' + (statusMap[r.status]||'') + '">' + (statusLabel[r.status]||r.status) + '</span>';
                html += '</div>';
                html += '<span class="bq-card-time"><i class="fa fa-clock-o" style="margin-right:4px;"></i>' + fmtTime(r.start_time) + '</span>';
                html += '</div>';
                html += '<div class="bq-card-reason">' + escHtml(r.reason || '无原因') + '</div>';
                html += '<div class="bq-card-detail">';
                html += '<span><i class="fa fa-user"></i> 操作者: ' + escHtml(r.operator || 'Console') + '</span>';
                html += '<span><i class="fa fa-clock-o"></i> 结束: ' + (r.end_time ? fmtTime(r.end_time) : '永久') + '</span>';
                if (r.scope) html += '<span><i class="fa fa-globe"></i> 范围: ' + escHtml(r.scope) + '</span>';
                html += '</div>';
                if (r.removed && r.removal_reason) {
                    html += '<div class="bq-card-removal"><i class="fa fa-check-circle"></i> 撤销原因: ' + escHtml(r.removal_reason) + (r.remover ? ' (by ' + escHtml(r.remover) + ')' : '') + '</div>';
                }
                html += '</div>';
            }
            html += '</div>';
            result.innerHTML = html;
        })
        .catch(function(e) {
            result.innerHTML = '<div class="bq-empty"><i class="fa fa-exclamation-triangle"></i>查询失败: ' + escHtml(String(e)) + '</div>';
        });
    }

    document.getElementById('bq-query-btn').addEventListener('click', doQuery);
    document.getElementById('bq-search').addEventListener('keydown', function(e){ if (e.key === 'Enter') doQuery(); });
})();
</script>
'''
