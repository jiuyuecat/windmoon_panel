"""
随机数
======

`.随机数` —— 抽一个 1-100 的数字。

从 plugins/qqbot 拆出来的最小功能插件，可以当作新功能插件的样板：
    - init() 里注册事件监听与群聊控制页面
    - 用 core_api.qq 发消息（系统层的 QQ 连接）
    - 用 core_api.group_control 判断本群有没有启用
"""

import random

_core = None
_log = None

# 群聊控制用的 feature 标识。写进 config.json 的 group_control 段，也用在这里。
FEATURE = "random"

COMMAND = ".随机数"


def init(api_obj, core_api_obj):
    global _core, _log
    _core = core_api_obj
    _log = api_obj.get_Logger()

    # 一行注册「群聊控制」页面：面板侧边栏会出现「随机数群聊控制」，
    # 页面上可以拉群列表 → 勾选 → 保存。白名单语义，空 = 所有群都不生效。
    core_api_obj.register_group_control(
        FEATURE, "随机数", "选择哪些群启用 .随机数", "fa-dice"
    )

    @core_api_obj.on("qq.group_message")
    async def on_group_message(ev):
        if not ev.is_command(COMMAND):
            return
        # 白名单：没勾这个群就不响应。刻意**静默忽略**而不是回一句「本群未开启」——
        # 白名单默认是空的，如果每个群每条命令都回一句，机器人会到处刷屏。
        if not core_api_obj.group_control.is_enabled(FEATURE, ev.gid):
            return
        num = random.randint(1, 100)
        await core_api_obj.qq.send_group_msg(ev.gid, f"[CQ:at,qq={ev.uid}] 你抽到了数字: {num}")


def main(api, core_api):
    pass


def unload():
    # 事件监听器由框架按插件归属自动摘除（见 PluginController.unload_plugin），
    # 这里不需要手动取消订阅。
    pass
