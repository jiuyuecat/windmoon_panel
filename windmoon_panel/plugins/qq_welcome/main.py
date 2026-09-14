"""
入群欢迎
========

新人进群时发欢迎语。**每个群可以单独设置不同的欢迎语。**

为什么不复用「群聊控制」组件：那个的形状是「这个群开不开」的一维白名单，
而这里每个群还带一段自己的文案，是「每群一组配置」。硬塞进去会把那个组件
（已有 5 个插件在用）的存储格式和页面都改复杂，不划算。
将来如果有第二个插件也需要「每群一组配置」，再把公共部分抽出来更合适 ——
那时有两个真实用例，抽象才看得清。

存储在本插件 config.json 的 `welcome.groups`：

    {
      "welcome": {
        "groups": {
          "619473451": {"enabled": true, "message": "欢迎 [CQ:at,qq={uid}] 加入~"}
        }
      }
    }

**白名单语义：没配置的群不发欢迎语。** 和群聊控制一致 —— 新群不会莫名其妙
被机器人开口。

消息里的 `{uid}` 会替换成新成员的 QQ 号；可以直接写 CQ 码。
"""

import os

_core = None
_log = None
_CONFIG_PATH = None

CONFIG_SECTION = "welcome"
EVENT = "qq.group_increase"


def _load_groups() -> dict:
    """读配置里的每群设置。文件坏了就当作「什么都没配」，不影响插件运行。"""
    data = _core.load_json(_CONFIG_PATH, {})
    section = data.get(CONFIG_SECTION) if isinstance(data, dict) else None
    groups = section.get("groups") if isinstance(section, dict) else None
    return groups if isinstance(groups, dict) else {}


def _save_groups(groups: dict) -> bool:
    """只改 welcome 段，别的段（main 等）原样保留。"""
    data = _core.load_json(_CONFIG_PATH, {})
    if not isinstance(data, dict):
        data = {}
    section = data.get(CONFIG_SECTION)
    if not isinstance(section, dict):
        section = {}
    section["groups"] = groups
    data[CONFIG_SECTION] = section
    return _core.save_json(_CONFIG_PATH, data)


def _entry_for(groups: dict, gid):
    """JSON 的键必然是字符串，所以先按 str 查、再按原值兜底。"""
    entry = groups.get(str(gid))
    if entry is None:
        entry = groups.get(gid)
    return entry if isinstance(entry, dict) else None


def _render(template: str, uid) -> str:
    """
    套模板。模板里写了别的花括号（比如复制的 CQ 码里混进 `{...}`）会让
    str.format 抛 KeyError —— 那种情况下按原文发，总比一条欢迎语都发不出去好。
    """
    try:
        return template.format(uid=uid)
    except (KeyError, IndexError, ValueError) as e:
        _warn(f"欢迎语模板里有无法识别的占位符（{e}），已按原文发送")
        return template


async def _on_group_increase(ev):
    groups = _load_groups()
    entry = _entry_for(groups, ev.gid)
    if not entry or not entry.get("enabled"):
        return
    template = str(entry.get("message") or "").strip()
    if not template:
        return
    await _core.qq.send_group_msg(ev.gid, _render(template, ev.uid))


def _register_page(api_obj):
    from flask import request, jsonify
    from .web.page import get_html

    def load_groups():
        groups = _load_groups()
        configured = [int(g) for g in groups.keys() if str(g).lstrip("-").isdigit()]

        # 拉群列表 + 缓存群名这一段和群聊控制页面共用
        rows, connected, notice = _core.group_control.fetch_groups(configured)

        out = []
        for row in rows:
            entry = _entry_for(groups, row["id"]) or {}
            out.append({
                "id": row["id"],
                "name": row["name"],
                "source": row["source"],
                "enabled": bool(entry.get("enabled")),
                "message": str(entry.get("message") or ""),
            })
        return jsonify({
            "success": True,
            "groups": out,
            "configured": configured,
            "connected": connected,
            "notice": notice,
        })

    def save_groups():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or not isinstance(payload.get("groups"), list):
            return jsonify({"success": False,
                            "message": '请求体必须是 {"groups": [{id, enabled, message}, ...]}'}), 400

        groups = {}
        for item in payload["groups"]:
            if not isinstance(item, dict):
                return jsonify({"success": False, "message": "groups 里的项必须是对象"}), 400
            try:
                gid = int(item.get("id"))
            except (TypeError, ValueError):
                return jsonify({"success": False,
                                "message": f"不是合法的群号: {item.get('id')!r}"}), 400
            enabled = bool(item.get("enabled"))
            message = str(item.get("message") or "").strip()
            # 勾了启用却没写文案 = 发不出去，属于配置错误，早点拦下来
            if enabled and not message:
                return jsonify({"success": False,
                                "message": f"群 {gid} 勾了启用但没写欢迎语"}), 400
            groups[str(gid)] = {"enabled": enabled, "message": message}

        if not _save_groups(groups):
            return jsonify({"success": False,
                            "message": "写入失败，请检查插件配置文件的属主/权限"}), 500

        active = sum(1 for v in groups.values() if v["enabled"])
        _info(f"入群欢迎已更新：配置了 {len(groups)} 个群，其中 {active} 个启用")
        return jsonify({
            "success": True,
            "groups": groups,
            "message": (f"已保存，{active} 个群会发欢迎语" if active
                        else "已保存。没有任何群启用 —— 现在不会发欢迎语"),
        })

    def groups_api():
        # 一个路径只能注册一个视图：register_webpage 拿 URL 当 Flask 的 endpoint 名，
        # 同一路径注册第二次会**顶掉第一次**（重载替换视图函数那个机制）。
        # 所以 GET/POST 在这里自己分派，而不是注册两个视图。
        return save_groups() if request.method == "POST" else load_groups()

    api_obj.register_webpage(groups_api, "/qq_welcome/api/groups", methods=["GET", "POST"])
    api_obj.register_AJAX_webpage(get_html(), "qq_welcome_page")
    api_obj.register_sidebar("入群欢迎", "fa-user-plus", "qq_welcome_page")


def init(api_obj, core_api_obj):
    global _core, _log, _CONFIG_PATH
    _core = core_api_obj
    _log = api_obj.get_Logger()
    # 配置要在运行时反复读写（页面会改），所以记下路径，不缓存内容
    _CONFIG_PATH = os.path.join(core_api_obj.plugin_dir(), "config.json")

    _register_page(api_obj)

    @core_api_obj.on(EVENT)
    async def on_group_increase(ev):
        # 不在消息路径上：新成员入群是低频事件，这里读配置文件没有性能顾虑
        await _on_group_increase(ev)


def main(api, core_api):
    pass


def unload():
    pass


def _info(msg):
    if _log:
        _log.info(msg)


def _warn(msg):
    if _log:
        _log.warning(msg)
