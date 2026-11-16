"""
Windmoon Panel API 模块
============================

这个包是**插件可见的接口层** —— 面板内核（`core/`）的实现通过这里暴露给
插件，插件只该 import `core_api.*`，不该直接 import `core/` 里的东西。

结构:
- standard.py      : MainAppAPI (标准API,插件常用功能)
- core.py          : CoreAPI   (核心API,底层控制)
- qq_api.py        : QQAPI / QQSyncAPI (OneBot v11 门面，`core_api.qq` /
                     `core_api.qq_sync`；实现见 `core/qq_connection.py`)
- qq_admin.py      : OneBot v11 连接的 HTTP 管理接口 (`/api/admin/qq*`)
- group_control.py : 群聊控制组件（插件一行注册得到「哪些群启用」小页面）
- state.py         : AppState 应用共享状态

⚠️ 本包不全是「插件门面」：`qq_admin.py` / `group_control.py` 是**注册到
Flask 的后台接口**（`main.py` 启动时调各自的 register 函数挂上去），不是给
插件 import 的 API。判断标准是「插件会不会 import 它」，不是「文件在哪个目录」。
"""

from .core import CoreAPI
from .standard import MainAppAPI

__all__ = ['CoreAPI', 'MainAppAPI']
