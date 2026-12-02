"""
一言
====

`.一言` —— 从本地一言库随机取一条，格式：

    正文
    ——作者《出处》

数据文件 `data/hitokoto_all.json`（11021 条 / 约 5MB）跟着本插件走。
库里 `from_who`（作者）有 4003 条为空、`from`（出处）有 5 条为空，
缺哪个就省哪个，不硬填占位词。

不请求 v1.hitokoto.cn —— 走本地库省掉网络超时这一整类失败。
"""

import json
import os
import random

_DATA = None
_core = None
_log = None

FEATURE = "hitokoto"
COMMAND = ".一言"

# 按 mtime 缓存：库有 5MB，只在首次或文件变更时读盘。
# 只留 (类别, 出处, 作者, 正文)，省掉 uuid/creator/created_at 的内存占用。
_cache = {"mtime": None, "items": []}


def _lib_path():
    return os.path.join(_DATA, "hitokoto_all.json")


def _load_items():
    path = _lib_path()
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return []
    if _cache["mtime"] == mtime:
        return _cache["items"]

    items = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        for it in (raw if isinstance(raw, list) else []):
            text = (it.get("hitokoto") or "").strip()
            if text:
                items.append((
                    it.get("category_name") or "未分类",
                    (it.get("from") or "").strip(),
                    (it.get("from_who") or "").strip(),
                    text,
                ))
        _info(f"一言库已加载 {len(items)} 条")
    except Exception as e:
        _warn(f"一言库加载失败: {type(e).__name__}: {e}")

    _cache["mtime"] = mtime
    _cache["items"] = items
    return items


def pick_one() -> str:
    """随机取一条并拼成展示文本；库为空返回空串。"""
    items = _load_items()
    if not items:
        return ""
    _, src, who, text = random.choice(items)
    if who and src:
        return f"{text}\n——{who}《{src}》"
    if src:
        return f"{text}\n——《{src}》"
    if who:
        return f"{text}\n——{who}"
    return text


def init(api_obj, core_api_obj):
    global _DATA, _core, _log
    _core = core_api_obj
    _log = api_obj.get_Logger()
    # 各插件各用各的 data 目录；系统层负责创建
    _DATA = core_api_obj.plugin_data_dir()

    core_api_obj.register_group_control(
        FEATURE, "一言", "选择哪些群启用 .一言", "fa-quote-left"
    )

    @core_api_obj.on("qq.group_message")
    async def on_group_message(ev):
        if not ev.is_command(COMMAND):
            return
        if not core_api_obj.group_control.is_enabled(FEATURE, ev.gid):
            return
        # 读 5MB 的 JSON + 挑一条是同步活，丢线程池 —— 直接在回调里做会卡住
        # 所有插件共享的那个事件循环
        text = await core_api_obj.run_blocking(pick_one)
        if not text:
            await core_api_obj.qq.send_group_msg(
                ev.gid, "一言库读不出来，请管理员检查 data/hitokoto_all.json")
            return
        # 按原行为：不 @ 触发者，直接回群
        await core_api_obj.qq.send_group_msg(ev.gid, text)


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
