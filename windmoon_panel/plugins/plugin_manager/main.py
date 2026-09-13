# plugins/plugin_manager/main.py
"""
Plugin Manager - Windmoon Panel 插件管理插件
功能：管理面板中的所有插件，包括查看列表、启用/禁用、重载、加载/卸载
作者：Windmoon Community
版本：1.0.0
"""

import json
import os
import sys
from pathlib import Path
from functools import wraps

# 确保可以导入 Flask 相关模块（面板环境已包含）
try:
    from flask import request, jsonify
except ImportError:
    # 如果面板未提供 flask，给出友好提示（实际运行环境不会发生）
    class request:
        pass
    def jsonify(*args, **kwargs):
        return {}

# ---------- 全局变量，保存 API 和控制器引用 ----------
_plugin_api = None
_plugin_core_api = None
_plugin_controller = None
_PLUGINS_DIR = None
_SELF_PLUGIN_NAME = "plugin_manager"  # 必须与 config.json 中的 name 保持一致

# ---------- 辅助函数 ----------

def get_plugin_controller(core_api):
    """从 core_api 中获取插件控制器实例（兼容多种实现）。

    尝试顺序：
    1. 常见属性名（plugin_controller / controller / controllers）
    2. core_api 提供的工厂方法（get_plugin_controller / get_controller / get_controllers）
    3. 全局配置（get_global_config）中的注册
    4. 从主模块 (__main__) 兜底获取
    """
    if not core_api:
        return None

    # 方式1：常见属性
    try:
        if hasattr(core_api, 'plugin_controller') and getattr(core_api, 'plugin_controller'):
            return core_api.plugin_controller
        if hasattr(core_api, 'controller') and getattr(core_api, 'controller'):
            return core_api.controller
        if hasattr(core_api, 'controllers') and getattr(core_api, 'controllers'):
            ctrs = getattr(core_api, 'controllers')
            try:
                if isinstance(ctrs, dict):
                    for key in ('plugin_controller', 'plugin', 'plugins'):
                        if key in ctrs and ctrs[key]:
                            return ctrs[key]
            except Exception:
                pass
    except Exception:
        pass

    # 方式2：尝试调用工厂方法
    try:
        for method_name in ('get_plugin_controller', 'get_controller', 'get_controllers'):
            if hasattr(core_api, method_name) and callable(getattr(core_api, method_name)):
                try:
                    method = getattr(core_api, method_name)
                    if method_name == 'get_controller':
                        # 有些实现需要传 key
                        for key in ('plugin_controller', 'plugin', 'plugins'):
                            try:
                                c = method(key)
                                if c:
                                    return c
                            except TypeError:
                                # 方法可能不接受参数，后面统一再尝试一次
                                pass
                    else:
                        c = method()
                        if c:
                            return c
                except Exception:
                    continue
    except Exception:
        pass

    # 方式3：通过全局配置查找
    try:
        if hasattr(core_api, 'get_global_config') and callable(getattr(core_api, 'get_global_config')):
            controller = core_api.get_global_config('plugin_controller')
            if controller:
                return controller
            cfg = core_api.get_global_config('controllers')
            if isinstance(cfg, dict):
                for key in ('plugin_controller', 'plugin', 'plugins'):
                    if key in cfg and cfg[key]:
                        return cfg[key]
    except Exception:
        pass

    # 方式4：从主模块中兜底获取
    try:
        import __main__
        for attr in ('plugin_controller', 'controller', 'controllers'):
            if hasattr(__main__, attr):
                return getattr(__main__, attr)
    except Exception:
        pass

    return None

def get_plugins_dir():
    """获取插件根目录"""
    """获取插件根目录，始终返回 Path 对象。

    从 `_plugin_core_api.get_global_config('plugins_dir')` 读取时，
    可能返回字符串或 Path，对此进行适配，保证返回值为 Path。
    """
    if _plugin_core_api:
        # 优先从全局配置获取
        plugins_dir = _plugin_core_api.get_global_config('plugins_dir')
        if plugins_dir:
            try:
                return Path(plugins_dir)
            except Exception:
                # 回退为字符串转换的 Path
                return Path(str(plugins_dir))
    # 默认相对路径（面板启动时工作目录通常为主目录）
    return Path.cwd() / 'plugins'

def scan_all_plugins():
    """
    扫描 plugins 目录下所有有效插件（包含 config.json）
    返回列表，每个元素为 dict：
    {
        "name": str,
        "config_path": Path,
        "folder": Path,
        "manifest": {...},  # config.json 的 main 部分
        "enabled": bool,    # use 字段
        "loaded": bool,     # 是否已加载到运行时
        "initialized": bool # 是否已初始化
    }
    """
    # 优先使用控制器提供的扫描/状态接口（若可用）
    result = []
    try:
        if _plugin_controller:
            try:
                scanned = None
                # scan_plugins() 返回 name->PluginConfig 映射
                if hasattr(_plugin_controller, 'scan_plugins') and callable(getattr(_plugin_controller, 'scan_plugins')):
                    try:
                        scanned = _plugin_controller.scan_plugins()
                    except TypeError:
                        scanned = _plugin_controller.scan_plugins()

                # 有些实现只维护已扫描配置字典
                if not scanned and hasattr(_plugin_controller, '_scanned_configs'):
                    scanned = getattr(_plugin_controller, '_scanned_configs')

                # 状态字典（name -> {loaded, initialized})
                status_map = {}
                if hasattr(_plugin_controller, 'get_plugin_status') and callable(getattr(_plugin_controller, 'get_plugin_status')):
                    try:
                        status_map = _plugin_controller.get_plugin_status()
                    except Exception:
                        status_map = {}

                if scanned and isinstance(scanned, dict):
                    # 基本插件目录
                    try:
                        base_dir = Path(getattr(_plugin_controller, 'plugin_dir', get_plugins_dir()))
                    except Exception:
                        base_dir = get_plugins_dir()

                    for name, cfg in scanned.items():
                        try:
                            # cfg 可能是 dataclass/object 或原始 dict
                            if hasattr(cfg, 'name'):
                                plugin_dir_name = getattr(cfg, 'plugin_dir_name', name) or name
                                folder = Path(base_dir) / plugin_dir_name
                                config_path = folder / 'config.json'
                                manifest = {
                                    'version': getattr(cfg, 'version', '未知'),
                                    'author': getattr(cfg, 'author', '未知'),
                                    'description': getattr(cfg, 'description', ''),
                                    'load_level': getattr(cfg, 'load_level', 2),
                                    'dependencies': getattr(cfg, 'dependencies', []) or [],
                                    'lazy': getattr(cfg, 'lazy', False)
                                }
                                enabled = getattr(cfg, 'enabled', True)
                            else:
                                main_cfg = cfg.get('main', {})
                                plugin_dir_name = cfg.get('plugin_dir_name', name) or name
                                folder = Path(base_dir) / plugin_dir_name
                                config_path = folder / 'config.json'
                                manifest = {
                                    'version': main_cfg.get('version', '未知'),
                                    'author': main_cfg.get('author', '未知'),
                                    'description': main_cfg.get('description', ''),
                                    'load_level': main_cfg.get('load_level', 2),
                                    'dependencies': main_cfg.get('dependencies', []),
                                    'lazy': main_cfg.get('lazy', False)
                                }
                                enabled = main_cfg.get('use', True)

                            loaded = False
                            initialized = False
                            # 首先尝试从状态字典获取
                            if isinstance(status_map, dict):
                                st = status_map.get(name, {})
                                if isinstance(st, dict):
                                    loaded = st.get('loaded', False)
                                    initialized = st.get('initialized', False)
                                else:
                                    # 有些实现返回 plugin 对象
                                    loaded = getattr(st, 'loaded', False)
                                    initialized = getattr(st, 'initialized', False)
                            # 回退到 get_plugin
                            if not loaded and hasattr(_plugin_controller, 'get_plugin'):
                                try:
                                    plugin_obj = _plugin_controller.get_plugin(name)
                                    if plugin_obj:
                                        loaded = getattr(plugin_obj, 'loaded', False)
                                        initialized = getattr(plugin_obj, 'initialized', False)
                                except Exception:
                                    pass

                            result.append({
                                'name': name,
                                'config_path': config_path if config_path and config_path.exists() else config_path,
                                'folder': folder if folder.exists() else folder,
                                'manifest': manifest,
                                'enabled': enabled,
                                'loaded': loaded,
                                'initialized': initialized
                            })
                        except Exception as e:
                            if _plugin_api:
                                _plugin_api.show_log(f"处理控制器返回的插件 {name} 失败: {e}", "warning")
                            continue
                    return result
            except Exception as e:
                if _plugin_api:
                    _plugin_api.show_log(f"通过控制器扫描插件失败: {e}", "warning")
                # 继续回退到磁盘扫描
    except Exception:
        pass

    # 回退：遍历文件系统的 plugins 目录（向后兼容）
    plugins_dir = get_plugins_dir()
    # 确保为 Path 对象（兼容 core_api 返回字符串的情况）
    plugins_path = Path(plugins_dir) if not isinstance(plugins_dir, Path) else plugins_dir
    if not plugins_path.exists():
        return []
    # 原有磁盘扫描逻辑
    for item in plugins_path.iterdir():
        if not item.is_dir():
            continue
        config_file = item / 'config.json'
        if not config_file.exists():
            continue
        try:
            with open(config_file, 'r', encoding='utf-8') as f:
                config = json.load(f)
            main_cfg = config.get('main', {})
            if not main_cfg.get('name'):
                continue
            name = main_cfg['name']
            enabled = main_cfg.get('use', True)
            manifest = {
                'version': main_cfg.get('version', '未知'),
                'author': main_cfg.get('author', '未知'),
                'description': main_cfg.get('description', ''),
                'load_level': main_cfg.get('load_level', 2),
                'dependencies': main_cfg.get('dependencies', []),
                'lazy': main_cfg.get('lazy', False)
            }
            # 获取运行时状态（如果能从控制器获得）
            loaded = False
            initialized = False
            if _plugin_controller:
                # 尝试获取插件运行时对象
                plugin_obj = _plugin_controller.get_plugin(name) if hasattr(_plugin_controller, 'get_plugin') else None
                if plugin_obj:
                    loaded = getattr(plugin_obj, 'loaded', False)
                    initialized = getattr(plugin_obj, 'initialized', False)
                # 兼容状态字典方式
                elif hasattr(_plugin_controller, 'get_plugin_status'):
                    try:
                        status = _plugin_controller.get_plugin_status().get(name, {})
                        loaded = status.get('loaded', False)
                        initialized = status.get('initialized', False)
                    except Exception:
                        pass
            result.append({
                'name': name,
                'config_path': config_file,
                'folder': item,
                'manifest': manifest,
                'enabled': enabled,
                'loaded': loaded,
                'initialized': initialized
            })
        except Exception as e:
            # 单个插件解析失败不影响整体，记录日志
            if _plugin_api:
                _plugin_api.show_log(f"扫描插件 {item.name} 失败: {e}", "warning")
            continue
    return result

def modify_plugin_enabled(plugin_name, enable):
    """
    修改插件的 config.json 中的 "use" 字段
    返回 (success, message)
    """
    if plugin_name == _SELF_PLUGIN_NAME:
        return False, "不能禁用/启用插件管理插件本身，这会导致管理界面失效。"
    plugins = scan_all_plugins()
    target = None
    for p in plugins:
        if p['name'] == plugin_name:
            target = p
            break
    if not target:
        return False, f"未找到插件: {plugin_name}"
    try:
        # 直接修改磁盘上的 config.json
        if not target.get('config_path'):
            return False, f"找不到插件 {plugin_name} 的配置路径"
        cfg_path = target['config_path']
        with open(cfg_path, 'r', encoding='utf-8') as f:
            config = json.load(f)
        if 'main' not in config:
            config['main'] = {}
        old_value = config['main'].get('use', True)
        config['main']['use'] = enable
        with open(cfg_path, 'w', encoding='utf-8') as f:
            json.dump(config, f, indent=2, ensure_ascii=False)

        # 如果有控制器，让控制器刷新其扫描结果并尝试同步运行时状态
        if _plugin_controller:
            try:
                # refresh controller scanned configs if supported
                if hasattr(_plugin_controller, 'scan_plugins') and callable(getattr(_plugin_controller, 'scan_plugins')):
                    try:
                        _plugin_controller.scan_plugins()
                    except Exception:
                        pass

                # 如果插件当前已加载且被禁用，则尝试卸载；如果被启用且未加载，则尝试加载
                is_loaded = False
                try:
                    if hasattr(_plugin_controller, 'is_loaded') and callable(getattr(_plugin_controller, 'is_loaded')):
                        is_loaded = _plugin_controller.is_loaded(plugin_name)
                    elif hasattr(_plugin_controller, 'get_plugin') and callable(getattr(_plugin_controller, 'get_plugin')):
                        po = _plugin_controller.get_plugin(plugin_name)
                        is_loaded = bool(po and getattr(po, 'loaded', False))
                    elif hasattr(_plugin_controller, 'get_plugin_status') and callable(getattr(_plugin_controller, 'get_plugin_status')):
                        st = _plugin_controller.get_plugin_status().get(plugin_name, {})
                        is_loaded = st.get('loaded', False)
                except Exception:
                    is_loaded = False

                if is_loaded and not enable:
                    # 尝试卸载
                    if hasattr(_plugin_controller, 'unload_plugin'):
                        try:
                            _plugin_controller.unload_plugin(plugin_name)
                        except Exception as e:
                            return True, f"配置已修改，但卸载插件时出错: {e}。请手动卸载或重启面板。"
                elif (not is_loaded) and enable:
                    # 尝试加载
                    if hasattr(_plugin_controller, 'load_plugin'):
                        try:
                            _plugin_controller.load_plugin(plugin_name)
                        except Exception as e:
                            return True, f"配置已修改，但加载插件时出错: {e}。请手动加载或重启面板。"
            except Exception:
                # 忽略控制器同步失败，配置已写入磁盘仍然为成功
                pass

        return True, f"已{'启用' if enable else '禁用'}插件 {plugin_name}（配置文件已更新）"
    except Exception as e:
        return False, f"修改配置文件失败: {str(e)}"

def operate_plugin(action, plugin_name, cascade=False):
    """
    执行插件操作：reload, unload, load
    返回 (success, message)
    """
    if not _plugin_controller:
        return False, "无法获取插件控制器，请确保面板为 Next-Gen 版本。"
    if plugin_name == _SELF_PLUGIN_NAME and action in ('unload', 'reload'):
        return False, f"不允许对插件管理插件本身执行 {action} 操作，以免失去管理能力。"
    # 根据操作名称调用控制器方法
    method_map = {
        'reload': 'reload_plugin',
        'unload': 'unload_plugin',
        'load': 'load_plugin'
    }
    method_name = method_map.get(action)
    if not method_name:
        return False, f"不支持的操作: {action}"
    if not hasattr(_plugin_controller, method_name):
        return False, f"当前插件控制器不支持 {action} 操作。"
    method = getattr(_plugin_controller, method_name)
    try:
        if action == 'reload' and cascade:
            # 部分 reload_plugin 支持 cascade 参数
            result = method(plugin_name, cascade=True)
        else:
            result = method(plugin_name)
        # 大部分方法执行成功后返回 True 或 None，约定为无异常即为成功
        return True, f"操作成功：{action} {plugin_name}"
    except Exception as e:
        return False, f"操作失败: {str(e)}"

# ---------- API 处理函数 (后端 JSON 接口) ----------

def api_handle():
    """统一 API 入口，处理所有来自前端的插件管理请求"""
    if request.method != 'POST':
        return jsonify({'success': False, 'message': '仅支持 POST 请求'})
    data = request.get_json() or {}
    action = data.get('action')
    plugin_name = data.get('plugin_name')
    cascade = data.get('cascade', False)
    enable = data.get('enable')
    if not action:
        return jsonify({'success': False, 'message': '缺少 action 参数'})
    
    # 获取插件列表（不需要操作插件，所以单独处理）
    if action == 'list':
        try:
            plugins = scan_all_plugins()
            # 额外获取一些运行时信息
            plugin_list = []
            for p in plugins:
                plugin_list.append({
                    'name': p['name'],
                    'version': p['manifest']['version'],
                    'author': p['manifest']['author'],
                    'description': p['manifest']['description'],
                    'load_level': p['manifest']['load_level'],
                    'dependencies': p['manifest']['dependencies'],
                    'lazy': p['manifest']['lazy'],
                    'enabled': p['enabled'],
                    'loaded': p['loaded'],
                    'initialized': p['initialized'],
                    'is_self': p['name'] == _SELF_PLUGIN_NAME
                })
            return jsonify({'success': True, 'plugins': plugin_list})
        except Exception as e:
            return jsonify({'success': False, 'message': f'扫描插件失败: {str(e)}'})
    
    # 需要指定插件名
    if not plugin_name:
        return jsonify({'success': False, 'message': '缺少 plugin_name 参数'})
    
    if action == 'toggle_enable':
        if enable is None:
            return jsonify({'success': False, 'message': '缺少 enable 参数'})
        success, msg = modify_plugin_enabled(plugin_name, enable)
        return jsonify({'success': success, 'message': msg})
    elif action in ('reload', 'unload', 'load'):
        success, msg = operate_plugin(action, plugin_name, cascade)
        return jsonify({'success': success, 'message': msg})
    else:
        return jsonify({'success': False, 'message': f'未知操作: {action}'})

# ---------- UI 页面 HTML ----------

def get_ui_html():
    """返回插件管理界面的 HTML 源码"""
    return """
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>插件管理</title>
    <!-- 引入 Font Awesome 6 (免费图标库) -->
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.0.0-beta3/css/all.min.css">
    <style>
        * {
            box-sizing: border-box;
        }
        body {
            background: linear-gradient(135deg, #f5f7fa 0%, #e9eef5 100%);
            font-family: 'Segoe UI', Roboto, 'Helvetica Neue', sans-serif;
            margin: 0;
            padding: 24px;
            min-height: 100vh;
        }
        .pm-container {
            max-width: 1400px;
            margin: 0 auto;
        }
        /* 头部卡片 */
        .pm-header {
            background: white;
            border-radius: 28px;
            padding: 24px 32px;
            margin-bottom: 32px;
            box-shadow: 0 10px 25px -5px rgba(0,0,0,0.05), 0 8px 10px -6px rgba(0,0,0,0.02);
            backdrop-filter: blur(2px);
            border: 1px solid rgba(255,255,255,0.5);
        }
        .pm-header h1 {
            margin: 0 0 8px 0;
            font-size: 1.8rem;
            font-weight: 600;
            background: linear-gradient(135deg, #1e2b3c, #2c4c6c);
            background-clip: text;
            -webkit-background-clip: text;
            color: transparent;
        }
        .pm-header p {
            margin: 0;
            color: #4b5563;
            font-size: 0.95rem;
        }
        .refresh-btn {
            background: #2c3e66;
            border: none;
            color: white;
            padding: 8px 20px;
            border-radius: 40px;
            cursor: pointer;
            font-weight: 500;
            transition: 0.2s;
            box-shadow: 0 1px 2px rgba(0,0,0,0.05);
            float: right;
            margin-top: -10px;
        }
        .refresh-btn:hover {
            background: #1e2b4f;
            transform: translateY(-1px);
        }
        /* 插件卡片网格 */
        .pm-grid {
            display: grid;
            grid-template-columns: repeat(auto-fill, minmax(360px, 1fr));
            gap: 24px;
        }
        .plugin-card {
            background: rgba(255,255,255,0.92);
            backdrop-filter: blur(2px);
            border-radius: 28px;
            padding: 20px;
            box-shadow: 0 8px 20px rgba(0,0,0,0.03);
            transition: all 0.25s ease;
            border: 1px solid rgba(255,255,255,0.6);
            display: flex;
            flex-direction: column;
        }
        .plugin-card:hover {
            transform: translateY(-4px);
            box-shadow: 0 20px 30px -12px rgba(0,0,0,0.12);
            background: white;
        }
        .card-header {
            display: flex;
            align-items: center;
            justify-content: space-between;
            border-bottom: 2px solid #eef2f6;
            padding-bottom: 12px;
            margin-bottom: 14px;
        }
        .plugin-name {
            font-size: 1.35rem;
            font-weight: 700;
            color: #1f2a44;
            letter-spacing: -0.2px;
            display: flex;
            align-items: center;
            gap: 8px;
        }
        .plugin-name i {
            font-size: 1.3rem;
            color: #3b6e9c;
        }
        .status-badge {
            font-size: 0.7rem;
            padding: 4px 10px;
            border-radius: 50px;
            font-weight: 600;
        }
        .badge-enabled {
            background: #e0f2e9;
            color: #1f7840;
        }
        .badge-disabled {
            background: #ffe6e5;
            color: #bc3d2e;
        }
        .badge-loaded {
            background: #e0ecfe;
            color: #2c5f8a;
        }
        .badge-unloaded {
            background: #f0f0f0;
            color: #6b7280;
        }
        .plugin-meta {
            font-size: 0.8rem;
            color: #5c6f87;
            margin-bottom: 12px;
            display: flex;
            flex-wrap: wrap;
            gap: 12px;
        }
        .plugin-meta span i {
            margin-right: 4px;
            width: 16px;
        }
        .plugin-desc {
            font-size: 0.85rem;
            color: #3b4c66;
            background: #f8fafd;
            padding: 10px 12px;
            border-radius: 18px;
            margin: 12px 0;
            line-height: 1.4;
            flex: 1;
        }
        .deps-info {
            font-size: 0.7rem;
            color: #6c7a91;
            margin: 6px 0;
            display: flex;
            flex-wrap: wrap;
            gap: 6px;
            align-items: center;
        }
        .button-group {
            display: flex;
            flex-wrap: wrap;
            gap: 8px;
            margin-top: 16px;
            justify-content: flex-end;
        }
        .btn {
            border: none;
            padding: 6px 14px;
            border-radius: 40px;
            font-size: 0.75rem;
            font-weight: 500;
            cursor: pointer;
            transition: 0.15s;
            background: #f0f3f8;
            color: #2c3e50;
        }
        .btn-sm {
            padding: 5px 12px;
        }
        .btn-primary {
            background: #2c5f8a;
            color: white;
        }
        .btn-primary:hover {
            background: #1f4c6e;
        }
        .btn-warning {
            background: #f9b43a;
            color: #2d2b24;
        }
        .btn-warning:hover {
            background: #e5a12e;
        }
        .btn-danger {
            background: #e07c6c;
            color: white;
        }
        .btn-danger:hover {
            background: #c55a48;
        }
        .btn-success {
            background: #4c9f70;
            color: white;
        }
        .btn-success:hover {
            background: #3d855b;
        }
        .btn:active {
            transform: scale(0.97);
        }
        .toast-msg {
            position: fixed;
            bottom: 24px;
            right: 24px;
            background: #1f2a3a;
            color: white;
            padding: 12px 20px;
            border-radius: 60px;
            font-size: 0.85rem;
            z-index: 1000;
            box-shadow: 0 8px 20px rgba(0,0,0,0.2);
            transition: opacity 0.2s;
        }
        .loading-overlay {
            text-align: center;
            padding: 60px;
            color: #4a627a;
        }
        hr {
            margin: 10px 0;
        }
        footer {
            text-align: center;
            margin-top: 40px;
            color: #6c7c94;
            font-size: 0.75rem;
        }
        @media (max-width: 640px) {
            body { padding: 16px; }
            .pm-grid { grid-template-columns: 1fr; }
        }
    </style>
</head>
<body>
<div class="pm-container">
    <div class="pm-header">
        <button class="refresh-btn" id="refreshBtn"><i class="fas fa-sync-alt"></i> 刷新列表</button>
        <h1><i class="fas fa-plug"></i> 插件管理中心</h1>
        <p>管理 Windmoon Panel 所有插件 | 启用/禁用 · 重载 · 卸载/加载</p>
    </div>
    <div id="pluginListContainer">
        <div class="loading-overlay"><i class="fas fa-spinner fa-pulse"></i> 加载插件列表中...</div>
    </div>
    <footer>⚠️ 注意：操作涉及动态修改配置文件或插件重载，请谨慎使用。禁用自身插件会导致管理不可见。</footer>
</div>
<script>
    // 显示浮层消息
    function showMessage(msg, isError = false) {
        let div = document.createElement('div');
        div.className = 'toast-msg';
        div.style.backgroundColor = isError ? '#c55a48' : '#2c5f8a';
        div.innerHTML = `<i class="fas ${isError ? 'fa-exclamation-triangle' : 'fa-check-circle'}"></i> ${msg}`;
        document.body.appendChild(div);
        setTimeout(() => div.remove(), 3000);
    }
    
    // 执行操作 API
    async function callApi(action, pluginName, extra = {}) {
        const payload = { action, plugin_name: pluginName, ...extra };
        try {
            const res = await fetch('/api/plugin_manager', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });
            const data = await res.json();
            if (data.success) {
                showMessage(data.message);
                loadPluginList(); // 刷新列表
            } else {
                showMessage(data.message, true);
            }
        } catch (err) {
            showMessage('网络或服务器错误: ' + err.message, true);
        }
    }
    
    // 切换启用/禁用
    async function toggleEnable(pluginName, currentEnabled) {
        const newEnable = !currentEnabled;
        if (newEnable === false && pluginName === 'plugin_manager') {
            showMessage('不能禁用插件管理插件本身!', true);
            return;
        }
        if (confirm(`确定要${newEnable ? '启用' : '禁用'}插件 “${pluginName}” 吗？${newEnable ? '' : '禁用后将不再加载，需要手动重新启用。'}`)) {
            await callApi('toggle_enable', pluginName, { enable: newEnable });
        }
    }
    
    async function doReload(pluginName, cascade = false) {
        if (confirm(`重载插件 “${pluginName}”? ${cascade ? '将同时重载依赖它的插件。' : ''}`))
            await callApi('reload', pluginName, { cascade });
    }
    
    async function doUnload(pluginName) {
        if (confirm(`⚠️ 卸载插件 “${pluginName}” 会从内存中移除，需要手动加载才能恢复。确定卸载吗？`))
            await callApi('unload', pluginName);
    }
    
    async function doLoad(pluginName) {
        await callApi('load', pluginName);
    }
    
    // 渲染插件列表
    async function loadPluginList() {
        const container = document.getElementById('pluginListContainer');
        container.innerHTML = '<div class="loading-overlay"><i class="fas fa-spinner fa-pulse"></i> 刷新中...</div>';
        try {
            const res = await fetch('/api/plugin_manager', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ action: 'list' })
            });
            const data = await res.json();
            if (!data.success) {
                container.innerHTML = `<div class="loading-overlay" style="color:#b91c1c">❌ 加载失败: ${data.message}</div>`;
                return;
            }
            const plugins = data.plugins;
            if (!plugins.length) {
                container.innerHTML = '<div class="loading-overlay">✨ 暂无插件，请将插件放入 plugins 目录。</div>';
                return;
            }
            let html = '<div class="pm-grid">';
            for (let p of plugins) {
                const enabledClass = p.enabled ? 'badge-enabled' : 'badge-disabled';
                const enabledText = p.enabled ? '已启用' : '已禁用';
                const loadedClass = p.loaded ? 'badge-loaded' : 'badge-unloaded';
                const loadedText = p.loaded ? (p.initialized ? '已加载·已初始化' : '已加载·未初始化') : '未加载';
                const depsHtml = p.dependencies && p.dependencies.length ? 
                    `<div class="deps-info"><i class="fas fa-link"></i> 依赖: ${p.dependencies.join(', ')}</div>` : '';
                html += `
                    <div class="plugin-card">
                        <div class="card-header">
                            <div class="plugin-name">
                                <i class="fas fa-puzzle-piece"></i> ${escapeHtml(p.name)}
                                ${p.lazy ? '<span style="font-size:0.6rem;background:#ede9fe;padding:2px 6px;border-radius:20px;">⚡懒加载</span>' : ''}
                            </div>
                            <div>
                                <span class="status-badge ${enabledClass}">${enabledText}</span>
                                <span class="status-badge ${loadedClass}" style="margin-left:5px;">${loadedText}</span>
                            </div>
                        </div>
                        <div class="plugin-meta">
                            <span><i class="fas fa-code-branch"></i> v${escapeHtml(p.version)}</span>
                            <span><i class="fas fa-user"></i> ${escapeHtml(p.author)}</span>
                            <span><i class="fas fa-layer-group"></i> 层级 ${p.load_level}</span>
                        </div>
                        <div class="plugin-desc">${escapeHtml(p.description) || '暂无描述'}</div>
                        ${depsHtml}
                        <div class="button-group">
                            <button class="btn btn-sm" onclick='toggleEnable(${JSON.stringify(p.name)}, ${p.enabled})'>
                                <i class="fas ${p.enabled ? 'fa-toggle-on' : 'fa-toggle-off'}"></i> ${p.enabled ? '禁用' : '启用'}
                            </button>
                            ${p.loaded ? `<button class="btn btn-primary btn-sm" onclick='doReload(${JSON.stringify(p.name)}, false)'><i class="fas fa-sync"></i> 重载</button>` : ''}
                            ${p.loaded ? `<button class="btn btn-warning btn-sm" onclick='doUnload(${JSON.stringify(p.name)})'><i class="fas fa-eject"></i> 卸载</button>` : ''}
                            ${!p.loaded && p.enabled ? `<button class="btn btn-success btn-sm" onclick='doLoad(${JSON.stringify(p.name)})'><i class="fas fa-play"></i> 加载</button>` : ''}
                            ${p.loaded ? `<button class="btn btn-sm" onclick='doReload(${JSON.stringify(p.name)}, true)'><i class="fas fa-code-branch"></i> 级联重载</button>` : ''}
                        </div>
                    </div>
                `;
            }
            html += '</div>';
            container.innerHTML = html;
        } catch (err) {
            container.innerHTML = `<div class="loading-overlay" style="color:#b91c1c">网络错误: ${err.message}</div>`;
        }
    }
    
    function escapeHtml(str) { 
        if (!str) return '';
        return str.replace(/[&<>]/g, function(m) {
            if (m === '&') return '&amp;';
            if (m === '<') return '&lt;';
            if (m === '>') return '&gt;';
            return m;
        });
    }
    
    document.getElementById('refreshBtn').addEventListener('click', loadPluginList);
    loadPluginList();
</script>
</body>
</html>
    """

# ---------- 插件生命周期函数 ----------

def init(api, core_api):
    """初始化：保存引用并检查控制器"""
    global _plugin_api, _plugin_core_api, _plugin_controller, _PLUGINS_DIR
    _plugin_api = api
    _plugin_core_api = core_api
    _PLUGINS_DIR = get_plugins_dir()
    # 获取插件控制器
    _plugin_controller = get_plugin_controller(core_api)
    if not _plugin_controller:
        try:
            if core_api is None:
                api.show_log("⚠️ 未获取到插件控制器：core_api 为 None。部分高级功能可能不可用", "warning")
            else:
                # 列出 core_api 的可见属性和方法（限前 20 项），便于诊断
                try:
                    names = [n for n in dir(core_api) if not n.startswith('_')]
                except Exception:
                    names = []
                sample = ', '.join(names[:20]) if names else '<无法列出>'
                api.show_log(f"⚠️ 未获取到插件控制器，部分高级功能（热重载等）可能不可用；core_api 可见属性/方法示例: {sample}", "warning")
        except Exception:
            api.show_log("⚠️ 未获取到插件控制器，部分高级功能（热重载等）可能不可用", "warning")
    else:
        api.show_log("插件管理器已获得控制器访问权限", "info")
    api.show_log("Plugin Manager 初始化完成", "info")

def main(api, core_api):
    """主函数：注册页面、API 接口与侧边栏"""
    # 注册 JSON API 端点
    api.register_webpage(api_handle, '/api/plugin_manager', methods=['POST'])
    # 注册 AJAX 页面（HTML UI）
    ui_html = get_ui_html()
    api.register_AJAX_webpage(ui_html, 'plugin_manager_page')
    # 注册侧边栏菜单
    api.register_sidebar("插件管理", "fa-cubes", "plugin_manager_page")
    api.show_log("Plugin Manager 已激活，侧边栏菜单已添加", "info")

def unload():
    """卸载时清理（可选）"""
    if _plugin_api:
        _plugin_api.show_log("插件管理插件正在卸载...", "info")