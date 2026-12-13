# -*- coding: utf-8 -*-
"""SSE 广播器（面板 → 浏览器推送）。

**为什么需要它**：浏览器侧原来全是 HTTP 轮询（仪表盘 1 秒、MC 服务器页 10 秒、
性能页 5 秒、日志页 2 秒……）。HTTP 的请求-响应模式下服务端没法主动送数据，
延迟就是「两次轮询之间的空窗」。SSE（Server-Sent Events）是一条长连接，
面板随时往里写事件，浏览器 `EventSource` 收到即刷新 —— 延迟变成「事件发生
到下个 200ms 采样点」。

**线程模型**（重要）：面板的 WSGI 跑在 gevent 上且**没有打 monkey patch**，
每个 SSE 连接是一个 greenlet。greenlet 里绝不能做阻塞调用（会卡死整个
WSGI 服务），所以：

- `notify()` 用 `queue.Queue` 无关的**覆盖式**模型 —— 调用方（任意线程，
  包括 asyncio 循环线程和日志线程）只做「写 dict + set Event」，全程非阻塞；
- 消费端（`drain()` / `wait()`）在 greenlet 里，`Event.wait(timeout)` 由
  gevent 接管（Event 底层在 gevent 环境下被替换，或退化为带超时的轮询 sleep），
  不会卡住其它 greenlet。

**覆盖式语义**：同一个 topic 的旧 payload 会被新 payload 覆盖，消费者拿到
的永远是「当前最新」。对周期采样数据（系统资源 / 服务器状态）天然正确；
对「有新日志」「命令有新输出」这类信号也正确 —— 信号丢了没关系，页面还有
低频兜底信号，且拉取接口本身是增量的（seq / after_id）。

**topics 与权限**：浏览器按 topic 订阅（`/api/stream?topics=sys,mc-state`）。
`log` 只服务管理员的面板日志页；`mc-state / perf / console-out / feedback`
3.13.17 起按「系统权限」里对应的页面放行（MC 页面可以授权给普通用户），
过滤逻辑在 `main.py` 的 `_allowed_sse_topics()`。`sys` 所有登录用户可订。
"""
import threading

#: 允许订阅的 topic 全集（/api/stream 里做白名单过滤）
TOPICS = ('sys', 'mc-state', 'perf', 'log', 'console-out', 'feedback')

#: 曾经的管理员专属 topics。3.13.17 起 mc-state / perf / console-out / feedback
#: 改为按页面权限放行，log 仍只给管理员 —— 实际判断在 main.py 的
#: SSE_TOPIC_PAGES / _allowed_sse_topics()，这里保留清单供参考。
ADMIN_TOPICS = ('mc-state', 'perf', 'log', 'console-out', 'feedback')


class _Client:
    """一个 SSE 连接的收件箱。notify 全程非阻塞；drain 在 greenlet 里调。"""

    def __init__(self, topics):
        self.topics = frozenset(topics)
        self._lock = threading.Lock()
        self._latest = {}      # topic -> payload（覆盖式）
        self._event = threading.Event()

    def notify(self, topic, payload):
        if topic not in self.topics:
            return
        with self._lock:
            self._latest[topic] = payload or {}
        self._event.set()

    def drain(self):
        """取走所有待推的 (topic, payload)，同 topic 只保留最新一份。"""
        with self._lock:
            items = sorted(self._latest.items())
            self._latest = {}
        self._event.clear()
        return items

    def wait(self, timeout):
        return self._event.wait(timeout)


class _Hub:
    def __init__(self):
        self._lock = threading.Lock()
        self._clients = []

    def register(self, topics) -> _Client:
        client = _Client(topics)
        with self._lock:
            self._clients.append(client)
        return client

    def unregister(self, client) -> None:
        with self._lock:
            try:
                self._clients.remove(client)
            except ValueError:
                pass

    def notify(self, topic: str, payload: dict = None) -> None:
        """把一条更新广播给所有订阅了该 topic 的连接。

        任何线程都可以调（asyncio 循环线程 / 日志线程 / Flask greenlet）——
        全程只做「写 dict + set Event」，不阻塞。
        """
        with self._lock:
            clients = list(self._clients)
        for c in clients:
            c.notify(topic, payload)

    def client_count(self) -> int:
        with self._lock:
            return len(self._clients)


#: 模块级单例。main.py 的 /api/stream、EventBus 的 watcher、日志 handler、
#: db.add_console 的广播点都用它。
hub = _Hub()


def install_event_forwarder(bus) -> None:
    """把 EventBus 上与页面数据相关的事件转成 SSE 更新。

    挂在 `bus.watch()`（emit 的旁观者钩子）上，任何线程调用都安全。
    影响 MC 服务器页/仪表盘的事件（含玩家进退服）→ `mc-state`，
    游戏内反馈工单的新增与转发结果更新 → `feedback`。
    页面收到信号后拉取对应接口，SSE 不携带业务数据。
    """
    _STATE_EVENTS = ('mc.connected', 'mc.disconnected', 'mc.server_state',
                     'mc.server_online', 'mc.enter', 'mc.exit')

    def _on_event(event_name, data):
        if event_name in _STATE_EVENTS:
            hub.notify('mc-state', {'event': event_name})
        elif event_name == 'mc.ticket_changed':
            hub.notify('feedback', {'event': event_name})

    bus.watch(_on_event)
