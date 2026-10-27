"""
InviteManager - 邀请码管理系统
================================

基于 YAML 存储，支持一次性/多次使用邀请码，带有效期。
"""

import os
import threading
import yaml
import secrets
import string
from pathlib import Path
from datetime import datetime, timedelta
from typing import Optional, Dict, Any, List


DATA_DIR = Path(__file__).parent.parent / "data"
INVITE_FILE = DATA_DIR / "invites.yaml"


class InviteManager:
    """邀请码管理器

    写路径（改内存 + _save 落盘）用一把 threading.Lock 串行化：面板是 gevent
    且未打 monkey patch，「注册时核销邀请码」和「管理员建码」可能并发进来，
    不加锁的话后落盘的会把先落盘的改动整个冲掉。
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._ensure_file()
        self._data = self._load()

    def _ensure_file(self):
        if not DATA_DIR.exists():
            DATA_DIR.mkdir(parents=True)
        if not INVITE_FILE.exists():
            default = {
                "invites": {},
                "meta": {
                    "created_at": datetime.now().isoformat(),
                    "version": "1.0"
                }
            }
            with open(INVITE_FILE, "w", encoding="utf-8") as f:
                yaml.dump(default, f, allow_unicode=True, sort_keys=False)

    def _load(self) -> dict:
        try:
            with open(INVITE_FILE, "r", encoding="utf-8") as f:
                return yaml.safe_load(f) or {"invites": {}}
        except Exception:
            return {"invites": {}}

    def _save(self):
        with open(INVITE_FILE, "w", encoding="utf-8") as f:
            yaml.dump(self._data, f, allow_unicode=True, sort_keys=False)

    @staticmethod
    def generate_code(length: int = 16) -> str:
        """生成随机邀请码"""
        alphabet = string.ascii_uppercase + string.digits
        return ''.join(secrets.choice(alphabet) for _ in range(length))

    def create_invite(
        self,
        max_uses: int = 1,
        expires_days: Optional[int] = None,
        created_by: str = "system",
        note: str = ""
    ) -> str:
        """
        创建邀请码
        :param max_uses: 最大使用次数, 1=一次性, None=无限
        :param expires_days: 几天后过期, None=永不过期
        :return: 邀请码
        """
        code = self.generate_code()
        expires_at = None
        if expires_days is not None:
            expires_at = (datetime.now() + timedelta(days=expires_days)).isoformat()

        with self._lock:
            self._data["invites"][code] = {
                "created_at": datetime.now().isoformat(),
                "created_by": created_by,
                "max_uses": max_uses,
                "used_count": 0,
                "expires_at": expires_at,
                "note": note,
                "active": True,
                "used_by": [],
            }
            self._save()
        return code

    def validate(self, code: str) -> tuple[bool, str]:
        """
        验证邀请码是否可用
        返回 (is_valid, reason)
        """
        invite = self._data.get("invites", {}).get(code)
        if not invite:
            return False, "邀请码不存在"

        if not invite.get("active", True):
            return False, "邀请码已禁用"

        # 检查过期
        expires = invite.get("expires_at")
        if expires:
            try:
                exp = datetime.fromisoformat(expires)
                if datetime.now() > exp:
                    return False, "邀请码已过期"
            except Exception:
                pass

        # 检查使用次数
        max_uses = invite.get("max_uses")
        if max_uses is not None and invite.get("used_count", 0) >= max_uses:
            return False, "邀请码使用次数已达上限"

        return True, "验证通过"

    def use(self, code: str, used_by: str = "") -> tuple[bool, str]:
        """
        使用邀请码
        先调用 validate() 确认可用后再调用
        """
        valid, reason = self.validate(code)
        if not valid:
            return False, reason

        with self._lock:
            invite = self._data["invites"][code]
            invite["used_count"] = invite.get("used_count", 0) + 1
            if used_by:
                invite.setdefault("used_by", []).append({
                    "username": used_by,
                    "used_at": datetime.now().isoformat(),
                })
            self._save()
        return True, "使用成功"

    def list_invites(self) -> Dict[str, Any]:
        """列出所有邀请码。

        created_by、used_by 不往外送：页面不读（前者），后者还是个只增不减的
        数组，没必要每次全量拷给接口。存储里的记录保持原样。
        """
        hidden = ("created_by", "used_by")
        return {
            code: {k: v for k, v in invite.items() if k not in hidden}
            for code, invite in self._data.get("invites", {}).items()
        }

    def delete_invite(self, code: str) -> bool:
        """删除邀请码"""
        with self._lock:
            if code in self._data.get("invites", {}):
                del self._data["invites"][code]
                self._save()
                return True
            return False

    def toggle_invite(self, code: str) -> bool:
        """启用/禁用邀请码"""
        with self._lock:
            invite = self._data.get("invites", {}).get(code)
            if not invite:
                return False
            invite["active"] = not invite.get("active", True)
            self._save()
            return True
