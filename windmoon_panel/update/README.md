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

## 何时执行

`update.py` 每次更新时：

1. 同步**前**读工作区 `config/config.yaml` 的 `panel.version` 作为旧版本；
2. 从 Gitea 同步整仓文件；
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
