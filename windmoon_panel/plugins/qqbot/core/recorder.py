import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import time

import configq as _cfg

PD = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 插件根目录（本文件位于 core/ 子目录，上溯一级）

_RECORD_PATH = os.path.join(PD, "data", "record.txt")


def _write(user_id: int, event_type: str):
    """同步写一行交互日志。只该在 core_api.run_blocking 的线程池里跑。"""
    time_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
    with open(_RECORD_PATH, "a", encoding="utf-8") as f:
        f.write(f"{time_str} - 用户ID: {user_id} 触发{event_type}\n")


async def recorder(user_id: int, event_type: str):
    """记一笔交互日志（handlers 的 async 流程里调用，记得 await）。

    写盘虽小也是同步文件 IO —— 调用方跑在全体插件共享的事件循环上，按其余
    文件 IO 的同一口径丢 `core_api.run_blocking`（线程池）。core_api 由
    main.init() 注入 configq，第一条消息到达前就已就位；万一没拿到
    （init 之前的异常时序），退回同步写并记注释说明 —— 宁可偶尔阻塞一次，
    也不丢记录。
    """
    core_api = getattr(_cfg, "core_api", None)
    if core_api is None:
        _write(user_id, event_type)
        return
    await core_api.run_blocking(_write, user_id, event_type=event_type)
