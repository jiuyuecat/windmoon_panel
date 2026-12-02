# WindmoonBridge 更新日志（重建说明）

> 本目录位于 `docs/3_mc插件更新日志/`（2026-12-03 从 `WindmoonBridge/更新日志/` 移入）。
> 本目录是 2026-12-03 从残留物重建的结果，**不是原始日志原文**。
> 原始 `更新日志\` 目录随工作区误删；WindmoonBridge 是独立 Gradle 工程 + 独立 git 仓库，
> 仓库没有 remote，只在本地，因此无法从远端找回。

## 一、重建依据

- `WM.面板连接WindmoonBridge-3.0.1.jar`（位于工作区根，67,942 字节，mtime
  2026-11-16 18:35:50 +0800；重建产物在 `WindmoonBridge/build/libs/`；
  3.0.1 已按用户确认补 `GET_SERVER_INFO` 三个字段，见该文件第 53 条）；
- `tmp/decompile/org/windmoon/*.java`（3.0.1 反编译，14 个类）；
- `tmp/jarx/plugin.yml`、`tmp/jarx/config.yml`（jar 内资源）；
- `windmoon_panel/core/mc/桥接协议.md`；
- 面板仓库历史里的更新日志：`docs/1_面板更新日志/`；`mc_bridge` / `mc_console` 插件日志
  已随插件目录调整从工作区移除（面板 git 历史可查）；
- `恢复交接.md` 2.1 / 2.2 / 4.4 / 4.5，`docs/面板开发文档.md` 9.7。

完整的检索记录、原文引用与证据出处见 `tmp/logs/bridge-changelog-evidence.md`。

## 二、本目录文件

| 文件 | 版本 | 日期 | 性质 | 证据来源 |
|---|---|---|---|---|
| `2026.10.14-2.0.0.txt` | 2.0.0 | 2026-10-14 | 重建摘要 | 面板 git 历史中的 mc_bridge 日志 2026.10.14-2.0.0 的「MC 侧：需要 WindmoonBridge >= 2.0.0」及双向桥说明（该插件日志已移出工作区） |
| `2026.10.15-2.1.0.txt` | 2.1.0 | 2026-10-15（2026-10-17 同版本重打包） | 重建摘要 | 面板 git 历史中的 mc_bridge 日志 2.1.0 / 2.7.0（该插件日志已移出工作区）、`windmoon_panel/core/mc/桥接协议.md` |
| `2026.11.04-3.0.0.txt` | 3.0.0 | 2026-11-04 | 重建摘要 | `docs/1_面板更新日志/2026.11.04-3.12.0-panel.md`、`2026.11.04-3.12.1-panel.md` |
| `2026.11.16-3.0.1.txt` | 3.0.1 | jar 文件时间 2026-11-16 | **版本基线** | 3.0.1 jar 反编译 + `桥接协议.md` + `docs/1_面板更新日志/2026.11.08-3.12.2-panel.md` 第五节 + `windmoon_panel/core/mc/db.py` 的 3.0.1 注释 |

## 三、有证据的版本

能确定「Java 桥某个版本做了什么」的只有四个版本：

1. **2.0.0（2026-10-14）**：引入双向 WebSocket；绑定、群服互通、远程操作改由双向桥完成；
   在线人数 / TPS / MOTD 走 WS 状态帧；工单仍走 HTTP。
2. **2.1.0（2026-10-15，2026-10-17 同版本重打包）**：插件侧只填一个 `bridge.url`；
   桥端口 24770；工单改走 `SUBMIT_TICKET`；重打包补上远程命令真实回显、`as_player`、
   PAPI `setPlaceholders(OfflinePlayer, String)` 修复。
3. **3.0.0（2026-11-04）**：新增 MSPT、CPU、内存、磁盘、ping、加入地址、AFK、插件清单上报；
   2.1.1 未发布，内容并入本版。
4. **3.0.1（jar 文件时间 2026-11-16；面板 3.12.2 日志 2026-11-08 已引用）**：相对 3.0.0
   新增状态帧 `cpu_temp` 与进退服帧 `world`；其余为 3.0.1 的完整功能面基线。

2.0.0 / 2.1.0 / 3.0.0 的日期取自同批面板侧日志（`mc_bridge 2.0.0`、`mc_bridge 2.1.0`、
`mc_bridge 2.7.0`、`panel 3.12.0`），不是 Java 仓库的原始提交时间；3.0.1 的日期说明见第五节。

## 四、无法恢复的部分

1. **原始逐条日志**：`更新日志\` 目录与 WindmoonBridge 独立 git 仓库随工作区删除，
   仓库无 remote，无法找回；本目录没有任何原始 txt 可以对照。
2. **2.0 之前的初始版本**：只知道 2026-10-08 面板 3.4.0 已接入 WindmoonBridge 的
   HTTP 状态 / 工单上报，但该日志没写 Java 插件版本号；2.x 日志也只称「低于 2.1 的旧版
   只会走 HTTP 上报」。**具体版本号、日期、改动清单均无记录**，因此不生成日志，
   也不猜它是 1.0.0。
3. **2.1.1**：面板 3.12.0 日志明确写「2.1.1 未发布内容并入 3.0.0」。未发布，无日志；
   内容细节也没有记录。
4. **2.2.0 ～ 2.8.1**：这些是面板侧 `mc_bridge` / `mc_console` 模块的版本号，不是 Java 桥
   版本。对应日志逐条写明「Java 侧没有改动，仍是 2.1.0」；2.7.0 只是「同版本重打包，
   版本号没有变」。不生成 Java 日志。
5. **3.0.1 之后的版本**：`docs/1_面板更新日志/` 中 3.12.3 ～ 3.13.15 的「MC 侧」均写
   「协议无变化」「WindmoonBridge 无需更新」或「仍建议 >= 3.0.1」。没有更新的 Java 版本
   证据，不生成 3.0.2 / 3.1.x。
6. **2.0.0 / 2.1.0 / 3.0.0 的逐条原始日志**：只能按面板日志与协议重建到类别级，
   无法还原原文。现有文件里每一条都能在
   `tmp/logs/bridge-changelog-evidence.md` 找到出处。

## 五、`2026.11.16-3.0.1.txt` 的性质

- 它是**版本基线**，不是 3.0.1 的原始发布日志；
- 记录的是 3.0.1 这个切片的完整功能面：exec_op 清单、状态帧字段、配置键与默认值、
  命令与权限、绑定拦截、PAPI、CPU 温度回退、Paper / Folia 兼容范围；
- 相对 3.0.0 的**确定变化**只有两条：状态帧 `cpu_temp`、进退服帧 `world`；
  文件里第 3、4 条已单独标明，其余条目是基线盘点，不应理解成「3.0.1 新增」；
- 日期取自 jar 文件时间 2026-11-16 18:35；面板 3.12.2 的日志（2026-11-08）已经引用
  3.0.1，确切发布日无原始记录。

## 六、今后怎么写

沿用交接文档 4.4 / 面板开发文档 9.7 的 Java 桥格式：

- 路径：`WindmoonBridge\更新日志\YYYY.M.D-<版本>.txt`；
- 编码 UTF-8，换行 **CRLF**；
- 极简 txt，一行一句，带序号；只记 Java 侧，不抄面板日志；
- 版本号唯一来源：`WindmoonBridge/gradle.properties` 的 `version=`；
- 提交粒度通常是一个版本一条提交，信息 `WindmoonBridge <版本>：<做了什么>`；
- 只有用户明确说「版本更新 / 推送」才写；「补日志」不等于升版本；
- 不写「老配置兼容」这类不存在的事；不写没有证据的「修复了 X」。

新增版本时，先确认 `plugin.yml` 里的版本与 `gradle.properties` 一致，再按上面的命名
新建文件；写完后用下面的命令检查 CRLF 与编码：

```bash
python -c "from pathlib import Path; [print(p.name, 'CRLF=', p.read_bytes().count(b'\r\n'), 'LF=', p.read_bytes().count(b'\n')) for p in Path(r'docs/3_mc插件更新日志').glob('*.txt')]"
```

每个文件的 `CRLF` 数应等于 `LF` 数（没有单独的 LF），且能被 UTF-8 正常解码。

## 七、口径提醒（重建时发现的差异）

1. **上报间隔**：交接文档 2.2 写 `report.interval_seconds` 默认 5、最小 5；3.0.1 jar 的
   `config.yml` 与代码都是**默认 30、最小 10**。本目录以 jar 为准。
2. **Spigot**：交接文档与面板 README 写支持 Paper / Spigot / Leaf / Folia；3.0.1 代码直接
   引用 Paper 专有 API（`AsyncScheduler`、`AsyncChatEvent`、`getPluginMeta`），没有 Spigot
   兼容分支。3.0.1 基线只写 Paper 系（Paper / Leaf / Folia）。
3. **`GET_SERVER_INFO`**：`桥接协议.md` 列出 `tps` / `memory_used` / `max_memory`，并注明
   「仅约定新版 WindmoonBridge 的回帧」；3.0.1 jar 只回 7 个字段，不含这三项。基线按 jar
   实际写，不把协议文档里的新字段倒填给 3.0.1。
   **恢复后升级（2026-12-03，版本号未升）**：经用户确认，已在 `BridgeActions.serverInfo()`
   补上 `tps` / `memory_used` / `max_memory`，见 `2026.11.16-3.0.1.txt` 第 53 条。
4. **`BAD_TOKEN`**：协议文档说插件可据错误码区分「明确拒绝」与「网络断了」；3.0.1 代码的
   `rejected` 标记没有赋值调用点，实际仍会重连，`/wm test` 的「被面板拒绝」分支不会触发。
5. **`DATA_RECORD`**：3.0.1 退服用 `type=1`，面板表注释把 1 标为「其它」；聊天只发
   `SYNC_MESSAGE`，不另发 `DATA_RECORD`。这是两边的口径差异，不是本次恢复引入的。
