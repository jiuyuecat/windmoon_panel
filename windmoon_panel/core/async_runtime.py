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
"""

import asyncio
import concurrent.futures
import functools
import inspect
import logging
import threading
from datetime import datetime, timedelta
from typing import Any, Callable, Optional


class AsyncRuntime:
    def __init__(self, log: Optional[logging.Logger] = None,
                 max_blocking_workers: int = 4):
        self.log = log
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._executor: Optional[concurrent.futures.ThreadPoolExecutor] = None
        self._max_blocking_workers = max_blocking_workers
        self._closed = False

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
            if self._executor:
                self._executor.shutdown(wait=False)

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

    def run_task(self, coro, what: str = "后台任务") -> concurrent.futures.Future:
        """
        把协程丢进循环跑，**不等结果**，返回 concurrent.futures.Future。

        用于定时任务、常驻循环这类后台工作。协程里抛的异常会被记进日志 ——
        不记的话 `run_coroutine_threadsafe` 会把异常悄悄吞掉，表现为「任务莫名
        停了」，很难查。
        """
        future = asyncio.run_coroutine_threadsafe(coro, self.loop)
        future.add_done_callback(lambda f: self._on_task_done(f, what))
        return future

    def _on_task_done(self, future: concurrent.futures.Future, what: str) -> None:
        if future.cancelled():
            return
        exc = future.exception()
        if exc is None:
            # 常驻任务正常返回 = 循环退出了，值得记一笔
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
        """
        if self.is_loop_thread():
            raise RuntimeError(
                f"{what}: 不能在事件回调里用同步接口（会死锁），请改用 await 版本"
            )
        future = asyncio.run_coroutine_threadsafe(coro, self.loop)
        try:
            return future.result(timeout=timeout)
        except concurrent.futures.TimeoutError:
            future.cancel()
            raise TimeoutError(f"{what} 超时（{timeout}s）") from None

    async def run_blocking(self, fn: Callable, *args, **kwargs) -> Any:
        """
        把**同步阻塞**函数丢到线程池执行，别卡住整个事件循环。

        为什么需要它：循环是所有插件共享的，任何一个插件在回调里做同步重活
        （实测 `wordcloud_gen.collect_words()` 每条消息都要跑一次同步的
        `jieba.lcut()`），就会让**所有**插件排队等它。合并循环之后，原本只在
        qqbot 内部存在的这个问题会扩散到每个插件。

        用法：`words = await core_api.run_blocking(jieba.lcut, text)`
        """
        loop = asyncio.get_running_loop()
        if kwargs:
            return await loop.run_in_executor(None, functools.partial(fn, *args, **kwargs))
        return await loop.run_in_executor(None, fn, *args)

    # ------------------------------------------------------------------
    # 定时任务
    # ------------------------------------------------------------------

    def schedule_daily(self, hour: int, fn: Callable, minute: int = 0,
                       name: str = "每日任务") -> concurrent.futures.Future:
        """
        每天 `hour:minute` 跑一次 `fn`。`fn` 返回协程会被 await。

        用「睡到下个触发点」而不是固定 sleep(86400)，这样夏令时/系统时间被改过
        也不会越漂越远。
        """
        async def _daily_loop():
            while not self._closed:
                now = datetime.now()
                nxt = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
                if nxt <= now:
                    nxt += timedelta(days=1)
                delay = (nxt - now).total_seconds()
                self._log("info", f"{name} 将在 {nxt:%Y-%m-%d %H:%M} 执行（{delay:.0f}s 后）")
                await asyncio.sleep(delay)
                try:
                    result = fn()
                    if inspect.isawaitable(result):
                        await result
                except Exception as exc:
                    self._log("error", f"{name} 执行出错: {type(exc).__name__}: {exc}")

        return self.run_task(_daily_loop(), what=name)

    def schedule_every(self, seconds: float, fn: Callable,
                       name: str = "周期任务", run_immediately: bool = False
                       ) -> concurrent.futures.Future:
        """每 `seconds` 秒跑一次 `fn`。用于落盘、刷新缓存这类常驻循环。"""
        seconds = float(seconds)
        if seconds <= 0:
            raise ValueError(f"schedule_every 的间隔必须为正数，收到 {seconds!r}")
        if seconds < 0.05:
            # 不拦截，只提醒：静默改写调用方的间隔会让「为什么没按我说的跑」变得极难查
            self._log("warning", f"{name} 的间隔 {seconds}s 过小，可能拖慢整个事件循环")

        async def _loop():
            if not run_immediately:
                await asyncio.sleep(seconds)
            while not self._closed:
                try:
                    result = fn()
                    if inspect.isawaitable(result):
                        await result
                except Exception as exc:
                    self._log("error", f"{name} 执行出错: {type(exc).__name__}: {exc}")
                await asyncio.sleep(seconds)

        return self.run_task(_loop(), what=name)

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
