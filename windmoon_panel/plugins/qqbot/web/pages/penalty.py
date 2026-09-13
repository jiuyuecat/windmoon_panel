# 由 web_pages.py 拆分而来（C2）：后台「penalty」页面 HTML/JS 生成

def _get_penalty_html():
    return '''
<style>
.pen-wrap {
    background: #fff;
    border-radius: 12px;
    box-shadow: 0 2px 12px rgba(0,0,0,0.08);
    padding: 28px;
    max-width: 960px;
    margin: 20px auto;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
}
.pen-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 20px;
    flex-wrap: wrap;
    gap: 12px;
}
.pen-header h3 {
    margin: 0;
    font-size: 20px;
    color: #1f2937;
    border-left: 4px solid #dc2626;
    padding-left: 12px;
}
.pen-stats {
    display: flex;
    gap: 16px;
    align-items: center;
}
.pen-stat {
    font-size: 13px;
    color: #6b7280;
    background: #f9fafb;
    padding: 6px 14px;
    border-radius: 20px;
    border: 1px solid #e5e7eb;
}
.pen-stat b { color: #1f2937; }
.pen-toolbar {
    display: flex;
    gap: 10px;
    align-items: center;
    margin-bottom: 16px;
    flex-wrap: wrap;
}
.pen-search {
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
.pen-search:focus {
    outline: none;
    border-color: #dc2626;
    box-shadow: 0 0 0 3px rgba(220,38,38,0.1);
}
.pen-btn {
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
.pen-btn-primary {
    background: linear-gradient(135deg, #dc2626 0%, #b91c1c 100%);
    color: #fff;
    box-shadow: 0 4px 6px -1px rgba(185,28,28,0.2);
}
.pen-btn-primary:hover {
    transform: translateY(-1px);
    box-shadow: 0 6px 12px -2px rgba(185,28,28,0.25);
}
.pen-btn-primary:active { transform: translateY(0); }
.pen-btn-ghost {
    background: #f3f4f6;
    color: #4b5563;
    border: 1px solid #e5e7eb;
}
.pen-btn-ghost:hover { background: #e5e7eb; color: #1f2937; }
.pen-filter-chips {
    display: flex;
    gap: 8px;
}
.pen-chip {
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
.pen-chip:hover { border-color: #fca5a5; color: #dc2626; }
.pen-chip.active {
    background: #dc2626;
    color: #fff;
    border-color: #dc2626;
}
.pen-list {
    display: flex;
    flex-direction: column;
    gap: 10px;
}
.pen-card {
    background: #fff;
    border: 1px solid #e5e7eb;
    border-radius: 10px;
    padding: 16px 18px;
    transition: border-color 0.2s, box-shadow 0.2s;
}
.pen-card:hover {
    border-color: #fecaca;
    box-shadow: 0 2px 8px rgba(220,38,38,0.06);
}
.pen-card.pen-card-reset {
    opacity: 0.55;
    border-style: dashed;
    border-color: #d1d5db;
    background: #fafafa;
}
.pen-card.pen-card-reset:hover {
    opacity: 0.75;
    border-color: #9ca3af;
    box-shadow: none;
}
.pen-card-top {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 12px;
}
.pen-card-meta {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    align-items: center;
}
.pen-tag {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: 12px;
    padding: 3px 10px;
    border-radius: 20px;
    font-weight: 500;
}
.pen-tag-uid { background: #eff6ff; color: #2563eb; border: 1px solid #bfdbfe; }
.pen-tag-gid { background: #f0fdf4; color: #16a34a; border: 1px solid #bbf7d0; }
.pen-tag-warn {
    background: #fefce8;
    color: #ca8a04;
    border: 1px solid #fde68a;
}
.pen-tag-mute {
    background: #fef2f2;
    color: #dc2626;
    border: 1px solid #fecaca;
}
.pen-tag-reset {
    background: #f3f4f6;
    color: #9ca3af;
    border: 1px solid #e5e7eb;
}
.pen-card-time {
    font-size: 12px;
    color: #9ca3af;
    white-space: nowrap;
    flex-shrink: 0;
}
.pen-card-violation {
    margin-top: 10px;
    font-size: 14px;
    color: #374151;
    line-height: 1.6;
    word-break: break-all;
    background: #f9fafb;
    border: 1px solid #f3f4f6;
    border-radius: 8px;
    padding: 10px 14px;
}
.pen-card-violation.pen-card-violation-reset {
    background: #f5f5f5;
    border-color: #e5e7eb;
    color: #9ca3af;
}
.pen-card-count {
    font-size: 12px;
    color: #9ca3af;
    margin-top: 8px;
    font-family: "SF Mono", Monaco, monospace;
}
.pen-card-count.pen-card-count-reset {
    text-decoration: line-through;
    color: #d1d5db;
}
.pen-card-reset-info {
    margin-top: 8px;
    padding: 8px 12px;
    background: #f9fafb;
    border: 1px solid #e5e7eb;
    border-radius: 8px;
    font-size: 12px;
    color: #6b7280;
    display: flex;
    align-items: center;
    gap: 6px;
}
.pen-pagination {
    display: flex;
    justify-content: center;
    gap: 8px;
    margin-top: 16px;
}
.pen-page-btn {
    padding: 6px 14px;
    border: 1px solid #e5e7eb;
    border-radius: 6px;
    font-size: 12px;
    background: #fff;
    color: #374151;
    cursor: pointer;
    transition: all 0.15s;
}
.pen-page-btn:hover { background: #f3f4f6; }
.pen-page-btn.active {
    background: #dc2626;
    color: #fff;
    border-color: #dc2626;
}
.pen-page-btn:disabled { opacity: 0.4; cursor: not-allowed; }
.pen-empty {
    text-align: center;
    padding: 60px 20px;
    color: #9ca3af;
    font-size: 14px;
}
.pen-empty i { font-size: 36px; display: block; margin-bottom: 12px; color: #d1d5db; }
.pen-toast {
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
.pen-toast.show { transform: translateX(0); }
.pen-toast-success { background: #ecfdf5; color: #059669; border: 1px solid #a7f3d0; }
.pen-toast-error { background: #fef2f2; color: #dc2626; border: 1px solid #fecaca; }
</style>
<div class="pen-wrap">
    <div class="pen-header">
        <h3><i class="fa fa-gavel" style="margin-right:8px;font-size:18px;vertical-align:middle;"></i>违禁处罚记录</h3>
        <div class="pen-stats">
            <span class="pen-stat">总计: <b id="pen-total">0</b></span>
            <span class="pen-stat">活跃用户: <b id="pen-active">0</b></span>
        </div>
    </div>
    <div class="pen-toolbar">
        <input class="pen-search" id="pen-search" type="text" placeholder="搜索用户QQ、群号或违禁内容..." />
        <div class="pen-filter-chips">
            <span class="pen-chip active" data-filter="">全部</span>
            <span class="pen-chip" data-filter="警告">警告</span>
            <span class="pen-chip" data-filter="禁言">禁言</span>
        </div>
        <button class="pen-btn pen-btn-primary" id="pen-refresh"><i class="fa fa-refresh"></i> 刷新</button>
    </div>
    <div class="pen-list" id="pen-list"></div>
    <div class="pen-pagination" id="pen-pagination"></div>
</div>
<div class="pen-toast" id="pen-toast"></div>
<script>
(function(){
    var API = '/qqbot_api/penalty_records';
    var allRecords = [];
    var counterMap = {};
    var totalRecords = 0;
    var currentPage = 1;
    var toastTimer = null;
    var searchQuery = '';
    var actionFilter = '';

    function showToast(msg, type) {
        var el = document.getElementById('pen-toast');
        el.innerText = msg;
        el.className = 'pen-toast pen-toast-' + (type || 'success') + ' show';
        clearTimeout(toastTimer);
        toastTimer = setTimeout(function(){ el.className = 'pen-toast'; }, 2500);
    }

    function fmtTime(ts) {
        if (!ts) return '';
        var d = new Date(ts * 1000);
        var pad = function(n){ return n < 10 ? '0' + n : n; };
        return d.getFullYear() + '-' + pad(d.getMonth()+1) + '-' + pad(d.getDate()) + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds());
    }

    function fmtDur(sec) {
        if (!sec || sec <= 0) return '-';
        if (sec < 60) return sec + '秒';
        var m = Math.floor(sec / 60);
        if (m < 60) return m + '分钟';
        var h = Math.floor(m / 60);
        var rm = m % 60;
        return rm > 0 ? h + '小时' + rm + '分钟' : h + '小时';
    }

    function escHtml(s) {
        var d = document.createElement('div');
        d.appendChild(document.createTextNode(s));
        return d.innerHTML;
    }

    function render() {
        var list = document.getElementById('pen-list');
        var filtered = allRecords;
        if (searchQuery) {
            var q = searchQuery.toLowerCase();
            filtered = allRecords.filter(function(r) {
                return String(r.uid||'').indexOf(q) >= 0
                    || String(r.gid||'').indexOf(q) >= 0
                    || (r.violation||'').toLowerCase().indexOf(q) >= 0;
            });
        }
        var activeCount = 0;
        for (var k in counterMap) { if (counterMap[k].active) activeCount++; }
        document.getElementById('pen-total').innerText = totalRecords;
        document.getElementById('pen-active').innerText = activeCount;
        if (!filtered.length) {
            list.innerHTML = '<div class="pen-empty"><i class="fa fa-shield"></i>' + (searchQuery ? '没有匹配的处罚记录' : '暂无处罚记录') + '</div>';
            return;
        }
        var html = '';
        for (var i = 0; i < filtered.length; i++) {
            var r = filtered[i];
            var isReset = !!r.reset_at;
            var cardCls = 'pen-card' + (isReset ? ' pen-card-reset' : '');
            var actCls = r.action === '警告' ? 'pen-tag-warn' : 'pen-tag-mute';
            var actIcon = r.action === '警告' ? 'exclamation-triangle' : 'clock-o';
            var violationCls = 'pen-card-violation' + (isReset ? ' pen-card-violation-reset' : '');
            var countCls = 'pen-card-count' + (isReset ? ' pen-card-count-reset' : '');
            html += '<div class="' + cardCls + '">';
            html += '<div class="pen-card-top">';
            html += '<div class="pen-card-meta">';
            html += '<span class="pen-tag pen-tag-uid"><i class="fa fa-user"></i> ' + r.uid + '</span>';
            html += '<span class="pen-tag pen-tag-gid"><i class="fa fa-users"></i> ' + r.gid + '</span>';
            html += '<span class="pen-tag ' + actCls + '"><i class="fa fa-' + actIcon + '"></i> ' + escHtml(r.action);
            if (r.action === '禁言') html += ' ' + fmtDur(r.mute_duration);
            html += '</span>';
            if (isReset) html += '<span class="pen-tag pen-tag-reset"><i class="fa fa-history"></i> 已重置</span>';
            html += '</div>';
            html += '<span class="pen-card-time"><i class="fa fa-clock-o" style="margin-right:4px;"></i>' + fmtTime(r.time) + '</span>';
            html += '</div>';
            html += '<div class="' + violationCls + '">' + escHtml(r.violation || '(空)') + '</div>';
            html += '<div class="' + countCls + '">';
            html += '第 ' + r.count + ' 次违规 · ID: ' + escHtml(String(r.uid)) + '_' + escHtml(String(r.gid)) + '_' + r.time;
            html += '</div>';
            if (isReset) {
                html += '<div class="pen-card-reset-info"><i class="fa fa-info-circle" style="color:#9ca3af;"></i> 处罚计数已于 ' + fmtTime(r.reset_at) + ' 重置</div>';
            }
            html += '</div>';
        }
        list.innerHTML = html;
    }

    function renderPagination() {
        var el = document.getElementById('pen-pagination');
        var totalPages = Math.ceil(totalRecords / 20) || 1;
        if (totalPages <= 1) { el.innerHTML = ''; return; }
        var html = '';
        html += '<button class="pen-page-btn" data-page="' + (currentPage - 1) + '"' + (currentPage <= 1 ? ' disabled' : '') + '>&laquo;</button>';
        var start = Math.max(1, currentPage - 4);
        var end = Math.min(totalPages, start + 9);
        if (end - start < 9) start = Math.max(1, end - 9);
        for (var p = start; p <= end; p++) {
            html += '<button class="pen-page-btn' + (p === currentPage ? ' active' : '') + '" data-page="' + p + '">' + p + '</button>';
        }
        html += '<button class="pen-page-btn" data-page="' + (currentPage + 1) + '"' + (currentPage >= totalPages ? ' disabled' : '') + '>&raquo;</button>';
        el.innerHTML = html;
    }

    function loadRecords(page) {
        currentPage = page || 1;
        var url = API + '?page=' + currentPage + '&per_page=20';
        if (actionFilter) url += '&action=' + encodeURIComponent(actionFilter);
        if (searchQuery) url += '&q=' + encodeURIComponent(searchQuery);
        fetch(url).then(function(r){ return r.json(); }).then(function(d) {
            allRecords = d.records || [];
            counterMap = d.counters || {};
            totalRecords = d.total || 0;
            render();
            renderPagination();
        }).catch(function(e){ showToast('加载失败: ' + e, 'error'); });
    }

    document.addEventListener('click', function(e) {
        var btn = e.target.closest ? e.target.closest('.pen-page-btn') : null;
        if (!btn) return;
        var p = parseInt(btn.getAttribute('data-page'));
        if (p && !btn.disabled) loadRecords(p);
    });

    var chips = document.querySelectorAll('.pen-chip');
    for (var ci = 0; ci < chips.length; ci++) {
        chips[ci].addEventListener('click', function(){
            for (var j = 0; j < chips.length; j++) chips[j].classList.remove('active');
            this.classList.add('active');
            actionFilter = this.getAttribute('data-filter');
            loadRecords(1);
        });
    }

    var searchInput = document.getElementById('pen-search');
    var searchTimer = null;
    if (searchInput) searchInput.addEventListener('input', function(){
        clearTimeout(searchTimer);
        var val = this.value;
        searchTimer = setTimeout(function(){ searchQuery = val; loadRecords(1); }, 300);
    });
    var refreshBtn = document.getElementById('pen-refresh');
    if (refreshBtn) refreshBtn.addEventListener('click', function(){ loadRecords(currentPage); showToast('已刷新', 'success'); });

    loadRecords(1);
})();
</script>
'''
