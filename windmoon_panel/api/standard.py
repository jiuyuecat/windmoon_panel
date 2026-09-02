"""
StandardAPI - 标准 API
======================

提供插件开发常用功能：页面注册、侧边栏管理、预加载等。
"""

import logging
from typing import Callable, Optional, List

from .state import AppState


class MainAppAPI:
    """标准 API，面向普通插件开发者。"""

    def __init__(self, main_app, plugin_log: logging.Logger, state: AppState):
        self.main_app = main_app
        self.log = plugin_log
        self.state = state

    # ---- 页面注册 ----
    def register_webpage(self, page: Callable, endpoint: str, methods: Optional[List[str]] = None):
        """注册新网页"""
        if methods is None:
            methods = ['GET', 'POST']
        self.main_app.add_url_rule(endpoint, endpoint, view_func=page, methods=methods)
        self.log.info(f"网页已注册: {endpoint}")
        return True

    def register_AJAX_webpage(self, page: str, name: str):
        """注册新的 AJAX 网页"""
        self.state.ajax_webpages[name] = page
        self.log.info(f"AJAX 页面已注册: {name}")
        return True

    # ---- 侧边栏管理 ----
    def register_sidebar(self, name: str, icon: str, page_name: str):
        """注册新的侧边栏"""
        self.state.sidebar_data['menu'].append({
            'name': name, 'icon': icon, 'page': page_name
        })
        self.log.info(f"侧边栏已注册: {name}")
        return True

    def set_sidebar_data(self, name: str, icon: Optional[str] = None, page: Optional[str] = None):
        """更改设置侧边栏数据（不改名）"""
        for item in self.state.sidebar_data['menu']:
            if item['name'] == name:
                if icon:
                    item['icon'] = icon
                if page:
                    item['page'] = page
                return True
        self.log.warning(f"侧边栏 {name} 不存在")
        return False

    def rename_sidebar(self, name: str, new_name: str):
        """重命名侧边栏"""
        for item in self.state.sidebar_data['menu']:
            if item['name'] == name:
                item['name'] = new_name
                return True
        self.log.warning(f"侧边栏 {name} 不存在")
        return False

    def remove_sidebar(self, name: str):
        """删除侧边栏"""
        original_len = len(self.state.sidebar_data['menu'])
        self.state.sidebar_data['menu'] = [
            item for item in self.state.sidebar_data['menu'] if item['name'] != name
        ]
        removed = len(self.state.sidebar_data['menu']) < original_len
        if removed:
            self.log.info(f"侧边栏已删除: {name}")
        return removed

    def set_sidebar_position(self, name: str, position: int):
        """设置侧边栏位置"""
        menu = self.state.sidebar_data['menu']
        for item in menu:
            if item['name'] == name:
                menu.remove(item)
                menu.insert(position, item)
                self.log.info(f"侧边栏位置已调整: {name} -> {position}")
                return True
        self.log.warning(f"侧边栏 {name} 不存在")
        return False

    # ---- 日志与信息 ----
    def show_log(self, message: str, message_level: str = "info"):
        """显示消息到主程序界面"""
        valid_levels = ["debug", "info", "warning", "error", "critical"]
        if message_level not in valid_levels:
            message_level = "info"
        level_attr = getattr(logging, message_level.upper(), logging.INFO)
        self.log.log(level_attr, message)
        return True

    def get_Logger(self) -> logging.Logger:
        """获取插件日志对象"""
        return self.log

    def get_app_info(self):
        """获取主程序信息"""
        return {
            "name": "windmoon panel",
            "version": "1.0.0",
            "author": "xiaoliang"
        }

    # ---- 内部状态访问（只读，供主程序使用） ----
    @property
    def sidebar(self):
        return self.state.sidebar_data

    @property
    def ajax_pages(self):
        return self.state.ajax_webpages
