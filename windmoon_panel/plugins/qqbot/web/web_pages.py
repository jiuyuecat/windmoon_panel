import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# 薄聚合层：各后台页面已拆分到 pages/ 子包，这里 re-export 以保持
# main.py 的 `from web_pages import (...)` 接口不变。
from pages.forbidden_words import _get_forbidden_words_html
from pages.bottles import _get_bottles_html
from pages.quotes import _get_quotes_html
from pages.status import _get_status_html
from pages.penalty import _get_penalty_html


def _get_management_html():
    """QQBot 管理主页 —— 把 5 个子页面折叠进一个页面。"""
    return '''
<style>
.qb-mgmt-wrap {
    background: #fff; border-radius: 12px; box-shadow: 0 2px 12px rgba(0,0,0,0.08);
    padding: 28px; max-width: 1080px; margin: 20px auto;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
}
.qb-mgmt-header { display: flex; align-items: center; gap: 12px; margin-bottom: 24px; }
.qb-mgmt-header h3 { margin: 0; font-size: 20px; color: #1f2937; }
.qb-section { border: 1px solid #e5e7eb; border-radius: 10px; margin-bottom: 12px; overflow: hidden; }
.qb-section-header {
    display: flex; align-items: center; justify-content: space-between;
    padding: 14px 20px; cursor: pointer; user-select: none;
    background: #f9fafb; transition: background 0.15s;
}
.qb-section-header:hover { background: #f3f4f6; }
.qb-section-header .qb-section-left { display: flex; align-items: center; gap: 10px; }
.qb-section-header .qb-section-title { font-size: 14px; font-weight: 600; color: #1f2937; }
.qb-section-header .qb-section-desc { font-size: 12px; color: #9ca3af; }
.qb-section-header .qb-section-icon { font-size: 14px; width: 20px; text-align: center; }
.qb-section-header .qb-chevron { transition: transform 0.2s; color: #9ca3af; font-size: 12px; }
.qb-section.open .qb-section-header { background: #fff; border-bottom: 1px solid #e5e7eb; }
.qb-section.open .qb-chevron { transform: rotate(90deg); }
.qb-section-body { display: none; }
.qb-section.open .qb-section-body { display: block; }
.qb-section-loading { text-align: center; padding: 30px; color: #9ca3af; font-size: 13px; }
.qb-section-loading i { display: block; margin-bottom: 8px; font-size: 20px; color: #6366f1; animation: qbSpin 1s linear infinite; }
@keyframes qbSpin { from { transform: rotate(0deg); } to { transform: rotate(360deg); } }
.gc-row {
    display: flex; align-items: center; gap: 10px;
    padding: 8px 12px; border-radius: 6px; cursor: pointer;
}
.gc-row:hover { background: #f9fafb; }
</style>
<div class="qb-mgmt-wrap">
    <div class="qb-mgmt-header">
        <h3><i class="fa fa-robot" style="font-size:18px;color:#6366f1;"></i> QQBot 管理</h3>
    </div>

    <!-- 群聊控制 -->
    <div style="background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:20px 24px;margin-bottom:20px;">
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:12px;flex-wrap:wrap;gap:8px;">
            <div>
                <div style="font-size:15px;font-weight:600;color:#1f2937;"><i class="fa fa-users" style="margin-right:6px;"></i>启用的群</div>
                <div style="font-size:12px;color:#9ca3af;margin-top:2px;">未勾选任何群 = QQBot 在所有群都不响应</div>
            </div>
            <div style="display:flex;gap:6px;">
                <button class="qb-btn" style="background:#f3f4f6;color:#4b5563;border:1px solid #e5e7eb;padding:6px 14px;font-size:12px;border-radius:6px;" id="qb-gc-refresh"><i class="fa fa-refresh"></i></button>
                <button class="qb-btn qb-btn-primary" style="padding:6px 14px;font-size:12px;border-radius:6px;" id="qb-gc-save"><i class="fa fa-check"></i> 保存</button>
            </div>
        </div>
        <div id="qb-gc-notice" style="display:none;"></div>
        <div id="qb-gc-list" style="max-height:200px;overflow:auto;border:1px solid #e5e7eb;border-radius:8px;padding:8px;">
            <div style="text-align:center;padding:16px;color:#9ca3af;font-size:13px;">加载中...</div>
        </div>
        <div style="display:flex;gap:8px;margin-top:10px;">
            <input id="qb-gc-manual" type="text" inputmode="numeric" placeholder="手动添加群号"
                   style="flex:1;padding:6px 10px;border:1px solid #d1d5db;border-radius:6px;font-size:13px;outline:none;" />
            <button class="qb-btn" style="background:#f3f4f6;color:#4b5563;border:1px solid #e5e7eb;padding:6px 14px;font-size:12px;border-radius:6px;" id="qb-gc-add"><i class="fa fa-plus"></i> 添加</button>
        </div>
    </div>

    <div class="qb-section" data-qb-feature="forbidden_words">
        <div class="qb-section-header">
            <div class="qb-section-left">
                <i class="fa fa-ban qb-section-icon" style="color:#ef4444;"></i>
                <div><div class="qb-section-title">违禁词管理</div><div class="qb-section-desc">关键词列表与智能检测配置</div></div>
            </div>
            <i class="fa fa-chevron-right qb-chevron"></i>
        </div>
        <div class="qb-section-body"></div>
    </div>

    <div class="qb-section" data-qb-feature="bottles">
        <div class="qb-section-header">
            <div class="qb-section-left">
                <i class="fa fa-ship qb-section-icon" style="color:#3b82f6;"></i>
                <div><div class="qb-section-title">漂流瓶管理</div><div class="qb-section-desc">查看与删除池中的漂流瓶</div></div>
            </div>
            <i class="fa fa-chevron-right qb-chevron"></i>
        </div>
        <div class="qb-section-body"></div>
    </div>

    <div class="qb-section" data-qb-feature="quotes">
        <div class="qb-section-header">
            <div class="qb-section-left">
                <i class="fa fa-quote-left qb-section-icon" style="color:#8b5cf6;"></i>
                <div><div class="qb-section-title">群语录管理</div><div class="qb-section-desc">查看与删除群语录记录</div></div>
            </div>
            <i class="fa fa-chevron-right qb-chevron"></i>
        </div>
        <div class="qb-section-body"></div>
    </div>

    <div class="qb-section" data-qb-feature="penalty">
        <div class="qb-section-header">
            <div class="qb-section-left">
                <i class="fa fa-gavel qb-section-icon" style="color:#f59e0b;"></i>
                <div><div class="qb-section-title">处罚记录</div><div class="qb-section-desc">查看违禁词处罚历史</div></div>
            </div>
            <i class="fa fa-chevron-right qb-chevron"></i>
        </div>
        <div class="qb-section-body"></div>
    </div>

    <div class="qb-section" data-qb-feature="status">
        <div class="qb-section-header">
            <div class="qb-section-left">
                <i class="fa fa-heartbeat qb-section-icon" style="color:#10b981;"></i>
                <div><div class="qb-section-title">QQBot 状态</div><div class="qb-section-desc">功能开关与熔断状态</div></div>
            </div>
            <i class="fa fa-chevron-right qb-chevron"></i>
        </div>
        <div class="qb-section-body"></div>
    </div>
</div>

<script>
(function(){
    var loaded = {};
    var GC_API = '/api/group_control/qqbot';
    var gcRows = [];

    function gcRender() {
        var list = document.getElementById('qb-gc-list');
        if (!list) return;
        if (!gcRows.length) {
            list.innerHTML = '<div style="text-align:center;padding:16px;color:#9ca3af;font-size:13px;">没有可选的群。请用下面的输入框手动添加群号。</div>';
            return;
        }
        var h = '';
        for (var i = 0; i < gcRows.length; i++) {
            var r = gcRows[i];
            var name = r.name ? '（' + (r.name || '') + '）' : '';
            var tail = '';
            if (r.source === 'configured') tail = ' <span style="font-size:11px;color:#d97706;margin-left:4px;">已配置但不在群列表</span>';
            else if (r.source === 'cached') tail = ' <span style="font-size:11px;color:#9ca3af;margin-left:4px;">来自缓存</span>';
            h += '<label class="gc-row">';
            h += '<input type="checkbox" class="gc-cb" data-gid="' + r.id + '"' + (r.picked ? ' checked' : '') + ' style="width:16px;height:16px;" />';
            h += '<span style="font-size:13px;">' + r.id + name + tail + '</span></label>';
        }
        list.innerHTML = h;
    }
    function gcLoad() {
        var notice = document.getElementById('qb-gc-notice');
        if (notice) notice.style.display = 'none';
        fetch(GC_API).then(function(r){ return r.json(); }).then(function(d) {
            if (!d.success) { alert(d.message || '加载失败'); return; }
            gcRows = d.groups || [];
            gcRender();
            if (d.notice && notice) { notice.style.display = 'block'; notice.textContent = d.notice; notice.style.background = '#fef3c7'; notice.style.color = '#92400e'; notice.style.borderRadius = '6px'; notice.style.padding = '8px 12px'; notice.style.fontSize = '12px'; }
        }).catch(function(e) { alert('加载失败: ' + e); });
    }
    function gcSave() {
        var cbs = document.querySelectorAll('.gc-cb');
        var groups = [];
        for (var i = 0; i < cbs.length; i++) { if (cbs[i].checked) groups.push(parseInt(cbs[i].dataset.gid)); }
        var tip = groups.length ? '确认让 QQBot 在这 ' + groups.length + ' 个群生效？' : '确认保存为空？QQBot 将在所有群都不响应。';
        if (!confirm(tip)) return;
        fetch(GC_API, { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({groups: groups}) })
        .then(function(r){ return r.json(); }).then(function(d) {
            if (d.success) { gcLoad(); } else { alert(d.message || '保存失败'); }
        }).catch(function(e) { alert('保存失败: ' + e); });
    }
    gcLoad();
    document.getElementById('qb-gc-refresh').addEventListener('click', function(){ gcLoad(); });
    document.getElementById('qb-gc-save').addEventListener('click', function(){ gcSave(); });
    document.getElementById('qb-gc-add').addEventListener('click', function(){
        var input = document.getElementById('qb-gc-manual');
        var gid = parseInt(input.value);
        if (isNaN(gid) || gid <= 0) { alert('请输入有效的群号'); return; }
        var exists = false;
        for (var i = 0; i < gcRows.length; i++) { if (gcRows[i].id === gid) { exists = true; gcRows[i].picked = true; break; } }
        if (!exists) gcRows.push({id: gid, name: '', source: 'configured', picked: true});
        gcRender();
        input.value = '';
    });

    document.querySelector('.qb-mgmt-wrap').addEventListener('click', function(e){
        var header = e.target.closest('.qb-section-header');
        if (!header) return;
        var section = header.parentElement;
        var feature = section.getAttribute('data-qb-feature');
        var body = section.querySelector('.qb-section-body');

        if (section.classList.contains('open')) {
            section.classList.remove('open');
            body.innerHTML = '';
            delete loaded[feature];
            return;
        }

        section.classList.add('open');
        if (loaded[feature]) return;
        loaded[feature] = true;

        body.innerHTML = '<div class="qb-section-loading"><i class="fa fa-spinner"></i>加载中...</div>';
        fetch('/qqbot/api/page/' + feature)
        .then(function(r){ return r.text(); })
        .then(function(html){
            body.innerHTML = html;
            body.querySelectorAll('script').forEach(function(old){
                var s = document.createElement('script');
                s.textContent = old.textContent;
                old.parentNode.replaceChild(s, old);
            });
        })
        .catch(function(e){
            body.innerHTML = '<div style="padding:20px;color:#ef4444;text-align:center;">加载失败: ' + e + '</div>';
        });
    });
})();
</script>
'''
