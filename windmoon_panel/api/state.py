"""
AppState 模块 - 管理应用共享状态
==============================

替代原有的全局变量，集中管理 Flask 应用运行时的共享状态，
便于测试、多实例和代码分离。
"""

from typing import Dict, List, Any, Callable, Optional


class AppState:
    """应用状态容器，用于在主程序与 API 层之间共享数据。"""

    def __init__(self):
        # 插件数据
        self.plugins_num: int = 0
        self.plugins_data: Dict[str, Any] = {'plugins': []}

        # 全局配置
        self.global_config: Dict[str, Any] = {}

        # 事件监听
        self.event_listeners: Dict[str, List[Callable]] = {}

        # AJAX 页面
        self.ajax_webpages: Dict[str, str] = {
            'test_page': '<p>测试页面</p>',
        }

        # 侧边栏
        self.sidebar_data: Dict[str, List[Dict]] = {
            'menu': [
                {'name': '仪表盘', 'icon': 'fa-tachometer', 'page': 'dashboard'}
            ]
        }

    # --- 便捷方法 ---

    def reset_plugins(self):
        self.plugins_num = 0
        self.plugins_data = {'plugins': []}

    def add_plugin_info(self, name: str, description: str):
        self.plugins_data['plugins'].append({
            'name': name,
            'description': description
        })
        self.plugins_num = len(self.plugins_data['plugins'])

    def register_event_listener(self, event_name: str, listener: Callable):
        if event_name not in self.event_listeners:
            self.event_listeners[event_name] = []
        self.event_listeners[event_name].append(listener)

    def trigger_event(self, event_name: str, **kwargs):
        listeners = self.event_listeners.get(event_name, [])
        for listener in listeners:
            listener(**kwargs)

    def set_global(self, key: str, value: Any):
        self.global_config[key] = value

    def get_global(self, key: str, default=None):
        return self.global_config.get(key, default)
