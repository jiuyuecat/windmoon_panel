#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""3.11.10 迁移：清掉自定义命令里已经不再生效的旧字段。

背景：
  - CustomBindRequired：权限档里已经有「已绑定的用户」，页面上的「要求先绑定」
    开关已经删除，运行时也不再读取它。
  - MultipleAccountTips：多账号提醒改为按实际是否多账号自动判断，页面和运行时
    都不再读写这个字段。

旧数据里可能还留着这些字段，这里统一做一次清理，避免它们继续占着配置、
看起来像还在生效。

搬什么（data/mc/mc_core.db 的 config 表，键 commands）：
  遍历 commands.Commands 下的每条命令，删掉上述旧字段。
  其它字段（Scopes / RunOptions / Sort / MultipleAccounts …）原样保留。

幂等：没有字段时是空操作；库文件不存在（全新安装）直接跳过。
只用标准库，不 import 面板代码。
"""

import json
import sqlite3
from pathlib import Path

VERSION = "3.11.10"
LEGACY_FIELDS = ("CustomBindRequired", "MultipleAccountTips")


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
        _log(ctx, "INFO", "3.11.10：没有 data/mc/mc_core.db，跳过（全新安装）。")
        return

    conn = sqlite3.connect(str(db_path))
    try:
        try:
            row = conn.execute(
                "SELECT value FROM config WHERE key='commands'").fetchone()
        except sqlite3.OperationalError:
            _log(ctx, "INFO", "3.11.10：config 表还不存在，跳过（全新安装）。")
            return
        if row is None:
            _log(ctx, "INFO", "3.11.10：没有 commands 配置，无需清理。")
            return

        try:
            payload = json.loads(row[0] or "{}")
        except Exception:
            _log(ctx, "WARN", "3.11.10：commands 配置不是合法 JSON，跳过清理。")
            return
        commands = payload.get("Commands") if isinstance(payload, dict) else None
        if not isinstance(commands, dict):
            _log(ctx, "INFO", "3.11.10：commands 配置结构异常，跳过清理。")
            return

        removed = {field: 0 for field in LEGACY_FIELDS}
        for cmd in commands.values():
            if not isinstance(cmd, dict):
                continue
            for field in LEGACY_FIELDS:
                if field in cmd:
                    cmd.pop(field, None)
                    removed[field] += 1

        if not any(removed.values()):
            _log(ctx, "INFO", "3.11.10：没有旧字段需要清理。")
            return

        conn.execute(
            "UPDATE config SET value=? WHERE key='commands'",
            (json.dumps(payload, ensure_ascii=False),),
        )
        conn.commit()
        detail = "、".join(
            f"{field} {count} 条" for field, count in removed.items() if count)
        _log(ctx, "INFO", f"3.11.10：已清掉 {detail}。")
    finally:
        conn.close()
