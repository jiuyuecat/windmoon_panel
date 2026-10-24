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
    3  自定义角色（QQ 号名单，建在「自定义命令」页的角色区里）
    4  仅面板管理员
    5  已绑定的用户（名下至少绑了一个玩家；自定义命令页专用的新档位）

`check_permission(level, ctx)` 是唯一的判定入口，别在业务代码里散着写 if。
"""

from typing import Any, Dict, List, Optional

from . import db

# ======================================================================
# 权限
# ======================================================================

PERM_EVERYONE = 0
PERM_GROUP_ADMIN = 1
PERM_GROUP_OWNER = 2
PERM_CUSTOM_ROLE = 3
PERM_PANEL_ADMIN = 4
PERM_BOUND = 5

PERM_LABELS = {
    PERM_EVERYONE: "所有人",
    PERM_GROUP_ADMIN: "群主及群管理员",
    PERM_GROUP_OWNER: "仅群主",
    PERM_CUSTOM_ROLE: "自定义角色",
    PERM_PANEL_ADMIN: "仅面板管理员",
    PERM_BOUND: "已绑定的用户",
}

#: 自定义命令编辑器里提供的档位（按这个顺序显示）。自定义角色 / 仅面板管理员
#: 不再对命令开放 —— 但角色档本身留着，远程命令、群名片放行还在用它。
COMMAND_PERMS = (PERM_EVERYONE, PERM_BOUND, PERM_GROUP_ADMIN, PERM_GROUP_OWNER)


def check_permission(level: int, *, is_panel_admin: bool = False,
                     group_role: str = "", custom_role_id: str = "",
                     roles: Optional[Dict[str, Any]] = None,
                     has_bound: bool = False) -> bool:
    """能不能执行。

    - level=4 只认面板管理员
    - level=3 要求这个人在 custom_role_id 对应的角色名单里
    - level=5 要求这个 QQ 名下绑了至少一个玩家（has_bound 由调用方查库后传入）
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
    if level == PERM_CUSTOM_ROLE:
        if not custom_role_id or not roles:
            return False
        role = (roles or {}).get(custom_role_id) or {}
        # 兼容两种存法：{"members": [...]} 或直接一个数组
        members = role.get("members") if isinstance(role, dict) else role
        return bool(members)
    return False          # 仅面板管理员档与未知档：除面板管理员外谁都不行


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
        "ws_enabled": True,
        "ws_host": "0.0.0.0",
        "ws_port": 24770,
        "heartbeat_timeout": 180,      # 秒；超过没心跳当作掉线
        # 进服 / 绑定行为
        "kick_unbound": True,          # 未绑定玩家进服是否拦下（绑定验证码流程的开关）
        "notify_bind": True,           # 绑定成功/解绑时通知游戏内
        "console_max": 500,            # 每台服务器保留多少条控制台记录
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

    # ---- 软件设置（对应 dp/app_options）----
    "app_options": {
        "auto_start_bridge": True,     # 面板启动时自动拉起 WS 服务
        "log_level": "info",
        "use_template_limit": False,
        "template_limit": 1,
        "command_limit": 5,            # 一条群消息最多触发几条自定义命令（防刷屏）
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
            "web_url": "",
        },
        # 可用占位符：#user #why #name #code #time <#social_account>
        "messages": {
            "bind_failed": "§c绑定失败：#why",
            "bind_success": "§a绑定成功！欢迎你，#name",
            "ub_bind_failed": "§c解绑失败：#why",
            "unbind_success": "§a已解除绑定",
            "unbound_social_account": "§e你还没有绑定账号，请加群获取验证码",
            "unbound_social_account_social_mode": "§e你还没有绑定账号",
            "unbind_kick": "§e你的账号已被解绑，请重新绑定",
        },
        "sac_options": {},             # 按社交账号的特殊设置（预留）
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

    # ---- 命令身份 / 自定义角色（对应 dp/role_config.json）----
    "roles": {
        "roles": {},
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
        "renamePassCustomRoleId": "",
    },

    # ---- 远程命令（对应 dp/robot.json 的 rconOptions）----
    # keys 是 EasyBot 的原始结构：[{key: 分组名, servers: [服务器 id, …]}]，
    # 面板按它渲染「命令分组」；下发时选中的分组决定命令发给哪些服。
    "console_options": {
        "keys": [],
        "image_mode": False,
        "permissions": PERM_GROUP_ADMIN,
        "custom_role_id": "",
        "forward_group": 0,            # 面板自加：控制台回显是否顺带发到某个群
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


def defaults(key: str) -> Any:
    """拿到一份默认值的**副本** —— 直接返回 DEFAULTS[key] 的话，调用方改了它就
    把默认值也改了，之后所有读取都会带着那份脏数据。"""
    import copy
    return copy.deepcopy(DEFAULTS.get(key))


def get(key: str) -> Any:
    """读配置：库里有就深合并到默认值上，保证老配置缺的新键也能取到默认值。"""
    value = db.get_config(key)
    if value is None:
        return defaults(key)
    base = defaults(key)
    if isinstance(base, dict) and isinstance(value, dict):
        return _deep_merge(base, value)
    return value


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
    """某台服务器的群服互通设置。没配过就返回一份关着的默认值。

    字段名与 EasyBot 的 `dp/sync.json` 里的 option 一一对应（含容易漏掉的那几个
    `server_sync_type` / `sync_message_amount` / `key_word`），迁移过来就能直接用。
    """
    options = (get("sync") or {}).get("options") or {}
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


def roles_all() -> Dict[str, Any]:
    return (get("roles") or {}).get("roles") or {}


def commands_all() -> Dict[str, Any]:
    return (get("commands") or {}).get("Commands") or {}


def command_list() -> List[dict]:
    """命令列表（带 id），按名称排序，方便页面直接渲染。"""
    items = []
    for cid, cmd in commands_all().items():
        if not isinstance(cmd, dict):
            continue
        items.append({"id": cid, **cmd})
    items.sort(key=lambda c: str(c.get("CommandName") or ""))
    return items
