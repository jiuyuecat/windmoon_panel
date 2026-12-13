#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""3.9.0 迁移：把 mc_bridge 插件的数据搬到核心 mc_console 的 data/mc/。

幂等、只用标准库，由 update.py 的迁移执行器调用 ``run(ctx)``。

搬什么：
  1) plugins/mc_bridge/data/mc_core.db -> data/mc/mc_core.db
     复制后做 sqlite 校验；旧文件保留不删。目标已存在时：有数据就跳过；
     只是个空库（迁移前先启动过面板）就把空库备份后替换掉，避免「升级后
     数据看起来全没了」。
  2) plugins/mc_bridge/templates/<包>/ -> data/mc/templates/<包>/
     目标已存在则跳过。
  3) core/mc/templates/<包>/（内置包）-> data/mc/templates/<包>/
     目标已存在则跳过。

旧数据不存在（全新安装）时只打印一行提示并正常返回，不算失败。
不 import 面板代码，不碰其他插件。
"""

import os
import shutil
import sqlite3
import time
from pathlib import Path

VERSION = "3.9.0"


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


def _check_sqlite(path: Path):
    """打开数据库做一次完整性校验，返回 (sqlite_master 条数, integrity_check 结果)。"""
    conn = sqlite3.connect(str(path))
    try:
        count = conn.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]
        row = conn.execute("PRAGMA integrity_check").fetchone()
        integrity = str(row[0]) if row else "unknown"
    finally:
        conn.close()
    return count, integrity


#: 判断库「有没有内容」看的这几张表（面板启动时会建表，但不会填数据）
_DATA_TABLES = ("player", "social_account", "group_info", "store_doc",
                "server_state", "bind_code", "player_record")


def _db_has_data(path: Path) -> bool:
    """库里有任何一张业务表存在数据 → True。

    空的/损坏的/还没建表的库一律返回 False —— 调用方只在「新库是空的、老库有
    内容」时才动新库，判错方向只会漏迁移，不会覆盖真数据。
    """
    try:
        conn = sqlite3.connect(str(path))
    except sqlite3.Error:
        return False
    try:
        for table in _DATA_TABLES:
            try:
                n = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            except sqlite3.Error:
                continue
            if n:
                return True
        return False
    finally:
        conn.close()


def _migrate_database(ctx, workspace: Path, data_dir: Path) -> None:
    old_db = workspace / "plugins" / "mc_bridge" / "data" / "mc_core.db"
    new_db = data_dir / "mc" / "mc_core.db"

    if new_db.exists():
        if not old_db.is_file() or not _db_has_data(old_db):
            _log(ctx, "INFO", "data/mc/mc_core.db 已存在，跳过数据库迁移")
            return
        if _db_has_data(new_db):
            _log(ctx, "INFO", "data/mc/mc_core.db 已有数据，跳过数据库迁移")
            return
        # 新库是空的、老库有数据：典型情况是「迁移前先启动过一次面板」，那次启动
        # 建了一个只有表结构的空库。空库备份走再用老库顶上 —— 不这么做的话迁移
        # 会一直跳过，用户看到的就是「升级后数据全没了」。
        backup = new_db.with_name(
            new_db.name + ".empty-" + time.strftime("%Y%m%d-%H%M%S"))
        try:
            os.replace(new_db, backup)
        except OSError as e:
            _log(ctx, "ERROR", f"空库备份失败，未做替换: {e}")
            return
        _log(ctx, "WARN", "data/mc/mc_core.db 是空库（迁移前启动过面板），"
                          f"已备份为 {backup.name}，改用老库")
    elif not old_db.is_file():
        _log(ctx, "INFO", "没有旧的 mc_bridge 数据库，跳过数据库迁移")
        return

    new_db.parent.mkdir(parents=True, exist_ok=True)
    tmp_db = new_db.with_name(new_db.name + ".migrating")
    if tmp_db.exists():
        tmp_db.unlink()
    shutil.copy2(old_db, tmp_db)
    try:
        count, integrity = _check_sqlite(tmp_db)
        if integrity.lower() != "ok":
            raise RuntimeError(f"数据库校验失败（integrity_check={integrity}）")
        os.replace(tmp_db, new_db)
    except BaseException:
        tmp_db.unlink(missing_ok=True)
        raise

    _log(ctx, "OK", "数据库已迁移: plugins/mc_bridge/data/mc_core.db -> "
                    f"data/mc/mc_core.db（sqlite_master {count} 项，"
                    "integrity_check=ok，旧文件保留）")


def _copy_template_packages(ctx, src_root: Path, dst_root: Path,
                            label: str, copied: list[str]) -> None:
    if not src_root.is_dir():
        return
    dst_root.mkdir(parents=True, exist_ok=True)
    for src in sorted(src_root.iterdir(), key=lambda p: p.name.lower()):
        if not src.is_dir():
            continue
        dst = dst_root / src.name
        if dst.exists():
            _log(ctx, "INFO", f"模板包已存在，跳过: {src.name}（{label}）")
            continue
        # 先复制到临时目录再改名，避免复制到一半失败留下半成品被下次当成“已存在”
        tmp = dst.with_name(dst.name + ".migrating")
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
        try:
            shutil.copytree(src, tmp)
            os.replace(tmp, dst)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        copied.append(src.name)
        _log(ctx, "INFO", f"模板包已复制: {src.name}（{label}）")


def run(ctx) -> None:
    workspace = Path(_get(ctx, "workspace"))
    data_dir = Path(_get(ctx, "data_dir") or (workspace / "data"))

    old_root = workspace / "plugins" / "mc_bridge"
    old_db = old_root / "data" / "mc_core.db"
    old_templates = old_root / "templates"
    has_old_templates = (old_templates.is_dir()
                         and any(p.is_dir() for p in old_templates.iterdir()))

    if not old_db.is_file() and not has_old_templates:
        _log(ctx, "INFO", "没有需要迁移的 mc_bridge 数据")
        return

    _migrate_database(ctx, workspace, data_dir)

    target_templates = data_dir / "mc" / "templates"
    copied: list[str] = []
    _copy_template_packages(ctx, old_templates, target_templates, "mc_bridge", copied)
    _copy_template_packages(ctx, workspace / "core" / "mc" / "templates",
                            target_templates, "core/mc 内置", copied)
    if copied:
        _log(ctx, "OK", "模板包迁移完成: " + "、".join(copied))
    else:
        _log(ctx, "INFO", "没有需要复制的模板包（目标均已存在）")
