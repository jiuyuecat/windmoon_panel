import os
import json
import time
import threading
from typing import Any, Dict

PD = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 插件根目录（本文件位于 core/ 子目录，上溯一级）

# 漂流瓶文件的全局读-改-写锁。事件回调（async 线程池）与面板 Web API（Flask
# 线程）会并发改同一份 bottles.json；没有锁时两条路径各自 load→判断→save，
# 冷却/捡取次数/瓶池更新会互相覆盖。用 RLock 以便 mutator 里复用本模块函数。
bottles_lock = threading.RLock()
_ABORT = object()

def _quarantine_broken(path: str) -> None:
    """把读不动/损坏的数据文件挪成同目录 `.broken-<毫秒时间戳>`。

    读取失败若只是静默返回空默认值，下一次 save_data 就会用空数据原子替换
    掉原文件 —— 用户的漂流瓶、冷却与捡取计数全部无声丢失。挪走至少留了
    一份可手工恢复的原件；改名失败也不影响降级运行。
    """
    try:
        if not os.path.exists(path):
            return
        dst = f"{path}.broken-{int(time.time() * 1000)}"
        # 同一毫秒内撞名时加后缀，绝不覆盖已有的备份
        n = 1
        while os.path.exists(dst):
            dst = f"{path}.broken-{int(time.time() * 1000)}-{n}"
            n += 1
        os.replace(path, dst)
    except OSError:
        pass


def load_data(path: str) -> Dict[str, Any]:
    default = {"bottles": [], "last_action": {"throw": {}, "pick": {}, "pick_counts": {}}}
    if not os.path.exists(path):
        return default
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data
    except Exception:
        _quarantine_broken(path)
        return default

def save_data(path: str, data: Dict[str, Any]) -> None:
    dirp = os.path.dirname(path)
    if dirp and not os.path.exists(dirp):
        os.makedirs(dirp, exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def update_bottles(path: str, mutator):
    """在 `bottles_lock` 内完成「读 → 改 → 原子写」，整段同步、绝不跨 await。

    async 侧把本函数通过 `core_api.run_blocking` 丢进线程池执行（锁只存在于
    那一个同步调用里，不会拿着锁回到事件循环），Flask 线程直接同步调用，
    两边用同一把锁串行。mutator 就地修改读出的 data 并返回要交给调用方的结果；
    返回 `_ABORT` 表示校验不通过、放弃写入。
    """
    with bottles_lock:
        data = load_data(path)
        result = mutator(data)
        if result is _ABORT:
            return None
        save_data(path, data)
        return result


def migrate_if_needed(path: str, bottle_cfg: Dict[str, Any]) -> None:
    data = load_data(path)
    changed = False
    if 'bottles' not in data:
        data['bottles'] = []
        changed = True
    if 'last_action' not in data:
        data['last_action'] = {"throw": {}, "pick": {}, "pick_counts": {}}
        changed = True
    else:
        la = data['last_action']
        if 'throw' not in la:
            la['throw'] = {}
            changed = True
        if 'pick' not in la:
            la['pick'] = {}
            changed = True
        if 'pick_counts' not in la:
            la['pick_counts'] = {}
            changed = True

    # ensure each bottle has id, remaining_picks
    default_picks = int(bottle_cfg.get('pick_times', 1))
    for i, b in enumerate(data.get('bottles', [])):
        if not isinstance(b, dict):
            continue
        if 'id' not in b:
            b['id'] = f"{b.get('from','unknown')}_{int(time.time())}_{i}"
            changed = True
        if 'remaining_picks' not in b:
            b['remaining_picks'] = int(b.get('remaining_picks', default_picks))
            changed = True
        if 'text' not in b:
            b['text'] = ''
            changed = True
        if 'time' not in b:
            b['time'] = int(time.time())
            changed = True

    if changed:
        save_data(path, data)
