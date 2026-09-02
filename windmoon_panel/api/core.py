"""
CoreAPI - 核心 API
=================

提供底层系统控制、全局配置、事件系统、路由修改等高级功能。
"""

import logging
import platform
import psutil
import subprocess
import shlex
from typing import Optional, Callable, List

from .state import AppState


class CoreAPI:
    """核心 API，面向需要底层控制的插件。"""

    def __init__(self, main_app, plugin_log: logging.Logger, state: AppState):
        self.main_app = main_app
        self.log = plugin_log
        self.state = state

    # ---- 全局配置 ----
    def set_global_config(self, key: str, value):
        """设置全局配置项"""
        self.state.set_global(key, value)
        self.log.info(f"全局配置项已设置: {key} = {value}")
        return True

    def get_global_config(self, key: str, default=None):
        """获取全局配置项"""
        return self.state.get_global(key, default)

    # ---- 事件系统 ----
    def register_event_listener(self, event_name: str, listener_func: Callable):
        """注册事件监听器"""
        self.state.register_event_listener(event_name, listener_func)
        self.log.info(f"事件监听器已注册: {event_name}")
        return True

    def trigger_event(self, event_name: str, **event_data):
        """触发事件"""
        listeners = self.state.event_listeners.get(event_name, [])
        if not listeners:
            return False
        self.log.info(f"触发事件: {event_name}")
        for listener in listeners:
            try:
                listener(**event_data)
            except Exception as e:
                self.log.error(f"事件处理出错 ({event_name}): {e}")
        return True

    # ---- 系统资源 ----
    def get_system_resources(self):
        """获取系统资源信息"""
        try:
            cpu_percent = psutil.cpu_percent(interval=1)
            memory = psutil.virtual_memory()
            disk = psutil.disk_usage('/')
            plugins_loaded = len(self.state.plugins_data.get('plugins', []))

            return {
                'platform': platform.system(),
                'platform_version': platform.version(),
                'python_version': platform.python_version(),
                'cpu_percent': cpu_percent,
                'memory_total': memory.total,
                'memory_used': memory.used,
                'memory_percent': memory.percent,
                'disk_total': disk.total,
                'disk_used': disk.used,
                'disk_percent': disk.percent,
                'plugins_loaded': plugins_loaded,
            }
        except Exception as e:
            self.log.error(f"获取系统资源信息失败: {e}")
            return {'error': str(e)}

    # ---- Flask 底层 ----
    def add_middleware(self, middleware_func: Callable):
        """添加中间件到 Flask 应用"""
        self.main_app.before_request(middleware_func)
        self.log.info("中间件已添加")
        return True

    def modify_routing(self, rule: str, endpoint: str, view_func: Callable, methods: Optional[List[str]] = None):
        """直接修改路由规则"""
        if methods is None:
            methods = ['GET']
        # 先移除可能存在的相同端点路由
        for url_rule in list(self.main_app.url_map.iter_rules()):
            if url_rule.endpoint == endpoint:
                self.main_app.url_map._rules.remove(url_rule)
        self.main_app.add_url_rule(rule, endpoint, view_func, methods=methods)
        self.log.info(f"路由已修改: {rule} -> {endpoint}")
        return True

    def get_flask_app(self):
        """获取原始 Flask 应用实例"""
        return self.main_app

    def set_error_handler(self, error_code, handler_func: Callable):
        """设置错误处理器"""
        self.main_app.errorhandler(error_code)(handler_func)
        self.log.info(f"错误处理器已设置: {error_code}")
        return True

    # ---- 系统命令 ----
    def execute_system_command(self, command: str):
        """执行系统命令（需谨慎使用）"""
        try:
            self.log.info(f"执行系统命令: {command}")
            process = subprocess.Popen(
                shlex.split(command),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True
            )
            stdout, stderr = process.communicate()
            return {
                'returncode': process.returncode,
                'stdout': stdout,
                'stderr': stderr,
            }
        except Exception as e:
            self.log.error(f"执行系统命令失败: {e}")
            return {
                'returncode': -1,
                'stdout': '',
                'stderr': str(e),
            }
