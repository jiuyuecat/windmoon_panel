"""
配置类接口：绑定设置 / 绑定查询 / 退群事件 / 群名片更改
======================================================

这四份配置的形状都是「一张表单 + 一段按服务器/按群的覆盖」，所以放一起。
字段名尽量照 EasyBot 的 dp 文件（bind_config.json / bind_query_config.json /
quit_options.json / robot.json 的改名部分），迁移时能直接搬、以后回头看也认得。

**保存策略**：整段替换而不是逐字段 patch。页面上每个区块是一整块表单，用户改完
点保存就回传整块 —— 逐字段对比反而会把「用户清空了某个输入框」当成「没改」。
覆盖类配置（按服务器/按群的）例外：那里「清空」的含义是「取消覆盖，回到全局」，
所以空值会被删键而不是存空串。
"""

from .. import db, settings
from ..ctx import server_options
from .common import atoi, body, fail, ok, truthy

# 六条消息模板：键名、页面标题、支持的占位符。
# 占位符是从 EasyBot 的 bind_config.json 实际内容里抄出来的，不是猜的：
#   #user 绑定的玩家名  #why 失败原因  #name 玩家名  #code 验证码  #time 过期时间
#   <#social_account> 社交账号（QQ 号）
MESSAGE_FIELDS = [
    ("bind_failed", "绑定失败", "#user #why"),
    ("bind_success", "绑定成功", "#user"),
    ("ub_bind_failed", "解除绑定失败", "#user #why"),
    ("unbind_success", "解除绑定成功", "#user"),
    ("unbound_social_account", "未绑定账号（验证码模式）", "#name #code #time"),
    ("unbound_social_account_social_mode", "未绑定账号（QQ 主动绑定模式）", "#name"),
    ("unbind_kick", "被解绑时的踢出提示", "<#social_account>"),
]

CODE_MODES = {0: "纯数字", 1: "数字 + 字母", 2: "纯字母"}
#: 两种模式的差别是「谁认人」：0 靠码认（码只出现在踢出提示里），1 靠游戏名认。
BIND_MODES = {0: "验证码（踢出提示里带码，群里发码）", 1: "游戏名（群里发游戏名）"}


# ======================================================================
# 绑定设置
# ======================================================================

def bind_get():
    cfg = settings.get("bind_config")
    return ok(
        basic=cfg.get("basic") or {},
        messages=cfg.get("messages") or {},
        server_messages=cfg.get("server_messages") or {},
        group_messages=cfg.get("group_messages") or {},
        fields=[{"key": k, "label": label, "placeholders": ph}
                for k, label, ph in MESSAGE_FIELDS],
        modes={"bind": {str(k): v for k, v in BIND_MODES.items()},
               "code": {str(k): v for k, v in CODE_MODES.items()}},
        servers=server_options(),
        groups=[{"group_id": g["group_id"], "name": g["name"]} for g in db.list_groups()],
        code_stats=db.stats()["codes"],
    )


def bind_save():
    """保存绑定设置。

    `scope` 决定改哪一份：
      - "global"  全局默认（basic + messages）
      - "server"  某台服务器的消息覆盖（server_messages[server_id]）
      - "group"   某个群的消息覆盖（group_messages[group_id]）
    覆盖只提交动过的消息键；值传空表示「这个键不覆盖」，会从覆盖表里删掉 ——
    否则一个空字符串会盖掉全局默认，游戏里就显示成一串空白。
    """
    payload = body()
    scope = str(payload.get("scope") or "global")

    if scope == "global":
        cfg = settings.get("bind_config")
        basic = dict(cfg.get("basic") or {})
        incoming = payload.get("basic")
        if isinstance(incoming, dict):
            if "mode" in incoming:
                basic["mode"] = atoi(incoming.get("mode"), basic.get("mode", 0), low=0, high=1)
            if "code_length" in incoming:
                basic["code_length"] = atoi(incoming.get("code_length"),
                                            basic.get("code_length", 4), low=3, high=8)
            if "code_mode" in incoming:
                basic["code_mode"] = atoi(incoming.get("code_mode"),
                                          basic.get("code_mode", 1), low=0, high=2)
            if "max_bind_count" in incoming:
                basic["max_bind_count"] = atoi(incoming.get("max_bind_count"),
                                               basic.get("max_bind_count", 2), low=0, high=100)
            if "code_life_time" in incoming:
                basic["code_life_time"] = atoi(incoming.get("code_life_time"),
                                               basic.get("code_life_time", 5), low=1, high=120)
            if "allow_unbind" in incoming:
                basic["allow_unbind"] = truthy(incoming.get("allow_unbind"))
            if "general_prefix" in incoming:
                basic["general_prefix"] = str(incoming.get("general_prefix") or "")
            if "bind_required_servers" in incoming:
                raw = incoming.get("bind_required_servers")
                if not isinstance(raw, list):
                    return fail("「必须绑定的服务器」必须是数组")
                known = {s["id"] for s in server_options()}
                basic["bind_required_servers"] = [str(s) for s in raw if str(s) in known]

        messages = dict(cfg.get("messages") or {})
        incoming_msgs = payload.get("messages")
        if isinstance(incoming_msgs, dict):
            for key, _label, _ph in MESSAGE_FIELDS:
                if key in incoming_msgs:
                    messages[key] = str(incoming_msgs.get(key) or "")
        settings.save("bind_config", {"basic": basic, "messages": messages})
        return ok(message="绑定设置已保存")

    if scope in ("server", "group"):
        key = "server_messages" if scope == "server" else "group_messages"
        target = str(payload.get("target") or "").strip()
        if not target:
            return fail("缺少目标" + ("服务器" if scope == "server" else "群号"))
        if scope == "server" and not any(s["id"] == target for s in server_options()):
            return fail("服务器不存在", 404)
        if scope == "group" and db.get_group(target) is None:
            return fail("群不存在", 404)

        cfg = settings.get("bind_config")
        table = dict(cfg.get(key) or {})
        incoming = payload.get("messages")
        if not isinstance(incoming, dict):
            return fail("messages 必须是对象")
        valid = {f[0] for f in MESSAGE_FIELDS}
        patch = {k: str(v or "") for k, v in incoming.items()
                 if k in valid and str(v or "").strip()}
        if patch:
            table[target] = patch
        else:
            table.pop(target, None)
        settings.save("bind_config", {key: table})
        return ok(message="已保存覆盖" if patch else "已清除该目标的覆盖，回到全局默认")


def bind_reset():
    """把绑定设置恢复成默认值。**只重置这一份配置**，不碰玩家数据。"""
    db.set_config("bind_config", settings.defaults("bind_config"))
    return ok(message="绑定设置已恢复默认")


# ======================================================================
# 绑定查询
# ======================================================================

def _normalize_allow_users(raw):
    """白名单有两种存法：EasyBot 默认是 `false`（不限制），配过则是一个列表。
    这里统一成列表（空列表 = 不限制），别把布尔直接当列表用。"""
    if raw in (None, "", False, 0):
        return []
    if isinstance(raw, str):
        raw = raw.replace("，", ",").replace("\n", ",").split(",")
    if isinstance(raw, dict):
        raw = list(raw.keys())
    if not isinstance(raw, list):
        return []
    return [str(x).strip() for x in raw if str(x).strip()]


def bind_query_get():
    cfg = settings.get("bind_query")
    cfg["allow_users"] = _normalize_allow_users(cfg.get("allow_users"))
    return ok(config=cfg)


def bind_query_save():
    payload = body()
    cfg = settings.get("bind_query")
    if "enable" in payload:
        cfg["enable"] = truthy(payload.get("enable"))
    if "enable_self" in payload:
        cfg["enable_self"] = truthy(payload.get("enable_self"))
    if "prefix" in payload:
        # 允许留空 —— EasyBot 的真实配置就是空串（触发词直接是「我的绑定」「查询」）。
        # 这里只做去空格，不硬塞一个默认值，否则迁移过来的行为会被改掉。
        cfg["prefix"] = str(payload.get("prefix") or "").strip()
    if "q_self" in payload:
        # 这两个**不能**留空：空串会让「等于自查词」退化成「所有消息都算查询」。
        cfg["q_self"] = str(payload.get("q_self") or "").strip() or "我的绑定"
    if "q_other" in payload:
        cfg["q_other"] = str(payload.get("q_other") or "").strip() or "查询"
    if "allow_users" in payload:
        cfg["allow_users"] = _normalize_allow_users(payload.get("allow_users"))
    settings.save("bind_query", cfg)
    return ok(message="绑定查询设置已保存", config=settings.get("bind_query"))


# ======================================================================
# 退群事件
# ======================================================================

QUIT_PLACEHOLDERS = "#member_id #names #group_name"


def quit_get():
    # 退群事件配置一次读齐再逐群索引（原来每群调一次 settings.quit_of，
    # 每次都开一遍 SQLite）。键的合并逻辑与 settings.quit_of 保持一致，
    # 包括「早期版本裸群号键」的回退。
    quit_opts = settings.quit_options_all()
    groups = []
    for g in db.list_groups():
        gid = str(g["group_id"])
        opt = quit_opts.get(f"qq.{gid}") or quit_opts.get(gid) or {}
        groups.append({
            "group_id": g["group_id"],
            "name": g["name"],
            "enabled": g["enabled"],
            "member_count": g["member_count"],
            **opt,
        })
    return ok(groups=groups, total=len(groups), placeholders=QUIT_PLACEHOLDERS)


def _quit_patch(payload) -> dict:
    fields = {}
    if "send_quit_message" in payload:
        fields["send_quit_message"] = truthy(payload.get("send_quit_message"))
    if "message" in payload:
        fields["message"] = str(payload.get("message") or "")
    if "social_account_unbind_on_exit" in payload:
        fields["social_account_unbind_on_exit"] = truthy(payload.get("social_account_unbind_on_exit"))
    return fields


def quit_save():
    payload = body()
    gid = str(payload.get("group_id") or "").strip()
    if not gid:
        return fail("缺少群号")
    if db.get_group(gid) is None:
        return fail("群不存在（先在「群组管理」里刷新一下群列表）", 404)
    fields = _quit_patch(payload)
    if not fields:
        return fail("没有要改的内容")

    options = dict(settings.quit_options_all())
    item = dict(options.get(f"qq.{gid}") or {})
    item.update(fields)
    options[f"qq.{gid}"] = item
    settings.save("quit_options", {"options": options})
    return ok(message="已保存", option=item)


# ======================================================================
# 群名片更改
# ======================================================================

def rename_get():
    # 拷一份再归一化：历史配置里可能存了非法匹配模式，返回前统一兜到 contains，
    # 但读取不该顺手改库（也不原地修改 settings.get 返回的对象）。
    cfg = dict(settings.get("rename_options") or {})
    cfg["groupMessageMatchMode"] = settings.rename_match_mode(
        cfg.get("groupMessageMatchMode"))
    return ok(config=cfg)


def rename_save():
    payload = body()
    cfg = settings.get("rename_options")
    bool_keys = ("enableModifyGroupNickName", "forceModifyGroupNickName",
                 "ignoreIfNameExists", "renamePassOwner", "renamePassAdmin",
                 "checkOnGroupMessage")
    for key in bool_keys:
        if key in payload:
            cfg[key] = truthy(payload.get(key))
    if "groupMessageMatchMode" in payload:
        cfg["groupMessageMatchMode"] = settings.rename_match_mode(
            payload.get("groupMessageMatchMode"))
    settings.save("rename_options", cfg)
    return ok(message="群名片设置已保存", config=settings.get("rename_options"))


ROUTES = [
    (bind_get, "/api/mc/admin/bind", ["GET"]),
    (bind_save, "/api/mc/admin/bind/save", ["POST"]),
    (bind_reset, "/api/mc/admin/bind/reset", ["POST"]),

    (bind_query_get, "/api/mc/admin/bind/query", ["GET"]),
    (bind_query_save, "/api/mc/admin/bind/query/save", ["POST"]),

    (quit_get, "/api/mc/admin/quit", ["GET"]),
    (quit_save, "/api/mc/admin/quit/save", ["POST"]),

    (rename_get, "/api/mc/admin/rename", ["GET"]),
    (rename_save, "/api/mc/admin/rename/save", ["POST"]),
]
