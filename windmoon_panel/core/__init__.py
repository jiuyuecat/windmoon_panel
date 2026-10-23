"""Windmoon Panel 认证核心模块"""

__all__ = ['AuthManager', 'InviteManager']


def __getattr__(name):
    """按需导入，不在包初始化时就拉进 yaml/werkzeug。

    `core.bootstrap` 要在依赖装好之前就能被 import（它就是来装依赖的），
    所以这个包的 __init__ 不能碰第三方包 —— 一旦这里 `from .auth import ...`，
    全新机器上第一次 `python main.py` 会直接 ImportError，自举根本没机会跑。
    """
    if name == 'AuthManager':
        from .auth import AuthManager
        return AuthManager
    if name == 'InviteManager':
        from .invite import InviteManager
        return InviteManager
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
