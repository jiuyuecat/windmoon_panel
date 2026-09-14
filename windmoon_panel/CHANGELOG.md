# Windmoon Panel Next-Gen 更新日志

## v2.3.0 - 2026-09-15

### quiz_system 也迁到系统层 QQ 连接

v2.2.0 之后还剩两个插件自带连接：`qqbot`（它的 7 个功能还没拆出来）和
`quiz_system`。这一版把 **quiz_system** 迁过来。

起因是个很实际的现象：在仪表盘改 QQ 连接，日志里却每 2 秒刷一条
`WebSocket错误: [Errno 111] Connect call failed ('127.0.0.1', 3002)`。
因为仪表盘写的是系统层 `config/qqbot.yaml`，而 quiz_system 连的是自己
`config.json` 里的 `quiz.url` —— 同一个 NapCat 地址散在三处，改一个漏两个。

#### 框架：补两件事（quiz_system 要的，系统层原本没有）

- **`qq.private_message`** —— 私聊消息。字段 `uid raw text cmd sub_type message_id
  sender data conn`。**不按 scope 过滤**（私聊没有群号可筛），插件自己按 uid /
  来源群判断。
- **`qq.group_request`** —— 入群申请，字段 `gid uid sub_type comment flag data conn`。
  **按 scope 过滤**，和 `group_increase` 保持一致。
- **`core_api.qq.set_group_add_request(flag, approve, reason)`** —— 同意 / 拒绝入群。
  `type` 字段刻意用 `"add"` 而不是 OneBot 11 规范里的 `sub_type`，因为线上跑通的
  就是前者，迁移不该顺手改一个正在工作的协议细节。

> ⚠️ 由此产生一条约束：`config/qqbot.yaml` 的 `scope` **非空**时，要用入群审批的
> 目标群**必须列在里面**，否则 `qq.group_request` 不广播、也不报错，审批静默失效。

顺带把群消息和私聊消息共用的「取 raw/text + CQ 码兜底」抽成 `_message_text()`，
免得两边各写一遍慢慢跑偏。

#### quiz_system

不再自带 WebSocket，收发全走系统层。删掉 `ws_client.py`、`requirements.txt` 里的
`websockets`、`config.json` 里的 5 个连接键，以及末尾那个早就跑不起来
（相对导入必然 ImportError）的 `__main__` 自测块。

`main()` 变成和其它插件一样的空壳，两个监听器注册在 `init()` 里 ——
**必须**如此：`core_api.on()` 靠 `current_plugin()` 打归属标记，那个上下文只在
loader 的 `loading_plugin(...)` 里有效，注册在别处卸载时摘不掉，热重载后每条私聊
会被处理两遍。

顺带一个小的行为改善：`question_count` / `pass_score` / `group` 原本是连接时读一次
的局部量，现在改成用的时候现读配置，后台页改完不用重连。

#### 测试

新增 `dev/tests/wmp_quiz_migrate_test.py`（35 项）。它不走旁路 —— 把原始 OneBot
报文喂进 `QQConnection._dispatch()`，经事件总线到插件监听器，再把出站动作记下来。
覆盖两条新广播的字段完整性、scope 语义、载荷形状，以及答题全流程 / 入群放行 /
卸载后不再响应。

`get_recorder()` 和 `get_passed_qqs()` 在测试里都换成桩，避免 `finish()` 把假用户
写进真实的 `答题记录.xlsx`（已用 md5 验证跑测试前后字节不变）。

全量回归 **348 项**通过。`wmp_panel_e2e.py` 不再需要禁用 quiz_system（它不连了），
于是顺带多覆盖一个插件的加载。

## v2.2.0 - 2026-09-15

### qqbot 拆分成独立插件（切换完成）

v2.1.0 把地基铺好了（系统层 QQ 连接、事件总线、异步运行时、群聊控制、插件上下文），
这一版把 `plugins/qqbot` 里那 8 个功能**真正搬出去**并接通：

| 新插件 | 功能 | 备注 |
|-|-|-|
| `qq_random` | `.随机数` | |
| `qq_hitokoto` | `.一言` | 自带一言库（4.8 MB） |
| `qq_like` | `.赞我` | |
| `qq_ban_query` | `.封禁` | 持有 LibertyBans MySQL 集成 |
| `qq_ban_feedback` | `.误封反馈` | `dependencies: ["qq_ban_query"]`，靠 `core_api.get_global_config()` 拿服务 |
| `qq_welcome` | 入群欢迎 | 每群单独一条文案，有自己的页面 |
| `qq_wordcloud` | 词云 | 采集 + 每日生成 + `.词云`；jieba/渲染全部走 `core_api.run_blocking` |
| `qq_lottery` | 彩票 | 购票 + 开奖 + 发奖；奖励接口用 `set_global_config("lottery_rewards")` 暴露给 qqbot 的漂流瓶 VIP |

`plugins/qqbot` 因此瘦身：`main.py` 828 → **677** 行，`features/handlers.py`
838 → **547** 行，`web/web_api.py` 547 → **343** 行，目录 20 MB → **936 KB**。
它现在只剩违禁词检测与处罚、复读机、群管、群语录、漂流瓶、帮助图片、系统状态。

#### 对 v2.1.0 的一处修正

v2.1.0 写的是「`config/config.yaml` 新增 `qqbot` 配置段」。**已经改成独立文件
`config/qqbot.yaml`** —— 面板「仪表盘 → QQ 连接」卡片读写它。之所以不放在
`config.yaml` 里：那个文件每次保存都要被 YAML 重新序列化一遍，里面的注释会被
全部冲掉；QQ 段的注释又特别多（讲清楚系统层接口怎么用、`qq_sync` 为什么会死锁），
所以单独一个文件，固定注释头 + 只序列化值。

#### 按群开关：从 `group_features` 改成「群聊控制」

第十批给 qqbot 加的 `qqbot.group_features`（`{群号: {功能: 开/关}}`）随功能搬走
**已废弃**。取而代之的是系统层群聊控制组件：每个功能插件在自己的 `config.json`
里存一份白名单

```json
"group_control": { "groups": [619473451], "updated_at": "..." }
```

面板侧边栏会给每个功能自动生成一个「XXX群聊控制」页面。

**空列表 = 该功能在所有群都不生效**（白名单语义，理由见 `api/group_control.py`
的模块注释：显式白名单出错时是「少干活」，黑名单出错时是「多干活」）。

> ⚠️ 这是本次切换最容易踩的坑：新插件默认没有 `group_control` 段，直接上线的话
> 8 个功能会**全部不响应，且不报任何错**。本次已按 qqbot 原来的行为把白名单种好：
> 一言/随机数/赞我/封禁/误封反馈 = 原来 scope 的两个群；词云/彩票 = 只有
> 619473451（第十批单独关掉过 967257195）；入群欢迎两个群都预置原文案。

#### 别的

- `plugins/qqbot/config.json` 删掉了随功能搬走的死配置段，其中
  `qqbot.libertybans` 还带着一份 LibertyBans 的 MySQL 口令，现在只存在于
  `plugins/qq_ban_query/config.json`。
- 用 `group_control.fetch_groups()` 统一了「拉群列表 + 缓存群名 + 合并
  live/configured/cached 三路来源」的逻辑，群聊控制页和入群欢迎页共用。
- 测试：**313 项全过**（框架 120 / 功能插件 26 / 封禁 37 / 欢迎+VIP 39 /
  词云 29 / 彩票 38 / QQ设置 18 / 面板端到端 6），另有 21 格白名单语义断言。

## v2.1.0 - 2026-09-14

### 系统层：QQ 连接与插件运行时

把 QQ 连接从插件里提到面板系统层，并补上插件运行时缺的三块地基。插件不再需要
为了收发 QQ 消息各自起线程、各自建事件循环、各自连一遍 NapCat
（`plugins/qqbot` 和 `plugins/quiz_system` 此前就是各自连了一遍同一个后端）。

#### 新增

- **`core/async_runtime.py`** — 系统级异步运行时。面板共用**一个**事件循环，跑在
  独立 daemon 线程上。提供 `run_task` / `run_blocking` / `schedule_daily` /
  `schedule_every` / `call`。只依赖标准库，模块级导入安全。
- **`core/event_bus.py`** — 事件总线。支持 **async 监听器**、优先级、`ev.stop()`
  拦截、按插件归属自动注销。
- **`core/qq_connection.py`** — OneBot 11 连接。连接 / 重连 / 心跳 / 请求-响应配对，
  群消息与入群通知规范化成事件广播。**`websockets` 延迟到 `start()` 内导入**，
  库缺失或版本不兼容只让 QQ 连不上，不会让面板起不来。
- **`core/plugin_context.py`** — 记录「当前正在加载哪个插件」，给事件监听器打归属标记。
- **`api/qq_api.py`** — `core_api.qq`（异步，事件回调用）与 `core_api.qq_sync`
  （同步，Flask 请求线程用），方法名一致以防用混。
- **`config/config.yaml`** 新增 `qqbot` 配置段（默认 `enabled: false`）。
- **`api/group_control.py` — 群聊控制组件。** 每个功能插件一行
  `core_api.register_group_control("lottery", "彩票", "…", "fa-ticket")` 就得到
  一个「拉取群列表 → 勾选 → 保存」的页面（自动建好 AJAX 页面、侧边栏、两个接口）。
  白名单写在**插件自己的** config.json 的 `group_control` 段，所以面板核心不需要
  知道有哪些功能名字。**语义是白名单：空列表 = 全都不生效。** 群名缓存到面板级
  `data/qq_group_cache.json`，QQ 离线时页面照样显示「619473451（风月小镇）」，
  并允许手动输入群号。
- `CoreAPI` 新增 `attach_main_api()` / `attach_admin_guard()`：系统组件靠它们注册
  页面、给接口挂管理员校验。
- `core/plugin_context.py` 的上下文新增插件**目录**，系统组件靠它定位该插件的
  config.json。

#### 删除

- **`register_event_listener` / `trigger_event` 及其 `AppState.event_listeners`。**
  这一对是「有定义、有文档、有示例，但全代码库零调用」的空壳 —— 从来没有任何地方
  触发过任何事件，也没有任何插件注册过监听器。教程里唯一承诺过的 `panel_ready`
  同样从未被触发。更关键的是它**不支持 async 监听器**（同步 `for` 循环调用
  `async def` 只会拿到一个没被 await 的协程对象，函数体不执行、不报错、只留一条
  RuntimeWarning），留着只会让照老教程写插件的人踩坑。`on()` / `emit()` 是其完整超集。
  教程 6.2 节与附录示例已同步改写。
- **`plugins/plugin_manager`。** 它的功能（列插件 / 加载 / 卸载 / 启停 / 重载）
  仪表盘已经全有；它独有的「级联重载」与「自我保护」已按下述方式处理。
  另外它本身就**从来没工作过**：它用 5 种方式找 `PluginController` 全部失败
  （包括读 `get_global_config('plugin_controller')` —— 而全代码库没有任何地方
  `set_global_config` 过这个 key），每次启动都在打「未获取到插件控制器」。

#### 修复

- **`load_plugin` 无条件返回 `True`。** 插件 `init()` 抛异常时，它照样返回成功，
  界面上显示「加载成功」—— 可实际上页面没注册、监听器没挂上。`plugin_manager`
  那个「从来没工作过但一直显示正常」的坑就是这么埋下的。现在返回值如实反映
  init/main 是否真的跑成功（插件仍留在列表里，可以查看状态、重试）。
- **热重载直接崩溃。** `register_webpage` 拿 URL 路径当 endpoint 名，插件重载时会
  再次注册同一 endpoint，Flask 抛 `AssertionError: View function mapping is
  overwriting an existing endpoint function`。qqbot 注册了 24 条路由，所以它的
  「重载」一直是坏的。现在重注册改为**替换视图函数**而不是新增路由 —— 因为
  Werkzeug 3.x 没有可靠的删规则接口（`Map._rules` 是每次现算的 property，
  `url_map._rules.remove(...)` 是空操作；本仓库 `CoreAPI.modify_routing` 里就有
  一处这样的无效代码）。
- **卸载/重载后侧边栏越堆越多。** 插件卸载时不清理它注册的侧边栏项和 AJAX 页面，
  重载 3 次就有 3 个一模一样的菜单项，卸载后还留着指向死页面的链接。现在
  `register_sidebar` / `register_AJAX_webpage` / `register_webpage` 都记录归属插件，
  `unload_plugin` 时按归属清理；路由不删（删不掉）而是换成返回 503 的占位视图。
- **级联重载是死代码。** `reload_plugin` 第一步是 `unload_plugin(name)`，而卸载在
  「有插件依赖它」时会拒绝 —— 于是 `if cascade and dependents` 那段**永远执行不到**，
  `cascade=True` 实际是个空操作。现在改为先把依赖链按「最下游优先」整体卸掉、
  再按「最上游优先」装回来，并支持**间接依赖**（C→B→A 重载 A 时 C 也会重来）。
  `cascade=False` 且确有依赖方时明确拒绝，而不是悄悄留下拿着旧模块的依赖方。
- **热重载后事件监听器残留。** 卸载只调用 `module.unload()`，插件注册的监听器仍挂在
  事件总线上，同一件事会被处理两遍（彩票消息计数翻倍这类不会报错、只会悄悄写坏数据）。
  现在框架记录监听器归属，`unload_plugin` 时按插件名自动摘除。
- **`panel_ready` 事件从未被触发。** API 教程 6.2 节演示过它，但代码里没有任何地方
  触发过，照教程写的插件注册了也收不到。现在面板开始服务后广播。
- **`qq.connected` 早于接收循环启动。** 插件若在连接事件里调 `send_*_and_wait` 这类
  要响应的接口，会因为接收循环还没开始读而超时。现在先启动接收循环再广播。

#### 变更

- **仪表盘新增「级联重载」**，与「重载」并列。插件卡片上会标出「被 X、Y 依赖」，
  确认框里也会写明会连带重载哪些插件。`/api/admin/plugins/<name>/reload` 接受
  `{"cascade": bool}`，默认 `true`。
- `/api/admin/plugins` 的每个插件项新增 `dependents` 字段（谁依赖它）。
- `wsgi_run()` 新增 `after_listen` 回调，在**端口绑定之后、进入阻塞服务循环之前**执行。
  「面板先起来，QQ 后连」的启动顺序落在 `MainApplication._on_panel_listening()`。
- `PluginController` 新增 `_call_hook()`（统一带插件上下文调用 init/main 钩子）、
  `_unload_plugin(force=)`、`_collect_dependents()`。

#### 兼容性

- 现有插件（`qqbot` / `quiz_system`）**未做任何修改**，仍使用各自的连接。
  系统层连接默认关闭（`qqbot.enabled: false`），不改变现有行为。
- 现有插件均未使用被删除的那对事件接口（已全库确认零调用）。
- `register_webpage` 的 `methods` 参数只在首次注册时生效，重载时改了不会更新。

---

## v2.0.0 - 2026-05-03

### 重构与架构升级

#### API 层分离
- 将 `CoreAPI` 与 `MainAppAPI` 从 `main.py` 分离到独立的 `api/` 模块
- 新增 `api/state.py` 统一应用状态管理，替代原有全局变量
- 新增 `api/core.py` — 核心 API（全局配置、事件系统、系统资源、路由修改等）
- 新增 `api/standard.py` — 标准 API（页面注册、侧边栏管理、日志等）

#### 插件加载系统优化
- 全新 `PluginConfig` 数据类，支持更多字段
- 支持插件**依赖解析**（拓扑排序 + 循环依赖检测）
- 支持**热重载**（`reload_plugin`，含级联重载）
- 支持**单插件加载/卸载**（`load_plugin` / `unload_plugin`）
- 支持**懒加载**（`lazy`，延迟执行 init 和 main）
- 更完善的错误追踪和日志

#### 配置文件系统
- 新增 `config/` 目录，使用 YAML 格式
- `config.yaml` — 面板通用配置（调试模式、公钥、账户设置）
- `server.yaml` — 服务器配置（监听地址和端口）
- `logging.yaml` — 日志配置（级别、彩色日志、文件日志）
- 配置文件不存在时自动生成默认内容

#### 项目目录整理
- 删除无用文件：`get-pip.py`、`advice.txt`、根目录 `private_key.pem`
- 清理 `__pycache__`
- 工具脚本统一归入 `tools/` 目录

---

### 新增功能

#### 内置登录与账户管理系统
- **登录页面**（`templates/login.html`）— 现代风格，AJAX 提交
- **注册页面**（`templates/register.html`）— 支持邀请码
- 会话管理基于 Flask `session`
- `@require_auth` 装饰器保护所有非公开路由
- `@require_admin` 装饰器限制管理员权限
- 默认管理员账号：`admin / admin`（首次启动自动创建）

#### 用户管理页面
- **用户列表** — 查看所有用户、角色、注册时间
- **角色管理** — 管理员/普通用户切换
- **删除用户** — 支持删除（不能删除自己）

#### 邀请码系统
- 注册**必须提供有效邀请码**
- 邀请码支持：一次性 / 多次使用 / 无限次
- 邀请码支持：设置过期时间、添加备注
- 管理员可在用户管理页面直接生成邀请码
- 邀请码支持启用/禁用

#### 管理员 API
- `GET /api/admin/users` — 用户列表
- `DELETE /api/admin/users/<name>` — 删除用户
- `PUT /api/admin/users/<name>/role` — 修改角色
- `GET /api/admin/invites` — 邀请码列表
- `POST /api/admin/invites` — 创建邀请码
- `DELETE /api/admin/invites/<code>` — 删除邀请码
- `POST /api/admin/invites/<code>/toggle` — 启用/禁用

#### 其他改进
- 导航栏右上角显示当前登录用户名 + **退出登录按钮**
- 错误处理器（401/403/404）统一处理 API 和页面请求

---

### 删除的 API

以下 API 已被移除，请使用新的内置系统替代：

| 已删除 API | 替代方案 |
|:---|:---|
| `api.register_high_priority_main_page(url)` | 内置登录系统，`/` 自动重定向 |
| `api.register_preload(preload_def, use_return)` | `@require_auth` 装饰器统一处理 |

---

### 项目结构变化

```
windmoon3/
├── main.py                 # 主程序（配置化 + 登录系统）
├── lplugins.py            # 插件控制器（下一代）
├── client_auth.py         # 机器许可证认证
├── api/                   # API 层（新增）
│   ├── __init__.py
│   ├── state.py
│   ├── core.py
│   └── standard.py
├── core/                  # 核心模块（新增）
│   ├── __init__.py
│   ├── auth.py            # 用户账户管理
│   └── invite.py          # 邀请码管理
├── config/                # 配置文件（新增）
│   ├── config.yaml
│   ├── server.yaml
│   ├── logging.yaml
│   └── loader.py
├── templates/
│   ├── base.html          # 新增退出按钮
│   ├── login.html         # 新增登录页
│   ├── register.html      # 新增注册页
│   ├── admin_users.html   # 新增用户管理页
│   └── ...
├── tools/                 # 工具脚本
├── data/                  # 数据存储（新增）
│   ├── auth.yaml          # 用户数据
│   └── invites.yaml       # 邀请码数据
├── logs/                  # 日志文件
└── CHANGELOG.md           # 本文件
```
