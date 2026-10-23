"""demo_plugin 的 1.0.0 迁移脚本（示例）。

面板在升级插件时执行本文件（只有「旧版本 < 1.0.0 <= 新版本」才会跑到），
入口必须是 `run(ctx)`。契约见 docs/插件开发文档.md 第 13.3 节：

    ctx.plugin_dir      Path  插件根目录
    ctx.data_dir        Path  <插件目录>/data
    ctx.old_version     str   升级前版本
    ctx.new_version     str   升级后版本
    ctx.version         str   本脚本的版本号（= 文件名主干 "1.0.0"）
    ctx.migrations_dir  Path  <插件目录>/update/migrations
    ctx.backup_dir      Path | None  旧插件目录备份
    ctx.log(message, level="INFO")

硬性要求：
  * 只用标准库（迁移发生在插件重新加载之前，第三方依赖可能还没装）；
  * 必须幂等（同一份数据重复执行结果一致）；
  * 只改 ctx.plugin_dir / ctx.data_dir 里的文件，目录外的改动不会被回滚。
"""

import json
import os
import tempfile

# 1.0.0 期望的字段与默认值；只补缺失的键，不覆盖用户已有的值。
DEFAULTS = {
    "replies": 0,
    "last_gid": None,
    "last_uid": None,
    "last_at": "",
}


def _atomic_write_json(path: str, data: dict) -> None:
    """标准库实现的原子写：临时文件 + fsync + os.replace。"""
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".stats-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    finally:
        # os.replace 成功后临时文件已经不存在；失败时清理掉，别留垃圾。
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def run(ctx):
    data_dir = str(ctx.data_dir)
    os.makedirs(data_dir, exist_ok=True)
    stats_path = os.path.join(data_dir, "stats.json")

    stats = {}
    if os.path.exists(stats_path):
        try:
            with open(stats_path, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                stats = loaded
            else:
                raise ValueError("stats.json 顶层不是对象")
        except (OSError, ValueError) as exc:
            # 文件坏了不要直接覆盖：先留一份 .corrupt 备份，再从空数据重建。
            backup = stats_path + ".corrupt"
            try:
                os.replace(stats_path, backup)
                ctx.log(f"stats.json 无法解析（{exc}），已备份到 {backup}", "WARN")
            except OSError as move_exc:
                ctx.log(f"stats.json 无法解析且备份失败：{move_exc}", "ERROR")
            stats = {}

    # 旧版本（<1.0.0）用的是 count 字段，这里兼容改名。
    if "replies" not in stats and "count" in stats:
        try:
            stats["replies"] = int(stats["count"])
        except (TypeError, ValueError):
            stats["replies"] = 0

    changed = False
    for key, value in DEFAULTS.items():
        if key not in stats:
            stats[key] = value
            changed = True

    if changed or not os.path.exists(stats_path):
        _atomic_write_json(stats_path, stats)
        ctx.log(f"已初始化 {stats_path}", "INFO")
    else:
        ctx.log("stats.json 已存在且字段完整，跳过", "INFO")
