# update/ —— 更新工具与版本迁移

`update.py` 是用户手动运行的整仓更新脚本：在 Git 仓库里位于
`windmoon_panel/update.py`，部署后就在面板根目录。本目录只放与更新相关的
文件，不参与面板运行。

## 仓库布局（2026-12 起）

Git 仓库根上移后，仓库根下是：

```text
windmoon_panel/     ← 面板本体，update.py 的部署根
docs/               ← 文档，不部署
WindmoonBridge/     ← MC 插件源码，不部署
```

`update.py` 下载归档后会把 `windmoon_panel/` 子目录当作部署根，只把它里面的
文件同步到面板工作区；找不到这个子目录时退回归档根（兼容旧的纯面板仓库）。
`docs/`、`WindmoonBridge/` 不会被同步进面板目录。

## 错位布局的修复

旧版 `update.py` 曾把归档根当面板根，更新后工作区会出现
`<面板>/windmoon_panel/main.py`，而根目录的 `main.py` / `config/config.yaml`
被删，面板起不来。拿到修复版 `update.py` 后，就地合并（不下载、不覆盖其它文件）：

```bash
python update.py /path/to/windmoon_panel --repair
```

历史事故中曾有独立兜底脚本 `repair_update.py`，现已删除；错位自修复已内建在
`update.py` 的 `--repair`。

修复只把 `windmoon_panel/` 里的面板文件合并回根目录，`RUNTIME_PATTERNS` 里的
运行时数据（data/、config/qqbot.yaml、plugins/*/data、插件 config.json 等）
一律跳过；旧目录与误放文件会挪进 `_backup/repair-<时间戳>/`，不会直接删除。
普通 `python update.py` 在下载前也会自动做这一步。

## 迁移脚本放哪

`update/migrations/<版本>.py`，文件名就是目标版本号，例如 `3.9.0.py`。
`3.9.0` 是第一个迁移脚本（mc_bridge 插件数据 → 核心 mc_console 的 `data/mc/`）。

现有 6 个迁移脚本索引（脚本自身备份列只列脚本内额外备份；每个脚本执行前
`update.py` 框架层还会统一用 SQLite Backup API 对 `data/mc/mc_core.db` /
`mc_stats.db` 做含 WAL 的快照到 `data/mc/_backup-<版本>-<时间戳>/`）：

| 版本 | 做什么 | 幂等手段 | 脚本自身备份 |
|---|---|---|---|
| `3.9.0.py` | 把 `plugins/mc_bridge/data/mc_core.db` 与两套图片模板包搬进 `data/mc/` | 目标已有数据就跳过；目标已存在则跳过 | 空库时把空 `mc_core.db` 备份为 `mc_core.db.empty-<时间戳>` 再替换；旧库保留不删 |
| `3.9.4.py` | 废除自定义角色权限档，`commands` / `console_options` / `rename_options` 权限码归位为 0/1/2/3，删 `roles` 行 | 旧 3 靠非空 `CustomRoleId` 识别、归位后删键，重复跑为空操作 | 无（依赖框架层统一备份） |
| `3.11.4.py` | 删除 `config` 表里的 `console_options` 整行 | 删不存在的行是空操作 | 无（依赖框架层统一备份） |
| `3.11.5.py` | 删除 `bridge` 配置里的 `ws_enabled`（双向桥常开） | 键不存在是空操作 | 无（依赖框架层统一备份） |
| `3.11.10.py` | 删除 `commands` 每条命令的旧字段 `CustomBindRequired` / `MultipleAccountTips` | 没有字段是空操作 | 无（依赖框架层统一备份） |
| `3.12.6.py` | 把 `player_session` / `player_geo` 从 `mc_stats.db` 搬进 `mc_core.db`，并按会话明细重算 `player` 的累计时长/次数/活跃/最后上线 | 按会话 id 去重，目标已有数据不重复插入 | 搬前 `mc_stats.db` 备份为 `mc_stats.db.pre-3.12.6-<时间戳>`（旧实现只拷主文件漏 WAL，现已有框架层完整快照） |

## 何时执行

`update.py` 每次更新时：

1. 同步**前**读工作区 `config/config.yaml` 的 `panel.version` 作为旧版本；
2. 从 Gitee（默认）或 GitHub 同步整仓文件（归档优先、`git clone` 兜底）；
3. 同步**后**再读一次作为新版本；
4. 按语义版本排序，执行满足 `旧版本 < 脚本版本 <= 新版本` 且未记录在 `data/migrations.json` 的脚本。
5. 版本没变时也检查一遍：只要还有「版本不高于当前、却没记录」的脚本就补跑。这样「旧版 update.py 只同步文件、没跑迁移」的升级，再跑一次普通 update 就能补上。

读不到 `panel.version` 时打印 WARN 并跳过迁移。

相关命令：

- `python update.py --no-migrate`：只同步文件，不执行迁移；
- `python update.py --migrate-only`：不下载、不覆盖文件，只按当前版本执行尚未记录的迁移（迁移失败后重跑用）；
- `python update.py --repair`：只修复错位布局，不下载、不覆盖其它文件。

`workspace` 参数可以省略，默认是 `update.py` 所在目录（在面板根目录直接运行即可）。

迁移失败时：打印 ERROR、不把该版本写入 `data/migrations.json`、停止后续迁移；文件同步已经完成，退出码为 2。
执行每个脚本前的数据库快照若失败，同样立即中止、不写迁移记录，按迁移失败处理（退出码 2）。

`data/mc/*` 和 `data/migrations.json` 是运行时数据，更新器永不覆盖或删除。

## 3.9.0 迁移的防呆

升级到 3.9.0 时，如果**先启动了面板、后跑迁移**，`data/mc/mc_core.db` 会被面板
建出一个只有表结构的空库。`3.9.0.py` 能识别这种情况：把空库备份成
`mc_core.db.empty-<时间戳>`，再用 `plugins/mc_bridge/data/mc_core.db` 顶上。
新库里已经有业务数据时一律跳过，绝不覆盖。正确的顺序仍是先迁移、再启动：

```bash
python update.py . --migrate-only   # 或不带 --migrate-only 的正常更新
```

## 脚本约定

- 入口：调用 `run(ctx)`。ctx 字段：
  - `workspace` (`Path`)：工作区根目录；
  - `old_version` (`str`)：同步前的版本（`--migrate-only` 时为 `"0.0.0"`）；
  - `new_version` (`str`)：同步后的版本（即当前版本）；
  - `data_dir` (`Path`)：`workspace/data`；
  - `log` (可调用对象)：`log(level, msg)`，level 如 `"INFO"` / `"OK"` / `"WARN"` / `"ERROR"`。
- **必须幂等**：重复执行不能产生重复数据或报错（目标已存在就跳过）。
- **只用标准库**：不要 import 面板代码或第三方包。
- 不碰其他插件的数据，迁移结果打印清楚。
