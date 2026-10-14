"""
路由层的共享上下文
==================

真正的实现在 `core/ctx.py` —— 路由层（Flask 线程）和事件运行时（异步循环）要碰
同一批东西，各存一份迟早对不上（尤其是那个会被重启/置空的桥实例）。

这里只做一层转发，保留原来的 `from . import ctx` 用法，免得十几个路由模块全改 import。
"""

from ..core.ctx import (  # noqa: F401  (对外就是这一组名字)
    ablocking,
    acfg,
    aemit,
    arequest,
    asend_group,
    asend_private,
    ato_server,
    bind,
    bridge,
    call,
    core,
    error,
    info,
    live_server_ids,
    logger,
    online_players,
    qq,
    qq_available,
    qq_sync,
    send_group,
    server_label,
    server_name,
    server_options,
    servers,
    warn,
)
