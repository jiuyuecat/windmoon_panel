"""
业务事件日志
============

把「服务器里正在发生什么」按 EasyBot 控制台的样式打进面板日志：

    [加入][大厅] Steve
    [消息][大厅] <Steve> 有人有牛奶吗
    [死亡][大厅] Cary-Texas burned to death
    [退出][大厅] Soul_emissary

挂在统一日志门面（ctx.info）上 → 控制台 / 日志文件 / 「实时日志」页三处都有。

只做记录，不做任何转发判断 —— 同步开关、触发词、违禁词都拦不住它：
日志的意义就是「不管转不转发，事件都留痕」。
"""

from . import ctx


def _server(sid) -> str:
    """事件里的 server_id → 服务器名。拿不到名字就把 id 原样摆出来。"""
    try:
        return str(ctx.server_label(str(sid or "")) or sid or "?")
    except Exception:
        return str(sid or "?")


def _field(ev, *keys) -> str:
    data = ev.data or {}
    for k in keys:
        value = str(data.get(k) or "").strip()
        if value:
            return value
    return ""


async def on_chat(ev) -> None:
    name = _field(ev, "name") or "?"
    content = _field(ev, "message", "raw_text")
    if content:
        ctx.info(f"{{blue}}[消息]{{/}}[{_server(ev.server_id)}] <{{blue}}{name}{{/}}> {content}")


async def on_death(ev) -> None:
    content = _field(ev, "message", "raw_text")
    if content:
        ctx.info(f"{{blue}}[死亡]{{/}}[{_server(ev.server_id)}] {content}")


async def on_enter(ev) -> None:
    ctx.info(f"{{blue}}[加入]{{/}}[{_server(ev.server_id)}] "
             f"{{blue}}{_field(ev, 'name') or '?'}{{/}}")


async def on_exit(ev) -> None:
    ctx.info(f"{{blue}}[退出]{{/}}[{_server(ev.server_id)}] "
             f"{{blue}}{_field(ev, 'name') or '?'}{{/}}")
