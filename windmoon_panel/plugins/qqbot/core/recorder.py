import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import time

PD = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 插件根目录（本文件位于 core/ 子目录，上溯一级）


def recorder(user_id: int, event_type: str = "赞我"):
    now = time.localtime()
    time_str = time.strftime("%Y-%m-%d %H:%M:%S", now)
    re_text = f"{time_str} - 用户ID: {user_id} 触发{event_type}\n"
    with open(os.path.join(PD, "data", "record.txt"), "a", encoding="utf-8") as f:
        f.write(re_text)
