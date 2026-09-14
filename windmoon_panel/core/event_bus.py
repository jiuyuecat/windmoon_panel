"""
事件总线
========

面板级的事件分发。系统层（QQ 连接等）负责 `emit()`，插件通过
`core_api.on()` 订阅。

面板原本另有一套 `register_event_listener` / `trigger_event`，已在 v2.1.0 删除。
删它不是「过时」，是它**从来就是个空壳**：有定义、有文档、有示例，但全代码库
零调用 —— 没有任何地方触发过任何事件，也没有任何插件注册过监听器。它有三个
致命的欠缺，正是这套新的要补上的：

1. **异步**。旧接口是同步 for 循环直接调用监听器，而插件的处理函数都是
   `async def`。同步调用一个协程函数只会拿到一个没被 await 的 coroutine 对象，
   函数体根本不执行 —— 不报错、不崩溃，插件静默装死，只在日志里留一条
   RuntimeWarning。拆分后所有功能插件都靠事件驱动，这个必须支持。

2. **短路**。旧接口没有「我处理了，后面的别管了」这个语义。违禁词检测命中后
   必须拦掉复读机、语录采集、指令分发 —— 现在靠 `main.py` 里一个 `return`
   实现，事件化之后要靠 `event.stop()`。

3. **按插件归属注销**。插件热重载时旧监听器必须自动摘掉，否则同一件事会被
   处理两遍（彩票消息计数翻倍这类不会报错、只会悄悄写坏数据的 bug）。
"""

import inspect
import logging
import threading
from typing import Any, Callable, Dict, List, Optional


# 默认优先级：数值越小越先执行。系统层自己的监听器排在插件前面。
PRIORITY_SYSTEM = 0
PRIORITY_HIGH = 50
PRIORITY_NORMAL = 100
PRIORITY_LOW = 500


class Event:
    """
    事件对象，传给监听器。

        async def on_group_message(ev):
            if ev.text == ".赞我":
                await ev.conn.send_group_msg(ev.gid, "...")

    数据字段通过属性读取（`ev.gid`），也随时可以用 `ev.data` 拿到整个 dict。

    拦截：调用 `ev.stop()` 之后，**优先级更低**的监听器不再执行。优先级更高的
    已经跑完了，拦不住 —— 所以「违禁词检测」这类拦截器要给它一个靠前的优先级。
    """

    def __init__(self, name: str, data: Dict[str, Any]):
        self.name = name
        self.data = data
        self._stopped = False
        self.handled_by: List[str] = []   # 记录已执行过的监听器归属，便于排查

    @property
    def stopped(self) -> bool:
        return self._stopped

    def stop(self) -> None:
        """拦截后续（优先级更低的）监听器。"""
        self._stopped = True

    def is_command(self, command: str) -> bool:
        """
        这条消息是不是指定命令？

        比 `ev.cmd == ".封禁"` 靠谱：`ev.cmd` 是**整条消息**（`.封禁 is_xiaoliang`），
        带参数的命令用等号比对永远匹配不上 —— 而那种「只有不带参数时才生效」的
        bug 特别隐蔽，因为随手一测刚好是对的。

        比较的是消息的第一个词，所以 `.封禁 玩家名` 认、`.封禁abc` 不认。
        大小写不敏感（`ev.cmd` 已经是大写形式，传进来的 `command` 也会被转成大写）。

        不是消息类事件（没有 cmd 字段）时返回 False。
        """
        cmd = self.data.get("cmd") if isinstance(self.data, dict) else None
        if not cmd:
            return False
        return str(cmd).split(maxsplit=1)[0] == str(command).upper()

    def __getattr__(self, item: str):
        # 只在常规属性查找失败时触发。__init__ 期间访问未赋值的成员也会走到这里，
        # 所以必须用 __dict__ 判断 data 是否就绪，否则会无限递归。
        if item.startswith("_"):
            raise AttributeError(item)
        data = self.__dict__.get("data")
        if not isinstance(data, dict):
            raise AttributeError(item)
        try:
            return data[item]
        except KeyError:
            raise AttributeError(
                f"事件 {self.name!r} 没有字段 {item!r}（可用字段: {sorted(data)}）"
            ) from None

    def __repr__(self) -> str:
        return f"<Event {self.name} stopped={self._stopped} data={self.data!r}>"


class _Listener:
    __slots__ = ("fn", "priority", "owner", "is_async")

    def __init__(self, fn: Callable, priority: int, owner: str):
        self.fn = fn
        self.priority = priority
        self.owner = owner
        self.is_async = inspect.iscoroutinefunction(fn)

    def __repr__(self) -> str:
        owner = f", owner={self.owner!r}" if self.owner else ""
        return f"<Listener {getattr(self.fn, '__name__', self.fn)!r} priority={self.priority}{owner}>"


class EventBus:
    """事件总线。所有方法线程安全。"""

    def __init__(self, log: Optional[logging.Logger] = None):
        self._listeners: Dict[str, List[_Listener]] = {}
        self._lock = threading.RLock()
        self.log = log

    # ------------------------------------------------------------------
    # 注册 / 注销
    # ------------------------------------------------------------------

    def register(self, event_name: str, fn: Callable,
                 priority: int = PRIORITY_NORMAL, owner: str = "") -> None:
        """
        订阅事件。同一个函数重复订阅同一事件会**原地替换**而不是叠加 ——
        插件重载后重新注册不应该让旧的一份还留在列表里。
        """
        with self._lock:
            listeners = self._listeners.setdefault(event_name, [])
            for idx, item in enumerate(listeners):
                if item.fn is fn:
                    listeners[idx] = _Listener(fn, priority, owner)
                    break
            else:
                listeners.append(_Listener(fn, priority, owner))
            # 稳定的优先级排序：同优先级保持注册先后
            listeners.sort(key=lambda l: l.priority)

    def unregister(self, fn: Optional[Callable] = None, owner: Optional[str] = None,
                   event_name: Optional[str] = None) -> int:
        """
        摘除监听器，返回摘掉的个数。三种用法可组合：

        - `unregister(owner="qq_lottery")`  —— 插件卸载时清掉它注册的全部监听器
        - `unregister(fn=handler)`          —— 摘掉某一个函数
        - `unregister(event_name="qq.group_message")` —— 清空某个事件
        """
        removed = 0
        with self._lock:
            names = [event_name] if event_name else list(self._listeners)
            for name in names:
                listeners = self._listeners.get(name)
                if not listeners:
                    continue
                keep = []
                for item in listeners:
                    if (fn is not None and item.fn is fn) or \
                       (owner is not None and item.owner == owner):
                        removed += 1
                        continue
                    keep.append(item)
                if keep:
                    self._listeners[name] = keep
                else:
                    del self._listeners[name]
        return removed

    def clear(self) -> None:
        with self._lock:
            self._listeners.clear()

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------

    def listeners_of(self, event_name: str) -> List[_Listener]:
        with self._lock:
            return list(self._listeners.get(event_name, []))

    def event_names(self) -> List[str]:
        with self._lock:
            return list(self._listeners)

    def has_listeners(self, event_name: str) -> bool:
        with self._lock:
            return bool(self._listeners.get(event_name))

    # ------------------------------------------------------------------
    # 派发
    # ------------------------------------------------------------------

    async def emit(self, event_name: str, **data) -> Event:
        """
        广播事件，返回事件对象（可据此判断是否被 `stop()` 拦截）。

        三条保证：
        1. **异步监听器真的会被 await** —— 这是整件事的起点。
        2. **一个监听器抛错不影响其他** —— 只记日志，继续派发。否则一个插件的
           bug 会把整条消息链上所有插件一起打断。
        3. **串行且按优先级** —— 不并发，因为并发就丢了「违禁词先跑并拦下后面」
           的顺序保证。所以 `on()` 回调里**不许有同步重活**，重活请用
           `core_api.run_blocking()` 丢线程池，否则会卡住整个面板的异步运行时。
        """
        event = Event(event_name, data)
        # 先快照：派发期间插件卸载/重载会改这个列表，遍历快照才安全
        listeners = self.listeners_of(event_name)
        if not listeners:
            return event

        for listener in listeners:
            if event.stopped:
                break
            if listener.owner:
                event.handled_by.append(listener.owner)
            try:
                result = listener.fn(event)
                if inspect.isawaitable(result):
                    await result
            except Exception as exc:
                self._log_error(event_name, listener, exc)
        return event

    def _log_error(self, event_name: str, listener: _Listener, exc: BaseException) -> None:
        if not self.log:
            return
        name = getattr(listener.fn, "__name__", repr(listener.fn))
        who = f"{listener.owner}." if listener.owner else ""
        try:
            self.log.error(
                f"事件监听器出错 ({event_name} <- {who}{name}): "
                f"{type(exc).__name__}: {exc}"
            )
        except Exception:
            pass

    def __repr__(self) -> str:
        with self._lock:
            return f"<EventBus {[(n, len(l)) for n, l in self._listeners.items()]}>"
