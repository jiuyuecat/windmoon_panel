"""update.py 的版本解析/比较与 main.py 的 _panel_update_is_newer 测试。

update.py 只用标准库，可以直接按文件路径加载；main.py 导入时会初始化认证系统并
读取真实 data/auth.yaml，所以这里用 AST 仅取出 _panel_update_is_newer 的函数定义在
隔离命名空间执行，绝不 import main.py、绝不碰用户本机数据。
"""

import ast
import importlib.util
import re
import sys
import unittest
from pathlib import Path

PANEL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PANEL_ROOT))


def _load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


U = _load_module(PANEL_ROOT / "update.py", "windmoon_update_for_tests")


def _load_panel_update_is_newer():
    tree = ast.parse((PANEL_ROOT / "main.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "_panel_update_is_newer":
            ns = {"re": re, "panel_updater": U}
            exec(compile(ast.Module(body=[node], type_ignores=[]),
                         "<main.py:_panel_update_is_newer>", "exec"), ns)
            return ns["_panel_update_is_newer"]
    raise AssertionError("main.py 中找不到 _panel_update_is_newer")


_panel_update_is_newer = _load_panel_update_is_newer()


class VersionTest(unittest.TestCase):
    def test_parse_version_text(self):
        self.assertEqual(U.parse_version_text("panel:\n  version: '3.13.23-DEV1'\n"),
                         "3.13.23-DEV1")
        self.assertEqual(U.parse_version_text("panel:\n  version: 3.13.22\n"),
                         "3.13.22")
        self.assertEqual(U.parse_version_text("panel:\n  version: '3.9.0-DEV01'\n"),
                         "3.9.0-DEV1")
        self.assertIsNone(U.parse_version_text("不含有版本号的配置"))
        self.assertIsNone(U.parse_version_text(None))
        self.assertIsNone(U.parse_version_text(""))

    def test_version_key(self):
        self.assertEqual(U.version_key("3.9.0"), (3, 9, 0))
        self.assertEqual(U.version_key("3.9"), (3, 9, 0))
        self.assertEqual(U.version_key("3"), (3, 0, 0))
        # version_key 供迁移脚本排序用（脚本名都是纯数字），带后缀时按所有数字段取键
        self.assertEqual(U.version_key("3.13.23-DEV1"), (3, 13, 23, 1))
        self.assertLess(U.version_key("3.9.4"), U.version_key("3.11.10"))

    def test_compare_versions(self):
        self.assertEqual(U.compare_versions("3.13.22", "3.13.22"), 0)
        self.assertEqual(U.compare_versions("3.13.22", "3.13.21"), 1)
        self.assertEqual(U.compare_versions("3.9.0", "3.10.0"), -1)
        # 预发布排在正式版前，DEV 序号越大越新
        self.assertEqual(U.compare_versions("3.13.18", "3.13.19-DEV1"), -1)
        self.assertEqual(U.compare_versions("3.13.19-DEV1", "3.13.19-DEV2"), -1)
        self.assertEqual(U.compare_versions("3.13.19-DEV2", "3.13.19"), -1)
        self.assertEqual(U.compare_versions("3.13.19", "3.13.19-DEV2"), 1)
        self.assertEqual(U.compare_versions("3.13.19-DEV1", "3.13.19-DEV1"), 0)

    def test_panel_update_is_newer(self):
        # 正式版更新始终算更新
        self.assertTrue(_panel_update_is_newer("3.13.22", "3.13.21", False))
        self.assertFalse(_panel_update_is_newer("3.13.21", "3.13.22", False))
        self.assertFalse(_panel_update_is_newer("3.13.22", "3.13.22", False))
        # DEV 版默认不算更新，include_dev=True 才算
        self.assertFalse(_panel_update_is_newer("3.13.23-DEV1", "3.13.22", False))
        self.assertTrue(_panel_update_is_newer("3.13.23-DEV1", "3.13.22", True))
        # 同一主版本号下 DEV 排正式版之前
        self.assertFalse(_panel_update_is_newer("3.13.22-DEV5", "3.13.22", True))
        self.assertTrue(_panel_update_is_newer("3.13.22-DEV2", "3.13.22-DEV1", True))
        # 空串/坏值不抛异常（空 latest 的兜底键为 (0,)，不算更新）
        self.assertFalse(_panel_update_is_newer("", "3.13.22", True))
        self.assertFalse(_panel_update_is_newer("bad", "3.13.22", True))


if __name__ == "__main__":
    unittest.main()
