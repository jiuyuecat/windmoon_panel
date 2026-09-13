# 由 web_pages.py 拆分而来（C2）：后台「status」页面 HTML/JS 生成

def _get_status_html():
    return '''
<style>
.st-wrap {
    background: #fff;
    border-radius: 12px;
    box-shadow: 0 2px 12px rgba(0,0,0,0.08);
    padding: 28px;
    max-width: 1080px;
    margin: 20px auto;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
}
.st-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 24px;
    flex-wrap: wrap;
    gap: 12px;
}
.st-header h3 {
    margin: 0;
    font-size: 20px;
    color: #1f2937;
    border-left: 4px solid #3b82f6;
    padding-left: 12px;
}
.st-header-actions {
    display: flex;
    gap: 10px;
    align-items: center;
}
.st-btn {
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
.st-btn-primary {
    background: linear-gradient(135deg, #3b82f6 0%, #2563eb 100%);
    color: #fff;
    box-shadow: 0 4px 6px -1px rgba(37,99,235,0.2);
}
.st-btn-primary:hover {
    transform: translateY(-1px);
    box-shadow: 0 6px 12px -2px rgba(37,99,235,0.25);
}
.st-btn-primary:active { transform: translateY(0); }
.st-btn-ghost {
    background: #f3f4f6;
    color: #4b5563;
    border: 1px solid #e5e7eb;
}
.st-btn-ghost:hover { background: #e5e7eb; color: #1f2937; }
.st-btn-danger {
    background: linear-gradient(135deg, #ef4444 0%, #dc2626 100%);
    color: #fff;
    box-shadow: 0 4px 6px -1px rgba(220,38,38,0.2);
}
.st-btn-danger:hover { transform: translateY(-1px); box-shadow: 0 6px 12px -2px rgba(220,38,38,0.25); }

/* ---- 健康状态横幅 ---- */
.st-health-bar {
    display: flex;
    align-items: center;
    gap: 16px;
    padding: 20px 24px;
    border-radius: 12px;
    margin-bottom: 24px;
    transition: all 0.3s;
}
.st-health-bar.online {
    background: linear-gradient(135deg, #ecfdf5 0%, #d1fae5 100%);
    border: 1px solid #a7f3d0;
}
.st-health-bar.offline {
    background: linear-gradient(135deg, #fef2f2 0%, #fee2e2 100%);
    border: 1px solid #fecaca;
}
.st-health-dot {
    width: 16px; height: 16px;
    border-radius: 50%;
    flex-shrink: 0;
    position: relative;
}
.st-health-dot.online { background: #10b981; box-shadow: 0 0 0 4px rgba(16,185,129,0.2); }
.st-health-dot.online::after {
    content: "";
    position: absolute;
    inset: -6px;
    border-radius: 50%;
    border: 2px solid #10b981;
    animation: stPulse 2s ease-out infinite;
}
@keyframes stPulse { 0% { transform: scale(1); opacity: 0.6; } 100% { transform: scale(1.6); opacity: 0; } }
.st-health-dot.offline { background: #ef4444; box-shadow: 0 0 0 4px rgba(239,68,68,0.2); }
.st-health-info { flex: 1; }
.st-health-title {
    font-size: 16px;
    font-weight: 700;
    margin-bottom: 2px;
}
.st-health-title.online { color: #065f46; }
.st-health-title.offline { color: #991b1b; }
.st-health-sub {
    font-size: 13px;
    color: #6b7280;
}

/* ---- 统计卡片 ---- */
.st-stats {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
    gap: 14px;
    margin-bottom: 28px;
}
.st-stat-card {
    background: #fff;
    border: 1px solid #e5e7eb;
    border-radius: 10px;
    padding: 18px 20px;
    transition: border-color 0.2s, box-shadow 0.2s;
}
.st-stat-card:hover {
    border-color: #bfdbfe;
    box-shadow: 0 2px 8px rgba(59,130,246,0.06);
}
.st-stat-card .st-stat-icon {
    width: 36px; height: 36px;
    border-radius: 8px;
    display: flex; align-items: center; justify-content: center;
    font-size: 16px;
    margin-bottom: 12px;
}
.st-stat-card .st-stat-icon.blue { background: #eff6ff; color: #2563eb; }
.st-stat-card .st-stat-icon.amber { background: #fffbeb; color: #d97706; }
.st-stat-card .st-stat-icon.red { background: #fef2f2; color: #dc2626; }
.st-stat-card .st-stat-icon.green { background: #ecfdf5; color: #059669; }
.st-stat-card .st-stat-icon.purple { background: #f5f3ff; color: #7c3aed; }
.st-stat-label {
    font-size: 12px;
    color: #9ca3af;
    margin-bottom: 4px;
    font-weight: 500;
}
.st-stat-value {
    font-size: 22px;
    font-weight: 700;
    color: #1f2937;
    font-variant-numeric: tabular-nums;
}

/* ---- 错误列表 ---- */
.st-errors-section {
    margin-top: 8px;
}
.st-errors-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 14px;
    flex-wrap: wrap;
    gap: 10px;
}
.st-errors-header h4 {
    margin: 0;
    font-size: 16px;
    color: #1f2937;
    display: flex;
    align-items: center;
    gap: 8px;
}
.st-filter-chips {
    display: flex;
    gap: 6px;
    flex-wrap: wrap;
}
.st-chip {
    padding: 5px 14px;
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
.st-chip:hover { border-color: #93c5fd; color: #2563eb; }
.st-chip.active { background: #3b82f6; color: #fff; border-color: #3b82f6; }
.st-error-list {
    display: flex;
    flex-direction: column;
    gap: 8px;
}
.st-error-card {
    background: #fff;
    border: 1px solid #e5e7eb;
    border-radius: 10px;
    overflow: hidden;
    transition: border-color 0.2s, box-shadow 0.2s;
}
.st-error-card:hover { box-shadow: 0 2px 8px rgba(0,0,0,0.04); }
.st-error-card.level-P0 { border-left: 3px solid #dc2626; }
.st-error-card.level-P1 { border-left: 3px solid #f59e0b; }
.st-error-card.level-P2 { border-left: 3px solid #3b82f6; }
.st-error-card.level-P3 { border-left: 3px solid #d1d5db; }
.st-error-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 12px 16px;
    cursor: pointer;
    gap: 10px;
    user-select: none;
    transition: background 0.15s;
}
.st-error-head:hover { background: #fafafa; }
.st-error-meta {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
    flex: 1;
    min-width: 0;
}
.st-tag {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: 11px;
    padding: 2px 8px;
    border-radius: 20px;
    font-weight: 600;
    white-space: nowrap;
    flex-shrink: 0;
}
.st-tag-incident-P0 { background: #fef2f2; color: #dc2626; border: 1px solid #fecaca; }
.st-tag-incident-P1 { background: #fffbeb; color: #d97706; border: 1px solid #fde68a; }
.st-tag-incident-P2 { background: #eff6ff; color: #2563eb; border: 1px solid #bfdbfe; }
.st-tag-incident-P3 { background: #f3f4f6; color: #6b7280; border: 1px solid #e5e7eb; }
.st-tag-danger-致命 { background: #fef2f2; color: #991b1b; border: 1px solid #fca5a5; }
.st-tag-danger-高危 { background: #fff7ed; color: #c2410c; border: 1px solid #fed7aa; }
.st-tag-danger-中危 { background: #fffbeb; color: #a16207; border: 1px solid #fde68a; }
.st-tag-danger-低危 { background: #f0fdf4; color: #15803d; border: 1px solid #bbf7d0; }
.st-error-context {
    font-size: 13px;
    font-weight: 600;
    color: #374151;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    max-width: 260px;
}
.st-error-time {
    font-size: 12px;
    color: #9ca3af;
    white-space: nowrap;
    flex-shrink: 0;
}
.st-error-expand {
    font-size: 12px;
    color: #9ca3af;
    transition: transform 0.2s;
    flex-shrink: 0;
    width: 20px;
    text-align: center;
}
.st-error-expand.open { transform: rotate(90deg); }
.st-error-detail {
    display: none;
    padding: 0 16px 14px;
    border-top: 1px solid #f3f4f6;
}
.st-error-detail.open { display: block; }
.st-detail-row {
    display: flex;
    gap: 8px;
    padding: 6px 0;
    font-size: 13px;
    align-items: flex-start;
}
.st-detail-label {
    color: #9ca3af;
    min-width: 68px;
    flex-shrink: 0;
    font-weight: 500;
}
.st-detail-value {
    color: #374151;
    word-break: break-all;
}
.st-detail-value.mono {
    font-family: "SF Mono", Monaco, Inconsolata, "Fira Code", monospace;
    font-size: 12px;
    background: #f9fafb;
    border: 1px solid #e5e7eb;
    border-radius: 6px;
    padding: 8px 12px;
    max-height: 200px;
    overflow-y: auto;
    white-space: pre-wrap;
    line-height: 1.6;
    width: 100%;
    box-sizing: border-box;
}
.st-detail-value.mono::-webkit-scrollbar { width: 5px; }
.st-detail-value.mono::-webkit-scrollbar-thumb { background: #d1d5db; border-radius: 3px; }
.st-empty {
    text-align: center;
    padding: 48px 20px;
    color: #9ca3af;
    font-size: 14px;
}
.st-empty i { font-size: 32px; display: block; margin-bottom: 12px; color: #d1d5db; }
.st-pagination {
    display: flex;
    justify-content: center;
    gap: 6px;
    margin-top: 16px;
}
.st-page-btn {
    padding: 5px 12px;
    border: 1px solid #e5e7eb;
    border-radius: 6px;
    font-size: 12px;
    background: #fff;
    color: #374151;
    cursor: pointer;
    transition: all 0.15s;
}
.st-page-btn:hover { background: #f3f4f6; }
.st-page-btn.active { background: #3b82f6; color: #fff; border-color: #3b82f6; }
.st-page-btn:disabled { opacity: 0.4; cursor: not-allowed; }
.st-toast {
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
.st-toast.show { transform: translateX(0); }
.st-toast-success { background: #ecfdf5; color: #059669; border: 1px solid #a7f3d0; }
/* ---- 功能控制面板 ---- */
.st-features-section { margin-bottom: 28px; }
.st-features-section > h4 {
    margin: 0 0 14px;
    font-size: 16px;
    color: #1f2937;
    display: flex;
    align-items: center;
    gap: 8px;
}
.st-features-section > h4 i { color: #3b82f6; }
.st-feature-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
    gap: 10px;
}
.st-fc {
    background: #fff;
    border: 1px solid #e5e7eb;
    border-radius: 10px;
    padding: 14px 16px;
    display: flex;
    align-items: center;
    gap: 12px;
    transition: border-color 0.2s, box-shadow 0.2s;
}
.st-fc:hover { border-color: #bfdbfe; box-shadow: 0 2px 6px rgba(59,130,246,0.05); }
.st-fc.tripped { border-color: #fca5a5; background: #fef2f2; }
.st-fc.disabled { opacity: 0.5; }
.st-fc-icon {
    width: 38px; height: 38px;
    border-radius: 8px;
    display: flex; align-items: center; justify-content: center;
    font-size: 16px; flex-shrink: 0;
    background: #eff6ff; color: #3b82f6;
}
.st-fc.tripped .st-fc-icon { background: #fef2f2; color: #ef4444; }
.st-fc.disabled .st-fc-icon { background: #f3f4f6; color: #9ca3af; }
.st-fc-body { flex: 1; min-width: 0; }
.st-fc-top { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.st-fc-name { font-size: 14px; font-weight: 600; color: #1f2937; }
.st-fc-status {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 2px 8px;
    border-radius: 20px;
    font-size: 11px;
    font-weight: 600;
    flex-shrink: 0;
}
.st-fc-status.ok { background: #ecfdf5; color: #059669; border: 1px solid #a7f3d0; }
.st-fc-status.disabled { background: #f3f4f6; color: #9ca3af; border: 1px solid #e5e7eb; }
.st-fc-status.tripped { background: #fef2f2; color: #dc2626; border: 1px solid #fecaca; }
.st-fc-desc { font-size: 12px; color: #9ca3af; margin-top: 2px; }
.st-fc-stats { font-size: 11px; color: #6b7280; margin-top: 4px; display: flex; gap: 12px; }
.st-fc-bottom { display: flex; align-items: center; gap: 6px; margin-top: 6px; }
.st-fc-switch { position: relative; width: 36px; height: 20px; flex-shrink: 0; }
.st-fc-switch input { display: none; }
.st-fc-switch .st-fc-slider {
    position: absolute; inset: 0;
    background: #d1d5db; border-radius: 20px;
    cursor: pointer; transition: background 0.2s;
}
.st-fc-switch .st-fc-slider::before {
    content: ""; position: absolute;
    width: 16px; height: 16px; left: 2px; bottom: 2px;
    background: #fff; border-radius: 50%;
    transition: transform 0.2s;
    box-shadow: 0 1px 2px rgba(0,0,0,0.1);
}
.st-fc-switch input:checked + .st-fc-slider { background: #3b82f6; }
.st-fc-switch input:checked + .st-fc-slider::before { transform: translateX(16px); }
.st-fc-reset-btn {
    padding: 3px 10px;
    border: 1px solid #fca5a5;
    border-radius: 6px;
    background: #fff;
    color: #ef4444;
    font-size: 11px;
    font-weight: 500;
    cursor: pointer;
    transition: all 0.15s;
}
.st-fc-reset-btn:hover { background: #fef2f2; }

.st-toast-error { background: #fef2f2; color: #dc2626; border: 1px solid #fecaca; }
.st-confirm-overlay {
    display: none;
    position: fixed;
    top: 0; left: 0; right: 0; bottom: 0;
    background: rgba(0,0,0,0.45);
    backdrop-filter: blur(4px);
    z-index: 1000;
    align-items: center;
    justify-content: center;
}
.st-confirm-overlay.active { display: flex; }
.st-confirm-box {
    background: #fff;
    border-radius: 14px;
    box-shadow: 0 20px 40px rgba(0,0,0,0.15);
    max-width: 360px;
    text-align: center;
    animation: stSlideUp 0.25s ease;
}
@keyframes stSlideUp { from { transform: translateY(20px); opacity: 0; } to { transform: translateY(0); opacity: 1; } }
.st-confirm-body { padding: 28px 24px 12px; }
.st-confirm-icon {
    width: 48px; height: 48px;
    background: #fef2f2; color: #ef4444;
    border-radius: 50%;
    display: flex; align-items: center; justify-content: center;
    font-size: 22px; margin: 0 auto 12px;
}
.st-confirm-body p { margin: 8px 0 0; color: #6b7280; font-size: 14px; }
.st-confirm-foot {
    display: flex; justify-content: center; gap: 10px;
    padding: 14px 24px 24px;
}
.st-auto-refresh {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 12px;
    color: #9ca3af;
}
.st-auto-refresh input { accent-color: #3b82f6; }
</style>
<div class="st-wrap">
    <div class="st-header">
        <h3><i class="fa fa-heartbeat" style="margin-right:8px;font-size:18px;vertical-align:middle;"></i>QQBot 状态监控</h3>
        <div class="st-header-actions">
            <label class="st-auto-refresh"><input type="checkbox" id="st-auto" checked /> 自动刷新 (5s)</label>
            <button class="st-btn st-btn-ghost" id="st-refresh"><i class="fa fa-refresh"></i> 刷新</button>
            <button class="st-btn st-btn-danger" id="st-clear-errors"><i class="fa fa-trash-o"></i> 清空错误</button>
        </div>
    </div>
    <div class="st-health-bar offline" id="st-health-bar">
        <div class="st-health-dot offline" id="st-health-dot"></div>
        <div class="st-health-info">
            <div class="st-health-title offline" id="st-health-title">正在连接...</div>
            <div class="st-health-sub" id="st-health-sub">等待状态数据</div>
        </div>
    </div>
    <div class="st-stats" id="st-stats"></div>
    <!-- 功能控制面板 -->
    <div class="st-features-section">
        <h4><i class="fa fa-sliders"></i> 功能控制 <span style="font-size:12px;color:#9ca3af;font-weight:400;margin-left:4px;">开关 · 熔断 · 统计</span></h4>
        <div class="st-feature-grid" id="st-features"></div>
    </div>
    <div class="st-errors-section">
        <div class="st-errors-header">
            <h4><i class="fa fa-bug" style="color:#ef4444;"></i> 错误记录 <span id="st-err-count-badge" style="background:#f3f4f6;color:#6b7280;font-size:11px;padding:2px 8px;border-radius:10px;font-weight:600;"></span></h4>
            <div class="st-filter-chips" id="st-filters">
                <span class="st-chip active" data-filter="">全部</span>
                <span class="st-chip" data-filter="P0">P0 致命</span>
                <span class="st-chip" data-filter="P1">P1 严重</span>
                <span class="st-chip" data-filter="P2">P2 一般</span>
                <span class="st-chip" data-filter="P3">P3 轻微</span>
            </div>
        </div>
        <div class="st-error-list" id="st-error-list"></div>
        <div class="st-pagination" id="st-pagination"></div>
    </div>
</div>
<div class="st-toast" id="st-toast"></div>
<div class="st-confirm-overlay" id="st-confirm-overlay">
    <div class="st-confirm-box">
        <div class="st-confirm-body">
            <div class="st-confirm-icon"><i class="fa fa-exclamation"></i></div>
            <h4 style="margin:0 0 4px;color:#1f2937;">确认清空所有错误记录？</h4>
            <p>此操作不可恢复</p>
        </div>
        <div class="st-confirm-foot">
            <button class="st-btn st-btn-ghost" id="st-confirm-cancel">取消</button>
            <button class="st-btn st-btn-danger" id="st-confirm-ok"><i class="fa fa-trash-o"></i> 确认清空</button>
        </div>
    </div>
</div>
<script>
(function(){
    var API = '/qqbot_api/bot_status';
    var CLEAR_API = '/qqbot_api/bot_status/clear';
    var statusData = null;
    var currentFilter = '';
    var currentPage = 1;
    var perPage = 15;
    var autoTimer = null;
    var toastTimer = null;

    function showToast(msg, type) {
        var el = document.getElementById('st-toast');
        el.innerText = msg;
        el.className = 'st-toast st-toast-' + (type || 'success') + ' show';
        clearTimeout(toastTimer);
        toastTimer = setTimeout(function(){ el.className = 'st-toast'; }, 2500);
    }

    function fmtTime(ts) {
        if (!ts) return '-';
        var d = new Date(ts * 1000);
        var pad = function(n){ return n < 10 ? '0' + n : n; };
        return d.getFullYear() + '-' + pad(d.getMonth()+1) + '-' + pad(d.getDate()) + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds());
    }

    function fmtTimeAgo(ts) {
        if (!ts) return '';
        var sec = Math.floor(Date.now() / 1000 - ts);
        if (sec < 0) sec = 0;
        if (sec < 60) return sec + '秒前';
        if (sec < 3600) return Math.floor(sec / 60) + '分钟前';
        if (sec < 86400) return Math.floor(sec / 3600) + '小时前';
        return Math.floor(sec / 86400) + '天前';
    }

    function escHtml(s) {
        var d = document.createElement('div');
        d.appendChild(document.createTextNode(s));
        return d.innerHTML;
    }

    function renderHealth(d) {
        var bar = document.getElementById('st-health-bar');
        var dot = document.getElementById('st-health-dot');
        var title = document.getElementById('st-health-title');
        var sub = document.getElementById('st-health-sub');
        var isOnline = d.connected;
        bar.className = 'st-health-bar ' + (isOnline ? 'online' : 'offline');
        dot.className = 'st-health-dot ' + (isOnline ? 'online' : 'offline');
        title.className = 'st-health-title ' + (isOnline ? 'online' : 'offline');
        if (isOnline) {
            title.innerText = '● 运行正常';
            sub.innerText = '已运行 ' + d.uptime + ' · 上次连接 ' + fmtTime(d.last_connected_at);
        } else {
            title.innerText = '● 连接断开';
            sub.innerText = '已运行 ' + d.uptime + (d.last_disconnected_at ? ' · 断开于 ' + fmtTime(d.last_disconnected_at) : '');
        }
    }

    function renderStats(d) {
        var items = [
            { icon: 'clock-o', cls: 'blue', label: '运行时长', value: d.uptime },
            { icon: 'plug', cls: 'green', label: '重连次数', value: d.reconnect_count },
            { icon: 'exclamation-triangle', cls: 'red', label: '错误总数', value: d.error_count },
            { icon: 'heartbeat', cls: d.connected ? 'green' : 'red', label: '连接状态', value: d.connected ? '在线' : '离线' },
            { icon: 'database', cls: 'purple', label: '缓存错误', value: d.errors.length },
        ];
        var html = '';
        for (var i = 0; i < items.length; i++) {
            var it = items[i];
            html += '<div class="st-stat-card">' +
                '<div class="st-stat-icon ' + it.cls + '"><i class="fa fa-' + it.icon + '"></i></div>' +
                '<div class="st-stat-label">' + it.label + '</div>' +
                '<div class="st-stat-value">' + it.value + '</div></div>';
        }
        document.getElementById('st-stats').innerHTML = html;
    }

    function renderErrors(d) {
        var errors = d.errors || [];
        document.getElementById('st-err-count-badge').innerText = errors.length + ' 条';

        var filtered = errors;
        if (currentFilter) {
            filtered = errors.filter(function(e){ return e.incident_level === currentFilter; });
        }
        var totalPages = Math.ceil(filtered.length / perPage) || 1;
        if (currentPage > totalPages) currentPage = totalPages;
        var start = (currentPage - 1) * perPage;
        var pageItems = filtered.slice(start, start + perPage);

        var list = document.getElementById('st-error-list');
        if (!filtered.length) {
            list.innerHTML = '<div class="st-empty"><i class="fa fa-check-circle" style="color:#10b981;"></i>' + (currentFilter ? '该级别下无错误记录' : '暂无错误记录，一切正常') + '</div>';
            document.getElementById('st-pagination').innerHTML = '';
            return;
        }

        var html = '';
        for (var i = 0; i < pageItems.length; i++) {
            var e = pageItems[i];
            var id = 'st-detail-' + e.id;
            html += '<div class="st-error-card level-' + escHtml(e.incident_level) + '">' +
                '<div class="st-error-head" data-toggle="' + id + '">' +
                '<div class="st-error-meta">' +
                '<span class="st-tag st-tag-incident-' + escHtml(e.incident_level) + '">' + escHtml(e.incident_level) + '</span>' +
                '<span class="st-tag st-tag-danger-' + escHtml(e.danger_level) + '">' + escHtml(e.danger_level) + '</span>' +
                '<span class="st-error-context">' + escHtml(e.error_type + ': ' + e.message) + '</span>' +
                '</div>' +
                '<span class="st-error-time">' + fmtTime(e.time) + '</span>' +
                '<span class="st-error-expand" id="st-arrow-' + e.id + '">▸</span>' +
                '</div>' +
                '<div class="st-error-detail" id="' + id + '">' +
                '<div class="st-detail-row"><span class="st-detail-label">报错函数</span><span class="st-detail-value">' + escHtml(e.context) + '</span></div>' +
                '<div class="st-detail-row"><span class="st-detail-label">报错类型</span><span class="st-detail-value">' + escHtml(e.error_type) + '</span></div>' +
                '<div class="st-detail-row"><span class="st-detail-label">报错原因</span><span class="st-detail-value">' + escHtml(e.message) + '</span></div>' +
                '<div class="st-detail-row"><span class="st-detail-label">报错时间</span><span class="st-detail-value">' + fmtTime(e.time) + ' (' + fmtTimeAgo(e.time) + ')</span></div>' +
                '<div class="st-detail-row"><span class="st-detail-label">报错等级</span><span class="st-detail-value"><span class="st-tag st-tag-incident-' + escHtml(e.incident_level) + '">' + escHtml(e.error_level) + '</span></span></div>' +
                '<div class="st-detail-row"><span class="st-detail-label">危险等级</span><span class="st-detail-value"><span class="st-tag st-tag-danger-' + escHtml(e.danger_level) + '">' + escHtml(e.danger_level) + '</span></span></div>' +
                '<div class="st-detail-row"><span class="st-detail-label">事故等级</span><span class="st-detail-value"><span class="st-tag st-tag-incident-' + escHtml(e.incident_level) + '">' + escHtml(e.incident_level) + '</span></span></div>' +
                (e.traceback ? '<div class="st-detail-row" style="flex-direction:column;"><span class="st-detail-label">堆栈信息</span><pre class="st-detail-value mono">' + escHtml(e.traceback) + '</pre></div>' : '') +
                '</div></div>';
        }
        list.innerHTML = html;

        // pagination
        var pEl = document.getElementById('st-pagination');
        if (totalPages <= 1) { pEl.innerHTML = ''; return; }
        var pHtml = '<button class="st-page-btn" data-page="' + (currentPage - 1) + '"' + (currentPage <= 1 ? ' disabled' : '') + '>&laquo;</button>';
        var pStart = Math.max(1, currentPage - 4);
        var pEnd = Math.min(totalPages, pStart + 9);
        if (pEnd - pStart < 9) pStart = Math.max(1, pEnd - 9);
        for (var p = pStart; p <= pEnd; p++) {
            pHtml += '<button class="st-page-btn' + (p === currentPage ? ' active' : '') + '" data-page="' + p + '">' + p + '</button>';
        }
        pHtml += '<button class="st-page-btn" data-page="' + (currentPage + 1) + '"' + (currentPage >= totalPages ? ' disabled' : '') + '>&raquo;</button>';
        pEl.innerHTML = pHtml;
    }

    function renderFeatures() {
        var features = statusData.features || [];
        var grid = document.getElementById('st-features');
        if (!features.length) { grid.innerHTML = '<div style="color:#9ca3af;font-size:13px;">暂无注册功能</div>'; return; }
        var html = '';
        for (var i = 0; i < features.length; i++) {
            var f = features[i];
            var cls = 'st-fc';
            if (f.status === 'tripped') cls += ' tripped';
            else if (f.status === 'disabled') cls += ' disabled';
            var statusLabel = f.status === 'ok' ? '正常' : (f.status === 'tripped' ? '已熔断' : '已关闭');
            html += '<div class="' + cls + '">';
            html += '<div class="st-fc-icon"><i class="fa fa-' + escHtml(f.icon) + '"></i></div>';
            html += '<div class="st-fc-body">';
            html += '<div class="st-fc-top"><span class="st-fc-name">' + escHtml(f.label) + '</span>';
            html += '<span class="st-fc-status ' + f.status + '">' + statusLabel + '</span></div>';
            html += '<div class="st-fc-desc">' + escHtml(f.desc) + '</div>';
            html += '<div class="st-fc-stats"><span>调用 ' + f.total_calls + '</span><span>错误 ' + f.total_errors + '</span>';
            if (f.recent_errors > 0) html += '<span style="color:#ef4444;">近期 ' + f.recent_errors + '/' + f.error_threshold + '</span>';
            html += '</div>';
            html += '<div class="st-fc-bottom">';
            html += '<label class="st-fc-switch"><input type="checkbox" data-feat-toggle="' + escHtml(f.name) + '"' + (f.enabled ? ' checked' : '') + ' /><span class="st-fc-slider"></span></label>';
            html += '<span style="font-size:11px;color:#9ca3af;">' + (f.enabled ? '启用' : '禁用') + '</span>';
            if (f.circuit_open) {
                html += '<button class="st-fc-reset-btn" data-feat-reset="' + escHtml(f.name) + '"><i class="fa fa-undo"></i> 重置熔断</button>';
            }
            html += '</div></div></div>';
        }
        grid.innerHTML = html;
        // bind events
        var toggles = grid.querySelectorAll('[data-feat-toggle]');
        for (var t = 0; t < toggles.length; t++) {
            toggles[t].addEventListener('change', function(){
                var name = this.getAttribute('data-feat-toggle');
                var enabled = this.checked;
                fetch('/qqbot_api/feature/toggle', {
                    method: 'POST',
                    headers: {'Content-Type':'application/json'},
                    body: JSON.stringify({name: name, enabled: enabled})
                }).then(function(r){ return r.json(); }).then(function(d){
                    showToast(d.msg || '已更新', d.ok !== false ? 'success' : 'error');
                    fetchStatus();
                }).catch(function(e){ showToast('操作失败', 'error'); });
            });
        }
        var resets = grid.querySelectorAll('[data-feat-reset]');
        for (var r = 0; r < resets.length; r++) {
            resets[r].addEventListener('click', function(){
                var name = this.getAttribute('data-feat-reset');
                fetch('/qqbot_api/feature/reset', {
                    method: 'POST',
                    headers: {'Content-Type':'application/json'},
                    body: JSON.stringify({name: name})
                }).then(function(r){ return r.json(); }).then(function(d){
                    showToast(d.msg || '已重置', d.ok !== false ? 'success' : 'error');
                    fetchStatus();
                }).catch(function(e){ showToast('操作失败', 'error'); });
            });
        }
    }

    function renderAll() {
        if (!statusData) return;
        renderHealth(statusData);
        renderStats(statusData);
        renderFeatures();
        renderErrors(statusData);
    }

    function fetchStatus() {
        fetch(API).then(function(r){ return r.json(); }).then(function(d) {
            statusData = d;
            renderAll();
        }).catch(function(e){ showToast('加载失败: ' + e, 'error'); });
    }

    function toggleDetail(id) {
        var el = document.getElementById(id);
        var arrow = document.getElementById(id.replace('st-detail-', 'st-arrow-'));
        if (el) {
            var isOpen = el.classList.toggle('open');
            if (arrow) arrow.classList.toggle('open', isOpen);
        }
    }

    function clearErrors() {
        fetch(CLEAR_API, { method: 'POST' }).then(function(r){ return r.json(); }).then(function(d) {
            showToast(d.msg || '已清空', 'success');
            fetchStatus();
        }).catch(function(e){ showToast('清空失败: ' + e, 'error'); });
    }

    // events
    document.addEventListener('click', function(e) {
        var head = e.target.closest ? e.target.closest('.st-error-head') : null;
        if (head) {
            var tid = head.getAttribute('data-toggle');
            if (tid) toggleDetail(tid);
            return;
        }
        var pageBtn = e.target.closest ? e.target.closest('.st-page-btn') : null;
        if (pageBtn) {
            var p = parseInt(pageBtn.getAttribute('data-page'));
            if (p && !pageBtn.disabled) { currentPage = p; renderAll(); }
            return;
        }
    });

    var chips = document.querySelectorAll('.st-chip');
    for (var ci = 0; ci < chips.length; ci++) {
        chips[ci].addEventListener('click', function(){
            for (var j = 0; j < chips.length; j++) chips[j].classList.remove('active');
            this.classList.add('active');
            currentFilter = this.getAttribute('data-filter');
            currentPage = 1;
            renderAll();
        });
    }

    document.getElementById('st-refresh').addEventListener('click', function(){ fetchStatus(); showToast('已刷新', 'success'); });

    var clearBtn = document.getElementById('st-clear-errors');
    var overlay = document.getElementById('st-confirm-overlay');
    clearBtn.addEventListener('click', function(){ overlay.classList.add('active'); });
    document.getElementById('st-confirm-cancel').addEventListener('click', function(){ overlay.classList.remove('active'); });
    document.getElementById('st-confirm-ok').addEventListener('click', function(){ overlay.classList.remove('active'); clearErrors(); });
    overlay.addEventListener('click', function(e){ if (e.target === overlay) overlay.classList.remove('active'); });

    var autoCb = document.getElementById('st-auto');
    function startAuto() { stopAuto(); autoTimer = setInterval(fetchStatus, 5000); }
    function stopAuto() { if (autoTimer) { clearInterval(autoTimer); autoTimer = null; } }
    autoCb.addEventListener('change', function(){ if (this.checked) startAuto(); else stopAuto(); });

    fetchStatus();
    startAuto();
})();
</script>
'''
