#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""3.11.4 迁移：删掉 config 表里的 console_options 整行。

背景：远程命令页的命令分组、图片模式、回显群三块功能整块删除，配置段
`console_options`（keys / image_mode / permissions / forward_group）已从
`core/mc/settings.py` 的默认值里移除，再没有代码读它。留着只是死数据，
这里顺手清掉。

幂等：删不存在的行是空操作，重复执行没有副作用；库文件不存在（全新安装）
直接跳过。只用标准库，不 import 面板代码。
"""

import json
import sqlite3
from pathlib import Path

VERSION = "3.11.4"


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
        _log(ctx, "INFO", "3.11.4：没有 data/mc/mc_core.db，跳过（全新安装）。")
        return

    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute(
            "SELECT value FROM config WHERE key='console_options'").fetchone()
        if row is None:
            _log(ctx, "INFO", "3.11.4：console_options 不存在，无需清理。")
            return
        try:
            old = json.loads(row[0] or "{}")
        except Exception:
            old = {}
        keys = len(old.get("keys") or []) if isinstance(old, dict) else 0
        conn.execute("DELETE FROM config WHERE key='console_options'")
        conn.commit()
        _log(ctx, "INFO",
             f"3.11.4：已删除 console_options（含 {keys} 个命令分组）。")
    finally:
        conn.close()
