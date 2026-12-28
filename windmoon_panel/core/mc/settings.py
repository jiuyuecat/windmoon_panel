"""
mc_console 的配置层
==================

每一份配置对应 EasyBot 的一个 `dp/*.json` 文件，字段名尽量原样保留 ——
这样两边对得上，以后想回去查 EasyBot 的行为时不用做脑内翻译。

配置存在 `config` 表里（值是 JSON），读写走 `db.get_config` / `db.set_config`。
取配置一律走 `get(key)`：库里没有就用这里的默认值，**不会**因为缺键而 KeyError。
写配置走 `save(key, patch)`：字典按**浅合并**补进现有配置 ——
前端只提交动过的那几个字段是常态，整份替换会把手滑的请求变成「静默清空」。

## 权限模型（自定义命令 / 远程命令 / 白名单共用）

EasyBot 那边 `Permissions` 是个整数枚举，我们沿用整数但把含义写清楚：

    0  所有人
    1  群主及群管理员
    2  仅群主
    3  已绑定的用户（名下至少绑了一个玩家；has_bound 由调用方查库后传入）

历史上还有过 3=自定义角色 / 4=仅面板管理员 两档和一套 QQ 角色名单，
3.9.4 起整体废除（3.9.4 迁移会把旧数据里的 3/4 归到 1、5 重编号为 3）。

`check_permission(level, ctx)` 是唯一的判定入口，别在业务代码里散着写 if。
"""

import copy
import threading
import time
from typing import Any, Dict, List

from . import db

#: 配置读取的进程内 TTL 缓存。每条群消息会触发 10+N 次 get()，而每次 get 都
#: 要开一次 SQLite 连接并 deepcopy + 深合并默认值。缓存 1 秒足以挡住突发读取；
#: **不能无限缓存** —— 更新/迁移等别的进程可能直接改库，1 秒后自然读到新值，
#: 而本进程通过 save() 写入时立即失效对应 key。
_CACHE_TTL = 1.0
_CACHE: Dict[str, tuple] = {}
_CACHE_LOCK = threading.Lock()

# ======================================================================
# 权限
# ======================================================================

PERM_EVERYONE = 0
PERM_GROUP_ADMIN = 1
PERM_GROUP_OWNER = 2
PERM_BOUND = 3

def check_permission(level: int, *, is_panel_admin: bool = False,
                     group_role: str = "", has_bound: bool = False) -> bool:
    """能不能执行。

    - level=3 要求这个 QQ 名下绑了至少一个玩家（has_bound 由调用方查库后传入）
    - level=1/2 看群身份（OneBot 的 role: owner / admin / member）
    - 面板管理员**总是**放行。管理员被自己的机器挡住是最没道理的事。
    """
    if is_panel_admin:
        return True
    level = int(level or 0)
    if level == PERM_EVERYONE:
        return True
    if level == PERM_BOUND:
        return bool(has_bound)
    if level == PERM_GROUP_ADMIN:
        return group_role in ("owner", "admin")
    if level == PERM_GROUP_OWNER:
        return group_role == "owner"
    return False          # 未知档：除面板管理员外谁都不行


# ======================================================================
# 各份配置的默认值（字段名照 EasyBot 的 dp 文件）
# ======================================================================

DEFAULTS: Dict[str, Any] = {
    # ---- 面板自有：WS 桥 + 工单转发 ----
    # 这些是「每台服自己的设置」，**不进仓库** —— 落在 `data/mc/mc_core.db`
    # （已 gitignore，且 update.py 的保护清单里有 `data/mc/*`，永不写删）。
    # 2.3.0 之前它们写在插件目录的 config.json 里，而那个文件跟着仓库走，
    # 每次更新都会被仓库里的占位值盖掉。
    "bridge": {
        # 双向桥监听（改完要重启桥才生效，页面上点「保存」会自动重启）
        # 桥**一直开着**：没有开关。它是面板收 MC 服务器工单、远程命令的通道，
        # 关掉等于这些功能全废，没有「临时关一下」的场景。
        "ws_host": "0.0.0.0",
        "ws_port": 24770,
        "heartbeat_timeout": 180,      # 秒；超过没心跳当作掉线
        # 工单转发（MC 服务器内提交的反馈转到 QQ 群）
        "forward_enabled": True,
        "forward_group": 0,            # 转发到哪个 QQ 群；0 = 还没配
        "notify_online": True,         # 服务器上线往转发群说一声
        "notify_offline": True,        # 掉线也说一声
        # 工单文本模板；占位符 {time} {player} {server} {issue} {reported_by}
        "ticket_template": (
            "收到服务器内反馈：\n时间：{time}\nID/QQ：{player}\n"
            "服务器：{server}\n问题：{issue}"
        ),
    },

    # ---- 面板管理员在 QQ 群里的身份映射 ----
    # 面板的账号是**面板用户名**，跟 QQ 号没有天然对应关系，所以要让管理员在群里
    # 也享受最高权限（自定义命令的「仅面板管理员」档），只能在这里手动列出来。
    "command_admin_map": {
        "qq": [],
    },

    # ---- 绑定设置（对应 dp/bind_config.json）----
    # 字段与 EasyBot 的 dp/bind_config.json 逐一对应，不自己加字段 —— 迁移时整段
    # 搬过来就能用，也方便和原始文件对账。
    "bind_config": {
        "basic": {
            "mode": 0,                 # 0=进服拦截、码显示在踢出提示里；1=进服拦截、群里发游戏名
            "code_length": 4,
            "code_mode": 1,            # 0=纯数字 1=数字+字母 2=纯字母
            "bind_required_servers": [],   # 这些服务器要求必须绑定才能进
            "max_bind_count": 2,       # 一个 QQ 最多绑几个玩家；0 = 不限
            "code_life_time": 5,       # 分钟
            "allow_unbind": True,
            "general_prefix": "",
        },
        # 可用占位符：#user #why #name #code #time <#social_account>
        "messages": {
            "bind_failed": "§c绑定失败：#why",
            "bind_success": "§a绑定成功！欢迎你，#name",
            "ub_bind_failed": "§c解绑失败：#why",
            "unbind_success": "§a已解除绑定",
            "unbound_social_account": "§e你还没有绑定账号，请到群里发送「绑定 #code」完成绑定",
            "unbound_social_account_social_mode": "§e你还没有绑定账号",
            "unbind_kick": "§e你的账号已被解绑，请重新绑定",
        },
        "group_messages": {},          # 按群覆盖消息
        "server_messages": {},         # 按服务器覆盖消息
    },

    # ---- 绑定查询（对应 dp/bind_query_config.json）----
    # prefix 的真实值是**空串**（EasyBot 的 dp 文件里就是空的），所以触发词就是
    # 「我的绑定」「查询」本身。加前缀是给「同时有好几个机器人」的群准备的：
    # 填 `洛羽` 之后要发「洛羽我的绑定」才认，用来区分是谁管家。
    "bind_query": {
        "enable": True,
        "enable_self": True,
        "prefix": "",
        "allow_users": [],
        "q_self": "我的绑定",
        "q_other": "查询",
    },

    # ---- 自定义命令（对应 dp/command.json）----
    "commands": {
        "Commands": {},
    },

    # ---- 群聊远程命令（远程命令页的「关键词 → 服务器」规则）----
    # 与自定义命令分开存：这里的规则只做一件事 —— 去掉前缀，把剩下的原文
    # 当控制台命令发给指定服务器，不参与命令类型 / 图片 / 多账号那套逻辑。
    "remote_commands": {
        "rules": [],
    },

    # ---- 群服互通（对应 dp/sync.json，字段名与真实文件逐一对齐）----
    # EasyBot 那边一份 sync.json 的 option 有二十来个字段，这里一个不少地列出来，
    # 迁移时能整段搬过来，页面上也能按「消息 / 死亡 / 进退 / 双向」分块摆。
    "sync": {
        "options": {},
    },

    # ---- 退群事件（对应 dp/quit_options.json）----
    "quit_options": {
        "options": {},
    },

    # ---- 群名片更改（对应 dp/robot.json 的改名部分）----
    # 「放行」= 这些人不改名片。EasyBot 主程序不开源，语义按字段名推断。
    "rename_options": {
        "enableModifyGroupNickName": False,
        "forceModifyGroupNickName": False,
        "ignoreIfNameExists": True,
        "renamePassOwner": True,
        "renamePassAdmin": False,
        # 群聊消息检测：玩家每次在群里发消息都校验一次名片（独立于上面的进服总开关）
        "checkOnGroupMessage": False,
        # 群聊消息检测的匹配方式：contains=包含游戏 ID / strict=严格等于游戏 ID
        # 两种模式都不区分大小写；只认这两个值，其余归一化成 contains。
        "groupMessageMatchMode": "contains",
    },

    # ---- 图片模板：关键词（对应 dp/template_keywords.json）----
    "template_keywords": {
        "kvs": {},
    },

    # ---- 图片模板：模板设置（对应 dp/template_settings.json）----
    "template_settings": {
        "data": {},
    },
}


#: 群聊消息检测的匹配模式（都比较忽略大小写）
RENAME_MATCH_MODES = ("contains", "strict")


def rename_match_mode(value: Any) -> str:
    """归一化群名片匹配模式：只认 contains / strict，其它值一律回到 contains。"""
    mode = str(value or "").strip().lower()
    return mode if mode in RENAME_MATCH_MODES else "contains"


def defaults(key: str) -> Any:
    """拿到一份默认值的**副本** —— 直接返回 DEFAULTS[key] 的话，调用方改了它就
    把默认值也改了，之后所有读取都会带着那份脏数据。"""
    return copy.deepcopy(DEFAULTS.get(key))


def _invalidate(key: str) -> None:
    """本进程写完配置后立刻失效缓存，避免页面保存后 1 秒内读到旧值。"""
    with _CACHE_LOCK:
        _CACHE.pop(key, None)


def get(key: str) -> Any:
    """读配置：库里有就深合并到默认值上，保证老配置缺的新键也能取到默认值。

    合并结果按 key 缓存 1 秒（锁保护），**每次都返回深拷贝** —— 调用方经常直接
    改返回值里的字典（比如 `cfg["messages"].update(...)`），返回同一份引用会
    把缓存污染成「配置自己变了」。
    """
    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit is not None and now - hit[0] <= _CACHE_TTL:
            return copy.deepcopy(hit[1])

    value = db.get_config(key)
    if value is None:
        merged = defaults(key)
    else:
        base = defaults(key)
        if isinstance(base, dict) and isinstance(value, dict):
            merged = _deep_merge(base, value)
        else:
            merged = value
    with _CACHE_LOCK:
        _CACHE[key] = (now, copy.deepcopy(merged))
    return copy.deepcopy(merged)


def save(key: str, patch: Any) -> Any:
    """保存配置。

    - patch 是 dict 且现配置也是 dict：**浅合并**（顶层键逐个覆盖）。
      嵌套结构（messages / basic / options）由调用方整段提交 —— 页面上是一整块表单，
      本来就会整段回传，这里不再自作聪明地递归合并。
    - 其他情况：整份替换。
    """
    current = db.get_config(key)
    if current is None:
        current = defaults(key)
    if isinstance(patch, dict) and isinstance(current, dict):
        current = {**current, **patch}
    else:
        current = patch
    db.set_config(key, current)
    _invalidate(key)
    return current


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


# ======================================================================
# 常用便捷读取（避免业务代码到处 .get("basic", {}).get(...)）
# ======================================================================

def bind_basic() -> dict:
    return get("bind_config").get("basic") or {}


def bind_messages(server_id: str = "", group_id: str = "") -> dict:
    """取绑定消息模板。优先级：按服务器覆盖 → 按群覆盖 → 全局默认。"""
    cfg = get("bind_config")
    out = dict(cfg.get("messages") or {})
    if group_id:
        override = (cfg.get("group_messages") or {}).get(str(group_id))
        if isinstance(override, dict):
            out.update({k: v for k, v in override.items() if v})
    if server_id:
        override = (cfg.get("server_messages") or {}).get(str(server_id))
        if isinstance(override, dict):
            out.update({k: v for k, v in override.items() if v})
    return out


def sync_of(server_id: str) -> dict:
    """某台服务器的群服互通设置。没配过就返回一份关着的默认值。"""
    return sync_item(get("sync"), server_id)


def sync_item(raw: Any, server_id: str) -> dict:
    """从**已读出**的整份 sync 配置里取某台服务器的设置。

    和 `sync_of` 的区别是不再自己读库 —— 群消息要按服务器循环取各台的配置，
    调用方在循环外读一次 `get("sync")` 再逐台调这个，省掉每台一次 SQLite 打开。

    字段名与 EasyBot 的 `dp/sync.json` 里的 option 一一对应（含容易漏掉的那几个
    `server_sync_type` / `sync_message_amount` / `key_word`），迁移过来就能直接用。
    """
    options = (raw or {}).get("options") or {}
    item = options.get(str(server_id)) or {}
    return {
        # 违禁词
        "enable_prohibited_word_detection": False,
        "use_internal_prohibited_word_detection": True,
        "custom_prohibited_words": "",
        "replace_prohibited_word": False,
        # 游戏 → 群
        "enable_message": False,
        "enable_death": False,
        "enable_enter_exit": False,
        "message_template": "#server_name(#player_name)：#content",
        "death_template": "#server_name：#content",
        "join_template": "玩家[#player_name]加入了【#server_name】",
        "exit_template": "玩家[#player_name]退出了【#server_name】",
        # 群 → 游戏
        "enable_sync_to_server": False,
        "sync_type": 0,
        "sync_to_server_template": "",
        "group_to_server_template": "#nick：#content",
        # 双向（EasyBot 里是另一组开关，容易和上面那组搞混）
        "enable_sync_message_to_server": False,
        "enable_sync_death_to_server": False,
        "enable_sync_join_to_server": False,
        "enable_sync_exit_to_server": False,
        "sync_to_server_death_template": "",
        "sync_to_server_join_template": "",
        "sync_to_server_exit_template": "",
        "server_sync_type": 0,
        "sync_message_amount": -1,
        "key_word": "",
        "server_key_word": "",
        "notify_server_template": "[#server_name]<#player_name>:#content",
        # 目标
        "notify_groups": [],
        "notify_users": [],
        **item,
    }


def quit_of(group_id) -> dict:
    options = (get("quit_options") or {}).get("options") or {}
    item = options.get(f"qq.{group_id}") or options.get(str(group_id)) or {}
    return {
        "send_quit_message": False,
        "message": "",
        "social_account_unbind_on_exit": False,
        **item,
    }


def quit_options_all() -> Dict[str, dict]:
    return (get("quit_options") or {}).get("options") or {}


def commands_all() -> Dict[str, Any]:
    return (get("commands") or {}).get("Commands") or {}


def _command_sort_key(cmd: dict):
    """命令列表排序：有 Sort 的按数字，缺 Sort 的按名称排在后面。"""
    try:
        return (0, int(cmd.get("Sort")))
    except (TypeError, ValueError):
        return (1, str(cmd.get("CommandName") or ""))


def ensure_command_sort(commands_map: Dict[str, Any]) -> bool:
    """给缺 Sort 的老命令补上顺序（按当前有效顺序）。

    只在新建 / 复制 / 拖动排序时调用一次；补完后再保存整份 commands。
    返回是否改动过 commands_map。
    """
    if all(isinstance(v, dict) and _command_sort_key(v)[0] == 0
           for v in commands_map.values()):
        return False
    ordered = sorted(commands_map.items(),
                     key=lambda kv: _command_sort_key(kv[1] if isinstance(kv[1], dict) else {}))
    for i, (_cid, cmd) in enumerate(ordered):
        if isinstance(cmd, dict):
            cmd["Sort"] = i
    return True


def command_list() -> List[dict]:
    """命令列表（带 id），按 Sort 排序；老数据没有 Sort 时按名称。"""
    items = []
    for cid, cmd in commands_all().items():
        if not isinstance(cmd, dict):
            continue
        items.append({"id": cid, **cmd})
    items.sort(key=_command_sort_key)
    return items


def remote_command_rules() -> List[dict]:
    """远程命令页的群聊触发规则。"""
    return (get("remote_commands") or {}).get("rules") or []
