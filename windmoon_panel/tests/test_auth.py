"""core/auth.py 的账号纯逻辑测试（DATA_DIR / AUTH_FILE 指向临时目录）。"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import auth


class AuthTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_dir = auth.DATA_DIR
        self._old_file = auth.AUTH_FILE
        auth.DATA_DIR = Path(self._tmp.name)
        auth.AUTH_FILE = auth.DATA_DIR / "auth.yaml"
        self.mgr = auth.AuthManager()

    def tearDown(self):
        auth.DATA_DIR = self._old_dir
        auth.AUTH_FILE = self._old_file
        self._tmp.cleanup()

    def test_validate_username(self):
        for good in ("ab", "admin_1", "九月cat", "a-b", "中文名"):
            with self.subTest(good=good):
                ok, reason = auth.validate_username(good)
                self.assertTrue(ok, reason)
                self.assertEqual(reason, "")
        for bad in ("", "a", "a" * 33, "a b", "a\tb", "<img>", 'a"b',
                    "a'b", "a&b", "a/b", "a\\b", "аdmin"):
            with self.subTest(bad=bad):
                ok, reason = auth.validate_username(bad)
                self.assertFalse(ok)
                self.assertTrue(reason)

    def test_create_user_and_verify_password(self):
        self.assertTrue(self.mgr.create_user("alice", "s3cret"))
        self.assertFalse(self.mgr.create_user("alice", "other"))  # 重名不覆盖
        self.assertFalse(self.mgr.create_user("", "pass"))
        self.assertFalse(self.mgr.create_user("bob", ""))
        self.assertTrue(self.mgr.verify_password("alice", "s3cret"))
        self.assertFalse(self.mgr.verify_password("alice", "wrong"))
        self.assertFalse(self.mgr.verify_password("nobody", "s3cret"))
        self.assertEqual(self.mgr.get_user("alice")["role"], "user")
        self.assertEqual(self.mgr.get_session_version("alice"), 0)
        # 密码不是明文落盘，且落盘后新实例仍能验证（原子写有效）
        self.assertNotIn("s3cret", auth.AUTH_FILE.read_text(encoding="utf-8"))
        self.assertTrue(auth.AuthManager().verify_password("alice", "s3cret"))

    def test_change_password_invalidates_sessions(self):
        self.assertTrue(self.mgr.create_user("bob", "old"))
        self.assertTrue(self.mgr.change_password("bob", "new"))
        self.assertFalse(self.mgr.verify_password("bob", "old"))
        self.assertTrue(self.mgr.verify_password("bob", "new"))
        self.assertEqual(self.mgr.get_session_version("bob"), 1)
        self.assertTrue(auth.AuthManager().verify_password("bob", "new"))
        self.assertEqual(auth.AuthManager().get_session_version("bob"), 1)
        self.assertFalse(self.mgr.change_password("ghost", "x"))

    def test_change_role_invalidates_sessions(self):
        self.assertTrue(self.mgr.create_user("carol", "pw"))
        self.assertTrue(self.mgr.change_role("carol", "admin"))
        self.assertEqual(self.mgr.get_user("carol")["role"], "admin")
        self.assertEqual(self.mgr.get_session_version("carol"), 1)
        # 改密码与改角色叠加版本号
        self.assertTrue(self.mgr.change_password("carol", "pw2"))
        self.assertEqual(self.mgr.get_session_version("carol"), 2)
        self.assertFalse(self.mgr.change_role("ghost", "admin"))

    def test_get_session_version(self):
        # 不存在的用户返回 -1，让被删账号残留的 cookie 立刻对不上号
        self.assertEqual(self.mgr.get_session_version("ghost"), -1)
        self.assertTrue(self.mgr.create_user("dave", "pw"))
        self.assertEqual(self.mgr.get_session_version("dave"), 0)
        # 手改坏版本号时按 0 处理，不抛异常
        self.mgr.get_user("dave")["session_version"] = "bad"
        self.assertEqual(self.mgr.get_session_version("dave"), 0)


if __name__ == "__main__":
    unittest.main()
