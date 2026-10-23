# demo_plugin —— Windmoon Panel 插件模板

这是一个**可以直接运行**的最小插件，演示了写业务插件最常用的几件事：

- 注册 AJAX 页面并挂到侧边栏（`register_AJAX_webpage` + `register_sidebar`）
- 注册 JSON 接口（`register_webpage`）
- 监听 QQ 群消息命令 `.demo` 并回复（`core_api.on` + `core_api.qq`）
- 注册健康检查（`register_health_check`）
- 用 `plugin_data_dir()` 和 `load_json` / `save_json` 持久化 JSON
- 数据目录放在 `data/`，升级时不会被覆盖

目录结构：

```text
demo_plugin/
├── config.json                 # 插件元信息（name/version/入口函数等）
├── main.py                     # 插件代码
├── requirements.txt            # pip 依赖（本模板全部注释，不需要装包）
├── README.md
└── update/migrations/
    └── 1.0.0.py                # 迁移脚本示例（幂等、只用标准库）
```

## 1. 直接使用

1. 把 `demo_plugin/` 整个目录复制到面板根目录的 `plugins/` 下：

   ```text
   <面板根目录>/plugins/demo_plugin/
   ```

2. 重启面板，或在「仪表盘 → 已加载插件」里点「重载」。
3. 侧边栏「插件与功能」会出现「示例插件」；打开后能看到统计页面。
4. 在 QQ 群里发 `.demo`，机器人回复「模板插件收到了第 N 次 .demo 命令」。

> 说明：`plugins/` 是运行时目录，**不进 git**。插件靠面板的「上传插件」分发。

## 2. 改成你自己的插件（改名清单）

复制目录后，至少改这几处，避免和别的插件撞名：

| 位置 | 要改什么 | 说明 |
|---|---|---|
| 目录名 | `demo_plugin` → 你的插件目录名 | 安装后的目录名 = zip 顶层目录名 |
| `config.json` → `main.name` | `demo_plugin` → 你的插件名 | 依赖、权限、事件归属都用它 |
| `main.py` → `PAGE_NAME` | `demo_plugin_home` → 唯一页面名 | AJAX 页面名是全局字典，重名会静默覆盖 |
| `main.py` → `API_PATH` | `/demo_plugin/api/stats` → 你的路径 | 同一路径只能有一个视图 |
| `main.py` → `HEALTH_NAME` | `demo_plugin` → 唯一键名 | 健康检查表按这个键存 |
| `main.py` → `COMMAND` | `.demo` → 你的命令 | `is_command()` 只比消息第一个词 |
| 侧边栏文字 | `示例插件` → 你的显示名 | 见 `register_sidebar` 第一个参数 |
| `README.md` / `requirements.txt` | 按需 | |

建议 `main.name`、目录名、zip 顶层目录名三者保持一致，否则升级判断、依赖声明和查日志时容易对不上。

## 3. 打包上传

面板只接受 **zip**，且 zip 里必须**只有一个顶层目录**，顶层目录下直接是 `config.json`：

```text
demo_plugin-1.0.0.zip
└── demo_plugin/
    ├── config.json
    ├── main.py
    ├── requirements.txt
    └── update/
        └── migrations/
            └── 1.0.0.py
```

打包命令（在 `demo_plugin/` 的**上一级**目录执行）：

```bash
# Linux / macOS
zip -r demo_plugin-1.0.0.zip demo_plugin

# Windows PowerShell
Compress-Archive -Path demo_plugin -DestinationPath demo_plugin-1.0.0.zip
```

不要打成 `xxx/demo_plugin/...` 这种多一层目录的结构，也不要只压缩 `main.py`。

然后到面板「插件管理 → 上传插件」上传。上传接口是
`POST /api/admin/plugins/upload`（字段名 `file`），支持 `dry_run=1` 先看计划。

## 4. 版本号与迁移

版本号写在 `config.json` 的 `main.version`。面板按「提取所有数字段」比较版本：

- `1.2` 与 `1.2.0` 视为相同；
- `v1.2.3`、`1.2.3-beta` 都能解析，后缀被忽略；
- 新版本 > 旧版本 = `upgrade`，**只有 upgrade 会执行迁移脚本**；
- 新版本 < 旧版本 = `downgrade`，上传时要显式确认，数据可能不兼容；
- 版本相同 = `same`，直接覆盖。

### 4.1 加一个迁移

1. 把 `main.version` 从 `1.0.0` 改成 `1.0.1`（或 `1.1.0`）。
2. 新建 `update/migrations/1.0.1.py`，导出 `run(ctx)`：

   ```python
   def run(ctx):
       ctx.log("开始迁移 1.0.1", "INFO")
       # ctx.data_dir      -> Path(<插件目录>/data)
       # ctx.plugin_dir    -> Path(<插件目录>)
       # ctx.old_version / ctx.new_version / ctx.version
       # ctx.backup_dir    -> 旧插件目录备份（data/plugin_trash/...），可能为 None
   ```

3. 把新脚本一起打进 zip。面板会执行所有 `旧版本 < 脚本版本 <= 新版本` 且未执行过的脚本，按版本升序。

迁移脚本的硬性要求：

- **只用标准库**：迁移在插件重新加载之前执行，这时新加的第三方包可能还没装。
- **必须幂等**：重复执行结果要一致；示例脚本会先读旧文件、只补缺失字段。
- 只改 `ctx.plugin_dir` / `ctx.data_dir` 里的东西；插件目录之外的文件不在回滚范围内。
- `ctx.log(message, level="INFO")`：**消息在前、级别在后**。

### 4.2 备份与回滚

上传前面板会把旧插件目录整个移到 `data/plugin_trash/<目录名>-<时间戳>`；
解压/迁移任何一步失败，都会删掉新目录并把备份移回原位，返回 `rollback=True`。
所以升级期间不要手动改 `plugins/<插件>/`，否则回滚可能丢改动。

### 4.3 `data/` 与 `config.json` 的区别

- `config.json` 随包发布，升级时会被新包里的那份**覆盖**；
- `data/` 会被**合并保留**（旧插件的 `data/` 合并进新目录），迁移脚本也在新数据上跑。

结论：用户会改、每台服务器不同的数据放 `data/`；随代码走的默认值放 `config.json`。
本模板的 `stats.json` 就放在 `data/` 里。

## 5. 本模板的接口与数据

| 项目 | 值 |
|---|---|
| AJAX 页面 | `/page/demo_plugin_home` |
| JSON 接口 | `GET /demo_plugin/api/stats` |
| 群命令 | `.demo` |
| 健康检查键 | `demo_plugin` |
| 数据文件 | `<插件目录>/data/stats.json` |

`stats.json` 结构：

```json
{
  "replies": 0,
  "last_gid": null,
  "last_uid": null,
  "last_at": ""
}
```

## 6. 常见问题

**Q：发 `.demo` 没反应？**
先确认 QQ 已连接（面板「QQ 连接」页），再确认命令是消息的第一个词（`@机器人 .demo` 的第一个词是 CQ 码，不匹配）。如果打开了 `USE_GROUP_CONTROL`，还要在群聊控制页里勾选目标群——白名单为空时所有群都不响应。

**Q：页面打开是空白？**
侧边栏的 `page_name` 必须是 `register_AJAX_webpage` 注册的 `name`（`demo_plugin_home`），不是 `API_PATH`。`load_page` 找不到页面时返回 404 页面但 HTTP 状态码是 200。

**Q：改了 `config.json` 不生效？**
重载插件。`plugin_config()` 每次都从磁盘读，但插件若在 `init` 里缓存了配置，就需要重载才能重新读。

**Q：重载后计数翻倍 / 命令处理两遍？**
事件监听器必须通过 `core_api.on()` 注册（带 `owner`，卸载时自动摘）；自己往 `state.event_bus` 里塞的监听器不会被清理。定时任务也不会随卸载停止，模板里的做法见开发文档 8.3。

## 7. 更多

完整的 API 签名、事件表、异步规则和坑，见仓库根目录的
[`docs/插件开发文档.md`](../../插件开发文档.md)。
