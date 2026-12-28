"""
系统级异步运行时
================

面板所有异步工作共享的**一个**事件循环，跑在一条 daemon 线程上。QQ 连接、
插件的定时任务、插件的后台循环都跑在它上面。

放在系统层而不是插件里的理由：连接和定时任务是基础设施，插件不该为了用它们
各自再起一条线程、一个循环（现在 `plugins/qqbot` 和 `plugins/quiz_system`
就各起了一套）。

**只依赖标准库**，所以模块级导入是安全的 —— 它不会像第三方库那样把面板拖死。
相比之下 `websockets` 的导入被刻意推迟到 `QQConnection.start()` 里。

线程模型：
    主线程 / Flask 线程 / 插件 init()  ──┐
                                        ├─→ run_task() / call()  ──→ 循环线程
    循环线程里的插件回调             ──┘

    * 从**其他线程**同步拿结果用 `call()`
    * 在**循环线程内部**（插件回调里）必须用 `await`，用 `call()` 会死锁，
      所以 `call()` 检测到这种情况会直接抛错而不是挂住。
    * 同步重活用 `run_blocking()` 丢进线程池，有两个池：
        pool="io"     （默认）wm-blocking 线程 —— 文件 IO、SQLite、jieba 这类
        pool="render"          wm-render 线程   —— Playwright 图片渲染这类一跑
                                                  就是几秒到几十秒的慢活
      分开的理由：渲染和「进服绑定判定」共用 4 个线程时，渲染一忙判定就排不上，
      超过插件 5 秒超时被当成放行 —— 两个池互不挤占。
"""

import asyncio
import concurrent.futures
import functools
import inspect
import logging
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Callable, Optional


def _in_gevent_hub() -> bool:
    """当前线程上有没有 gevent hub（也就是「我在 gevent 的 greenlet 里」）。

    面板用 gevent 的 WSGI 服务器，但没有 monkey patch —— 所以「有没有 hub」
    是判断「这次等待会不会冻住整个面板」的唯一可靠依据。gevent 没装时返回
    False，行为与以前一致。
    """
    try:
        from gevent._hub_local import get_hub_if_exists
    except Exception:
        return False
    try:
        return get_hub_if_exists() is not None
    except Exception:
        return False


def _wait_cooperatively(future: concurrent.futures.Future, timeout: float, what: str):
    """在 gevent greenlet 里等一个 concurrent.futures.Future，**不阻塞 hub**。

    做法是每 20ms 检查一次结果，每轮之间 `gevent.sleep(0)` 把控制权交回 hub，
    让别的 greenlet（其它请求、QQ 连接的心跳）能继续跑。
    """
    import gevent

    deadline = time.monotonic() + max(0.1, float(timeout or 0.1))
    while True:
        if future.done():
            return future.result()
        if time.monotonic() >= deadline:
            future.cancel()
            raise TimeoutError(f"{what} 超时（{timeout}s）") from None
        gevent.sleep(0.02)


class _Scheduled:
    """schedule_daily / schedule_every 登记的一条定时任务（运行时内部用）。

    * stop   —— 置位表示「别再跑了」。循环每轮检查它；cancel_owner() 会置位。
    * future —— run_task() 返回的那个 Future，cancel_owner() 顺手 cancel 它，
                让正睡在 asyncio.sleep 里的任务（每日任务一睡就是几小时）立刻醒。
    * owner  —— 归属（插件名之类）。空串 = 没归属，不进登记表、不会被批量取消。
    """
    __slots__ = ("name", "owner", "stop", "future")

    def __init__(self, name: str, owner: str):
        self.name = name
        self.owner = owner
        self.stop = threading.Event()
        self.future: Optional[concurrent.futures.Future] = None


class AsyncRuntime:
    def __init__(self, log: Optional[logging.Logger] = None,
                 max_blocking_workers: int = 4, max_render_workers: int = 3):
        self.log = log
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._executor: Optional[concurrent.futures.ThreadPoolExecutor] = None
        self._render_executor: Optional[concurrent.futures.ThreadPoolExecutor] = None
        self._max_blocking_workers = max_blocking_workers
        self._max_render_workers = max_render_workers
        self._closed = False
        # 按 owner 登记的定时任务 {owner: [_Scheduled, ...]}，cancel_owner() 按它批量取消。
        # schedule_* 可能从任何线程调（插件 init 在 Flask greenlet、桥在线程池），
        # 登记表自己带一把锁，和事件循环无关。
        self._owned: dict = {}
        self._sched_lock = threading.Lock()

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    def start(self, timeout: float = 10.0) -> asyncio.AbstractEventLoop:
        """启动循环线程。幂等，重复调用返回同一个 loop。"""
        if self._thread is not None and self._thread.is_alive():
            return self._loop

        self._closed = False
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="wm-async", daemon=True)
        self._thread.start()

        if not self._ready.wait(timeout=timeout):
            raise RuntimeError("异步运行时启动超时（循环线程没能就绪）")
        return self._loop

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=self._max_blocking_workers, thread_name_prefix="wm-blocking")
        # 渲染池单独一个：Playwright 一次渲染几秒到几十秒，和 SQLite 读写挤在同一个
        # 池里时，渲染把 4 个线程占满，「进服绑定判定」这类有时限的查询就得排队，
        # 超过插件 5 秒超时 → 被当成放行。run_blocking(pool="render") 走这个池。
        self._render_executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=self._max_render_workers, thread_name_prefix="wm-render")
        # 让 run_in_executor(None, ...) 走我们自己的池，避免默认池线程数不可控
        loop.set_default_executor(self._executor)
        # 先让 loop 真的转起来再放行 start()，避免调用方拿到一个还不能投递任务的 loop
        loop.call_soon(self._ready.set)
        try:
            loop.run_forever()
        except Exception as exc:
            self._log("error", f"异步运行时异常退出: {type(exc).__name__}: {exc}")
        finally:
            try:
                pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(
                        asyncio.gather(*pending, return_exceptions=True))
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception:
                pass
            loop.close()
            # 两个池都要关：漏关的话非 daemon 的工作线程会让解释器退出时挂住
            for executor in (self._executor, self._render_executor):
                if executor:
                    executor.shutdown(wait=False)

    def shutdown(self) -> None:
        self._closed = True
        loop = self._loop
        if loop and loop.is_running():
            loop.call_soon_threadsafe(loop.stop)

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------

    @property
    def loop(self) -> asyncio.AbstractEventLoop:
        if self._loop is None:
            raise RuntimeError("异步运行时尚未启动，请先调用 start()")
        return self._loop

    @property
    def started(self) -> bool:
        return self._loop is not None and self._thread is not None and self._thread.is_alive()

    def is_loop_thread(self) -> bool:
        """当前线程是不是那个循环线程。"""
        return self._thread is not None and threading.current_thread() is self._thread

    # ------------------------------------------------------------------
    # 提交工作
    # ------------------------------------------------------------------

    def run_task(self, coro, what: str = "后台任务",
                 warn_on_return: bool = True) -> concurrent.futures.Future:
        """
        把协程丢进循环跑，**不等结果**，返回 concurrent.futures.Future。

        用于定时任务、常驻循环这类后台工作。协程里抛的异常会被记进日志 ——
        不记的话 `run_coroutine_threadsafe` 会把异常悄悄吞掉，表现为「任务莫名
        停了」，很难查。

        `warn_on_return=False` 用于一次性任务：它们干完本来就该正常返回，
        不该被当成「常驻循环意外退出」记 WARNING。
        """
        future = asyncio.run_coroutine_threadsafe(coro, self.loop)
        future.add_done_callback(
            lambda f: self._on_task_done(f, what, warn_on_return))
        return future

    def _on_task_done(self, future: concurrent.futures.Future, what: str,
                      warn_on_return: bool = True) -> None:
        if future.cancelled():
            return
        exc = future.exception()
        if exc is None:
            # 常驻任务正常返回 = 循环退出了，值得记一笔；一次性任务静默收尾。
            if warn_on_return:
                self._log("warning", f"{what} 已结束（正常返回）")
            return
        if isinstance(exc, asyncio.CancelledError):
            return
        self._log("error", f"{what} 异常退出: {type(exc).__name__}: {exc}")

    def call(self, coro, timeout: float = 10.0, what: str = "异步调用"):
        """
        从**其他线程**同步等待协程结果（Flask 的请求线程、插件的同步 init 等）。

        在循环线程里（也就是插件的事件回调里）调用会直接抛错，而不是挂死 ——
        那种情况下请改用 `await`。

        ## 为什么等待要分两种写法

        Flask 请求线程在 gevent 下**不是一个独立线程** —— gevent 的 WSGI 服务器
        把所有请求跑在同一个 OS 线程的不同 greenlet 里。在那里直接
        `future.result()` 是原生阻塞，会把整个线程连同 hub 一起占住：**其它请求
        一个都进不来**，包括同一个面板自己发的（无头浏览器回头来取模板的
        js/css 就是这种）。实测过一次试渲染把面板冻了 19.6 秒。

        所以检测到「当前线程上有 gevent hub」时改成轮询等待，每轮让出 hub，
        其它 greenlet 能继续跑。纯线程环境（普通 Flask 线程、插件 init）还是
        原生等待 —— 那里没有 hub 可让，轮询只会徒增延迟。
        """
        if self.is_loop_thread():
            raise RuntimeError(
                f"{what}: 不能在事件回调里用同步接口（会死锁），请改用 await 版本"
            )
        future = asyncio.run_coroutine_threadsafe(coro, self.loop)
        if _in_gevent_hub():
            return _wait_cooperatively(future, timeout, what)
        try:
            return future.result(timeout=timeout)
        except concurrent.futures.TimeoutError:
            future.cancel()
            raise TimeoutError(f"{what} 超时（{timeout}s）") from None

    async def run_blocking(self, fn: Callable, *args, pool: str = "io", **kwargs) -> Any:
        """
        把**同步阻塞**函数丢到线程池执行，别卡住整个事件循环。

        为什么需要它：循环是所有插件共享的，任何一个插件在回调里做同步重活
        （实测 `wordcloud_gen.collect_words()` 每条消息都要跑一次同步的
        `jieba.lcut()`），就会让**所有**插件排队等它。合并循环之后，原本只在
        qqbot 内部存在的这个问题会扩散到每个插件。

        用法：`words = await core_api.run_blocking(jieba.lcut, text)`
              `png = await core_api.run_blocking(render_html_sync, html, pool="render")`

        `pool` 选线程池（关键字参数，运行时自己消费，不会传给 fn）：
          * "io"（默认）—— wm-blocking 池，文件 IO / SQLite / CPU 小活；
          * "render"     —— wm-render 池，Playwright 渲染这类慢活。渲染一跑就是
            几秒到几十秒，和 IO 挤同一个池会把「进服绑定判定」这类有时限的查询
            挤到超时。两池互不挤占。
          注意：`pool` 是保留字，fn 自己若有名为 pool 的参数，请用
          `run_blocking(functools.partial(fn, pool=...))` 传，不要直接写关键字。

        **停机兜底**：`shutdown()` 之后线程池已经关掉，再往里投任务会抛
        `RuntimeError: cannot schedule new futures after shutdown`。但退出流程
        恰恰会触发一批「收尾型」run_blocking —— 桥断开回调里的
        `db.close_stale()`（收尾未结束会话）、`_mark_offline`（写离线标记）。
        这些丢了不是小事：离线标记没写进去，下次启动前这几台服一直是旧状态。
        所以 `self._closed` 时直接在**当前线程**同步执行 —— 此时事件循环马上
        就要停了，没有任何并发任务，同步跑既不会卡别人、也不会丢收尾。
        两个池一视同仁（渲染任务同样兜底）。
        """
        if pool not in ("io", "render"):
            raise ValueError(f"run_blocking 的 pool 只能是 'io' 或 'render'，收到 {pool!r}")
        if self._closed:
            return fn(*args, **kwargs)
        loop = asyncio.get_running_loop()
        # None = 事件循环的默认 executor，即 wm-blocking 池（_run 里 set_default_executor）
        executor = self._render_executor if pool == "render" else None
        if kwargs:
            return await loop.run_in_executor(
                executor, functools.partial(fn, *args, **kwargs))
        return await loop.run_in_executor(executor, fn, *args)

    # ------------------------------------------------------------------
    # 定时任务
    # ------------------------------------------------------------------
    #
    # `owner`（归属）是可选的关键字参数：传了的任务会登记在这个 owner 名下，之后
    # `cancel_owner(owner)` 一次把它们全取消 —— 给插件卸载 / 重载用，免得旧插件的
    # 定时任务在它已经被卸载之后还拿着旧模块的函数对象继续跑。
    # 不传 owner 的调用（面板自己的系统资源采样、统计聚合等）行为与以前完全一致：
    # 不进登记表，活到运行时关闭。

    def schedule_daily(self, hour: int, fn: Callable, minute: int = 0,
                       name: str = "每日任务", owner: str = ""
                       ) -> concurrent.futures.Future:
        """
        每天 `hour:minute` 跑一次 `fn`。`fn` 返回协程会被 await。

        用「睡到下个触发点」而不是固定 sleep(86400)，这样夏令时/系统时间被改过
        也不会越漂越远。

        `owner`：任务归属，传了可用 cancel_owner(owner) 整批取消（见上方说明）。
        """
        task = self._register(name, owner)

        async def _daily_loop():
            while not self._stopped(task):
                now = datetime.now()
                nxt = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
                if nxt <= now:
                    nxt += timedelta(days=1)
                delay = (nxt - now).total_seconds()
                self._log("info", f"{name} 将在 {nxt:%Y-%m-%d %H:%M} 执行（{delay:.0f}s 后）")
                await asyncio.sleep(delay)
                if self._stopped(task):
                    # 睡着的这一觉可能长达几小时，醒来时已经被取消 / 已经停机了
                    break
                try:
                    result = fn()
                    if inspect.isawaitable(result):
                        await result
                except Exception as exc:
                    self._log("error", f"{name} 执行出错: {type(exc).__name__}: {exc}")

        return self._launch(_daily_loop(), name, task)

    def schedule_every(self, seconds: float, fn: Callable,
                       name: str = "周期任务", run_immediately: bool = False,
                       owner: str = "") -> concurrent.futures.Future:
        """每 `seconds` 秒跑一次 `fn`。用于落盘、刷新缓存这类常驻循环。

        `owner`：任务归属，传了可用 cancel_owner(owner) 整批取消（见上方说明）。
        """
        seconds = float(seconds)
        if seconds <= 0:
            raise ValueError(f"schedule_every 的间隔必须为正数，收到 {seconds!r}")
        if seconds < 0.05:
            # 不拦截，只提醒：静默改写调用方的间隔会让「为什么没按我说的跑」变得极难查
            self._log("warning", f"{name} 的间隔 {seconds}s 过小，可能拖慢整个事件循环")
        task = self._register(name, owner)

        async def _loop():
            if not run_immediately:
                await asyncio.sleep(seconds)
            while not self._stopped(task):
                try:
                    result = fn()
                    if inspect.isawaitable(result):
                        await result
                except Exception as exc:
                    self._log("error", f"{name} 执行出错: {type(exc).__name__}: {exc}")
                await asyncio.sleep(seconds)

        return self._launch(_loop(), name, task)

    def cancel_owner(self, owner) -> int:
        """
        取消某个 owner 登记的全部定时任务（schedule_daily / schedule_every），返回取消个数。

        做两件事，缺一不可：
          1. 置位任务的 stop 事件 —— 循环每轮都看它，正在跑 fn 的那次跑完就退出；
          2. cancel 任务的 Future —— 它背后的 asyncio Task 会被取消，正睡在
             asyncio.sleep 里的任务（每日任务一睡就是几小时）立刻醒来结束，
             不用等到下一个触发点。

        没登记过 / 已经取消过的 owner 返回 0；owner 为空串永远返回 0（面板级任务
        不归任何 owner，只能靠 shutdown() 结束，和以前一样）。
        可以从任何线程调用（插件卸载发生在 Flask greenlet 里）。
        """
        owner = str(owner or "")
        if not owner:
            return 0
        with self._sched_lock:
            tasks = self._owned.pop(owner, None) or []
        # cancel 放在锁外：Future.cancel() 会同步触发它的 done 回调
        # （run_task 挂的 _on_task_done），回调里不该撞上我们正持有的锁
        for task in tasks:
            task.stop.set()
            future = task.future
            if future is not None:
                try:
                    future.cancel()
                except Exception:
                    pass
        if tasks:
            names = "、".join(t.name for t in tasks)
            self._log("info", f"已取消 {owner} 的 {len(tasks)} 个定时任务：{names}")
        return len(tasks)

    # ---- 定时任务的内部小件 ----

    def _register(self, name: str, owner) -> _Scheduled:
        """给一个即将启动的定时任务建记录；有 owner 的同时登记到登记表。"""
        task = _Scheduled(name, str(owner or ""))
        if task.owner:
            with self._sched_lock:
                self._owned.setdefault(task.owner, []).append(task)
        return task

    def _launch(self, coro, name: str, task: _Scheduled) -> concurrent.futures.Future:
        """把任务的协程投进循环，并把返回的 Future 记到任务上（cancel_owner 要用）。"""
        try:
            future = self.run_task(coro, what=name)
        except Exception:
            # 投递失败（运行时没起来 / 循环正在关）：别把一条永远没有 Future 的记录
            # 留在登记表里，否则之后 cancel_owner 会多报一个「取消」
            coro.close()
            if task.owner:
                with self._sched_lock:
                    items = self._owned.get(task.owner)
                    if items and task in items:
                        items.remove(task)
                        if not items:
                            self._owned.pop(task.owner, None)
            raise
        task.future = future
        return future

    def _stopped(self, task: _Scheduled) -> bool:
        """任务该不该停：运行时已关闭，或者被 cancel_owner() 点了名。"""
        return self._closed or task.stop.is_set()

    # ------------------------------------------------------------------

    def _log(self, level: str, message: str) -> None:
        if not self.log:
            return
        try:
            getattr(self.log, level, self.log.info)(message)
        except Exception:
            pass

    def __repr__(self) -> str:
        state = "running" if self.started else "stopped"
        return f"<AsyncRuntime {state}>"
