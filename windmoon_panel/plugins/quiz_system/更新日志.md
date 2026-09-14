# quiz\_system 插件更新日志

日期：2026-08-27
范围：`windmoon\_panel/plugins/quiz\_system`
涉及文件：`main.py`、`excel\_recorder.py`、`ws\_client.py`、`config.json`

\---

## 一、新增功能

### 1\. 答题忽略名单（`ignore\_qq`）

* 在 `config.json` 的 `quiz` 段新增 `ignore\_qq` 数组，写入的 QQ 私聊 bot 时**完全静默**，不触发答题、不回复。
* `main.py` 新增 `load\_ignore\_qq()`，每条私聊消息实时读取 `config.json`，改完名单**无需重启**即生效。
* 优先级最高：在触发判断之前就拦截返回。
* 本次已加入测试账号：`2411104127`、`1360675895`（管理团队测试用）。

### 2\. 收紧答题触发条件

* 新增 `is\_valid\_trigger()`。**新用户**首次私聊时，仅在以下任一条件才进入答题流程：

  1. 消息内容恰为 `开始答题`；
  2. 由**审核群发起的临时会话**（`sub\_type` 为 `group`/`group\_temp`，且来源群号匹配审核群）。
* 兜底：若后端未上报来源群号，则只要是群临时会话即放行，避免识别不到时无人能答题。
* 已在答题中 / 已等待开始 / 已通过的用户不受此门槛影响，流程照旧。
* 说明：已加好友的用户私聊为普通好友消息（`sub\_type=friend`，无群来源信息），无法按来源判断，故用 `开始答题` 作为显式入口。

\---

## 二、健壮性 / 性能优化

### 3\. 重启后回灌已通过名单

* 问题：`pass\_qq`/`users`/`pre\_qq` 均为内存状态，重启即清空；而入群审批依赖 `pass\_qq`，重启后已通过者申请入群会被漏批。
* 改动：`excel\_recorder.py` 新增 `get\_passed\_qqs()`，`main.py` 的 `init()` 启动时从 `答题记录.xlsx` 读回「是否通过==是」的 QQ 填入 `pass\_qq`。

### 4\. 单条消息异常不再拖垮连接

* 问题：`on\_message` 抛异常会被外层捕获并 `return`，导致接收循环结束 → 整条 WebSocket 连接重连。
* 改动：`ws\_client.py` 的 `\_recv\_loop` 在 `async for` 内层单独 try/except，单条消息出错只记日志并继续，连接不断。

### 5\. Excel 写入改为异步 + 加锁

* 问题：`finish()` 里同步 `recorder.record()` 会保存整个工作簿，阻塞唯一的事件循环；文件被占用时 `save` 抛异常还会断线。
* 改动：

  * `main.py` 用 `asyncio.to\_thread` 将写入丢到线程执行，并 `try` 掉保存失败（仅告警，不影响主流程）。
  * `excel\_recorder.py` 的 `record()` 加 `threading.Lock`，防止多线程并发写坏同一 workbook。

### 6\. 答题选项支持超过 A–D

* 问题：`build\_question` 能渲染 E、F… 选项，但解析硬编码 `"ABCD"`，5 个以上选项的 E+ 永远选不了。
* 改动：单选 / 多选解析的合法字母按当前题目选项数动态生成（`chr(65+i)`）。

\---

## 三、验证情况

* 三个文件均通过 `ast` 语法检查。
* `get\_passed\_qqs()` 实测从现有 `答题记录.xlsx` 正确读出 22 个已通过 QQ。
* 选项解析实测：6 选项时 E/F 可正常选中，`ADF` → `\[0, 3, 5]`。

## 四、暂未处理（备忘）

* `config.json` 的 `heartbeatInterval` 未被使用（`WSClient` 未传 `heartbeat`），掉线检测依赖重连、偏慢。
* 失败提示仍为「发送任意消息重新答题」，对好友入口不够准确（已确认暂不改）。
* `load\_ignore\_qq()` 每条私聊读一次配置文件，量小可忽略，如介意可按文件 mtime 缓存。

## 五、建议的回归测试

1. 测试号从审核群发起临时会话 → 应触发答题。
2. 已加好友的测试号私聊「开始答题」→ 应触发答题；发其它内容 → 应无反应。
3. 忽略名单中的账号私聊任意内容 → 应无反应。
4. 重启插件后，让一个此前已通过的账号申请入群 → 应被自动通过。

\---

# 2026-08-30 修复：审核群临时会话无法触发答题

涉及文件：`main.py`、`config.json`

## 问题

`is\_valid\_trigger()` 把临时会话的来源群号拿去和 `quiz.group` 比对，而 `quiz.group` 是**入群目标群**（主群 619473451），不是审核群。从审核群（967257195）发起的临时会话来源群号对不上，恒被判为不合法 → 只有发「开始答题」能进答题，符合报告的现象。

顺带两个隐患：

* `sender.group\_id or group\_id` 的 `or` 链在来源群号被上报成 `0` 时结果是 `0` 而不是 `None`，原来的「`src is None` 就放行」兜底不生效，直接落到比对分支被拒。
* 未命中触发条件只记 `debug` 日志，而线上日志是 INFO 级，排查时看不到任何线索。

## 改动

* `config.json` 的 `quiz` 段新增 `review\_group`（审核群群号，当前 `\[954712330]`），与 `group`（入群目标群）区分开。可写单个群号，也可写列表放行多个群。
* 新增 `load\_review\_group()`：每条私聊实时读取 `config.json` 返回群号集合，改完群号**无需重启**即生效（与 `load\_ignore\_qq()` 一致）；未配置 `review\_group` 时回退到 `quiz.group`，兼容旧配置。
* `is\_valid\_trigger()` 改为判断来源群号是否落在 `review\_group` 集合内，签名去掉用不到的 `group\_id` 参数。来源群号未上报 / 为 `0` / 非数字时**不放行**（`int(None)` 抛 `TypeError` 落进 `except`），不再盲目兜底。
* 未命中触发条件的日志提升到 INFO，并打出 `sub\_type`、来源群号、当前审核群号，便于一眼看出是哪个字段没对上。实测这条日志直接暴露了审核群真实群号是 `954712330`（不是 qqbot `scope` 里的 `967257195`）。

## 行为变化（注意）

主群发起的临时会话**不再**触发答题（原先因为比对的就是主群号而可以）。需要额外放行别的群时，往 `review\_group` 列表里加群号即可，不用改代码。

## 验证

* `main.py`、`config.json` 通过语法检查。
* 从源码抽出 `load\_review\_group()` / `is\_valid\_trigger()` 实测 10 组用例全通过：审核群 `954712330` 的临时会话（`sender.group\_id`、顶层 `group\_id`、`group\_temp`、字符串群号）放行；主群 / `967257195` / 无来源群号 / 来源群号为 0 / 好友私聊随便发 → 拒绝；好友私聊发「开始答题」→ 放行。
* `review\_group` 写单个群号、列表、字符串、以及整个键缺失（回退到 `quiz.group`）四种形态均正确解析。



---

# 2026-09-15 迁移：不再自带 WebSocket，改用面板系统层的 QQ 连接

## 问题

面板仪表盘上那张「QQ 连接」卡片改的是系统层配置 `config/qqbot.yaml`，
但本插件一直连的是自己 `config.json` 里的 `quiz.url`（`ws://127.0.0.1:3002`）。
结果就是：日志里每 2 秒刷一条
`WebSocket错误: [Errno 111] Connect call failed ('127.0.0.1', 3002)`，
而仪表盘上怎么改都「没反应」—— 因为那两处地址根本不是一个地方。

同一个 NapCat 地址散在三处（系统层 / qqbot / 本插件），改一个漏两个。

## 改动

本插件不再自己连 QQ，收发全走系统层那条共享连接。

| 原来 | 现在 |
|---|---|
| `init()` 注册页面；`main()` 起线程跑 `ws_main()` | 全在 `init()` 里注册两个事件监听器，`main()` 空壳 |
| 自带 `ws_client.py` + `config.json` 里的 `url`/`token`/`retryDelay` | 删掉，连接归系统层 |
| `data["post_type"] == "message" and message_type == "private"` 自己筛 | 监听 `qq.private_message`（系统层已筛好并规范化） |
| `data["post_type"] == "request" and request_type == "group"` 自己筛 | 监听 `qq.group_request` |
| `client.send(send_msg(uid, msg))` | `await _core.qq.send_private_msg(uid, msg)` |
| `client.send(approve_request(flag))` | `await _core.qq.set_group_add_request(flag, True)` |

为此给系统层补了三样东西（在 `core/qq_connection.py` 和 `api/qq_api.py` 里）：
`qq.private_message` 广播、`qq.group_request` 广播、`set_group_add_request` 出站方法。

**监听器必须注册在 `init()` 里**，不能放 `main()`：`core_api.on()` 靠
`current_plugin()` 给监听器打插件归属标记，而那个上下文只在 loader 的
`loading_plugin(...)` 里有效。放别处的话卸载时摘不掉，热重载之后每条私聊会被处理两遍。

### 顺带删掉的东西

* `ws_client.py`（整个文件）
* `requirements.txt` 里的 `websockets`（`openpyxl` 保留）
* 文件末尾的 `if __name__ == "__main__":` 自测块 —— 自从顶部改成
  `from .excel_recorder import ...` 这行相对导入，`python main.py` 必然
  ImportError，那段早就跑不起来了
* `send_msg()` / `approve_request()` / `reject_request()` 三个载荷构造器，
  其中 `reject_request` 是**死代码**（全文件只有定义没有调用）

`config.json` 的 `quiz` 段删掉 `url` / `token` / `retry` / `retryDelay` /
`heartbeatInterval`，保留 `group` / `review_group` / `question_count` /
`pass_score` / `ignore_qq`。

### 一处行为微调（好的方向）

`question_count` / `pass_score` / `group` 原本是**连接时读一次**的局部量，
现在改成用的时候现读配置 —— 后台页改了配置不用重连就生效。

## 验证

新增 `dev/tests/wmp_quiz_migrate_test.py`，**35 项全过**。它不走旁路：
把原始 OneBot 报文喂进 `QQConnection._dispatch()`，经事件总线到插件监听器，
再把出站动作记下来。覆盖：

* 框架层：两条新广播的字段完整性；`raw_message` 缺失时回落到 `message` 数组段；
  `scope` 对 `group_request` 生效、对 `private_message` 不生效；
  `set_group_add_request` 载荷形状（`type` 必须是 `"add"`）
* 插件层：真加载插件 → 私聊「开始答题」→ 答完一整轮 → 断言 `pass_qq` 进人、
  发了通过语；已通过的人申请入群被自动放行、未通过的不会；别的群 / `sub_type=invite`
  的申请不管；卸载后彻底不再响应；`main()` 不再起线程

**测试不碰真实数据**：`get_recorder()` 换成桩（否则 `finish()` 会把测试用的假用户
写进真的 `答题记录.xlsx`），`get_passed_qqs()` 同样换桩。已用 md5 验证跑测试前后
`答题记录.xlsx` 一个字节都没变。

全量回归：9 个测试文件共 **348 项**通过。

## 部署注意

* 迁移后本插件走的是**系统层那条连接**，也就是仪表盘里配的地址。
  确认一下 `config/qqbot.yaml` 指向的 NapCat 和原来 `quiz.url` 指的是同一个
  （服务器上通常都是本机同一个 NapCat，那就没区别）。
* **如果以后给 `config/qqbot.yaml` 设了 `scope`（现在是空的 `[]`）**，必须把
  入群目标群 `619473451` 列进去 —— 否则 `qq.group_request` 不会被广播，
  入群审批会**静默失效**（请求根本没送到插件，也不报错）。
* 重启面板后确认日志里不再有 `Connect call failed ('127.0.0.1', 3002)`。
