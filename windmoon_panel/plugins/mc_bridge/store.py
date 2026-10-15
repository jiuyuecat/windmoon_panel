"""
mc_bridge 的数据层（服务器清单与工单）
=====================================

两份清单，都存在 `data/mc_core.db` 的 `store_doc` 表里，值是整份 JSON，格式与
2.4.0 之前的那两个文件一致：

    servers —— 服务器清单，含每台的密钥与最近一次状态
    tickets —— 玩家提交的工单

**为什么要并进库**（2.4.0 之前是 data/servers.json + data/tickets.json 两个文件）：

1. 备份要能覆盖全部。导入前自动备份（`migrate.backup_db`）只复制库文件，那两个
   json 一直不在备份里 —— 而服务器密钥是最不能丢的东西（丢了每台 MC 服务器都得
   重新配密钥）；
2. 状态上报是最热的写路径（每隔几秒一次），写文件是整份序列化 + fsync + rename，
   写库是一行 UPDATE；
3. data 目录只剩一个文件，搬机器、备份都不用记着「别漏了那个 json」。

**为什么整个模块还要一把锁**：这些操作是「读-改-写」（读全量 → 改一条 → 写全量）。
面板接管了双向桥之后，同一份清单会被两个线程同时碰 —— Flask 请求线程（页面上点
按钮）和系统异步循环线程（MC 服务器的状态上报、心跳、进退服事件）。两个「读-改-写」
交错执行时后写的那次会覆盖前一次，表现是「刚加的服务器过一会儿自己没了」这种偶发
丢数据。库自己的写锁只保护单条 INSERT/UPDATE，罩不住「读-改-写」这一整段，
所以这把锁还得留着。锁的粒度是整段操作，排队几乎无开销（这些操作都很轻）。

**旧文件怎么搬**：升级到 2.4.0 时 data/ 里如果还留着 servers.json / tickets.json，
第一次加载就自动并进库（只在「库里还没有这份清单」时导，所以重复触发也安全），
导完把旧文件改名成 `.bak-<时间戳>` —— 既是退路，也免得它继续躺在 data/ 里让人以为
改它有用。不自动导的话，升级后服务器的密钥会「凭空消失」，每台 MC 服务器都得重新配。
"""

import json
import os
import secrets
import threading
import time
from datetime import datetime

from .core import db

_DATA_DIR = None
_log = None

#: 两份清单在 `store_doc` 表里的键名（2.4.0 之前是 data/ 下两个文件的名字）。
SERVERS_KEY = "servers"
TICKETS_KEY = "tickets"

#: 键名 → 旧文件名。升级时按这张表找有没有要并进来的东西。
_LEGACY_FILES = ((SERVERS_KEY, "servers.json"), (TICKETS_KEY, "tickets.json"))

# 工单最多留这么多条，超了从最旧的开始丢。不设上限的话会一直长。
MAX_TICKETS = 2000

# 所有对这两份清单的读-改-写都在这把锁里串行。RLock 允许嵌套（公开方法之间互调）。
_lock = threading.RLock()


def bind(data_dir=None, log=None):
    """由 main.init() 调用：定下数据目录（找旧 json 用）、日志，并做旧文件搬家。

    **必须在 db.bind() 之后调** —— 搬家是往库里写。
    """
    global _DATA_DIR, _log
    _DATA_DIR = data_dir
    _log = log
    _import_legacy_files()


# ======================================================================
# 内部小工具
# ======================================================================

def _read(key, default):
    data = db.get_doc(key, default)
    return data if isinstance(data, dict) else default


def _write(key, data):
    db.set_doc(key, data)
    return True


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
# 2.4.0：把 data/ 里的两个 json 并进库（只做一次）
# ======================================================================

def _read_json_file(path):
    """自己读文件，不走面板注入的 load_json —— 那个读失败会静静给默认值，
    分不出「文件是空的」和「文件坏了」，而坏文件不能往库里搬。"""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def _import_legacy_files():
    """把旧 json 并进库。库里已经有这份清单就跳过 —— 导过一次之后再触发也安全。"""
    if not _DATA_DIR:
        return
    for key, name in _LEGACY_FILES:
        path = os.path.join(_DATA_DIR, name)
        if not os.path.exists(path):
            continue
        if db.get_doc(key) is not None:
            # 库里已经有（多半是已经导过一次）。这种文件躺在这儿只会让人以为改它有用，
            # 说一声 —— 但不动它，谁知道是不是人家刚从备份里捞回来的。
            if _log:
                _log.warning(f"{name} 被忽略了：库里已经有这份清单，面板只读库里的")
            continue
        data = _read_json_file(path)
        if isinstance(data, list):
            data = {key: data}          # 更早的版本直接写过数组
        if not isinstance(data, dict):
            if _log:
                _log.warning(f"{name} 读不出内容，没并进数据库；"
                             f"改好或删掉它，下次加载会重试")
            continue
        with _lock:
            db.set_doc(key, data)
        dst = f"{path}.bak-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        try:
            os.replace(path, dst)
            moved = os.path.basename(dst)
        except OSError:
            moved = name
        if _log:
            _log.info(f"旧文件 {name} 已并进数据库，原文件改存为 {moved}")


# ======================================================================
# 服务器（含密钥）
# ======================================================================

def list_servers():
    servers = _read(SERVERS_KEY, {"servers": []}).get("servers")
    return servers if isinstance(servers, list) else []


def _save_servers(servers):
    return _write(SERVERS_KEY, {"servers": servers})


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


# ======================================================================
# 工单
# ======================================================================

def list_tickets():
    tickets = _read(TICKETS_KEY, {"tickets": []}).get("tickets")
    return tickets if isinstance(tickets, list) else []


def _save_tickets(tickets):
    return _write(TICKETS_KEY, {"tickets": tickets})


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
