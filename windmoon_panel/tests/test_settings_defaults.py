"""core/mc/settings.py 的 defaults / _deep_merge 只读测试（不读数据库）。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.mc import settings


class SettingsDefaultsTest(unittest.TestCase):
    def test_defaults_known_keys(self):
        self.assertEqual(settings.defaults("bridge")["ws_port"], 24770)
        self.assertEqual(settings.defaults("bridge")["ws_host"], "0.0.0.0")
        self.assertTrue(settings.defaults("bridge")["forward_enabled"])
        self.assertEqual(settings.defaults("command_admin_map"), {"qq": []})
        self.assertIn("basic", settings.defaults("bind_config"))
        self.assertEqual(settings.defaults("not_a_key"), None)

    def test_defaults_returns_deep_copy(self):
        d = settings.defaults("bridge")
        d["ws_port"] = 1
        d["ticket_template"] = "changed"
        self.assertEqual(settings.defaults("bridge")["ws_port"], 24770)
        self.assertNotEqual(settings.defaults("bridge")["ticket_template"], "changed")
        self.assertIsNot(settings.defaults("bridge"), settings.DEFAULTS["bridge"])

    def test_deep_merge(self):
        base = {"a": 1, "nested": {"x": 1, "y": 2}, "list": [1, 2]}
        override = {"nested": {"y": 20, "z": 30}, "list": [9], "new": True}
        merged = settings._deep_merge(base, override)
        self.assertEqual(merged, {"a": 1, "nested": {"x": 1, "y": 20, "z": 30},
                                  "list": [9], "new": True})
        # 不改动入参
        self.assertEqual(base["nested"], {"x": 1, "y": 2})
        self.assertEqual(override["nested"], {"y": 20, "z": 30})

    def test_deep_merge_edge_cases(self):
        self.assertEqual(settings._deep_merge({}, {}), {})
        self.assertEqual(settings._deep_merge({"a": 1}, None), {"a": 1})
        self.assertEqual(settings._deep_merge({"a": {"b": 1}}, {"a": None}),
                         {"a": None})
        self.assertEqual(settings._deep_merge({"a": 1}, {"a": {"b": 2}}),
                         {"a": {"b": 2}})

    def test_defaults_unchanged_by_tests(self):
        # 上面的用例只改副本，DEFAULTS 本体仍是原样
        self.assertEqual(settings.DEFAULTS["bridge"]["ws_port"], 24770)


if __name__ == "__main__":
    unittest.main()
