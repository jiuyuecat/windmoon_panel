# Windmoon Panel（风月管理面板）

一个自托管的 Minecraft 服务器 + QQ 群一体化管理面板。Flask + gevent + SQLite，
单进程跑起来就是一个完整的后台：网页端管服务器、玩家、QQ 群和图片模板，
MC 服务器上装一个轻量 Java 插件（WindmoonBridge）就能双向通信。

> 本项目是 **EasyBot** 的替代实现 —— EasyBot 的全部功能
> （图片模板、数据管理、绑定、群服互通、自定义命令、退群事件、群名片）
> 都搬进了面板，**不需要再同时跑 EasyBot**，并提供一键导入旧数据。

仓库结构：`windmoon_panel/`（面板本体）、`WindmoonBridge/`（Minecraft Java 桥）、
`docs/`（开发文档与更新日志归档）。

---

## 功能一览

### 面板层

| 功能 | 说明 |
|---|---|
| 仪表盘 | 系统资源（CPU / 内存 / 网卡三条曲线）、MC 服务器状态、数据简报 |
| 用户管理 | 账号、角色（管理员 / 普通用户）、邀请码注册、插件权限分配 |
| 系统设置 | 自动刷新间隔、仪表盘网卡与磁盘、图片渲染引擎、转发设置、QQ 连接、EasyBot 导入 |
| 插件管理 | 上传 / 启用 / 卸载插件，依赖自动安装与清理，版本升降级 |
| 面板日志 | 实时日志流（SSE 推送，非轮询），等级筛选、暂停、清屏 |

### MC 服务器

| 页面 | 说明 |
|---|---|
| 服务器列表 | 服务器清单、密钥生成、桥接参数、实时在线人数 / TPS / 内存 |
| 服务器状况 | 上线状况、玩家会话、地理位置、性能状态、插件概览（自研 SVG 图表库） |
| 数据管理 | 社交账号、玩家管理、群组管理、绑定设置 |
| 命令管理 | 自定义命令（关键词 → 文本 / 指令 / PAPI）、远程命令 |
| 扩展管理 | 玩家反馈工单、图片模板、群服互通、群名片更改 |

### QQ 群

- 群消息收发、群成员管理（OneBot 协议，兼容 NapCat / LLOneBot）
- 玩家 ↔ QQ 绑定（进服拦截 → 群里输码 → 放行）
- 群服互通（聊天 / 死亡 / 进退双向同步）
- 关键词触发自定义命令、图片模板出图

---

## 快速开始

### 环境要求

- **Python 3.10+**（开发环境用 3.12；`update.py`、qqbot 与 qq_wordcloud 的部分文件用了
  `X | None` 这类 3.10 才支持的类型写法，`main.py` 入口也会在启动前检查版本）
- Windows / Linux 均可
- 想用图片渲染功能的话，需要能跑 Playwright 的浏览器（面板可以自己下载内核）

### 启动

```bash
cd windmoon_panel
python main.py
```

就这样。首次启动时 `core/bootstrap.py` 会自动：

1. 创建 `.venv` 虚拟环境；
2. 并发测速国内 PyPI 镜像，挑最快的装依赖；
3. 建库、生成默认配置、初始化账号系统。

启动后访问 `http://<本机IP>:56789`。首次启动（一个用户都没有、且引导从未完成）
会进入 `/setup` 引导页：按控制台输出的一次性口令创建第一个管理员账号，
不再自动建 `admin` / `admin`。一次性口令只存在内存里、只打印一次，
提交成功或面板重启即失效，也不会写进日志文件；若错过口令，删掉
`data/auth.yaml` 后重启即可重新进入引导。

> 如果自动装依赖失败（多半是网络），可以手动：
> `.venv/Scripts/python -X utf8 -m pip install -r requirements.txt`
> （Linux 是 `.venv/bin/python`）

### 端口

| 端口 | 用途 |
|---|---|
| `56789` | 网页端口（Flask，改 `config/config.yaml` 的 `server.port`） |
| `24770` | MC 双向桥 WebSocket（改面板「服务器列表 → 桥接参数」） |

两个端口**不一样**，别把桥地址写成网页端口 —— 那样握手根本连不上。

---

## MC 服务器端：WindmoonBridge

面板和 MC 服务器之间靠一个 Java 插件通信，代码在本仓库的 `WindmoonBridge/` 子目录
（独立 Gradle 工程，构建产物 `build/libs/WindmoonBridge-<版本>.jar`）。

- 支持 **Paper / Leaf / Folia**（Paper 系 API；Folia 上 TPS 显示为 `–`，架构上没有全局 TPS 概念）
- 独立注册 `ez-statistic` 统计占位符（如 `%ez-statistic_PLAY_ONE_MINUTE%`），无需安装 EasyBot；若服务器已装 EasyBot 并注册了同名扩展则不重复注册
- 双向 WebSocket，一个地址就够：

```yaml
bridge:
  url: "ws://<面板IP>:24770/mc/bridge"
  key: "<面板生成的密钥>"
```

在面板「服务器列表 → 添加服务器」会直接给出这段配置，照抄即可。
密钥每台服务器一把，泄露只影响一台，页面上随时可以重新生成。

**最低版本 2.1.0** —— 更早的版本只会走 HTTP 上报，而面板已经不再接收。

---

## 目录结构

仓库根是 `WindmoonPanel/`：面板本体在 `windmoon_panel/` 子目录，Java 桥在
`WindmoonBridge/`，文档与更新日志在 `docs/`。

```
windmoon_panel/
├── main.py              # 主程序（Flask 路由、启动流程、SSE、日志）
├── update.py            # 整仓更新脚本（从 Gitee / GitHub 拉取并同步，跑版本迁移）
├── requirements.txt     # 面板核心依赖（插件依赖各自声明）
│
├── api/                 # 插件开发接口（CoreAPI 门面）
│   ├── core.py          # 核心 API 实现
│   ├── standard.py      # 插件可调用的标准接口
│   ├── state.py         # 全局状态（侧边栏、插件注册物）
│   ├── qq_api.py        # QQ 接口封装
│   ├── qq_admin.py      # QQ 连接管理路由
│   └── group_control.py # 群聊控制（逐功能勾群）
│
├── config/
│   ├── config.yaml      # 面板配置（版本号、端口、日志级别）—— 跟仓库走
│   └── loader.py        # 配置读写
│
├── core/                # 面板核心
│   ├── bootstrap.py     # 自举（建 venv、装依赖、选镜像）
│   ├── bootstrap_download.py # 自举阶段的依赖下载与安装
│   ├── pip_mirrors.py   # PyPI 镜像测速与选源
│   ├── auth.py          # 账号与权限
│   ├── invite.py        # 邀请码
│   ├── jsonstore.py     # 原子 JSON 读写
│   ├── lplugins.py      # 插件加载器
│   ├── plugin_context.py # 当前加载插件的线程局部上下文
│   ├── plugin_update.py # 插件上传 / 升降级 / 回滚
│   ├── plugin_deps.py   # 插件 pip 依赖自动安装
│   ├── qq_connection.py # OneBot WebSocket 客户端
│   ├── render.py        # 图片渲染（Playwright）
│   ├── browser_install.py # 浏览器内核下载与安装
│   ├── sse_hub.py       # SSE 推送中心
│   ├── event_bus.py     # 事件总线
│   ├── async_runtime.py # asyncio 运行时（与 gevent 共存）
│   ├── static/          # CSS / JS / 图标
│   ├── templates/       # Jinja 模板（仪表盘、设置页等）
│   │
│   └── mc/              # ★ MC 核心模块（原 mc_console，不是插件）
│       ├── service.py   # 模块入口（init / start_bridge / stop）
│       ├── ctx.py       # 模块内共享上下文
│       ├── db.py        # SQLite 数据层（mc_core.db）
│       ├── stats.py     # 统计库（mc_stats.db）
│       ├── protocol.py  # 桥协议
│       ├── bridge.py    # 双向桥服务端
│       ├── runtime.py   # 事件运行时装配
│       ├── binding.py   # 绑定流程
│       ├── commands.py  # 自定义命令引擎
│       ├── sync.py      # 群服互通
│       ├── templates.py # 图片模板引擎
│       ├── migrate.py   # EasyBot 数据导入
│       ├── routes/      # Flask 接口层
│       ├── web/         # 页面（Python 字符串，不是 Jinja）
│       └── templates/   # 内置图片模板包
│
├── plugins/             # 插件源码（进 git；data/ 与真实 config.json 不入库）
├── update/migrations/   # 版本迁移脚本
├── data/                # 运行时数据（不进 git）
│   ├── auth.yaml        # 账号表
│   └── mc/              # MC 数据库、模板包、地理库、字体
└── logs/                # 日志
```

### 两条链路

```
浏览器 ──HTTP/SSE──► Flask (gevent) ──┬── SQLite (data/)
                                      └── asyncio 运行时 ──WebSocket──► WindmoonBridge
                                                                    └──► Minecraft
QQ ──WebSocket──► OneBot 客户端 ◄────────────┘
```

Flask 跑在 gevent 上处理网页请求，MC 桥和 QQ 连接跑在独立的 asyncio 循环里，
两边通过事件总线通信 —— 桥挂了不影响网页，网页卡了也不影响 MC 通信。

---

## 插件开发

面板支持插件扩展。一个插件就是一个目录，带 `config.json`：

```json
{
  "main": {
    "name": "my_plugin",
    "main_file": "main",
    "init_def": "init",
    "main_def": "main",
    "description": "插件说明",
    "use": true,
    "version": "1.0.0",
    "author": "你的名字",
    "priority": 100
  }
}
```

插件通过 `CoreAPI` 注册网页、AJAX 页面、侧边栏、事件监听器。完整文档见
`docs/插件开发文档.md`，最小示例见 `docs/面板插件模板示例/hello_windmoon/`。

**插件源码随仓库提交**：`plugins/*/data/`、答题记录与真实 `config.json` 不入库，
仓库里提交的是脱敏模板 `config.example.json`；新环境把它复制成 `config.json`
再按需改。面板的「插件管理 → 上传」仍可用于分发 zip 与版本回滚。

---

## 数据与备份

以下路径相对面板目录 `windmoon_panel/`。

| 路径 | 内容 | 是否进 git |
|---|---|---|
| `data/auth.yaml` | 账号表 | ❌ 绝不动 |
| `data/mc/mc_core.db` | MC 核心库（玩家、群组、服务器、绑定、命令配置） | ❌ |
| `data/mc/mc_stats.db` | 统计库（服务器指标时间序列） | ❌ |
| `data/mc/templates/` | 图片模板包 | ❌ |
| `config/qqbot.yaml` | QQ 连接地址与 token | ❌ 本机私有 |
| `config/panel.yaml` | 面板设置 | ❌ 本机私有 |
| `config/layout.yaml` | 侧边栏布局 | ❌ 本机私有 |
| `config/config.yaml` | 面板版本 / 端口 / 日志级别 | ✅ 跟仓库走 |

备份就是打包 `data/` 和 `config/` 三个私有 yaml。`update.py` 更新时**永不碰**这些。

---

## 更新

`update.py` 面向用户只支持 **Gitee** 与 **GitHub** 两个公开 HTTPS 源（默认 `gitee`，
不接受自建地址或令牌；开发时仓库 `origin` 可以是自建 Gitea，但用户更新不走它）。
两源都是「HTTP 归档优先 + `git clone --depth 1` 兜底」、单源贯穿：

```bash
cd windmoon_panel
python update.py .                                  # 默认从 Gitee 拉取并同步
python update.py . --source github                  # 改从 GitHub 拉取并同步
python update.py . --source gitee --owner jiuyuecat --repo windmoon_panel --branch main
python update.py . --no-migrate                     # 只同步文件，不跑迁移
python update.py . --migrate-only                   # 不下载不覆盖，只跑当前版本下未记录的迁移
python update.py . --repair                         # 只修复旧版更新造成的错位布局（不联网）
```

`--source` 只接受 `gitee` / `github`；`--owner` 默认 `jiuyuecat`、`--repo` 默认
`windmoon_panel`、`--branch` 默认 `main`；`--no-migrate` / `--migrate-only` / `--repair`
三者互斥。更新会按 `update/migrations/<版本>.py` 自动执行版本迁移（幂等，失败可重跑），
每个迁移脚本执行前会对 `data/mc/mc_core.db` 与 `data/mc/mc_stats.db` 做含 WAL 的
SQLite Backup API 快照到 `data/mc/_backup-<版本>-<时间戳>/`；覆盖前把旧文件备份到
`_backup/<时间戳>/`。

---

## 安全部署提醒

面板默认监听 `0.0.0.0:56789`，**不要直接暴露到公网**：管理员权限等同于任意代码执行
（可在「插件管理 → 上传」安装任意 Python 插件），且首启引导口令会打印在控制台。
需要外网访问时，应放在反向代理 + HTTPS 之后，并注意：

- 反向代理至少带一个 `X-Forwarded-For` / `X-Real-IP` / `X-Forwarded-Host` 头：
  `/template/*` 的来源守卫靠它区分「经代理转进来的外部请求」与本机无头浏览器渲染；
  登录限速则按 `request.remote_addr`（用户名 + IP）计数、不采信客户端可伪造的
  `X-Forwarded-For`，所以代理不传头会让所有访客共用一个限速桶。
- 只有面板确实走 HTTPS 时，才在 `config/config.yaml` 打开 `auth.cookie_secure`；
  HTTP 下打开它会导致浏览器不回传 cookie、登录后立刻被弹回登录页。
- 桥端口 `24770` 同样只应在受控网络内可达，不要无认证地暴露公网。

---

## 许可与致谢

仓库根 `LICENSE` 为 MIT，它只覆盖本项目自身代码，**不覆盖**随仓库分发的第三方资源；
第三方组件与许可状态（含待核实条目）见 `THIRD-PARTY_NOTICES.md`。

- 桥协议沿用 **EasyBot** 的 `easybot-bridge`（README 写 Apache-2.0，上游 LICENSE 待核实）
- 地理查询用 [ip2region](https://github.com/lionsoul2014/ip2region)（Apache-2.0）
- 内置图片模板来自 EasyBot 社区模板

---

## 相关文档

`docs/` 是文档与更新日志的归档：

- `docs/面板开发文档.md` —— 面板架构、自举、事件总线、页面、权限、更新日志规范
- `docs/插件开发文档.md` —— 插件作者的自包含文档
- `docs/图片模板开发文档.md` —— 图片模板包格式与宿主接口
- `docs/1_面板更新日志/`、`docs/2_面板插件更新日志/`、`docs/3_mc插件更新日志/` —— 版本历史

`core/mc/` 的逐文件职责与数据位置已并入 `docs/面板开发文档.md` 第 2 节；
其余维护者文档也在 `docs/`：

- `docs/mc插件开发文档.md` —— WindmoonBridge 的工程、配置、类结构与完整桥接协议
- `docs/EasyBot迁移说明.md` —— 从 EasyBot 导入数据的步骤与数据范围
