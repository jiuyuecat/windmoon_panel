"""
MC 桥接协议的假客户端（测试用）
===============================

模拟 WindmoonBridge 的行为，用来在没有 MC 服务端的情况下验证面板侧的桥：
握手 → 心跳 → 上报状态 → 上报事件 → 响应面板下发的命令。

    # 先拿到一台服务器的密钥（面板 → MC 服务器 → 复制密钥）
    python core/mc/tools/mc_fake_client.py --url ws://127.0.0.1:24770/mc/bridge --key wm_xxx

    # 只想看握手，不想持续上报
    python core/mc/tools/mc_fake_client.py --key wm_xxx --no-loop

命令行里能做的事（敲一行回车）：
    state                立刻上报一次状态
    chat <玩家> <内容>     模拟一条聊天同步
    join <玩家>           模拟一个玩家进服（会被面板按绑定策略决定放不放行）
    record <玩家> <内容>   模拟一条成就/记录上报
    cmd <命令>            让面板给「自己」下发一条命令（走面板 → 本客户端）
    quit                  退出

这个文件**不属于面板运行时**，只在调试时用；不会被任何生产代码 import。
"""

import argparse
import asyncio
import json
import os
import random
import string
import sys
import time
import uuid

try:
    import websockets
except ImportError:
    print("需要 websockets：pip install websockets")
    sys.exit(1)

from websockets.asyncio.client import connect


def _rid() -> str:
    return uuid.uuid4().hex


class FakeServer:
    """一台假 MC 服务端。"""

    def __init__(self, url: str, key: str, name: str, *, verbose: bool = False):
        self.url = url
        self.key = key
        self.name = name
        self.verbose = verbose
        self.ws = None
        self.interval = 30
        self.server_name = ""
        self._hb_task = None
        self._state_task = None

    # ------------------------------------------------------------------

    def log(self, msg: str) -> None:
        print(f"[{time.strftime('%H:%M:%S')}] {msg}")

    def trace(self, msg: str) -> None:
        if self.verbose:
            self.log(f"  · {msg}")

    async def send(self, frame: dict) -> None:
        await self.ws.send(json.dumps(frame, ensure_ascii=False))
        self.trace(f"→ {json.dumps(frame, ensure_ascii=False)[:200]}")

    # ------------------------------------------------------------------

    async def run(self, *, loop_forever: bool = True) -> None:
        async with connect(self.url, ping_interval=None, max_size=4 * 1024 * 1024) as ws:
            self.ws = ws
            self.log(f"已连接 {self.url}")

            async for raw in ws:
                if not await self._handle(raw):
                    break

            if self._hb_task:
                self._hb_task.cancel()
            if self._state_task:
                self._state_task.cancel()

    async def _handle(self, raw) -> bool:
        try:
            frame = json.loads(raw)
        except ValueError:
            self.log(f"收到无法解析的帧: {str(raw)[:200]}")
            return True
        self.trace(f"← {json.dumps(frame, ensure_ascii=False)[:300]}")

        op = frame.get("op")
        if op == 0:                       # Hello
            self.interval = int(frame.get("interval") or 30)
            self.log(f"面板版本 {frame.get('version')}，心跳间隔 {self.interval}s")
            await self._identify()
        elif op == 3:                     # IdentifySuccess
            self.server_name = frame.get("server_name") or ""
            self.log(f"✅ 鉴权通过，面板认识的服务器名：{self.server_name}")
            # EasyBot 的客户端是 interval-10 秒发一次，照抄这个习惯
            self._hb_task = asyncio.create_task(self._heartbeat())
            self._state_task = asyncio.create_task(self._state_loop())
        elif op == 4:                     # Packet（面板下发）
            await self._on_packet(frame)
        elif op == 5:                     # CallBack（面板回的）
            self.log(f"⬅ 收到回帧 callback_id={frame.get('callback_id')} "
                     f"{ {k: v for k, v in frame.items() if k not in ('op', 'callback_id')} }")
        elif op == 2:
            pass
        else:
            self.log(f"未知 op={op}")
        return True

    async def _identify(self) -> None:
        await self.send({
            "op": 1,
            "plugin_version": "2.0.0-fake",
            "server_description": f"{self.name}（测试客户端）",
            "token": self.key,
            "capabilities": {"papi": True, "command": True, "chat": True},
        })

    # ------------------------------------------------------------------

    async def _heartbeat(self) -> None:
        period = max(5, self.interval - 10)
        while True:
            await asyncio.sleep(period)
            try:
                await self.send({"op": 2})
            except Exception:
                return

    async def _state_loop(self) -> None:
        """每 20 秒上报一次状态，模拟真实插件的定时上报。"""
        while True:
            try:
                await self.report_state()
            except Exception:
                return
            await asyncio.sleep(20)

    def _fake_players(self, n: int = 5):
        return [f"FakePlayer{i}" for i in range(1, n + 1)]

    async def report_state(self, players=None) -> None:
        players = players if players is not None else self._fake_players()
        await self.send({
            "op": 4,
            "exec_op": "SERVER_STATE_CHANGED",
            "callback_id": "",
            "token": self.key,
            # EasyBot 这边 players 是个逗号分隔的字符串，我们也照这个来
            "players": ",".join(players),
            "online": len(players),
            "max": 100,
            "tps": round(random.uniform(19.5, 20.0), 2),
            "motd": "风月小镇 · 测试",
            "version": "Paper 1.21.11",
            "profile": {
                "os_name": "Windows 11",
                "jvm": "OpenJDK 64-Bit Server VM",
                "java_version": "21.0.1",
                "user_name": "test",
                "plugin_version": "2.0.0-fake",
                "max_memory": 4096,
                "memory_used": 1024,
                "memory_free": 3072,
                "memory_total": 4096,
                "cpu_name": "Fake CPU",
                "cpu_count": 8,
                "cpu_use": 12.5,
            },
        })
        self.log(f"已上报状态（{len(players)} 人在线）")

    async def player_join(self, name: str, uuid_: str = "") -> None:
        """模拟玩家进服。面板回 kick=true 就打印出来。"""
        cbid = _rid()
        await self.send({
            "op": 4,
            "exec_op": "PLAYER_JOIN",
            "callback_id": cbid,
            "player": {
                "player_name": name,
                "player_uuid": uuid_ or str(uuid.uuid4()),
                "ip": "1.2.3.4",
            },
        })
        # 回帧由 _handle 里 op=5 那条路打印

    async def chat(self, name: str, message: str) -> None:
        await self.send({
            "op": 4,
            "exec_op": "SYNC_MESSAGE",
            "callback_id": "",
            "player": {"player_name": name, "player_uuid": str(uuid.uuid4()),
                       "player_name_raw": name},
            "message": message,
        })
        self.log(f"已上报聊天：<{name}> {message}")

    async def record(self, name: str, text: str, type_: int = 5) -> None:
        await self.send({
            "op": 4,
            "exec_op": "DATA_RECORD",
            "callback_id": "",
            "name": name,
            "data": text,
            "type": type_,
            "token": self.key,
        })
        self.log(f"已上报记录：{name} {text}")

    async def query_bind(self, name: str) -> None:
        await self.send({
            "op": 4,
            "exec_op": "QUERY_BIND_STATUS",
            "callback_id": _rid(),
            "player_name": name,
        })
        self.log(f"已查询绑定状态：{name}")

    # ------------------------------------------------------------------

    async def _on_packet(self, frame: dict) -> None:
        """面板下发的动作。回一帧 CallBack（带了 callback_id 就必须回）。"""
        exec_op = frame.get("exec_op")
        cbid = frame.get("callback_id")

        if exec_op == "RUN_COMMAND":
            cmd = frame.get("command")
            ctx = frame.get("player_name")
            self.log(f"🖥 面板要求执行命令：{cmd}"
                     f"{'（变量按 ' + ctx + ' 解析）' if ctx else ''}"
                     f"{'（以玩家身份执行）' if frame.get('as_player') else '（控制台身份）'}")
            if cbid:
                await self.send({"op": 5, "callback_id": cbid,
                                 "success": True, "result": f"[假装执行了] {cmd}"})

        elif exec_op == "PLACEHOLDER_API_QUERY":
            text = frame.get("query_text")
            self.log(f"🔣 面板要求解析变量：{text}")
            if cbid:
                await self.send({"op": 5, "callback_id": cbid, "success": True,
                                 "text": f"<{text} 的值>"})

        elif exec_op == "PLAYER_LIST":
            names = self._fake_players()
            self.log("📋 面板要求在线玩家列表")
            if cbid:
                await self.send({"op": 5, "callback_id": cbid, "success": True,
                                 "list": [{"player_name": n,
                                           "player_uuid": str(uuid.uuid4())} for n in names]})

        elif exec_op == "BIND_SUCCESS_NOTIFY":
            self.log(f"🎉 面板通知绑定成功：{frame.get('player_name')} "
                     f"→ {frame.get('account_name')}")

        elif exec_op == "UN_BIND_NOTIFY":
            self.log(f"💔 面板通知已解绑：{frame.get('player_name')}"
                     f"{'（踢下线：' + frame['kick_message'] + '）' if frame.get('kick_message') else ''}")

        elif exec_op == "CROSS_BIND_NOTIFY":
            self.log(f"🔗 跨平台绑定确认码：{frame.get('player_name')} "
                     f"→ {frame.get('code')}")

        elif exec_op == "SEND_TO_CHAT":
            self.log(f"💬 面板要求广播：{frame.get('text')}")

        else:
            self.log(f"面板下发未实现的动作：{exec_op}")
            if cbid:
                await self.send({"op": 5, "callback_id": cbid, "success": False,
                                 "message": f"假客户端不支持 {exec_op}"})


# ======================================================================
# 命令行
# ======================================================================

async def _repl(client: FakeServer) -> None:
    print("\n可用命令：state / chat <玩家> <内容> / join <玩家> / record <玩家> <内容> / "
          "bind <玩家> / cmd <命令> / quit\n")
    loop = asyncio.get_running_loop()
    while True:
        try:
            line = await loop.run_in_executor(None, input, "> ")
        except (EOFError, KeyboardInterrupt):
            return
        parts = (line or "").strip().split(maxsplit=2)
        if not parts:
            continue
        head = parts[0].lower()

        if head in ("quit", "exit", "q"):
            return
        elif head == "state":
            await client.report_state()
        elif head == "chat" and len(parts) >= 3:
            await client.chat(parts[1], parts[2])
        elif head == "join" and len(parts) >= 2:
            await client.player_join(parts[1])
        elif head == "record" and len(parts) >= 3:
            await client.record(parts[1], parts[2])
        elif head in ("bind", "query") and len(parts) >= 2:
            await client.query_bind(parts[1])
        elif head == "cmd" and len(parts) >= 2:
            # 这条得由面板发给自己：去面板页面上点「远程命令」。
            # 这里只是提醒，避免以为敲了就有用。
            print("下发命令要从面板那边发起（远程命令页）；"
                  "本客户端只负责接收和回帧。")
        else:
            print("看不懂这条命令")


async def main() -> None:
    ap = argparse.ArgumentParser(description="MC 桥接协议假客户端")
    ap.add_argument("--url", default="ws://127.0.0.1:24770/mc/bridge",
                    help="面板 MC 桥地址")
    ap.add_argument("--key", required=True, help="服务器密钥（面板上生成）")
    ap.add_argument("--name", default="测试服", help="服务器名（仅用于显示）")
    ap.add_argument("--no-loop", action="store_true",
                    help="只握手 + 上报一次状态就退出")
    ap.add_argument("-v", "--verbose", action="store_true", help="打印每一帧")
    args = ap.parse_args()

    client = FakeServer(args.url, args.key, args.name, verbose=args.verbose)
    task = asyncio.create_task(client.run())

    if args.no_loop:
        await asyncio.sleep(3)
        task.cancel()
        return

    await asyncio.sleep(2)      # 等握手完
    await _repl(client)
    task.cancel()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
