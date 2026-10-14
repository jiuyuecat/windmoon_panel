"""
系统级 QQ（OneBot 11）连接
==========================

面板启动**完成之后**才尝试连接，连接失败只影响 QQ 相关功能，绝不会让面板起不来。

为此有两条刻意为之的设计，改这个文件时请勿破坏：

1. **`websockets` 的 import 推迟到 `start()` 里**。写在模块顶层的话，
   库缺失/版本不兼容会让 `main.py` 导入失败 —— 面板直接起不来，你连 UI 都
   打不开，只能上服务器翻日志。同样的坑这个项目里已经有一个了：
   `plugins/qqbot/features/wordcloud_gen.py` 在模块级 import 了 jieba 和 PIL，
   缺任何一个都会让整个 qqbot 插件加载失败（丢的是全部功能，不只是词云）。

2. **连接跑在 `AsyncRuntime` 的循环上，自己不建 loop**。所有插件共享那一个循环。

出站接口是 async 的（插件回调里 `await ev.conn.send_group_msg(...)`）。
从 Flask 请求线程这类**非循环线程**调用，请走 `core_api.qq_sync.*`。
"""

import asyncio
import json
import logging
import uuid
from typing import Any, Callable, Dict, List, Optional

from .async_runtime import AsyncRuntime


# =====================================================================
# OneBot 11 action 载荷构造
# =====================================================================
# 注：plugins/qqbot/core/utils.py 里有一套同源的实现。那份先留着不动，等 qqbot
# 迁移到本模块之后再删，现在重复这 40 行是为了本次改动不碰任何现有代码路径。

def act_send_group_msg(group_id: int, message: str) -> dict:
    return {"action": "send_group_msg", "params": {"group_id": group_id, "message": message}}


def act_send_private_msg(user_id: int, message: str) -> dict:
    return {"action": "send_private_msg", "params": {"user_id": user_id, "message": message}}


def act_delete_msg(message_id) -> dict:
    return {"action": "delete_msg", "params": {"message_id": message_id}}


def act_send_like(user_id: int, times: int = 1) -> dict:
    # OneBot 11 规定 times 上限 10
    times = max(1, min(int(times), 10))
    return {"action": "send_like", "params": {"user_id": user_id, "times": times}}


def act_set_group_ban(group_id: int, user_id: int, duration: int = 0) -> dict:
    return {"action": "set_group_ban",
            "params": {"group_id": group_id, "user_id": user_id, "duration": duration}}


def act_set_group_whole_ban(group_id: int, enable: bool = True) -> dict:
    return {"action": "set_group_whole_ban",
            "params": {"group_id": group_id, "enable": bool(enable)}}


def act_set_group_kick(group_id: int, user_id: int, reject_add_request: bool = False) -> dict:
    return {"action": "set_group_kick",
            "params": {"group_id": group_id, "user_id": user_id,
                       "reject_add_request": bool(reject_add_request)}}


def act_set_group_add_request(flag: str, approve: bool = True, reason: str = "") -> dict:
    """
    同意 / 拒绝一个入群请求。`flag` 来自 `qq.group_request` 事件。

    **字段名是 `type` 而不是 OneBot 11 规范里的 `sub_type`，这是有意的** ——
    plugins/quiz_system 迁移前用的就是 `type: "add"`，而且线上确实在正常放人进来。
    迁移不该顺手改一个正在工作的协议细节，所以原样保留。
    """
    params = {"flag": flag, "type": "add", "approve": bool(approve)}
    if reason:
        params["reason"] = reason
    return {"action": "set_group_add_request", "params": params}


def act_get_group_list() -> dict:
    return {"action": "get_group_list", "params": {}}


def act_get_group_member_info(group_id: int, user_id: int, no_cache: bool = False) -> dict:
    return {"action": "get_group_member_info",
            "params": {"group_id": group_id, "user_id": user_id, "no_cache": bool(no_cache)}}


def act_get_group_info(group_id: int, no_cache: bool = False) -> dict:
    return {"action": "get_group_info",
            "params": {"group_id": group_id, "no_cache": bool(no_cache)}}


def act_get_login_info() -> dict:
    return {"action": "get_login_info", "params": {}}


# ---- 以下几条是 MC 桥接功能要用到的（群名片更改 / 数据管理 / 退群事件）----

def act_set_group_card(group_id: int, user_id: int, card: str = "") -> dict:
    """设置群名片。空字符串 = 清除名片（显示群昵称）。"""
    return {"action": "set_group_card",
            "params": {"group_id": group_id, "user_id": user_id, "card": card or ""}}


def act_get_group_member_list(group_id: int, no_cache: bool = False) -> dict:
    """取群成员列表。成员多的群返回体很大，只在需要时调。"""
    return {"action": "get_group_member_list",
            "params": {"group_id": group_id, "no_cache": bool(no_cache)}}


def act_get_stranger_info(user_id: int, no_cache: bool = False) -> dict:
    return {"action": "get_stranger_info",
            "params": {"user_id": user_id, "no_cache": bool(no_cache)}}


def act_set_friend_add_request(flag: str, approve: bool = True, remark: str = "") -> dict:
    params = {"flag": flag, "approve": bool(approve)}
    if remark:
        params["remark"] = remark
    return {"action": "set_friend_add_request", "params": params}


class QQNotConnected(RuntimeError):
    """QQ 未连接时调用出站接口抛出。刻意不做静默排队 —— 面板上点了按钮没反应，
    用户会以为是 bug，明确报「未连接」更好排查。"""


def _strip_cq_text(message: Any) -> str:
    """从 OneBot 的 message 字段里抠出纯文本，兼容 str 和数组两种格式。"""
    if isinstance(message, str):
        return message
    if isinstance(message, list):
        parts = []
        for seg in message:
            if isinstance(seg, dict) and seg.get("type") == "text":
                parts.append(seg.get("data", {}).get("text", ""))
            elif isinstance(seg, str):
                parts.append(seg)
        return "".join(parts)
    return str(message) if message else ""


def _message_text(data: dict) -> tuple:
    """
    从一条 OneBot 消息事件里取出 `(raw, text)`。

    `raw_message` 缺失时回落到 `message` 段并去掉 CQ 码 —— 群消息和私聊消息都要走
    这一步，抽出来共用，免得两边的兜底逻辑各写一遍然后慢慢跑偏。
    """
    raw = data.get("raw_message")
    if raw is None:
        raw = _strip_cq_text(data.get("message", ""))
    raw = raw or ""
    return raw, raw.strip()


class QQConnection:
    """
    OneBot 11 连接。调用方（`main.py`）负责在插件加载完之后调用 `start()`。

    事件（通过 EventBus 广播）：

        qq.connected        连接建立 / 重连成功
        qq.disconnected     连接断开
        qq.group_message    群消息       字段: gid uid raw text cmd message_id sender data conn
        qq.private_message  私聊消息      字段: uid raw text cmd sub_type message_id sender data conn
        qq.group_increase   群成员增加    字段: gid uid sub_type conn data
        qq.group_decrease   群成员减少    字段: gid uid sub_type operator_id conn data
        qq.group_card       群名片变更    字段: gid uid card_new card_old conn data
        qq.group_admin      群管理变更    字段: gid uid sub_type conn data
        qq.group_request    入群申请      字段: gid uid sub_type comment flag data conn
        qq.raw              所有原始事件（未过滤，调试用）  字段: data conn

    **scope 只作用于带群号的几种事件**：`group_message`、`group_increase`、
    `group_decrease`、`group_card`、`group_admin`、`group_request`。私聊没有群号可筛，
    所以 `private_message` 一律放行 —— 收不收由插件自己按 uid / 来源群判断。

    > 由此产生的一条约束：`scope` 非空时，**被审批的目标群必须列在里面**，
    > 否则入群申请根本送不到插件，而且不报错（plugins/quiz_system 靠这条路径放人入群）。
    """

    def __init__(self, runtime: AsyncRuntime, log: logging.Logger, *,
                 uri: str, token: str = "", reconnect_delay: float = 5.0,
                 scope: Optional[List[int]] = None,
                 bus=None, heartbeat: Optional[float] = None):
        self.runtime = runtime
        self.log = log
        self.uri = uri
        self.token = token or ""
        self.reconnect_delay = max(1.0, float(reconnect_delay))
        # scope 为空 = 所有群
        self.scope = {int(g) for g in (scope or [])}
        self.bus = bus
        self.heartbeat = heartbeat

        self._websockets = None
        self._ws = None
        self._stop = False
        self._connected = False
        self._pending: Dict[str, asyncio.Future] = {}
        self._task = None
        self.reconnect_count = 0
        self.last_error: Optional[str] = None

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    def start(self) -> bool:
        """
        启动连接线程，**立即返回**，不等待连接成功。

        返回 False 表示连尝试都做不了（比如 websockets 没装）—— 调用方记日志
        即可，面板照常运行。
        """
        try:
            import websockets  # noqa: F401  —— 刻意放在这里，见模块开头的说明
        except ImportError as exc:
            self.last_error = f"websockets 未安装: {exc}"
            self._log("error",
                      f"QQ 连接不可用：{exc}。面板其余功能不受影响；"
                      f"需要 QQ 功能请先 pip install websockets")
            return False
        except Exception as exc:      # 导入期其它异常（版本不兼容等）同样不能拖死面板
            self.last_error = f"websockets 导入失败: {exc}"
            self._log("error", f"QQ 连接不可用：导入 websockets 失败 {exc}")
            return False

        self._websockets = websockets
        self._stop = False
        self._task = self.runtime.run_task(self._run_forever(), what="QQ 连接")
        self._log("info", f"QQ 连接已启动，目标 {self.uri}"
                          f"{'（作用域: ' + ', '.join(map(str, sorted(self.scope))) + '）' if self.scope else '（未限定作用域，处理所有群）'}")
        return True

    def stop(self) -> None:
        self._stop = True
        if self._task:
            self._task.cancel()

    @property
    def connected(self) -> bool:
        return self._connected

    def in_scope(self, gid) -> bool:
        """该群是否在作用域内。scope 为空表示不限定。"""
        if not self.scope:
            return True
        try:
            return int(gid) in self.scope
        except (TypeError, ValueError):
            return False

    # ------------------------------------------------------------------
    # 连接主循环
    # ------------------------------------------------------------------

    async def _run_forever(self) -> None:
        while not self._stop:
            try:
                await self._connect_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                self._log("warning", f"QQ 连接异常: {type(exc).__name__}: {exc}")
            finally:
                was_connected = self._connected
                self._connected = False
                self._fail_pending("连接已断开")
                if was_connected:
                    await self._emit("qq.disconnected")

            if self._stop:
                break
            self.reconnect_count += 1
            self._log("info", f"{self.reconnect_delay:.0f}s 后重连（第 {self.reconnect_count} 次）")
            try:
                await asyncio.sleep(self.reconnect_delay)
            except asyncio.CancelledError:
                raise

    async def _connect_once(self) -> None:
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else None
        # websockets >= 13 用 additional_headers，更早的版本用 extra_headers
        try:
            self._ws = await self._websockets.connect(
                self.uri, additional_headers=headers)
        except TypeError:
            self._ws = await self._websockets.connect(
                self.uri, extra_headers=headers)

        self._connected = True
        self._log("info", f"QQ 连接成功: {self.uri}")

        # 先让接收循环跑起来，再广播 qq.connected。
        # 顺序不能反：接收循环负责把带 echo 的响应帧配对给等待方，如果插件在
        # qq.connected 回调里调 send_*_and_wait / get_group_list 这类要响应的接口，
        # 而接收循环还没开始读，那个请求会一直等到超时。
        recv = asyncio.ensure_future(self._recv_loop())
        hb = asyncio.ensure_future(self._heartbeat_loop()) if self.heartbeat else None
        await asyncio.sleep(0)   # 让出一次，确保 recv_loop 已经进到 await 上

        await self._emit("qq.connected")

        try:
            await recv
        finally:
            for task in (recv, hb):
                if task and not task.done():
                    task.cancel()
            if self._ws is not None:
                try:
                    await self._ws.close()
                except Exception:
                    pass
                self._ws = None

    async def _recv_loop(self) -> None:
        try:
            async for message in self._ws:
                try:
                    data = json.loads(message)
                except (json.JSONDecodeError, TypeError):
                    continue

                # API 响应（带 echo）先配对给等待方，别当事件发出去
                echo = data.get("echo")
                if echo and echo in self._pending:
                    future = self._pending.pop(echo)
                    if not future.done():
                        future.set_result(data)
                    continue

                try:
                    await self._dispatch(data)
                except Exception as exc:
                    self._log("error", f"事件派发出错: {type(exc).__name__}: {exc}")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # 连接被关掉时这里必然报错，属正常路径，交给 _run_forever 决定是否重连
            self._log("debug", f"接收循环结束: {type(exc).__name__}: {exc}")

    async def _heartbeat_loop(self) -> None:
        try:
            while not self._stop and self._ws is not None:
                await asyncio.sleep(self.heartbeat)
                try:
                    await self._ws.ping()
                except Exception as exc:
                    self._log("warning", f"心跳失败: {type(exc).__name__}: {exc}")
                    return
        except asyncio.CancelledError:
            return

    # ------------------------------------------------------------------
    # 事件派发
    # ------------------------------------------------------------------

    async def _dispatch(self, data: dict) -> None:
        await self._emit("qq.raw", data=data, conn=self)

        post_type = data.get("post_type")
        if post_type == "message" and data.get("message_type") == "group":
            gid = data.get("group_id")
            if not self.in_scope(gid):
                return
            sender = data.get("sender", {}) or {}
            uid = sender.get("user_id") or data.get("user_id")
            raw, text = _message_text(data)
            await self._emit(
                "qq.group_message",
                gid=gid, uid=uid, raw=raw, text=text,
                cmd=text.upper(),          # 现有插件都按大写匹配命令，省得各自 .upper()
                message_id=data.get("message_id"), sender=sender,
                data=data, conn=self,
            )

        elif post_type == "message" and data.get("message_type") == "private":
            # 私聊**不过 scope** —— 私聊没有群号可筛。插件自己按 uid / 来源群筛：
            # 比如 quiz_system 只认「审核群发起的临时会话」或内容恰为「开始答题」的私聊，
            # 那个判断要用到 sub_type 和 sender.group_id，所以 data 必须原样透传。
            sender = data.get("sender", {}) or {}
            uid = sender.get("user_id") or data.get("user_id")
            raw, text = _message_text(data)
            await self._emit(
                "qq.private_message",
                uid=uid, raw=raw, text=text, cmd=text.upper(),
                sub_type=data.get("sub_type"),
                message_id=data.get("message_id"), sender=sender,
                data=data, conn=self,
            )

        elif post_type == "notice" and data.get("notice_type") == "group_increase":
            gid = data.get("group_id")
            if not self.in_scope(gid):
                return
            await self._emit("qq.group_increase",
                             gid=gid, uid=data.get("user_id"),
                             sub_type=data.get("sub_type"),
                             operator_id=data.get("operator_id"),
                             data=data, conn=self)

        elif post_type == "notice" and data.get("notice_type") == "group_decrease":
            # 退群 / 被踢 / 自己退。sub_type: leave(主动退) kick(被踢) kick_me(机器人被踢)。
            # 「退群事件」功能就是挂在这条上：发告别消息 + 可选解绑。
            gid = data.get("group_id")
            if not self.in_scope(gid):
                return
            await self._emit("qq.group_decrease",
                             gid=gid, uid=data.get("user_id"),
                             sub_type=data.get("sub_type"),
                             operator_id=data.get("operator_id"),
                             data=data, conn=self)

        elif post_type == "notice" and data.get("notice_type") == "group_card":
            # 群名片被改。uid 是被改的人（也可能是机器人自己）。
            gid = data.get("group_id")
            if not self.in_scope(gid):
                return
            await self._emit("qq.group_card",
                             gid=gid, uid=data.get("user_id"),
                             card_new=data.get("card_new"), card_old=data.get("card_old"),
                             data=data, conn=self)

        elif post_type == "notice" and data.get("notice_type") == "group_admin":
            gid = data.get("group_id")
            if not self.in_scope(gid):
                return
            await self._emit("qq.group_admin",
                             gid=gid, uid=data.get("user_id"),
                             sub_type=data.get("sub_type"),
                             data=data, conn=self)

        elif post_type == "request" and data.get("request_type") == "group":
            # 入群申请。gid 是**要加入的那个群**，所以照 scope 筛 —— 和 group_increase
            # 保持一致（最接近的类比：都是「有人要进这个群」）。
            #
            # 注意由此产生的约束：scope 非空时，被审批的目标群必须列在里面，否则请求
            # 根本送不到插件，而且不报错。plugins/quiz_system 依赖这条路径放人入群。
            gid = data.get("group_id")
            if not self.in_scope(gid):
                return
            await self._emit(
                "qq.group_request",
                gid=gid, uid=data.get("user_id"),
                sub_type=data.get("sub_type"),
                comment=data.get("comment", ""), flag=data.get("flag"),
                data=data, conn=self,
            )

    async def _emit(self, event_name: str, **data) -> None:
        if not self.bus:
            return
        try:
            await self.bus.emit(event_name, **data)
        except Exception as exc:
            self._log("error", f"广播 {event_name} 失败: {type(exc).__name__}: {exc}")

    # ------------------------------------------------------------------
    # 出站：async 版本（在事件回调里用 await 调）
    # ------------------------------------------------------------------

    async def call_api(self, action: dict, timeout: Optional[float] = None) -> Optional[dict]:
        """
        发一条 OneBot action 并等响应。

        - `timeout=None`（默认）：只发不等响应，返回 None。用于发消息这类不关心
          结果的调用，不会因为后端不回声而挂住。
        - 给了 timeout：等响应，超时返回 None。
        未连接时抛 QQNotConnected。
        """
        if not self._connected or self._ws is None:
            raise QQNotConnected("QQ 未连接")
        payload = dict(action)
        if timeout is None:
            await self._ws.send(json.dumps(payload, ensure_ascii=False))
            return None

        echo = uuid.uuid4().hex
        payload["echo"] = echo
        future = self.runtime.loop.create_future()
        self._pending[echo] = future
        try:
            await self._ws.send(json.dumps(payload, ensure_ascii=False))
            return await asyncio.wait_for(future, timeout=timeout)
        except asyncio.TimeoutError:
            self._log("warning", f"等待响应超时（{timeout}s）: action={action.get('action')}")
            return None
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._log("warning", f"发送失败: {type(exc).__name__}: {exc}")
            return None
        finally:
            self._pending.pop(echo, None)

    async def send_group_msg(self, gid: int, message: str,
                             wait: bool = False, timeout: float = 5.0) -> Optional[dict]:
        return await self.call_api(act_send_group_msg(gid, message),
                                   timeout=timeout if wait else None)

    async def send_private_msg(self, uid: int, message: str,
                               wait: bool = False, timeout: float = 5.0) -> Optional[dict]:
        return await self.call_api(act_send_private_msg(uid, message),
                                   timeout=timeout if wait else None)

    async def delete_msg(self, message_id, wait: bool = False, timeout: float = 5.0):
        return await self.call_api(act_delete_msg(message_id),
                                   timeout=timeout if wait else None)

    async def send_like(self, uid: int, times: int = 1, timeout: float = 5.0) -> Optional[dict]:
        return await self.call_api(act_send_like(uid, times), timeout=timeout)

    async def set_group_ban(self, gid: int, uid: int, duration: int = 0,
                            wait: bool = False, timeout: float = 5.0):
        return await self.call_api(act_set_group_ban(gid, uid, duration),
                                   timeout=timeout if wait else None)

    async def set_group_whole_ban(self, gid: int, enable: bool = True,
                                  wait: bool = False, timeout: float = 5.0):
        return await self.call_api(act_set_group_whole_ban(gid, enable),
                                   timeout=timeout if wait else None)

    async def kick(self, gid: int, uid: int, reject_add_request: bool = False,
                   wait: bool = False, timeout: float = 5.0):
        return await self.call_api(act_set_group_kick(gid, uid, reject_add_request),
                                   timeout=timeout if wait else None)

    async def set_group_add_request(self, flag: str, approve: bool = True, reason: str = "",
                                    wait: bool = False, timeout: float = 5.0):
        return await self.call_api(act_set_group_add_request(flag, approve, reason),
                                   timeout=timeout if wait else None)

    async def get_group_list(self, timeout: float = 5.0) -> List[dict]:
        resp = await self.call_api(act_get_group_list(), timeout=timeout)
        if not resp or resp.get("status") != "ok":
            return []
        return resp.get("data") or []

    async def get_group_member_info(self, gid: int, uid: int, timeout: float = 5.0) -> Optional[dict]:
        resp = await self.call_api(act_get_group_member_info(gid, uid), timeout=timeout)
        if not resp or resp.get("status") != "ok":
            return None
        return resp.get("data")

    async def get_group_info(self, gid: int, timeout: float = 5.0) -> Optional[dict]:
        resp = await self.call_api(act_get_group_info(gid), timeout=timeout)
        if not resp or resp.get("status") != "ok":
            return None
        return resp.get("data")

    async def get_login_info(self, timeout: float = 5.0) -> Optional[dict]:
        resp = await self.call_api(act_get_login_info(), timeout=timeout)
        if not resp or resp.get("status") != "ok":
            return None
        return resp.get("data")

    async def set_group_card(self, gid: int, uid: int, card: str = "",
                             wait: bool = False, timeout: float = 5.0):
        """设置群名片。`wait=False` 时不等回执（「群名片更改」一次要改很多人，
        逐个等会把事件回调堵住）。"""
        return await self.call_api(act_set_group_card(gid, uid, card),
                                   timeout=timeout if wait else None)

    async def get_group_member_list(self, gid: int,
                                    timeout: float = 10.0) -> List[dict]:
        """群成员列表。空的列表可能是「群里真没人」，也可能是查询失败 ——
        两者都返回 []，调用方要区分的话自己看日志。"""
        resp = await self.call_api(act_get_group_member_list(gid), timeout=timeout)
        if not resp or resp.get("status") != "ok":
            return []
        return resp.get("data") or []

    async def get_stranger_info(self, uid: int, timeout: float = 5.0) -> Optional[dict]:
        resp = await self.call_api(act_get_stranger_info(uid), timeout=timeout)
        if not resp or resp.get("status") != "ok":
            return None
        return resp.get("data")

    # ------------------------------------------------------------------

    def _fail_pending(self, reason: str) -> None:
        """断线时让所有还在等的请求立刻失败，而不是干等到超时。"""
        for echo, future in list(self._pending.items()):
            if not future.done():
                future.set_exception(QQNotConnected(reason))
            self._pending.pop(echo, None)

    def _log(self, level: str, message: str) -> None:
        if not self.log:
            return
        try:
            getattr(self.log, level, self.log.info)(message)
        except Exception:
            pass

    def status(self) -> dict:
        return {
            "connected": self._connected,
            "uri": self.uri,
            "scope": sorted(self.scope),
            "reconnect_count": self.reconnect_count,
            "last_error": self.last_error,
            "pending_requests": len(self._pending),
        }

    def __repr__(self) -> str:
        return f"<QQConnection {self.uri} connected={self._connected}>"
