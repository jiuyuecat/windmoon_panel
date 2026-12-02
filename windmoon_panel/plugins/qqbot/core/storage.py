import os
import json
import time
from typing import Any, Dict

PD = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 插件根目录（本文件位于 core/ 子目录，上溯一级）

def load_data(path: str) -> Dict[str, Any]:
    if not os.path.exists(path):
        return {"bottles": [], "last_action": {"throw": {}, "pick": {}, "pick_counts": {}}}
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data
    except Exception:
        return {"bottles": [], "last_action": {"throw": {}, "pick": {}, "pick_counts": {}}}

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
