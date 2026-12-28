"""core/event_bus.py 的优先级、stop 短路、异常隔离与按 owner 注销测试。"""

import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import event_bus as eb


class EventBusTest(unittest.TestCase):
    def test_priority_order_and_stable_sort(self):
        bus = eb.EventBus()
        calls = []

        async def low(ev):
            calls.append("low")

        async def high1(ev):
            calls.append("high1")

        async def high2(ev):
            calls.append("high2")

        # 同优先级按注册先后，数值越小越先
        bus.register("test.event", low, priority=eb.PRIORITY_LOW)
        bus.register("test.event", high1, priority=eb.PRIORITY_HIGH)
        bus.register("test.event", high2, priority=eb.PRIORITY_HIGH)
        ev = asyncio.run(bus.emit("test.event", foo=1))
        self.assertEqual(calls, ["high1", "high2", "low"])
        self.assertFalse(ev.stopped)
        self.assertEqual(ev.foo, 1)
        self.assertEqual(ev.data, {"foo": 1})

    def test_stop_short_circuits_lower_priority(self):
        bus = eb.EventBus()
        calls = []

        async def blocker(ev):
            calls.append("blocker")
            ev.stop()

        async def later(ev):
            calls.append("later")

        bus.register("test.event", blocker, priority=eb.PRIORITY_SYSTEM)
        bus.register("test.event", later, priority=eb.PRIORITY_NORMAL)
        ev = asyncio.run(bus.emit("test.event"))
        self.assertTrue(ev.stopped)
        self.assertEqual(calls, ["blocker"])

    def test_sync_and_async_listeners_and_exception_isolation(self):
        bus = eb.EventBus()
        calls = []

        def sync_ok(ev):
            calls.append("sync")

        async def async_ok(ev):
            calls.append("async")

        def sync_boom(ev):
            raise ValueError("sync boom")

        async def async_boom(ev):
            raise RuntimeError("async boom")

        bus.register("test.event", sync_ok, priority=10)
        bus.register("test.event", sync_boom, priority=20)
        bus.register("test.event", async_boom, priority=30)
        bus.register("test.event", async_ok, priority=40)
        ev = asyncio.run(bus.emit("test.event"))
        self.assertEqual(calls, ["sync", "async"])
        self.assertFalse(ev.stopped)

    def test_register_replaces_same_function(self):
        bus = eb.EventBus()
        calls = []

        async def handler(ev):
            calls.append("called")

        bus.register("test.event", handler, priority=eb.PRIORITY_LOW)
        bus.register("test.event", handler, priority=eb.PRIORITY_SYSTEM)
        self.assertEqual(len(bus.listeners_of("test.event")), 1)
        self.assertEqual(bus.listeners_of("test.event")[0].priority, eb.PRIORITY_SYSTEM)
        asyncio.run(bus.emit("test.event"))
        self.assertEqual(calls, ["called"])

    def test_unregister_by_owner(self):
        bus = eb.EventBus()
        calls = []

        async def from_plugin_a(ev):
            calls.append("a")

        async def from_plugin_b(ev):
            calls.append("b")

        bus.register("x.event", from_plugin_a, owner="plugin_a")
        bus.register("y.event", from_plugin_a, owner="plugin_a")
        bus.register("x.event", from_plugin_b, owner="plugin_b")
        self.assertEqual(bus.unregister(owner="plugin_a"), 2)
        self.assertEqual(len(bus.listeners_of("x.event")), 1)
        self.assertEqual(bus.listeners_of("y.event"), [])
        asyncio.run(bus.emit("x.event"))
        self.assertEqual(calls, ["b"])
        # 只清空某事件的全部监听器
        self.assertEqual(bus.unregister(event_name="x.event"), 1)
        self.assertEqual(bus.listeners_of("x.event"), [])

    def test_event_is_command(self):
        ev = eb.Event("qq.group_message", {"cmd": ".封禁 Steve"})
        self.assertTrue(ev.is_command(".封禁"))
        self.assertFalse(ev.is_command(".封禁abc"))
        self.assertFalse(eb.Event("other", {}).is_command(".封禁"))
        self.assertTrue(eb.Event("qq.group_message", {"cmd": ".BAN Steve"})
                        .is_command(".ban"))
        with self.assertRaises(AttributeError):
            _ = ev.missing_field


if __name__ == "__main__":
    unittest.main()
