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
                "bottle": {}
            }
        }
        with open(config_path, "w", encoding="utf-8") as f:
            json.dump(default_config, f, indent=4)
        config = default_config

    Welcome_Message = config.get("qqbot", {}).get("welcome_message", "欢迎 [CQ:at,qq={uid}] 加入群聊！请遵守群规~")


