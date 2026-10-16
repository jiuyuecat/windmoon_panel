"""
「MC 服务器」页的接口
====================

服务器清单、密钥、工单、转发设置 —— 都是这个插件最早的功能，页面在
`web/page.py`，实现原来就写在 `main.py` 里。

这轮把接口注册收敛到 `routes/` 下（新增页面时不用再改 main.py），但**实现仍留在
main.py**：那里有 `_bridge`、`_setting`、`_forward_ticket` 这些和插件生命周期绑在
一起的东西，搬过来只会多一层转手。所以这里只做一件事：把 main 里的视图函数
列进注册表。

`routes()` 是个函数而不是模块级常量：`main` 会 import `routes`，模块顶层再去
import `main` 就是循环导入。注册发生在 init() 里，那时 main 早就加载完了。
"""


def routes():
    from .. import main
    return [
        (main.api_state, "/api/mc/admin/state", ["GET"]),
        (main.api_server_add, "/api/mc/admin/server/add", ["POST"]),
        (main.api_server_update, "/api/mc/admin/server/update", ["POST"]),
        (main.api_server_delete, "/api/mc/admin/server/delete", ["POST"]),
        (main.api_tickets, "/api/mc/admin/tickets", ["GET"]),
        (main.api_ticket_update, "/api/mc/admin/ticket/update", ["POST"]),
        (main.api_ticket_delete, "/api/mc/admin/ticket/delete", ["POST"]),
        (main.api_ticket_forward, "/api/mc/admin/ticket/forward", ["POST"]),
        (main.api_tickets_clear, "/api/mc/admin/ticket/clear", ["POST"]),
        (main.api_settings_save, "/api/mc/admin/settings", ["POST"]),
        (main.api_bridge_restart, "/api/mc/admin/bridge/restart", ["POST"]),
        (main.api_bridge_players, "/api/mc/admin/bridge/players", ["GET"]),
    ]
