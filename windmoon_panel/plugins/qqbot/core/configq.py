import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import json

PD = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 插件根目录（本文件位于 core/ 子目录，上溯一级）
config = {}
core_api = None


def load_config():
    global config
    config_path = os.path.join(PD, "config.json")
    if not os.path.exists(config_path):
        # config.json 随插件分发，正常更新不会丢。原来这里会自写一份残缺默认配置，
        # 静默把用户配置（漂流瓶参数、违禁词开关…）清空 —— 现在宁可炸出明确错误。
        raise FileNotFoundError(
            f"qqbot 配置文件缺失: {config_path}（config.json 随插件分发，请重新部署插件）")
    with open(config_path, "r", encoding="utf-8") as f:
        config = json.load(f)


