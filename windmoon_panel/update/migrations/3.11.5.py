#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""3.11.5 迁移：删掉桥设置里的 ws_enabled（双向桥改成一直开着）。

背景：桥是面板收 MC 服务器工单、下发远程命令的唯一通道。以前页面上有个
「启用双向桥」开关，关掉它等于这些功能全废，没有「临时关一下」的场景 ——
用户要求去掉开关，桥一直开着。配置项 ws_enabled 随之没有读者，直接删掉。

搬什么（data/mc/mc_core.db 的 config 表，键 bridge）：
  把 bridge 段里的 ws_enabled 键删掉，别的键原样留着。

幂等：键本来就不存在时是空操作；库文件不存在（全新安装）直接跳过。
只用标准库，不 import 面板代码。
"""

import json
import sqlite3
from pathlib import Path

VERSION = "3.11.5"


def _get(ctx, name, default=None):
    """ctx 允许是 SimpleNamespace 或 dict。"""
    if isinstance(ctx, dict):
        return ctx.get(name, default)
    return getattr(ctx, name, default)


def _log(ctx, level, msg):
    fn = _get(ctx, "log")
    if callable(fn):
        fn(level, msg)
    else:
        print(f"[{level}] {msg}", flush=True)


def run(ctx) -> None:
    workspace = Path(_get(ctx, "workspace") or ".")
    db_path = workspace / "data" / "mc" / "mc_core.db"
    if not db_path.exists():
        _log(ctx, "INFO", "3.11.5：没有 data/mc/mc_core.db，跳过（全新安装）。")
        return

    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute("SELECT value FROM config WHERE key='bridge'").fetchone()
        if row is None:
            _log(ctx, "INFO", "3.11.5：没有 bridge 配置，无需清理。")
            return
        try:
            cfg = json.loads(row[0] or "{}")
        except Exception:
            cfg = {}
        if not isinstance(cfg, dict) or "ws_enabled" not in cfg:
            _log(ctx, "INFO", "3.11.5：bridge 里没有 ws_enabled，无需清理。")
            return
        cfg.pop("ws_enabled", None)
        conn.execute("UPDATE config SET value=? WHERE key='bridge'",
                     (json.dumps(cfg, ensure_ascii=False),))
        conn.commit()
        _log(ctx, "INFO", "3.11.5：已删掉 bridge.ws_enabled（双向桥改为一直开着）。")
    finally:
        conn.close()
