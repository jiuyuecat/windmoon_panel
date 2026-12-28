"""core/plugin_update.py 的 zip 成员路径与安全校验测试（全在内存中构造 zip）。"""

import io
import sys
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import plugin_update as pu


def _make_zip(files):
    """files: list of (name, data, external_attr)。返回内存中的 ZipFile。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for item in files:
            name, data = item[0], item[1]
            attr = item[2] if len(item) > 2 else 0
            info = zipfile.ZipInfo(name)
            info.external_attr = attr
            zf.writestr(info, data)
    buf.seek(0)
    return zipfile.ZipFile(buf)


class ZipSafetyTest(unittest.TestCase):
    def test_check_member_path_normal(self):
        self.assertEqual(pu._check_member_path("plug/main.py", "plug/main.py"),
                         ("plug", "main.py"))
        self.assertEqual(pu._check_member_path("plug\\sub\\a.py", "plug/sub/a.py"),
                         ("plug", "sub", "a.py"))
        self.assertEqual(pu._check_member_path("./plug/main.py", "plug/main.py"),
                         ("plug", "main.py"))
        self.assertEqual(pu._check_member_path("plug//a/./b.py", "plug/a/b.py"),
                         ("plug", "a", "b.py"))

    def test_check_member_path_rejects_traversal(self):
        bad = [
            ("plug/main.py", ""),
            ("/etc/passwd", "/etc/passwd"),
            ("C:/Windows/win.ini", "C:/Windows/win.ini"),
            ("D:foo.txt", "D:foo.txt"),
            ("../evil.py", "../evil.py"),
            ("plug/../../evil.py", "plug/../../evil.py"),
            ("plug/a:stream.txt", "plug/a:stream.txt"),
            ("plug/..", "plug/.."),
        ]
        for raw, rel in bad:
            with self.subTest(raw=raw):
                with self.assertRaises(pu.PluginPackageError):
                    pu._check_member_path(raw, rel)

    def test_is_symlink(self):
        info = zipfile.ZipInfo("plug/link")
        info.external_attr = 0
        self.assertFalse(pu._is_symlink(info))
        info.external_attr = 0o100644 << 16  # 普通文件
        self.assertFalse(pu._is_symlink(info))
        info.external_attr = 0o120777 << 16  # 符号链接
        self.assertTrue(pu._is_symlink(info))

    def test_validated_entries_accepts_safe_zip(self):
        with _make_zip([
            ("plug/config.json", b"{}"),
            ("./plug/main.py", b"print(1)"),
            ("plug/sub\\helper.py", b"x=1"),
        ]) as zf:
            entries = pu._validated_entries(zf)
        self.assertEqual([e[1] for e in entries],
                         ["plug/config.json", "plug/main.py", "plug/sub/helper.py"])
        self.assertEqual(entries[1][2], ("plug", "main.py"))

    def test_validated_entries_rejects_symlink(self):
        with _make_zip([
            ("plug/config.json", b"{}"),
            ("plug/evil", b"/etc/passwd", 0o120777 << 16),
        ]) as zf:
            with self.assertRaisesRegex(pu.PluginPackageError, "符号链接"):
                pu._validated_entries(zf)

    def test_validated_entries_rejects_path_traversal(self):
        for bad_name in ("../evil.py", "/abs/evil.py", "C:/evil.py",
                         "plug/../../evil.py", "plug/a:b"):
            with self.subTest(name=bad_name):
                with _make_zip([("plug/config.json", b"{}"),
                                (bad_name, b"bad")]) as zf:
                    with self.assertRaises(pu.PluginPackageError):
                        pu._validated_entries(zf)

    def test_validated_entries_rejects_empty_zip(self):
        with _make_zip([]) as zf:
            with self.assertRaisesRegex(pu.PluginPackageError, "空"):
                pu._validated_entries(zf)


if __name__ == "__main__":
    unittest.main()
