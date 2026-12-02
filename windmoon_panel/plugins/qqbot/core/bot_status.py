import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import time
import threading


class BotStatus:
    # 「违禁词」「入群通知」两个条目已删：record_error 的 context 只会是
    # 「消息处理」和 .Dev.报错 的自定义串，违禁检测失败走 logger 不进追踪器，
    # 入群欢迎早拆成独立插件 —— 这两个键永远匹配不上。
    _DANGER_MAP = {
        "WebSocket": "高危", "连接": "高危", "Connection": "高危",
        "消息处理": "中危",
    }
    _INCIDENT_MAP = {
        "WebSocket": "P0", "连接": "P0", "Connection": "P0",
        "消息处理": "P1",
    }

    def __init__(self):
        self.started_at = time.time()
        self.connected = False
        self.last_connected_at = None
        self.last_disconnected_at = None
        self.reconnect_count = 0
        self.errors = []
        self.error_count = 0
        self._max_errors = 500
        self._lock = threading.Lock()  # errors 跨线程（asyncio 写 / Flask 读）保护

    def _classify(self, context, exc):
        # 错误级别统一是 ERROR（原来的 isinstance 分支两臂同值，纯空转，已删）
        err_level = "ERROR"
        danger = "低危"
        for key, val in self._DANGER_MAP.items():
            if key in context or key in type(exc).__name__:
                danger = val
                break
        incident = "P3"
        for key, val in self._INCIDENT_MAP.items():
            if key in context or key in type(exc).__name__:
                incident = val
                break
        # P0 已由 _INCIDENT_MAP 里的 WebSocket/连接条目直接给出；
        # 「致命」不在 _DANGER_MAP 的值域里，原来的再判分支不可达，已删。
        return err_level, danger, incident

    def on_connect(self):
        self.connected = True
        self.last_connected_at = time.time()
        self.reconnect_count += 1

    def on_disconnect(self):
        self.connected = False
        self.last_disconnected_at = time.time()

    def record_error(self, context, exc, tb_str=""):
        err_level, danger, incident = self._classify(context, exc)
        entry = {
            "id": self.error_count + 1,
            "time": time.time(),
            "context": context,
            "error_type": type(exc).__name__,
            "message": str(exc),
            "traceback": tb_str or "",
            "error_level": err_level,
            "danger_level": danger,
            "incident_level": incident,
        }
        self.error_count += 1
        with self._lock:
            self.errors.insert(0, entry)
            if len(self.errors) > self._max_errors:
                self.errors = self.errors[:self._max_errors]
        return entry

    def clear_errors(self):
        """清空错误记录（加锁，供 Web/DEV 调用）。"""
        with self._lock:
            self.errors.clear()
        self.error_count = 0

    def to_dict(self):
        now = time.time()
        uptime_sec = int(now - self.started_at)
        days, rem = divmod(uptime_sec, 86400)
        hours, rem = divmod(rem, 3600)
        mins, secs = divmod(rem, 60)
        uptime_str = f"{days}天{hours}时{mins}分{secs}秒" if days else f"{hours}时{mins}分{secs}秒"
        with self._lock:
            errors_copy = list(self.errors)
        return {
            "connected": self.connected,
            "started_at": self.started_at,
            "uptime": uptime_str,
            "uptime_seconds": uptime_sec,
            "last_connected_at": self.last_connected_at,
            "last_disconnected_at": self.last_disconnected_at,
            "reconnect_count": self.reconnect_count,
            "error_count": self.error_count,
            "errors": errors_copy,
        }
