"""
MC 双向桥（面板侧服务端）
=========================

一条 WebSocket 顶掉原来的一问一答 HTTP：MC 服务器上的 WindmoonBridge 从这里
接命令、往这里推事件，面板随时能主动找某一台服务器干活（跑命令、查变量、踢人）。

跑在系统 `AsyncRuntime` 的**那一个** asyncio 循环上，自己不建循环、不建线程 ——
和 QQ 连接同一套规矩。`websockets` 依旧是延迟导入（写在 `start()` 里），
因为面板会因为「某个库没装」而在导入期直接起不来，那是拿不到的排查体验：
你连 UI 都打不开，只能上服务器翻日志。这个坑本仓库已经踩过一次。

    MC 插件 ──ws──> 本模块（服务端）
                      │
                      ├─ 事件（进服/聊天/死亡/状态…） → bus.emit("mc.*")
                      └─ 面板要下发东西时，从会话表里按 server_id 找连接

**会话与线程**：`sessions` 字典只在循环线程里改（`_handle` 里），但 Flask 线程
会读它（页面上的「在线玩家」「下发命令」）。所以：
  * 读靠 `snapshot()`（复制一份出去，别把内部字典交出去）；
  * 跨线程发消息靠 `run_task()` 把协程投回循环，绝不在 Flask 线程里碰 websocket。
"""

import asyncio
import concurrent.futures
import json
import time
from typing import Any, Dict, List, Optional

from . import protocol as P
from . import settings

#: 握手阶段最多等多久（秒）。MC 插件连上后要发 Identify，不发就断。
HANDSHAKE_TIMEOUT = 15.0
#: 一次跨服请求（跑命令、查变量）默认等多久
REQUEST_TIMEOUT = 15.0

# 默认端口。**和面板网页端口（`config/config.yaml` 的 `server.port`，默认 56789）
# 不是一回事** —— 网页那个是 Flask，不认 WebSocket 升级。桥单独占一个端口，
# 插件侧的 `bridge.url` 直接指向它，不需要「网页地址 + 桥端口」拼两段。
# 换这个值要同步的地方：本文件、`service._bridge_port()`、`settings.py` 的
# DEFAULTS、`web/page.py` 里输入框的占位与 JS 兜底、`tools/mc_fake_client.py`，
# 以及 `config.json` 那段已废弃的字段说明（只为读起来一致）。
# 真实生效的值存在 `data/mc/mc_core.db`（键 bridge），面板「玩家反馈 → 桥接参数」可改。
DEFAULT_PORT = 24770
DEFAULT_INTERVAL = 30


class Session:
    """一台 MC 服务器的连接。字段只在循环线程里改。"""

    def __init__(self, server_id: str, server_name: str, ws):
        self.server_id = server_id
        self.server_name = server_name
        self.ws = ws
        self.last_seen = time.time()
        self.plugin_version = ""
        #: callback_id -> Future，等 MC 插件回帧
        self.pending: Dict[str, asyncio.Future] = {}
        self.identified = False
        #: 会话已经被清理过。`_close_session` 可能被三条路调用（新连接顶掉、
        #: 心跳超时、连接自然断开），靠这个标记保证清理与广播只发生一次。
        self.closed = False

    def touch(self) -> None:
        self.last_seen = time.time()

    def seconds_since_seen(self) -> float:
        return time.time() - self.last_seen

    def describe(self) -> dict:
        """给页面看的快照（跨线程只读，别在这里碰 ws）。"""
        return {
            "server_id": self.server_id,
            "server_name": self.server_name,
            "plugin_version": self.plugin_version,
            "last_seen": int(self.last_seen),
        }


class BridgeServer:
    """
    面板侧的 WS 服务端。生命周期跟着 mc_console 走：

        bridge = BridgeServer(runtime, bus, logger)
        bridge.start()      # service.start_bridge() 里
        bridge.stop()       # service.stop() 里

    启停都是幂等的 —— 停服再起时 `init` 会再跑一遍，不能因为「已经起过」就炸。
    """

    def __init__(self, runtime, bus, log, *, host: str = "0.0.0.0",
                 port: int = DEFAULT_PORT, path: str = "/mc/bridge"):
        self.runtime = runtime
        self.bus = bus
        self.log = log
        self.host = host
        self.port = port
        self.path = path if path.startswith("/") else "/" + path

        self._server = None          # websockets 的 Server 对象
        self._loop = None
        self._sessions: Dict[str, Session] = {}     # server_id -> Session
        self._by_conn: Dict[Any, Session] = {}      # ws -> Session（断开时反查用）
        self._reaper = None          # 心跳超时清理任务
        self._starting = False
        self._last_error = ""

        # 会话表被两个线程碰：循环线程写，Flask 线程读。字典本身在 CPython 里
        # 单次读写在 GIL 下是原子的，但「遍历时另一线程插入」会抛 RuntimeError，
        # 所以对外一律给快照（`sessions()`），遍历也在副本上做。

    # ==================================================================
    # 生命周期
    # ==================================================================

    def _deliver(self, coro, what: str) -> None:
        """把协程投回循环。投不进去就**显式 close 掉** —— 丢着不管它会以
        「coroutine was never awaited」的形式冒到日志里，看着像是桥本身出了事，
        其实是投递这一步就没成。"""
        try:
            self.runtime.run_task(coro, what=what)
        except Exception:
            coro.close()
            raise

    def start(self) -> bool:
        """起服务端。返回是否成功（失败只记日志，不能让插件加载失败）。"""
        # 面板刚启动，桥上没有任何会话 —— 把上次运行留下的 connected_since
        # 全部清掉。不清的话没重连的服务器会显示「已连接 6小时」这种旧值
        # （那是上一次运行时的连接时长，跟现在没关系）。
        try:
            from . import store
            for s in store.list_servers():
                if s.get("connected_since"):
                    store.update_server(s.get("id"), connected_since=None)
        except Exception as exc:
            self._warn(f"清理上次的连接计时失败: {exc}")
        if self._server is not None or self._starting:
            return True
        self._starting = True
        try:
            self._deliver(self._serve(), "MC桥接服务端")
            return True
        except Exception as exc:
            self._starting = False
            self._last_error = f"{type(exc).__name__}: {exc}"
            self._warn(f"MC 桥接启动失败: {self._last_error}")
            return False

    async def _serve(self) -> None:
        # 延迟导入：装不上 websockets 时面板照常起，只是没有 MC 桥
        try:
            from websockets.asyncio.server import serve
        except Exception as exc:
            self._starting = False
            self._last_error = f"websockets 不可用: {type(exc).__name__}: {exc}"
            self._error(f"MC 桥接无法启动：{self._last_error}")
            return

        self._loop = asyncio.get_running_loop()
        try:
            self._server = await serve(
                self._handle, self.host, self.port,
                process_request=self._check_path,
                ping_interval=None,      # 保活自己管：业务心跳（op=2）比 WS ping 更有信息量
                max_size=4 * 1024 * 1024,
            )
        except OSError as exc:
            self._starting = False
            self._last_error = f"端口 {self.port} 占用或无法绑定: {exc}"
            self._error(f"MC 桥接无法启动：{self._last_error}"
                        f"（改端口：面板 → 玩家反馈 → 桥接参数）")
            return
        except Exception as exc:
            self._starting = False
            self._last_error = f"{type(exc).__name__}: {exc}"
            self._error(f"MC 桥接无法启动：{self._last_error}")
            return

        self._starting = False
        self._last_error = ""
        self._info(f"MC 桥接已监听 ws://{self.host}:{self.port}{self.path}")
        self._reaper = asyncio.create_task(self._reap_loop())

        # 关键：这里必须挂住不能返回。`serve()` 一返回监听就绪，但本协程如果就此
        # 结束，框架的 run_task 会认为「常驻任务正常返回了」并打一条告警 ——
        # 日志里会看到「MC桥接服务端 已结束（正常返回）」，像是启动失败。
        # 挂到服务端真正关闭为止，那条告警就只在真的停掉时出现。
        try:
            await self._server.wait_closed()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._warn(f"MC 桥接服务端异常结束: {type(exc).__name__}: {exc}")

    async def _reap_loop(self) -> None:
        """踢掉心跳超时的会话。

        这一步不能省：TCP 连接可能因为中间设备、断电、拔网线而「假活」——
        socket 还在，但对面早没了。只靠 onClose 是等不到的。
        """
        while True:
            await asyncio.sleep(10)
            try:
                timeout = int(settings.get("bridge").get("heartbeat_timeout",
                                                         DEFAULT_INTERVAL * 6))
                for sid, sess in list(self._sessions.items()):
                    if sess.seconds_since_seen() > timeout:
                        self._warn(f"服务器「{sess.server_name}」心跳超时"
                                   f"（{int(sess.seconds_since_seen())}s），断开")
                        await self._close_session(sess, "heartbeat timeout")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._warn(f"心跳清理出错: {type(exc).__name__}: {exc}")

    def stop(self, timeout: float = 10.0) -> None:
        """停服务端并断开所有会话。幂等。

        **同步等待**关闭协程跑完（原先是 `_deliver` 投递就走，不等）——
        退出流程紧接着就会停掉异步运行时（线程池一并关闭），不等的话
        `_shutdown` 里的会话收尾（`db.close_stale` / `_mark_offline`，都走
        `run_blocking`）会跟线程池的关闭赛跑，跑输了就是
        「收尾未结束会话失败: cannot schedule new futures after shutdown」，
        而且离线标记被静默吞掉。带超时兜底：会话挂住时最多等 timeout 秒，
        不让停机流程卡死。"""
        if self._loop is None or self._server is None:
            self._server = None
            return
        try:
            fut = asyncio.run_coroutine_threadsafe(self._shutdown(), self._loop)
            try:
                fut.result(timeout=timeout)
            except concurrent.futures.TimeoutError:
                self._warn(f"停止 MC 桥接超时（{timeout:g}s），继续退出流程")
                fut.cancel()
        except Exception as exc:
            self._warn(f"停止 MC 桥接失败: {exc}")

    async def _shutdown(self) -> None:
        if self._reaper:
            self._reaper.cancel()
            self._reaper = None
        for sess in list(self._sessions.values()):
            await self._close_session(sess, "panel shutting down")
        server, self._server = self._server, None
        if server:
            server.close()
            try:
                await server.wait_closed()
            except Exception:
                pass
        self._info("MC 桥接已停止")

    async def restart(self, *, host: Optional[str] = None,
                      port: Optional[int] = None) -> None:
        """改端口/地址后重启。页面上的「保存并重启」走这条。"""
        await self._shutdown()
        if host:
            self.host = host
        if port:
            self.port = int(port)
        self._starting = False
        await self._serve()

    # ==================================================================
    # 连接处理
    # ==================================================================

    async def _check_path(self, connection, request):
        """只接受约定路径的连接，别的一律 404。"""
        from websockets.http11 import Response
        from websockets.datastructures import Headers

        path = (request.path or "").split("?")[0]
        if path != self.path:
            return Response(404, "Not Found", Headers([("Content-Type", "text/plain")]),
                            b"windmoon mc bridge\n")
        return None

    async def _handle(self, ws) -> None:
        """一条连接的全部生命周期。"""
        from websockets.exceptions import ConnectionClosed

        session: Optional[Session] = None
        peer = self._peer(ws)
        try:
            # 第一帧：Hello（服务端先发，和 EasyBot 一致）——
            # 客户端据此知道心跳间隔，不用自己瞎猜。
            interval = int(settings.get("bridge").get("heartbeat_timeout",
                                                      DEFAULT_INTERVAL * 6))
            hello = P.hello(version=self._version(), interval=interval,
                            session_id=P.new_callback_id())
            await ws.send(json.dumps(hello, ensure_ascii=False))

            # 第二帧：Identify（带密钥）。超时不给就一直断。
            raw = await asyncio.wait_for(ws.recv(), timeout=HANDSHAKE_TIMEOUT)
            frame = self._load(raw)
            if frame is None or P.op_of(frame) != P.OP_IDENTIFY:
                await ws.close(4000, "expected identify")
                return

            token = str(frame.get("token") or "")
            session = await self._authorize(token, ws, frame)
            if session is None:
                await ws.send(json.dumps(P.error_callback(
                    "", P.ERR_BAD_TOKEN, "服务器密钥无效、已停用或未登记"),
                    ensure_ascii=False))
                await ws.close(4001, "bad token")
                self._warn(f"来自 {peer} 的连接被拒：密钥无效")
                return

            # 服务器清单跟着握手一起下去：插件拿它做 /wm feedback 的 Tab 补全。
            # 每次都重读一遍库，所以插件重连一次就能拿到最新的清单。
            from . import store
            servers = await self.runtime.run_blocking(store.list_servers)
            await ws.send(json.dumps(
                P.identify_success(session.server_name,
                                   servers=[{"id": s.get("id"), "name": s.get("name")}
                                            for s in servers if s.get("name")]),
                ensure_ascii=False))
            # 记下「这次连接」的开始时间 —— 服务器卡片上的「已连接时长」
            # 就是 now - connected_since。每次重连都重置（显示的是当前会话的
            # 时长，不是历史累计）；断开时清掉（_mark_offline）。
            await self.runtime.run_blocking(
                store.update_server, session.server_id,
                connected_since=int(time.time()))
            self._info(f"服务器「{session.server_name}」已接入 MC 桥"
                       f"（插件版本 {session.plugin_version or '未知'}，来自 {peer}）")
            await self.bus.emit("mc.connected", session=session.describe(),
                                 server_id=session.server_id)

            # 之后就是一条条收帧，直到断开
            async for raw in ws:
                self._on_message(session, raw)

        except asyncio.TimeoutError:
            self._warn(f"{peer} 握手超时（没等到 Identify）")
        except ConnectionClosed:
            pass
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._warn(f"MC 桥连接异常（{peer}）: {type(exc).__name__}: {exc}")
        finally:
            if session is not None:
                # 客户端断开**要**通知：服务器离线了，页面上徽标得变灰，
                # 业务层也要知道（比如群服互通的「退服」提示）。
                await self._close_session(session, "连接已断开")

    async def _authorize(self, token: str, ws, frame: dict) -> Optional[Session]:
        """校验密钥，登记会话。失败返回 None。"""
        # store 是同步 IO（读 json 文件），虽然只读一个小文件，但这里已经在
        # asyncio 事件循环里，不能「直接调」阻塞读盘 —— 统一经 run_blocking
        # 丢进 io 线程池，避免所有连接排队等这一次文件读。
        from . import store
        server = await self.runtime.run_blocking(store.find_by_key, token)
        if server is None:
            return None

        sid = server["id"]
        # 同一台服务器重复连（比如它自己重连、或者两台机器填了同一个密钥）：
        # 顶掉旧的，别让旧连接一直占着导致「明明在线却发不出命令」。
        old = self._sessions.get(sid)
        if old is not None and old.ws is not ws:
            await self._close_session(old, "replaced by new connection", notify=False)

        session = Session(sid, server.get("name") or sid, ws)
        session.plugin_version = str(frame.get("plugin_version") or "")
        session.identified = True
        # 握手里的 capabilities / server_description 收下但不存 —— 页面上没有
        # 消费方（见 docs/mc插件开发文档.md 对 Identify 帧的说明）。
        self._sessions[sid] = session
        self._by_conn[ws] = session

        # 在线状态写回清单，页面上的徽标立刻变绿
        await self.runtime.run_blocking(self._mark_online, sid)
        return session

    def _mark_online(self, sid: str) -> None:
        from . import store
        store.update_server(sid, online=True, last_seen=int(time.time()))

    async def _close_session(self, session: Session, reason: str,
                             notify: bool = True) -> None:
        """清理一个会话。可能被「新连接顶掉」「心跳超时」「正常断开」三条路调用。

        幂等：谁先到谁负责清理，后来的直接返回 —— 否则同一次断开会让
        `mc.disconnected` 广播两遍，插件那边会收到重复通知。
        """
        if session.closed:
            return
        session.closed = True

        self._sessions.pop(session.server_id, None)
        self._by_conn.pop(session.ws, None)

        # 还在等回帧的请求立刻失败，别让调用方干等到超时
        for cbid, fut in list(session.pending.items()):
            if not fut.done():
                fut.set_exception(ConnectionError(f"连接已断开（{reason}）"))
            session.pending.pop(cbid, None)

        try:
            await session.ws.close()
        except Exception:
            pass

        if not notify:
            return
        try:
            await self.runtime.run_blocking(self._mark_offline, session.server_id)
        except Exception:
            pass
        # 这台服的连接断了，在线玩家的会话不可能再收到退服帧 —— 用断开时间收尾，
        # 否则「最近会话」里会永远挂着几条 end_ts=0 的记录。
        try:
            from . import db
            await self.runtime.run_blocking(
                db.close_stale, session.server_id, int(time.time()))
        except Exception as exc:
            self._warn(f"收尾未结束会话失败: {exc}")
        self._info(f"服务器「{session.server_name}」已断开（{reason}）")
        try:
            await self.bus.emit("mc.disconnected", server_id=session.server_id,
                                 server_name=session.server_name, reason=reason)
        except Exception as exc:
            self._warn(f"广播 mc.disconnected 失败: {exc}")

    def _mark_offline(self, sid: str) -> None:
        from . import store
        # 只有当前没有别的连接占着这台服务器时才标离线
        if sid in self._sessions:
            return
        # connected_since 一并清掉 —— 「已连接时长」只在连接存续期间有意义，
        # 断开后界面上显示「–」，不然就是拿一段过去的连接冒充现在的。
        store.update_server(sid, online=False, last_seen=int(time.time()),
                            connected_since=None)

    # ==================================================================
    # 收帧
    # ==================================================================

    def _on_message(self, session: Session, raw) -> None:
        frame = self._load(raw)
        if frame is None:
            self._warn(f"[{session.server_name}] 收到无法解析的帧: {str(raw)[:200]}")
            return
        session.touch()

        op = P.op_of(frame)
        if op == P.OP_HEARTBEAT:
            return
        if op == P.OP_CALLBACK:
            self._on_callback(session, frame)
            return
        if op == P.OP_PACKET:
            # 事件处理可能要做数据库 IO，不能卡住收帧循环 —— 卡住会让这台服务器
            # 的后续事件排队堆积。这里已经在循环线程里（_handle 是本循环的协程），
            # 所以直接用 create_task；**不能用 core.run_task** —— 它是给「常驻任务」
            # 准备的，协程正常结束会被记成一条「已结束（正常返回）」告警，
            # 于是每条进服/聊天事件都刷一条 warning，日志直接没法看。
            task = asyncio.create_task(self._on_packet(session, frame))
            task.add_done_callback(
                lambda t: self._log_task_error(t, session, frame))
            return
        self._warn(f"[{session.server_name}] 未知 op={op}")

    def _on_callback(self, session: Session, frame: dict) -> None:
        cbid = P.callback_id_of(frame)
        fut = session.pending.pop(cbid, None)
        if fut is None:
            self._warn(f"[{session.server_name}] 收到无人认领的回帧 callback_id={cbid}")
            return
        if not fut.done():
            fut.set_result(frame)

    def _log_task_error(self, task, session: Session, frame: dict) -> None:
        """`create_task` 的异常没人接就会静默留在 task 里 —— 必须自己捞出来记日志，
        否则「某个事件处理炸了」表现为「面板什么都没收到」，极难查。"""
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            self._error(f"[{session.server_name}] 处理 {P.exec_op_of(frame)} 出错: "
                        f"{type(exc).__name__}: {exc}")

    async def _on_packet(self, session: Session, frame: dict) -> None:
        """处理一条来自 MC 插件的 Packet。"""
        exec_op = P.exec_op_of(frame)
        cbid = P.callback_id_of(frame)

        handler_name = _PACKET_HANDLERS.get(exec_op)
        if handler_name is None:
            self._warn(f"[{session.server_name}] 未知 exec_op={exec_op}")
            if cbid:
                await self._reply(session, P.error_callback(
                    cbid, P.ERR_UNKNOWN_OP, f"面板不认识这个操作：{exec_op}"))
            return

        # 表里存的是方法名，这里取实例上的绑定方法（self 已经绑好）。
        handler = getattr(self, handler_name, None)
        if handler is None:
            self._error(f"[{session.server_name}] 处理 {exec_op} 出错: "
                        f"处理器 {handler_name} 不存在")
            if cbid:
                await self._reply(session, P.error_callback(
                    cbid, "HANDLER_ERROR", f"处理器 {handler_name} 不存在"))
            return

        try:
            result = await handler(session, frame)
        except Exception as exc:
            self._error(f"[{session.server_name}] 处理 {exec_op} 出错: "
                        f"{type(exc).__name__}: {exc}")
            if cbid:
                await self._reply(session, P.error_callback(
                    cbid, "HANDLER_ERROR", f"{type(exc).__name__}: {exc}"))
            return

        if cbid and result is not None:
            await self._reply(session, P.callback(cbid, **result))

    async def _reply(self, session: Session, frame: dict) -> None:
        try:
            await session.ws.send(json.dumps(frame, ensure_ascii=False))
        except Exception as exc:
            self._warn(f"[{session.server_name}] 回帧失败: {exc}")

    # ------------------------------------------------------------------
    # 各事件的落地（S3/S4 会在此基础上接业务）
    # ------------------------------------------------------------------

    async def _ev_server_state(self, session: Session, frame: dict) -> Optional[dict]:
        """服务器状态上报（原来是 HTTP /api/mc/report，现在走 WS）。"""
        from . import store
        from . import db
        from . import stats

        players = frame.get("players") or ""
        if isinstance(players, list):
            names = [str(p) for p in players]
        else:
            names = [n for n in str(players).split(",") if n]

        payload = {
            "online": int(frame.get("online") or len(names)),
            "max": int(frame.get("max") or 0),
            "tps": frame.get("tps"),
            "motd": str(frame.get("motd") or ""),
            "version": str(frame.get("version") or ""),
            "core": str(frame.get("core") or ""),
            "players": names,
        }
        updated, was_online = await self.runtime.run_blocking(
            store.update_status, session.server_id, payload)
        if updated is None:
            return None
        await self.runtime.run_blocking(db.add_server_state, session.server_id, names)

        # 顺手把硬件档案存下来（远程命令页要显示）
        profile = frame.get("profile")
        if isinstance(profile, dict) and profile:
            await self.runtime.run_blocking(db.save_server_profile, session.server_id, profile)

        # 统计库：每分钟合并一行。插件 3.0 起这些字段才有；老插件缺字段时
        # 对应的列留空，图表上表现为断点，不会把它当成 0。
        await self.runtime.run_blocking(stats.add_metric, session.server_id, {
            "online": payload["online"],
            "max": payload["max"],
            "tps": payload["tps"],
            "mspt_avg": frame.get("mspt_avg"),
            "mspt_95": frame.get("mspt_95"),
            "mspt_jitter": frame.get("mspt_jitter"),
            "cpu": frame.get("cpu"),
            "ram_used": frame.get("ram_used") or (
                profile.get("memory_used") if isinstance(profile, dict) else None),
            "ram_max": frame.get("ram_max") or (
                profile.get("max_memory") if isinstance(profile, dict) else None),
            "disk_free": frame.get("disk_free"),
            "uptime": frame.get("uptime"),
            "ping_min": frame.get("ping_min"),
            "ping_avg": frame.get("ping_avg"),
            "ping_max": frame.get("ping_max"),
            # 温度只有部分平台读得到（Windows 走 WMI 要管理员权限、容器里没有
            # sysfs），拿不到时插件根本不塞这个字段，这里就是 None → 存 NULL。
            "cpu_temp": frame.get("cpu_temp"),
        })

        if was_online is False:
            await self.bus.emit("mc.server_online", server_id=session.server_id,
                                 server_name=session.server_name)
        await self.bus.emit("mc.server_state", server_id=session.server_id,
                             server_name=session.server_name, state=payload)
        return None

    async def _ev_player_join(self, session: Session, frame: dict) -> Optional[dict]:
        """玩家进服。返回 {kick, kick_message} 决定放不放行。"""
        from . import db

        info = frame.get("player") if isinstance(frame.get("player"), dict) else {}
        name = str(info.get("player_name") or frame.get("player_name") or "").strip()
        uuid = str(info.get("player_uuid") or frame.get("player_uuid") or "").strip()
        if not name:
            return {"kick": False, "kick_message": ""}

        player = await self.runtime.run_blocking(
            db.upsert_player, name, uuid, str(info.get("ip") or ""), "")

        # 进服就记一条「归属服务器」—— 这样玩家去过哪些服会自动累积，
        # 不再只有 EasyBot 迁移时写进来的那批。已存在时 add_player_server
        # 是 INSERT OR IGNORE，重复进服不会产生重复行。
        if player and player.get("id"):
            await self.runtime.run_blocking(
                db.add_player_server, player["id"], session.server_id)

        # 交给业务层（绑定拦截、群名片、群服互通都挂在这个事件上）。
        # event 对象上可以设 kick=True / kick_message=... 来拦人。
        event = await self.bus.emit(
            "mc.player_join", server_id=session.server_id,
            server_name=session.server_name, name=name, uuid=uuid,
            player=player, raw=frame)
        kick = bool(getattr(event, "kick", False))
        kick_message = str(getattr(event, "kick_message", "") or "")
        return {"kick": kick, "kick_message": kick_message}

    async def _ev_report_player(self, session: Session, frame: dict) -> Optional[dict]:
        from . import db
        name = str(frame.get("player_name") or "").strip()
        if not name:
            return None
        uuid = str(frame.get("player_uuid") or "").strip()
        await self.runtime.run_blocking(db.upsert_player, name, uuid,
                                     str(frame.get("player_ip") or ""), "")
        return None

    async def _ev_data_record(self, session: Session, frame: dict) -> Optional[dict]:
        from . import db
        name = str(frame.get("name") or "").strip()
        if not name:
            return None
        try:
            type_ = int(frame.get("type") or 0)
        except (TypeError, ValueError):
            type_ = 0
        await self.runtime.run_blocking(
            db.add_record, player_name=name, server_id=session.server_id,
            type_=type_, data=str(frame.get("data") or ""))
        return None

    async def _ev_sync_message(self, session: Session, frame: dict) -> Optional[dict]:
        info = frame.get("player") if isinstance(frame.get("player"), dict) else {}
        name = str(info.get("player_name") or "")
        message = str(frame.get("message") or "")
        # 当前 Java 的游戏聊天只发 SYNC_MESSAGE，不另发 DATA_RECORD。
        # 在桥接入口落库，独立于群服互通开关；相同的连续发言也逐条保留。
        if name.strip() and message.strip():
            try:
                from . import db
                await self.runtime.run_blocking(
                    db.add_record, player_name=name.strip(), server_id=session.server_id,
                    type_=2, data=message)
            except Exception as exc:
                self._warn(f"[{session.server_name}] 保存游戏聊天记录失败: "
                           f"{type(exc).__name__}: {exc}")
        await self.bus.emit(
            "mc.chat", server_id=session.server_id, server_name=session.server_name,
            name=name,
            uuid=str(info.get("player_uuid") or ""),
            message=message,
            raw=frame)
        return None

    async def _ev_sync_death(self, session: Session, frame: dict) -> Optional[dict]:
        info = frame.get("player") if isinstance(frame.get("player"), dict) else {}
        victim = str(info.get("player_name") or "")
        killer = str(frame.get("killer") or "")
        await self.bus.emit(
            "mc.death", server_id=session.server_id, server_name=session.server_name,
            name=victim,
            raw_text=str(frame.get("raw") or ""),
            killer=killer,
            raw=frame)
        return None

    async def _ev_sync_enter_exit(self, session: Session, frame: dict) -> Optional[dict]:
        from . import db, geo
        info = frame.get("player") if isinstance(frame.get("player"), dict) else {}
        is_enter = bool(frame.get("is_enter"))
        name = str(info.get("player_name") or "")
        uuid = str(info.get("player_uuid") or "")
        ip = str(info.get("ip") or "")
        ts = int(frame.get("time") or 0) or db.now()

        if is_enter:
            # 玩家概况（首次游戏时间/最后见到/IP）与地理归属。IP 解析失败不影响
            # 会话；地理页那边显示「未知」。
            await self.runtime.run_blocking(
                db.touch_player_activity, name, uuid, ip,
                int(info.get("first_played") or 0), ts)
            if ip and uuid:
                where = await self.runtime.run_blocking(geo.lookup, ip)
                if where.get("country") or where.get("province"):
                    await self.runtime.run_blocking(
                        db.upsert_geo, uuid, where.get("country", ""),
                        where.get("province", ""), where.get("city", ""),
                        where.get("isp", ""), where.get("code", ""))
            await self.runtime.run_blocking(
                db.open_session, session.server_id, uuid, name,
                str(info.get("join_address") or ""),
                str(info.get("world") or ""), ts)
        else:
            closed = await self.runtime.run_blocking(
                db.close_session, session.server_id, uuid, name,
                int(frame.get("afk") or 0),
                frame.get("ping_min"), frame.get("ping_avg"), frame.get("ping_max"), ts)
            if closed:
                await self.runtime.run_blocking(
                    db.add_player_playtime, name, uuid,
                    int(closed.get("playtime") or 0), int(closed.get("afk") or 0), ts)

        await self.bus.emit(
            "mc.enter" if is_enter else "mc.exit",
            server_id=session.server_id, server_name=session.server_name,
            name=name, uuid=uuid, raw=frame)
        return None

    async def _ev_plugin_list(self, session: Session, frame: dict) -> Optional[dict]:
        """插件清单快照（插件概览页）。整份替换该服务器的记录。"""
        from . import stats
        items = frame.get("plugins")
        if not isinstance(items, list):
            return None
        await self.runtime.run_blocking(stats.save_plugins, session.server_id, items)
        return None

    async def _ev_query_bind_status(self, session: Session, frame: dict) -> Optional[dict]:
        """插件问「这个玩家绑了谁」。进服提示、查询命令都要用。"""
        from . import db
        name = str(frame.get("player_name") or "").strip()
        if not name:
            return {"is_bound": False, "social_accounts": []}

        # 优先按 uuid 查（重名时不会认错人），没有 uuid 才按名字
        uuid = str(frame.get("player_uuid") or "").strip()
        if uuid:
            player = await self.runtime.run_blocking(db.find_player_by_uuid, uuid)
        else:
            player = await self.runtime.run_blocking(db.find_player_by_name, name)
        if not player or not player.get("social_account_id"):
            return {"is_bound": False, "social_accounts": []}

        acc = await self.runtime.run_blocking(
            db.get_social_account, player["social_account_id"])
        if not acc:
            return {"is_bound": False, "social_accounts": []}
        return {
            "is_bound": True,
            "social_accounts": [{
                "platform": acc.get("platform") or "qq",
                "name": acc.get("name") or "",
                "uuid": acc.get("uuid") or "",
            }],
        }

    async def _ev_get_bind_info(self, session: Session, frame: dict) -> Optional[dict]:
        """插件问「这个玩家的绑定详情」（GET_BIND_INFO）。

        和 `_ev_query_bind_status` 同一条查询链（uuid 优先，重名不认错人），
        但把玩家与社交账号两边的字段一次带全 —— 插件要做「绑定信息」展示时
        不用再问第二次。
        """
        from . import db
        name = str(frame.get("player_name") or "").strip()
        uuid = str(frame.get("player_uuid") or "").strip()
        empty = {"is_bound": False, "player_name": name, "player_uuid": uuid,
                 "social_accounts": []}
        if not name and not uuid:
            return empty

        # 优先按 uuid 查（重名时不会认错人），没有 uuid 才按名字
        if uuid:
            player = await self.runtime.run_blocking(db.find_player_by_uuid, uuid)
        else:
            player = await self.runtime.run_blocking(db.find_player_by_name, name)
        if not player or not player.get("social_account_id"):
            return empty

        acc = await self.runtime.run_blocking(
            db.get_social_account, player["social_account_id"])
        if not acc:
            return empty
        return {
            "is_bound": True,
            "player_name": player.get("name") or name,
            "player_uuid": player.get("uuid") or uuid,
            "social_accounts": [{
                "platform": acc.get("platform") or "qq",
                "name": acc.get("name") or "",
                "uuid": acc.get("uuid") or "",
            }],
        }

    async def _ev_confirm_bind(self, session: Session, frame: dict) -> Optional[dict]:
        """玩家在游戏里输的验证码（`/wm bind 1234`）。

        业务逻辑全在 `core/binding.py`，这里只是把插件的帧翻译过去、把结果翻回来。
        """
        from . import binding
        return await binding.confirm_in_game(
            name=str(frame.get("player_name") or "").strip(),
            uuid=str(frame.get("player_uuid") or "").strip(),
            code=str(frame.get("code") or ""),
            server_id=session.server_id)

    async def _ev_start_bind(self, session: Session, frame: dict) -> Optional[dict]:
        """玩家在游戏里说「我想绑定」。

        两种情况都归到这里：
        * 他手上还有没过期的码 —— 直接把码报一遍（`/wm bind` 不带参数时走这条；
          客户端把踢出提示截断了、或者提示滚掉了，这是唯一的自救办法）；
        * 手上没码 —— 告诉他去哪儿、发什么，文案取 `bind_config.messages`。
        """
        from . import binding, settings
        name = str(frame.get("player_name") or "").strip()
        uuid = str(frame.get("player_uuid") or "").strip()
        basic = (settings.get("bind_config") or {}).get("basic") or {}
        messages = settings.bind_messages(session.server_id, "")

        if int(basic.get("mode") or 0) == 0 and name:
            row = await self.runtime.run_blocking(binding.find_active_code, uuid, name)
            if row is not None:
                text = binding.render_message(
                    messages.get("unbound_social_account", ""), name=name,
                    code=str(row.get("code") or ""),
                    deadline=binding.deadline_text(basic.get("code_life_time", 5)))
                return {"success": True, "message": text, "code": str(row.get("code") or "")}

        key = ("unbound_social_account_social_mode" if int(basic.get("mode") or 0) == 1
               else "unbound_social_account")
        text = binding.render_message(messages.get(key, ""), name=name)
        return {"success": True, "message": text or "请在群里发送「绑定 <你的游戏名>」"}

    async def _ev_is_authenticated(self, session: Session, frame: dict) -> Optional[dict]:
        """插件问「这个玩家现在算不算已绑定」。"""
        from . import db
        name = str(frame.get("player_name") or "").strip()
        uuid = str(frame.get("player_uuid") or "").strip()
        if not name and not uuid:
            return {"authenticated": False}
        player = None
        if uuid:
            player = await self.runtime.run_blocking(db.find_player_by_uuid, uuid)
        if player is None and name:
            player = await self.runtime.run_blocking(db.find_player_by_name, name)
        if not player or not player.get("social_account_id"):
            return {"authenticated": False}
        acc = await self.runtime.run_blocking(
            db.get_social_account, player["social_account_id"])
        return {"authenticated": True,
                "player_name": player.get("name") or name,
                "social_name": (acc or {}).get("name") or "",
                "social_uuid": (acc or {}).get("uuid") or ""}

    async def _ev_submit_ticket(self, session: Session, frame: dict) -> Optional[dict]:
        """玩家在游戏里提交工单（`/wm feedback`，2.1 插件走这条）。

        语义和 1.x 的 HTTP `/api/mc/ticket` 一致（那条只给没升级的服务器兜底）：
        **转发 QQ 失败不算提交失败** —— 工单已经存进面板了，回头可以在页面上手动
        补发，所以 success 依旧是 True，只把失败原因写进 message。
        """
        from . import service, store

        issue = str(frame.get("issue") or "").strip()
        if not issue:
            return {"success": False, "message": "问题描述不能为空"}
        if len(issue) > 500:
            issue = issue[:500] + "…"

        # `server` 是玩家自己填的服务器名（跨服反馈时可能不是本服），
        # `reported_by` 记真正发来这条的那台服务器。
        ticket = await self.runtime.run_blocking(
            store.add_ticket,
            player=str(frame.get("player") or "").strip(),
            server=str(frame.get("server") or "").strip(),
            issue=issue,
            reported_by=session.server_name,
            time_=frame.get("time"),
        )
        # 工单落库后先刷新反馈页，QQ 转发可能需要等待。
        await self.bus.emit("mc.ticket_changed", ticket_id=ticket["id"])
        ok, err = await service.forward_ticket_async(ticket)
        updated = await self.runtime.run_blocking(
            store.update_ticket, ticket["id"], forwarded=ok, forward_error=err)
        if updated is not None:
            await self.bus.emit("mc.ticket_changed", ticket_id=ticket["id"])

        if ok:
            return {"success": True, "message": "工单已提交，管理团队将尽快处理！"}
        return {"success": True,
                "message": f"工单已记录到面板，但转发 QQ 失败：{err}"}

    # ==================================================================
    # 面板 → MC 插件
    # ==================================================================

    def sessions(self) -> List[dict]:
        """在线服务器快照（Flask 线程可以安全调）。"""
        return [s.describe() for s in list(self._sessions.values())]

    def session_of(self, server_id: str) -> Optional[dict]:
        sess = self._sessions.get(server_id)
        return sess.describe() if sess else None

    def is_online(self, server_id: str) -> bool:
        return server_id in self._sessions

    def status(self) -> dict:
        """桥的运行状态（MC 服务器页与重启检查用）。"""
        return {
            "running": self._server is not None,
            "host": self.host,
            "port": self.port,
            "path": self.path,
            "online": len(self._sessions),
            "servers": self.sessions(),
            "last_error": self._last_error,
        }

    def send(self, server_id: str, frame: dict) -> bool:
        """发一帧单向通知。在线的返回 True。

        从 Flask 线程调用是安全的：把发送协程投回循环，不在这里碰 websocket。
        """
        sess = self._sessions.get(server_id)
        if sess is None:
            return False
        self._deliver(self._send_async(sess, frame),
                      f"MC下发 {frame.get('exec_op') or frame.get('op')}")
        return True

    async def _send_async(self, session: Session, frame: dict) -> None:
        try:
            await session.ws.send(json.dumps(frame, ensure_ascii=False))
        except Exception as exc:
            self._warn(f"[{session.server_name}] 下发失败: {exc}")

    async def request(self, server_id: str, frame: dict,
                      timeout: float = REQUEST_TIMEOUT) -> Optional[dict]:
        """
        发一帧带 callback_id 的请求并等回帧。**必须 await**（在异步上下文里调）。

        从 Flask 线程要用 `runtime.call(...)` 包一层。
        没连接、超时、断线都返回 None —— 调用方只需要知道「没成」。
        """
        sess = self._sessions.get(server_id)
        if sess is None or not sess.identified:
            return None

        cbid = P.callback_id_of(frame) or P.new_callback_id()
        frame = dict(frame, callback_id=cbid)
        fut = asyncio.get_running_loop().create_future()
        sess.pending[cbid] = fut
        try:
            await sess.ws.send(json.dumps(frame, ensure_ascii=False))
            return await asyncio.wait_for(fut, timeout=timeout)
        except asyncio.TimeoutError:
            self._warn(f"[{sess.server_name}] {P.exec_op_of(frame)} 等回帧超时（{timeout}s）")
            return None
        except Exception as exc:
            self._warn(f"[{sess.server_name}] {P.exec_op_of(frame)} 失败: {exc}")
            return None
        finally:
            sess.pending.pop(cbid, None)

    async def run_command(self, server_id: str, command: str,
                          player_name: str = "", enable_papi: bool = False,
                          as_player: bool = False, timeout: float = REQUEST_TIMEOUT):
        """让某台服务器执行一条命令。返回回帧（含 `result` 命令回显）或 None。

        `player_name` 只作为 PAPI 变量上下文；要玩家身份执行传 `as_player=True`。
        """
        return await self.request(
            server_id,
            P.run_command(command, player_name=player_name,
                          enable_papi=bool(enable_papi), as_player=bool(as_player)),
            timeout=timeout)

    async def _query_live(self, session: Session, timeout: float):
        """一次轻量只读请求；连发送阶段一起限时，不写库或刷新持久化 last_seen。"""
        started_at = asyncio.get_running_loop().time()

        async def query():
            # 部分 Python 版本的 wait_for 会另建 Task；检查须紧邻 request，避免
            # 调度间重连后把本应属于旧 session 的请求发给新连接。
            if (self._sessions.get(session.server_id) is session
                    and session.identified and not session.closed):
                return await self.request(
                    session.server_id, P.get_server_info(), timeout=timeout)
            return None

        readings = None
        try:
            readings = P.server_info_readings(await asyncio.wait_for(query(), timeout=timeout))
        except Exception:
            # 超时/发送失败和插件不支持都只是「暂无读数」，绝不使用旧快照。
            pass
        return started_at, readings

    async def live(self, server_ids: List[str], timeout: float = 2.0,
                   cache_ttl: float = 1.0) -> List[dict]:
        """仅在全局 asyncio 循环内调用。跨浏览器按会话 singleflight + 1 秒缓存。

        缓存保存共享 Task（失败也缓存），TTL 从查询开始计时；在途即使超过 TTL
        仍复用，避免重复下发。shield 防止某个 HTTP 等待取消时连带取消其它浏览器
        的查询。缓存和在途结果都绑定 Session 对象，重连不能复用。
        """
        loop = asyncio.get_running_loop()
        cache = getattr(self, "_live_queries", None)
        if cache is None:
            cache = self._live_queries = {}
        wanted = set(server_ids)
        for sid, (session, task) in list(cache.items()):
            if (sid not in wanted or self._sessions.get(sid) is not session
                    or session.closed or not session.identified):
                cache.pop(sid, None)

        queries = {}
        for sid in server_ids:
            session = self._sessions.get(sid)
            if session is None or session.closed or not session.identified:
                continue
            hit = cache.get(sid)
            task = hit[1] if hit else None
            if (task is None or task.cancelled()
                    or (task.done() and loop.time() - task.result()[0] >= cache_ttl)):
                task = asyncio.create_task(self._query_live(session, timeout))
                cache[sid] = (session, task)
            queries[sid] = (session, task)

        if queries:
            await asyncio.gather(*(asyncio.shield(task) for _, task in queries.values()))

        rows = []
        for sid in server_ids:
            session = self._sessions.get(sid)
            online = bool(session and session.identified and not session.closed)
            hit = queries.get(sid)
            readings = hit[1].result()[1] if online and hit and hit[0] is session else None
            rows.append({
                "id": sid,
                "online": online,
                "available": readings is not None,
                "status": {key: readings[key] if readings is not None else None
                           for key in ("online", "max", "tps")},
                "memory": {key: readings[key] if readings is not None else None
                           for key in ("memory_used", "max_memory")},
            })
        return rows

    async def player_list(self, server_id: str, timeout: float = REQUEST_TIMEOUT):
        resp = await self.request(server_id, P.get_player_list(), timeout=timeout)
        if not resp:
            return None
        lst = resp.get("list")
        return lst if isinstance(lst, list) else []

    # ==================================================================
    # 小工具
    # ==================================================================

    @staticmethod
    def _load(raw) -> Optional[dict]:
        if isinstance(raw, (bytes, bytearray)):
            try:
                raw = raw.decode("utf-8")
            except UnicodeDecodeError:
                return None
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return P.parse(data)

    @staticmethod
    def _peer(ws) -> str:
        try:
            addr = getattr(ws, "remote_address", None)
            if addr:
                return f"{addr[0]}:{addr[1]}"
        except Exception:
            pass
        return "?"

    def _version(self) -> str:
        """面板版本号（握手 Hello 帧用）。没初始化/读不到时兜底 1.0.0。"""
        try:
            # 面板版本由 service.init() 注入到 ctx；这里延迟导入，别在模块加载期牵出循环
            from . import ctx
            return ctx.panel_version() or "1.0.0"
        except Exception:
            return "1.0.0"

    def _info(self, msg: str) -> None:
        if self.log:
            self.log.info(msg)

    def _warn(self, msg: str) -> None:
        if self.log:
            self.log.warning(msg)
        else:
            print(msg)

    def _error(self, msg: str) -> None:
        if self.log:
            self.log.error(msg)
        else:
            print(msg)


#: exec_op → 处理方法**名**（方法在 BridgeServer 上，见 `_on_packet`）。收帧是
#: 热路径，这张表提为模块常量只建一次，不再每收一帧重建一遍。
#:
#: 这里存的是方法名而不是方法本身：`BridgeServer._ev_server_state` 拿到的是
#: **未绑定函数**，调用它还得自己塞 `self` —— 直接 `handler(session, frame)`
#: 会报「missing 1 required positional argument: 'frame'」（self 占了 session
#: 的位置）。存名字、在实例上 `getattr` 取绑定方法才是对的调用约定。
_PACKET_HANDLERS = {
    P.EXEC_PLAYER_JOIN: "_ev_player_join",
    P.EXEC_REPORT_PLAYER: "_ev_report_player",
    P.EXEC_SERVER_STATE_CHANGED: "_ev_server_state",
    P.EXEC_DATA_RECORD: "_ev_data_record",
    P.EXEC_SYNC_MESSAGE: "_ev_sync_message",
    P.EXEC_SYNC_DEATH_MESSAGE: "_ev_sync_death",
    P.EXEC_SYNC_ENTER_EXIT_MESSAGE: "_ev_sync_enter_exit",
    P.EXEC_QUERY_BIND_STATUS: "_ev_query_bind_status",
    P.EXEC_GET_BIND_INFO: "_ev_get_bind_info",
    P.EXEC_CONFIRM_BIND: "_ev_confirm_bind",
    P.EXEC_START_BIND: "_ev_start_bind",
    P.EXEC_IS_AUTHENTICATED: "_ev_is_authenticated",
    P.EXEC_SUBMIT_TICKET: "_ev_submit_ticket",
    P.EXEC_PLUGIN_LIST: "_ev_plugin_list",
}
