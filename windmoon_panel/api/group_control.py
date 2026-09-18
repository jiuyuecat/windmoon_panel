"""
群聊控制组件
============

系统层提供的通用组件：每个功能插件**一行注册**，就得到一个「选择哪些群启用本功能」
的小页面（自动注册 AJAX 页面 + 侧边栏 + 两个接口）。

插件侧用法：

    # init() 里（会额外建一个独立的「彩票群聊控制」侧边栏页面）
    api.register_group_control("lottery", "彩票", "选择哪些群启用彩票功能", "fa-ticket")

    # 自己的管理页里已经嵌了群勾选 UI 的，加 page=False —— 只登记 feature，
    # 不建独立页面，免得侧边栏重复；页面那块照常调 /api/group_control/<feature>
    api.register_group_control("lottery", "彩票", "选择哪些群启用彩票功能", "fa-ticket",
                               page=False)

    # 判断某群是否启用
    if core_api.group_control.is_enabled("lottery", gid):
        ...

存储：写回**插件自己的** config.json（组件靠 `current_plugin_dir()` 找到它）：

    {
      "main": { ... },
      "group_control": {
        "groups": [619473451],
        "updated_at": "2026-09-14 21:00:00"
      }
    }

**白名单语义：空列表 = 全都不生效。** 新装的功能插件默认不动任何群 —— 白名单的
意义就是「没勾就不跑」。想让某个功能在所有群生效，就显式把所有群都勾上。

为什么不做成「空列表 = 全部生效」：那样新群加入后会被静默纳入，机器人可能在你
没预期的地方开口。显式白名单出错时是「少干活」，黑名单出错时是「多干活」，
前者的代价小得多。

群列表通过 QQ 连接拉取；拉到的群名缓存到面板级的 `data/qq_group_cache.json`，
所以 QQ 离线时页面照样能显示「619473451（风月小镇）」而不是一串数字。
"""

import html
import json
import logging
import os
import threading
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from core.jsonstore import load_json as _read_json, write_json as _atomic_write_json
from core.plugin_context import current_plugin, current_plugin_dir

# 面板根目录（本文件在 api/ 下）
_PANEL_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DEFAULT_CACHE_PATH = os.path.join(_PANEL_ROOT, "data", "qq_group_cache.json")

PAGE_NAME_PREFIX = "gc_"
ROUTE_PATH = "/api/group_control/<feature>"
CONFIG_SECTION = "group_control"


class GroupControlManager:
    """
    群聊控制组件的管理端。由 `CoreAPI` 持有，插件通过
    `api.register_group_control(...)` 注册、`core_api.group_control.*` 读取。
    """

    def __init__(self, core_api, log: Optional[logging.Logger] = None,
                 cache_path: Optional[str] = None):
        self.core = core_api
        self.log = log
        self.cache_path = cache_path or _DEFAULT_CACHE_PATH
        self._features: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.RLock()
        self._routes_registered = False

    # =================================================================
    # 插件侧：注册
    # =================================================================

    def register(self, feature: str, title: str,
                 description: str = "", icon: str = "fa-users",
                 page: bool = True) -> bool:
        """
        注册一个群聊控制页面。只能在插件的 `init()` 里调用 —— 它需要知道是哪个
        插件、该写进哪份 config.json。

        `page=False` 时**只登记 feature**（读写接口、`groups_of()` /
        `is_enabled()` 照常可用），不建独立的 AJAX 页面和侧边栏项。自己的管理页里
        嵌一块群勾选 UI、调 `/api/group_control/<feature>` 的插件用这个 ——
        否则侧边栏会多出一个和插件自己的页面重复的入口。
        """
        plugin_name = current_plugin()
        plugin_dir = current_plugin_dir()
        if not plugin_name or not plugin_dir:
            raise RuntimeError(
                "register_group_control 只能在插件的 init() 里调用："
                "它需要知道是哪个插件、写进哪份 config.json"
            )
        if not feature or not str(feature).strip():
            raise ValueError("register_group_control 的 feature 不能为空")

        config_path = os.path.join(plugin_dir, "config.json")
        if not os.path.isfile(config_path):
            raise RuntimeError(f"找不到插件配置文件: {config_path}")

        with self._lock:
            if feature in self._features:
                # 热重载时同名的重复注册是正常路径，覆盖即可
                self._log("info", f"群聊控制 {feature!r} 重复注册（插件重载），已覆盖")
            # 键必须齐 —— _handle_get/_handle_post 直接取。历史上 qqbot 是手写
            # `_features["qqbot"] = {...}` 绕过本方法的，漏了 description，
            # 结果一个「描述没填」把 GET 打成 500（`KeyError: 'description'`）。
            # 收口在这里，让绕过注册的写法也拿到一份完整的元信息。
            self._features[feature] = {
                "feature": feature,
                "title": title,
                "description": description,
                "icon": icon,
                "plugin": plugin_name,
                "config_path": config_path,
                "page": page,
            }

        # 接口是共享的，只注册一次。放在建页面**之前** —— 接口才是真正干活的，
        # 页面建失败（比如侧边栏注册出错）不该把接口一起带下水。
        self._ensure_routes()

        if not page:
            self._log("info", f"群聊控制已注册（不建独立页面）: {title}（feature={feature}）")
            return True

        page_name = PAGE_NAME_PREFIX + feature
        try:
            self.core.main_api.register_AJAX_webpage(self.build_page(feature), page_name)
            self.core.main_api.register_sidebar(f"{title}群聊控制", icon, page_name)
        except Exception as e:
            self._log("error", f"群聊控制 {feature!r} 注册页面失败: {e}")
            return False

        self._log("info", f"群聊控制页面已注册: {title}（feature={feature}）")
        return True

    def unregister_plugin(self, plugin_name: str) -> int:
        """插件卸载时清掉它的注册记录（页面/侧边栏由框架统一清理）。"""
        with self._lock:
            gone = [f for f, meta in self._features.items()
                    if meta["plugin"] == plugin_name]
            for f in gone:
                self._features.pop(f, None)
        return len(gone)

    # =================================================================
    # 插件侧：读取
    # =================================================================

    def groups_of(self, feature: str) -> List[int]:
        """该功能启用白名单。空列表 = 全都不生效。"""
        meta = self._features.get(feature)
        if not meta:
            return []
        data = _read_json(meta["config_path"], {}) or {}
        section = data.get(CONFIG_SECTION) or {}
        raw = section.get(feature)
        if raw is None:
            # 兼容「一个插件只有一组群」的写法：section 直接放 groups
            if feature == self._default_feature_of(meta):
                raw = section.get("groups")
            if raw is None:
                return []
        return _coerce_gid_list(raw)

    def is_enabled(self, feature: str, gid) -> bool:
        """某群是否启用了该功能。空列表（默认）返回 False。"""
        if gid is None:
            return False
        try:
            gid = int(gid)
        except (TypeError, ValueError):
            return False
        return gid in set(self.groups_of(feature))

    def enabled_groups(self, feature: str, gids=None) -> List[int]:
        """从 gids 里筛出启用了该功能的群。gids 省略时用白名单本身。"""
        allowed = set(self.groups_of(feature))
        if gids is None:
            return sorted(allowed)
        return [g for g in gids if _safe_int(g) in allowed]

    # =================================================================
    # 群名缓存
    # =================================================================

    def cached_group_names(self) -> Dict[str, str]:
        data = _read_json(self.cache_path, {}) or {}
        groups = data.get("groups")
        return groups if isinstance(groups, dict) else {}

    def update_cache(self, groups: List[Dict[str, Any]]) -> int:
        """把刚拉到的群列表合并进缓存（只增量更新，不删旧的）。"""
        if not groups:
            return 0
        data = _read_json(self.cache_path, {}) or {}
        names = data.get("groups")
        if not isinstance(names, dict):
            names = {}
        changed = 0
        for g in groups:
            gid = g.get("group_id")
            name = g.get("group_name") or g.get("group_id")
            if gid is None:
                continue
            key = str(gid)
            value = str(name)
            if names.get(key) != value:
                names[key] = value
                changed += 1
        if not changed:
            return 0
        data["groups"] = names
        data["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            _atomic_write_json(self.cache_path, data)
        except OSError as e:
            self._log("warning", f"群名缓存写入失败（不影响使用）: {e}")
            return 0
        return changed

    # =================================================================
    # 内部
    # =================================================================

    def _default_feature_of(self, meta) -> str:
        # 「一个插件只有一组群」的兼容路径：该插件注册的唯一 feature
        same = [f for f, m in self._features.items() if m["plugin"] == meta["plugin"]]
        return same[0] if same else meta["feature"]

    def _ensure_routes(self) -> None:
        """
        注册共享路由。只注册一次，且**不经** register_webpage —— 那条路会给路由
        打上「第一个调用它的插件」的归属，那个插件一卸载路由就被换成 503 占位，
        其他插件的群聊控制页会跟着一起挂。这里是系统级别的路由，不属于任何插件。
        """
        if self._routes_registered:
            return
        app = getattr(self.core, "main_app", None)
        if app is None:
            raise RuntimeError("群聊控制组件拿不到 Flask 应用实例")

        guard: Optional[Callable] = getattr(self.core, "admin_guard", None)
        if guard is None:
            self._log("warning",
                      "群聊控制接口未加管理员校验（CoreAPI.admin_guard 未设置）")

        def make_view(handler: Callable) -> Callable:
            def view(feature):
                return handler(feature)
            view.__name__ = f"gc_{handler.__name__}"
            # 注意是 guard(view) 的结果本身作为视图，而不是把它 return 出去 ——
            # guard 返回的是包装后的**函数**，直接返回给 Flask 会被当成
            # 「视图返回了一个函数」而报 TypeError。
            return guard(view) if guard else view

        app.add_url_rule(ROUTE_PATH, "gc_get", make_view(self._handle_get), methods=["GET"])
        app.add_url_rule(ROUTE_PATH, "gc_post", make_view(self._handle_post), methods=["POST"])
        self._routes_registered = True
        self._log("info", f"群聊控制接口已注册: {ROUTE_PATH}")

    def fetch_groups(self, extra_ids=()):
        """
        拉群列表，返回 `(rows, connected, notice)`。

        `rows` 每项是 `{id, name, source}`，`source` 有三种：

        - `live`        实时从 QQ 拉到的
        - `configured`  传进来的 `extra_ids` 里有、但实时列表里没有的
                        （群没了、QQ 离线、或者只是没拉全）
        - `cached`      群名缓存里认识的，兜底用

        顺带把拉到的群名写进缓存。**群聊控制页面和入群欢迎页面都用它** ——
        这段「拉取 + 缓存 + 合并三路来源」的逻辑不该各写一遍。
        """
        extra = []
        for g in (extra_ids or ()):
            gid = _safe_int(g)
            if gid is not None and gid not in extra:
                extra.append(gid)

        cached = self.cached_group_names()
        connected = False
        live: List[Dict[str, Any]] = []
        notice = ""

        try:
            if self.core.qq.is_connected():
                connected = True
                live = self.core.qq_sync.get_group_list() or []
                if live:
                    self.update_cache(live)
                    cached = self.cached_group_names()
        except Exception as e:
            notice = f"拉取群列表失败：{type(e).__name__}: {e}"
            self._log("warning", f"拉取群列表失败: {e}")

        rows: List[Dict[str, Any]] = []
        seen = set()
        for g in live:
            gid = _safe_int(g.get("group_id"))
            if gid is None or gid in seen:
                continue
            seen.add(gid)
            rows.append({"id": gid, "name": str(g.get("group_name") or ""),
                         "source": "live"})
        for gid in extra:
            if gid in seen:
                continue
            seen.add(gid)
            rows.append({"id": gid, "name": cached.get(str(gid), ""),
                         "source": "configured"})
        for gid_str, name in sorted(cached.items(), key=lambda kv: _safe_int(kv[0]) or 0):
            gid = _safe_int(gid_str)
            if gid is None or gid in seen:
                continue
            seen.add(gid)
            rows.append({"id": gid, "name": name, "source": "cached"})

        if not connected and not live:
            notice = notice or ("QQ 未连接，无法拉取实时群列表。"
                                "下面是已配置的群号和缓存里认识的群，可以手动输入群号。")

        return rows, connected, notice

    def _handle_get(self, feature: str):
        """返回该功能的白名单 + 可选群列表（离线时用缓存的名字）。"""
        import flask

        meta = self._features.get(feature)
        if not meta:
            return flask.jsonify({
                'success': False,
                'message': f'未注册的群聊控制功能: {feature}'
            }), 404

        selected = self.groups_of(feature)
        selected_set = set(selected)

        # 拉群列表 + 缓存群名 + 合并三路来源 —— 这段和入群欢迎页面共用，
        # 见 fetch_groups()
        rows, connected, notice = self.fetch_groups(selected)
        for row in rows:
            row['picked'] = row['id'] in selected_set

        return flask.jsonify({
            'success': True,
            'feature': feature,
            'title': meta['title'],
            # 手写 _features[...] 绕过 register() 的插件（qqbot 就是这么干的）没有
            # 这两个键，取之前先兜底 —— 否则一个「描述没填」把整个接口打成 500
            'description': meta.get('description', ''),
            'plugin': meta.get('plugin', ''),
            'groups': rows,
            'selected': selected,
            'connected': connected,
            'notice': notice,
            'empty_means': '未勾选任何群 = 本功能当前在所有群都不生效',
        })

    def _handle_post(self, feature: str):
        import flask

        meta = self._features.get(feature)
        if not meta:
            return flask.jsonify({
                'success': False,
                'message': f'未注册的群聊控制功能: {feature}'
            }), 404

        payload = flask.request.get_json(silent=True)
        if not isinstance(payload, dict) or 'groups' not in payload:
            return flask.jsonify({
                'success': False,
                'message': '请求体必须是 {"groups": [群号, ...]}'
            }), 400

        raw = payload.get('groups')
        if not isinstance(raw, (list, tuple)):
            return flask.jsonify({
                'success': False,
                'message': 'groups 必须是数组'
            }), 400

        # 逐个校验，而不是拿「规范化后长度变没变」当判据 —— 后者会把重复的群号
        # 误判成非法输入（去重也会让长度变短）。
        bad = [x for x in raw if _safe_int(x) is None]
        if bad:
            return flask.jsonify({
                'success': False,
                'message': f'这些不是合法的群号: {bad[:5]}'
            }), 400
        groups = sorted({_safe_int(x) for x in raw})

        config_path = meta.get('config_path')
        if not config_path:
            # 手写 _features[...] 的插件可能没填 config_path，写回去时才发现就太晚了
            return flask.jsonify({
                'success': False,
                'message': f'功能 {feature} 没登记 config_path，无法保存'
            }), 500
        try:
            data = _read_json(config_path, None)
            if not isinstance(data, dict):
                return flask.jsonify({
                    'success': False,
                    'message': f'插件配置文件读不出来或不是 JSON 对象: {config_path}'
                }), 500
            section = data.get(CONFIG_SECTION)
            if not isinstance(section, dict):
                section = {}
            section['groups'] = groups
            section['updated_at'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            data[CONFIG_SECTION] = section
            _atomic_write_json(config_path, data)
        except PermissionError:
            return flask.jsonify({
                'success': False,
                'message': '没有写权限，请检查该文件的属主/权限: '
                           'sudo chown -R <面板用户>:<面板用户组> plugins/'
            }), 500
        except OSError as e:
            return flask.jsonify({'success': False, 'message': f'写入失败: {e}'}), 500

        self._log("info",
                  f"群聊控制 {meta.get('plugin', '?')}/{feature} 已更新，"
                  f"启用群: {groups if groups else '（空，全不生效）'}")
        msg = (f'已保存，{len(groups)} 个群启用本功能'
               if groups else '已保存。未勾选任何群 —— 本功能当前在所有群都不生效')
        return flask.jsonify({'success': True, 'message': msg, 'groups': groups})

    # =================================================================
    # 页面
    # =================================================================

    def build_page(self, feature: str) -> str:
        meta = self._features.get(feature, {})
        title = html.escape(str(meta.get('title', feature)))
        description = html.escape(str(meta.get('description', '')))
        feature_js = json.dumps(feature)

        return f"""
<div class="space-y-6">
    <div>
        <h2 class="text-2xl font-bold text-dark">{title} · 群聊控制</h2>
        <p class="text-gray-500 mt-1">{description or '选择哪些群启用本功能'}</p>
    </div>

    <div class="bg-white rounded-xl shadow-sm p-6 border border-gray-100">
        <div class="flex items-center justify-between mb-4 flex-wrap gap-2">
            <h3 class="text-lg font-semibold text-dark">启用的群</h3>
            <div class="flex items-center space-x-2">
                <button id="gc-refresh" class="px-3 py-1.5 text-sm rounded-lg bg-gray-100 text-gray-700 hover:bg-gray-200 transition-all-300">
                    <i class="fa fa-refresh mr-1"></i>重新拉取群列表
                </button>
                <button id="gc-save" class="px-4 py-1.5 text-sm rounded-lg bg-primary text-white hover:bg-primary/90 transition-all-300">
                    保存
                </button>
            </div>
        </div>

        <div id="gc-notice" class="hidden text-sm rounded-lg px-3 py-2 mb-4"></div>

        <div id="gc-list" class="space-y-1 max-h-[55vh] overflow-auto border border-gray-100 rounded-lg p-2">
            <div class="text-center py-6 text-gray-400 text-sm">加载中...</div>
        </div>

        <div class="mt-4 pt-4 border-t border-gray-100">
            <label class="block text-sm font-medium text-gray-700 mb-2">手动添加群号</label>
            <div class="flex space-x-2">
                <input id="gc-manual" type="text" inputmode="numeric" placeholder="例如 619473451"
                       class="flex-1 px-3 py-2 border border-gray-300 rounded-lg shadow-sm text-sm focus:outline-none focus:ring-2 focus:ring-primary/50 focus:border-primary">
                <button id="gc-add" class="px-4 py-2 text-sm rounded-lg bg-gray-100 text-gray-700 hover:bg-gray-200 transition-all-300">添加</button>
            </div>
            <p class="text-xs text-gray-500 mt-2">
                群列表拉不到时（QQ 未连接）用得上。填了就在下面勾选它。
            </p>
        </div>

        <p class="text-xs text-gray-500 mt-4">
            <i class="fa fa-info-circle mr-1"></i>
            未勾选任何群 = <strong>本功能在所有群都不生效</strong>。保存后需要重载该插件才生效。
        </p>
    </div>
</div>

<script>
// 本页是 AJAX 注入的（base.html 先 innerHTML 再重建 <script>），会被执行多次。
// 包 IIFE 是必须的：顶层 const/let 在同一全局词法环境里只能声明一次，二次注入
// 直接 SyntaxError，整段脚本连末尾的加载都不跑。
(function() {{
const FEATURE = {feature_js};
const API = '/api/group_control/' + encodeURIComponent(FEATURE);
let currentRows = [];

function esc(s) {{
    const d = document.createElement('div');
    d.textContent = s == null ? '' : String(s);
    return d.innerHTML;
}}

function setNotice(text, kind) {{
    const el = document.getElementById('gc-notice');
    if (!el) return;
    if (!text) {{ el.classList.add('hidden'); return; }}
    el.className = 'text-sm rounded-lg px-3 py-2 mb-4 ' + (kind === 'warn'
        ? 'bg-amber-50 text-amber-700 border border-amber-200'
        : 'bg-blue-50 text-blue-700 border border-blue-200');
    el.textContent = text;
}}

function render() {{
    const list = document.getElementById('gc-list');
    if (!list) return;
    if (!currentRows.length) {{
        list.innerHTML = '<div class="text-center py-6 text-gray-400 text-sm">没有可选的群。请用下面的输入框手动添加群号。</div>';
        return;
    }}
    // 用 DOM 拼而不是 innerHTML —— 群名是外部数据（QQ 返回的），必须转义
    list.innerHTML = '';
    currentRows.forEach(row => {{
        const label = document.createElement('label');
        label.className = 'flex items-center space-x-3 px-3 py-2 rounded-lg hover:bg-gray-50 cursor-pointer';

        const cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.className = 'gc-check w-4 h-4 rounded border-gray-300 text-primary focus:ring-primary/50';
        cb.dataset.gid = row.id;
        cb.checked = !!row.picked;

        const span = document.createElement('span');
        span.className = 'text-sm text-dark';
        const name = row.name ? '（' + esc(row.name) + '）' : '';
        let tail = '';
        if (row.source === 'configured') {{
            tail = ' <span class="text-xs text-amber-600 ml-1">已配置，但不在群列表里</span>';
        }} else if (row.source === 'cached') {{
            tail = ' <span class="text-xs text-gray-400 ml-1">来自缓存</span>';
        }}
        span.innerHTML = esc(row.id) + name + tail;

        label.appendChild(cb);
        label.appendChild(span);
        list.appendChild(label);
    }});
}}

function load() {{
    setNotice('', '');
    fetch(API).then(r => r.json()).then(res => {{
        if (!res.success) {{ setNotice(res.message || '加载失败', 'warn'); return; }}
        currentRows = res.groups || [];
        // 已勾选但本轮没出现在候选里的（理论上不会），补进来免得保存时被静默丢掉
        (res.selected || []).forEach(gid => {{
            if (!currentRows.some(r => r.id === gid)) {{
                currentRows.push({{id: gid, name: '', picked: true, source: 'configured'}});
            }}
        }});
        render();
        if (res.notice) setNotice(res.notice, 'warn');
    }}).catch(e => setNotice('加载失败: ' + e.message, 'warn'));
}}

function collect() {{
    return Array.from(document.querySelectorAll('.gc-check'))
        .filter(cb => cb.checked)
        .map(cb => parseInt(cb.dataset.gid, 10))
        .filter(n => !isNaN(n));
}}

function save() {{
    const btn = document.getElementById('gc-save');
    const groups = collect();
    const tip = groups.length ? `确认让本功能在这 ${{groups.length}} 个群生效？`
                              : '确认保存为空？这样本功能在所有群都不生效。';
    if (!confirm(tip)) return;
    btn.disabled = true;
    btn.innerHTML = '<i class="fa fa-spinner fa-spin mr-1"></i> 保存中...';
    fetch(API, {{
        method: 'POST',
        headers: {{'Content-Type': 'application/json'}},
        body: JSON.stringify({{groups: groups}})
    }}).then(r => r.json()).then(res => {{
        alert(res.message || (res.success ? '已保存' : '保存失败'));
        if (res.success) load();
    }}).catch(() => alert('保存失败')).finally(() => {{
        btn.disabled = false;
        btn.textContent = '保存';
    }});
}}

function addManual() {{
    const input = document.getElementById('gc-manual');
    if (!input) return;
    const raw = (input.value || '').trim();
    if (!/^\\d+$/.test(raw)) {{ alert('群号必须是纯数字'); return; }}
    const gid = parseInt(raw, 10);
    const existing = currentRows.find(r => r.id === gid);
    if (existing) {{
        existing.picked = true;
        const cb = document.querySelector(`.gc-check[data-gid="${{gid}}"]`);
        if (cb) cb.checked = true;
    }} else {{
        currentRows.push({{id: gid, name: '', picked: true, source: 'configured'}});
        render();
    }}
    input.value = '';
}}

function bindGroupControl() {{
    const refresh = document.getElementById('gc-refresh');
    if (refresh) refresh.addEventListener('click', load);
    const saveBtn = document.getElementById('gc-save');
    if (saveBtn) saveBtn.addEventListener('click', save);
    const addBtn = document.getElementById('gc-add');
    if (addBtn) addBtn.addEventListener('click', addManual);
    const manual = document.getElementById('gc-manual');
    if (manual) manual.addEventListener('keydown', function(e) {{
        if (e.key === 'Enter') {{ e.preventDefault(); addManual(); }}
    }});
    load();
}}

// 注入时 DOMContentLoaded 早已触发，直接监听它的回调永不执行 —— 按 readyState 决定
if (document.readyState === 'loading') {{
    document.addEventListener('DOMContentLoaded', bindGroupControl);
}} else {{
    bindGroupControl();
}}
}})();
</script>
"""

    def _log(self, level: str, message: str) -> None:
        if not self.log:
            return
        try:
            getattr(self.log, level, self.log.info)(message)
        except Exception:
            pass


def _safe_int(value) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _coerce_gid_list(raw) -> List[int]:
    """把任意输入洗成去重排序的群号列表；非群号的值一律丢弃。"""
    if raw is None:
        return []
    if isinstance(raw, dict):
        # {"groups": [...]} 这种嵌套写法
        raw = raw.get("groups", [])
    if not isinstance(raw, (list, tuple, set)):
        raw = [raw]
    out = []
    for item in raw:
        gid = _safe_int(item)
        if gid is not None and gid not in out:
            out.append(gid)
    return sorted(out)
