"""
AuthManager - 认证与用户管理核心
=================================

基于 YAML 存储用户账户，支持密码哈希、角色管理和会话校验。
"""

import os
import re
import threading
import yaml
from pathlib import Path
from typing import Optional, Dict, Any, Tuple
from datetime import datetime
from werkzeug.security import generate_password_hash, check_password_hash

# 原子写（同目录临时文件 → fsync → os.replace）。core.jsonstore 只依赖标准库，
# 从这里 import 不会把第三方包提前拖进 core 包的初始化（见 core/__init__.py）。
from core.jsonstore import atomic_write_text


DATA_DIR = Path(__file__).parent.parent / "data"
AUTH_FILE = DATA_DIR / "auth.yaml"


# ======================================================================
# 用户名规则
# ======================================================================
# 只在**建号和改名**时校验（/api/setup、注册、管理员建号、管理员改名）；
# 历史账号是按老规则建的，登录时不走这里，不会被新规则拦在门外。
#
# 为什么要有规则：用户名会出现在日志、用户管理页、侧边栏、「xx 创建了用户 yy」
# 这类提示里，也会成为邀请码记录 / 文件名的一部分。允许 < > " ' & 之类的话，
# 一个叫 `<img src=x onerror=...>` 的账号就能把页面撑坏（XSS）；允许 / 和 \
# 则可能顺着某个把它当路径用的功能做目录穿越。

_USERNAME_MIN = 2
_USERNAME_MAX = 32
# 允许的字符（白名单）：ASCII 字母、数字、下划线、短横线、中文（基本区 + 扩展 A）。
# 「字母」按 ASCII 理解 —— 放开到全部 Unicode 字母的话，西里尔字母 а / e 与拉丁
# 字母长得一模一样，「аdmin」这种仿冒名就分不出来了。
_USERNAME_ALLOWED = re.compile(r"^[A-Za-z0-9_\-\u3400-\u4dbf\u4e00-\u9fff]+$")
# 明令禁止、要单独点名的字符（校验顺序上先于白名单，提示更直白）
_USERNAME_FORBIDDEN = '<>"\'&\\/'


def validate_username(name) -> Tuple[bool, str]:
    """新用户名合不合法。返回 (是否合法, 给用户看的原因)，合法时原因为空串。

    规则：2~32 个字符；只允许字母、数字、下划线、短横线和中文；
    空白以及 `< > " ' & \\ /` 等字符一律拒绝。空值、超长这些「老判断」也收进
    这里，四处调用点只用认这一个函数，规则以后只改一处。
    """
    name = "" if name is None else str(name)
    if not name:
        return False, "用户名不能为空"
    if len(name) < _USERNAME_MIN:
        return False, f"用户名太短（至少 {_USERNAME_MIN} 个字符）"
    if len(name) > _USERNAME_MAX:
        return False, f"用户名太长（最多 {_USERNAME_MAX} 个字符）"
    if any(ch.isspace() for ch in name):
        return False, "用户名不能包含空格、制表符等空白字符"
    bad = sorted({ch for ch in name if ch in _USERNAME_FORBIDDEN})
    if bad:
        return False, "用户名不能包含这些字符：" + " ".join(bad)
    if not _USERNAME_ALLOWED.match(name):
        return False, "用户名只能包含字母、数字、下划线、短横线和中文"
    return True, ""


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
    #
    # 两处落盘都走「同目录临时文件 → os.replace」（core.jsonstore.atomic_write_text）：
    # os.replace 在同一文件系统内是原子的，中途断电 / 被杀只会多留一个临时文件，
    # auth.yaml 要么是完整的旧内容、要么是完整的新内容。以前直接 open(..., 'w')，
    # 写到一半挂掉就是半个 YAML，下次启动 _load() 解析失败 → 整张账号表被挪走。
    #
    # safe_dump 而不是 dump：dump 按「任意 Python 对象」的规则走，能写出 safe_load
    # 读不回来的东西（自定义类的 tag）；读的那头一直是 safe_load，两头对称才保险。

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
            atomic_write_text(
                str(AUTH_FILE),
                yaml.safe_dump(default, allow_unicode=True, sort_keys=False))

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
        """把内存里的账号表原子地写回 auth.yaml（为什么不能直接覆盖写，见上方「数据持久化」）。"""
        text = yaml.safe_dump(self._data, allow_unicode=True, sort_keys=False)
        atomic_write_text(str(AUTH_FILE), text)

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
                # 会话版本号：改密码 / 改角色时 +1，让这个用户已签发的登录态作废
                # （见 get_session_version）。从 0 起。
                "session_version": 0,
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

        会话版本号**原样保留、不加 1**：改名不是安全事件，本人正在用的浏览器
        不该被踢下线（main.py 在管理员给自己改名时会同步更新 session 里的用户名）。
        他在别的浏览器上的旧 session 里还是旧名字，查无此人，自然就失效了。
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
        """修改密码。成功后该用户所有已登录的会话作废（见 get_session_version）。"""
        with self._lock:
            user = self.get_user(username)
            if not user:
                return False
            user["password_hash"] = generate_password_hash(new_password)
            user["session_version"] = self._version_of(user) + 1
            self._save()
            return True

    def change_role(self, username: str, new_role: str) -> bool:
        """修改用户角色。成功后该用户所有已登录的会话作废。

        改角色必须踢人：session 里的 role 是登录那一刻写进去的快照，被降级的管理员
        拿着旧 cookie 继续用，各处看到的前端状态都还是管理员。让旧 session 失效，
        他只能用新角色重新登录。同理升级成管理员后也要重新登录才拿到新身份。
        """
        with self._lock:
            user = self.get_user(username)
            if not user:
                return False
            user["role"] = new_role
            user["session_version"] = self._version_of(user) + 1
            self._save()
            return True

    def verify_password(self, username: str, password: str) -> bool:
        """验证密码"""
        user = self.get_user(username)
        if not user:
            return False
        return check_password_hash(user["password_hash"], password)

    @staticmethod
    def _version_of(user: dict) -> int:
        """一条用户记录里的会话版本号。没有 / 不是整数（被人手改坏了）都按 0。"""
        try:
            return int(user.get("session_version", 0))
        except (TypeError, ValueError):
            return 0

    def get_session_version(self, username: str) -> int:
        """该用户的会话版本号 —— 服务端吊销登录态的依据。

        main.py 登录时把它写进 session['sv']，之后每个请求拿 session 里的值和这里
        比：改密码 / 改角色会把它加 1，于是这个用户之前签发的所有 session 立刻
        对不上号、被清掉（管理员重置了某人的密码，那人手里的旧登录态不该继续有效；
        被降级的管理员更不能拿着旧 cookie 继续用管理员接口）。

        老账号没有这个字段，按 0 处理 —— 升级后已登录的人不会被集体踢下线。
        **用户不存在返回 -1**：真实版本号永远 ≥ 0，任何 session 都对不上，等于让
        被删用户的残留 cookie 立刻失效（以前那种 cookie 还能继续看仪表盘）。
        """
        user = self.get_user(username)
        if not user:
            return -1
        return self._version_of(user)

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
