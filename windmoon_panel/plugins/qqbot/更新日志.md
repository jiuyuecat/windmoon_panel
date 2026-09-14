# qqbot 插件更新日志

日期：2026-08-27
范围：`windmoon_panel/plugins/qqbot`
涉及文件：`main.py`、`embedding_detector.py`、`lottery.py`、`wordcloud_gen.py`
背景：基于同目录 `qqbot_代码审查报告.md`，本次先修复其中「最高优先」里风险高、改动局部的 P1/P2/P4/P5（未触及 P3 阻塞卸线程、P6 Web 安全等大改）。

---

## 本次修复

### P1. 修复「无声处罚」崩溃（`main.py:1070`、`main.py:1074`）
- 问题：智能检测未启用（纯违禁词列表配置）时 `_sf_check` 返回 `None`，关键词子串命中后拼接提示文本执行 `sf_result.get('details')` → `AttributeError`；结果消息已撤回、处罚已记，但用户收不到任何提示，还会误累积熔断。
- 改动：改为 `len((sf_result or {}).get('details', [])) or 1`，None 安全，命中数至少显示 1。

### P2. count_message 移入 try，避免重连风暴（`main.py:1040`）
- 问题：`lottery.count_message(uid, text)` 在消息处理的 try/except 之外，一旦抛异常会冒泡到 `_recv_loop` → 断线重连；可复现时每来一条消息就重连一次。
- 改动：将该调用移进下方 try 块，异常只记录不再拖垮连接。

### P4. 定时任务加异常边界，单轮失败不再永久停摆
- `lottery.py`：将开奖流程抽出为 `_draw_once(client, scope, day_counter)`（返回更新后的计数），`daily_draw_task` 的 `while True` 用 `try/except` 包住调用并 `logger.error` 记录。逻辑与原实现等价（间隔天数、无人购票、开奖发奖流程原样保留），单轮异常不再跳出循环。
- `wordcloud_gen.py`：`daily_task` 每轮体加外层 `try/except`，且每个群单独 `try/except`——某群渲染/发送失败只记日志跳过，不影响其它群，也不会让每日词云永久停止。

### P5. 违禁检测不再 fail-open 静默放行（`embedding_detector.py`）
- 问题：`check()` 用 `except Exception: return False, []` 把模型加载失败/OOM/编码异常都当「内容干净」放行，且无日志。
- 改动：
  - 子串精确匹配移到 `try` 外（廉价、不依赖模型），保证语义检测异常时仍不漏掉精确命中；
  - 语义匹配异常时 `logger.warning`（含堆栈）记录并**保守回退**到已命中的子串结果，而非一律放行；
  - 顺带加 `if w and ...` 跳过空违禁词，修掉 `"" in text` 恒真命中一切的低优先问题。
- 为此在 `embedding_detector.py`、`lottery.py`、`wordcloud_gen.py` 新增了模块级 `logging.getLogger(__name__)`。

---

## 验证情况
- `main.py`、`embedding_detector.py`、`lottery.py`、`wordcloud_gen.py` 均通过 `ast` 语法检查。
- 关键改动点已核对：`main.py` 两处已用 `(sf_result or {})`；`lottery.py` 的 `_draw_once` 定义在 `daily_draw_task` 之前，循环内以 `try` 调用。

## 暂未处理（见 qqbot_代码审查报告.md，优先级从高到低）
- **P3**：大量阻塞操作跑在事件循环里（`save_words` 每消息全量读写+fsync、LibertyBans DB 无超时同步查询、embedding 推理、jieba/词云/sqlite），需卸到线程 + `save_words` 批量化。
- **P6**：后台 Web 鉴权边界核实、`llm_api_key` GET 脱敏、`bottles.json` 原子写+锁。
- 中/低优先：N+1 查询、消息计数只写不读、反刷屏字典跨天不清理、跨线程共享状态加锁、语录采集依赖复读机 import、quotes 连接复用、脏参数 500、escHtml 引号转义、注释与实现不符等。

## 建议
重启插件后观察日志，确认定时开奖 / 每日词云正常运行、违禁检测异常时有告警输出。

---

# 第二批：P3 性能优化（2026-08-28）

原则：**不改并发模型**——不引入 `to_thread`/并发，保持消息严格串行处理（避免影响判题/处罚时序、无需加锁）。只减少每条消息的固定开销、启动期预热、给最坏情况封顶。涉及文件：`main.py`、`wordcloud_gen.py`、`quotes.py`、`embedding_detector.py`、`libertybans_query.py`、`libertybans_service.py`。

### A. 配置/违禁词内存缓存（`main.py`）
`_load_forbidden_words` / `_load_sf_config` 改为 mtime 门控缓存：文件没变就不读盘、不重解析。消除每条消息 2~3 次 JSON 读取。后台改动靠 mtime 即时生效。`_load_sf_config` 每次返回新 dict，避免调用方（`sf_settings_api`）修改污染缓存。

### B. 词频批量落盘（`wordcloud_gen.py`）
`save_words` 从「每条消息全量读+合并+整文件写+fsync」改为**只更新内存缓冲**（`_pending`）。新增 `flush_pending()`（原子写、全程持锁，兼顾后台线程调用）与 `flush_loop(60)` 每 60s 落盘一次，由 `ws_main` 无条件启动。`generate_wordcloud` 开头先 `flush_pending()`，保证每日任务与后台按需生成都读到最新词频。已实测：每消息不写盘、flush 后增量正确合并。

### C. 预热 jieba（`main.py` + `wordcloud_gen.py`）
新增 `preload_jieba()`，`init()` 启动时 `jieba.initialize()`，把首次分词 ~1s 的词典加载挪到启动阶段。

### D. quotes 连接不再重跑 DDL（`quotes.py`）
拆出 `init_db()`（启动时建表/建索引一次，`init()` 调用），热路径 `_conn()` 只建连接。约 20% 消息触发的 `insert_quote` 不再每次跑 `CREATE TABLE/INDEX`。已实测 init_db + 增删查正常。

### E. LibertyBans DB 超时 + 调小 limit（`libertybans_query.py` / `libertybans_service.py`）
`pymysql.connect` 增加 `connect_timeout=3, read_timeout=5, write_timeout=5`，把「DB 抽风时卡数分钟」封顶到数秒；`query_bans` 默认 `limit` 由 9999 降到 100。（仍同步调用，未卸线程——按要求不打断主循环，只封顶最坏情况。）

### F. embedding 启动预热（`embedding_detector.py` + `main.py`）
新增 `warmup()`（幂等加载 bge 模型）；`_build_emb_instance` 在 rebuild 后调用，确保启用 embedding 时模型在启动期就位，避免首条消息触发时同步下载数百 MB 卡死循环。运行时 `check()` 仍在循环内（单次几十~几百 ms，按要求保留串行）。

### 附带
- `embedding_detector.py`、`lottery.py`、`wordcloud_gen.py` 已在第一批加了模块级 logger。
- 插件目录新增 `文件地图.md`（按功能分类的文件导航，不参与运行）。

### 验证
- 上述 6 个文件均通过 `ast` 语法检查。
- 词频缓冲、quotes DDL 拆分均以桩依赖/临时库实测通过。
- 本环境未安装 `jieba`/`PIL`/`sentence_transformers`，故 jieba 预热、embedding 预热、词云渲染需在生产环境重启后确认。

### 残留（仍未做，需彻底消除得卸线程 = 引入并发）
词云每日渲染、embedding 单次推理、一次封顶后的 DB 查询仍会**短暂**阻塞循环，但都不再是每条消息触发。N+1 operator 查询、消息计数只写不读、反刷屏字典跨天不清理、跨线程状态加锁等中/低优先项见 `qqbot_代码审查报告.md`。

---

# 第四批：代码分文件夹 + A 类真实 bug 修复（2026-08-28）

## A 类真实 bug（改动小，均已修）
1. **语录采集耦合复读机**（`main.py`）：`import quotes as qmod` 原在 `if fg.is_available("复读机")` 块内，复读机禁用/熔断时语录采集抛 `NameError` 被吞→静默停采。已把 import 提到无条件位置（顺带把注释「5% 概率」更正为「20%」）。
2. **改配置不生效**（`main.py` / `lottery.py`）：写 config 时 `cfg.config = full_cfg` 整体替换 → 改为 `cfg.config.clear(); cfg.config.update(...)` 就地更新，保持对象身份；`ws_main` 的 `on_message`/入群通知改为**实时读取** `scope`、`welcome_message`（不再用启动时缓存的局部变量），后台改群作用域/欢迎语即时生效。（url/token/retry 等连接参数仍需重连，属正常。）
3. **scope 为空时私聊走群路径**（`main.py`）：消息判据由 `message_type != "N"` 收紧为 `== "group"` 且 `gid` 非空，私聊不再以 `gid=None` 进入群处理刷错误。

## 代码分文件夹
按功能把扁平的 .py 归入子目录（`main.py`、`config.json` 留根）：
```
core/      ws_client, configq, storage, bot_status, feature_guard, recorder, utils
features/  handlers, lottery, quotes, wordcloud_gen, penalty, help_image
detection/ embedding_detector
external/  libertybans_query, libertybans_service
web/       web_pages
tests/     test_wc, test_font_metrics
```
机制：
- `main.py` 顶部把上述子目录全部加入 `sys.path`（在任何插件 import 之前），**扁平 import 一行未改**。宿主以 `plugins.qqbot.main` 加载，main 最先执行故 bootstrap 生效。
- 子目录内模块的数据/资源路径统一上溯到插件根（`os.path.dirname(os.path.dirname(__file__))`）再拼 `data/`/`assets/`；`config.json` 固定在根。
- 测试脚本移入 `tests/`，各自加了 sys.path bootstrap。

## 验证（依赖已装齐：jieba/Pillow/PyMySQL/websockets/numpy/requests）
- **全部 17 个模块在模拟 bootstrap 下导入成功，0 失败**；无任何"同级模块找不到"（reorg-bug）——分文件夹后 import 图完整。
- `import main` 直接成功，`init`/`main`/`ws_main` 均在位。
- 路径校验：`configq.PD` = 插件根；`quotes.DB_PATH`/`wcg.DATA_DIR`/`penalty` 路径均指向根 `data/`。
- e2e：`quotes` 读出既有 **977 条**语录（数据无丢失）；词云在新结构下**成功出图**（字体从 `assets/` 解析）。
- `main.py`、`lottery.py` A 类改动通过语法检查。

## 仍未处理
B 类健壮性（消息计数只写不读、反刷屏跨天不清理、BotStatus.errors 加锁、penalty/ban_feedback 无界增长）、C 类可维护性（原子写收敛到 storage、web_pages 拆分、main 的 Web API 抽出、LibertyBans N+1）见 `qqbot_代码审查报告.md`。唯一无法在本机确认的是宿主真实加载/热重载行为，建议重启插件实测一轮。

---

# 第五批：低风险高收益的 B/C 项（2026-08-28）

本批只做低风险、高收益项；B3（开奖间隔持久化）、B6（penalty/ban_feedback 保留期）、C2/C3（web_pages 拆分、main Web API 抽出）、C4（N+1）改动较大或涉及数据语义，暂未做。

### B1. 彩票消息计数重启回灌（`features/lottery.py` + `main.py`）
新增 `load_msg_counts()`：启动时从 `lottery_msgcount.json` 读回**当天**计数(跨天旧数据忽略)，`ws_main` 启动时调用。重启不再丢当天进度、买彩票门槛判定不再失效。

### B2. 反刷屏字典换天清理（`features/lottery.py`）
`_ensure_msg_cache` 换天时一并 `clear()` 掉 `_msg_minute`、`_msg_recent`，消除随历史独立用户数单调增长的慢泄漏。

### B4. `BotStatus.errors` 加锁（`core/bot_status.py` + `main.py`）
`BotStatus` 加 `threading.Lock`；`record_error` 的列表写、`to_dict` 改为**持锁返回副本**（`list(self.errors)`），消除 Flask 线程 jsonify 遍历时 asyncio 线程 insert 导致的 `list changed size during iteration` 500。新增 `clear_errors()`，`bot_status_clear_api` 与 `.DEV.清空错误` 改为调用它（加锁清空）。

### B5. `feature_guard` 状态加锁（`core/feature_guard.py`）
每个 `FeatureGuard` 加 `threading.RLock`，`record_error` / `to_dict` / `set_enabled` / `reset_circuit` 对 `error_timestamps` 的读写全程持锁，消除跨线程遍历竞态。

### C1. 原子写收敛到 storage（`main.py`）
`_save_forbidden_words` / `_save_sf_config` / `_save_ban_feedback` 三处各自手写的 tmp+fsync+os.replace 统一改为调用 `core/storage.py` 的 `save_data`，消除重复实现。

### 验证（本机依赖已装齐）
- `main.py`、`lottery.py`、`bot_status.py`、`feature_guard.py`、`storage.py` 通过语法检查；`import main` 成功。
- **B4/B5 并发实测**：一个线程持续 `record_error`，主线程 2000 次 `to_dict`/`get_all` 并发读，**0 异常**（修复前会偶发 500）。
- **B1 实测**：回灌当天 `{111:12, 222:30}` 正确读回；跨天旧数据被忽略（返回 0）。
- **B2 实测**：换天后 `_msg_minute`/`_msg_recent` 均被清空。
- **C1 实测**：三处 saver 经 `save_data` 落盘后读回一致。

### 仍未处理
B3、B6、C2、C3、C4 及低优先打磨（escHtml 引号转义、embedding 反馈学习率、昵称缓存 TTL 等）见 `qqbot_代码审查报告.md`。建议重启插件实测一轮。

---

# 第六批：C2 拆分 web_pages.py（2026-08-28）

`web/web_pages.py` 原 5090 行、9 个互不调用、无共享模块级状态的 `_get_*_html()` 页面生成函数，纯机械拆分。

### 改动
- 新增 `web/pages/` 子包，每个后台页面一个文件（原样搬运函数体，零逻辑改动）：
  `forbidden_words.py` / `bottles.py` / `quotes.py` / `wordcloud.py` / `status.py` / `lottery.py` / `penalty.py` / `ban_query.py` / `ban_feedback.py`。
- `web/web_pages.py` 缩为 15 行的**薄聚合层**，`from pages.xxx import _get_xxx_html` 逐个 re-export，`main.py` 的 `from web_pages import (...)` 接口**一字未改**。
- **命名冲突规避**：页面文件放在 `pages/` 包内（模块名 `pages.quotes`/`pages.lottery`/`pages.penalty`），与 `features/` 下同名的顶层模块 `quotes`/`lottery`/`penalty` 彻底隔离，不会撞车。

### 验证（本机）
- 拆分前后对 9 个函数的输出做 **sha256 + 长度逐字节比对，全部一致**（内容零改动）。
- 命名隔离确认：`import quotes` → `features/quotes.py`（有 `insert_quote`）；`import pages.quotes` → `web/pages/quotes.py`（有 `_get_quotes_html`），互不影响。
- `import main` 成功。
- `web_pages.py` 从 5090 行降到 15 行。

### 仍未处理
B3、B6、C3（main 的 Web API 抽出）、C4（LibertyBans N+1）及低优先打磨见 `qqbot_代码审查报告.md`。建议重启插件实测一轮。

---

# 第七批：C3 抽离后台 Web API（2026-08-28）

把 `main.py` 的 `init()` 里内嵌的 24 个 Flask 接口闭包抽到插件内的 `web/web_api.py`，`init()` 大幅瘦身。**仍是插件内部分层，不碰框架核心。**

### 改动
- 新增 `web/web_api.py`：`register_all(api_obj, m)` 统一定义并注册全部 `/qqbot_api/*` 接口。稳定的助手/状态（`_load_forbidden_words`、`_load_sf_config`、`_build_*`、`_sf_check`、`_bot_status`、状态文件路径等）在函数顶部从 `m`（main 模块）取别名；检测实例 `_sf_instance`/`_emb_instance` 会被 `_build_*` 重新赋值，故一律用 `m._sf_instance`/`m._emb_instance` **实时读取**，不绑定局部。
- `main.py` 的 `init()` 移除这 486 行闭包，改为 `import web_api; web_api.register_all(api_obj, sys.modules[__name__])`。检测状态与 `_build_*`/`_sf_check`、`_bottle_*` 注入仍留在 main。
- **命名坑规避**：文件命名为 `web_api`（非 `api`）。因为插件把各子目录 `insert(0, sys.path)`，若叫 `api` 会与**框架核心的 `api` 包**在 `sys.modules` 撞名——真实系统里核心的 `api` 先于插件加载并缓存，`import api` 会拿到核心的包导致 `register_all` 不存在。用唯一名 `web_api` 规避。
- `main.py` 从 1276 行降到 793 行。

### 验证（本机装了 flask 做真实冒烟）
- 18 个模块全部导入成功、`import main` OK。
- 用假 `api_obj` + Flask 测试请求上下文冒烟：**注册 24 个接口；11 个 GET 全部 200 无异常；5 个不写数据的 POST（feature toggle/reset、emb/sf 反馈、检测测试）全部无 NameError**。
- 专门确认 `sf_settings` GET 能读到 `m._sf_instance`/`m._emb_instance`（动态实例引用生效）。
- C3 为纯搬迁，接口行为未改。

### 仍未处理
B3、B6、C4（LibertyBans N+1）及低优先打磨（bottles 原子写+锁、脏参数钳制、escHtml 引号转义等）见 `qqbot_代码审查报告.md`。建议重启插件把后台各页面点一遍确认正常。

---

# 第三批：目录整理（2026-08-28）

前提：读了宿主 `windmoon_panel/lplugins.py`，确认插件通过 `importlib.import_module("plugins.qqbot.main")` 加载，`main.py` 再靠 `sys.path.insert` 引入同级模块。故「移动数据/资源文件、只改路径常量、不动 import」这条路径完全静态可校验，零 import 风险。

### 改动
- 新增 `data/` 子目录，把全部运行时状态/数据文件移入（**实际移动、保留原内容**）：`bottles.json`、`forbidden_words.json`、`ban_feedback.json`、`sf_config.json`、`sf_state.json`、`emb_state.json`、`feature_guards.json`、`penalty_records.json`、`lottery_msgcount.json`、`lottery_state.json`、`lottery_rewards.json`、`record.txt`、`quotes.db`，以及 `wordcloud_data/` 整个文件夹。
- 新增 `assets/` 子目录，移入静态资源：`zt.TTF`（词云字体）、`help_image.html`（帮助模板）。
- `config.json` **保留在根目录**（宿主按固定路径 `plugins/qqbot/config.json` 读取，不能移）。
- 相应更新各模块的路径常量指向 `data/` / `assets/`：`main.py`、`handlers.py`、`feature_guard.py`、`penalty.py`、`lottery.py`、`recorder.py`、`quotes.py`、`wordcloud_gen.py`、`help_image.py`、`test_font_metrics.py`。
- **未改动任何 import**，代码文件仍扁平在根目录。
- 更新了 `文件地图.md` 的目录结构说明。

### 验证
- 涉及的 9 个代码文件全部通过 `ast` 语法检查。
- 全量 grep 复查：所有被移动文件名的引用均已带 `data/`/`assets/` 前缀；`config.json` 的 3 处引用（`configq.py`/`lottery.py`/`main.py`）仍指向根目录，正确。
- 实测 `quotes` 指向 `data/quotes.db` 并读出既有 977 条语录（数据无丢失）；`data/wordcloud_data/` 历史文件在位。
- 根目录现只剩：`*.py` + `config.json` + `data/` + `assets/` + `CLAUDE.md` + `文件地图.md`。

### 说明
代码文件未按功能分子文件夹——那需要在 `main.py` 把子目录 bootstrap 进 `sys.path` 并把数据路径统一指向插件根，且本机缺 `jieba`/`PIL`/`pymysql` 等依赖跑不起来、只能静态校验，风险更高。本次按「数据/资源归类、代码不动」的低风险方案完成。

---

# 第四批：`.赞我` 点赞结果不再谎报（2026-08-31）

涉及文件：`features/handlers.py`

### 问题
现象：`.赞我` 一定会回「赞你10次了哦~」，但只有机器人的好友真的被点到赞，非好友没有反应。

原因：`handle_like()` 用 `client.send()` 把 `send_like` 动作丢出去就不管了，紧接着无条件发成功提示——根本没看后端返回。所以只要后端把这次点赞拒了，就是「回复照发、赞没点上」。

`send_like` 动作本身的构造是对的（`utils.py:10`，`user_id` + `times`，上限 10），不是参数问题。

### 改动
- `handle_like()` 改用 `client.send_and_wait(..., timeout=3.0)`（`ws_client.py:101` 已有的 echo 等待机制，`_get_nickname()` 也是这么用的），按返回分三种情况回复：
  - `status == "ok"` → 原来的「赞你10次了哦~」+ 整蛊语录；
  - `status == "failed"` → 「点赞失败了喵：<原因>」，原因取 `wording` → `message` → `retcode=<码>`，截断 60 字，并附一句「可能是今天次数用完或后端点不了非好友」的提示；
  - 超时没等到响应 → 「请求发出去了，但没等到后端回应，不确定成没成」，不谎报成功也不谎报失败。

### 验证
- `features/handlers.py` 通过 `ast` 语法检查。
- 桩掉 client / `send_msg` / `send_like` / `recorder` / `cfg` 后单独跑 `handle_like()`，五种返回（ok、failed 带 `wording`、failed 只有 `message`、failed 啥都没有、超时 `None`）的回复分支全部符合预期，发出的 API 仍为 `{"action":"send_like","params":{"user_id":…,"times":10}}`。

### 未定论
「为什么只有好友点得上」这一条**还没有查清**。QQ 客户端本身是可以给陌生人点名片赞的，所以这不是平台不允许；更可能是后端（NapCat / NTQQ 系）的 `send_like` 实现只走好友通道，或者拿不到陌生人的内部 uid。搜索没找到可引用的说明，本机 WebFetch 被网络策略挡住打不开文档站，无法证实。

结论以这次改动后群内打出的真实 `wording`/`retcode` 为准——拿到之后再决定要不要在插件侧绕（比如先 `get_stranger_info` 预热，或走后端扩展接口）。

### 补充（同日）：上一版改法撞上接收循环死锁

实测反馈：改成 `send_and_wait` 后，`.赞我` 每次都回「没等到后端回应」，后端也没有任何报错。

原因是**上一版改法自己把响应堵死了**，不是后端的问题：

- `ws_client.py:53-65`：接收循环是 `async for message in self.ws:` → `await on_message(message)`，读一帧、等这帧处理完、再读下一帧，全程串行。
- `main.py:766` 把 `on_message` 挂给这个循环；`main.py:670/672` 又是内联 `await` 指令 handler。
- 于是 `handle_like` 里 `send_and_wait` 等的那个响应，只能由**正被它挡住的**接收循环去读 → 3 秒必然超时。原来的 fire-and-forget 写法反而不会卡。

### 改动
- 新增 `_like_and_report()`，点赞和结果回报都放进 `asyncio.create_task()` 起的后台任务；`handle_like()` 只做记录 + 起任务后立刻返回，接收循环马上腾出来读响应。超时放宽到 5 秒。
- 任务内整体 try/except 兜底，避免只留一句 `Task exception was never retrieved`。

### 验证（可复现）
用假后端（收到 `send_like` 立刻回带同一 `echo` 的响应）挂上**真实的** `WSClient._recv_loop`，按 `main.py` 的方式内联 await handler：
- 旧写法 → 仍回「没等到后端回应」，死锁复现；
- 新写法 + 后端回 `failed` → 「点赞失败了喵：点赞失败：非好友（…）」；
- 新写法 + 后端回 `ok` → 「赞你10次了哦~」+ 语录。

### 遗留
`_get_nickname()`（`handlers.py:56`）用的是同一个 `send_and_wait`，一直在撞同一个死锁，且失败时静默 `return str(uid)`——所以 `main.py:708/711`、`handlers.py:369` 的提示一直显示 QQ 号而不是群昵称，没人察觉。彻底修法是把接收循环改成「读帧 + 单消费者队列」（处理仍串行、不引入并发竞争），本次按最小改动范围只修了 `.赞我`，这条留待后续决定。

### 补充：对比旧插件 + 把 send_like 的返回打进面板日志（2026-09-03）

**对比旧插件**（`work2/qqbot`，独立 git 仓库）：`handle_like()` 与 `utils.send_like()` 与本插件**逐字相同**，且从最早的 `init` 提交（`782789e`，2026-07-16）起就是这样，`git log -S"send_like"` 只有 `init` 和 `feat: add feature guard and lottery system` 两条、均未改过实现。也就是说旧版同样没给非好友点上赞，只是无条件回「赞你10次了哦~」，看着像成功。**没有可移植的旧实现。**

**日志盲区**：面板只给自己的 `__main__` logger 挂了 handler（`windmoon_panel/main.py:78/88/121`），插件里 `logging.getLogger(__name__)` 既不是它的子 logger、root 上也没 handler——写了直接丢掉。实测全部历史日志 12843 行的 logger 名清一色 `__main__`，`embedding_detector.py`/`lottery.py`/`wordcloud_gen.py` 之前加的模块级 logger 输出**从未落盘**。

改动：
- `handlers.py` 新增 `set_logger()` / `_log()`（同 `set_bottle_sf_check` 的注入套路），`main.py:325` 在 `logger = api.get_Logger()` 后立即注入。
- `_like_and_report()` 把 `send_like` 的**原始返回**整条打成 INFO：`send_like(user_id=…, times=10) 后端返回: {...}`，含 `status`/`retcode`/`message`/`wording`/`data`，不必再靠手抄群里的提示。

验证：两个文件过语法检查；接上真实 `WSClient._recv_loop` + 假后端实测，failed / ok 两种返回都既打了日志又回了对应提示。

---

# 第五批：`.赞我` 尾巴换成本地一言库（2026-09-03）

涉及文件：`features/handlers.py`

### 背景
不想再用 `config.json` 的 `prank_quotes` 整蛊语录，改用自备的 `data/hitokoto_all.json`（11021 条，约 5MB，含 `category_name`/`from`/`from_who`/`hitokoto` 字段）。

### 改动
- 新增 `_load_hitokoto()`：按 mtime 缓存，只在首次或文件变更时读盘；解析后**只留 `(类别, 出处, 作者, 正文)` 四元组**，丢掉 `uuid`/`creator`/`created_at` 等字段省内存。库缺失或解析失败只记日志、返回空列表，不影响点赞主流程。
- 新增 `_random_hitokoto_item()` 抽签 + 两个格式化函数：
  - `random_hitokoto()`——`.赞我` 尾巴用的三行格式
    ```
    每日一言：动画类
    来自：未闻花名
    我是一个经常笑的人，可我不是经常开心的人。
    ```
    类别取库里的 `category_name` 再加「类」（共 12 类：文学/其他/网络/原创/动画/游戏/诗词/哲学/影视/网易云/漫画/抖机灵），来源取 `from`，空则回退 `from_who`，再空写「未知」。
  - `random_hitokoto_classic()`——`.一言` 用的旧格式 `正文\n——作者《出处》`，缺作者退化成 `——《出处》`、缺出处退化成 `——作者`、都没有就只发正文，不硬填「侠名」「何处」这类占位词。
- `_like_and_report()` 成功分支改用 `await asyncio.to_thread(random_hitokoto)`——首次 5MB 解析放线程里，不卡事件循环；取不到一言时只发「赞你10次了哦~」，不再回退 `prank_quotes`。

### 验证
- `features/handlers.py` 过语法检查。
- 实测：首次加载 11021 条耗时 **52ms**，命中缓存 **0.1ms**；把路径指向不存在的文件时两个格式化函数都返回空串、不抛异常。

### 附带
`cfg.Prank_Quotes` 至此没有任何调用方（`configq.py:40` 仍在读，`config.json` 的 `prank_quotes` 键保留未删，无 Web UI 引用它）。

### 补充（同日）：`.一言` 改读本地库、用旧格式、不再 @ 触发者

`.一言` 的网络请求不在 `quotes.py`（那个只有 sqlite 语录存储，无任何网络调用），实际在 `features/handlers.py:170` 的 `handle_hitokoto()`——原来 `requests.get("https://v1.hitokoto.cn/", timeout=5)`。

改动：
- `handle_hitokoto()` 改为 `await asyncio.to_thread(random_hitokoto_classic)`，与 `.赞我` 共用同一份缓存但用旧格式；**去掉 `[CQ:at,qq=…]`**，直接回群不 @ 触发者（含库读不出来时的提示）。
- 去掉网络分支（超时提示、`status_code != 200` 提示），以及随之无用的 `import requests`（全文件已无 `requests` 调用；只有 `main.py` 从 handlers 导入，导入名单里没有 `requests`）。

验证：四种数据形态实测——作者+出处 → `假如我们相遇，肯定一眼就能认出彼此\n——宫水三叶《你的名字》`；只有出处 → `——《幸运星》`；只有作者 → `——马克·吐温`；两者皆空 → 只发正文。`.赞我` 的三行格式回归验证未受影响；库缺失走提示分支、不抛异常。

### 补充（同日）：删除 `prank_quotes`

`.赞我` 和 `.一言` 都改用本地一言库后，整蛊语录彻底没有调用方，按要求清掉：
- `config.json`：删除 `qqbot.prank_quotes`（9 条），其余键（`url`/`token`/`retry_delay`/`scope`/`welcome_message`/`bottle`/`wordcloud`/`libertybans`/`lottery`）不动。
- `core/configq.py`：删除模块级 `Prank_Quotes`、`global` 声明中的它，以及读取它的那行（含默认值 `"赞完了(整蛊语录为空,请联系管理员)"`）。
- 文档同步：`功能介绍.txt` 的 `.赞我`/`.一言` 两行、`CLAUDE.md` 的指令说明 / 配置示例 / 配置项列表 / 「`requests` 同步调用」那条注意事项 / `Prank_Quotes` 相关的架构与文件表述，全部改为反映本地一言库。

验证：`config.json` 仍是合法 JSON 且 `prank_quotes` 已消失；实跑 `configq.load_config()` 正常、`Welcome_Message` 与 `scope` 读取无误、`configq` 上已无 `Prank_Quotes` 属性；`handlers.py` 过语法检查；全仓库（除更新日志本身）已无 `prank`/`Prank`/`整蛊` 残留。

### 补充（同日）：`.赞我` 不再附一言

按要求关掉点赞后的一言尾巴：
- `_like_and_report()` 成功分支只发「赞你10次了哦~」，不再拼一言，也就不需要那次 `asyncio.to_thread` 了。
- 随之无调用方的三行格式化函数 `random_hitokoto()` 一并删除（`_load_hitokoto()` / `_random_hitokoto_item()` / `random_hitokoto_classic()` 保留，`.一言` 仍在用）。若以后想恢复，格式为 `每日一言：{category_name}类\n来自：{from or from_who}\n{hitokoto}`。
- `功能介绍.txt` 的 `.赞我` 一行同步改掉。

验证：接真实 `WSClient._recv_loop` + 假后端实测——成功只回「赞你10次了哦~」，失败仍回「点赞失败了喵：不是好友（…）」；`.一言` 不受影响（实测 `画面只剩褪色的轮廓\n——《你有没有真的爱过我》`）。

---

# 第六批：测试词云接入后台面板（2026-09-03）

涉及文件：`features/wordcloud_test.py`（新）、`features/wordcloud_gen.py`、`web/web_api.py`、`web/pages/wordcloud.py`、`tests/test_wc.py`（删）、`文件地图.md`

### 背景
`tests/test_wc.py` 是调词云渲染时的遗留脚本，没有断言、没有 pytest、只 print 出来给人看，而且直接往真实的 `data/wordcloud_data/` 写假群号（123456789）和假词频——当初 `wordcloud_data/` 还没被清空时确实往里混过测试数据。

### 改动

**`features/wordcloud_gen.py`**
`generate_wordcloud()` 新增两个可选参数：
- `words: dict = None` —— 直接传词频，跳过 `flush_pending()` + `load_words()`（读盘），给测试词云用。
- `out_path: str = None` —— 图片存到指定路径，跳过默认的 `DATA_DIR/wc_{date}{suffix}.png`。
两者都不传时行为与改动前完全一致，真实词云不受影响。

**`features/wordcloud_test.py`**（新）
- `SAMPLE_WORDS`：20 个样例词条，词频从 50 到 3 跨度大，保证渲染时字号从最大到最小都能被触发。
- `generate_test_wordcloud(words=None)` → 图片落到**系统临时目录**（`tempfile.mkstemp`），调用方读完自行 `_cleanup()` 删除。不读不写 `data/wordcloud_data/`，不碰任何群的真实词频，不必先选群。
- 附 `_cleanup()` + `__main__` 手动跑入口。

**`web/web_api.py`**
词云 API 新增 `action=test` 分支：调 `wordcloud_test.generate_test_wordcloud()` → 读成 base64 返回 → 立刻清理临时文件。失败时提示「检查 assets/ 下的字体文件」。

**`web/pages/wordcloud.py`**
「刷新」按钮右边新增「生成测试词云」（`fa-flask` 图标），配套 `generateTest()` JS 函数，逻辑与 `generate()` 类似但不需要选群，成功后 toast 提示「内置样例数据，不影响真实词频」。

**`tests/test_wc.py`**（删）
测试逻辑已迁入 `features/wordcloud_test.py`，原文件删除。

### 验证
四个文件过语法检查。
实测 `wordcloud_test.generate_test_wordcloud()`：图片 1200×800 PNG（148 KB），落在 `%TEMP%`、`data/wordcloud_data/` 全程无变化；`_cleanup()` 后临时文件消失。
真实分支回归：传 `words=None` + `out_path=None`，路径仍在 `data/wordcloud_data/wc_{date}_g{gid}.png`，与改动前一致。

### 附带
`文件地图.md` 同步更新：features 下新增 `wordcloud_test.py` 条目，tests 条目改为「仅剩 test_font_metrics.py，已迁走 test_wc.py」。

### 补充（同日）：字体信息也接入面板，`tests/` 文件夹清空删除

**`features/wordcloud_test.py`**
新增 `font_metrics_info()`：返回当前字体在 `('你好','测试','词云','人工智能','Hello','AI','a')` × `(20, 40, 80)` 共 21 组数据下的 `bbox` 和 `mask_size`，格式 `{font_path, tests: [{text, size, bbox, mask_size}]}`。字体缺失时 `font_path` 为 `None`。

**`web/web_api.py`**
词云 API 新增 `action=font_metrics` 分支，直接返回 JSON。

**`web/pages/wordcloud.py`**
「生成测试词云」右边新增「字体信息」按钮（`fa-font` 图标），点击后弹出字体路径 + 表格，所有数值以等宽字体展示。

**`tests/` 文件夹**
两个测试脚本均已完成迁移（`test_wc.py` → `features/wordcloud_test.py`；`test_font_metrics.py` → `font_metrics_info()`），`tests/` 文件夹删除。

**`文件地图.md`**
删除 `tests/` 条目。

验证：`features/wordcloud_test.py`、`web/web_api.py`、`web/pages/wordcloud.py` 过语法检查；`font_metrics_info()` 实测返回 21 条数据，字体路径指向 `assets/zt.TTF`；`tests/` 目录已不存在。

---

## 第七批：词云图加标题/生成时间，文案报消息条数

参照用户提供的另一个 bot 的截图效果改的两点。

**图上加标题与生成时间**（`features/wordcloud_gen.py`）
新增 `_TITLE_BAND = 62` / `_FOOTER_BAND = 32` 两条保留带，`_draw_caption()` 在顶部居中画标题「群聊词云 - 2026年04月12日」（30px，深灰 `#374151`），左下角画「生成时间: 2026-09-03 06:07:14」（15px，浅灰 `#9ca3af`）。词条摆放区域从整张画布收窄到 `y_top=62 ~ y_bottom=768`，螺旋中心 `cy` 跟着挪到该区域正中，所以文字不会压到标题和时间戳上。`generate_wordcloud()` 新增 `title` 参数，默认按日期自动生成；测试词云传 `"测试词云（内置样例数据）"`，面板上一眼能看出是样例。日期转中文由 `_fmt_cn_date()` 负责，解析失败原样返回。

**消息条数统计**（`features/wordcloud_gen.py`、`main.py`、`features/handlers.py`）
新增 `count_message(date_str, gid, n=1)` 与 `load_msg_count(date_str, gid)`。计数走和词频同一套内存缓冲 + 定时落盘（新增 `_pending_msgs`，`flush_pending()` 的早退条件改成 `not _pending and not _pending_msgs`），存在日文件的保留键 `_meta.msgs` 下：

```json
{ "619473451": { "皮卡丘": 12 }, "_meta": { "msgs": { "619473451": 499 } } }
```

选 `_meta` 是因为群号一律是纯数字串，不可能撞键，`load_words()` 的三代格式兼容分支一行都不用改。`clear_words(date_str, gid)` 会把该群的计数一起清掉，避免下一轮把今天的数带过去；不带 gid 时照旧删整个文件。

计数点在 `main.py` 词云采集处紧跟 `save_words()`，**无条件调用**——分词后一个词都没留下的消息也算一条，「共统计了 N 条消息」说的是真实进过统计的消息数，不是有效词条数。

发送文案：`daily_task()` 与 `.词云`（`handle_wordcloud()`）都从 `📊 今日词云 (2026-09-03)` 改成 `今日词云生成成功，共统计了499条消息:`。

**面板**（`web/web_api.py`、`web/pages/wordcloud.py`）
`action=generate` 的返回体加 `msg_count` 字段，页面生成成功后 toast 提示「词云已生成，共统计了 N 条消息」。

验证：临时目录跑通计数往返（499 → 再 +1 → 500）、`_meta` 不污染 `load_words()` 的返回、`clear_words(gid)` 只清目标群、未记录的群返回 0；渲染出的 1200×800 图在标题带（0-62）与时间带（768-800）各检出 935 / 365 个非白像素，词条无越界。

### 补充：标题改群名、生成时间改黑色

**左下角生成时间**：`#9ca3af` 浅灰 → 纯黑 `(0, 0, 0)`。

**标题**：`群聊词云 - 2026年04月12日` → 群名（如 `风月小镇管理群`）。`_fmt_cn_date()` 随之删除，日期信息没丢——左下角的生成时间戳里带完整日期。

群名的来源要绕一下：**群消息事件里不带群名**，只有 `group_id`，得调 `get_group_list` 才拿得到；而后台 Web 线程里没有事件循环、没法 await。所以做成缓存文件：

- `core/utils.py` 新增 `get_group_info()` / `get_group_list()` 两个动作构造函数
- `features/wordcloud_gen.py` 新增 `data/group_names.json` 缓存（`{"619473451": "风月小镇"}`）、`load_group_name(gid)`（mtime 判断是否重新解析，同 hitokoto 库那套）、`refresh_group_names(client)`（原子写落盘，整表替换所以退群的会自动消失）
- 刷新时机两处：`main.py` 的 `on_open` 里连上就刷一次（面板和 `.词云` 当天就能用上群名）、`daily_task()` 每轮发送前再刷一次
- `refresh_group_names()` **必须在独立任务里调用**。`on_open` 是在 `run_forever()` 里 `_recv_task` 创建之前被 await 的（`ws_client.py:128` 早于 `129`），此时直接 await `send_and_wait` 根本没人读响应帧，必然超时——和 `.赞我` 那次踩的是同一个坑，所以 `on_open` 里用 `asyncio.create_task(_refresh_names())`。`daily_task()` 本身就是独立任务，直接 await 没问题。
- 拿不到群名时标题回退成 `群 619473451`；`gid=0`（测试词云那种）回退成 `群聊词云`

验证：FakeWS 喂一份 `get_group_list` 响应，群名正确落盘、两端空格被 strip、空群名和非 dict 脏数据被跳过；后端返回 `None` 时返回 `{}` 且不写文件；渲染出的图标题为「风月小镇管理群」，左下角时间戳区域最深像素实测 `(0, 0, 0)`；群名未缓存时标题回退为「群 888888」。

---

## 第八批：词云排布换成 wordcloud 库（方案 A）

按讨论确定的范围：**只换渲染那一步**，采集/分词/停用词/词频存储全部不动。

**为什么不动前三步**：这个 bot 从不存聊天原文，`main.py` 收到消息就 `collect_words()` 分词、`save_words()` 累加内存词频，`flush_loop` 每 60 秒落盘。原方案的「攒满 499 条原文再一次性 `Counter`」需要把群聊全文落盘，隐私和磁盘上都是倒退。另外原方案的 `re.sub(r'[^\u4e00-\u9fa5a-zA-Z]', ' ', msg)` 会把 `[CQ:at,qq=123456]` 洗成 ` CQ at qq `，让 CQ/at/qq 变成全群最高频词——我们的 `collect_words()` 是先剥 CQ 码和 URL 再分词；停用词也是 ~150 个 vs 方案里的 20 个。

**新增 `_render_with_lib(freq, w, h, font_path, seed)`**（`features/wordcloud_gen.py`）
返回 `w×h` 的词云主体图，`import wordcloud` 失败或渲染抛异常时返回 `None`，调用方回落到内置排布。库缺失的告警用模块级 `_wc_lib_warned` 控制成每进程只打一次，不刷日志。

参数相对原方案的调整：

| 原方案 | 实际用 | 原因 |
|---|---|---|
| `font_path='simhei.ttf'` | `_find_font()` | 优先 `assets/zt.TTF`（现在这个书法体），硬编码 simhei 在 Linux 上直接崩 |
| `800×400` | `1200×706` | 1200×800 减掉标题带 62 + 时间带 32，再 `paste` 到白底上画标题/时间戳 |
| `colormap='tab10'` | `color_func=_wc_color_func` | 走我们自己的 `_COLORS`，顺带绕开它默认 colormap 那条 matplotlib 调用 |
| `min_font_size` 默认 4 | `_MIN_FONT_SIZE = 14` | 手机上 4px 的词等于没有 |
| `random_state=42` | `seed` 参数，生产 `None` | 固定种子会让相同词频每天排出一样的版式；测试词云传 `seed=42`，输出可比对 |
| `plt.imshow` / `plt.show()` | 不用，直接 `wc.to_image()` | 那是 notebook 用法，无头服务器上没意义 |
| `prefer_horizontal=0.9` | `1.0` | 见下 |

**竖排关掉了**。这库的竖排是把整个词旋转 90°，中文转完是躺倒着从下往上读，不是竖排该有的「每字正立、自上而下」，实测很难认；参考截图里也是全横排。

**配色池从 30 色砍到 22 色**。字号变大后，`#fabed4`/`#dcbeff`/`#aaffc3`/`#ffd8b1`/`#e6beff`/`#bfef45`/`#42d4f4` 这几个淡色铺满一大片几乎看不见（对白底对比度 1.18~1.76），`#a9a9a9` 灰色混在彩色里还容易被当成渲染出错，一并去掉。阈值取的是「对白底对比度 ≥2.0」——WCAG 的 3.0 是给小号正文的，会把绿色和橙色也砍掉，对这种上百像素的展示字太严。

**原有排布保留为兜底**：抽成 `_render_pillow(draw, freq, W, y_top, y_bottom, font_path, rng)`，逻辑没变（矩形碰撞 + 阿基米德螺旋），只是随机源换成传入的 `rng` 以支持固定种子。

**调用签名没动**：`generate_wordcloud(date_str, gid, words, out_path, title, seed)` 只是尾部加了 `seed`，`handlers.handle_wordcloud`、`daily_task()`、`web_api.py` 的 `generate`/`test`、`wordcloud_test.generate_test_wordcloud()` 四个调用点都不用改。

**部署**：生产机需 `pip install wordcloud`（会带上 matplotlib）。装不上也不会挂，只是排布回到原来那种较松散的样子，日志里有一条 warning。

验证：本机装了 wordcloud 1.9.6 + matplotlib 3.11.1（cp312 win_amd64 有现成 wheel，没走编译）。20 词样本渲染出 1200×800 图，词云区非白像素从原排布的约 2.4 万涨到 7.3 万，横向留白基本吃满；用 `builtins.__import__` 拦掉 `wordcloud` 后回落路径正常出图且告警只打一次；`seed=42` 两次渲染的词云区字节完全一致、`seed=None` 与之不同（标题/时间戳带因为含秒级时间戳本就不参与比对）；单词条、空词频（返回 `None`）两个边界正常。

### 补充：竖排词改成顺时针旋转

第八批里把竖排整个关掉了（`prefer_horizontal=1.0`），因为库写死了逆时针，中文转完是躺倒着**从下往上**读。现在按需求把竖排加回来，但改成**顺时针**——这样是从上往下读，和中文竖排的阅读方向一致。

库没有提供选旋向的参数，`generate_from_frequencies()` 里 `orientation = Image.ROTATE_90` 是硬编码的。三条路里选了最干净的一条：

- 不改全局常量（`Image.ROTATE_90` 是 PIL 模块级属性，面板 Flask 线程和 asyncio 线程会并发跑词云，临时改再恢复不线程安全）
- 不复制重写 `generate_from_frequencies()`（上百行，跨版本易碎）
- **只借库算版式，绘制自己做**：新增 `_draw_wc_layout(wc, w, h)`，遍历 `wc.layout_`（每项是 `((word, freq), font_size, (y, x), orientation, color)`，注意坐标是 y 在前），把非 `None` 的 orientation 一律换成 `_ROTATE_CW` 再画

这样可行的关键：**逆时针和顺时针的外接矩形完全相同**（都是宽高互换），所以库算好的占位版式一个像素都不用动，只是字的朝向变了。实测 80px 的「皮卡丘」两种旋向的 mask 都是 `(73, 240)`。

`prefer_horizontal` 设为 `1 - _VERTICAL_RATIO`，`_VERTICAL_RATIO = 0.15`，想调竖排比例改这一个常量即可。`_ROTATE_CW` 用 `Image.Transpose.ROTATE_270`，Pillow 9.1 以下回落到模块级 `Image.ROTATE_270`。`_draw_wc_layout()` 在 `layout_` 为空时返回 `None`，避免存出一张纯白图。

验证：20 词样本（seed=7）排出 3 个竖排词（信信 / 感兴趣 / 今天），实际渲染确认三个都是从上往下读；两种旋向 mask 尺寸一致，版式未受影响。

### 补充：修掉相邻词贴在一起的问题（库本身的 anchor 不一致）

现象：「训练」贴着「人工智能」的「智」、「计算机视觉」贴着「能」，都是横排词，字号越大越明显。

**根因在 wordcloud 库自己**：它占位时按 `anchor='lt'` 量尺寸（`wordcloud.py:512`），实际绘制时却用默认的 `anchor='la'`（`:536`）。`lt` 是「墨迹顶」，`la` 是「字体 ascender」，两者差值随字号线性增长——实测这套字体下「训练」在 296px 时差 21px、「人工智能」差 16px。于是墨迹整体比预留框低十几到二十像素，**从下边溢出预留区**，压进下面那个词的地盘。

这也解释了为什么单纯调大 `margin` 没用：溢出量约等于 `δ - margin/2`，而 `δ` 随字号增长，`margin` 得开到 40+ 才压得住，代价是版面全散。实测 `margin` 从 2 加到 26，最小净间隙才从 1px 涨到 5px。

竖排词不受影响：`TransposedFont` 不认 `anchor`，量和画用的是同一套偏移，本来就一致（也正因如此，显式传 `anchor` 对它是无害的空操作）。

**修法**：`_draw_wc_layout()` 里绘制时显式传 `anchor='lt'`，和库占位时的量法对齐，墨迹正好落回预留框内。因为版式本来就是我们自己重画的（为了顺时针竖排），这个修正零成本。

同时把 `margin` 从库默认的 2 提到 `_WORD_MARGIN = 20`——anchor 修正后 `margin` 才真正等于净间隙，20 对应约 12px 的视觉留白。

| | 最小净间隙 |
|---|---|
| `margin=2` + 库原样 `la`（改之前） | 1 px |
| `margin=2` + `lt` | 3 px |
| `margin=20` + 库原样 `la` | 1 px |
| **`margin=20` + `lt`（现在）** | **12 px** |
| `margin=28` + `lt` | 15 px |

代价可以忽略：20 词样本在 `margin=20` 下仍然全部上图，最大字号 294（`margin=2` 时是 296）。

验证方法：把每个词单独画到一张 mask 上建立 owner 图，再按切比雪夫距离逐环搜索不同词之间的最小墨迹间距。

# 第九批：`.赞我` 点赞失败降级重试（2026-09-14）

### 背景

用户反馈：`.赞我` 只能给好友点上、陌生人点不上，而且是「机器人回了成功、对方没收到」。第四批（`第四批：.赞我 点赞结果不再谎报`）把「为什么只有好友点得上」标为**未定论**，本次补上结论并按用户要求加降级重试。

### 改动

- `core/utils.py` 新增 `LIKE_TIMES_LADDER = (10, 1)`、`async like_user(client, user_id, timeout, ladder, log)`、`like_failed_reason(resp)`。
- `features/handlers.py` 的 `_like_and_report()` 改走 `like_user()`，不再自己拼 `send_like`；成功时按**实际生效的档位**报数（10 次成功时文案与改动前逐字相同）。
- `features/lottery.py` 的 `auto_like_daily_task()` 也走同一条路。原来它是 `client.send(send_like(uid, times=10))` 发完不管，静默失败无从察觉；现在日志由 `like_user` 的 `log` 参数落到面板。

### 关键设计：只在「明确失败」时降级

- 后端明确回非 `ok` → 降到下一档（1 次）再试一次，回报里带上「10 次、1 次都试过了」。
- **超时（响应为 `None`）不降级**：那次请求可能其实已经成功，重发只会白占当日额度，也会让「到底成没成」更说不清——保持原来那句「不确定成没成」。

### 验证

`core/utils.py` 只依赖标准库，用桩 client（`send_and_wait` 按预设序列回响应）直跑 `like_user()`，5 个用例全过：

| 用例 | 期望 | 实测 |
|---|---|---|
| 第 1 档回 ok | `(10, resp)`，只发 1 次 | calls=[10] |
| 10 次被拒 → 1 次成功 | `(1, resp)`，发 2 次 | calls=[10, 1] |
| 两档都被拒 | `(1, 最后一档响应)`，原因走 `wording`→`message`→`retcode=` | 通过 |
| 超时 | `(10, None)`，**只发 1 次** | calls=[10] |
| `log` 回调 | 每档各打一行 | 2 行 |

每次发出的动作都断言为 `{"action":"send_like","params":{"user_id":10001,"times":<档位>}}`。三个改动文件 `py_compile` 通过。

### 局限（重要）：这次改动**解决不了**用户报的那个现象

用户的现象是「机器人回成功、对方没收到」，即后端（NapCat）**回 `ok` 却没落地**。`like_user()` 只认得后端「报出来的」失败，这条路径上没有任何失败信号，降级重试压根不会被触发。所以本次得到的是**通用加固**（真失败时多一次机会、自动点赞不再静默失败），**不是**「陌生人也能点上」。

关于「只有好友能点上」：OneBot 11 的 `send_like` 一节标题就是**「发送好友赞」**，参数只有 `user_id` 和 `times`，没有陌生人/名片赞开关——协议层面就没有这个动作，改参数无用。日志佐证：`send_like` 的原始返回目前只有 2 条（09-03、09-06），**都是 `status: ok, retcode: 0`**，没有任何一条失败，与「回 ok 但没落地」吻合。另外全插件只用到 10 个 action，连 `get_friend_list` 都没调过，不存在我们这边的好友过滤。

（本次调查时外网出口被挡，`WebFetch` 和 `curl` 都连不上文档站，上述对规范内容的引用来自既有知识，需以原页面为准。）

想彻底判定，做一次对比实测即可：用一个**非好友**账号发一次 `.赞我`，把日志里这条 `后端返回` 与已知好友那条逐字对比。**完全相同** → 后端把非好友的点赞静默丢弃，代码层面无解，只能如实告知使用者；**有差异**（`retcode`/`data` 不同）→ 我们就有信号可以分支处理了。

### 补充（同日）：`.赞我` 改成连点到上限 100

用户要求：触发 `.赞我` 时先点 10 个，成功就再点 10 个，累计上限 100（防死循环）。三点确认后按以下口径实现：

| 决策点 | 选定 |
|---|---|
| 中途某轮失败 | 立即停止，汇报已成功总数 |
| 彩票的每日自动点赞 | **不变**，仍是一次 `times=10`（不连点） |
| 轮与轮之间 | 停 1 秒 |

**改动**

- `core/utils.py` 新增 `LIKE_BATCH=10` / `LIKE_MAX_TOTAL=100` / `LIKE_INTERVAL=1.0` 与 `async like_user_loop()`。上一批的 `like_user()`（单次 + 失败降级到 1 次）**原样保留**，改由彩票路径继续使用。
- `features/handlers.py` 的 `_like_and_report()` 改调 `like_user_loop()`。连点最多要跑十来轮、每轮都可能等满 5 秒超时，所以仍然必须是 `asyncio.create_task()` 起的独立任务，不能占着接收循环。
- `features/lottery.py` 不动（只更新了那句已经说错的注释）。

**防死循环**：`batch` / `max_total` 先各自 `max(1, int(...))` 钳死下限，末轮再按剩余额度收口（`times = min(batch, max_total - total)`）。`total` 每轮必增，循环一定收敛。

**回报文案**（`_like_and_report`）

| 情况 | 回复 |
|---|---|
| 点满上限 | `赞你100次了哦~` |
| 中途被拒（已点上 >0） | `点赞中断了喵：<原因>\n（这次点上了 X 次）` |
| 第 1 轮就被拒 | `点赞失败了喵：<原因>\n（可能是今天赞的次数用完了，或者后端点不了非好友~）` |
| 中途超时（已点上 >0） | `已经点了 X 次，但最后一轮没等到后端回应，不确定成没成~` |
| 第 1 轮超时 | `点赞请求发出去了，但没等到后端回应，不确定成没成~` |

**验证**

桩 client 直跑 `like_user_loop()`，8 个用例全过：10 轮全成功→`total=100`、calls 全为 10；第 3 轮被拒→`total=20` 且只发 3 次；第 1 轮被拒→`total=0`；第 2 轮超时→停在第 1 轮且**不再往后发**；上限不是 batch 整数倍（25/10）→calls=`[10,10,5]`；`batch=0`、`max_total=0`→各被钳成 1；间隔只在轮与轮之间（3 轮 = 睡 2 次）。每次发出的动作都断言为 `{"action":"send_like","params":{"user_id":10001,"times":<本轮档位>}}`。

再把 `handlers._like_and_report()` 拿桩 client 端到端跑一遍，上表 6 条分支（点满 / 中途被拒 / 第 1 轮被拒 / 中途超时 / 第 1 轮超时 / 抛异常）逐字比对通过，并断言发的是 `send_group_msg` 且 `group_id` 正确。三个文件 `py_compile` 通过。

**局限没变**：上一节说的「后端回 ok 却没落地时这里看到的全是成功」，在连点下更明显——非好友会被一路点到上限 100（每次后端都回 ok），而对方依然收不到。这仍然只能靠那一次「非好友 vs 好友的返回对比」实测来判定。

# 第十批：按群开关「彩票」与「词云」（2026-09-14）

### 需求

在群 967257195 关闭「彩票」和「词云」，在群 619473451 开启这两项。

### 现状（为什么不是改个配置就行）

插件里原先**没有任何按群的功能开关**，只有全局 `scope` 一个维度：`main.py:587` 用它决定是否处理该群消息，`main.py:789/798` 把启动时那份 `scope` 直接交给两个每日任务遍历；`core/feature_guard.py` 的开关是全局的、不分群。而 `scope` 当时是 `[967257195]`，也就是说 **619473451 被完全忽略**（命令、采集、每日任务都不跑）。彩票本身是**一期全局开奖**（票池共享、票里带 `gid`），`scope` 只决定往哪些群发通知。

### 配置形状（`config.json`）

```json
"scope": [967257195, 619473451],
"group_features": {
  "967257195": {"lottery": false, "wordcloud": false},
  "619473451": {"lottery": true,  "wordcloud": true}
}
```

**默认开启**：没列进 `group_features` 的群、以及列了但没提到的功能键，一律视为开启——与历史行为一致（加进 `scope` 就是全开），不破坏其他部署。

### 改动

| 文件 | 改动 |
|---|---|
| `core/configq.py` | 新增 `group_feature(gid, name)` 与 `enabled_groups(name, gids=None)`；JSON 键必为字符串，查找先按 `str(gid)` 再兜底原值，`gid` 为 `None` 时按开启处理 |
| `main.py` | scope 检查后算 `lottery_on` / `wordcloud_on`；彩票计数与词云采集各加条件；四条彩票命令合并成一个 `elif text in (...)` 分支并先判开关；注册表分发处新增 `gfeature` 门 |
| `features/handlers.py` | `.词云` 的注册表条目加 `"gfeature": "wordcloud"`（命令与功能开关的绑定走注册表，以后给别的命令加按群开关也是改一行） |
| `features/wordcloud_gen.py` | 补 `import configq as cfg`；`daily_task()` 每轮开头 `targets = cfg.enabled_groups("wordcloud", gid_list)` |
| `features/lottery.py` | `_draw_once()` 开头筛一遍 `scope`；开奖通知的 `notify_groups` 建好后按开关再筛一次 |

面板未动（`web/web_api.py` 的词云接口仍按 `scope` 列群），这样管理员仍能在「词云管理」页手动给 967257195 生成图。

### 两个刻意的写法

- **词云 `daily_task()` 不覆盖 `gid_list` 本身**，而是筛进新的 `targets`。覆盖掉的话，以后把某个群重新开启，它再也回不到这个列表里（`while True` 只认最初传进来的那份）。
- **开奖通知要单独筛 `notify_groups`**：它是从票里的 `gid` 汇总的，不是从 `scope` 来的。只筛 `scope` 的话，关掉的群会从「票的来源」这条路径继续收到开奖通知。

### 副作用（已与用户确认）

把 619473451 加进 `scope` = 机器人**全面接入**该群，不只是彩票和词云。连带生效的还有违禁词检测与处罚（撤回 + 警告 + 禁言）、群管命令（禁言/解禁/踢人/全体禁言，管理员限定）、入群欢迎语（`main.py:765` 同样只看 scope）、漂流瓶、群语录采集、复读机、处罚记录等。

`lottery.count_message()` 是**按用户全局计数**（只按 uid、不分群），所以关掉 967257195 的彩票后，该群消息不再计入购票门槛——用户在那个群聊天不再攒彩票进度。

`config.json` 只在插件初始化时加载一次（`core/configq.py:13`，唯一调用点 `main.py:327`），**改完必须重载插件**才生效。

### 验证

- `py_compile` 五个改动文件通过。
- 配置 helper 9 项断言通过：两个群 `False/True`、未列出的群默认 `True`、未提到的功能键默认 `True`、`gid=None` 为 `True`、`enabled_groups("lottery", [两个群])` 只返回 `[619473451]`、省略 `gids` 时取 `scope`。
- `_draw_once()` 桩测试（`_load_state` / `draw` / `new_round` / `grant_prize` 全部打桩，避免碰真实 `data/`）：构造一期同时含 967257195 与 619473451 两张票，断言发往的群集合恰为 `{619473451}`，且开奖通知与新一期公告各一条。
- 词云 `daily_task()` 桩测试：断言实际处理的群为 `[619473451]`，且传入的 `gid_list` 未被就地覆盖。
- 注册表断言：`.词云` 条目的 `gfeature` 为 `wordcloud`。
- 真机待验：重载插件后，在 967257195 发 `.买彩票` 应回「本群未开启彩票功能」、发 `.词云` 应回「本群未开启「词云」功能」；在 619473451 两者应正常。


# 第十一批：8 个功能彻底搬出 qqbot（2026-09-15）

### 需求

「既然功能都独立成插件了，就不用在 qqbot 里保留了。」——把已经拆出去的 8 个功能，
在 qqbot 里的那份实现**彻底删掉**，同时把新插件和系统层 QQ 连接**全部打开**，
完成切换。

### 结果

| 文件 | 之前 | 之后 |
|---|---|---|
| `main.py` | 828 行 | **677 行** |
| `features/handlers.py` | 838 行 | **547 行** |
| `web/web_api.py` | 547 行 | **343 行** |
| 整个目录 | 20 MB | **936 KB** |

删掉的整文件：`features/lottery.py`、`features/wordcloud_gen.py`、
`features/wordcloud_test.py`、`external/libertybans_query.py`、
`external/libertybans_service.py`、`web/pages/{lottery,wordcloud,ban_query,ban_feedback}.py`。

删掉的资源/数据（均已随插件搬到新位置，逐个 `cmp` 过内容一致）：
`assets/zt.TTF`、`data/{hitokoto_all,lottery_msgcount,lottery_rewards,lottery_state,group_names,ban_feedback}.json`、
`data/wordcloud_data/`（17 个文件）。

从共享文件里摘掉的：13 个 handler 函数、7 个功能守卫注册、9 条指令注册表条目、
4 个页面注册、11 条后台路由、彩票的每日任务、词云的采集与生成、入群欢迎整块。

### 关键：拆完之后 8 个插件全是哑的（必须知道的坑）

各功能插件是按**群聊控制白名单**决定「本群跑不跑」的，而
`GroupControlManager.groups_of()` 在配置里没有这一段时返回 `[]`，
**空列表 = 处处不生效**。切换时没有任何一个插件写过 `group_control`，
所以照原样上线的话，8 个功能会**全部不响应**，而且不报任何错。

已按 qqbot 原来的行为把白名单种好（不是拍脑袋定的值）：

| 插件 | `group_control.groups` | 依据 |
|---|---|---|
| `qq_random` / `qq_hitokoto` / `qq_like` / `qq_ban_query` / `qq_ban_feedback` | `[967257195, 619473451]` | 原来 `qqbot.qqbot.scope` 就是这两个群 |
| `qq_wordcloud` / `qq_lottery` | `[619473451]` | 第十批里 967257195 的这两项是**单独关掉**的 |
| `qq_welcome` | `welcome.groups` 两个群都预置原文案 | 原来入群欢迎也只看 scope，两个群都发 |

并逐一断言过：迁移后 7 个功能的 `is_enabled()` 对这两个群、以及对第三个群
（应为 `False`）的返回值，与原行为逐格一致。

面板侧边栏会给每个功能生成「XXX群聊控制」页面，之后想改哪个群开哪个功能，
在那儿勾就行。

### 顺带清掉的死配置

`qqbot/config.json` 的 `qqbot` 段里，`group_features`、`welcome_message`、
`wordcloud`、`libertybans`、`lottery` 五项随功能搬走已无人读取，一并删除。
其中 **`libertybans` 还带着一份 LibertyBans 的 MySQL 口令**，现在只应存在于
`plugins/qq_ban_query/config.json`，多留一份是没必要的暴露面。

`main.py` 顶部 `sys.path` 里的 `"external"` 也去掉了（目录已不存在）。

> 留下的：`core/configq.py` 的 `group_feature()` / `enabled_groups()` 没删 ——
> 本插件已无调用点（彩票/词云都搬走了），但以后给群管/语录/漂流瓶做按群开关
> 可以直接复用这套注册表 `gfeature` 机制。

### 现在的架构

```
系统层 QQ 连接（config/qqbot.yaml，enabled: true，url = ws://192.168.2.90:3002）
  ├── qq_random  qq_hitokoto  qq_like
  ├── qq_ban_query → qq_ban_feedback（dependencies）
  ├── qq_welcome
  └── qq_wordcloud  qq_lottery

qqbot（自己另有一条连接）
  └── 违禁检测+处罚 · 复读机 · 群管 · 群语录 · 漂流瓶 · 帮助 · 系统状态
```

**同一个功能不会被处理两次** —— qqbot 的指令注册表里那 8 条已删干净，它只管剩下 7 项。
代价是当前有**两条**到 NapCat 的 WebSocket；等剩下 7 项也拆完，qqbot 这条就可以去掉。

`config/qqbot.yaml` 的 `scope` 留空（`[]` = 不限群）。这是有意的：**按群开关现在由
各插件自己的白名单管**，系统连接不必再过滤一遍，不然新加群时要改两处。

### 验证

- 全部 **313 项**测试通过：框架 120 · 功能插件 26 · 封禁 37 · 欢迎+VIP 39 ·
  词云 29 · 彩票 38 · QQ设置 18 · 面板端到端 6。
- 白名单语义单独断言 21 格（7 个功能 × 3 个群），与原行为逐格一致。
- 面板真启动：**10 个插件全部加载**（8 个新插件 + qqbot + quiz_system），无报错。

### 已知的坑（踩过）

端到端测试原本在 `try:` **之前**就把 `qqbot`/`quiz_system` 的 `use` 改成了 `false`，
中间任何一步抛异常，`finally` 里的还原就不会执行，配置会永久留在禁用状态 ——
实际发生过一次，表现成「qqbot 莫名其妙不在加载列表里」。已把所有会改文件的操作
全部挪进 `try`，并给 `finally` 加了 `proc is None` 保护。

### 部署注意

- 这次**不是纯代码同步**：`plugins/` 下新增 8 个插件、`config/qqbot.yaml`、
  8 份插件的 `use`/白名单都要一起过去。
- **避开每天 21:00 的开奖时间**重启面板。
- 重启后先看面板：10 个插件是否都加载、侧边栏有没有重复项；再在群里试几条
  命令（`.随机数`、`.一言`、`.买彩票`）确认有回复。
