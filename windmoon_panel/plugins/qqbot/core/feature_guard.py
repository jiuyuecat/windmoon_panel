import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import time
import json
import threading

PD = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 插件根目录（本文件位于 core/ 子目录，上溯一级）
_STATE_PATH = os.path.join(PD, "data", "feature_guards.json")

_registry = {}   # name -> FeatureGuard
_lock = threading.Lock()


class FeatureGuard:
    def __init__(self, name, label="", icon="cog", desc="",
                 error_threshold=5, window_sec=600):
        self.name = name
        self.label = label or name
        self.icon = icon
        self.desc = desc
        self.error_threshold = error_threshold
        self.window_sec = window_sec
        # 运行时状态（不持久化）
        self.enabled = True
        self.circuit_open = False
        self.error_timestamps = []
        self.total_errors = 0
        self.total_calls = 0
        self.last_error = None
        self.last_error_time = None
        self._glock = threading.RLock()  # error_timestamps 跨线程（asyncio 写 / Flask 读）保护

    def is_available(self) -> bool:
        return self.enabled and not self.circuit_open

    def record_call(self):
        self.total_calls += 1

    def record_error(self, exc):
        now = time.time()
        with self._glock:
            self.total_errors += 1
            self.error_timestamps.append(now)
            self.last_error = f"{type(exc).__name__}: {exc}"
            self.last_error_time = now
            # 滑动窗口：只保留 window_sec 内的错误
            cutoff = now - self.window_sec
            self.error_timestamps = [t for t in self.error_timestamps if t > cutoff]
            if len(self.error_timestamps) >= self.error_threshold:
                self.circuit_open = True

    def set_enabled(self, val: bool):
        self.enabled = bool(val)
        if self.enabled:
            self.circuit_open = False
            with self._glock:
                self.error_timestamps.clear()
        _persist_state()

    def reset_circuit(self):
        self.circuit_open = False
        with self._glock:
            self.error_timestamps.clear()
        _persist_state()

    def to_dict(self) -> dict:
        now = time.time()
        cutoff = now - self.window_sec
        with self._glock:
            recent_errors = len([t for t in self.error_timestamps if t > cutoff])
        status = "ok"
        if not self.enabled:
            status = "disabled"
        elif self.circuit_open:
            status = "tripped"
        return {
            "name": self.name,
            "label": self.label,
            "icon": self.icon,
            "desc": self.desc,
            "enabled": self.enabled,
            "circuit_open": self.circuit_open,
            "status": status,
            "recent_errors": recent_errors,
            "error_threshold": self.error_threshold,
            "window_sec": self.window_sec,
            "total_calls": self.total_calls,
            "total_errors": self.total_errors,
            "last_error": self.last_error,
            "last_error_time": self.last_error_time,
        }


def register(name, **kwargs) -> FeatureGuard:
    """注册一个功能守卫，返回实例"""
    with _lock:
        if name in _registry:
            return _registry[name]
        guard = FeatureGuard(name, **kwargs)
        _registry[name] = guard
    return guard

def get(name: str) -> FeatureGuard:
    return _registry.get(name)

def get_all() -> list:
    """返回所有已注册守卫的 dict 列表（按注册顺序）"""
    return [g.to_dict() for g in _registry.values()]

def is_available(name: str) -> bool:
    g = _registry.get(name)
    return g.is_available() if g else True

def record_error(name: str, exc):
    g = _registry.get(name)
    if g:
        g.record_error(exc)

def set_enabled(name: str, val: bool) -> dict:
    g = _registry.get(name)
    if not g:
        return {"ok": False, "msg": f"功能 {name} 不存在"}
    g.set_enabled(val)
    return {"ok": True, "msg": f"{g.label} 已{'开启' if val else '关闭'}"}

def reset_circuit(name: str) -> dict:
    g = _registry.get(name)
    if not g:
        return {"ok": False, "msg": f"功能 {name} 不存在"}
    g.reset_circuit()
    return {"ok": True, "msg": f"{g.label} 熔断已重置"}

def _persist_state():
    """持久化 enabled 状态"""
    state = {}
    with _lock:
        for name, g in _registry.items():
            state[name] = {"enabled": g.enabled}
    tmp = _STATE_PATH + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, _STATE_PATH)
    except Exception:
        pass

def load_state():
    """从磁盘恢复 enabled 状态"""
    if not os.path.exists(_STATE_PATH):
        return
    try:
        with open(_STATE_PATH, "r", encoding="utf-8") as f:
            state = json.load(f)
        for name, vals in state.items():
            g = _registry.get(name)
            if g:
                g.enabled = vals.get("enabled", True)
    except Exception:
        pass
