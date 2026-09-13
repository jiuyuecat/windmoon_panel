import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import json

PD = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 插件根目录（本文件位于 core/ 子目录，上溯一级）
config = {}
Welcome_Message = ""
core_api = None


def load_config():
    global config, Welcome_Message
    config_path = os.path.join(PD, "config.json")
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            config = json.load(f)
    except FileNotFoundError:
        default_config = {
            "main": {
                "name": "QQbot",
                "main_file": "main",
                "init_def": "init",
                "main_def": "main",
                "description": "全能QQbot插件"
            },
            "qqbot": {
                "url": "ws://localhost:8080",
                "token": "",
                "retry_delay": 5000,
                "scope": []
            }
        }
        with open(config_path, "w", encoding="utf-8") as f:
            json.dump(default_config, f, indent=4)
        config = default_config

    Welcome_Message = config.get("qqbot", {}).get("welcome_message", "欢迎 [CQ:at,qq={uid}] 加入群聊！请遵守群规~")


# ---- 按群功能开关 ----
# config.json 里的形状：
#   "group_features": {"967257195": {"lottery": false, "wordcloud": false}}
# 默认开启：没列到的群、以及列了但没提到的功能键，一律视为开启——这样加进 scope 的群
# 行为与历史一致（全开），不会因为新增这个配置项而改变既有部署的表现。
# 注意 config 只在插件初始化时（main.py）加载一次，改完要重载插件才生效。


def group_feature(gid, name: str) -> bool:
    """查询某个群是否启用了某项功能，未配置时返回 True。"""
    if not name or gid is None:
        return True
    table = config.get("qqbot", {}).get("group_features", {}) or {}
    # JSON 对象的键必然是字符串，但手写/拼接出来的 dict 可能是 int，两种都认
    entry = table.get(str(gid))
    if entry is None:
        entry = table.get(gid)
    if not isinstance(entry, dict):
        return True
    return bool(entry.get(name, True))


def enabled_groups(name: str, gids=None) -> list:
    """从群列表里筛出启用了某项功能的群；gids 省略时取 qqbot.scope。"""
    if gids is None:
        gids = config.get("qqbot", {}).get("scope", []) or []
    return [g for g in gids if group_feature(g, name)]
