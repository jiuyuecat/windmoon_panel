"""
InviteManager - 邀请码管理系统
================================

基于 YAML 存储，支持一次性/多次使用邀请码，带有效期。
"""

import logging
import os
import shutil
import threading
import yaml
import secrets
import string
from pathlib import Path
from datetime import datetime, timedelta
from typing import Optional, Dict, Any

# 原子写（同目录临时文件 → fsync → os.replace）。core.jsonstore 只依赖标准库，
# 从这里 import 不会把第三方包提前拖进 core 包的初始化（见 core/__init__.py）。
from core.jsonstore import atomic_write_text


DATA_DIR = Path(__file__).parent.parent / "data"
INVITE_FILE = DATA_DIR / "invites.yaml"

# 构造时没传 logger 的话退回到模块 logger（WARNING 以上至少会走 lastResort 打到 stderr）
_log = logging.getLogger(__name__)


class InviteManager:
    """邀请码管理器

    写路径（改内存 + _save 落盘）用一把 threading.Lock 串行化：面板是 gevent
    且未打 monkey patch，「注册时核销邀请码」和「管理员建码」可能并发进来，
    不加锁的话后落盘的会把先落盘的改动整个冲掉。

    `log` 可选：main.py 传面板的 logger，坏文件之类的 WARNING 才会进日志文件
    和「面板日志」页；不传就走模块 logger。
    """

    def __init__(self, log=None):
        self.log = log
        self._lock = threading.Lock()
        self._ensure_file()
        self._data = self._load()

    def _warn(self, message: str) -> None:
        logger = self.log or _log
        try:
            logger.warning(message)
        except Exception:
            pass

    # ---- 数据持久化 ----
    #
    # 落盘走「同目录临时文件 → os.replace」而不是直接 open(..., 'w')：os.replace 在
    # 同一文件系统内是原子的，中途断电 / 被杀只会多留一个临时文件，invites.yaml
    # 要么是完整的旧内容、要么是完整的新内容。
    #
    # safe_dump 而不是 dump：读的那头一直是 safe_load，两头都用 safe 系列才对称
    # （dump 按「任意 Python 对象」的规则走，能写出 safe_load 读不回来的东西）。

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
            atomic_write_text(
                str(INVITE_FILE),
                yaml.safe_dump(default, allow_unicode=True, sort_keys=False))

    def _load(self) -> dict:
        """读邀请码表。

        **解析失败绝不能悄悄当成空表** —— 那样下一次 _save() 就会把原文件整个
        覆盖掉，管理员发出去的邀请码全没了，还查不出原因（以前正是这么写的）。
        所以照 auth.py 的做法：先把坏文件挪到 invites.broken-<时间戳>.yaml、记一条
        WARNING，**再**返回空表。和 auth.py 不同的是这里不往上抛：邀请码不值得
        阻止面板启动，但原文件必须留一份。
        """
        try:
            with open(INVITE_FILE, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
        except Exception as exc:
            self._quarantine(f"解析失败（{type(exc).__name__}: {exc}）")
            return {"invites": {}}
        if data is None:
            # 空文件 / 只有注释：合法的「一张空表」
            return {"invites": {}}
        if not isinstance(data, dict):
            self._quarantine(f"内容不是字典（读到 {type(data).__name__}）")
            return {"invites": {}}
        invites = data.get("invites")
        if invites is None:
            data["invites"] = {}
        elif not isinstance(invites, dict):
            self._quarantine(f"invites 段不是字典（读到 {type(invites).__name__}）")
            return {"invites": {}}
        return data

    def _quarantine(self, why: str) -> None:
        """把读坏的 invites.yaml 挪到一边（带时间戳），别让下一次保存把它覆盖掉。"""
        broken = INVITE_FILE.with_name(
            "invites.broken-%s.yaml" % datetime.now().strftime("%Y%m%d-%H%M%S"))
        try:
            os.replace(INVITE_FILE, broken)
            saved = f"原文件已挪到 {broken.name}"
        except Exception:
            # 挪不动（Windows 上常见是文件被别的程序占着）：至少复制一份保住原件
            try:
                shutil.copy2(INVITE_FILE, broken)
                saved = f"原文件已复制为 {broken.name}（挪不动，原位那份下次保存会被覆盖）"
            except Exception:
                saved = "**原文件未能另存，下次保存会被覆盖，请立即手动备份 data/invites.yaml**"
        self._warn(
            f"邀请码表 {INVITE_FILE} {why}；{saved}；本次按空表启动"
            f"（管理员发出去的邀请码需要重新创建；修好那个文件后可以放回原位）")

    def _save(self):
        """把内存里的邀请码表原子地写回 invites.yaml（见上方「数据持久化」）。"""
        text = yaml.safe_dump(self._data, allow_unicode=True, sort_keys=False)
        atomic_write_text(str(INVITE_FILE), text)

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
        核销邀请码：「校验 + 计数 + 落盘」**整段在锁内**。

        原先是锁外 validate()、锁内只加计数：两个请求同时拿同一个一次性码注册，
        都先通过了校验，然后各加一次计数 —— 一个码注册出两个账号。校验挪进锁里
        之后，第二个请求拿到锁时看到的已经是加满的 used_count，当场拒绝。

        调用方不必先 validate()：这里会重新校验一遍，返回 (是否成功, 原因)。
        """
        with self._lock:
            valid, reason = self.validate(code)
            if not valid:
                return False, reason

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
