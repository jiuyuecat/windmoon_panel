# qqbot 插件代码审查报告

日期：2026-08-27
范围：`windmoon\_panel/plugins/qqbot`
方法：分 4 个子代理并行审查（核心消息层 / 功能模块 / 检测与外部服务 / 后台 Web 层），本报告已去重合并。

> 运行模型前提：整个插件的 `on\_message` 和所有定时任务都跑在\*\*单一 asyncio 事件循环\*\*（一个守护线程）里。全项目只有 `handlers.py:76`（一言）用了 `asyncio.to\_thread` 卸载阻塞。这是下面多条问题的共同根源。Flask 后台接口则在\*\*另一个线程\*\*，与事件循环共享部分全局状态。

\---

## 一、最高优先（真实崩溃 / 系统性阻塞 / 安全）

### P1. 「无声处罚」崩溃：`sf\_result` 为 None 仍调用 `.get()`

`main.py:1070`、`main.py:1074`
智能检测未启用（`active\_mode="none"`，即最常见的纯违禁词列表配置）时 `\_sf\_check` 返回 `None`；若消息经 `elif forbidden` 子串命中，`triggered=True`，随后 `len(sf\_result.get('details', \[]))` → `AttributeError`。
后果：消息已撤回、处罚已记录，但**用户收不到任何警告/禁言提示**，且每次都计入功能错误，可能误触发「违禁检测」熔断。
改法：`n = len((sf\_result or {}).get('details', \[]))`，文本里用 `n`。（两处子代理均独立报告，确认度高）

### P2. `lottery.count\_message` 在 try/except 之外 → 重连风暴

`main.py:1040`
该调用在消息处理的 try（1042 起）之前。一旦它抛异常，会冒泡到 `\_recv\_loop` 通用 except → 连接断开重连。若某类消息可复现触发，则**每来一条就断线重连一次**，消息全丢。
改法：把 `count\_message` 移进 try，或单独 try 包裹。

### P3. 阻塞操作直接跑在事件循环里（系统性，多处）

一次卡顿会冻结整个 bot（收消息、心跳、WebSocket 全停）。按影响排序：

* **`wcg.save\_words` 每条非指令消息全量读 JSON + 合并 + 整文件写 + `fsync`**（`wordcloud\_gen.py:105-134`，调用点 `main.py:1101-1105`）。文件当天只增不减，越晚越大，开销 O(文件大小)。→ 内存累加 + 定时/批量落盘 + 卸线程。
* **LibertyBans DB 查询同步调用且无超时**（`query\_bans` 在 `handlers.py:495/530` 直接调用；`pymysql.connect` 无 `connect\_timeout/read\_timeout`，`libertybans\_query.py:99-110`）。DB 慢/不可达时阻塞数秒\~数分钟。→ 加超时 + `await asyncio.to\_thread(query\_bans, ...)`。
* **embedding 推理同步**（`\_bottle\_emb\_check` → `check` 在 `handlers.py:226` 同步调用；`embedding\_detector.py:84-105`）。首次还可能触发数百 MB 模型下载。→ 启动预热 + `to\_thread`。
* **jieba 分词每条消息**（`wordcloud\_gen.py:89`）、**词云渲染**螺旋布点（`generate\_wordcloud` 200-274，最坏数百万次迭代）、**sqlite 全部调用**（`quotes.py`，`insert\_quote` 约 20% 消息触发）。→ 一律 `to\_thread`。
* 每条消息还有 2\~3 次同步 JSON 读取（`\_load\_forbidden\_words` + `\_sf\_check` 内 `\_load\_sf\_config` 各一次，`main.py:1044/1046`）。→ 内存缓存 + mtime 校验。

### P4. 定时任务核心步骤未 try/except，单次异常永久停摆

* `lottery.py:559-652` `daily\_draw\_task`：`draw()`、`new\_round()`、`grant\_prize()` 均在保护外，抛异常即跳出 `while True`，**此后再也不开奖**直到重启。
* `wordcloud\_gen.py:277-297` `daily\_task`：`generate\_wordcloud` 在 try 外，渲染/保存异常即让每日词云永久停止。
改法：`while True` 循环体外层包 `try/except Exception: log; continue`，保证本轮失败不影响下一轮。

### P5. 违禁检测 fail-open：异常被吞并返回「未命中」

`embedding\_detector.py:104-105`（`except Exception: return False, \[]`）
模型加载失败/OOM/编码异常都被当成「内容干净」放行，且无日志。安全相关的静默失效。
改法：至少记日志；检测器异常时考虑保守回退（子串匹配）而非一律放行。

### P6. 后台 Web 安全三连

* **鉴权边界不明**：所有 `/qqbot\_api/\*` 含破坏性写操作（立即开奖发奖、预设中奖号、清空处罚、改 config、写 LLM Key…），代码自身无身份校验，完全依赖宿主 `register\_webpage` 是否强制管理员会话。**需你结合宿主框架核实**；若不强制，必须在闭包入口显式校验。
* **明文返回密钥**：`sf\_settings\_api` GET 把 `llm\_api\_key` 明文 `jsonify` 给前端（`main.py:528-533`）。→ GET 脱敏（返回 `has\_key` 或掩码），POST 空值表示不修改。
* **`bottles.json` 非原子写 + 与 bot 线程无锁并发**：`bottles\_api` 用 `open(path,'w')` 整文件覆盖（`main.py:406/429/443`），是全项目唯一破坏原子写规范的地方，同时 bot 线程也在写同一文件 → 损坏/丢更新。→ 改用 `storage.save\_data`（tmp+fsync+replace）+ 进程内 `threading.Lock`。

\---

## 二、中优先（健壮性 / 性能 / 内存 / 并发）

* **N+1 查询 + limit 9999**：`libertybans\_query.py:256/399` 每条记录单独查 operator 名，`query\_bans` limit=9999。历史多的玩家一条 `.封禁` 触发上千次串行 DB 往返。→ JOIN 或 `WHERE uuid IN(...)` 批量 + 调小默认 limit。
* **消息计数只写不读**：`lottery.py` `flush\_msg\_counts` 每 300s 写 `lottery\_msgcount.json`，但**无处读回**。重启丢当天进度，`msg\_threshold` 判定失效，且是每 300s 一次白费的 fsync。→ 启动时按日期载入，或删掉写入。
* **反刷屏字典无界增长**：`\_msg\_minute`/`\_msg\_recent`（`lottery.py:60-114`）换天不清理，随历史独立用户数单调增长（慢泄漏）。→ 换天一并清理。
* **开奖间隔不持久化 + 停机不补开**：`\_day\_counter` 是任务内局部变量，重启归零导致多天间隔节奏漂移。→ 把「上次开奖日期」写进 `lottery\_state.json`。
* **跨线程共享状态未加锁**：

  * `BotStatus.to\_dict()` 直接返回 `self.errors` 活列表引用（`bot\_status.py:74-91`），Flask 线程 jsonify 遍历时 asyncio 线程在 insert/clear → 偶发 `list changed size during iteration` 500。→ 加锁 + 返回副本。
  * `cfg.config = full\_cfg` 整体替换（`main.py:477`、`lottery.py`），而 `ws\_main` 已把 `qqbot\_config = cfg.config.get("qqbot")` 存进局部变量（`main.py:1003`）→ 此后配置写入不反映到该局部引用（scope/welcome/retry 陈旧）。→ 就地 `clear()+update()`，不整体替换。
  * `feature\_guard` 的 `error\_timestamps` 读写跨线程未全程加锁。
* **语录采集依赖复读机 import**：`import quotes as qmod` 只在 `if fg.is\_available("复读机")` 块内（`main.py:1082`），复读机禁用/熔断时第 1096 行 `qmod.insert\_quote` 抛 `NameError` 被吞 → **语录采集静默停止**。→ import 提到无条件位置。
* **quotes 每次操作新建连接 + 重跑 DDL**（`quotes.py:13-26`）：约 20% 消息触发，纯浪费。→ 启动建表一次 + 连接复用。
* **penalty / ban\_feedback 无界增长 + 每请求全量读改写**（`penalty.py:30-64`；`main.py:832-835` 一次性返回全部）。→ 加保留期/上限；大了迁 SQLite 分页。
* **脏参数直接 500**：多处 `int(request.args/payload...)` 在 try 外（如 `main.py:397-400/489/638/662`）。`?page=abc` 直接 500。→ 安全转换 + `page/per\_page` 上下界钳制。
* **保存设置时同步重建重型模型**：`sf\_settings\_api` POST 每次同步 `\_build\_emb\_instance()` 加载 bge 模型 + 全量重算向量（`main.py:548`）。→ 后台线程重建 + 加锁。

\---

## 三、低优先

* **scope 为空时私聊走群消息路径**：判据 `message\_type!="N"` 让私聊也进入，`gid=None`，`send\_group\_msg(None)` 失败被吞，持续产生错误记录（`main.py:1032-1038`）。→ 显式判定 `message\_type=="group"` 且 gid 非空。
* **`escHtml` 不转义引号**：属性上下文潜在存储型 XSS，尤其 bottles 的 `id` 可由 API 任意设置（`web\_pages.py:720-724`、`main.py:402`）。→ 转义 `"`/`'` 或用 `textContent`；服务端固定 id 格式。
* **embedding FP 反馈可能污染参考向量**：`direction=ref-query\*sim` 全量替换，近零范数时数值不稳定（`embedding\_detector.py:112-119`）。→ 小学习率增量更新 + `norm` 下限。
* **空违禁词命中一切**：`"" in text` 恒真（`embedding\_detector.py:92`）。→ 过滤空白词。
* **心跳任务重连时不取消**：`run\_forever` finally 只置 `ws=None` 不取消 `\_hb\_task`，多次重连累积并 ping 新连接（`ws\_client.py`）。当前 `heartbeat=None` 未启用，启用即泄漏。
* **`\_nickname\_cache` 无 TTL 淘汰**（`handlers.py:27/60`）：随总用户数轻微增长。
* **注释与实现不符**：`main.py:1094` 注释「5% 概率」实际 `< 0.20`（20%）。
* **`\_find\_cmd` 前缀匹配**：现有命令无冲突，但新增命令注意前缀包含关系，短命令建议 `exact`。
* `\_check\_simple\_history` 吞异常缓存 False（权限/瞬时错误被误判为视图不存在永久回退）；枚举强转 `PunishmentType(x)` 遇未知值让整批查询失败（`libertybans\_query.py:263/271/403/412`）。

\---

## 总体印象

工程底子不错：`storage.save\_data`、各 `\_save\_\*`、`penalty`、`feature\_guard.\_persist\_state`、`lottery.\_save\_json` 都用了 tmp+fsync+os.replace 原子写；前端文本基本走 `escHtml`；语录分页正确下推 SQLite；SQL 层用户输入参数化规范（核心风险不在注入）。得益于单线程事件循环，各模块 load-modify-save 之间没有 await，**内部没有数据竞争**——但这份「安全」是脆弱的：一旦为了性能把处理改成并发（`create\_task`），必须同步补上对 `\_repeater\_tracker`、bottles.json 等共享状态的锁。

真正的系统性风险集中在：**(1) 大量阻塞操作跑在事件循环里**（save\_words 每消息 fsync、DB 无超时同步查询、embedding/词云/jieba/sqlite），活跃群或 DB 慢时周期性冻结；**(2) 定时任务异常边界缺失**，一次偶发异常让开奖/词云永久停摆；**(3) 两处 fail-open 静默失效**（无声处罚崩溃、embedding 吞异常放行）；**(4) 后台 Web 的鉴权/密钥/bottles 原子写**。

建议修复顺序：P1（无声处罚，一行）→ P2（count\_message 移进 try）→ P4（定时任务加外层 try）→ P5（检测 fail-open 加日志/回退）→ P3（阻塞卸线程 + save\_words 批量化）→ P6（Web 安全）→ 中/低优先项。

