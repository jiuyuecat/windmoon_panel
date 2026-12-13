import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import json
import time

_PENALTY_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "penalty_records.json")


def _load_penalty_data():
    if not os.path.exists(_PENALTY_PATH):
        return {"records": [], "counters": {}}
    try:
        with open(_PENALTY_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"records": [], "counters": {}}


def _save_penalty_data(data):
    tmp = _PENALTY_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, _PENALTY_PATH)


def record_penalty_violation(uid, gid, text):
    """记录违禁词处罚，返回 (action, count, duration_sec)"""
    data = _load_penalty_data()
    counters = data.setdefault("counters", {})
    key = f"{gid}_{uid}"
    now = int(time.time())
    cur = counters.get(key, {"count": 0, "updated_at": 0})

    if now - cur.get("updated_at", 0) >= 3600 and cur["count"] > 0:
        for r in data.get("records", []):
            if r.get("uid") == uid and r.get("gid") == gid and not r.get("reset_at"):
                r["reset_at"] = now
        cur = {"count": 0, "updated_at": now}

    cnt = cur["count"] + 1
    if cnt == 1:
        action, dur = "警告", 0
    elif cnt == 2:
        action, dur = "禁言", 60
    else:
        prev = 60
        for _ in range(cnt - 2):
            prev = prev + 300
        action, dur = "禁言", prev

    data.setdefault("records", []).append({
        "uid": uid, "gid": gid, "violation": text[:200],
        "action": action, "mute_duration": dur, "count": cnt, "time": now
    })

    cur["count"] = cnt
    cur["updated_at"] = now
    counters[key] = cur
    _save_penalty_data(data)
    return action, cnt, dur


def get_penalty_records(page=1, per_page=20, q="", action_filter=""):
    data = _load_penalty_data()
    records = data.get("records", [])
    counter_summaries = {}
    now = int(time.time())
    for key, cur in data.get("counters", {}).items():
        if now - cur.get("updated_at", 0) >= 3600:
            active = False
        else:
            active = cur.get("count", 0) > 0
        counter_summaries[key] = {
            "count": cur.get("count", 0),
            "last_time": cur.get("updated_at", 0),
            "active": active
        }
    if q:
        ql = q.lower()
        records = [r for r in records if ql in str(r.get("uid","")).lower() or ql in str(r.get("gid","")).lower() or ql in r.get("violation","").lower()]
    if action_filter:
        records = [r for r in records if r.get("action") == action_filter]
    records.sort(key=lambda r: r.get("time", 0), reverse=True)
    total = len(records)
    start = (page - 1) * per_page
    return {
        "records": records[start:start+per_page],
        "total": total,
        "counters": counter_summaries
    }
