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

#: 进程内唯一的管理器实例（`CoreAPI.__init__` 里建）。
#: 给「群组管理」页那两条按群读写的路由用 —— 它们属于 mc_console 模块，
#: 拿不到 CoreAPI 实例，只能走这个模块级引用。面板没起来时为 None。
_manager: Optional["GroupControlManager"] = None


def manager() -> Optional["GroupControlManager"]:
    """当前生效的群控管理器；面板未初始化时返回 None。"""
    return _manager


class GroupControlManager:
    """
    群聊控制组件的管理端。由 `CoreAPI` 持有，插件通过
    `api.register_group_control(...)` 注册、`core_api.group_control.*` 读取。
    """

    def __init__(self, core_api, log: Optional[logging.Logger] = None,
                 cache_path: Optional[str] = None):
        global _manager
        self.core = core_api
        self.log = log
        self.cache_path = cache_path or _DEFAULT_CACHE_PATH
        self._features: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.RLock()
        self._routes_registered = False
        _manager = self
        # 插件 config.json 的进程内缓存：config_path -> (mtime, 解析后的 dict)。
        # 每条群消息都会经 is_enabled() 查白名单，直读文件的话一次消息风暴
        # 就是几百次磁盘读。mtime 没变直接用缓存，变了（面板写回、手改）重读。
        self._config_cache: Dict[str, Any] = {}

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
            # 键必须齐 —— _handle_get/_handle_post 按这里登记的元信息直接取，
            # 缺一个键就是 500（`KeyError: 'description'`）。所有 feature 都经
            # register() 登记，元信息天然完整，读的时候不用再到处兜底。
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
            self._log("debug", f"群聊控制已注册（不建独立页面）: {title}（feature={feature}）")
            return True

        page_name = PAGE_NAME_PREFIX + feature
        try:
            self.core.main_api.register_AJAX_webpage(self.build_page(feature), page_name)
            self.core.main_api.register_sidebar(f"{title}群聊控制", icon, page_name)
        except Exception as e:
            self._log("error", f"群聊控制 {feature!r} 注册页面失败: {e}")
            return False

        self._log("debug", f"群聊控制页面已注册: {title}（feature={feature}）")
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
        data = self._plugin_config(meta["config_path"])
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
    # 按群视角（「群组管理」页的插件管理弹窗用）
    # =================================================================
    # 白名单本身是按「功能」存的（每个插件 config.json 的 group_control 段），
    # 但管理员实际是按「群」来想的：「这个群里要开哪些功能」。
    # 这两个方法提供按群读写的视图，写的时候仍然是逐 feature 落到各自的插件配置里。

    def features(self) -> List[Dict[str, Any]]:
        """所有已注册的群控功能（供「群组管理」页渲染勾选列表）。

        只返回元信息，不带群白名单 —— 白名单用 `groups_of()` 现取。
        """
        with self._lock:
            metas = list(self._features.values())
        out = []
        for meta in metas:
            out.append({
                "feature": meta["feature"],
                "title": meta["title"],
                "description": meta["description"],
                "icon": meta["icon"],
                "plugin": meta["plugin"],
            })
        out.sort(key=lambda x: (x["plugin"], x["feature"]))
        return out

    def set_group_features(self, gid, features: List[str]):
        """把「某群启用哪些功能」整体写回各插件的配置。

        语义是**覆盖式**：`features` 里没有的功能，就从该功能的白名单里删掉这个群。
        返回 `(ok, message, changed)`，`changed` 是真正发生变化的 feature 列表。

        为什么是覆盖式而不是增量：弹窗里是一组勾选框，用户按「确定」表达的是
        「这个群最终要开这些」，不是「再额外开这些」。增量语义会让取消勾选失效。
        """
        gid_int = _safe_int(gid)
        if gid_int is None:
            return False, "群号不合法", []

        wanted = set()
        unknown = []
        for f in (features or []):
            f = str(f).strip()
            if not f:
                continue
            if f in self._features:
                wanted.add(f)
            else:
                unknown.append(f)
        if unknown:
            return False, "未注册的功能: %s" % ", ".join(unknown[:5]), []

        changed = []
        errors = []
        with self._lock:
            metas = list(self._features.items())

        for feature, meta in metas:
            current = set(self.groups_of(feature))
            should_on = feature in wanted
            if should_on == (gid_int in current):
                continue                      # 状态一致，不写盘
            if should_on:
                current.add(gid_int)
            else:
                current.discard(gid_int)
            ok, msg = self._write_feature_groups(meta, sorted(current))
            if ok:
                changed.append(feature)
            else:
                errors.append("%s: %s" % (feature, msg))

        if errors:
            return False, "；".join(errors[:3]), changed
        if not changed:
            return True, "没有变化", []
        return True, "已更新 %d 个功能" % len(changed), changed

    def _write_feature_groups(self, meta: Dict[str, Any], groups: List[int]):
        """把某功能的群白名单写回它所属插件的 config.json。返回 (ok, message)。"""
        config_path = meta["config_path"]
        try:
            data = _read_json(config_path, None)
            if not isinstance(data, dict):
                return False, "插件配置读不出来: %s" % config_path
            section = data.get(CONFIG_SECTION)
            if not isinstance(section, dict):
                section = {}
            section["groups"] = groups
            section["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            data[CONFIG_SECTION] = section
            _atomic_write_json(config_path, data)
            # 写回后同步进程内缓存，is_enabled() 立刻生效
            self._plugin_config(config_path, fresh_data=data)
            return True, ""
        except PermissionError:
            return False, "没有写权限，请检查 %s 的属主/权限" % config_path
        except OSError as e:
            return False, "写入失败: %s" % e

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

    def _plugin_config(self, config_path: str, fresh_data=None) -> dict:
        """读插件 config.json，带 (mtime) 门控的进程内缓存（并发走 self._lock）。

        mtime 与缓存一致时直接返回缓存，不一致（首次读、面板写回、手改）才落盘
        重读。`fresh_data` 不为 None 时表示「刚写完这个文件」，直接把这份新数据
        放进缓存 —— 省掉一次重读，也避开 mtime 时间粒度太粗导致的不一致。
        """
        try:
            mtime = os.path.getmtime(config_path)
        except OSError:
            mtime = None
        with self._lock:
            if fresh_data is None and mtime is not None:
                cached = self._config_cache.get(config_path)
                if cached is not None and cached[0] == mtime:
                    return cached[1]
            if fresh_data is None:
                data = _read_json(config_path, {}) or {}
                if not isinstance(data, dict):
                    data = {}
            else:
                data = fresh_data
            self._config_cache[config_path] = (mtime, data)
            return data

    def _default_feature_of(self, meta) -> str:
        # 「一个插件只有一组群」的兼容路径：该插件注册的唯一 feature
        same = [f for f, m in self._features.items() if m["plugin"] == meta["plugin"]]
        return same[0] if same else meta["feature"]

    def _permission_denied(self, meta):
        """
        问面板「当前登录用户有没有这个功能所属插件的权限」。没权限返回一个 403 响应，
        有权限返回 None。

        为什么不在这条路由上挂 `require_admin`：它是**多个插件共用**的一条路由
        （feature 不同、归属插件也不同），挂管理员校验等于要求「既被授予了这个插件、
        又得是管理员」—— 那管理员把插件勾给某个人就白勾了，页面打得开、数据全 403。
        所以改成按 feature 现查归属插件。

        判断函数由 main.py 注入（`CoreAPI.plugin_permission`）。拿不到时保守放行，
        回退到改造前的行为，免得脱离 main.py 单跑时整个群聊控制不可用。
        """
        import flask

        check = getattr(self.core, "plugin_permission", None)
        if check is None:
            return None
        username = flask.session.get("username")
        if username and check(username, meta.get("plugin") or ""):
            return None
        return flask.jsonify({
            "success": False,
            "message": "你没有使用该插件的权限",
        }), 403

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

        def make_view(handler: Callable) -> Callable:
            def view(feature):
                return handler(feature)
            view.__name__ = f"gc_{handler.__name__}"
            return view

        app.add_url_rule(ROUTE_PATH, "gc_get", make_view(self._handle_get), methods=["GET"])
        app.add_url_rule(ROUTE_PATH, "gc_post", make_view(self._handle_post), methods=["POST"])
        self._routes_registered = True
        self._log("debug", f"群聊控制接口已注册: {ROUTE_PATH}")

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

    def _resolve_feature(self, feature: str):
        """GET/POST 共用的前置：按 feature 查注册信息并做权限校验。

        返回 (meta, None)；feature 没注册返回 (None, 404 响应)，当前用户没有
        该插件的使用权限返回 (None, 403 响应) —— 调用方拿到响应直接 return。
        """
        import flask

        meta = self._features.get(feature)
        if not meta:
            return None, (flask.jsonify({
                'success': False,
                'message': f'未注册的群聊控制功能: {feature}'
            }), 404)
        denied = self._permission_denied(meta)
        if denied is not None:
            return None, denied
        return meta, None

    def _handle_get(self, feature: str):
        """返回该功能的白名单 + 可选群列表（离线时用缓存的名字）。"""
        import flask

        meta, denied = self._resolve_feature(feature)
        if denied is not None:
            return denied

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
            'description': meta['description'],
            'plugin': meta['plugin'],
            'groups': rows,
            'selected': selected,
            'connected': connected,
            'notice': notice,
            'empty_means': '未勾选任何群 = 本功能当前在所有群都不生效',
        })

    def _handle_post(self, feature: str):
        import flask

        meta, denied = self._resolve_feature(feature)
        if denied is not None:
            return denied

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

        # register() 登记时必填 config_path（找不到插件 config.json 会当场报错），
        # 这里直接取，不存在「没登记」的情况
        config_path = meta['config_path']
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
            # 写回成功后同步进程内缓存，groups_of()/is_enabled() 立刻看到新白名单
            self._plugin_config(config_path, fresh_data=data)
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
        """
        生成群聊控制页面的 HTML 片段。

        页面本身只剩个壳 —— 拉群列表、勾选、手动加群号、保存全在
        `static/js/windmoon.js` 的 `WM.groupControl()` 里，和 qqbot 管理页、
        彩票页、词云页共用同一份实现（这几处以前各自抄了一遍）。
        """
        meta = self._features.get(feature, {})
        title = html.escape(str(meta.get('title', feature)))
        description = html.escape(str(meta.get('description', '')))
        feature_js = json.dumps(feature)

        return f"""
<div class="page-head">
  <div>
    <h1>{title} · 群聊控制</h1>
    <p>{description or '选择哪些群启用本功能'}</p>
  </div>
</div>

<div class="card">
  <div class="card-body">
    <div id="gc-root"></div>
  </div>
</div>

<script>
(function () {{
    var root = document.getElementById('gc-root');
    if (root && window.WM) WM.groupControl(root, {feature_js});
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
