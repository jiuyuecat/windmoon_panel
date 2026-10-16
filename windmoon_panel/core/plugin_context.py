"""
当前正在加载的插件（线程局部）
==============================

`PluginController` 在执行插件的 init / main 钩子前后设置它。用途有两个：

1. **给注册物打归属标记**。`CoreAPI.on()` 给事件监听器、`MainAppAPI` 给页面/
   侧边栏/路由都记下归属插件，卸载时按名字一次摘干净。没有它的话，插件热重载
   后旧监听器还挂在总线上（同一件事被处理两遍）、侧边栏越堆越多。

2. **让系统组件找到插件自己的 config.json**。比如群聊控制组件要把「哪些群启用
   本功能」写回该插件的配置文件，就得知道它的目录。

单独放一个模块是为了让 `core/lplugins.py`（框架层）不必反向依赖 `api` 层。
"""

import threading

_local = threading.local()


def set_loading_plugin(name: str, directory: str = "") -> None:
    """设置当前正在加载的插件。传空串表示清空。"""
    _local.name = name or ""
    _local.directory = directory or ""


def current_plugin() -> str:
    """当前正在加载的插件名；不在任何插件加载过程中时返回空串。"""
    return getattr(_local, "name", "")


def current_plugin_dir() -> str:
    """当前正在加载的插件目录（绝对路径）；不在加载过程中时返回空串。"""
    return getattr(_local, "directory", "")


class loading_plugin:
    """上下文管理器：`with loading_plugin("qq_lottery", "/path/to/plugins/qq_lottery"): ...`"""

    def __init__(self, name: str, directory: str = ""):
        self.name = name
        self.directory = directory
        self._prev = ("", "")

    def __enter__(self):
        self._prev = (current_plugin(), current_plugin_dir())
        set_loading_plugin(self.name, self.directory)
        return self

    def __exit__(self, *exc_info):
        set_loading_plugin(*self._prev)
        return False
