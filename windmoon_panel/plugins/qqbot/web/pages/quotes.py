# 由 web_pages.py 拆分而来（C2）：后台「quotes」页面 HTML/JS 生成

def _get_quotes_html():
    return '''
<style>
.ql-wrap {
    background: #fff;
    border-radius: 12px;
    box-shadow: 0 2px 12px rgba(0,0,0,0.08);
    padding: 28px;
    max-width: 960px;
    margin: 20px auto;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
}
.ql-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 20px;
    flex-wrap: wrap;
    gap: 12px;
}
.ql-header h3 {
    margin: 0;
    font-size: 20px;
    color: #1f2937;
    border-left: 4px solid #f59e0b;
    padding-left: 12px;
}
.ql-stats {
    display: flex;
    gap: 16px;
    align-items: center;
}
.ql-stat {
    font-size: 13px;
    color: #6b7280;
    background: #f9fafb;
    padding: 6px 14px;
    border-radius: 20px;
    border: 1px solid #e5e7eb;
}
.ql-stat b { color: #1f2937; }
.ql-toolbar {
    display: flex;
    gap: 10px;
    align-items: center;
    margin-bottom: 16px;
    flex-wrap: wrap;
}
.ql-search {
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
.ql-search:focus {
    outline: none;
    border-color: #f59e0b;
    box-shadow: 0 0 0 3px rgba(245,158,11,0.1);
}
.ql-btn {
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
.ql-btn-primary {
    background: linear-gradient(135deg, #f59e0b 0%, #d97706 100%);
    color: #fff;
    box-shadow: 0 4px 6px -1px rgba(217,119,6,0.2);
}
.ql-btn-primary:hover {
    transform: translateY(-1px);
    box-shadow: 0 6px 12px -2px rgba(217,119,6,0.25);
}
.ql-btn-sm { padding: 5px 10px; font-size: 12px; border-radius: 6px; }
.ql-btn-del {
    background: #fef2f2;
    color: #ef4444;
    border: 1px solid #fecaca;
}
.ql-btn-del:hover { background: #fee2e2; color: #dc2626; }
.ql-list {
    display: flex;
    flex-direction: column;
    gap: 10px;
}
.ql-card {
    background: #fff;
    border: 1px solid #e5e7eb;
    border-radius: 10px;
    padding: 14px 18px;
    transition: border-color 0.2s, box-shadow 0.2s;
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 14px;
}
.ql-card:hover {
    border-color: #fde68a;
    box-shadow: 0 2px 8px rgba(245,158,11,0.08);
}
.ql-card-body { flex: 1; min-width: 0; }
.ql-card-meta {
    display: flex;
    gap: 8px;
    align-items: center;
    margin-bottom: 6px;
    flex-wrap: wrap;
}
.ql-tag {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: 12px;
    padding: 3px 10px;
    border-radius: 20px;
    font-weight: 500;
}
.ql-tag-uid { background: #eff6ff; color: #2563eb; border: 1px solid #bfdbfe; }
.ql-tag-gid { background: #f0fdf4; color: #16a34a; border: 1px solid #bbf7d0; }
.ql-card-text {
    font-size: 14px;
    color: #374151;
    line-height: 1.6;
    word-break: break-all;
}
.ql-card-time {
    font-size: 12px;
    color: #9ca3af;
    margin-top: 6px;
}
.ql-card-actions { flex-shrink: 0; }
.ql-empty {
    text-align: center;
    padding: 60px 20px;
    color: #9ca3af;
    font-size: 14px;
}
.ql-empty i { font-size: 36px; display: block; margin-bottom: 12px; color: #d1d5db; }
.ql-pagination {
    display: flex;
    justify-content: center;
    gap: 8px;
    margin-top: 16px;
}
.ql-page-btn {
    padding: 6px 14px;
    border: 1px solid #e5e7eb;
    border-radius: 6px;
    font-size: 12px;
    background: #fff;
    color: #374151;
    cursor: pointer;
    transition: all 0.15s;
}
.ql-page-btn:hover { background: #f3f4f6; }
.ql-page-btn.active {
    background: #f59e0b;
    color: #fff;
    border-color: #f59e0b;
}
.ql-page-btn:disabled { opacity: 0.4; cursor: not-allowed; }
.ql-toast {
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
.ql-toast.show { transform: translateX(0); }
.ql-toast-success { background: #ecfdf5; color: #059669; border: 1px solid #a7f3d0; }
.ql-toast-error { background: #fef2f2; color: #dc2626; border: 1px solid #fecaca; }
</style>
<div class="ql-wrap">
    <div class="ql-header">
        <h3><i class="fa fa-quote-left" style="margin-right:8px;font-size:18px;vertical-align:middle;"></i>群语录管理</h3>
        <div class="ql-stats">
            <span class="ql-stat">总计: <b id="ql-total">0</b></span>
            <span class="ql-stat">用户: <b id="ql-users">0</b></span>
        </div>
    </div>
    <div class="ql-toolbar">
        <input class="ql-search" id="ql-search" type="text" placeholder="搜索语录内容..." />
        <button class="ql-btn ql-btn-primary" id="ql-refresh"><i class="fa fa-refresh"></i> 刷新</button>
    </div>
    <div class="ql-list" id="ql-list"></div>
    <div class="ql-pagination" id="ql-pagination"></div>
</div>
<div class="ql-toast" id="ql-toast"></div>
<script>
(function(){
    var API = '/qqbot_api/quotes';
    var allQuotes = [];
    var currentPage = 1;
    var totalQuotes = 0;
    var toastTimer = null;
    var searchQuery = '';

    function showToast(msg, type) {
        var el = document.getElementById('ql-toast');
        el.innerText = msg;
        el.className = 'ql-toast ql-toast-' + (type || 'success') + ' show';
        clearTimeout(toastTimer);
        toastTimer = setTimeout(function(){ el.className = 'ql-toast'; }, 2500);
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
        var list = document.getElementById('ql-list');
        var filtered = allQuotes;
        if (searchQuery) {
            var q = searchQuery.toLowerCase();
            filtered = allQuotes.filter(function(r){ return (r.content||'').toLowerCase().indexOf(q) >= 0; });
        }
        if (!filtered.length) {
            list.innerHTML = '<div class="ql-empty"><i class="fa fa-quote-left"></i>' + (searchQuery ? '没有匹配的语录' : '暂无语录') + '</div>';
            return;
        }
        var html = '';
        for (var i = 0; i < filtered.length; i++) {
            var r = filtered[i];
            html += '<div class="ql-card">' +
                '<div class="ql-card-body">' +
                '<div class="ql-card-meta">' +
                '<span class="ql-tag ql-tag-uid"><i class="fa fa-user"></i> ' + r.uid + '</span>' +
                '<span class="ql-tag ql-tag-gid"><i class="fa fa-users"></i> ' + r.gid + '</span>' +
                '</div>' +
                '<div class="ql-card-text">' + escHtml(r.content) + '</div>' +
                '<div class="ql-card-time"><i class="fa fa-clock-o" style="margin-right:4px;"></i>' + fmtTime(r.ts) + '</div>' +
                '</div>' +
                '<div class="ql-card-actions">' +
                '<button class="ql-btn ql-btn-sm ql-btn-del" data-act="del-quote" data-id="' + r.id + '"><i class="fa fa-trash-o"></i></button>' +
                '</div></div>';
        }
        list.innerHTML = html;
    }

    function renderPagination() {
        var el = document.getElementById('ql-pagination');
        var totalPages = Math.ceil(totalQuotes / 20) || 1;
        if (totalPages <= 1) { el.innerHTML = ''; return; }
        var html = '';
        html += '<button class="ql-page-btn" data-page="' + (currentPage - 1) + '"' + (currentPage <= 1 ? ' disabled' : '') + '>&laquo;</button>';
        for (var p = 1; p <= totalPages && p <= 10; p++) {
            html += '<button class="ql-page-btn' + (p === currentPage ? ' active' : '') + '" data-page="' + p + '">' + p + '</button>';
        }
        html += '<button class="ql-page-btn" data-page="' + (currentPage + 1) + '"' + (currentPage >= totalPages ? ' disabled' : '') + '>&raquo;</button>';
        el.innerHTML = html;
    }

    function loadQuotes(page) {
        currentPage = page || 1;
        var url = API + '?page=' + currentPage + '&per_page=20';
        fetch(url).then(function(r){ return r.json(); }).then(function(d) {
            allQuotes = d.rows || [];
            totalQuotes = d.total || 0;
            document.getElementById('ql-total').innerText = totalQuotes;
            document.getElementById('ql-users').innerText = d.users || '?';
            render();
            renderPagination();
        }).catch(function(e){ showToast('加载失败: ' + e, 'error'); });
    }

    function deleteQuote(id) {
        fetch(API, {
            method: 'DELETE',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({id: id})
        }).then(function(r){ return r.json(); }).then(function(d) {
            showToast(d.msg || '删除成功', 'success');
            loadQuotes(currentPage);
        }).catch(function(e){ showToast('删除失败: ' + e, 'error'); });
    }

    document.addEventListener('click', function(e) {
        var btn = e.target.closest ? e.target.closest('[data-act]') : null;
        if (!btn && e.target && e.target.getAttribute) {
            btn = e.target.getAttribute('data-act') ? e.target : null;
        }
        if (!btn) return;
        var act = btn.getAttribute('data-act');
        if (act === 'del-quote') {
            deleteQuote(parseInt(btn.getAttribute('data-id')));
        }
    });

    document.addEventListener('click', function(e) {
        var btn = e.target.closest ? e.target.closest('.ql-page-btn') : null;
        if (!btn) return;
        var p = parseInt(btn.getAttribute('data-page'));
        if (p && !btn.disabled) loadQuotes(p);
    });

    var searchInput = document.getElementById('ql-search');
    if (searchInput) searchInput.addEventListener('input', function(){ searchQuery = this.value; render(); });
    var refreshBtn = document.getElementById('ql-refresh');
    if (refreshBtn) refreshBtn.addEventListener('click', function(){ loadQuotes(1); });

    loadQuotes(1);
})();
</script>
'''
