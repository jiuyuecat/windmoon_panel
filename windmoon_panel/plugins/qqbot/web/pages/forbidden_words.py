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

/* ---- 高级设置卡片 ---- */
.sf-card {
    background: #fff;
    border-radius: 12px;
    box-shadow: 0 2px 12px rgba(0,0,0,0.08);
    padding: 28px;
    max-width: 720px;
    margin: 20px auto;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
}
.sf-card h3 {
    margin: 0 0 6px 0;
    font-size: 20px;
    color: #1f2937;
    border-left: 4px solid #8b5cf6;
    padding-left: 12px;
}
.sf-card .sf-subtitle {
    font-size: 13px;
    color: #9ca3af;
    margin-bottom: 22px;
    padding-left: 16px;
}
.sf-toggle-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 16px 18px;
    background: linear-gradient(135deg, #f5f3ff 0%, #ede9fe 100%);
    border: 1px solid #ddd6fe;
    border-radius: 10px;
    margin-bottom: 16px;
}
.sf-toggle-row.disabled {
    opacity: 0.5;
    background: #f9fafb;
    border-color: #e5e7eb;
}
.sf-toggle-label {
    display: flex;
    flex-direction: column;
    gap: 2px;
}
.sf-toggle-label .sf-tl-title {
    font-size: 14px;
    font-weight: 600;
    color: #1f2937;
}
.sf-toggle-label .sf-tl-desc {
    font-size: 12px;
    color: #6b7280;
}
.sf-toggle-label .sf-tl-unavail {
    font-size: 12px;
    color: #dc2626;
}
.sf-switch {
    position: relative;
    width: 48px;
    height: 26px;
    flex-shrink: 0;
}
.sf-switch input { display: none; }
.sf-switch .sf-slider {
    position: absolute;
    inset: 0;
    background: #d1d5db;
    border-radius: 26px;
    cursor: pointer;
    transition: background 0.25s;
}
.sf-switch .sf-slider::before {
    content: "";
    position: absolute;
    width: 20px;
    height: 20px;
    left: 3px;
    bottom: 3px;
    background: #fff;
    border-radius: 50%;
    transition: transform 0.25s;
    box-shadow: 0 1px 3px rgba(0,0,0,0.15);
}
.sf-switch input:checked + .sf-slider { background: #8b5cf6; }
.sf-switch input:checked + .sf-slider::before { transform: translateX(22px); }
.sf-switch input:disabled + .sf-slider { opacity: 0.5; cursor: not-allowed; }

.sf-section {
    margin-top: 18px;
    padding-top: 18px;
    border-top: 1px solid #f3f4f6;
}
.sf-section-title {
    font-size: 14px;
    font-weight: 600;
    color: #374151;
    margin-bottom: 14px;
    display: flex;
    align-items: center;
    gap: 8px;
}
.sf-section-title i {
    color: #8b5cf6;
}
.sf-status-badge {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 3px 10px;
    border-radius: 20px;
    font-size: 11px;
    font-weight: 500;
}
.sf-status-active {
    background: #ecfdf5;
    color: #059669;
    border: 1px solid #a7f3d0;
}
.sf-status-inactive {
    background: #f9fafb;
    color: #6b7280;
    border: 1px solid #e5e7eb;
}
.sf-form-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 12px;
}
.sf-form-grid .sf-full { grid-column: 1 / -1; }
.sf-fg {
    display: flex;
    flex-direction: column;
    gap: 5px;
}
.sf-fg label {
    font-size: 12px;
    font-weight: 500;
    color: #4b5563;
}
.sf-fg input, .sf-fg select {
    padding: 9px 12px;
    border: 1px solid #d1d5db;
    border-radius: 8px;
    font-size: 13px;
    color: #374151;
    background: #fff;
    transition: border-color 0.2s, box-shadow 0.2s;
    box-sizing: border-box;
}
.sf-fg input:focus {
    outline: none;
    border-color: #8b5cf6;
    box-shadow: 0 0 0 3px rgba(139,92,246,0.1);
}
.sf-hint {
    font-size: 11px;
    color: #9ca3af;
    margin-top: 2px;
}
.sf-llm-panel {
    margin-top: 14px;
    padding: 16px;
    background: #faf5ff;
    border: 1px solid #ede9fe;
    border-radius: 10px;
    transition: opacity 0.2s;
}
.sf-llm-panel.disabled {
    opacity: 0.45;
    pointer-events: none;
}

.sf-test-area {
    margin-top: 18px;
    padding-top: 18px;
    border-top: 1px solid #f3f4f6;
}
.sf-test-row {
    display: flex;
    gap: 10px;
    margin-bottom: 12px;
}
.sf-test-row input {
    flex: 1;
    padding: 10px 14px;
    border: 1px solid #d1d5db;
    border-radius: 8px;
    font-size: 13px;
    color: #374151;
    background: #fff;
    transition: border-color 0.2s, box-shadow 0.2s;
    box-sizing: border-box;
}
.sf-test-row input:focus {
    outline: none;
    border-color: #8b5cf6;
    box-shadow: 0 0 0 3px rgba(139,92,246,0.1);
}
.sf-btn {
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
.sf-btn-purple {
    background: linear-gradient(135deg, #8b5cf6 0%, #7c3aed 100%);
    color: #fff;
    box-shadow: 0 4px 6px -1px rgba(124,58,237,0.2);
}
.sf-btn-purple:hover {
    transform: translateY(-1px);
    box-shadow: 0 6px 12px -2px rgba(124,58,237,0.25);
}
.sf-btn-purple:active { transform: translateY(0); }
.sf-btn-ghost {
    background: #f3f4f6;
    color: #4b5563;
    border: 1px solid #e5e7eb;
}
.sf-btn-ghost:hover { background: #e5e7eb; color: #1f2937; }
.sf-result-card {
    background: #f9fafb;
    border: 1px solid #e5e7eb;
    border-radius: 10px;
    padding: 16px;
    margin-top: 12px;
    font-size: 13px;
    color: #374151;
    line-height: 1.7;
    white-space: pre-wrap;
    word-break: break-all;
    max-height: 260px;
    overflow-y: auto;
    display: none;
}
.sf-result-card::-webkit-scrollbar { width: 5px; }
.sf-result-card::-webkit-scrollbar-thumb { background: #d1d5db; border-radius: 3px; }
.sf-result-hit {
    background: #fef2f2;
    border-color: #fecaca;
}
.sf-result-safe {
    background: #f0fdf4;
    border-color: #bbf7d0;
}

.sf-feedback-area {
    margin-top: 18px;
    padding-top: 18px;
    border-top: 1px solid #f3f4f6;
}
.sf-fb-row {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 12px;
    margin-bottom: 12px;
}
.sf-fb-textarea {
    width: 100%;
    padding: 10px 12px;
    border: 1px solid #d1d5db;
    border-radius: 8px;
    font-size: 13px;
    color: #374151;
    background: #fff;
    resize: vertical;
    min-height: 60px;
    font-family: inherit;
    transition: border-color 0.2s, box-shadow 0.2s;
    box-sizing: border-box;
}
.sf-fb-textarea:focus {
    outline: none;
    border-color: #8b5cf6;
    box-shadow: 0 0 0 3px rgba(139,92,246,0.1);
}
.sf-fb-type-row {
    display: flex;
    gap: 8px;
    margin-bottom: 12px;
}
.sf-fb-chip {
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
.sf-fb-chip:hover { border-color: #8b5cf6; color: #8b5cf6; }
.sf-fb-chip.active {
    background: #8b5cf6;
    color: #fff;
    border-color: #8b5cf6;
}
.sf-fb-chip.fp { background: #fef2f2; color: #dc2626; border-color: #fecaca; }
.sf-fb-chip.fp.active { background: #ef4444; border-color: #ef4444; color: #fff; }
.sf-fb-chip.fn { background: #eff6ff; color: #2563eb; border-color: #bfdbfe; }
.sf-fb-chip.fn.active { background: #3b82f6; border-color: #3b82f6; color: #fff; }
.sf-fb-submit-row {
    display: flex;
    justify-content: flex-end;
}
.sf-disabled-overlay {
    text-align: center;
    padding: 32px 20px;
    color: #9ca3af;
    font-size: 14px;
    background: rgba(249,250,251,0.7);
    border-radius: 10px;
}
.sf-disabled-overlay i { font-size: 24px; display: block; margin-bottom: 8px; color: #d1d5db; }

/* ---- 模式选择器 ---- */
.sf-mode-selector {
    display: flex;
    gap: 10px;
    margin-bottom: 8px;
}
.sf-mode-btn {
    flex: 1;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 4px;
    padding: 16px 12px;
    border: 2px solid #e5e7eb;
    border-radius: 12px;
    background: #fff;
    cursor: pointer;
    transition: all 0.2s;
    font-family: inherit;
    position: relative;
}
.sf-mode-btn i { font-size: 22px; color: #9ca3af; transition: color 0.2s; }
.sf-mode-btn span { font-size: 13px; font-weight: 600; color: #6b7280; transition: color 0.2s; }
.sf-mode-btn small { font-size: 11px; color: #9ca3af; text-align: center; line-height: 1.3; transition: color 0.2s; }
.sf-mode-btn:hover { border-color: #c4b5fd; background: #faf5ff; }
.sf-mode-btn:hover i { color: #8b5cf6; }
.sf-mode-btn:hover span { color: #7c3aed; }
.sf-mode-btn.active {
    border-color: #8b5cf6;
    background: linear-gradient(135deg, #f5f3ff 0%, #ede9fe 100%);
    box-shadow: 0 0 0 3px rgba(139,92,246,0.12);
}
.sf-mode-btn.active i { color: #7c3aed; }
.sf-mode-btn.active span { color: #5b21b6; }
.sf-mode-btn.active small { color: #7c3aed; }
.sf-mode-btn.unavailable { opacity: 0.4; cursor: not-allowed; }
.sf-mode-btn.unavailable:hover { border-color: #e5e7eb; background: #fff; }
.sf-mode-btn.unavailable:hover i { color: #9ca3af; }
.sf-mode-btn.unavailable:hover span { color: #6b7280; }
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
</div>

<!-- 高级设置卡片 -->
<div class="sf-card" id="sf-card">
    <h3><i class="fa fa-magic" style="margin-right:8px;font-size:18px;vertical-align:middle;"></i>智能检测设置</h3>
    <p class="sf-subtitle">选择检测引擎，两种模式互斥，同时只能启用一个</p>

    <!-- 模式选择器 -->
    <div class="sf-mode-selector" id="sf-mode-selector">
        <button class="sf-mode-btn active" data-mode="none" id="mode-none">
            <i class="fa fa-power-off"></i>
            <span>关闭</span>
        </button>
        <button class="sf-mode-btn" data-mode="sf" id="mode-sf">
            <i class="fa fa-shield"></i>
            <span>sensitive_filter</span>
            <small>多层概率 · 贝叶斯 · LLM</small>
        </button>
        <button class="sf-mode-btn" data-mode="embedding" id="mode-embedding">
            <i class="fa fa-th-large"></i>
            <span>Embedding</span>
            <small>字符向量 · TF-IDF · 余弦相似度</small>
        </button>
    </div>

    <!-- 状态栏 -->
    <div style="display:flex;align-items:center;gap:10px;margin:12px 0 4px;" id="sf-status-bar">
        <span class="sf-status-badge sf-status-inactive" id="sf-status-badge">
            <i class="fa fa-circle" style="font-size:8px;"></i> 未激活
        </span>
        <span style="font-size:12px;color:#9ca3af;" id="sf-status-text"></span>
    </div>

    <!-- ========== sensitive_filter 设置 ========== -->
    <div id="sf-section-sf" style="display:none;">

        <!-- LLM 仲裁配置 -->
        <div class="sf-section">
            <div class="sf-section-title"><i class="fa fa-brain"></i> LLM 仲裁层</div>
            <div class="sf-toggle-row" style="margin-bottom:14px;">
                <div class="sf-toggle-label">
                    <span class="sf-tl-title">启用 LLM 仲裁</span>
                    <span class="sf-tl-desc">灰色地带消息自动调用大模型终审</span>
                </div>
                <label class="sf-switch">
                    <input type="checkbox" id="sf-llm-enabled" />
                    <span class="sf-slider"></span>
                </label>
            </div>
            <div class="sf-llm-panel disabled" id="sf-llm-panel">
                <div class="sf-form-grid">
                    <div class="sf-full sf-fg">
                        <label>API Key</label>
                        <input id="sf-llm-key" type="password" placeholder="sk-... (留空则读取 OPENAI_API_KEY 环境变量)" />
                    </div>
                    <div class="sf-full sf-fg">
                        <label>API Base URL</label>
                        <input id="sf-llm-url" type="text" placeholder="https://api.openai.com/v1" />
                        <span class="sf-hint">支持任何 OpenAI 兼容格式（Moonshot / xAI / vLLM / Ollama 等）</span>
                    </div>
                    <div class="sf-fg">
                        <label>模型名称</label>
                        <input id="sf-llm-model" type="text" placeholder="gpt-3.5-turbo" />
                    </div>
                    <div class="sf-fg">
                        <label>灰色地带区间</label>
                        <div style="display:flex;align-items:center;gap:6px;">
                            <input id="sf-llm-low" type="number" step="0.01" min="0" max="1" style="width:70px;" placeholder="0.30" />
                            <span style="color:#9ca3af;font-size:12px;">~</span>
                            <input id="sf-llm-high" type="number" step="0.01" min="0" max="1" style="width:70px;" placeholder="0.70" />
                        </div>
                        <span class="sf-hint">概率落在此区间的消息将触发 LLM 判定</span>
                    </div>
                </div>
            </div>
        </div>
    </div>

    <!-- ========== Embedding 设置 ========== -->
    <div id="sf-section-embedding" style="display:none;">
        <div class="sf-section">
            <div class="sf-section-title"><i class="fa fa-sliders"></i> Embedding 参数</div>
            <div class="sf-form-grid">
                <div class="sf-full sf-fg">
                    <label>相似度阈值</label>
                    <div style="display:flex;align-items:center;gap:12px;">
                        <input id="emb-threshold" type="range" min="0.50" max="0.95" step="0.01" value="0.70"
                               style="flex:1;accent-color:#10b981;" />
                        <span id="emb-threshold-val" style="font-size:14px;font-weight:600;color:#10b981;min-width:42px;">0.70</span>
                    </div>
                    <span class="sf-hint">bge-base-zh 语义相似度阈值，推荐 0.65~0.85，越低越敏感</span>
                </div>
            </div>
        </div>
    </div>

    <!-- ========== 共用区域：检测测试 + 学习反馈 ========== -->
    <div id="sf-common-area" style="display:none;">
        <!-- 检测测试 -->
        <div class="sf-test-area" id="sf-test-area">
            <div class="sf-section-title"><i class="fa fa-flask"></i> 检测测试</div>
            <div class="sf-test-row">
                <input id="sf-test-input" type="text" placeholder="输入文本测试检测效果..." />
                <button class="sf-btn sf-btn-purple" id="sf-test-btn"><i class="fa fa-play"></i> 测试</button>
            </div>
            <div class="sf-result-card" id="sf-test-result"></div>
        </div>

        <!-- 学习反馈 -->
        <div class="sf-feedback-area" id="sf-feedback-area">
            <div class="sf-section-title"><i class="fa fa-graduation-cap"></i> 学习反馈</div>
            <p style="font-size:12px;color:#9ca3af;margin:0 0 14px 0;">提交误判或漏判样本，模型将自适应调整并持久化学习成果</p>
            <div class="sf-fb-row">
                <div class="sf-fg">
                    <label>原始文本</label>
                    <input id="sf-fb-text" type="text" placeholder="被误判/漏判的消息原文..." />
                </div>
                <div class="sf-fg">
                    <label>涉及违禁词</label>
                    <input id="sf-fb-word" type="text" placeholder="触发的违禁词（可选）" />
                </div>
            </div>
            <div class="sf-fg" style="margin-bottom:12px;">
                <label>判断类型</label>
                <div class="sf-fb-type-row">
                    <span class="sf-fb-chip fp active" data-val="FP" id="sf-fb-fp">误判（FP）— 正常消息被误拦截</span>
                    <span class="sf-fb-chip fn" data-val="FN" id="sf-fb-fn">漏判（FN）— 违禁内容未被识别</span>
                </div>
            </div>
            <div class="sf-fg" style="margin-bottom:12px;">
                <label>补充说明（可选）</label>
                <textarea class="sf-fb-textarea" id="sf-fb-note" placeholder="描述具体原因或上下文，帮助模型更好地学习..."></textarea>
            </div>
            <div class="sf-fb-submit-row">
                <button class="sf-btn sf-btn-purple" id="sf-fb-submit"><i class="fa fa-paper-plane"></i> 提交反馈</button>
            </div>
        </div>
    </div>
</div>

<div class="fw-toast" id="fw-toast"></div>
<script>
(function(){
    var API = '/qqbot_api/forbidden_words';
    var SF_API = '/qqbot_api/sf_settings';
    var SF_TEST_API = '/qqbot_api/sf_test';
    var SF_FB_API = '/qqbot_api/sf_feedback';
    var EMB_FB_API = '/qqbot_api/emb_feedback';
    var words = [];
    var sfConfig = null;
    var activeMode = 'none';
    var toastTimer = null;
    var fbType = 'FP';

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

    /* ---- 模式选择与设置 ---- */
    function loadSfSettings() {
        fetch(SF_API).then(function(r){ return r.json(); }).then(function(d){
            sfConfig = d;
            activeMode = d.active_mode || 'none';
            document.getElementById('sf-llm-enabled').checked = !!d.use_llm;
            document.getElementById('sf-llm-key').value = d.llm_api_key || '';
            document.getElementById('sf-llm-url').value = d.llm_base_url || '';
            document.getElementById('sf-llm-model').value = d.llm_model || 'gpt-3.5-turbo';
            document.getElementById('sf-llm-low').value = d.llm_gray_low != null ? d.llm_gray_low : 0.30;
            document.getElementById('sf-llm-high').value = d.llm_gray_high != null ? d.llm_gray_high : 0.70;
            var embThr = d.embedding_threshold != null ? d.embedding_threshold : 0.75;
            document.getElementById('emb-threshold').value = embThr;
            document.getElementById('emb-threshold-val').innerText = parseFloat(embThr).toFixed(2);
            updateModeUI(d);
        }).catch(function(){});
    }

    function updateModeUI(cfg) {
        var mode = cfg.active_mode || 'none';
        var sfActive = cfg.sf_active === true;
        var embActive = cfg.emb_active === true;
        var avail = cfg.available;

        // mode buttons
        var btns = document.querySelectorAll('.sf-mode-btn');
        for (var i = 0; i < btns.length; i++) {
            btns[i].classList.toggle('active', btns[i].getAttribute('data-mode') === mode);
        }

        // disable sf button if library not available
        var sfBtn = document.getElementById('mode-sf');
        if (!avail) {
            sfBtn.classList.add('unavailable');
            sfBtn.title = 'sensitive_filter 库未安装';
        } else {
            sfBtn.classList.remove('unavailable');
            sfBtn.title = '';
        }

        // status badge
        var badge = document.getElementById('sf-status-badge');
        var statusText = document.getElementById('sf-status-text');
        if (mode === 'sf' && sfActive) {
            badge.className = 'sf-status-badge sf-status-active';
            badge.innerHTML = '<i class="fa fa-circle" style="font-size:8px;"></i> sensitive_filter 运行中';
            statusText.innerText = '多层概率检测引擎已激活';
        } else if (mode === 'embedding' && embActive) {
            badge.className = 'sf-status-badge sf-status-active';
            badge.innerHTML = '<i class="fa fa-circle" style="font-size:8px;"></i> Embedding 运行中';
            statusText.innerText = '字符向量相似度检测已激活';
        } else if (mode === 'none') {
            badge.className = 'sf-status-badge sf-status-inactive';
            badge.innerHTML = '<i class="fa fa-circle" style="font-size:8px;"></i> 未启用';
            statusText.innerText = '';
        } else {
            badge.className = 'sf-status-badge sf-status-inactive';
            badge.innerHTML = '<i class="fa fa-exclamation-circle" style="font-size:8px;"></i> 启动失败';
            statusText.innerText = mode === 'sf' && !avail ? 'sensitive_filter 库未安装' : '';
        }

        // show/hide sections
        document.getElementById('sf-section-sf').style.display = mode === 'sf' ? '' : 'none';
        document.getElementById('sf-section-embedding').style.display = mode === 'embedding' ? '' : 'none';
        document.getElementById('sf-common-area').style.display = (sfActive || embActive) ? '' : 'none';

        // llm panel
        var llmOn = cfg.use_llm;
        document.getElementById('sf-llm-panel').className = 'sf-llm-panel' + (llmOn ? '' : ' disabled');
    }

    function switchMode(mode) {
        if (mode === 'sf' && !sfConfig.available) {
            showToast('sensitive_filter 库未安装', 'error');
            return;
        }
        activeMode = mode;
        var payload = {active_mode: mode};
        if (mode === 'sf') {
            payload.use_llm = document.getElementById('sf-llm-enabled').checked;
            payload.llm_api_key = document.getElementById('sf-llm-key').value.trim();
            payload.llm_base_url = document.getElementById('sf-llm-url').value.trim();
            payload.llm_model = document.getElementById('sf-llm-model').value.trim() || 'gpt-3.5-turbo';
            payload.llm_gray_low = parseFloat(document.getElementById('sf-llm-low').value) || 0.30;
            payload.llm_gray_high = parseFloat(document.getElementById('sf-llm-high').value) || 0.70;
        } else if (mode === 'embedding') {
            payload.embedding_threshold = parseFloat(document.getElementById('emb-threshold').value) || 0.75;
        }
        fetch(SF_API, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(payload)
        }).then(function(r){ return r.json(); }).then(function(d){
            showToast(d.msg || '保存成功', d.success !== false ? 'success' : 'error');
            loadSfSettings();
        }).catch(function(e){ showToast('保存失败: ' + e, 'error'); });
    }

    function saveCurrentMode() {
        if (activeMode === 'none') return;
        var payload = {active_mode: activeMode};
        if (activeMode === 'sf') {
            payload.use_llm = document.getElementById('sf-llm-enabled').checked;
            payload.llm_api_key = document.getElementById('sf-llm-key').value.trim();
            payload.llm_base_url = document.getElementById('sf-llm-url').value.trim();
            payload.llm_model = document.getElementById('sf-llm-model').value.trim() || 'gpt-3.5-turbo';
            payload.llm_gray_low = parseFloat(document.getElementById('sf-llm-low').value) || 0.30;
            payload.llm_gray_high = parseFloat(document.getElementById('sf-llm-high').value) || 0.70;
        } else if (activeMode === 'embedding') {
            payload.embedding_threshold = parseFloat(document.getElementById('emb-threshold').value) || 0.75;
        }
        fetch(SF_API, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(payload)
        }).then(function(r){ return r.json(); }).then(function(d){
            showToast(d.msg || '保存成功', d.success !== false ? 'success' : 'error');
            loadSfSettings();
        }).catch(function(e){ showToast('保存失败: ' + e, 'error'); });
    }

    /* ---- 检测测试 ---- */
    function runTest() {
        var text = document.getElementById('sf-test-input').value.trim();
        if (!text) { showToast('请输入测试文本', 'error'); return; }
        var resultEl = document.getElementById('sf-test-result');
        resultEl.style.display = 'block';
        resultEl.className = 'sf-result-card';
        resultEl.innerText = '检测中...';
        fetch(SF_TEST_API, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({text: text})
        }).then(function(r){ return r.json(); }).then(function(d){
            if (!d.success && d.msg) {
                resultEl.innerText = d.msg;
                return;
            }
            resultEl.className = 'sf-result-card ' + (d.hit ? 'sf-result-hit' : 'sf-result-safe');
            var mode = d.mode || activeMode;
            var label = mode === 'embedding' ? '相似度' : '概率';
            var out = d.hit ? '\\u{1f6a8} 命中违禁词 [' + mode + ']\\n' : '\\u2705 未命中 [' + mode + ']\\n';
            if (d.details && d.details.length) {
                out += '\\n命中详情:\\n';
                for (var i = 0; i < d.details.length; i++) {
                    var det = d.details[i];
                    out += '  \\u2022 ' + det.word + ' (' + label + ': ' + (det.probability * 100).toFixed(1) + '%)\\n';
                }
            }
            if (d.report) {
                out += '\\n--- 详细报告 ---\\n' + d.report;
            }
            resultEl.innerText = out;
        }).catch(function(e){
            resultEl.innerText = '请求失败: ' + e;
        });
    }

    /* ---- 学习反馈 ---- */
    function submitFeedback() {
        var text = document.getElementById('sf-fb-text').value.trim();
        if (!text) { showToast('请输入原始文本', 'error'); return; }
        var word = document.getElementById('sf-fb-word').value.trim();
        var result = fbType === 'FP' ? 'FP' : 'FN';

        var url, payload;
        if (activeMode === 'embedding') {
            url = EMB_FB_API;
            payload = {text: text, word: word, result: result};
        } else {
            url = SF_FB_API;
            payload = {text: text, word: word, methods: [], result: result, actual: fbType === 'FN'};
        }

        fetch(url, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(payload)
        }).then(function(r){ return r.json(); }).then(function(d){
            showToast(d.msg || '反馈已提交', d.success !== false ? 'success' : 'error');
            if (d.success) {
                document.getElementById('sf-fb-text').value = '';
                document.getElementById('sf-fb-word').value = '';
                document.getElementById('sf-fb-note').value = '';
            }
        }).catch(function(e){ showToast('提交失败: ' + e, 'error'); });
    }

    /* ---- 事件绑定 ---- */
    document.addEventListener('click', function(e) {
        var btn = e.target.closest ? e.target.closest('[data-act]') : null;
        if (!btn && e.target && e.target.getAttribute) {
            btn = e.target.getAttribute('data-act') ? e.target : null;
        }
        if (!btn) return;
        var act = btn.getAttribute('data-act');
        var idx = parseInt(btn.getAttribute('data-idx'));
        if (act === 'edit') startEdit(idx);
        else if (act === 'del') delWord(idx);
        else if (act === 'save') {
            var inp = btn.closest('.fw-item').querySelector('.fw-item-edit-input');
            doSave(idx, inp ? inp.value : '');
        }
        else if (act === 'cancel') render();
    });

    var addBtn = document.getElementById('fw-add-btn');
    if (addBtn) addBtn.addEventListener('click', addWord);
    var addInput = document.getElementById('fw-new-input');
    if (addInput) addInput.addEventListener('keydown', function(e) {
        if (e.key === 'Enter') addWord();
    });

    // mode selector buttons
    var modeBtns = document.querySelectorAll('.sf-mode-btn');
    for (var mi = 0; mi < modeBtns.length; mi++) {
        modeBtns[mi].addEventListener('click', function(){
            switchMode(this.getAttribute('data-mode'));
        });
    }

    var sfLlmCb = document.getElementById('sf-llm-enabled');
    if (sfLlmCb) sfLlmCb.addEventListener('change', function(){
        var panel = document.getElementById('sf-llm-panel');
        panel.className = 'sf-llm-panel' + (this.checked ? '' : ' disabled');
        saveCurrentMode();
    });

    var llmInputs = ['sf-llm-key','sf-llm-url','sf-llm-model','sf-llm-low','sf-llm-high'];
    for (var li = 0; li < llmInputs.length; li++) {
        (function(id){
            var el = document.getElementById(id);
            if (el) el.addEventListener('change', function(){ saveCurrentMode(); });
        })(llmInputs[li]);
    }

    var embSlider = document.getElementById('emb-threshold');
    if (embSlider) {
        embSlider.addEventListener('input', function(){
            document.getElementById('emb-threshold-val').innerText = parseFloat(this.value).toFixed(2);
        });
        embSlider.addEventListener('change', function(){
            saveCurrentMode();
        });
    }

    var testBtn = document.getElementById('sf-test-btn');
    if (testBtn) testBtn.addEventListener('click', runTest);
    var testInput = document.getElementById('sf-test-input');
    if (testInput) testInput.addEventListener('keydown', function(e){ if (e.key === 'Enter') runTest(); });

    var fbChips = document.querySelectorAll('.sf-fb-chip');
    for (var ci = 0; ci < fbChips.length; ci++) {
        fbChips[ci].addEventListener('click', function(){
            for (var j = 0; j < fbChips.length; j++) fbChips[j].classList.remove('active');
            this.classList.add('active');
            fbType = this.getAttribute('data-val');
        });
    }

    var fbSubmit = document.getElementById('sf-fb-submit');
    if (fbSubmit) fbSubmit.addEventListener('click', submitFeedback);

    loadWords();
    loadSfSettings();
})();
</script>
'''
