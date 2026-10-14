"""
mc_bridge 的数据层（服务器清单与工单）
=====================================

两个文件，都放在插件自己的 data/ 目录里：

    servers.json —— 服务器清单，含每台的密钥与最近一次状态
    tickets.json —— 玩家提交的工单

读写走面板注入的 load_json / save_json（原子写：临时文件 + fsync + rename），
中途失败不会把文件截成半个 JSON。

**为什么整个模块加一把锁**：这些文件是「读-改-写」模式（读全量 → 改一条 → 写全量）。
面板接管了双向桥之后，同一个文件会被两个线程同时碰 —— Flask 请求线程（页面上点
按钮）和系统异步循环线程（MC 服务器上报、心跳、离线检测）。两个「读-改-写」交错
执行时后写的那次会覆盖前一次，表现是「刚加的服务器过一会儿自己没了」这种偶发丢
数据。锁的粒度是整段操作，排队几乎无开销（这些操作都很轻），但彻底消除丢更新。
"""

import os
import secrets
import threading
import time
from datetime import datetime

_LOAD = None
_SAVE = None
_DATA_DIR = None

SERVERS_FILE = "servers.json"
TICKETS_FILE = "tickets.json"

# 工单最多留这么多条，超了从最旧的开始丢。不设上限的话文件会一直长。
MAX_TICKETS = 2000

# 所有对这两个文件的读-改-写都在这把锁里串行。RLock 允许嵌套（公开方法之间互调）。
_lock = threading.RLock()


def bind(data_dir, load_json, save_json):
    """由 main.init() 调用，注入数据目录与读写函数。"""
    global _DATA_DIR, _LOAD, _SAVE
    _DATA_DIR = data_dir
    _LOAD = load_json
    _SAVE = save_json


# ======================================================================
# 内部小工具
# ======================================================================

def _path(name):
    return os.path.join(_DATA_DIR, name)


def _read(name, default):
    data = _LOAD(_path(name), default)
    return data if isinstance(data, dict) else default


def _write(name, data):
    return _SAVE(_path(name), data)


def _now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _int(v, default=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _num(v):
    try:
        return round(float(v), 2)
    except (TypeError, ValueError):
        return None


def new_key():
    """生成一个服务器密钥：wm_ + 32 位十六进制。"""
    return "wm_" + secrets.token_hex(16)


# ======================================================================
# 服务器（含密钥）
# ======================================================================

def list_servers():
    servers = _read(SERVERS_FILE, {"servers": []}).get("servers")
    return servers if isinstance(servers, list) else []


def _save_servers(servers):
    return _write(SERVERS_FILE, {"servers": servers})


def get_server(sid):
    if not sid:
        return None
    for s in list_servers():
        if s.get("id") == sid:
            return s
    return None


def find_by_key(key):
    """按密钥找服务器。停用或已删除的都当作找不到。"""
    if not key:
        return None
    for s in list_servers():
        if s.get("key") == key and s.get("enabled", True):
            return s
    return None


def find_by_name(name):
    if not name:
        return None
    for s in list_servers():
        if s.get("name") == name:
            return s
    return None


def find_by_easybot_token(token):
    """按从 EasyBot 迁过来的原 Token 找服务器。迁移时记下来，方便以后对账。"""
    if not token:
        return None
    for s in list_servers():
        if s.get("easybot_token") == token:
            return s
    return None


def add_server(name, **extra):
    """新增一台服务器。

    重名直接抛 ValueError（调用方回一句人话）。`extra` 用来塞迁移带过来的字段
    （如 easybot_token / remark），新装的服务器用不到。
    """
    with _lock:
        servers = list_servers()
        if any(s.get("name") == name for s in servers):
            raise ValueError("已经有同名的服务器了")
        server = {
            "id": secrets.token_hex(6),
            "name": name,
            "key": new_key(),
            "enabled": True,
            "created_at": _now_str(),
            "last_seen": 0,
            "online": None,      # None = 从来没上报过（和「在线但没上报」区分开）
            "status": {},
            **extra,
        }
        servers.append(server)
        _save_servers(servers)
        return server


def ensure_server(name, **extra):
    """按名字取服务器，没有就建一台。迁移与「群服互通」自动补服务器时用。"""
    with _lock:
        found = find_by_name(name)
        if found:
            if extra:
                return update_server(found["id"], **{k: v for k, v in extra.items()
                                                     if k not in found})
            return found
        return add_server(name, **extra)


def update_server(sid, **fields):
    with _lock:
        servers = list_servers()
        for s in servers:
            if s.get("id") == sid:
                s.update(fields)
                _save_servers(servers)
                return s
        return None


def delete_server(sid):
    with _lock:
        servers = list_servers()
        kept = [s for s in servers if s.get("id") != sid]
        if len(kept) == len(servers):
            return False
        _save_servers(kept)
        return True


def regenerate_key(sid):
    return update_server(sid, key=new_key())


def update_status(sid, payload):
    """
    记一次上报。返回 (更新后的服务器, 这次上报之前的在线状态)。

    第二个返回值用来判断「是不是刚从离线变成在线」—— 只有明确是 False→True
    才发上线通知；首次上报（之前是 None）不算，否则每次面板重启都会刷一遍上线消息。
    """
    with _lock:
        servers = list_servers()
        for s in servers:
            if s.get("id") == sid:
                was_online = s.get("online")
                players = payload.get("players")
                s["last_seen"] = int(time.time())
                s["online"] = True
                s["status"] = {
                    "online": _int(payload.get("online")),
                    "max": _int(payload.get("max")),
                    "tps": _num(payload.get("tps")),
                    "motd": str(payload.get("motd") or ""),
                    "version": str(payload.get("version") or ""),
                    "players": players if isinstance(players, list) else [],
                }
                _save_servers(servers)
                return s, was_online
        return None, None


def mark_offline(timeout_seconds, skip_ids=()):
    """把超过 timeout 秒没上报的服务器标成离线，返回这次新变化的服务器列表。

    `skip_ids`：这些服务器**不要**动。双向桥连着的服务器就属于这种 ——
    它的心跳走 WS，不刷新这里的 `last_seen`。不跳过的话会出现「明明连着、
    页面上却显示离线」，而且 90 秒后每次检测都闪一次离线通知。
    """
    skip = set(skip_ids)
    now = int(time.time())
    with _lock:
        servers = list_servers()
        changed = []
        dirty = False
        for s in servers:
            if s.get("id") in skip:
                continue
            last = _int(s.get("last_seen"))
            if s.get("online") and last and (now - last) > timeout_seconds:
                s["online"] = False
                changed.append(s)
                dirty = True
        if dirty:
            _save_servers(servers)
        return changed


# ======================================================================
# 工单
# ======================================================================

def list_tickets():
    tickets = _read(TICKETS_FILE, {"tickets": []}).get("tickets")
    return tickets if isinstance(tickets, list) else []


def _save_tickets(tickets):
    return _write(TICKETS_FILE, {"tickets": tickets})


def get_ticket(tid):
    if not tid:
        return None
    for t in list_tickets():
        if t.get("id") == tid:
            return t
    return None


def add_ticket(player, server, issue, reported_by, time_=None):
    with _lock:
        tickets = list_tickets()
        ticket = {
            "id": secrets.token_hex(6),
            "player": player or "-",
            "server": server or "-",
            # 谁上报的 —— 玩家在 /wm feedback 里写的「服务器名」可能是别的服（跨服反馈），
            # 这里单独记下真正发来这条的那台服务器。
            "reported_by": reported_by or "-",
            "issue": issue,
            "time": _int(time_) or int(time.time()),
            "handled": False,
            "handled_at": None,
            "forwarded": False,
            "forward_error": "",
        }
        tickets.append(ticket)
        if len(tickets) > MAX_TICKETS:
            tickets = tickets[-MAX_TICKETS:]
        _save_tickets(tickets)
        return ticket


def update_ticket(tid, **fields):
    with _lock:
        tickets = list_tickets()
        for t in tickets:
            if t.get("id") == tid:
                t.update(fields)
                _save_tickets(tickets)
                return t
        return None


def delete_ticket(tid):
    with _lock:
        tickets = list_tickets()
        kept = [t for t in tickets if t.get("id") != tid]
        if len(kept) == len(tickets):
            return False
        _save_tickets(kept)
        return True


def clear_tickets(mode="handled"):
    """mode='handled' 只清已处理的，'all' 全清。返回清掉的条数。"""
    with _lock:
        tickets = list_tickets()
        if mode == "all":
            kept = []
        else:
            kept = [t for t in tickets if not t.get("handled")]
        _save_tickets(kept)
        return len(tickets) - len(kept)
