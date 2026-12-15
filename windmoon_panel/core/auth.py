"""
AuthManager - 认证与用户管理核心
=================================

基于 YAML 存储用户账户，支持密码哈希、角色管理和会话校验。
"""

import os
import threading
import yaml
from pathlib import Path
from typing import Optional, Dict, Any
from datetime import datetime
from werkzeug.security import generate_password_hash, check_password_hash


DATA_DIR = Path(__file__).parent.parent / "data"
AUTH_FILE = DATA_DIR / "auth.yaml"


class AuthManager:
    """用户认证管理器

    面板是 gevent 且未打 monkey patch，写路径（改内存 + _save 落盘）可能从
    请求线程和后台线程同时进来，用一把 threading.Lock 串行化，避免两个写
    请求互相覆盖（后写盘的会把先写盘的改动整个冲掉）。
    """

    def __init__(self):
        # 可重入锁：首启引导的 setup_initial_admin() 要在锁内做二次检查，
        # 然后复用 create_user() 的建号/哈希逻辑 —— 两者必须共用同一把锁。
        self._lock = threading.RLock()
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
        """读账号表。

        **解析失败绝不能悄悄当成「没有用户」** —— 那会让 ensure_default_admin
        重建一个 admin/admin 并把整个文件覆盖掉，用户原来的密码和账号
        全没了，还查不出原因。所以这里把坏文件挪到一边（带时间戳），
        再抛出去：启动会带着明确的错误信息停下来，而不是继续用一个
        默认密码的账号假装一切正常。

        历史上正是这个「吞异常」把一份写坏的 auth.yaml 变成了静默的账号
        丢失：YAML 解析报错 → 当成空表 → 重建 admin/admin → 覆盖。
        """
        if not AUTH_FILE.exists():
            return {"users": {}}
        try:
            with open(AUTH_FILE, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
        except Exception as exc:
            broken = AUTH_FILE.with_name(
                "auth.broken-%s.yaml" % datetime.now().strftime("%Y%m%d-%H%M%S"))
            try:
                os.replace(AUTH_FILE, broken)
            except Exception:
                pass
            raise RuntimeError(
                "账号表 %s 解析失败（%s），已挪到 %s。"
                "请检查那个文件修好后放回来，或从备份恢复。"
                % (AUTH_FILE, exc, broken.name)
            ) from exc
        if not isinstance(data, dict):
            raise RuntimeError("账号表 %s 的内容不是字典（读到 %s），请检查。"
                               % (AUTH_FILE, type(data).__name__))
        users = data.get("users")
        if not isinstance(users, dict):
            raise RuntimeError("账号表 %s 的 users 段不是字典（读到 %s），请检查。"
                               % (AUTH_FILE, type(users).__name__))
        return data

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
        with self._lock:
            if self.user_exists(username):
                return False
            if not username or not password:
                return False

            self._data["users"][username] = {
                "password_hash": generate_password_hash(password),
                "role": role,
                "created_at": datetime.now().isoformat(),
                # 新用户默认一个插件都不给，由管理员在「用户管理」里逐个勾。
                # admin 角色不看这个名单（见 can_use_plugin）。
                "plugins": [],
                # 系统页面白名单（MC 的服务器列表 / 服务器状况及其子页……）。
                # 空 = 只有仪表盘，和 3.13.16 及以前普通用户能看到的范围一致。
                "pages": [],
            }
            self._save()
            return True

    def delete_user(self, username: str) -> bool:
        """删除用户"""
        with self._lock:
            if not self.user_exists(username):
                return False
            del self._data["users"][username]
            self._save()
            return True

    def rename_user(self, old_name: str, new_name: str) -> bool:
        """改名。除用户名外的一切字段（密码、角色、插件名单、注册时间）原样保留。

        用户表是个「用户名 -> 资料」的字典，key 就是用户名本身。直接
        `pop` 再塞回去会把这个人挪到列表末尾，用户管理页的排序就跟着跳，
        所以整体重建一遍、只换那一把 key，顺序不动。
        """
        with self._lock:
            if not self.user_exists(old_name):
                return False
            if new_name == old_name:
                return True
            if self.user_exists(new_name):
                return False
            users = self._data.get("users", {})
            self._data["users"] = {
                (new_name if k == old_name else k): v for k, v in users.items()
            }
            self._save()
            return True

    def change_password(self, username: str, new_password: str) -> bool:
        """修改密码"""
        with self._lock:
            user = self.get_user(username)
            if not user:
                return False
            user["password_hash"] = generate_password_hash(new_password)
            self._save()
            return True

    def change_role(self, username: str, new_role: str) -> bool:
        """修改用户角色"""
        with self._lock:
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
        """获取用户角色。用户不存在时返回空串（check_role 对空串一律拒绝，
        不会误放行）；用户存在但没有 role 字段时按 user 处理。"""
        user = self.get_user(username)
        return user.get("role", "user") if user else ""

    # ---- 插件权限（按用户） ----
    #
    # 每个普通用户有一份自己的插件名单，存在 auth.yaml 的 `plugins` 字段里。
    # 名单是「白名单」语义：在里面才能用，不在里面的一律看不到、也调不了
    # （侧边栏、插件页面、插件接口三处都由 main.py 的全局守卫统一执行）。
    # 管理员不走这份名单 —— 见 can_use_plugin。

    def get_plugins(self, username: str) -> list:
        """
        该用户被授权的插件名单。

        没配过的用户返回空列表，也就是「什么插件都没有」—— 这是有意为之的默认策略：
        新用户默认什么都不给，由管理员逐个勾选。老账户（这个功能之前建的）同样如此，
        所以升级后需要管理员补勾一次。
        """
        user = self.get_user(username)
        if not user:
            return []
        plugins = user.get("plugins")
        if not isinstance(plugins, (list, tuple)):
            return []
        return [str(p) for p in plugins if p]

    def set_plugins(self, username: str, plugins) -> bool:
        """整体替换该用户的插件名单（去重、保序、丢空值）。"""
        with self._lock:
            user = self.get_user(username)
            if not user:
                return False
            clean = []
            for page in (plugins or []):
                page = str(page).strip()
                if page and page not in clean:
                    clean.append(page)
            user["plugins"] = clean
            self._save()
            return True

    def can_use_plugin(self, username: str, plugin: str) -> bool:
        """能否使用某个插件。管理员永远可以；普通用户查自己的名单。"""
        user = self.get_user(username)
        if not user:
            return False
        if user.get("role", "user") == "admin":
            return True
        return str(plugin) in self.get_plugins(username)

    # ---- 系统页面权限（按用户） ----
    #
    # 和插件白名单一个思路：普通用户只能进名单里的系统页面（仪表盘始终可进，
    # 由 main.py 放行），名单为空就是「只剩仪表盘」—— 和 3.13.16 及以前普通
    # 用户能看到的范围一致。页面 key 来自侧边栏（mc_home、mc_page_stats_online
    # 之类），由 main.py 的 system_page_catalog() 提供并做写入白名单校验。

    def get_pages(self, username: str) -> list:
        """该用户被授权的系统页面名单。没配过 / 老账户都返回空列表。"""
        user = self.get_user(username)
        if not user:
            return []
        pages = user.get("pages")
        if not isinstance(pages, (list, tuple)):
            return []
        return [str(p) for p in pages if p]

    def set_pages(self, username: str, pages) -> bool:
        """整体替换该用户的系统页面名单（去重、保序、丢空值）。"""
        with self._lock:
            user = self.get_user(username)
            if not user:
                return False
            clean = []
            for page in (pages or []):
                page = str(page).strip()
                if page and page not in clean:
                    clean.append(page)
            user["pages"] = clean
            self._save()
            return True

    def can_use_page(self, username: str, page: str) -> bool:
        """能否访问某个系统页面。管理员永远可以；普通用户查自己的名单。"""
        user = self.get_user(username)
        if not user:
            return False
        if user.get("role", "user") == "admin":
            return True
        return str(page) in self.get_pages(username)

    def check_role(self, username: str, required_role: str) -> bool:
        """检查用户是否拥有指定角色（admin 同时拥有 user 权限）"""
        role = self.get_role(username)
        if required_role == "admin":
            return role == "admin"
        return role in ("admin", "user")

    def user_count(self) -> int:
        return len(self._data.get("users", {}))

    # ---- 首启引导状态 ----

    def is_setup_completed(self) -> bool:
        """首启引导是否已完成。写在 auth.yaml 的 meta.setup_completed，跨重启持久。"""
        meta = self._data.get("meta")
        return bool(isinstance(meta, dict) and meta.get("setup_completed"))

    def setup_initial_admin(self, username: str, password: str,
                            role: str = "admin") -> bool:
        """首启引导专用：原子地「确认未初始化 → 建管理员 → 标记完成」。

        整段在同一把锁内，两个并发的 /api/setup 请求只有一个能成功，
        防止引导页被抢注。密码哈希完全复用 create_user() 的现成逻辑。
        """
        with self._lock:
            # 二次检查：任何用户存在、或引导已完成，都不再允许建号
            if self.user_count() != 0:
                return False
            if self.is_setup_completed():
                return False
            if not self.create_user(username, password, role=role):
                return False
            self._data.setdefault("meta", {})["setup_completed"] = True
            self._save()
            return True

    # ---- 初始化默认管理员 ----

    def ensure_default_admin(self):
        """如果没有用户，自动创建默认管理员（非首启的兼容兜底）。

        首启不再走这里：main.py 改用 /setup 引导页建管理员，控制台也
        不再打印明文默认密码。
        """
        if self.user_count() == 0:
            self.create_user("admin", "admin", role="admin")
