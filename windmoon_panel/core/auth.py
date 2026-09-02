"""
AuthManager - 认证与用户管理核心
=================================

基于 YAML 存储用户账户，支持密码哈希、角色管理和会话校验。
"""

import os
import yaml
from pathlib import Path
from typing import Optional, Dict, Any
from datetime import datetime
from werkzeug.security import generate_password_hash, check_password_hash


DATA_DIR = Path(__file__).parent.parent / "data"
AUTH_FILE = DATA_DIR / "auth.yaml"


class AuthManager:
    """用户认证管理器"""

    def __init__(self):
        self._ensure_file()
        self._data = self._load()

    # ---- 数据持久化 ----

    @staticmethod
    def _ensure_file():
        if not DATA_DIR.exists():
            DATA_DIR.mkdir(parents=True)
        if not AUTH_FILE.exists():
            default = {
                "users": {},
                "meta": {
                    "created_at": datetime.now().isoformat(),
                    "version": "1.0"
                }
            }
            with open(AUTH_FILE, "w", encoding="utf-8") as f:
                yaml.dump(default, f, allow_unicode=True, sort_keys=False)

    @staticmethod
    def _load() -> dict:
        try:
            with open(AUTH_FILE, "r", encoding="utf-8") as f:
                return yaml.safe_load(f) or {"users": {}}
        except Exception:
            return {"users": {}}

    def _save(self):
        with open(AUTH_FILE, "w", encoding="utf-8") as f:
            yaml.dump(self._data, f, allow_unicode=True, sort_keys=False)

    # ---- 用户管理 ----

    def user_exists(self, username: str) -> bool:
        return username in self._data.get("users", {})

    def get_user(self, username: str) -> Optional[Dict[str, Any]]:
        return self._data.get("users", {}).get(username)

    def list_users(self) -> Dict[str, Dict[str, Any]]:
        return dict(self._data.get("users", {}))

    def create_user(self, username: str, password: str, role: str = "user") -> bool:
        """创建新用户，返回是否成功"""
        if self.user_exists(username):
            return False
        if not username or not password:
            return False

        self._data["users"][username] = {
            "password_hash": generate_password_hash(password),
            "role": role,
            "created_at": datetime.now().isoformat(),
        }
        self._save()
        return True

    def delete_user(self, username: str) -> bool:
        """删除用户"""
        if not self.user_exists(username):
            return False
        del self._data["users"][username]
        self._save()
        return True

    def change_password(self, username: str, new_password: str) -> bool:
        """修改密码"""
        user = self.get_user(username)
        if not user:
            return False
        user["password_hash"] = generate_password_hash(new_password)
        self._save()
        return True

    def change_role(self, username: str, new_role: str) -> bool:
        """修改用户角色"""
        user = self.get_user(username)
        if not user:
            return False
        user["role"] = new_role
        self._save()
        return True

    def verify_password(self, username: str, password: str) -> bool:
        """验证密码"""
        user = self.get_user(username)
        if not user:
            return False
        return check_password_hash(user["password_hash"], password)

    def get_role(self, username: str) -> str:
        """获取用户角色，默认 user"""
        user = self.get_user(username)
        return user.get("role", "user") if user else ""

    def check_role(self, username: str, required_role: str) -> bool:
        """检查用户是否拥有指定角色（admin 同时拥有 user 权限）"""
        role = self.get_role(username)
        if required_role == "admin":
            return role == "admin"
        return role in ("admin", "user")

    def user_count(self) -> int:
        return len(self._data.get("users", {}))

    # ---- 初始化默认管理员 ----

    def ensure_default_admin(self):
        """如果没有用户，自动创建默认管理员"""
        if self.user_count() == 0:
            self.create_user("admin", "admin", role="admin")
            print("[Auth] 默认管理员已创建: admin / admin")
            print("[Auth] 请尽快登录并修改默认密码!")
