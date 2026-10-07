"""
AppState 模块 - 管理应用共享状态
==============================

替代原有的全局变量，集中管理 Flask 应用运行时的共享状态，
便于测试、多实例和代码分离。
"""

from typing import Dict, List, Any, Optional

from core.event_bus import EventBus
# 实现已挪到 core/plugin_context.py（让框架层不必反向依赖 api 层），
# 这里重新导出，保持 `from api.state import current_plugin` 这种写法可用。
from core.plugin_context import current_plugin, set_loading_plugin  # noqa: F401


class AppState:
    """应用状态容器，用于在主程序与 API 层之间共享数据。"""

    def __init__(self):
        # 插件数据
        self.plugins_num: int = 0
        self.plugins_data: Dict[str, Any] = {'plugins': []}

        # 全局配置
        self.global_config: Dict[str, Any] = {}

        # 事件总线：支持 async 监听器、优先级、事件拦截、按插件注销。
        # 插件通过 core_api.on() 订阅，系统层通过 emit() 广播。
        self.event_bus = EventBus()

        # AJAX 页面
        self.ajax_webpages: Dict[str, str] = {
            'test_page': '<p>测试页面</p>',
        }

        # 插件注册物料的归属登记，插件卸载/重载时按此清理。
        # 没有它会有两个后果：卸载后侧边栏留着死链接；重载时重复注册导致
        # Flask 抛 "View function mapping is overwriting an existing endpoint"。
        self.ajax_page_owners: Dict[str, str] = {}      # ajax 页面名 -> 插件名
        self.web_endpoint_owners: Dict[str, str] = {}   # URL 路径(endpoint) -> 插件名

        # 「自鉴权」路由：这些路径不查面板登录态，因为它们自己带鉴权
        # （比如 MC 服务器上报用的请求头密钥）。由 register_webpage(public=True)
        # 登记，main.py 的全局守卫会放行 —— 不登记的话游戏服务器会被拦在门外。
        self.public_endpoints: set = set()

        # 侧边栏
        self.sidebar_data: Dict[str, List[Dict]] = {
            'menu': [
                {'name': '仪表盘', 'icon': 'fa-tachometer', 'page': 'dashboard'}
            ]
        }

        # 插件注册的健康检查：{name: {'label': str, 'fn': callable, 'owner': str}}
        # 主程序的 /api/health 会把它们和内置检查（QQ 连接 / 磁盘 / 内存 / 插件加载）
        # 汇总成一张体检表，仪表盘的「系统状态」卡显示它的结论。
        self.health_checks: Dict[str, Dict[str, Any]] = {}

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

    def set_global(self, key: str, value: Any):
        self.global_config[key] = value

    def get_global(self, key: str, default=None):
        return self.global_config.get(key, default)
