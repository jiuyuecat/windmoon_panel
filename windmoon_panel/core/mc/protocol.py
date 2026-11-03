"""
MC 桥接协议（面板侧）
=====================

协议沿用 EasyBot 的 `easybot-bridge`（Apache-2.0）：一条 WebSocket、JSON 文本帧、
顶层用整数 `op` 区分帧类型。改自研协议没有好处 —— MC 侧将来想换别的实现时，
照抄 EasyBot 的 SDK 就能接上，而我们的 Java 端也少写一套。

    0 Hello            服务端（面板）→ 客户端（MC 插件），连接建立后第一帧
    1 Identify         客户端 → 服务端，带服务器密钥
    2 HeartBeat        双向，保活
    3 IdentifySuccess  服务端 → 客户端，密钥校验通过
    4 Packet           双向，真正干活的一帧，用 `exec_op` 字符串区分动作
    5 CallBack         双向，对某个带 callback_id 的 Packet 的回应

`Packet` 帧如果带了 `callback_id`，对方**必须**回一帧 `CallBack`（同一个
callback_id）；不带就是单向通知，不用回。心跳、事件上报都是单向的。

字段名（`exec_op` / `player_name` / `callback_id` …）一律照抄 EasyBot，
不做「美化」—— 这样对不上账时可以直接拿它的 Java 源码比对。
"""

import uuid
from typing import Any, Dict, Optional

# ---- 帧类型 ----
OP_HELLO = 0
OP_IDENTIFY = 1
OP_HEARTBEAT = 2
OP_IDENTIFY_SUCCESS = 3
OP_PACKET = 4
OP_CALLBACK = 5

# ---- 面板 → MC 插件（`exec_op`）----
#: 让服务端跑一条命令。命令一律以**控制台身份**执行，回帧的 `result` 是命令回显；
#: `player_name` 只是 PAPI 变量的解析上下文（`enable_papi=true` 时生效）。
EXEC_RUN_COMMAND = "RUN_COMMAND"
EXEC_GET_SERVER_INFO = "GET_SERVER_INFO"
EXEC_PLAYER_LIST = "PLAYER_LIST"
EXEC_PAPI_QUERY = "PLACEHOLDER_API_QUERY"
EXEC_SEND_TO_CHAT = "SEND_TO_CHAT"
EXEC_SEND_TO_PLAYER = "SEND_TO_PLAYER"
EXEC_BIND_SUCCESS_NOTIFY = "BIND_SUCCESS_NOTIFY"
EXEC_UNBIND_NOTIFY = "UN_BIND_NOTIFY"
EXEC_CROSS_BIND_NOTIFY = "CROSS_BIND_NOTIFY"
EXEC_SYNC_SETTINGS_UPDATED = "SYNC_SETTINGS_UPDATED"
EXEC_KICK_PLAYER = "KICK_PLAYER"
EXEC_GET_PLAYER_SKIN = "GET_PLAYER_SKIN"

# ---- MC 插件 → 面板（`exec_op`）----
#: 玩家进服。带 callback_id，面板用它回「要不要踢、踢的话显示什么」。
EXEC_PLAYER_JOIN = "PLAYER_JOIN"
EXEC_REPORT_PLAYER = "REPORT_PLAYER"
EXEC_SERVER_STATE_CHANGED = "SERVER_STATE_CHANGED"
EXEC_DATA_RECORD = "DATA_RECORD"
EXEC_SYNC_MESSAGE = "SYNC_MESSAGE"
EXEC_SYNC_DEATH_MESSAGE = "SYNC_DEATH_MESSAGE"
EXEC_SYNC_ENTER_EXIT_MESSAGE = "SYNC_ENTER_EXIT_MESSAGE"
EXEC_QUERY_BIND_STATUS = "QUERY_BIND_STATUS"
EXEC_START_BIND = "START_BIND"
EXEC_CONFIRM_BIND = "CONFIRM_BIND"
EXEC_GET_BIND_INFO = "GET_BIND_INFO"
EXEC_IS_AUTHENTICATED = "IS_AUTHENTICATED"
#: 玩家在游戏里提交工单（`/wm feedback`）。带 callback_id，面板回
#: `{success, message}` —— 玩家看得见的那句话由面板给，文案只维护一份。
EXEC_SUBMIT_TICKET = "SUBMIT_TICKET"
#: 插件上报当前安装的插件清单（名/版本/是否启用）。启动后一次、之后定期一次，
#: 面板整份替换该服务器的快照 —— 「插件概览」页只读快照，不做历史版本。
EXEC_PLUGIN_LIST = "PLUGIN_LIST"

#: 面板回给 MC 插件的错误码。插件用它区分「面板明确拒绝了」和「网络断了」——
#: 前者不该重试，后者该重连。
ERR_BAD_TOKEN = "BAD_TOKEN"
ERR_NOT_READY = "NOT_READY"
ERR_UNKNOWN_OP = "UNKNOWN_OP"


def new_callback_id() -> str:
    """一次请求一个 id，用 uuid4 保证不会撞。"""
    return uuid.uuid4().hex


# ======================================================================
# 面板 → MC 插件
# ======================================================================

def hello(version: str, interval: int, session_id: str, system: str = "windmoon-panel") -> dict:
    """连接建立后服务端发的第一帧。

    `interval` 是建议的心跳间隔（秒）。EasyBot 的客户端会用它减去 10 秒作为自己的
    发送周期，所以这里给的是「多久没动静算掉线」，不是「多久发一次」。
    """
    return {
        "op": OP_HELLO,
        "version": version,
        "system": system,
        "dotnet": "",          # EasyBot 的字段，留着占位：客户端的日志会打它
        "session_id": session_id,
        "interval": int(interval),
    }


def identify_success(server_name: str, servers: Optional[list] = None) -> dict:
    """密钥校验通过的回应。

    `servers` 是面板里的服务器清单（`[{id, name}, …]`）—— 插件拿它做
    `/wm feedback` 的 Tab 补全：连上就有候选，连不上就没有，玩家照样能手打。
    """
    return {
        "op": OP_IDENTIFY_SUCCESS,
        "server_name": server_name,
        "support_get_plugin_list": False,
        "servers": list(servers or []),
    }


def heartbeat() -> dict:
    return {"op": OP_HEARTBEAT}


def packet(exec_op: str, callback_id: Optional[str] = None, **fields) -> dict:
    """构造一帧 Packet。`callback_id=None` 表示单向通知。"""
    body: Dict[str, Any] = {"op": OP_PACKET, "exec_op": exec_op}
    if callback_id:
        body["callback_id"] = callback_id
    body.update(fields)
    return body


def callback(callback_id: str, **fields) -> dict:
    """构造一帧 CallBack。"""
    body: Dict[str, Any] = {"op": OP_CALLBACK, "callback_id": callback_id}
    body.update(fields)
    return body


def error_callback(callback_id: str, code: str, message: str) -> dict:
    return callback(callback_id, success=False, error=code, message=message)


# ---- 具体动作（只包一层，省得调用方自己拼字段名）----

def run_command(command: str, player_name: str = "", enable_papi: bool = False,
                as_player: bool = False, callback_id: Optional[str] = None) -> dict:
    """让服务端执行命令，回帧带命令回显（`result`）。

    `player_name` 是 PAPI 变量的解析上下文，不是执行身份；确实需要玩家身份才跑得
    起来的命令才传 `as_player=True`（那条路的回显进玩家聊天栏，面板拿不到）。
    """
    return packet(EXEC_RUN_COMMAND, callback_id,
                  command=command, player_name=player_name or "",
                  enable_papi=bool(enable_papi), as_player=bool(as_player))


def papi_query(query_text: str, player_name: str = "", callback_id: Optional[str] = None) -> dict:
    return packet(EXEC_PAPI_QUERY, callback_id,
                  query_text=query_text, player_name=player_name or "")


def get_server_info(callback_id: Optional[str] = None) -> dict:
    return packet(EXEC_GET_SERVER_INFO, callback_id)


def get_player_list(callback_id: Optional[str] = None) -> dict:
    return packet(EXEC_PLAYER_LIST, callback_id)


def send_to_chat(text: str, callback_id: Optional[str] = None) -> dict:
    """往服务端聊天栏广播一条消息（不是玩家发言）。"""
    return packet(EXEC_SEND_TO_CHAT, callback_id, text=text)


def send_to_player(player_name: str, text: str, callback_id: Optional[str] = None) -> dict:
    """只发给某个玩家（绑定成功提示、私聊转发用）。"""
    return packet(EXEC_SEND_TO_PLAYER, callback_id, player_name=player_name, text=text)


def bind_success_notify(player_name: str, account_id: str, account_name: str) -> dict:
    """告诉服务端「这个玩家刚绑好了」—— 插件会广播，并据此放开进服拦截。"""
    return packet(EXEC_BIND_SUCCESS_NOTIFY, None,
                  player_name=player_name, account_id=str(account_id),
                  account_name=account_name)


def unbind_notify(player_name: str, kick_message: str = "") -> dict:
    """解绑通知。`kick_message` 非空时插件会把在线玩家踢下线。"""
    return packet(EXEC_UNBIND_NOTIFY, None,
                  player_name=player_name, kick_message=kick_message or "")


def cross_bind_notify(player_name: str, code: str, target_platform: str,
                      origin_platform: str = "qq") -> dict:
    """跨平台绑定确认码。插件据此提示玩家输 `/easybot confirm <code>`。"""
    return packet(EXEC_CROSS_BIND_NOTIFY, None,
                  player_name=player_name, code=code,
                  target_platform=target_platform, origin_platform=origin_platform)


def kick_player(player_name: str, reason: str, callback_id: Optional[str] = None) -> dict:
    return packet(EXEC_KICK_PLAYER, callback_id, player_name=player_name, reason=reason)


def get_player_skin(player_name: str, callback_id: Optional[str] = None) -> dict:
    return packet(EXEC_GET_PLAYER_SKIN, callback_id, player_name=player_name)


# ======================================================================
# 解析来自 MC 插件的帧
# ======================================================================

def parse(raw: Any) -> Optional[dict]:
    """校验一帧的骨架。不认识的帧返回 None，由调用方决定怎么记日志。"""
    if not isinstance(raw, dict):
        return None
    op = raw.get("op")
    if not isinstance(op, int):
        return None
    return raw


def op_of(frame: dict) -> int:
    return int(frame.get("op", -1))


def exec_op_of(frame: dict) -> str:
    return str(frame.get("exec_op") or "")


def callback_id_of(frame: dict) -> str:
    return str(frame.get("callback_id") or "")


def is_request(frame: dict) -> bool:
    """带了 callback_id 的 Packet 是请求，对方必须回一帧 CallBack。"""
    return bool(callback_id_of(frame))


def frame_text(resp: Optional[dict], keys=("text", "result")) -> Optional[str]:
    """从回帧里取第一个非空的文本字段，没有返回 None。

    插件的回帧字段名历史上不统一：PAPI 查询回 `text`、跑命令回 `result`、
    出错回 `message`。各调用方按自己关心的顺序传 `keys`，取值逻辑集中这一处。
    """
    if not isinstance(resp, dict):
        return None
    for key in keys:
        value = resp.get(key)
        if value:
            return str(value)
    return None
