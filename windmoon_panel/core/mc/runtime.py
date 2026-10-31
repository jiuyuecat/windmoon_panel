"""
事件运行时：把各功能模块挂到事件总线上
======================================

前面几个模块各自实现一件事，这个文件是它们唯一的装配点 —— `service.init()` 调一次
`install(bus)`，之后全部行为都由事件驱动。分成独立模块、集中注册，是为了
「改了哪块行为」和「哪块在跑」这两件事都有唯一答案。

    qq.group_message    sync(互通) → commands(自定义命令 → 群聊远程命令)
                        → template_triggers(图片模板) → binding(绑定/解绑/查询)
    qq.group_decrease   退群事件
    qq.group_increase   入群欢迎语
    qq.group_card/admin 群成员变了 → 清群名片判定的缓存
    mc.player_join      binding(拦截发码) → nickname(群名片)
    mc.chat/death/…     sync(推群 + 跨服广播)
    mc.server_online    群通知（明确从离线变在线时）
    mc.disconnected     群通知（与面板断开连接时）

## 优先级是干什么用的

数值小的先跑，`ev.stop()` 会拦掉后面所有的监听器。所以：

  - **互通**排最前（50）：带触发词的消息是「专门发给游戏」的，处理完就该拦住，
    不然「大厅消息 你好」还会被命令引擎当命令去匹配一遍。
  - **命令 / 模板 / 绑定 / 查询**都是 100：它们的关键词互不重叠，谁先谁后都不
    影响结果。（同一个数值时按注册顺序跑，所以这里的注册顺序就是实际执行顺序。）
  - **跨服广播**排在最后（500）：它读的是同一份事件数据，不需要跟谁抢 ——
    排最后是为了「即使推群那边抛了异常，广播照样走」。
  - **群名片**排在绑定之后（100 但注册在后）：绑定可能把人拦下，被拦的玩家不改名片。
"""

from . import binding, commands, ctx, eventlog, nickname, quit_events, sync, template_triggers

# 监听器的归属标记。mc_console 是核心功能，不存在“卸载插件”，但保留 owner
# 是为了停服时能一次摘干净，也方便排查一条事件到底被谁处理了。
OWNER = "mc_console"

PRIORITY_FIRST = 50      # 互通：带触发词的消息要抢在命令引擎前面
PRIORITY_NORMAL = 100    # 普通业务
PRIORITY_LAST = 500      # 跨服广播


async def on_server_online(ev) -> None:
    """服务器「明确从离线变在线」→ 往转发群发一条上线通知。

    首次上报（面板重启后第一次连上）不算 —— `_ev_server_state` 只在 `was_online`
    明确为 False 时才 emit，这里不用再判。
    """
    from . import service
    if not service._setting("notify_online", True):
        return
    group = service._forward_group()
    if not group:
        return
    name = str(ev.server_name or "未知服务器")
    await ctx.asend_group(group, f"✅ 服务器「{name}」已上线")


async def on_disconnected(ev) -> None:
    """会话断开（插件断线 / 心跳超时 / 被新连接顶掉）→ 往转发群发一条离线通知。

    离线通知**只有这一条路**：断开时 `bridge._mark_offline` 就把该服务器置成
    `online=False` 并 emit `mc.disconnected`，这里直接发通知即可。面板不再有
    「超过 N 秒没上报就标离线」的定时检测（2.2.0 已删除），所以不会有第二条
    路径重复报同一次离线。
    """
    from . import service
    if not service._setting("notify_offline", True):
        return
    group = service._forward_group()
    if not group:
        return
    name = str(ev.server_name or "未知服务器")
    await ctx.asend_group(group, f"⚠️ 服务器「{name}」已离线（与面板断开连接）")


def install(bus) -> int:
    """挂上所有监听器，返回挂了几条（日志里报一下）。"""
    def on(event, fn, priority=PRIORITY_NORMAL):
        bus.register(event, fn, priority=priority, owner=OWNER)

    count = 0

    # ---- QQ 群消息 ----
    on("qq.group_message", sync.on_group_message, priority=PRIORITY_FIRST)
    on("qq.group_message", commands.on_group_message, priority=PRIORITY_NORMAL)
    # 远程命令排在自定义命令后面：两边都配了同一个前缀时，自定义命令先接管。
    on("qq.group_message", commands.on_remote_message, priority=PRIORITY_NORMAL)
    # 模板关键词排在命令之后：同一个词既配了命令又配了模板时，命令先跑并 ev.stop()
    # 把它拦住 —— 出图的延迟明显比回文本高，用户配了命令说明他要的是那个文本结果。
    on("qq.group_message", template_triggers.on_group_message, priority=PRIORITY_NORMAL)
    on("qq.group_message", binding.on_group_message, priority=PRIORITY_NORMAL)
    on("qq.group_message", binding.on_unbind_message, priority=PRIORITY_NORMAL)
    on("qq.group_message", binding.on_query_message, priority=PRIORITY_NORMAL)
    count += 7

    # ---- QQ 群成员变动 ----
    on("qq.group_decrease", quit_events.on_group_decrease, priority=PRIORITY_NORMAL)
    on("qq.group_increase", quit_events.on_group_increase, priority=PRIORITY_NORMAL)
    # 名片/身份变了就把缓存作废 —— 否则「群里有没有同名」会读到旧名单（见 nickname）
    on("qq.group_card", nickname.on_group_card, priority=PRIORITY_NORMAL)
    on("qq.group_admin", nickname.on_group_admin, priority=PRIORITY_NORMAL)
    count += 4

    # ---- MC 侧 ----
    on("mc.player_join", binding.on_player_join, priority=PRIORITY_FIRST)
    on("mc.player_join", nickname.on_player_join, priority=PRIORITY_NORMAL)
    count += 2

    on("mc.chat", sync.on_chat, priority=PRIORITY_NORMAL)
    on("mc.chat", sync.on_chat_broadcast, priority=PRIORITY_LAST)
    on("mc.death", sync.on_death, priority=PRIORITY_NORMAL)
    on("mc.death", sync.on_death_broadcast, priority=PRIORITY_LAST)
    on("mc.enter", sync.on_enter, priority=PRIORITY_NORMAL)
    on("mc.enter", sync.on_enter_broadcast, priority=PRIORITY_LAST)
    on("mc.exit", sync.on_exit, priority=PRIORITY_NORMAL)
    on("mc.exit", sync.on_exit_broadcast, priority=PRIORITY_LAST)

    # ---- 业务事件日志（EasyBot 风格的 [加入]/[消息]/[死亡]/[退出] 行）----
    # 独立于互通开关：不管转不转发，事件都留痕。PRIORITY_LAST 且不 stop，
    # 纯观察者。
    on("mc.chat", eventlog.on_chat, priority=PRIORITY_LAST)
    on("mc.death", eventlog.on_death, priority=PRIORITY_LAST)
    on("mc.enter", eventlog.on_enter, priority=PRIORITY_LAST)
    on("mc.exit", eventlog.on_exit, priority=PRIORITY_LAST)
    count += 12

    # ---- 服务器上下线群通知 ----
    # 上线：`_ev_server_state` 在明确从离线变在线时 emit；离线：会话断开时 emit。
    # 都排在最后，和别的监听器不抢。
    on("mc.server_online", on_server_online, priority=PRIORITY_LAST)
    on("mc.disconnected", on_disconnected, priority=PRIORITY_LAST)
    count += 2

    return count


def uninstall(bus) -> int:
    """摘掉本模块注册的全部监听器。停服时调一次。"""
    return bus.unregister(owner=OWNER)
