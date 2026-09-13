import asyncio
import typing
import json
import uuid
import logging

logger = logging.getLogger(__name__)
import websockets

async def _maybe_await(func, *args, **kwargs):
    if func is None:
        return
    res = func(*args, **kwargs)
    if asyncio.iscoroutine(res):
        await res

class WSClient:
    def __init__(
        self,
        uri: str,
        reconnect: bool = True,
        reconnect_delay: float = 5.0,
        heartbeat: typing.Optional[float] = None,
        token: typing.Optional[str] = None,
    ):
        self.uri = uri
        self.reconnect = reconnect
        self.reconnect_delay = reconnect_delay
        self.heartbeat = heartbeat
        self.token = token
        self.ws: typing.Optional[websockets.WebSocketClientProtocol] = None
        self._stop = False
        self._recv_task: typing.Optional[asyncio.Task] = None
        self._hb_task: typing.Optional[asyncio.Task] = None
        self.on_open = None
        self.on_message = None
        self.on_close = None
        self.on_error = None

    async def _connect(self):
        extra_headers = {}
        if self.token:
            extra_headers["Authorization"] = f"Bearer {self.token}"
        return await websockets.connect(self.uri, additional_headers=extra_headers if extra_headers else None)

    async def _recv_loop(self):
        try:
            async for message in self.ws:
                # 单条消息处理异常不应拖垮整条连接（否则会触发重连），就地捕获记录后继续
                try:
                    await _maybe_await(self.on_message, message)
                except Exception as exc:
                    logger.error(f"on_message 处理异常: {exc}", exc_info=True)
        except websockets.ConnectionClosed:
            return
        except Exception as exc:
            await _maybe_await(self.on_error, exc)

    async def _heartbeat_loop(self):
        try:
            while not self._stop and self.ws and self.heartbeat:
                try:
                    await self.ws.ping()
                except Exception as exc:
                    await _maybe_await(self.on_error, exc)
                    return
                await asyncio.sleep(self.heartbeat)
        except asyncio.CancelledError:
            return

    def _is_closed(self):
        """检查连接是否已关闭，兼容不同版本的 websockets"""
        if not self.ws:
            return True
        if hasattr(self.ws, 'closed'):
            return self.ws.closed
        if hasattr(self.ws, 'state'):
            from websockets.protocol import State
            return self.ws.state == State.CLOSED
        return True

    async def send(self, message: typing.Union[str, bytes, dict]):
        if not self.ws or self._is_closed():
            raise RuntimeError("WebSocket is not connected")
        if isinstance(message, dict):
            message = json.dumps(message, ensure_ascii=False)
        await self.ws.send(message)

    async def close(self):
        self._stop = True
        if self._hb_task:
            self._hb_task.cancel()
        if self._recv_task:
            self._recv_task.cancel()
        if self.ws and not self._is_closed():
            await self.ws.close()

    async def run_forever(self):
        while not self._stop:
            try:
                self.ws = await self._connect()
                await _maybe_await(self.on_open)
                self._recv_task = asyncio.create_task(self._recv_loop())
                if self.heartbeat:
                    self._hb_task = asyncio.create_task(self._heartbeat_loop())
                await self._recv_task
            except Exception as exc:
                await _maybe_await(self.on_error, exc)
            finally:
                if self.ws:
                    try:
                        await _maybe_await(self.on_close)
                        if not self._is_closed():
                            await self.ws.close()
                    except Exception:
                        pass
                self.ws = None
            if not self.reconnect or self._stop:
                break
            await asyncio.sleep(self.reconnect_delay)