#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""3.9.4 迁移：自定义角色权限档整体废除，权限码归位为 0/1/2/3。

背景：mc_console 并进核心后，角色档（3=自定义角色）已无任何功能引用 ——
命令编辑器 3.9.2 起只开放四档，3.9.4 起群名片放行、远程命令里的角色引用
也一并删除。权限码从六个收敛为四个：

    0  所有人
    1  群主及群管理员
    2  仅群主
    3  已绑定的用户（原 5 重编号而来）

搬什么（都在 data/mc/mc_core.db 的 config 表）：
  1) commands：每条命令的 Permissions  4(旧面板管理员档) -> 1，
     5(旧「已绑定」码) -> 3，3 仅在带非空 CustomRoleId（旧角色档的标志）时 -> 1；
     顺带删掉命令上的 CustomRoleId 字段。
  2) console_options：permissions 按同一张映射表归位，删掉 custom_role_id。
  3) rename_options：删掉 renamePassCustomRoleId（放行名单整块已删）。
  4) 整行删除 config 表里的 'roles'（角色名单不再有消费者）。

幂等：旧 3 靠「带非空 CustomRoleId」识别，归位后该键被删，重复执行是空操作；
库文件不存在（全新安装）直接跳过。
只用标准库，不 import 面板代码。
"""

import json
import sqlite3

VERSION = "3.9.4"

# 旧权限码 -> 新权限码。旧 4（仅面板管理员）没有等价档，归到 1 —— 宁可收紧
# 也不默认放行。旧 3 有歧义：旧「自定义角色档」保存时必带非空 CustomRoleId，
# 而新「已绑定档」（3.9.3 编辑器）CustomRoleId 恒为空 —— 用它区分，见 _remap。


def _remap(cmd: dict):
    """返回该命令应得的新权限码；无需变动返回 None。"""
    old = cmd.get("Permissions")
    if old == 5:
        return 3                       # 旧「已绑定」码，重编号
    if old == 4:
        return 1
    if old == 3:
        # 旧自定义角色档带非空角色 id；新「已绑定」档该字段为空。没有等价档，
        # 旧档归到 1 —— 宁可收紧也不能默认放行。
        return 1 if str(cmd.get("CustomRoleId") or "").strip() else None
    return None


def run(ctx) -> None:
    def log(level, msg):
        fn = getattr(ctx, "log", None)
        if callable(fn):
            fn(level, msg)

    db_path = getattr(ctx, "data_dir", None)
    db_path = (db_path / "mc" / "mc_core.db") if db_path else None
    if db_path is None or not db_path.exists():
        log("INFO", "3.9.4：没有 mc_core.db（全新安装），跳过权限档迁移。")
        return

    con = sqlite3.connect(str(db_path))
    try:
        rows = dict(con.execute("SELECT key, value FROM config").fetchall())

        # ---- commands：权限码归位 + 去掉 CustomRoleId ----
        if "commands" in rows:
            data = json.loads(rows["commands"] or "{}")
            commands = data.get("Commands") or {}
            changed = 0
            for cmd in commands.values():
                if not isinstance(cmd, dict):
                    continue
                old = cmd.get("Permissions")
                new_perm = _remap(cmd)
                if new_perm is not None and new_perm != old:
                    cmd["Permissions"] = new_perm
                    changed += 1
                cmd.pop("CustomRoleId", None)
            if changed:
                con.execute("UPDATE config SET value=? WHERE key='commands'",
                            (json.dumps(data, ensure_ascii=False),))
                log("INFO", f"3.9.4：{changed} 条命令的权限档已归位（旧 3/4 -> 1，5 -> 3）。")

        # ---- console_options：权限码归位 + 去掉 custom_role_id ----
        # 这里的 permissions 历史上只可能是 0-4（保存接口上限 4，默认 1），
        # 旧 3（自定义角色）/ 4（仅面板管理员）都归到 1，无歧义。
        if "console_options" in rows:
            cfg = json.loads(rows["console_options"] or "{}")
            old = cfg.get("permissions")
            if old in (3, 4):
                cfg["permissions"] = 1
                log("INFO", f"3.9.4：远程命令权限档 {old} -> 1。")
            if cfg.pop("custom_role_id", None) is not None:
                log("INFO", "3.9.4：远程命令的 custom_role_id 已删除（角色功能废除）。")
            con.execute("UPDATE config SET value=? WHERE key='console_options'",
                        (json.dumps(cfg, ensure_ascii=False),))

        # ---- rename_options：去掉放行角色 ----
        if "rename_options" in rows:
            cfg = json.loads(rows["rename_options"] or "{}")
            if "renamePassCustomRoleId" in cfg:
                cfg.pop("renamePassCustomRoleId")
                con.execute("UPDATE config SET value=? WHERE key='rename_options'",
                            (json.dumps(cfg, ensure_ascii=False),))
                log("INFO", "3.9.4：群名片的「自定义角色放行」已删除。")

        # ---- roles：整行删除 ----
        if "roles" in rows:
            con.execute("DELETE FROM config WHERE key='roles'")
            log("INFO", "3.9.4：角色名单（roles）已删除 —— 3.9.4 起没有任何功能引用它。")

        con.commit()
    finally:
        con.close()
    log("INFO", "3.9.4：权限档迁移完成。")
