# 由 web_pages.py 拆分而来（C2）：后台「lottery」页面 HTML/JS 生成

def get_html():
    return '''
<style>
.gc-row {
    display: flex; align-items: center; gap: 10px;
    padding: 8px 12px; border-radius: 6px; cursor: pointer;
}
.gc-row:hover { background: #f9fafb; }
.lt-wrap {
    background: #fff;
    border-radius: 12px;
    box-shadow: 0 2px 12px rgba(0,0,0,0.08);
    padding: 28px;
    max-width: 1080px;
    margin: 20px auto;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
}
.lt-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 24px;
    flex-wrap: wrap;
    gap: 12px;
}
.lt-header h3 {
    margin: 0;
    font-size: 20px;
    color: #1f2937;
    border-left: 4px solid #f59e0b;
    padding-left: 12px;
}
.lt-btn {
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
.lt-btn-primary {
    background: linear-gradient(135deg, #f59e0b 0%, #d97706 100%);
    color: #fff;
    box-shadow: 0 4px 6px -1px rgba(217,119,6,0.2);
}
.lt-btn-primary:hover { transform: translateY(-1px); box-shadow: 0 6px 12px -2px rgba(217,119,6,0.25); }
.lt-btn-primary:active { transform: translateY(0); }
.lt-btn-ghost {
    background: #f3f4f6;
    color: #4b5563;
    border: 1px solid #e5e7eb;
}
.lt-btn-ghost:hover { background: #e5e7eb; color: #1f2937; }
.lt-btn-success {
    background: linear-gradient(135deg, #10b981 0%, #059669 100%);
    color: #fff;
    box-shadow: 0 4px 6px -1px rgba(5,150,105,0.2);
}
.lt-btn-success:hover { transform: translateY(-1px); }
.lt-btn-danger {
    background: #fef2f2;
    color: #ef4444;
    border: 1px solid #fecaca;
    padding: 4px 12px;
    font-size: 12px;
}
.lt-btn-danger:hover { background: #fee2e2; color: #dc2626; }
.lt-btn-sm { padding: 4px 12px; font-size: 12px; border-radius: 6px; }

/* ---- 号码展示 ---- */
.lt-numbers-panel {
    background: linear-gradient(135deg, #fef3c7 0%, #fde68a 100%);
    border: 1px solid #fcd34d;
    border-radius: 12px;
    padding: 24px;
    margin-bottom: 24px;
    text-align: center;
}
.lt-numbers-title {
    font-size: 13px;
    color: #92400e;
    margin-bottom: 14px;
    font-weight: 600;
}
.lt-numbers-row {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 12px;
    margin-bottom: 14px;
    flex-wrap: wrap;
}
.lt-num-ball {
    width: 48px;
    height: 48px;
    border-radius: 50%;
    background: linear-gradient(135deg, #f59e0b 0%, #d97706 100%);
    color: #fff;
    font-size: 20px;
    font-weight: 700;
    display: flex;
    align-items: center;
    justify-content: center;
    box-shadow: 0 4px 8px rgba(217,119,6,0.3);
    font-variant-numeric: tabular-nums;
}
.lt-num-ball.editing {
    background: #fff;
    border: 2px dashed #f59e0b;
    color: #92400e;
    font-size: 16px;
    cursor: pointer;
}
.lt-num-ball.empty {
    background: #fff;
    border: 2px dashed #d1d5db;
    color: #9ca3af;
    font-size: 16px;
}
.lt-num-input {
    width: 42px;
    height: 42px;
    border-radius: 50%;
    border: 2px solid #f59e0b;
    text-align: center;
    font-size: 18px;
    font-weight: 700;
    color: #92400e;
    background: #fff;
    outline: none;
    font-variant-numeric: tabular-nums;
}
.lt-num-input:focus { box-shadow: 0 0 0 3px rgba(245,158,11,0.2); }
.lt-num-actions {
    display: flex;
    gap: 8px;
    justify-content: center;
}
.lt-num-hint {
    font-size: 12px;
    color: #b45309;
    margin-top: 8px;
}
.lt-forced-badge {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 3px 10px;
    border-radius: 20px;
    font-size: 11px;
    font-weight: 600;
    background: #fef2f2;
    color: #dc2626;
    border: 1px solid #fecaca;
    margin-left: 8px;
}

/* ---- 统计行 ---- */
.lt-stats {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
    gap: 12px;
    margin-bottom: 24px;
}
.lt-stat-card {
    background: #fff;
    border: 1px solid #e5e7eb;
    border-radius: 10px;
    padding: 16px 18px;
    text-align: center;
}
.lt-stat-value {
    font-size: 24px;
    font-weight: 700;
    color: #1f2937;
    font-variant-numeric: tabular-nums;
}
.lt-stat-label {
    font-size: 12px;
    color: #9ca3af;
    margin-top: 4px;
}

/* ---- 区域标题 ---- */
.lt-section-title {
    font-size: 16px;
    font-weight: 700;
    color: #1f2937;
    margin: 24px 0 14px;
    display: flex;
    align-items: center;
    gap: 8px;
}
.lt-section-title i { color: #f59e0b; }

/* ---- 彩票列表 ---- */
.lt-ticket-list { display: flex; flex-direction: column; gap: 8px; }
.lt-ticket-card {
    background: #fff;
    border: 1px solid #e5e7eb;
    border-radius: 10px;
    padding: 12px 16px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    transition: border-color 0.2s;
}
.lt-ticket-card:hover { border-color: #fcd34d; }
.lt-ticket-nums {
    display: flex;
    gap: 6px;
    align-items: center;
}
.lt-ticket-mini-ball {
    width: 32px;
    height: 32px;
    border-radius: 50%;
    background: #fef3c7;
    border: 1px solid #fcd34d;
    color: #92400e;
    font-size: 13px;
    font-weight: 700;
    display: flex;
    align-items: center;
    justify-content: center;
    font-variant-numeric: tabular-nums;
}
.lt-ticket-meta {
    display: flex;
    gap: 8px;
    align-items: center;
}
.lt-tag {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: 11px;
    padding: 2px 8px;
    border-radius: 20px;
    font-weight: 600;
    white-space: nowrap;
}
.lt-tag-uid { background: #eff6ff; color: #2563eb; border: 1px solid #bfdbfe; }
.lt-tag-gid { background: #f0fdf4; color: #16a34a; border: 1px solid #bbf7d0; }
.lt-tag-time { background: #f3f4f6; color: #6b7280; border: 1px solid #e5e7eb; }
.lt-ticket-match { font-size: 12px; color: #9ca3af; white-space: nowrap; }

/* ---- 奖品列表 ---- */
.lt-reward-list { display: flex; flex-direction: column; gap: 8px; }
.lt-reward-card {
    background: #fff;
    border: 1px solid #e5e7eb;
    border-radius: 10px;
    padding: 12px 16px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    transition: border-color 0.2s;
}
.lt-reward-card:hover { border-color: #fcd34d; }
.lt-reward-card.expired { opacity: 0.5; }
.lt-reward-info { display: flex; align-items: center; gap: 10px; flex: 1; min-width: 0; flex-wrap: wrap; }
.lt-reward-icon {
    width: 36px; height: 36px;
    border-radius: 8px;
    display: flex; align-items: center; justify-content: center;
    font-size: 18px; flex-shrink: 0;
}
.lt-reward-icon.first { background: #fef2f2; color: #ef4444; }
.lt-reward-icon.second { background: #eff6ff; color: #3b82f6; }
.lt-reward-icon.third { background: #ecfdf5; color: #10b981; }
.lt-reward-detail { min-width: 0; }
.lt-reward-name { font-size: 14px; font-weight: 600; color: #1f2937; }
.lt-reward-sub { font-size: 12px; color: #9ca3af; }
.lt-status-tag {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 3px 10px;
    border-radius: 20px;
    font-size: 11px;
    font-weight: 600;
    flex-shrink: 0;
}
.lt-status-active { background: #ecfdf5; color: #059669; border: 1px solid #a7f3d0; }
.lt-status-inactive { background: #f3f4f6; color: #9ca3af; border: 1px solid #e5e7eb; }
.lt-status-used { background: #fef3c7; color: #d97706; border: 1px solid #fde68a; }
.lt-status-expired { background: #fef2f2; color: #ef4444; border: 1px solid #fecaca; }
.lt-reward-actions { flex-shrink: 0; }
.lt-empty {
    text-align: center;
    padding: 40px 20px;
    color: #9ca3af;
    font-size: 14px;
}
.lt-empty i { font-size: 28px; display: block; margin-bottom: 10px; color: #d1d5db; }
.lt-toast {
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
.lt-toast.show { transform: translateX(0); }
.lt-toast-success { background: #ecfdf5; color: #059669; border: 1px solid #a7f3d0; }
.lt-toast-error { background: #fef2f2; color: #dc2626; border: 1px solid #fecaca; }
.lt-toggle-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 14px 18px;
    background: linear-gradient(135deg, #fef3c7 0%, #fde68a 100%);
    border: 1px solid #fcd34d;
    border-radius: 10px;
    margin-bottom: 24px;
}
.lt-toggle-row.disabled {
    background: #f9fafb;
    border-color: #e5e7eb;
    opacity: 0.7;
}
.lt-toggle-label { display: flex; flex-direction: column; gap: 2px; }
.lt-toggle-title { font-size: 14px; font-weight: 600; color: #1f2937; }
.lt-toggle-desc { font-size: 12px; color: #6b7280; }
.lt-switch { position: relative; width: 48px; height: 26px; flex-shrink: 0; }
.lt-switch input { display: none; }
.lt-switch .lt-slider {
    position: absolute; inset: 0;
    background: #d1d5db; border-radius: 26px;
    cursor: pointer; transition: background 0.25s;
}
.lt-switch .lt-slider::before {
    content: ""; position: absolute;
    width: 20px; height: 20px; left: 3px; bottom: 3px;
    background: #fff; border-radius: 50%;
    transition: transform 0.25s;
    box-shadow: 0 1px 3px rgba(0,0,0,0.15);
}
.lt-switch input:checked + .lt-slider { background: #f59e0b; }
.lt-switch input:checked + .lt-slider::before { transform: translateX(22px); }
</style>
<div class="lt-wrap">
    <div class="lt-header">
        <h3><i class="fa fa-ticket" style="margin-right:8px;font-size:18px;vertical-align:middle;"></i>彩票管理</h3>
        <div style="display:flex;gap:8px;align-items:center;">
            <button class="lt-btn lt-btn-ghost" id="lt-refresh"><i class="fa fa-refresh"></i> 刷新</button>
            <button class="lt-btn lt-btn-primary" id="lt-draw-now"><i class="fa fa-bolt"></i> 立即开奖</button>
        </div>
    </div>
    <!-- 功能开关 -->
    <div class="lt-toggle-row" id="lt-toggle-row">
        <div class="lt-toggle-label">
            <span class="lt-toggle-title">彩票功能</span>
            <span class="lt-toggle-desc" id="lt-toggle-desc">开启后用户可通过 .买彩票 参与</span>
        </div>
        <label class="lt-switch">
            <input type="checkbox" id="lt-toggle" />
            <span class="lt-slider"></span>
        </label>
    </div>
    <!-- 群聊控制 -->
    <div class="lt-toggle-row" id="lt-gc-row" style="flex-direction:column;align-items:stretch;gap:14px;">
        <div style="display:flex;align-items:center;justify-content:space-between;">
            <div class="lt-toggle-label">
                <span class="lt-toggle-title"><i class="fa fa-users" style="margin-right:6px;"></i>启用的群</span>
                <span class="lt-toggle-desc" id="lt-gc-desc">未勾选任何群 = 本功能在所有群都不生效</span>
            </div>
            <div style="display:flex;gap:6px;">
                <button class="lt-btn lt-btn-ghost lt-btn-sm" id="lt-gc-refresh"><i class="fa fa-refresh"></i></button>
                <button class="lt-btn lt-btn-primary lt-btn-sm" id="lt-gc-save"><i class="fa fa-check"></i> 保存</button>
            </div>
        </div>
        <div id="lt-gc-notice" style="display:none;" class="text-sm rounded-lg px-3 py-2"></div>
        <div id="lt-gc-list" style="max-height:240px;overflow:auto;border:1px solid #e5e7eb;border-radius:8px;padding:8px;">
            <div style="text-align:center;padding:16px;color:#9ca3af;font-size:13px;">加载中...</div>
        </div>
        <div style="display:flex;gap:8px;">
            <input id="lt-gc-manual" type="text" inputmode="numeric" placeholder="手动添加群号"
                   style="flex:1;padding:6px 10px;border:1px solid #d1d5db;border-radius:6px;font-size:13px;outline:none;" />
            <button class="lt-btn lt-btn-ghost lt-btn-sm" id="lt-gc-add"><i class="fa fa-plus"></i> 添加</button>
        </div>
    </div>
    <!-- 开奖间隔 -->
    <div class="lt-toggle-row" id="lt-interval-row">
        <div class="lt-toggle-label">
            <span class="lt-toggle-title">开奖间隔</span>
            <span class="lt-toggle-desc" id="lt-interval-desc">每天开奖</span>
        </div>
        <div style="display:flex;align-items:center;gap:8px;">
            <span style="font-size:13px;color:#6b7280;">每</span>
            <input class="lt-num-input" type="number" id="lt-interval-input" min="1" max="30" value="1" style="width:48px;height:36px;font-size:15px;" />
            <span style="font-size:13px;color:#6b7280;">天</span>
            <button class="lt-btn lt-btn-ghost lt-btn-sm" id="lt-interval-save"><i class="fa fa-check"></i></button>
        </div>
    </div>
    <!-- 号码区 -->
    <div class="lt-numbers-panel" id="lt-numbers-panel"></div>
    <!-- 统计 -->
    <div class="lt-stats" id="lt-stats"></div>
    <!-- 本期彩票 -->
    <div class="lt-section-title"><i class="fa fa-ticket"></i> 本期彩票 <span id="lt-ticket-count" style="font-size:12px;color:#9ca3af;font-weight:400;"></span></div>
    <div class="lt-ticket-list" id="lt-ticket-list"></div>
    <!-- 已发放奖品 -->
    <div class="lt-section-title"><i class="fa fa-gift"></i> 已发放奖品 <span id="lt-reward-count" style="font-size:12px;color:#9ca3af;font-weight:400;"></span></div>
    <div class="lt-reward-list" id="lt-reward-list"></div>
</div>
<div class="lt-toast" id="lt-toast"></div>
<script>
(function(){
    var API = '/qq_lottery/api/admin';
    var SET_NUMS_API = '/qq_lottery/api/admin/set_nums';
    var CLEAR_NUMS_API = '/qq_lottery/api/admin/clear_nums';
    var DRAW_API = '/qq_lottery/api/admin/draw';
    var DEL_REWARD_API = '/qq_lottery/api/admin/delete_reward';
    var TOGGLE_API = '/qq_lottery/api/admin/toggle';
    var INTERVAL_API = '/qq_lottery/api/admin/interval';
    var GC_API = '/api/group_control/lottery';
    var stateData = null;
    var editing = false;
    var editNums = [];
    var toastTimer = null;

    function showToast(msg, type) {
        var el = document.getElementById('lt-toast');
        el.innerText = msg;
        el.className = 'lt-toast lt-toast-' + (type || 'success') + ' show';
        clearTimeout(toastTimer);
        toastTimer = setTimeout(function(){ el.className = 'lt-toast'; }, 2500);
    }
    function fmtTime(ts) {
        if (!ts) return '-';
        var d = new Date(ts * 1000);
        var pad = function(n){ return n < 10 ? '0' + n : n; };
        return d.getFullYear() + '-' + pad(d.getMonth()+1) + '-' + pad(d.getDate()) + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes());
    }
    function escHtml(s) {
        var d = document.createElement('div');
        d.appendChild(document.createTextNode(s));
        return d.innerHTML;
    }

    /* ---- 群聊控制 ---- */
    var gcRows = [];
    function gcRender() {
        var list = document.getElementById('lt-gc-list');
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
        var notice = document.getElementById('lt-gc-notice');
        if (notice) { notice.style.display = 'none'; }
        fetch(GC_API).then(function(r){ return r.json(); }).then(function(d) {
            if (!d.success) { showToast(d.message || '群列表加载失败', 'error'); return; }
            gcRows = d.groups || [];
            gcRender();
            if (d.notice) {
                if (notice) { notice.style.display = 'block'; notice.textContent = d.notice; notice.style.background = '#fef3c7'; notice.style.color = '#92400e'; notice.style.borderRadius = '6px'; }
            }
        }).catch(function(e) { showToast('群列表加载失败: ' + e, 'error'); });
    }
    function gcSave() {
        var cbs = document.querySelectorAll('.gc-cb');
        var groups = [];
        for (var i = 0; i < cbs.length; i++) { if (cbs[i].checked) groups.push(parseInt(cbs[i].dataset.gid)); }
        var tip = groups.length ? '确认让彩票在这 ' + groups.length + ' 个群生效？' : '确认保存为空？彩票将在所有群都不生效。';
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

    /* ---- 号码区 ---- */
    function renderNumbers() {
        var panel = document.getElementById('lt-numbers-panel');
        var cur = stateData.current_round;
        var last = stateData.last_drawn;
        var lc = stateData.config;
        var numCount = lc.num_count || 5;
        var forced = cur && cur.forced_nums && cur.forced_nums.length > 0;

        var html = '';
        // 上期开奖号码
        if (last && last.drawn_nums) {
            html += '<div class="lt-numbers-title">第 ' + last.id + ' 期开奖号码</div>';
            html += '<div class="lt-numbers-row">';
            for (var i = 0; i < last.drawn_nums.length; i++) {
                html += '<div class="lt-num-ball">' + last.drawn_nums[i] + '</div>';
            }
            html += '</div>';
        }
        // 当前期预设号码或编辑区
        if (cur && !cur.drawn) {
            html += '<div class="lt-numbers-title" style="margin-top:18px;">第 ' + cur.id + ' 期 — 预设开奖号码';
            if (forced) html += '<span class="lt-forced-badge"><i class="fa fa-lock"></i> 已锁定</span>';
            html += '</div>';

            if (editing) {
                html += '<div class="lt-numbers-row">';
                for (var i = 0; i < numCount; i++) {
                    html += '<input class="lt-num-input" type="number" min="1" max="' + lc.num_range + '" id="lt-edit-' + i + '" value="' + (editNums[i] || '') + '" placeholder="?" />';
                }
                html += '</div>';
                html += '<div class="lt-num-actions">';
                html += '<button class="lt-btn lt-btn-success lt-btn-sm" id="lt-save-nums"><i class="fa fa-check"></i> 保存</button>';
                html += '<button class="lt-btn lt-btn-ghost lt-btn-sm" id="lt-cancel-nums"><i class="fa fa-times"></i> 取消</button>';
                if (forced) html += '<button class="lt-btn lt-btn-danger lt-btn-sm" id="lt-clear-nums"><i class="fa fa-unlock"></i> 恢复随机</button>';
                html += '</div>';
                html += '<div class="lt-num-hint">输入 1~' + lc.num_range + ' 的不重复数字</div>';
            } else {
                html += '<div class="lt-numbers-row">';
                if (forced) {
                    for (var i = 0; i < cur.forced_nums.length; i++) {
                        html += '<div class="lt-num-ball">' + cur.forced_nums[i] + '</div>';
                    }
                } else {
                    for (var i = 0; i < numCount; i++) {
                        html += '<div class="lt-num-ball empty">?</div>';
                    }
                }
                html += '</div>';
                html += '<div class="lt-num-actions">';
                html += '<button class="lt-btn lt-btn-ghost lt-btn-sm" id="lt-edit-nums"><i class="fa fa-pencil"></i> ' + (forced ? '修改' : '预设号码') + '</button>';
                if (forced) html += '<button class="lt-btn lt-btn-danger lt-btn-sm" id="lt-clear-nums"><i class="fa fa-unlock"></i> 恢复随机</button>';
                html += '</div>';
                html += '<div class="lt-num-hint">' + (forced ? '管理员已预设开奖号码，开奖时将使用此号码' : '未预设，开奖时随机生成') + '</div>';
            }
        }
        panel.innerHTML = html;
        bindNumberEvents();
    }

    function bindNumberEvents() {
        var editBtn = document.getElementById('lt-edit-nums');
        if (editBtn) editBtn.addEventListener('click', function(){
            editing = true;
            editNums = (stateData.current_round && stateData.current_round.forced_nums) ? stateData.current_round.forced_nums.slice() : [];
            renderNumbers();
            var first = document.getElementById('lt-edit-0');
            if (first) first.focus();
        });
        var cancelBtn = document.getElementById('lt-cancel-nums');
        if (cancelBtn) cancelBtn.addEventListener('click', function(){ editing = false; renderNumbers(); });
        var saveBtn = document.getElementById('lt-save-nums');
        if (saveBtn) saveBtn.addEventListener('click', function(){
            var lc = stateData.config;
            var nums = [];
            for (var i = 0; i < lc.num_count; i++) {
                var v = parseInt(document.getElementById('lt-edit-' + i).value);
                if (isNaN(v) || v < 1 || v > lc.num_range) { showToast('号码 ' + (i+1) + ' 无效 (1~' + lc.num_range + ')', 'error'); return; }
                nums.push(v);
            }
            var unique = {};
            for (var i = 0; i < nums.length; i++) {
                if (unique[nums[i]]) { showToast('号码不能重复', 'error'); return; }
                unique[nums[i]] = true;
            }
            nums.sort(function(a,b){ return a-b; });
            fetch(SET_NUMS_API, {
                method: 'POST',
                headers: {'Content-Type':'application/json'},
                body: JSON.stringify({nums: nums})
            }).then(function(r){ return r.json(); }).then(function(d){
                showToast(d.msg || '保存成功', d.ok !== false ? 'success' : 'error');
                editing = false;
                loadState();
            }).catch(function(e){ showToast('保存失败: ' + e, 'error'); });
        });
        var clearBtn = document.getElementById('lt-clear-nums');
        if (clearBtn) clearBtn.addEventListener('click', function(){
            fetch(CLEAR_NUMS_API, {method:'POST'}).then(function(r){ return r.json(); }).then(function(d){
                showToast(d.msg || '已恢复', 'success');
                editing = false;
                loadState();
            }).catch(function(e){ showToast('操作失败: ' + e, 'error'); });
        });
    }

    /* ---- 统计 ---- */
    function renderStats() {
        var lc = stateData.config;
        var cur = stateData.current_round;
        var last = stateData.last_drawn;
        var tickets = cur ? (cur.tickets || []).length : 0;
        var totalUsers = stateData.total_users_today || 0;
        var items = [
            {label: '当前期', value: cur ? '#' + cur.id : '-'},
            {label: '本期彩票', value: tickets + ' 张'},
            {label: '今日活跃', value: totalUsers + ' 人'},
            {label: '购票门槛', value: lc.msg_threshold + ' 条'},
        ];
        var html = '';
        for (var i = 0; i < items.length; i++) {
            html += '<div class="lt-stat-card"><div class="lt-stat-value">' + items[i].value + '</div><div class="lt-stat-label">' + items[i].label + '</div></div>';
        }
        document.getElementById('lt-stats').innerHTML = html;
    }

    /* ---- 彩票列表 ---- */
    function renderTickets() {
        var cur = stateData.current_round;
        var tickets = cur ? (cur.tickets || []) : [];
        document.getElementById('lt-ticket-count').innerText = tickets.length + ' 张';
        var list = document.getElementById('lt-ticket-list');
        if (!tickets.length) {
            list.innerHTML = '<div class="lt-empty"><i class="fa fa-ticket"></i>本期暂无人购票</div>';
            return;
        }
        var html = '';
        for (var i = 0; i < tickets.length; i++) {
            var t = tickets[i];
            html += '<div class="lt-ticket-card">';
            html += '<div class="lt-ticket-nums">';
            for (var j = 0; j < t.nums.length; j++) {
                html += '<div class="lt-ticket-mini-ball">' + t.nums[j] + '</div>';
            }
            html += '</div>';
            html += '<div class="lt-ticket-meta">';
            html += '<span class="lt-tag lt-tag-uid"><i class="fa fa-user"></i> ' + t.uid + '</span>';
            html += '<span class="lt-tag lt-tag-gid"><i class="fa fa-users"></i> ' + t.gid + '</span>';
            html += '<span class="lt-tag lt-tag-time">' + fmtTime(t.bought_at) + '</span>';
            if (t.prize) {
                var pMap = {grand:'🏆特等',first:'🥇一等',second:'🥈二等',third:'🥉三等',none:'未中奖'};
                html += '<span class="lt-ticket-match">' + (pMap[t.prize]||t.prize) + ' (' + t.matches + '/' + stateData.config.num_count + ')</span>';
            }
            html += '</div></div>';
        }
        list.innerHTML = html;
    }

    /* ---- 奖品列表 ---- */
    function renderRewards() {
        var rewards = stateData.rewards || [];
        document.getElementById('lt-reward-count').innerText = rewards.length + ' 个';
        var list = document.getElementById('lt-reward-list');
        if (!rewards.length) {
            list.innerHTML = '<div class="lt-empty"><i class="fa fa-gift"></i>暂无已发放奖品</div>';
            return;
        }
        var typeMap = {
            forbidden_pass: {name:'🥇 一等奖 (免死金牌)', icon:'shield', cls:'first'},
            bottle_vip: {name:'🥈 二等奖 (漂流瓶VIP)', icon:'ship', cls:'second'},
            auto_like: {name:'🥉 三等奖 (自动点赞)', icon:'thumbs-up', cls:'third'},
        };
        var html = '';
        for (var i = 0; i < rewards.length; i++) {
            var r = rewards[i];
            var info = typeMap[r.type] || {name:r.type, icon:'question', cls:'first'};
            var statusCls, statusText;
            if (r.used_up) { statusCls = 'lt-status-used'; statusText = '已使用'; }
            else if (!r.active) { statusCls = 'lt-status-expired'; statusText = '已过期'; }
            else { statusCls = 'lt-status-active'; statusText = '生效中'; }
            // 免死金牌显示激活标签
            var showStatus = (r.type === 'forbidden_pass');
            html += '<div class="lt-reward-card' + (r.active ? '' : ' expired') + '">';
            html += '<div class="lt-reward-info">';
            html += '<div class="lt-reward-icon ' + info.cls + '"><i class="fa fa-' + info.icon + '"></i></div>';
            html += '<div class="lt-reward-detail">';
            html += '<div class="lt-reward-name">' + info.name + '</div>';
            html += '<div class="lt-reward-sub">用户 ' + r.uid + ' · 领取于 ' + fmtTime(r.granted_at);
            if (r.expires_at) html += ' · 过期 ' + fmtTime(r.expires_at);
            html += '</div></div>';
            if (showStatus) {
                html += '<span class="lt-status-tag ' + statusCls + '"><i class="fa fa-' + (r.active ? 'check-circle' : (r.used_up ? 'check' : 'times-circle')) + '"></i> ' + statusText + '</span>';
            }
            html += '</div>';
            html += '<div class="lt-reward-actions"><button class="lt-btn lt-btn-danger lt-btn-sm" data-act="del-reward" data-idx="' + r.idx + '"><i class="fa fa-trash-o"></i> 撤销</button></div>';
            html += '</div>';
        }
        list.innerHTML = html;
    }

    function renderToggle() {
        var lc = stateData.config || {};
        var on = lc.enabled !== false;
        document.getElementById('lt-toggle').checked = on;
        var row = document.getElementById('lt-toggle-row');
        row.className = 'lt-toggle-row' + (on ? '' : ' disabled');
        document.getElementById('lt-toggle-desc').innerText = on
            ? '功能已开启，用户可通过 .买彩票 参与'
            : '功能已关闭，用户无法购买彩票';
        // 间隔
        var interval = lc.draw_interval_days || 1;
        document.getElementById('lt-interval-input').value = interval;
        document.getElementById('lt-interval-desc').innerText = interval <= 1 ? '每天开奖' : '每 ' + interval + ' 天开奖一次';
    }

    function renderAll() {
        if (!stateData) return;
        renderToggle();
        renderNumbers();
        renderStats();
        renderTickets();
        renderRewards();
    }

    function loadState() {
        fetch(API).then(function(r){ return r.json(); }).then(function(d){
            stateData = d;
            renderAll();
        }).catch(function(e){ showToast('加载失败: ' + e, 'error'); });
    }

    /* ---- 事件 ---- */
    document.getElementById('lt-refresh').addEventListener('click', function(){ loadState(); showToast('已刷新', 'success'); });

    document.getElementById('lt-toggle').addEventListener('change', function(){
        var enabled = this.checked;
        fetch(TOGGLE_API, {
            method: 'POST',
            headers: {'Content-Type':'application/json'},
            body: JSON.stringify({enabled: enabled})
        }).then(function(r){ return r.json(); }).then(function(d){
            showToast(d.msg || (enabled ? '已开启' : '已关闭'), d.ok !== false ? 'success' : 'error');
            if (stateData && stateData.config) stateData.config.enabled = enabled;
            renderToggle();
        }).catch(function(e){ showToast('操作失败: ' + e, 'error'); });
    });

    document.getElementById('lt-interval-save').addEventListener('click', function(){
        var val = parseInt(document.getElementById('lt-interval-input').value);
        if (isNaN(val) || val < 1 || val > 30) { showToast('间隔天数需在 1~30 之间', 'error'); return; }
        fetch(INTERVAL_API, {
            method: 'POST',
            headers: {'Content-Type':'application/json'},
            body: JSON.stringify({days: val})
        }).then(function(r){ return r.json(); }).then(function(d){
            showToast(d.msg || '已保存', d.ok !== false ? 'success' : 'error');
            if (stateData && stateData.config) stateData.config.draw_interval_days = val;
            renderToggle();
        }).catch(function(e){ showToast('保存失败: ' + e, 'error'); });
    });

    document.getElementById('lt-draw-now').addEventListener('click', function(){
        if (!confirm('确认立即开奖？')) return;
        fetch(DRAW_API, {method:'POST'}).then(function(r){ return r.json(); }).then(function(d){
            showToast(d.msg || (d.ok ? '开奖成功' : '开奖失败'), d.ok ? 'success' : 'error');
            loadState();
        }).catch(function(e){ showToast('开奖失败: ' + e, 'error'); });
    });

    document.addEventListener('click', function(e) {
        var btn = e.target.closest ? e.target.closest('[data-act]') : null;
        if (!btn) return;
        var act = btn.getAttribute('data-act');
        if (act === 'del-reward') {
            var idx = parseInt(btn.getAttribute('data-idx'));
            if (!confirm('确认撤销此奖品？')) return;
            fetch(DEL_REWARD_API, {
                method: 'POST',
                headers: {'Content-Type':'application/json'},
                body: JSON.stringify({idx: idx})
            }).then(function(r){ return r.json(); }).then(function(d){
                showToast(d.msg || '已撤销', d.ok !== false ? 'success' : 'error');
                loadState();
            }).catch(function(e){ showToast('撤销失败: ' + e, 'error'); });
        }
    });

    loadState();
    gcLoad();

    document.getElementById('lt-gc-refresh').addEventListener('click', function(){ gcLoad(); showToast('已刷新群列表', 'success'); });
    document.getElementById('lt-gc-save').addEventListener('click', function(){ gcSave(); });
    document.getElementById('lt-gc-add').addEventListener('click', function(){
        var input = document.getElementById('lt-gc-manual');
        var gid = parseInt(input.value);
        if (isNaN(gid) || gid <= 0) { showToast('请输入有效的群号', 'error'); return; }
        var exists = false;
        for (var i = 0; i < gcRows.length; i++) { if (gcRows[i].id === gid) { exists = true; gcRows[i].picked = true; break; } }
        if (!exists) gcRows.push({id: gid, name: '', source: 'configured', picked: true});
        gcRender();
        input.value = '';
    });
})();
</script>
'''
