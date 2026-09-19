# 由 web_pages.py 拆分而来（C2）：后台「wordcloud」页面 HTML/JS 生成

def get_html():
    return '''
<style>
.gc-row {
    display: flex; align-items: center; gap: 10px;
    padding: 8px 12px; border-radius: 6px; cursor: pointer;
}
.gc-row:hover { background: #f9fafb; }
.wc-wrap {
    background: #fff;
    border-radius: 12px;
    box-shadow: 0 2px 12px rgba(0,0,0,0.08);
    padding: 28px;
    max-width: 960px;
    margin: 20px auto;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
}
.wc-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 20px;
    flex-wrap: wrap;
    gap: 12px;
}
.wc-header h3 {
    margin: 0;
    font-size: 20px;
    color: #1f2937;
    border-left: 4px solid #10b981;
    padding-left: 12px;
}
.wc-toolbar {
    display: flex;
    gap: 10px;
    align-items: center;
    margin-bottom: 20px;
    flex-wrap: wrap;
}
.wc-select {
    padding: 9px 14px;
    border: 1px solid #d1d5db;
    border-radius: 8px;
    font-size: 13px;
    color: #374151;
    background: #fff;
    cursor: pointer;
    transition: border-color 0.2s, box-shadow 0.2s;
    outline: none;
}
.wc-select:focus {
    border-color: #10b981;
    box-shadow: 0 0 0 3px rgba(16,185,129,0.1);
}
.wc-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    padding: 9px 20px;
    border: none;
    border-radius: 8px;
    font-size: 13px;
    font-weight: 500;
    cursor: pointer;
    transition: all 0.15s;
    white-space: nowrap;
}
.wc-btn-primary {
    background: linear-gradient(135deg, #10b981 0%, #059669 100%);
    color: #fff;
    box-shadow: 0 4px 6px -1px rgba(5,150,105,0.2);
}
.wc-btn-primary:hover {
    transform: translateY(-1px);
    box-shadow: 0 6px 12px -2px rgba(5,150,105,0.25);
}
.wc-btn-primary:active { transform: translateY(0); }
.wc-btn-primary:disabled {
    opacity: 0.5;
    cursor: not-allowed;
    transform: none;
}
.wc-btn-ghost {
    background: #f3f4f6;
    color: #4b5563;
    border: 1px solid #e5e7eb;
}
.wc-btn-ghost:hover { background: #e5e7eb; color: #1f2937; }
.wc-preview {
    background: #f9fafb;
    border: 1px solid #e5e7eb;
    border-radius: 12px;
    min-height: 300px;
    display: flex;
    align-items: center;
    justify-content: center;
    overflow: hidden;
}
.wc-preview img {
    max-width: 100%;
    height: auto;
    display: block;
    border-radius: 8px;
}
.wc-empty {
    text-align: center;
    padding: 60px 20px;
    color: #9ca3af;
    font-size: 14px;
}
.wc-empty i { font-size: 36px; display: block; margin-bottom: 12px; color: #d1d5db; }
.wc-loading {
    text-align: center;
    padding: 60px 20px;
    color: #6b7280;
    font-size: 14px;
}
.wc-loading i { font-size: 28px; display: block; margin-bottom: 12px; color: #10b981; animation: wcSpin 1s linear infinite; }
@keyframes wcSpin { from { transform: rotate(0deg); } to { transform: rotate(360deg); } }
.wc-toast {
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
.wc-toast.show { transform: translateX(0); }
.wc-toast-success { background: #ecfdf5; color: #059669; border: 1px solid #a7f3d0; }
.wc-toast-error { background: #fef2f2; color: #dc2626; border: 1px solid #fecaca; }
</style>
<div class="wc-wrap">
    <div class="wc-header">
        <h3><i class="fa fa-cloud" style="margin-right:8px;font-size:18px;vertical-align:middle;"></i>今日词云</h3>
    </div>
    <div class="wc-toolbar">
        <select class="wc-select" id="wc-gid-select">
            <option value="">选择群组...</option>
        </select>
        <button class="wc-btn wc-btn-primary" id="wc-gen-btn"><i class="fa fa-magic"></i> 生成词云</button>
        <button class="wc-btn wc-btn-ghost" id="wc-refresh"><i class="fa fa-refresh"></i> 刷新</button>
        <button class="wc-btn wc-btn-ghost" id="wc-test-btn"><i class="fa fa-flask"></i> 生成测试词云</button>
        <button class="wc-btn wc-btn-ghost" id="wc-fm-btn"><i class="fa fa-font"></i> 字体信息</button>
    </div>
    <!-- 每日生成时间 -->
    <div style="background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:20px 24px;margin-bottom:20px;">
        <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:12px;">
            <div>
                <div style="font-size:15px;font-weight:600;color:#1f2937;"><i class="fa fa-clock" style="margin-right:6px;"></i>每日生成时间</div>
                <div style="font-size:12px;color:#9ca3af;margin-top:2px;" id="wc-sched-desc">每天定点自动生成并发送到已启用的群</div>
            </div>
            <div style="display:flex;align-items:center;gap:6px;">
                <input type="number" id="wc-sched-hour" min="0" max="23" value="21"
                       style="width:64px;height:36px;padding:0 8px;border:1px solid #d1d5db;border-radius:6px;font-size:15px;text-align:center;outline:none;" />
                <span style="font-size:15px;color:#6b7280;">:</span>
                <input type="number" id="wc-sched-minute" min="0" max="59" value="0"
                       style="width:64px;height:36px;padding:0 8px;border:1px solid #d1d5db;border-radius:6px;font-size:15px;text-align:center;outline:none;" />
                <button class="wc-btn wc-btn-primary" style="padding:6px 14px;font-size:12px;border-radius:6px;" id="wc-sched-save">保存</button>
            </div>
        </div>
    </div>
    <!-- 群聊控制 -->
    <div style="background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:20px 24px;margin-bottom:20px;">
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:12px;flex-wrap:wrap;gap:8px;">
            <div>
                <div style="font-size:15px;font-weight:600;color:#1f2937;"><i class="fa fa-users" style="margin-right:6px;"></i>启用的群</div>
                <div style="font-size:12px;color:#9ca3af;margin-top:2px;">未勾选任何群 = 词云在所有群都不生效</div>
            </div>
            <div style="display:flex;gap:6px;">
                <button class="wc-btn wc-btn-ghost" style="padding:6px 14px;font-size:12px;border-radius:6px;" id="wc-gc-refresh"><i class="fa fa-refresh"></i></button>
                <button class="wc-btn wc-btn-primary" style="padding:6px 14px;font-size:12px;border-radius:6px;" id="wc-gc-save"><i class="fa fa-check"></i> 保存</button>
            </div>
        </div>
        <div id="wc-gc-notice" style="display:none;" class="text-sm rounded-lg px-3 py-2 mb-3"></div>
        <div id="wc-gc-list" style="max-height:200px;overflow:auto;border:1px solid #e5e7eb;border-radius:8px;padding:8px;">
            <div style="text-align:center;padding:16px;color:#9ca3af;font-size:13px;">加载中...</div>
        </div>
        <div style="display:flex;gap:8px;margin-top:10px;">
            <input id="wc-gc-manual" type="text" inputmode="numeric" placeholder="手动添加群号"
                   style="flex:1;padding:6px 10px;border:1px solid #d1d5db;border-radius:6px;font-size:13px;outline:none;" />
            <button class="wc-btn wc-btn-ghost" style="padding:6px 14px;font-size:12px;border-radius:6px;" id="wc-gc-add"><i class="fa fa-plus"></i> 添加</button>
        </div>
    </div>
    <!-- 屏蔽词 -->
    <div style="background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:20px 24px;margin-bottom:20px;">
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:12px;flex-wrap:wrap;gap:8px;">
            <div>
                <div style="font-size:15px;font-weight:600;color:#1f2937;"><i class="fa fa-filter" style="margin-right:6px;"></i>屏蔽词</div>
                <div style="font-size:12px;color:#9ca3af;margin-top:2px;" id="wc-block-desc">按群配置，词里含屏蔽词就整个滤掉</div>
            </div>
            <div style="display:flex;gap:6px;">
                <button class="wc-btn wc-btn-ghost" style="padding:6px 14px;font-size:12px;border-radius:6px;" id="wc-block-reset"><i class="fa fa-undo"></i> 重置</button>
                <button class="wc-btn wc-btn-primary" style="padding:6px 14px;font-size:12px;border-radius:6px;" id="wc-block-save"><i class="fa fa-check"></i> 保存</button>
            </div>
        </div>
        <div id="wc-block-body">
            <div style="text-align:center;padding:16px;color:#9ca3af;font-size:13px;">请先在上方选择一个群</div>
        </div>
        <div style="display:flex;gap:8px;margin-top:10px;">
            <input id="wc-block-input" type="text" placeholder="输入屏蔽词，回车或点添加"
                   style="flex:1;padding:6px 10px;border:1px solid #d1d5db;border-radius:6px;font-size:13px;outline:none;" />
            <button class="wc-btn wc-btn-ghost" style="padding:6px 14px;font-size:12px;border-radius:6px;" id="wc-block-add"><i class="fa fa-plus"></i> 添加</button>
        </div>
        <div id="wc-block-status" style="font-size:12px;color:#9ca3af;margin-top:8px;"></div>
    </div>
    <div class="wc-preview" id="wc-preview">
        <div class="wc-empty"><i class="fa fa-cloud"></i>选择群组后点击生成</div>
    </div>
</div>
<div class="wc-toast" id="wc-toast"></div>
<script>
(function(){
    var API = '/qq_wordcloud/api';
    var GC_API = '/api/group_control/wordcloud';
    var toastTimer = null;

    function showToast(msg, type) {
        var el = document.getElementById('wc-toast');
        el.innerText = msg;
        el.className = 'wc-toast wc-toast-' + (type || 'success') + ' show';
        clearTimeout(toastTimer);
        toastTimer = setTimeout(function(){ el.className = 'wc-toast'; }, 2500);
    }

    function loadGroups() {
        fetch(API + '?action=groups').then(function(r){ return r.json(); }).then(function(d) {
            var sel = document.getElementById('wc-gid-select');
            var current = sel.value;
            sel.innerHTML = '<option value="">选择群组...</option>';
            // 已启用的群，每项 {id, name}；群名拿不到就只显示群号
            var groups = d.groups || [];
            for (var i = 0; i < groups.length; i++) {
                var g = groups[i];
                // 兼容旧的裸群号数组
                var gid = (g && typeof g === 'object') ? g.id : g;
                var gname = (g && typeof g === 'object') ? g.name : '';
                var opt = document.createElement('option');
                opt.value = gid;
                opt.innerText = gname ? (gid + '（' + gname + '）') : gid;
                sel.appendChild(opt);
            }
            if (current) sel.value = current;
        }).catch(function(e){ showToast('加载群组失败: ' + e, 'error'); });
    }

    /* ---- 屏蔽词 ---- */
    // 按群配置，跟随顶部那个「选择群组」下拉框。**点保存才写盘**，所以本地有一份
    // 可能和服务器不一致的副本，dirty 标记就是用来提示这件事的。
    var blockWords = [];      // 当前群的屏蔽词（本地副本）
    var blockDirty = false;   // 相对服务器有未保存的修改
    var blockGid = null;      // 这份数据属于哪个群

    function blockSetStatus(text, kind) {
        var el = document.getElementById('wc-block-status');
        if (!el) return;
        el.innerText = text || '';
        el.style.color = kind === 'warn' ? '#d97706' : '#9ca3af';
    }

    function blockRender() {
        var body = document.getElementById('wc-block-body');
        if (!body) return;
        if (blockGid === null) {
            body.innerHTML = '<div style="text-align:center;padding:16px;color:#9ca3af;font-size:13px;">请先在上方选择一个群</div>';
            return;
        }
        if (!blockWords.length) {
            body.innerHTML = '<div style="text-align:center;padding:16px;color:#9ca3af;font-size:13px;">该群暂无屏蔽词</div>';
            return;
        }
        var h = '<div style="display:flex;flex-wrap:wrap;gap:8px;border:1px solid #e5e7eb;border-radius:8px;padding:8px;max-height:200px;overflow:auto;">';
        for (var i = 0; i < blockWords.length; i++) {
            h += '<span style="display:inline-flex;align-items:center;gap:6px;background:#f3f4f6;'
               + 'border:1px solid #e5e7eb;border-radius:999px;padding:4px 6px 4px 12px;font-size:13px;">'
               + escHtml(blockWords[i])
               + '<button data-act="del-block" data-idx="' + i + '" title="移除" '
               + 'style="border:none;background:transparent;color:#9ca3af;cursor:pointer;font-size:14px;'
               + 'line-height:1;padding:2px 4px;">&times;</button></span>';
        }
        h += '</div>';
        body.innerHTML = h;
    }

    function blockMarkDirty() {
        blockDirty = true;
        blockSetStatus('⚠ 有未保存的修改', 'warn');
    }

    function blockLoad() {
        var sel = document.getElementById('wc-gid-select');
        var gid = sel ? sel.value : '';
        blockGid = gid ? parseInt(gid, 10) : null;
        blockWords = [];
        blockDirty = false;
        if (blockGid === null) {
            blockRender();
            blockSetStatus('按群配置，先在顶部选一个群', null);
            return;
        }
        var name = sel.options[sel.selectedIndex] ? sel.options[sel.selectedIndex].innerText : '';
        document.getElementById('wc-block-desc').innerText =
            '当前群：' + name + ' ｜ 词里含屏蔽词就整个滤掉（不分大小写）';
        blockRender();
        blockSetStatus('加载中...', null);
        fetch(API + '?action=block_words&gid=' + blockGid)
        .then(function(r){ return r.json(); }).then(function(d) {
            if (blockGid === null) return;       // 期间又切群了，这次结果作废
            if (!d.success) { blockSetStatus(d.msg || '加载失败', 'warn'); return; }
            blockWords = d.words || [];
            blockRender();
            blockShowHit(d.hit);
        }).catch(function(e) { blockSetStatus('加载失败: ' + e, 'warn'); });
    }

    function blockShowHit(hit) {
        if (!hit) { blockSetStatus('', null); return; }
        blockSetStatus('今天该群共 ' + hit.total + ' 个词，其中 ' + hit.blocked + ' 个会被滤掉', null);
    }

    function blockAdd() {
        if (blockGid === null) { showToast('请先选择一个群', 'error'); return; }
        var input = document.getElementById('wc-block-input');
        var val = (input.value || '').trim();
        if (!val) { showToast('请输入屏蔽词', 'error'); return; }
        // 去重按大小写不敏感，和 qqbot 违禁词页的口径一致
        for (var i = 0; i < blockWords.length; i++) {
            if (blockWords[i].toUpperCase() === val.toUpperCase()) {
                showToast('该屏蔽词已存在', 'error');
                return;
            }
        }
        blockWords.push(val);
        input.value = '';
        blockRender();
        blockMarkDirty();
    }

    function blockDel(idx) {
        if (idx < 0 || idx >= blockWords.length) return;
        blockWords.splice(idx, 1);
        blockRender();
        blockMarkDirty();
    }

    function blockSave() {
        if (blockGid === null) { showToast('请先选择一个群', 'error'); return; }
        if (!blockDirty) { showToast('没有需要保存的修改', 'error'); return; }
        var btn = document.getElementById('wc-block-save');
        var gid = blockGid;
        btn.disabled = true;
        fetch(API + '?action=block_words&gid=' + gid, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({words: blockWords})
        }).then(function(r){ return r.json(); }).then(function(d) {
            if (!d.success) { showToast(d.msg || '保存失败', 'error'); return; }
            // 服务端会 strip / 去重，以它返回的为准
            if (blockGid === gid) {
                blockWords = d.words || [];
                blockDirty = false;
                blockRender();
                blockShowHit(d.hit);
            }
            showToast(d.msg || '已保存', 'success');
        }).catch(function(e) { showToast('保存失败: ' + e, 'error'); }).finally(function(){
            btn.disabled = false;
        });
    }

    document.getElementById('wc-block-add').addEventListener('click', blockAdd);
    document.getElementById('wc-block-save').addEventListener('click', blockSave);
    document.getElementById('wc-block-reset').addEventListener('click', function(){
        if (blockDirty && !confirm('放弃未保存的修改？')) return;
        blockLoad();
        showToast('已还原为服务器上的配置', 'success');
    });
    document.getElementById('wc-block-input').addEventListener('keydown', function(e){
        if (e.key === 'Enter') blockAdd();
    });
    // 词条的 × 用事件委托（列表是 innerHTML 重建的，逐个绑定会被销毁）
    document.getElementById('wc-block-body').addEventListener('click', function(e){
        var btn = e.target.closest ? e.target.closest('[data-act="del-block"]') : null;
        if (!btn) return;
        blockDel(parseInt(btn.getAttribute('data-idx'), 10));
    });
    // 切群时拦一下未保存的修改
    document.getElementById('wc-gid-select').addEventListener('change', function(){
        if (blockDirty && !confirm('当前群的屏蔽词有未保存的修改，确定切换吗？')) {
            this.value = blockGid === null ? '' : String(blockGid);
            return;
        }
        blockLoad();
    });

    function generate() {
        var gid = document.getElementById('wc-gid-select').value;
        if (!gid) { showToast('请先选择群组', 'error'); return; }

        var btn = document.getElementById('wc-gen-btn');
        var preview = document.getElementById('wc-preview');
        btn.disabled = true;
        preview.innerHTML = '<div class="wc-loading"><i class="fa fa-spinner"></i>正在生成词云...</div>';

        fetch(API + '?action=generate&gid=' + gid)
        .then(function(r){ return r.json(); }).then(function(d) {
            btn.disabled = false;
            if (d.success && d.image) {
                preview.innerHTML = '<img src="data:image/png;base64,' + d.image + '" alt="词云" />';
                showToast('词云已生成，共统计了 ' + (d.msg_count || 0) + ' 条消息', 'success');
            } else {
                preview.innerHTML = '<div class="wc-empty"><i class="fa fa-inbox"></i>' + (d.msg || '暂无数据，无法生成词云') + '</div>';
            }
        }).catch(function(e) {
            btn.disabled = false;
            preview.innerHTML = '<div class="wc-empty"><i class="fa fa-exclamation-triangle"></i>生成失败</div>';
            showToast('生成失败: ' + e, 'error');
        });
    }

    function generateTest() {
        var btn = document.getElementById('wc-test-btn');
        var preview = document.getElementById('wc-preview');
        btn.disabled = true;
        preview.innerHTML = '<div class="wc-loading"><i class="fa fa-spinner"></i>正在生成测试词云...</div>';

        fetch(API + '?action=test')
        .then(function(r){ return r.json(); }).then(function(d) {
            btn.disabled = false;
            if (d.success && d.image) {
                preview.innerHTML = '<img src="data:image/png;base64,' + d.image + '" alt="测试词云" />';
                showToast('测试词云已生成（内置样例数据，不影响真实词频）', 'success');
            } else {
                preview.innerHTML = '<div class="wc-empty"><i class="fa fa-inbox"></i>' + (d.msg || '测试词云生成失败') + '</div>';
            }
        }).catch(function(e) {
            btn.disabled = false;
            preview.innerHTML = '<div class="wc-empty"><i class="fa fa-exclamation-triangle"></i>生成失败</div>';
            showToast('生成失败: ' + e, 'error');
        });
    }

    document.getElementById('wc-gen-btn').addEventListener('click', generate);
    document.getElementById('wc-test-btn').addEventListener('click', generateTest);
    document.getElementById('wc-fm-btn').addEventListener('click', function(){
        var btn = this;
        var preview = document.getElementById('wc-preview');
        btn.disabled = true;
        preview.innerHTML = '<div class="wc-loading"><i class="fa fa-spinner"></i>正在查询字体信息...</div>';

        fetch(API + '?action=font_metrics')
        .then(function(r){ return r.json(); }).then(function(d) {
            btn.disabled = false;
            if (!d.font_path) {
                preview.innerHTML = '<div class="wc-empty"><i class="fa fa-exclamation-triangle"></i>未找到字体文件，检查 assets/ 下</div>';
                return;
            }
            var html = '<div style="padding:16px;font-size:13px;line-height:1.6">';
            html += '<b>字体路径：</b>' + d.font_path + '<br><br>';
            html += '<table style="width:100%;border-collapse:collapse;text-align:center">';
            html += '<tr style="background:#f8fafc;font-weight:600">';
            html += '<th style="border:1px solid #e2e8f0;padding:6px">文本</th>';
            html += '<th style="border:1px solid #e2e8f0;padding:6px">字号</th>';
            html += '<th style="border:1px solid #e2e8f0;padding:6px">bbox [left, top, right, bottom]</th>';
            html += '<th style="border:1px solid #e2e8f0;padding:6px">mask_size [w, h]</th>';
            html += '</tr>';
            (d.tests || []).forEach(function(r){
                html += '<tr>';
                html += '<td style="border:1px solid #e2e8f0;padding:6px">' + r.text + '</td>';
                html += '<td style="border:1px solid #e2e8f0;padding:6px">' + r.size + '</td>';
                html += '<td style="border:1px solid #e2e8f0;padding:6px;font-family:monospace">' + JSON.stringify(r.bbox) + '</td>';
                html += '<td style="border:1px solid #e2e8f0;padding:6px;font-family:monospace">' + JSON.stringify(r.mask_size) + '</td>';
                html += '</tr>';
            });
            html += '</table></div>';
            preview.innerHTML = html;
            showToast('字体信息已加载', 'success');
        }).catch(function(e) {
            btn.disabled = false;
            preview.innerHTML = '<div class="wc-empty"><i class="fa fa-exclamation-triangle"></i>查询失败</div>';
            showToast('查询失败: ' + e, 'error');
        });
    });

    loadGroups();
    blockLoad();   // 首次进页面时下拉框还没选项 → 走「请先选群」分支

    /* ---- 群聊控制 ---- */
    var gcRows = [];

    // 群名是 QQ 返回的外部数据，拼 innerHTML 前必须转义。
    // 这个名字是抄 ban_query / ban_feedback / lottery 那几份页面来的 —— 它们各自
    // 定义了 escHtml，而本文件当时漏了，于是点刷新就 ReferenceError。
    function escHtml(s) {
        var d = document.createElement('div');
        d.textContent = (s == null ? '' : String(s));
        return d.innerHTML;
    }

    function gcRender() {
        var list = document.getElementById('wc-gc-list');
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
        var notice = document.getElementById('wc-gc-notice');
        if (notice) notice.style.display = 'none';
        fetch(GC_API).then(function(r){ return r.json(); }).then(function(d) {
            if (!d.success) { showToast(d.message || '群列表加载失败', 'error'); return; }
            gcRows = d.groups || [];
            gcRender();
            if (d.notice && notice) { notice.style.display = 'block'; notice.textContent = d.notice; notice.style.background = '#fef3c7'; notice.style.color = '#92400e'; notice.style.borderRadius = '6px'; }
        }).catch(function(e) { showToast('群列表加载失败: ' + e, 'error'); });
    }
    function gcSave() {
        var cbs = document.querySelectorAll('.gc-cb');
        var groups = [];
        for (var i = 0; i < cbs.length; i++) { if (cbs[i].checked) groups.push(parseInt(cbs[i].dataset.gid)); }
        var tip = groups.length ? '确认让词云在这 ' + groups.length + ' 个群生效？' : '确认保存为空？词云将在所有群都不生效。';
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
    /* ---- 每日生成时间 ---- */
    function loadSchedule() {
        fetch(API + '?action=schedule').then(function(r){ return r.json(); }).then(function(d) {
            if (!d.success) { showToast(d.msg || '读取生成时间失败', 'error'); return; }
            document.getElementById('wc-sched-hour').value = d.hour;
            document.getElementById('wc-sched-minute').value = d.minute;
            var desc = document.getElementById('wc-sched-desc');
            var pad = function(n){ return (n < 10 ? '0' : '') + n; };
            var txt = d.enabled ? ('每天 ' + pad(d.hour) + ':' + pad(d.minute) + ' 自动生成并发送到已启用的群')
                                : '自动生成已关闭（config 里 enabled=false）';
            if (d.last_run) txt += ' ｜ 上次执行: ' + d.last_run;
            desc.innerText = txt;
        }).catch(function(e){ showToast('读取生成时间失败: ' + e, 'error'); });
    }
    function saveSchedule() {
        var hour = parseInt(document.getElementById('wc-sched-hour').value, 10);
        var minute = parseInt(document.getElementById('wc-sched-minute').value, 10);
        if (isNaN(hour) || hour < 0 || hour > 23) { showToast('小时要在 0-23 之间', 'error'); return; }
        if (isNaN(minute) || minute < 0 || minute > 59) { showToast('分钟要在 0-59 之间', 'error'); return; }
        var btn = document.getElementById('wc-sched-save');
        btn.disabled = true;
        fetch(API + '?action=schedule', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({hour: hour, minute: minute})
        }).then(function(r){ return r.json(); }).then(function(d) {
            showToast(d.msg || (d.success ? '已保存' : '保存失败'), d.success ? 'success' : 'error');
            if (d.success) loadSchedule();
        }).catch(function(e) { showToast('保存失败: ' + e, 'error'); }).finally(function(){
            btn.disabled = false;
        });
    }
    loadSchedule();
    document.getElementById('wc-sched-save').addEventListener('click', saveSchedule);

    gcLoad();
    document.getElementById('wc-gc-refresh').addEventListener('click', function(){ gcLoad(); showToast('已刷新群列表', 'success'); });
    document.getElementById('wc-gc-save').addEventListener('click', function(){ gcSave(); });
    document.getElementById('wc-gc-add').addEventListener('click', function(){
        var input = document.getElementById('wc-gc-manual');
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
