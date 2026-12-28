# MC 插件开发文档（WindmoonBridge）

> 面向要改 **WindmoonBridge**（Minecraft 服务器上的 Java 插件）的人。
> 协议两端实现：`WindmoonBridge/src/main/java/org/windmoon/BridgeProtocol.java`（Java 侧）
> 与 `windmoon_panel/core/mc/protocol.py`（面板侧）。**改任何一边都要同步另一边** ——
> 字段名对不上不会报错，只会表现为「面板收不到事件」。
>
> 本文件合并了原 `windmoon_panel/core/mc/桥接协议.md`，并补充工程、配置与类结构。

## 目录

1. [工程与构建](#一工程与构建)
2. [配置项](#二配置项)
3. [类结构与职责](#三类结构与职责)
4. [桥接协议](#四桥接协议)
5. [开发约定](#五开发约定)
6. [改协议检查清单](#六改协议检查清单)
7. [已知行为差异](#七已知行为差异)

---

## 一、工程与构建

```
WindmoonBridge/
├── build.gradle
├── settings.gradle
├── gradle.properties          # 版本号唯一来源：version=3.0.3
├── gradlew / gradlew.bat
├── gradle/wrapper/            # Gradle 9.7.1
└── src/main/
    ├── java/org/windmoon/     # 15 个类
    └── resources/
        ├── plugin.yml         # version: '${version}'，构建期替换
        └── config.yml         # 默认配置
```

- 目标 Java 21；`compileOnly io.papermc.paper:paper-api:1.21.11-R0.1-SNAPSHOT`。
- 产物只依赖 Paper API 与 JDK，不需要 shadow/shade。PlaceholderAPI 以 `compileOnly me.clip:placeholderapi:2.11.6` 引入，仅供编译期引用类，**不打包进 jar**，运行时由服务器上的 PlaceholderAPI 插件提供（没装也能正常加载）。
- `plugin.yml` 的 `version: '${version}'` 由 `processResources` 用 `gradle.properties` 的
  `version` 替换；产物名 `WindmoonBridge-<版本>.jar`。
- 构建：

```bash
cd WindmoonBridge
./gradlew clean build -x test --offline
# 产物：build/libs/WindmoonBridge-<版本>.jar
unzip -p build/libs/WindmoonBridge-3.0.3.jar plugin.yml | grep version
```

- `plugin.yml` 关键项：`main: org.windmoon.WindmoonBridge`、`api-version: '1.21'`、
  `folia-supported: true`、`load: POSTWORLD`、`/wm` 命令、权限 `windmoonticket.use` /
  `windmoonticket.admin`。**权限名是对外的，线上已经配好，别改。**

## 二、配置项

`config.yml` 的全部键（括号内为默认值；默认值以 jar 内文件为准）：

| 键 | 默认 | 说明 |
|---|---|---|
| `bridge.enabled` | `true` | 双向桥开关。关掉后完全不连面板 |
| `bridge.url` | `ws://127.0.0.1:24770/mc/bridge` | 面板 MC 桥完整地址 |
| `bridge.key` | `""` | 面板「MC 服务器」页生成的密钥 |
| `bridge.timeout_seconds` | `5` | 单次请求超时（秒，绑定拦截取 `max(3, 该值)`） |
| `report.enabled` | `true` | 定时状态上报开关 |
| `report.interval_seconds` | `30` | 上报间隔（最小 10） |
| `report.plugin_list` | `true` | 插件清单上报开关 |
| `report.plugin_list_seconds` | `1800` | 清单上报间隔（最小 60） |
| `bind.fail_closed` | `false` | 面板连不上/超时时是否拦下玩家 |
| `feedback.enabled` | `true` | 是否允许 `/wm feedback` |

配置升级由 `ConfigUpdater.apply(plugin)` 在 `onEnable` 的 `saveDefaultConfig()` 之后执行：
**只增不改**（补内置 `config.yml` 有、现有文件缺的叶子键），写盘前备份 `config.yml.bak`。

## 三、类结构与职责

| 类 | 职责 |
|---|---|
| `WindmoonBridge` | 插件主类：`onEnable` / `onDisable`，装配 client、listener、命令与上报任务；进服拦截、绑定成功/解绑/进服后的业务入口；`restartBridge` / `/wm reload` 的重连入口 |
| `BridgeClient` | WebSocket 客户端：连接、握手（Hello → Identify → IdentifySuccess）、心跳、退避重连、请求/回调表、发送帧 |
| `BridgeListener` | 事件监听：`AsyncPlayerPreLoginEvent`（HIGHEST）进服拦截、聊天/死亡/进退同步（MONITOR）。`/wm` 命令与 tab 补全在 `WindmoonBridge.onEnable()` 里注册 |
| `BridgeActions` | 下行 `exec_op` 的处理：`RUN_COMMAND`、`GET_SERVER_INFO`、`PLAYER_LIST`、`PLACEHOLDER_API_QUERY`、`SEND_TO_CHAT`、`SEND_TO_PLAYER`、`KICK_PLAYER`、绑定相关通知；Bukkit 查询/派发均投到全局区域线程 |
| `StatusPayload` | 状态帧构造：在线人数、TPS、MSPT、CPU、内存、磁盘、启动时长、ping、硬件档案、CPU 温度（Linux sysfs / Windows PowerShell 两路回退） |
| `BridgeProtocol` | opcode（`OP_HELLO` 等 0~5）与代码实际使用的 `exec_op` 常量、`DATA_RECORD` type 常量、面板错误码 `BAD_TOKEN` |
| `BridgeEndpoint` | `bridge.url` 解析：补 `ws://`、http/https 映射、缺路径补 `/mc/bridge`、端口与 authority 归一 |
| `Json` | 自写 JSON 编解码（`encode` / `decodeObject`），不依赖 Gson 等外部库；int 范围返回 `Integer`，超出返回 `Long` |
| `LegacyText` | 唯一的颜色解析入口：`&0-&f` / `&k-&r` → `§`，再反序列化为组件 |
| `ConfigUpdater` | 配置增量升级：只补缺失键、不覆盖已有值、写盘前备份 |
| `FeedbackCommand` | `/wm feedback`、`/wm bind`、`/wm test`、`/wm reload` 的命令实现 |
| `FeedbackTabCompleter` | `/wm feedback` 的 tab 补全（服务器名候选来自面板下发） |
| `PlayerActivity` | 玩家活跃采样：AFK 判定与进退服时的活跃统计 |
| `Schedulers` | Paper / Folia 调度器封装：异步、全局区域、玩家实体调度统一入口 |
| `EzStatisticExpansion` | 独立注册的 PAPI 扩展：照抄 EasyBot 算法解析 `%ez-statistic_*`（含离线玩家）；同名扩展已存在时跳过注册 |

## 四、桥接协议

### 4.1 这条链路长什么样

```
  Minecraft 服务器                          Windmoon Panel
 ┌──────────────────┐                    ┌──────────────────────┐
 │ WindmoonBridge   │  WebSocket (JSON)  │ mc_console 的桥服务端 │
 │  ws 客户端        │ ─────────────────► │  ws://0.0.0.0:24770  │
 │                  │ ◄───────────────── │  /mc/bridge           │
 └──────────────────┘                    └──────────────────────┘
       主动推事件、回命令                        主动下发命令、查变量
```

- 日志里的「MC 桥接已监听 ws://0.0.0.0:24770/mc/bridge」，就是它。
- 面板侧跑在系统 `AsyncRuntime` 的 asyncio 循环上（`core/mc/bridge.py`），**不碰 gevent/WSGI
  主服务** —— 桥起不来主面板照常跑。
- **只有这一条链路，面板不再接受任何 HTTP 上报**：状态上报、工单提交、玩家事件全在 WS 上。
  2.1.0 里给旧插件兜底的两条 HTTP 路由（`POST /api/mc/report`、`POST /api/mc/ticket`）
  在 2.2.0 已**删除**，连带它们的密钥鉴权辅助函数也一并删掉。
- 因此 MC 服务器上的 WindmoonBridge **必须是 2.1.0 或更高**：低于 2.1 的版本只会走 HTTP
  上报，而面板已经不收 —— 表现是**根本连不上**，状态、在线人数、工单全都不会有。

### 4.2 为什么照抄 EasyBot 的 `easybot-bridge`

协议沿用 EasyBot 的桥协议（Apache-2.0），没有自研。理由：

1. MC 侧将来想换别的实现（别的语言、别的插件）时，照抄 EasyBot 的 SDK 就能接上；
2. 我们的 Java 端少写一套序列化/握手/心跳；
3. 出问题时可以**直接拿 EasyBot 的 Java 源码比对**。

所以字段名一律照抄（`exec_op` / `player_name` / `callback_id` …），**不做「美化」**。

### 4.3 帧类型（顶层 `op` 整数）

| op | 名字 | 方向 | 说明 |
|---|---|---|---|
| 0 | `Hello` | 面板 → 插件 | 连接建立后**服务端先发**。带 `version` / `system` / `session_id` / `interval`（建议心跳间隔，秒） |
| 1 | `Identify` | 插件 → 面板 | 带服务器密钥 `token`，还有 `plugin_version` / `capabilities`（`server_description` 已不再发：名字以面板里添加的那台为准；面板仍接受这个字段，老插件发来不报错） |
| 2 | `HeartBeat` | 双向 | 保活，无字段 |
| 3 | `IdentifySuccess` | 面板 → 插件 | 密钥校验通过，带 `server_name` 与 `servers`（`[{id, name}, …]`，供 `/wm feedback` 的 tab 补全） |
| 4 | `Packet` | 双向 | **真正干活的一帧**，用 `exec_op` 字符串区分子类型 |
| 5 | `CallBack` | 双向 | 对某个带 `callback_id` 的 `Packet` 的回应 |

**请求/回应的规矩**：`Packet` 带了 `callback_id` 就是请求，对方**必须**回一帧 `CallBack`
（同一个 `callback_id`）；不带 `callback_id` 就是单向通知，不用回。心跳、事件上报都是单向的。

握手流程：

```
面板                               插件
 │   Hello (op 0)                   │
 │ ────────────────────────────────►│
 │                                  │
 │   Identify (op 1, token=密钥)     │
 │ ◄────────────────────────────────│
 │                                  │
 │   IdentifySuccess (op 3)         │     密钥不对 → 面板回一帧
 │ ────────────────────────────────►│     CallBack(error=BAD_TOKEN)
 │                                  │     然后关连接（4001）
```

密钥不对时面板**明确回一个错误码**再断，而不是直接断线 —— 插件据此区分「面板明确拒绝了」
（不该重试，去检查密钥）和「网络断了」（该重连）：

| 错误码 | 含义 |
|---|---|
| `BAD_TOKEN` | 密钥无效、已停用或未登记；插件收到后调用 `markRejected()` 停止重连 |
| `UNKNOWN_OP` | 面板不认识这个 `exec_op` |

### 4.4 面板 → 插件（下行 `exec_op`）

下表按当前 WindmoonBridge 源码列出；实时指标查询要求部署包含该字段的新插件，不回退旧回帧。
插件没接的动作发过去会收到 `UNSUPPORTED`。

| `exec_op` | 字段 | 回什么 | 实现了 |
|---|---|---|---|
| `RUN_COMMAND` | `command`、`player_name`（PAPI 变量上下文，不是执行身份）、`enable_papi`、`as_player`（要把命令真的以该玩家身份跑时才传） | `{success, result}` —— `result` 是命令回显。命令一律以控制台身份执行（`createCommandSender` 捕获输出，EasyBot 同款）；`as_player=true` 时回显进玩家聊天栏，拿不到，只回一句说明 | ✅ |
| `GET_SERVER_INFO` | — | `{success, name, version, bukkit_version, online, max, tps, memory_used, max_memory, papi, plugin_version}`；`online/max` 为当前人数/人数上限，`tps` 为最近 1 分钟 TPS（不支持或读数无效时明确为 `null`），`memory_used/max_memory` 为当前已用堆/堆上限（MB，按 1024² 字节换算）。每次请求实时读取轻量指标，不采温度、磁盘或档案 | ✅ |
| `PLAYER_LIST` | — | **`{success, list:[{player_name, player_uuid}]}`** | ✅ |
| `PLACEHOLDER_API_QUERY` | `query_text`、`player_name` | `{success, text}` | ✅ |
| `SEND_TO_CHAT` | `text` | 广播到服务器聊天栏（不是玩家发言） | ✅ |
| `SEND_TO_PLAYER` | `player_name`、`text` | 只发给某个玩家 | ✅ |
| `BIND_SUCCESS_NOTIFY` | `player_name`、`account_id`、`account_name` | 单向。插件广播并放开进服拦截 | ✅ |
| `UN_BIND_NOTIFY` | `player_name`、`kick_message`（非空则踢下线） | 单向 | ✅ |
| `CROSS_BIND_NOTIFY` | `player_name`、`code`、`target_platform`、`origin_platform` | 单向。提示玩家输验证码 | ✅ |
| `KICK_PLAYER` | `player_name`、`reason` | `{success}` | ✅ |
| `SYNC_SETTINGS_UPDATED` | — | 配置变了，让插件重读 | ⬜ 没接，收到回 `UNSUPPORTED` |
| `GET_PLAYER_SKIN` | `player_name` | `{success, ...}` | ⬜ 没接，收到回 `UNSUPPORTED` |

> `GET /api/mc/admin/live` 是浏览器到面板的实时只读入口：MC 服务器页可见且开启自动刷新时每秒调用，面板并发经 WS 查询各在线服。多个页面共享同一会话的在途请求与 1 秒缓存；实时读数不写库、不改变状态上报时间，查询失败显示未知而不使用旧快照。默认 30 秒的 `SERVER_STATE_CHANGED` 仍负责持久化与历史统计。

> ⚠️ `PLAYER_LIST` 的回帧是 **`list` 在顶层**、不是嵌在 `data` 里 —— 因为 Java 侧的
> `reply()` 会把 data 平铺进回帧（`out.putAll(data)`）。面板侧 `player_list()`
> 读的就是顶层 `list`。改 Java 那边时别顺手包一层。

### 4.5 插件 → 面板（上行 `exec_op`）

| `exec_op` | 字段 | 面板回什么 | 插件在发 |
|---|---|---|---|
| `PLAYER_JOIN` | `player:{player_name, player_uuid, ip}`（也认顶层的同名字段） | **`{kick, kick_message}`** —— 要不要拦下这个人 | ✅ **登录阶段**（`AsyncPlayerPreLoginEvent`，拦人只能在这儿拦）；面板没答上时进服再补问一次 |
| `SERVER_STATE_CHANGED` | 固定：`players`（逗号串）、`online`、`max`、`motd`、`core`、`version`、`token`、`profile`；可选（取不到不写）：`tps`、`mspt_avg`、`mspt_95`、`mspt_jitter`、`cpu`、`cpu_temp`、`ram_used`、`ram_max`、`disk_free`、`uptime`、`ping_min`、`ping_avg`、`ping_max`；`profile` 内含 `os_name`、`jvm`、`java_version`、`user_name`、`plugin_version`、`max_memory`、`memory_used`、`memory_free`、`memory_total`、`cpu_name`（读不到不写）、`cpu_count`、`cpu_use` | 单向 | ✅ 定时 + 握手就绪后立即补发一次 |
| `SUBMIT_TICKET` | `player`、`server`、`issue`、`reporter`、`time` | **`{success, message}`** —— `message` 是给玩家看的一句话（带 `callback_id`） | ✅ 玩家 `/wm feedback` 时 |
| `DATA_RECORD` | `name`、`type`（整数）、`data` | 单向 | ✅ 进退/死亡 |
| `SYNC_MESSAGE` | `player:{player_name, player_uuid}`、`message` | 单向 | ✅ 聊天时 |
| `SYNC_DEATH_MESSAGE` | 同上 + 死亡信息 | 单向 | ✅ 死亡时 |
| `SYNC_ENTER_EXIT_MESSAGE` | 同上 + 进退标记 | 单向 | ✅ 进退时 |
| `CONFIRM_BIND` | `player_name`、`player_uuid`、`code` | 玩家在游戏里输的验证码（`/wm bind 1234`） | ✅ 玩家输码时 |
| `REPORT_PLAYER` | `player_name` | `{success}` | ⬜ 面板接了、插件没发 |
| `QUERY_BIND_STATUS` | `player_name` / `player_uuid` | `{...}` 绑定状态 | ⬜ 同上 |
| `START_BIND` | `player_name` / `player_uuid` | 发起绑定（面板回验证码，插件提示玩家输码） | ⬜ 同上 |
| `GET_BIND_INFO` | `player_name` / `player_uuid` | 绑定详情 | ⬜ 同上 |
| `IS_AUTHENTICATED` | `player_name` / `player_uuid` | `{authenticated}` | ✅ 仅 `/wm test` 做往返测试时（`FeedbackCommand`） |
| `PLUGIN_LIST` | `plugins`（`[{name, version, enabled}]`）、`online`、`token` | 单向（面板整份替换该服的插件快照） | ✅ 握手就绪后立即补发，之后按 `report.plugin_list_seconds` 定时 |

> `REPORT_PLAYER` / `QUERY_BIND_STATUS` / `START_BIND` / `GET_BIND_INFO`
> 这四条是**为「玩家在游戏里主动查绑定 / 发起绑定」留的口子**：面板侧的处理器都写好了
> （`core/mc/bridge.py` 的 `_on_packet` 里那张 handlers 表），Java 侧还没发。
> 现在的绑定流程走的是另一条路（进服拦截 + 群里输码 + `/wm bind`），不影响使用。

`DATA_RECORD` 的 `type` 取值沿用 EasyBot（直接进 `player_record.type`）：

| 值 | 含义 |
|---|---|
| 0 | 进服 |
| 1 | 其它 |
| 2 | 聊天 |
| 4 | 死亡 |
| 5 | 成就 |

### 4.6 心跳与掉线

- `Hello` 里的 `interval` 是「**多久没动静算掉线**」（桥设置里的 `heartbeat_timeout`，
  默认 180 秒），**不是**「多久发一次」。EasyBot 的客户端拿它减 10 秒作为自己的发送
  周期 —— 我们照这个语义给。
- 面板侧维持会话表；超时或断开都会通知业务层（页面上的徽标变灰、群服互通的「退服」提示）。
- **服务器在线的判定只有这一个来源** —— 桥的会话在不在。插件断线、心跳超时、被新连接顶掉时，
  `core/mc/bridge.py` 的 `_mark_offline` 把该服务器置为离线并广播 `mc.disconnected`；离线 QQ 群
  通知就挂在这个事件上（`core/mc/runtime.py` 的 `on_disconnected`），上线通知挂在 `mc.server_online`
  上。2.2.0 起不再有「超过 N 秒没上报就标离线」的定时兜底（那条定时任务已删除）。
- 插件侧按 3×2ⁿ 秒退避重连（封顶 60 秒），并做接收侧掉线检测：心跳周期同时发 op=2 与 WebSocket
  协议层 ping（面板对 op=2 不回帧，但 websockets 收到 ping 必回 pong）；连续 2 倍心跳间隔没有收到任何帧
  （含 pong）就判定假死、主动断开重连。面板侧同一台服务器重复连（比如它自己重连、或两台机器填了同一个密钥）
  会**顶掉旧连接**，免得旧连接一直占着导致「明明在线却发不出命令」。

### 4.7 鉴权

- 密钥就是面板「MC 服务器」页生成的那把（存在面板的库里，页面/接口都按服务器 id 取），每台服务器一把。
- 泄露只影响一台，随时可以在页面上重新生成（旧密钥立刻失效）。
- **这条链路上没有面板登录态** —— 它是机器对机器的连接，鉴权只有密钥。

### 4.8 一个地址，就是桥地址

插件侧现在只有**一个**地址要填，而且是完整的 ws 地址：

```yaml
bridge:
  url: "ws://<面板IP>:24770/mc/bridge"   # 双向桥地址，端口是桥端口
  key: "<面板复制的密钥>"
```

- `bridge.url` 填的就是**双向桥**地址（`ws://` 开头、路径 `/mc/bridge`），主机名按需改 ——
  MC 服不在面板这台机器上时换成面板的局域网 / 公网 IP。面板「MC 服务器」页添加服务器后
  弹出的配置片段直接给这段，照抄即可。
- 端口是**桥端口**（桥设置的 `ws_port`，默认 **24770**），**不是**你访问面板网页的
  那个端口（`config/config.yaml` 的 `server.port`，默认 56789）。
- 网页那个端口是 Flask，**不认 WebSocket** —— 把桥地址写成网页端口，表现是握手根本连不上。
  连接失败的日志严格限速：一轮连续失败的第 1 次记 WARN（含 `err` 消息和「注意 bridge.url 要填桥的完整 ws:// 地址，
  填成面板网页端口会一直连不上」的提示），之后只有错误消息与上一次不同时才再记 WARN，每连续失败 20 次记一条 INFO 汇总；
  连接鉴权成功后计数清零。所以停机期间日志不会一直刷，但原因不会完全看不出来。
- 面板侧改端口：「MC 服务器」页 →「桥接参数」卡 →「监听端口」，点「保存并重启桥」即可
  （桥会自己按新地址重启）；插件侧改完 `/wm reload` 即可（地址是每次现读的）。
- 这些值存在 `data/mc/mc_core.db`（在 update.py 的保护清单 `data/mc/*` 里，更新脚本不碰），改一次就一直在。

> 早先插件侧是「网页地址 + 桥端口」两项拼出桥地址，那个设计已经合并掉了 ——
> 现在只有 `bridge.url` 一项，填错端口的表现从「状态有、命令没有」变成了「什么都连不上」。

## 五、开发约定

- **调度器 / Folia**：统一走 `Schedulers`，内部使用 Paper 的 `AsyncScheduler` /
  `GlobalRegionScheduler` / `Entity#getScheduler()`，这套 API 兼容 Folia；不要再写
  Bukkit 的旧调度器。Folia 上没有全局 TPS/MSPT，取不到时返回 `-1` 且不写进状态帧。
- **PAPI**：查询变量仍只反射 `PlaceholderAPI.setPlaceholders(OfflinePlayer, String)`；在线玩家直接传
  `Player`，离线用 `Bukkit.getOfflinePlayerIfCached(name)`，缓存未命中可能为 null，调用处要兜底。
  另外 `EzStatisticExpansion` 独立注册 `ez-statistic` 统计占位符（照抄 EasyBot 算法，支持离线玩家），
  让不装 EasyBot 的服务器也能解析 `%ez-statistic_PLAY_ONE_MINUTE%`；**若服务器已装 EasyBot 或任何插件
  注册了同名扩展，`onEnable` 会跳过注册、不重复注册、不覆盖**。
- **颜色**：所有发给玩家的文本必须走 `LegacyText`，不要在别处手写颜色替换。
- **远程命令身份**：默认用 `Bukkit.createCommandSender(...)` 合成控制台级 sender（`isOp=true`，
  不是 Player）来捕获输出；**不要用 `getConsoleSender()`**，那样输出只进日志。
  `as_player=true` 且玩家在线时临时 op 后以玩家身份执行，回显只进玩家聊天栏。
- **绑定拦截**：在 `AsyncPlayerPreLoginEvent` 里阻塞等面板回帧；等不到时按
  `bind.fail_closed` 处理。进服阶段只能拦一次，别指望 `PlayerJoinEvent` 还能踢。
- **进退服帧的 world**：`player` 子字典里的 `world` 必须在同步段取好再交给异步发送，
  不能在异步任务里调 `getWorld()`。
- **状态帧字段**：值为 `-1` 或读取失败时**不写入帧**（不是发 -1），面板据此区分「没这个指标」。
- **配置升级**：`ConfigUpdater.apply(plugin)` 在 `saveDefaultConfig()` 之后跑，只增不改，
  写盘前备份 `config.yml.bak`。
- **线程安全**：`BridgeClient` 的 `ready` / `ws` / 待回调表用 volatile / 并发容器；
  异步任务里取 `plugin.bridge()` 可能为 null，先判空。

## 六、改协议检查清单

1. **两边一起改**：`BridgeProtocol.java` ↔ `core/mc/protocol.py`。字段名拼错不会报错，
   只会表现为「面板收不到事件」。
2. 面板侧：用 `core/mc/tools/mc_fake_client.py` 连**真面板**的桥，验证握手、状态帧、
   事件上报与下行命令（模拟 Java 插件行为）。
3. Java 侧：起真面板 + 真插件联调，或用历史线格式测试脚本（原 `tmp/WireTest.java` +
   `tmp/wire_driver.py` 未随仓库保留；需要时按同样思路重建：起真的 `BridgeServer`，
   让真的 Java 客户端连上来，跑握手 → 心跳 → 状态上报 → 玩家进服落库 → 工单提交 →
   命令下发 → 回调）。
4. 模板里用的两个宿主接口（`/template/api/<id>/servers`、`/players`）的数据来源就是
   `PLAYER_LIST` 这条命令 —— 改它的回帧形状会影响「在线玩家列表」那张图。
5. 改完在真实 MC 服务端加载一次：日志无报错、`onEnable` 完成、面板出现
   「服务器『X』已接入 MC 桥」。

## 七、已知行为差异

3.0.1 恢复基线里原样保留的问题，前三条已在 **3.0.3 修复**（详见
`docs/3_mc插件更新日志/2026.12.28-3.0.3.txt`），这里保留条目供对照：

1. **`BAD_TOKEN` 不会停止重连（3.0.3 已修）**：3.0.1 的 `BridgeClient.markRejected()` 无调用点，
   面板因密钥错误回 `CallBack(error=BAD_TOKEN)` 再断线时会无限重连。3.0.3 已在
   `OP_CALLBACK(error=BAD_TOKEN)` 与 `onClose(4001)` 调用 `markRejected()`，停重连并记 WARN；
   `/wm reload` 与 `/wm test` 可清掉拒绝状态重连。
2. **断线时在途请求被判成功（3.0.3 已修）**：3.0.1 的 `failAllPending()` 用 `Map.of("_failed", reason)`
   完成 future，会被 `call()` 判成 `ok=true`，断线瞬间的在途登录校验可能被当成放行。
   3.0.3 改为完成 `success=false` / `error=DISCONNECTED` / `message=reason` 的回包，
   登录闸门据此走「面板没答上」的分支（按 `bind.fail_closed` 踢或放行并补问）。
3. **跨平台绑定提示仍是旧文案（3.0.3 已修）**：`CROSS_BIND_NOTIFY` 已由 `/easybot confirm <code>`
   改成 `/wm bind <code>`。
4. **`GET_SERVER_INFO` 已补字段**（2026-12-03，版本号未升）：原 3.0.1 只回 7 个字段，
   已补 `tps` / `memory_used` / `max_memory`，面板实时指标可正常解析。
