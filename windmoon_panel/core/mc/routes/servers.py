"""
「MC 服务器」页的接口
====================

服务器清单、密钥、工单、转发设置 —— 都是这个模块最早的功能，页面在
`web/page.py`，实现放在 `service.py`：那里有 `_bridge`、`_setting`、
`_forward_ticket` 这些和模块生命周期绑在一起的东西。所以这里只做一件事：
把 `service` 里的视图函数列进注册表。

`routes()` 是个函数而不是模块级常量：`service` 会 import `routes`，模块顶层再去
import `service` 就是循环导入。注册发生在 `service.init()` 里，那时 service
早就加载完了。
"""


def routes():
    from .. import service
    return [
        (service.api_state, "/api/mc/admin/state", ["GET"]),
        (service.api_live, "/api/mc/admin/live", ["GET"]),
        (service.api_server_add, "/api/mc/admin/server/add", ["POST"]),
        (service.api_server_update, "/api/mc/admin/server/update", ["POST"]),
        (service.api_server_delete, "/api/mc/admin/server/delete", ["POST"]),
        (service.api_tickets, "/api/mc/admin/tickets", ["GET"]),
        (service.api_ticket_update, "/api/mc/admin/ticket/update", ["POST"]),
        (service.api_ticket_delete, "/api/mc/admin/ticket/delete", ["POST"]),
        (service.api_ticket_forward, "/api/mc/admin/ticket/forward", ["POST"]),
        (service.api_tickets_clear, "/api/mc/admin/ticket/clear", ["POST"]),
        (service.api_settings_get, "/api/mc/admin/settings", ["GET"]),
        (service.api_settings_save, "/api/mc/admin/settings", ["POST"]),
        (service.api_bridge_settings, "/api/mc/admin/bridge/settings", ["GET"]),
        (service.api_bridge_players, "/api/mc/admin/bridge/players", ["GET"]),
    ]
