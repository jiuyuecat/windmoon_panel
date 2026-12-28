"""core/mc/protocol.py 的帧构造与解析测试（纯逻辑，不碰数据库）。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.mc import protocol as P


class ProtocolTest(unittest.TestCase):
    def test_hello(self):
        frame = P.hello("3.0.3", 30, "sess-1")
        self.assertEqual(frame["op"], P.OP_HELLO)
        self.assertEqual(frame["version"], "3.0.3")
        self.assertEqual(frame["interval"], 30)
        self.assertEqual(frame["session_id"], "sess-1")
        self.assertEqual(frame["system"], "windmoon-panel")
        self.assertEqual(frame["dotnet"], "")

    def test_identify_success(self):
        frame = P.identify_success("生存服", [{"id": "s1", "name": "生存服"}])
        self.assertEqual(frame["op"], P.OP_IDENTIFY_SUCCESS)
        self.assertEqual(frame["server_name"], "生存服")
        self.assertEqual(frame["servers"], [{"id": "s1", "name": "生存服"}])
        # servers 参数默认为空列表，不应共享可变默认值
        a = P.identify_success("A")
        b = P.identify_success("B")
        a["servers"].append({"id": "x"})
        self.assertEqual(b["servers"], [])

    def test_packet_and_callback(self):
        one_way = P.packet("PING", foo=1)
        self.assertEqual(one_way, {"op": P.OP_PACKET, "exec_op": "PING", "foo": 1})
        self.assertNotIn("callback_id", one_way)
        with_id = P.packet("PING", "cb-1", foo=2)
        self.assertEqual(with_id["callback_id"], "cb-1")
        self.assertEqual(with_id["foo"], 2)
        cb = P.callback("cb-1", success=True, text="ok")
        self.assertEqual(cb["op"], P.OP_CALLBACK)
        self.assertEqual(cb["callback_id"], "cb-1")
        self.assertEqual(cb["text"], "ok")
        err = P.error_callback("cb-2", "E_NO_SERVER", "没找到服务器")
        self.assertEqual(err["op"], P.OP_CALLBACK)
        self.assertFalse(err["success"])
        self.assertEqual(err["error"], "E_NO_SERVER")
        self.assertEqual(err["message"], "没找到服务器")

    def test_run_command(self):
        frame = P.run_command("say hi", player_name="Steve",
                              enable_papi=True, as_player=False, callback_id="c1")
        self.assertEqual(frame["op"], P.OP_PACKET)
        self.assertEqual(frame["exec_op"], P.EXEC_RUN_COMMAND)
        self.assertEqual(frame["callback_id"], "c1")
        self.assertEqual(frame["command"], "say hi")
        self.assertEqual(frame["player_name"], "Steve")
        self.assertTrue(frame["enable_papi"])
        self.assertFalse(frame["as_player"])
        self.assertNotIn("callback_id", P.run_command("list"))

    def test_server_info_readings(self):
        good = {"success": True, "online": 3, "max": 20, "tps": 19.5,
                "memory_used": 1024, "max_memory": 4096, "extra": "ignored"}
        self.assertEqual(P.server_info_readings(good),
                         {k: good[k] for k in
                          ("online", "max", "tps", "memory_used", "max_memory")})
        # 显式 null 和 0 原样保留（不是「缺字段」）
        with_null = dict(good, tps=None, online=0)
        self.assertEqual(P.server_info_readings(with_null)["tps"], None)
        self.assertEqual(P.server_info_readings(with_null)["online"], 0)
        # 缺字段、失败帧、非法数值一律整份判不可用
        self.assertIsNone(P.server_info_readings(None))
        self.assertIsNone(P.server_info_readings(dict(good, success=False)))
        self.assertIsNone(P.server_info_readings({"success": True, "online": 1}))
        self.assertIsNone(P.server_info_readings(dict(good, online=-1)))
        self.assertIsNone(P.server_info_readings(dict(good, tps=float("nan"))))
        self.assertIsNone(P.server_info_readings(dict(good, tps="19.5")))

    def test_frame_text(self):
        self.assertEqual(P.frame_text({"text": "hi", "result": "r"}), "hi")
        self.assertEqual(P.frame_text({"result": "r"}), "r")
        self.assertEqual(P.frame_text({"message": "fallback"}, keys=("message",)),
                         "fallback")
        self.assertIsNone(P.frame_text(None))
        self.assertIsNone(P.frame_text({"text": "", "result": None}))
        self.assertEqual(P.frame_text({"text": 123}), "123")

    def test_parse(self):
        self.assertEqual(P.parse({"op": P.OP_HEARTBEAT}), {"op": P.OP_HEARTBEAT})
        self.assertIsNone(P.parse("not a dict"))
        self.assertIsNone(P.parse(None))
        self.assertIsNone(P.parse({"op": "4"}))
        self.assertIsNone(P.parse({}))
        # op 是整数即认骨架，不认识的 op 交给调用方处理
        self.assertEqual(P.parse({"op": 999}), {"op": 999})

    def test_new_callback_id_unique(self):
        ids = {P.new_callback_id() for _ in range(50)}
        self.assertEqual(len(ids), 50)
        self.assertTrue(all(len(i) == 32 for i in ids))


if __name__ == "__main__":
    unittest.main()
