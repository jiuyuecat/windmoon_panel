"""
QQ 接口（`core_api.qq` / `core_api.qq_sync`）
=============================================

系统层 QQ 连接对插件暴露的门面。

**为什么分成两个对象：**

    插件的事件回调跑在系统层的异步循环里。
        → 用 `await core_api.qq.send_group_msg(...)`
        → 千万别用 qq_sync，那会同步等待同一个循环，直接死锁。

    Flask 的请求线程（后台页面按钮）、插件的同步 init()
        → 用 `core_api.qq_sync.send_group_msg(...)`，内部投递到循环并等结果。

    qq_sync 在循环线程里被调用时会**抛错而不是挂住**（见 AsyncRuntime.call），
    所以万一用错了，你看到的是一个明确的报错，不是面板卡死。

两边方法名完全一致，就是防止用混：

    await core_api.qq.send_group_msg(gid, "hi")     # 回调里
    core_api.qq_sync.send_group_msg(gid, "hi")      # 请求线程里
"""

from typing import Any, Dict, List, Optional

from core.qq_connection import QQConnection, QQNotConnected


class QQAPI:
    """异步门面。给跑在事件循环里的插件回调使用。"""

    def __init__(self, log=None):
        self._conn: Optional[QQConnection] = None
        self.log = log

    def bind(self, conn: QQConnection) -> None:
        self._conn = conn

    # ---- 状态 ----

    @property
    def connection(self) -> Optional[QQConnection]:
        return self._conn

    def is_connected(self) -> bool:
        return bool(self._conn and self._conn.connected)

    def in_scope(self, gid) -> bool:
        """该群是否在连接层的作用域内。未连接时按「不在」处理。"""
        return bool(self._conn and self._conn.in_scope(gid))

    def status(self) -> Dict[str, Any]:
        if not self._conn:
            return {"connected": False, "uri": None, "scope": [],
                    "reconnect_count": 0, "last_error": "QQ 连接未启用"}
        return self._conn.status()

    def _require(self) -> QQConnection:
        if not self._conn:
            raise QQNotConnected("QQ 连接未启用")
        if not self._conn.connected:
            raise QQNotConnected("QQ 未连接")
        return self._conn

    # ---- 出站 ----

    async def send_group_msg(self, gid: int, message: str) -> None:
        """发群消息。不等后端响应。未连接时抛 QQNotConnected。"""
        await self._require().send_group_msg(gid, message)

    async def send_group_msg_and_wait(self, gid: int, message: str,
                                      timeout: float = 5.0) -> Optional[dict]:
        """发群消息并等后端响应，超时返回 None。"""
        return await self._require().send_group_msg(gid, message, wait=True, timeout=timeout)

    async def send_private_msg(self, uid: int, message: str) -> None:
        await self._require().send_private_msg(uid, message)

    async def delete_msg(self, message_id) -> None:
        await self._require().delete_msg(message_id)

    async def send_like(self, uid: int, times: int = 1,
                        timeout: float = 5.0) -> Optional[dict]:
        return await self._require().send_like(uid, times, timeout=timeout)

    async def set_group_ban(self, gid: int, uid: int, duration: int = 0) -> None:
        await self._require().set_group_ban(gid, uid, duration)

    async def set_group_whole_ban(self, gid: int, enable: bool = True) -> None:
        await self._require().set_group_whole_ban(gid, enable)

    async def kick(self, gid: int, uid: int, reject_add_request: bool = False) -> None:
        await self._require().kick(gid, uid, reject_add_request)

    async def set_group_add_request(self, flag: str, approve: bool = True,
                                    reason: str = "") -> None:
        """同意 / 拒绝一个入群请求。`flag` 来自 `qq.group_request` 事件。"""
        await self._require().set_group_add_request(flag, approve, reason)

    async def get_group_list(self, timeout: float = 5.0) -> List[dict]:
        return await self._require().get_group_list(timeout=timeout)

    async def get_group_member_info(self, gid: int, uid: int,
                                    timeout: float = 5.0) -> Optional[dict]:
        return await self._require().get_group_member_info(gid, uid, timeout=timeout)

    async def get_group_info(self, gid: int, timeout: float = 5.0) -> Optional[dict]:
        return await self._require().get_group_info(gid, timeout=timeout)

    async def get_login_info(self, timeout: float = 5.0) -> Optional[dict]:
        return await self._require().get_login_info(timeout=timeout)

    async def set_group_card(self, gid: int, uid: int, card: str = "",
                             wait: bool = False, timeout: float = 5.0):
        """设置群名片（空字符串 = 清除）。"""
        return await self._require().set_group_card(gid, uid, card,
                                                    wait=wait, timeout=timeout)

    async def get_group_member_list(self, gid: int,
                                    timeout: float = 10.0) -> List[dict]:
        return await self._require().get_group_member_list(gid, timeout=timeout)

    async def get_stranger_info(self, uid: int, timeout: float = 5.0) -> Optional[dict]:
        return await self._require().get_stranger_info(uid, timeout=timeout)


class QQSyncAPI:
    """
    同步门面。给 Flask 请求线程、插件的同步 init() 使用。

    每个方法都是把 QQAPI 的同名协程投到系统循环里等结果。签名一致是有意的：
    这样你在两种上下文之间搬运代码时，改的只是 `qq` → `qq_sync`。
    """

    def __init__(self, async_api: QQAPI, runtime, timeout: float = 10.0):
        self._api = async_api
        self._runtime = runtime
        self.timeout = timeout

    def _call(self, coro, what: str):
        return self._runtime.call(coro, timeout=self.timeout, what=what)

    # ---- 状态（同步，不经过循环，随便调）----

    def is_connected(self) -> bool:
        return self._api.is_connected()

    def in_scope(self, gid) -> bool:
        return self._api.in_scope(gid)

    def status(self) -> Dict[str, Any]:
        return self._api.status()

    # ---- 出站 ----

    def send_group_msg(self, gid: int, message: str):
        return self._call(self._api.send_group_msg(gid, message), "发送群消息")

    def send_group_msg_and_wait(self, gid: int, message: str, timeout: float = 5.0):
        return self._call(self._api.send_group_msg_and_wait(gid, message, timeout),
                          "发送群消息并等待响应")

    def send_private_msg(self, uid: int, message: str):
        return self._call(self._api.send_private_msg(uid, message), "发送私聊消息")

    def delete_msg(self, message_id):
        return self._call(self._api.delete_msg(message_id), "撤回消息")

    def send_like(self, uid: int, times: int = 1, timeout: float = 5.0):
        return self._call(self._api.send_like(uid, times, timeout), "点赞")

    def set_group_ban(self, gid: int, uid: int, duration: int = 0):
        return self._call(self._api.set_group_ban(gid, uid, duration), "禁言")

    def set_group_whole_ban(self, gid: int, enable: bool = True):
        return self._call(self._api.set_group_whole_ban(gid, enable), "全体禁言")

    def kick(self, gid: int, uid: int, reject_add_request: bool = False):
        return self._call(self._api.kick(gid, uid, reject_add_request), "踢人")

    def set_group_add_request(self, flag: str, approve: bool = True, reason: str = ""):
        return self._call(self._api.set_group_add_request(flag, approve, reason), "处理入群请求")

    def get_group_list(self, timeout: float = 5.0):
        return self._call(self._api.get_group_list(timeout), "获取群列表")

    def get_group_member_info(self, gid: int, uid: int, timeout: float = 5.0):
        return self._call(self._api.get_group_member_info(gid, uid, timeout), "获取群成员信息")

    def get_group_info(self, gid: int, timeout: float = 5.0):
        return self._call(self._api.get_group_info(gid, timeout), "获取群信息")

    def get_login_info(self, timeout: float = 5.0):
        return self._call(self._api.get_login_info(timeout), "获取登录信息")

    def set_group_card(self, gid: int, uid: int, card: str = "",
                       wait: bool = False, timeout: float = 5.0):
        return self._call(self._api.set_group_card(gid, uid, card, wait, timeout), "设置群名片")

    def get_group_member_list(self, gid: int, timeout: float = 10.0):
        return self._call(self._api.get_group_member_list(gid, timeout), "获取群成员列表")

    def get_stranger_info(self, uid: int, timeout: float = 5.0):
        return self._call(self._api.get_stranger_info(uid, timeout), "获取陌生人信息")
