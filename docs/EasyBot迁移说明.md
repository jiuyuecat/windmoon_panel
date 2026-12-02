# 从 EasyBot 导入 Windmoon Panel 数据

> 本文原为 `windmoon_panel/core/mc/迁移说明.md`，2026-12-03 移入 `docs/`。
> 实现位于 `windmoon_panel/core/mc/migrate.py`，页面入口是「系统设置 → 通用设置 →
> 从 EasyBot 导入数据」，面板库为 `windmoon_panel/data/mc/mc_core.db`。

## 准备源数据

1. 先停止 EasyBot，确保 SQLite WAL 已 checkpoint，再复制/打包数据库。只传正在运行的 `EasyBot.db` 可能遗漏 `-wal` 中尚未合并的数据；导入器不会读取或提取 WAL。
2. 保留 EasyBot 原目录作为退路。导入是一次性复制，不做双向同步。
3. 可上传单个 `EasyBot.db`（也接受 `.sqlite`、`.db3`），仅导入数据库数据。
4. 同时导入玩家数据和配置时，上传含唯一数据库及其同级 `dp/` 的 ZIP。数据库位于根目录或一层外包装目录内，例如：

```text
EasyBot.db                 或 EasyBot/EasyBot.db
dp/bind_config.json           EasyBot/dp/bind_config.json
dp/command.json               EasyBot/dp/command.json
```

5. **也可以单独上传配置 ZIP**：将 `dp/` 文件夹本身压成 ZIP，或者只选中 `dp/` 内的配置文件直接压缩。面板只会导入有效且受支持的 JSON 配置，不导入玩家、服务器或历史；ZIP 内可保留 `dp/` 路径，也可把配置文件放在 ZIP 根目录。

ZIP 只提取数据库与支持的配置 JSON，不执行包内代码，也不提取其他文件。拒绝多数据库歧义、多个配置目录、路径穿越、绝对路径、设备名、ADS、符号链接、加密条目、重复/大小写冲突以及文件/目录冲突。数据库/配置最多支持一层包装目录；上传上限 1 GB，ZIP 声明与实际解压上限 2 GB、目录项上限 20000，单配置上限 16 MB。

## 页面：先识别，再确认

1. 点击「上传 EasyBot.db / ZIP」。上传只做只读识别，不修改面板玩家、历史或配置。
2. 预览分别显示数据库及面板配置文件识别状态。配置 ZIP 仅显示「未识别数据库」和「已识别面板配置文件」，并标明仅导入配置；完整 ZIP 列出服务器、玩家、群组等数量及有效配置文件名。
3. 没有同级 `dp/`、空 `dp/`、只有不支持文件或无有效 JSON，均明确显示「未识别面板配置文件」。非法 JSON/结构逐文件报告并跳过，不会假报配置导入成功；有效的其他文件仍可导入。
4. **推荐配置不要求齐全**：支持列表共 9 个文件，缺任意一个仍可导入。预览会显示「已识别 X / 9 个推荐文件」并列出缺少的文件，导入报告里也会提醒；缺少的那些配置本次不会更新，其余照常导入。
5. 核对后点击「确认导入」。确认可能更新已有玩家、群组及同名配置，不是只新增模式。取消不写入。
6. 导入必须先通过 SQLite Backup API 成功备份，再以一个事务写入所有业务数据、配置、服务器清单及迁移元信息。备份失败不开始；任何写入失败整体回滚。失败保留上传文件供重试，成功后清理。

上传临时目录会在约 6 小时后清理。相同 token 不允许并发确认；不同来源的导入同样互斥，忙时请稍后重试。

## 固定的数据范围

| EasyBot 表 | 面板目标 | 说明 |
|---|---|---|
| `ServerInfo` | `store_doc.servers` | 按服务器名称匹配已有服务器；新服务器由面板生成新密钥 |
| `SocialAccount` | `social_account` | 按平台、账号去重 |
| `Player` | `player` | 玩家名、UUID、IP、社交绑定；同 UUID 改名合并 |
| `PlayerServerInfo` | `player_server` | 玩家与服务器归属 |
| `Group` | `group_info` | 群资料、启用状态 |
| `PlayerRecords` | `player_record` | **固定只导入 `Type IN (0,2,4)`：进服、聊天、死亡** |

成就（Type 5）与其他历史不导入。没有历史开关、限量开关或清空历史开关，预览数字与执行筛选完全相同。历史以游标每批 2000 条读取，不整表加载；报告区分本次新增与已导入跳过。

### 历史幂等

独立表 `easybot_record_source` 记录逻辑来源、源记录稳定主键（无主键回退 rowid）、原始内容 SHA-256、目标记录 ID 与导入时间。来源标识与主键都只存**摘要**，不保存明文 Token。每条记录使用其**原始 Token** 的摘要标识来源，缺 Token 时使用固定空源命名空间，不依赖 `ServerInfo`、上传路径或整个数据库哈希。因此新增、删除服务器不会重新导入旧历史；不同数据库中相同 Token、主键和内容的记录也视为同一条。相同发言若源记录 ID 不同，仍各自保留。修改已有源记录的内容会作为一个新版本导入，不删除原记录。

不在 `player_record` 内容上建立唯一约束；合法的相同内容历史、导入器上线前已有的重复数据都保留，不做全表去重或清理。旧版未记录来源的历史第一次使用本导入器时可能再次导入，这是避免误删真实重复事件的取舍。

## 支持的配置

| 同级 `dp/` 文件 | 面板配置键 |
|---|---|
| `bind_config.json` | `bind_config` |
| `bind_query_config.json` | `bind_query` |
| `command.json` | `commands` |
| `sync.json` | `sync` |
| `quit_options.json` | `quit_options` |
| `template_keywords.json` | `template_keywords` |
| `template_settings.json` | `template_settings` |
| `robot.json` | `rename_options`（仅群名片相关字段） |
| `group_options_all.json` | 各群欢迎语 |

角色配置和已移除的远程命令分组不导入。JSON 必须是对象，关键嵌套结构也会校验；非法文件保留现有面板设置。

`sync.options`、绑定必需服务器与服务器消息、自定义命令 `Commands.*.Scopes[*].Servers`、模板关键词里的服务器 Token，会在**本次导入过程中**用源库 `ServerInfo` 临时映射到面板服务器 ID。映射只存在于内存，导入结束即丢弃；映射不到的引用直接跳过并提醒，**不会把旧 Token 写进面板配置**。图片模板保留原配置，由模板层按模板 key 回退到 EasyBot 旧运行时 ID。

旧 EasyBot Token 不会被保存：服务器一律使用面板生成的 `wm_...` 密钥，也不写入 `easybot_token` 之类的关联字段。旧版本遗留在服务器清单里的该字段会在导入时清除（只删字段，不动密钥）。导入后请在 MC 服务器的 WindmoonBridge 配置中填入面板生成的密钥，使用双向 WS 桥地址（通常 `ws://<面板IP>:24770/mc/bridge`）。

单独上传配置 ZIP 时没有源服务器清单，无法映射旧 Token，因此服务器相关引用会被跳过并提醒；需要完整映射请上传包含 `EasyBot.db` 的 ZIP。

## 命令行

从面板根目录运行，同样固定导入进服/聊天/死亡并强制备份：

```bash
# 只识别指定源，不导入
python -m core.mc.migrate --source D:/EasyBot --scan

# 执行导入
python -m core.mc.migrate --source D:/EasyBot

# 隔离测试目标库（不使用线上 data/mc）
python -m core.mc.migrate --source D:/EasyBot --data-dir D:/migration-test
```

CLI 接受源目录或 `EasyBot.db` 路径；ZIP 请通过页面上传。未指定源会尝试自动查找。CLI 执行命令本身即确认操作，不另弹确认。

## 备份与核对

备份保存到系统临时目录 `mc_console-backup/`，使用唯一文件名；SQLite Backup API 包含已提交的目标 WAL，并执行完整性检查。报告给出完整备份路径。临时目录可能被系统清理，需长期留存请复制走。回退时先停止面板，再使用备份恢复，并妥善处理旧 WAL/SHM，勿在运行中覆盖数据库。

核对玩家 UUID、绑定、服务器归属、群欢迎语和各配置页面；预览历史数应等于本次新增加已导入跳过。相同源再导入，历史新增应为 0。备份存在并且桥使用新密钥后，再决定何时归档 EasyBot。
