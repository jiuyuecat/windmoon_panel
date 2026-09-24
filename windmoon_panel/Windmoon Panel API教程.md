# Windmoon Panel 插件开发文档

> 本文档适用于 \\\*\\\*Windmoon Panel Next-Gen\\\*\\\* 版本（2026/05 重构版）。
> 如果你在使用旧版本，部分功能可能不可用。

\---

## 目录

1. [快速开始](#1-快速开始)
2. [插件目录结构](#2-插件目录结构)
3. [config.json 完整参考](#3-configjson-完整参考)
4. [主程序文件 (main.py)](#4-主程序文件-mainpy)
5. [标准 API (MainAppAPI)](#5-标准-api-mainappapi)
6. [核心 API (CoreAPI)](#6-核心-api-coreapi)
7. [插件生命周期与依赖](#7-插件生命周期与依赖)
8. [高级功能](#8-高级功能)
9. [常见问题](#9-常见问题)
10. [系统层：事件、QQ 与异步任务](#10-系统层事件qq-与异步任务)

\---

## 1\. 快速开始

### 1.1 最简单的插件

在 `plugins/` 目录下创建文件夹 `hello\\\_plugin/`，包含两个文件：

```
plugins/
  hello\\\_plugin/
    ├── config.json
    └── main.py
```

**config.json**

```json
{
  "main": {
    "name": "hello\\\_plugin",
    "main\\\_file": "main",
    "init\\\_def": "init",
    "main\\\_def": "main",
    "description": "我的第一个插件",
    "use": true
  }
}
```

**main.py**

```python
def init(api, core\\\_api):
    api.show\\\_log("Hello 插件初始化完成！")

def main(api, core\\\_api):
    api.register\\\_sidebar("Hello", "fa-hand-wave", "hello\\\_page")
    api.register\\\_AJAX\\\_webpage("<p>Hello, Windmoon!</p>", "hello\\\_page")
```

启动面板后，侧边栏会多出一个 **Hello** 菜单。

\---

## 2\. 插件目录结构

```
插件文件夹（目录名任意，建议与插件名一致）
  ├── config.json          # 插件配置文件（必需）
  ├── main.py              # 主程序文件（必需，名称与 config.json 一致）
  ├── utils.py             # 辅助模块（可选）
  ├── static/              # 静态文件（可选）
  └── templates/           # 模板文件（可选）
```

> 只有 `config.json` 和主文件（默认 `main.py`）是必需的，其余文件可选。

\---

## 3\. config.json 完整参考

`config.json` 是插件的身份证，面板通过它识别和加载插件。

```json
{
  "main": {
    "name": "插件名称",
    "main\\\_file": "主文件名（不带 .py 后缀）",
    "init\\\_def": "初始化函数名",
    "main\\\_def": "主函数名",
    "description": "插件描述",
    "use": true,
    "load\\\_level": 2,
    "version": "1.0.0",
    "author": "作者名",
    "priority": 0,
    "dependencies": \\\["依赖插件A", "依赖插件B"],
    "lazy": false
  }
}
```

### 字段说明

|字段|类型|必需|默认值|说明|
|-|-|-|-|-|
|`name`|string|是|-|插件唯一名称，建议英文小写+下划线|
|`main\\\_file`|string|是|`main`|主文件名（不含后缀）|
|`init\\\_def`|string|否|`null`|初始化函数名|
|`main\\\_def`|string|否|`null`|主函数名|
|`description`|string|否|`""`|插件描述|
|`use`|bool|否|`true`|是否启用该插件|
|`load\\\_level`|int|否|`2`|加载层级：`1`=库类(Lib)，`2`=普通插件(Plug)|
|`version`|string|否|`"1.0.0"`|版本号|
|`author`|string|否|`""`|作者|
|`priority`|int|否|`0`|同层级加载优先级，数值越小越先加载|
|`dependencies`|list|否|`\\\[]`|依赖的其他插件名称列表（见下方依赖说明）|
|`lazy`|bool|否|`false`|是否为懒加载（见下方懒加载说明）|

### load\_level 说明

* `1` — **库类插件 (Library)**：先加载，提供公共功能给其他插件使用
* `2` — **普通插件 (Plugin)**：后加载，通常是具体功能模块

加载顺序：`Lib(1)` → `Plugin(2)`，同层级按 `priority` 从小到大排序。

\---

## 4\. 主程序文件 (main.py)

### 4.1 基础模板

```python
# main.py

def init(api, core\\\_api):
    """
    初始化函数（可选）
    插件加载时会首先调用此函数。
    适合做一些准备工作：创建目录、初始化数据库连接等。
    """
    api.show\\\_log(f"{api.get\\\_app\\\_info()\\\['name']} - 插件初始化")


def main(api, core\\\_api):
    """
    主函数（可选）
    初始化完成后调用此函数。
    适合注册页面、侧边栏、事件监听等。
    """
    pass


def unload():
    """
    卸载钩子（可选，Next-Gen 新增）
    插件被卸载/重载时调用。
    适合清理资源：关闭连接、删除临时文件等。
    """
    pass
```

### 4.2 参数说明

|参数|类型|必需|说明|
|-|-|-|-|
|`api`|`MainAppAPI`|是|标准 API，提供页面注册、侧边栏等功能|
|`core\\\_api`|`CoreAPI`|否|核心 API，提供底层控制。可以只接收 `api`|

> \\\*\\\*注意\\\*\\\*：如果只接收一个参数，必须命名为 `api`。参数顺序不能反。

### 4.3 只使用标准 API 的写法

```python
def init(api):
    api.show\\\_log("仅使用标准API")

def main(api):
    api.register\\\_sidebar("简单插件", "fa-star", "simple\\\_page")
```

\---

## 5\. 标准 API (MainAppAPI)

标准 API 提供插件开发中最常用的功能。不需要 `core\\\_api` 权限即可使用。

### 5.1 页面注册

#### `register\\\_webpage(page, endpoint, methods=\\\['GET', 'POST'])`

注册一个独立页面（**不会**加入侧边栏）。

```python
def my\\\_page():
    return "<h1>自定义页面</h1>"

api.register\\\_webpage(my\\\_page, "/my-page")
# 或指定请求方式
api.register\\\_webpage(my\\\_api, "/api/data", methods=\\\["POST"])
```

|参数|类型|说明|
|-|-|-|
|`page`|function|页面处理函数，返回 HTML/字符串|
|`endpoint`|string|URL 路径，如 `/my-page`|
|`methods`|list|允许的 HTTP 方法|

\---

#### `register\\\_AJAX\\\_webpage(page, name)`

注册 AJAX 页面（可与侧边栏联动，嵌入主模板）。

```python
html = """
<div>
    <h2>我的页面</h2>
    <p>这是通过 AJAX 加载的内容</p>
</div>
"""
api.register\\\_AJAX\\\_webpage(html, "my\\\_ajax\\\_page")
```

|参数|类型|说明|
|-|-|-|
|`page`|string|HTML 源码字符串|
|`name`|string|页面标识名，用于 `register\\\_sidebar` 的 `page\\\_name`|

\---

### 5.2 侧边栏管理

#### `register\\\_sidebar(name, icon, page\\\_name)`

注册侧边栏菜单项。

```python
api.register\\\_sidebar("用户管理", "fa-users", "user\\\_page")
api.register\\\_sidebar("系统设置", "fa-cog", "settings\\\_page")
```

|参数|类型|说明|
|-|-|-|
|`name`|string|显示名称|
|`icon`|string|Font Awesome 图标名，如 `fa-tachometer`|
|`page\\\_name`|string|对应的 AJAX 页面名称|

\---

#### `set\\\_sidebar\\\_data(name, icon=None, page=None)`

修改侧边栏数据（不改名）。

```python
api.set\\\_sidebar\\\_data("用户管理", icon="fa-user-shield", page="admin\\\_user\\\_page")
```

\---

#### `rename\\\_sidebar(name, new\\\_name)`

重命名侧边栏。

```python
api.rename\\\_sidebar("用户管理", "用户中心")
```

\---

#### `remove\\\_sidebar(name)`

删除侧边栏。

```python
api.remove\\\_sidebar("测试菜单")
```

\---

#### `set\\\_sidebar\\\_position(name, position)`

调整侧边栏位置（0 为第一个）。

```python
api.set\\\_sidebar\\\_position("系统设置", 0)  # 移到最前面
```

\---

\---

### 5.3 日志与信息

#### `show\\\_log(message, message\\\_level="info")`

输出日志到控制台。

```python
api.show\\\_log("一切正常", "info")
api.show\\\_log("警告信息", "warning")
api.show\\\_log("错误！", "error")
```

日志级别：`debug`, `info`, `warning`, `error`, `critical`

\---

#### `get\\\_Logger()`

获取 Python `Logger` 对象（用于更精细的日志控制）。

```python
log = api.get\\\_Logger()
log.debug("调试信息: %s", some\\\_var)
```

\---

#### `get\\\_app\\\_info()`

获取面板信息。

```python
info = api.get\\\_app\\\_info()
# 返回: {"name": "windmoon panel", "version": "1.0.0", "author": "xiaoliang"}
```

\---

## 6\. 核心 API (CoreAPI)

核心 API 提供对 Flask 底层、系统资源的控制能力。需要谨慎使用。

### 6.1 全局配置

#### `set\\\_global\\\_config(key, value)` / `get\\\_global\\\_config(key, default=None)`

跨插件共享数据。

```python
core\\\_api.set\\\_global\\\_config("db\\\_connection", conn)
conn = core\\\_api.get\\\_global\\\_config("db\\\_connection")
```

\---

### 6.2 事件系统

事件系统已迁到 [第 10 章](#10-系统层事件qq-与异步任务)，这里只留一句结论：

```python
# 订阅
@core_api.on("qq.group_message")
async def on_group_message(ev):
    if ev.text == ".你好":
        await core_api.qq.send_group_msg(ev.gid, "你好呀~")

# 广播（必须 await）
await core_api.emit("my_plugin.something_happened", foo=1)
```

> ⚠️ **v3.0.0 及更早的教程在这里写过一对 `register_event_listener` /
> `trigger_event` 接口。那一对已在 v3.1.0 删除，不要再用。**
>
> 删它的原因不是「过时」，是它**从来就是个空壳**：有定义、有文档、有示例，
> 但全代码库**零调用** —— 没有任何地方触发过任何事件，也没有任何插件注册过
> 监听器。教程里唯一承诺过的 `panel_ready` 也从未被触发过，照文档写插件的人
> 根本收不到。
>
> 更关键的是它**不支持 async 监听器**：同步 `for` 循环直接调用 `async def`，
> 只会拿到一个没被 await 的协程对象，函数体不执行 —— 不报错、不崩溃，插件
> 静默装死。留着它，将来照老教程写插件的人就会踩这个坑。
>
> `on()` / `emit()` 是它的完整超集：async 监听器、优先级、`ev.stop()` 拦截、
> 按插件归属自动注销。

### 6.3 系统资源

#### `get\\\_system\\\_resources()`

获取 CPU、内存、磁盘使用信息。

```python
res = core\\\_api.get\\\_system\\\_resources()
# 返回:
# {
#   "platform": "Linux",
#   "cpu\\\_percent": 15.2,
#   "memory\\\_percent": 42.0,
#   "disk\\\_percent": 68.5,
#   "plugins\\\_loaded": 3
# }
```

\---

### 6.4 Flask 底层控制

#### `add\\\_middleware(middleware\\\_func)`

添加 Flask 中间件。

```python
def log\\\_request():
    core\\\_api.show\\\_log(f"收到请求: {flask.request.path}")

core\\\_api.add\\\_middleware(log\\\_request)
```

\---

#### `modify\\\_routing(rule, endpoint, view\\\_func, methods=\\\['GET'])`

动态修改路由（危险操作）。

```python
def new\\\_handler():
    return "新路由"

core\\\_api.modify\\\_routing("/new-path", "new\\\_endpoint", new\\\_handler)
```

\---

#### `get\\\_flask\\\_app()`

直接获取 Flask 应用实例。

```python
app = core\\\_api.get\\\_flask\\\_app()
```

\---

#### `set\\\_error\\\_handler(error\\\_code, handler\\\_func)`

设置错误处理器。

```python
def handle\\\_404(error):
    return "页面不存在", 404

core\\\_api.set\\\_error\\\_handler(404, handle\\\_404)
```

\---

### 6.5 系统命令

#### `execute\\\_system\\\_command(command)` ⚠️ 危险

执行系统命令。**请确保命令安全！**

```python
result = core\\\_api.execute\\\_system\\\_command("ls -la")
# 返回: {"returncode": 0, "stdout": "...", "stderr": ""}
```

\---

## 7\. 插件生命周期与依赖

### 7.1 完整的生命周期

```
扫描(config.json) → 解析依赖 → 加载(导入模块) → 初始化(init) → 主函数(main) → 运行中 → 卸载(unload)
```

### 7.2 依赖管理

在 `config.json` 中声明依赖：

```json
{
  "main": {
    "name": "user\\\_center",
    "dependencies": \\\["database\\\_lib", "auth\\\_lib"],
    "load\\\_level": 2
  }
}
```

规则：

* 被依赖的插件必须先加载成功，依赖插件才能加载。
* 如果依赖不存在，会输出警告但仍尝试加载（可能失败）。
* 如果存在**循环依赖**（A→B→C→A），系统会自动检测并跳过相关插件。
* 支持跨层级依赖：普通插件可以依赖库类插件。

### 7.3 懒加载 (Lazy Loading)

在 `config.json` 中设置 `"lazy": true`：

```json
{
  "main": {
    "name": "heavy\\\_plugin",
    "lazy": true
  }
}
```

行为：

* 启动时只导入模块，**不执行** `init` 和 `main`。
* 需要时通过外部触发 `plugin\\\_controller.lazy\\\_load("heavy\\\_plugin")` 执行。
* 适合重型插件或不常用功能，减少启动时间。

\---

## 8\. 高级功能

### 8.1 热重载 (Hot Reload)

支持运行时重新加载插件，无需重启面板。

```python
# 在另一个插件或主程序中调用
controller.reload_plugin("my_plugin")
```

行为：

1. 卸载原插件（调用 `unload()`）
2. 重新扫描配置文件
3. 重新加载模块
4. 执行 `init` 和 `main`

面板上的入口在 **仪表盘 → 已加载插件 → 齿轮菜单**，有「重载」和「级联重载」两项。
插件卡片上会标出「被 X、Y 依赖」，确认框里也会写明会连带重载哪些插件。

#### 级联重载

如果插件 A 依赖插件 B，重载 B 时**必须**把 A 也一起重载 —— 否则 A 手里还攥着已被
卸载的旧模块的函数对象，会出现「重载了却还是老行为」这种极难排查的问题。

```python
controller.reload_plugin("database_lib", cascade=True)   # 默认就是 True
```

- `cascade=True`（默认）：连带重载**全部**依赖它的插件，**含间接依赖**
  （C→B→A，重载 A 时 C 也会一起重来）。
- `cascade=False`：只重载它自己。**若确有插件依赖它，会被拒绝**并记 error ——
  与其留下拿着旧模块的依赖方，不如明确报错。

> ⚠️ **v3.1.0 之前这个功能是坏的。** `reload_plugin` 第一步调 `unload_plugin`，
> 而卸载在「有插件依赖它」时会拒绝，于是级联那段分支**永远执行不到** ——
> `cascade=True` 实际是个空操作。现在改为先把依赖链按「最下游优先」整体卸掉、
> 再按「最上游优先」装回来。

### 8.2 单插件卸载

```python
controller.unload\\\_plugin("my\\\_plugin")
```

> 如果有其他插件依赖它，会拒绝卸载并提示依赖列表。

### 8.3 单插件加载

```python
# 手动加载一个已扫描但未加载的插件
controller.load\\\_plugin("my\\\_plugin")
```

### 8.4 获取插件状态

```python
# 获取所有插件状态
status = controller.get\\\_plugin\\\_status()
# {"plugin\\\_a": {"loaded": true, "initialized": true, ...}, ...}

# 获取单个插件
p = controller.get\\\_plugin("my\\\_plugin")
```

\---

## 9\. 常见问题

### Q1: 插件加载后页面 404？

* 检查 `register\\\_webpage` 的 `endpoint` 是否正确
* AJAX 页面需要先 `register\\\_AJAX\\\_webpage` 再 `register\\\_sidebar`

### Q2: 依赖插件未加载？

* 检查 `dependencies` 列表中的名称是否和被依赖插件的 `name` 完全一致（区分大小写）
* 被依赖插件的 `use` 不能为 `false`

### Q3: 修改插件代码后未生效？

* 普通修改需要重启面板
* 或使用热重载：`controller.reload\\\_plugin("你的插件名")`

### Q4: `core\\\_api` 和 `api` 的区别？

|对比|`api` (MainAppAPI)|`core\\\_api` (CoreAPI)|
|-|-|-|
|权限|普通|底层/系统级|
|功能|页面、侧边栏、日志|路由、中间件、系统命令、全局配置|
|风险|低|高（可修改路由、执行系统命令）|
|是否可省略|否|是|

### Q5: 如何查看插件加载日志？

启动面板时的控制台输出，或查看 `logs/` 目录下的日志文件。

\---

## 10\. 系统层：事件、QQ 与异步任务

这一章是 v3.1.0 新增的。它把三件原本每个插件都要自己造一遍的东西提到了面板系统层：

| 组件 | 位置 | 作用 |
|---|---|---|
| 异步运行时 | `core/async_runtime.py` | 面板共用的**一个**事件循环 |
| 事件总线 | `core/event_bus.py` | 系统层 → 插件的事件分发 |
| QQ 连接 | `core/qq_connection.py` | OneBot 11 连接，所有插件共用 |

在此之前，`plugins/qqbot` 和 `plugins/quiz_system` 各自起了一条线程、一个事件循环、
一套 WebSocket 客户端，连着**同一个** NapCat。现在这些统一由系统层提供。

\---

### 10.1 事件系统（新）

#### `core_api.on(event_name, listener=None, priority=100, owner=None)`

订阅事件。可以当装饰器用：

```python
@core_api.on("qq.group_message")
async def on_group_message(ev):
    if ev.text == ".你好":
        await core_api.qq.send_group_msg(ev.gid, "你好呀~")
```

也可以直接传函数：

```python
core_api.on("qq.group_message", on_group_message, priority=50)
```

| 参数 | 说明 |
|---|---|
| `priority` | 数值**越小越先执行**。系统层用 0，普通插件用默认 100，拦截器（违禁词检测这类）建议 50 |
| `owner` | 归属插件名。**默认自动填**当前正在加载的插件，插件卸载时会自动摘除它注册的全部监听器 |

#### `async core_api.emit(event_name, **data)`

广播事件，返回事件对象。**必须 await。**

#### 事件对象 `Event`

| 成员 | 说明 |
|---|---|
| `ev.<字段名>` | 直接按名取数据，如 `ev.gid`、`ev.text` |
| `ev.data` | 完整的字典 |
| `ev.name` | 事件名 |
| `ev.is_command(".封禁")` | 这条消息是不是该命令（见下） |
| `ev.stop()` | **拦截后续（优先级更低的）监听器** |
| `ev.stopped` | 是否已被拦截 |
| `ev.handled_by` | 已执行过的监听器归属，排查用 |

#### 判断命令用 `ev.is_command()`，不要用 `ev.cmd ==`

`ev.cmd` 是**整条消息**的大写形式，不是命令名：

```python
# ❌ 错：带参数的命令永远匹配不上
#    ".封禁 is_xiaoliang" 的 cmd 是 ".封禁 IS_XIAOLIANG"，不等于 ".封禁"
@core_api.on("qq.group_message")
async def on_msg(ev):
    if ev.cmd != ".封禁":
        return

# ✅ 对
@core_api.on("qq.group_message")
async def on_msg(ev):
    if not ev.is_command(".封禁"):
        return
```

`is_command()` 比较的是消息的**第一个词**，所以 `.封禁 玩家名` 认、`.封禁abc` 不认；
大小写不敏感。

> ⚠️ 这个坑很隐蔽：只测 `.封禁`（不带参数）时 `ev.cmd == ".封禁"` 恰好成立，
> 看起来是对的 —— 只有带参数发才会暴露。拆插件时真的踩了这一次。

`stop()` 是「违禁词检测命中后拦掉复读机、语录采集、指令分发」所需的语义。
注意它只拦得住在你**之后**执行的监听器，所以拦截器要给自己一个靠前的 `priority`。

#### 三条保证

1. **`async` 监听器真的会被 await** —— 这是新接口存在的首要理由。
2. **一个监听器抛错不影响其他监听器** —— 只记日志，继续派发。否则一个插件的 bug
   会把整条消息链上所有插件一起打断。
3. **串行、按优先级** —— 不并发，因为并发就丢了上面的拦截语义。代价见 10.4 的
   「回调里不许有重活」。

#### `core_api.off(event_name, listener=None, owner=None)`

退订，返回摘掉的个数。插件卸载时框架会自动按 `owner` 清理，一般不用手动调。

\---

### 10.2 QQ 接口

接口分成两个对象，**方法名完全一致**，但用在不同的地方：

| 对象 | 用在哪 | 调用方式 |
|---|---|---|
| `core_api.qq` | 事件回调里（跑在系统异步循环上） | `await core_api.qq.send_group_msg(...)` |
| `core_api.qq_sync` | Flask 请求线程、插件的同步 `init()` | `core_api.qq_sync.send_group_msg(...)` |

> ⚠️ **千万别在事件回调里用 `qq_sync`** —— 那会同步等待你自己正在跑的那个循环，
> 直接死锁。真用错了会抛错而不是卡住，但还是别用错。

#### 出站方法

```python
await core_api.qq.send_group_msg(gid, message)                  # 发群消息（不等响应）
await core_api.qq.send_group_msg_and_wait(gid, message, timeout=5.0)  # 等响应，超时返回 None
await core_api.qq.send_private_msg(uid, message)
await core_api.qq.delete_msg(message_id)
await core_api.qq.send_like(uid, times=1)                       # times 自动钳到 1..10
await core_api.qq.set_group_ban(gid, uid, duration=600)         # duration 秒
await core_api.qq.set_group_whole_ban(gid, enable=True)
await core_api.qq.kick(gid, uid, reject_add_request=False)
await core_api.qq.set_group_add_request(flag, approve=True, reason="")  # 同意/拒绝入群；flag 来自 qq.group_request
await core_api.qq.get_group_list()                              # -> list[dict]
await core_api.qq.get_group_member_info(gid, uid)               # -> dict | None
await core_api.qq.get_group_info(gid)                           # -> dict | None
await core_api.qq.get_login_info()                              # -> dict | None
```

#### 状态

```python
core_api.qq.is_connected()          # 同步，两侧都能调
core_api.qq.in_scope(gid)           # 该群是否在连接层作用域内
core_api.qq.status()                # {"connected": ..., "uri": ..., "last_error": ...}
```

#### 未连接时怎么办

**明确失败，不静默排队。** 调出站接口会抛 `QQNotConnected`。想做「连不上就先跳过」
的插件自己先判断：

```python
if core_api.qq.is_connected():
    await core_api.qq.send_group_msg(gid, "...")
```

> `plugins/qqbot/core/utils.py` 里有一套同源的 action 构造和点赞重试，那份暂时保留，
> 等 qqbot 迁移过来后再删。

#### 系统广播的 QQ 事件

| 事件名 | 字段 | 何时触发 |
|---|---|---|
| `qq.connected` | `conn` | 连接建立 / 重连成功。**每次重连都会再触发**，监听器要保证幂等 |
| `qq.disconnected` | `conn` | 连接断开 |
| `qq.group_message` | `gid` `uid` `raw` `text` `cmd` `message_id` `sender` `data` `conn` | 收到群消息（已按作用域过滤） |
| `qq.private_message` | `uid` `raw` `text` `cmd` `sub_type` `message_id` `sender` `data` `conn` | 收到私聊消息（**不按作用域过滤**） |
| `qq.group_increase` | `gid` `uid` `data` `conn` | 群成员增加 |
| `qq.group_request` | `gid` `uid` `sub_type` `comment` `flag` `data` `conn` | 有人申请入群（`sub_type=add` 才是申请加群；用 `flag` 配合 `set_group_add_request` 审批） |
| `qq.raw` | `data` `conn` | 所有原始事件，未过滤，调试用 |

`raw` 是原始文本，`text` 是 `raw.strip()`，`cmd` 是 `text.upper()`（现有插件都按大写
匹配命令，用它省得每个插件各写一遍 `.upper()`）。

**作用域（`scope`）只作用于带群号的三种事件**：`group_message`、`group_increase`、
`group_request`。私聊没有群号可筛，`private_message` 一律放行，收不收由插件自己判断
（比如 `plugins/quiz_system` 只认 `sub_type` 为 `group`/`group_temp` 且来源群在
审核群名单里的私聊，或者内容恰为「开始答题」的）。

> ⚠️ 因此有一条约束：`config/qqbot.yaml` 里的 `scope` **非空**时，凡是要用到入群审批
> 的目标群**必须列在里面**，否则 `qq.group_request` 根本不会广播出来，而且不报错。
> `scope: []`（默认）表示不限，不受影响。

`qq.connected` 在**接收循环已经跑起来之后**才广播，所以在它里面调
`send_group_msg_and_wait` / `get_group_list` 这类要响应的接口是安全的。

\---

### 10.3 异步任务

插件的 `init()` 是**同步调用**的，自己没有事件循环。需要后台工作就用这几个接口，
它们会投递到系统循环上执行：

#### `core_api.run_task(coro, what="插件任务")`

跑一个协程，不等结果。用于常驻循环、一次性后台工作。

```python
async def my_loop():
    while True:
        await asyncio.sleep(60)
        ...

core_api.run_task(my_loop())
```

协程里抛的异常会**记进日志**（不记的话会被静默吞掉，表现为「任务莫名停了」）。

> ⚠️ **一次性任务正常返回 = 一条 WARNING。** 框架假定 `run_task` 提交的都是**常驻
> 循环**（`schedule_daily` / `schedule_every` 的循环正是如此），所以「正常返回」
> 被当成异常事态记成 `warning`：
>
> ```
> [__main__ / WARNING] > jieba 预热 已结束（正常返回）
> ```
>
> 这句话本身没错 —— 常驻循环一旦退出确实值得警惕（它本该一直跑）。但**一次性任务
> 干完活正常收尾**也走同一条路径，于是看起来像出了错。`qq_wordcloud` 的
> `_preload()`（预热完就返回）、`qq_like` 的点赞任务都属于这种。
>
> 目前不改行为（改判断条件要动框架的公共路径）。插件里如果只是「干完就结束」，
> 可以干脆不记 —— 反正任务正常结束时框架会替你说一句。

#### `async core_api.run_blocking(fn, *args, **kwargs)`

把**同步阻塞**函数丢到线程池：

```python
words = await core_api.run_blocking(jieba.lcut, text)
```

#### `core_api.schedule_daily(hour, fn, minute=0, name=...)`

每天定点跑一次。`fn` 可以是普通函数或协程函数。

```python
core_api.schedule_daily(21, generate_daily_report, name="每日报表")
```

#### `core_api.schedule_every(seconds, fn, name=..., run_immediately=False)`

每 N 秒跑一次，用于落盘、刷新缓存这类常驻循环。

#### `core_api.call_in_loop(coro, timeout=10.0)`

**非循环线程**里同步等一个协程的结果（Flask 请求线程里用）。在事件回调里调用会抛错
而不是死锁 —— 那里请直接 `await`。

#### `core_api.is_loop_thread()`

当前线程是不是系统异步循环线程。

\---

### 10.4 规则与坑

#### 回调里不许有同步重活

所有插件**共享同一个事件循环**。任何一个插件在回调里做同步重活，其他所有插件都会
排队等它。这是硬性要求，不是优化建议：

```python
# ❌ 错：每条消息一次同步分词，卡住全部插件
@core_api.on("qq.group_message")
async def on_msg(ev):
    words = jieba.lcut(ev.text)

# ✅ 对
@core_api.on("qq.group_message")
async def on_msg(ev):
    words = await core_api.run_blocking(jieba.lcut, ev.text)
```

#### 热重载不会留下重复监听器

框架会给每个监听器打上归属插件的标记，`unload_plugin` 时按归属摘干净。所以
「重载一次插件，每条消息被处理两遍、彩票计数翻倍」这类 bug 不会发生。

前提是插件通过 `core_api.on()` 订阅 —— 绕开框架自己往 `state.event_bus` 里塞监听器
就没有这个保护。

#### 事件是跨插件的，命名注意别撞

`qq.group_message` 这类系统事件由框架定义。插件自定义事件建议加前缀，比如
`qq_lottery.round_started`，避免和其他插件撞名。

\---

### 10.5 配置

QQ 连接配在 `config/config.yaml`：

```yaml
qqbot:
  enabled: false                          # 默认关闭
  url: "ws://localhost:3002"
  token: ""
  reconnect_delay: 5                      # 断线重连间隔（秒）
  heartbeat: null                         # 心跳间隔（秒），null 表示不主动 ping
  scope: []                               # 只处理这些群；留空 [] = 不限定，处理所有群
```

#### 启动顺序（重要）

```
1. 建 Flask app、注册路由
2. 启动系统级异步运行时          ← 之后插件就能用 run_task / schedule_daily
3. 加载插件                      ← 插件在此注册事件监听器
4. 面板开始服务（端口已绑定，UI 可访问）
5. 【此时才尝试连接 QQ】          ← 失败只影响 QQ，面板已在服务
6. 消息进来 → 广播给监听器
```

两条刻意为之的保证：

- **QQ 连接失败绝不会让面板起不来。** `websockets` 的导入被推迟到
  `QQConnection.start()` 内部（不是模块顶层），所以库缺失或版本不兼容只让 QQ 连不上，
  面板照常运行、照常能开 UI 去修它。
- **插件注册监听器（第 3 步）天然早于第一条消息（第 6 步）**，不存在「连接好了但
  监听器还没挂上」导致丢消息的窗口。将来如需改成「先连再加载插件」会打破这一点。

> 目前 `plugins/qqbot` 仍在使用它**自己**的连接（`plugins/qqbot/config.json` 里那份
> 配置）。两边同时启用会多开一条到 NapCat 的 WebSocket，功能上不冲突，但在 qqbot
> 迁移过来之前属于重复连接 —— 所以 `enabled` 默认给的是 `false`。

\---

### 10.6 群聊控制组件

系统层提供的通用组件：每个功能插件**一行注册**，就得到一个「选择哪些群启用本功能」
的页面。不用每个插件各写一遍界面。

#### 注册（在插件的 `init()` 里）

```python
core_api.register_group_control(
    "lottery",               # feature 标识：写配置、读配置都用它
    "彩票",                   # 标题（侧边栏会叫「彩票群聊控制」）
    "选择哪些群启用彩票功能",  # 页面副标题
    "fa-ticket",             # 侧边栏图标
    page=True,               # 可选，默认 True；False = 只登记，不建独立页面
)
```

它自动建好三样：AJAX 页面、侧边栏项、`GET/POST /api/group_control/<feature>`
两个接口（都挂了管理员校验）。

**自己的管理页里已经嵌了群勾选 UI 的**（页面那块直接调
`/api/group_control/<feature>`），加 `page=False`：

```python
core_api.register_group_control(
    FEATURE, "词云", "选择哪些群启用词云", "fa-cloud",
    page=False,      # 只登记 feature，不建独立页面和侧边栏
)
```

`page=False` 时接口、`groups_of()` / `is_enabled()` 照常可用，只是侧边栏不会多出
一个和插件自己的页面重复的入口。

> ⚠️ **「不建独立页面」≠「不用注册」。** 组件是按 feature 名查表的，
> `_features` 里没有这个名字，接口一律 404
> `未注册的群聊控制功能: xxx`。`qq_wordcloud` 和 `qq_lottery` 都踩过这个坑：
> 它们把 `register_group_control()` 整个删掉，改成页面里调接口，结果自己的
> 「词云管理 / 彩票管理」页面上那个群勾选块，点一次刷新报一次 404。
> 正确做法是留着注册、加 `page=False`。

> 只能在插件的 `init()` 里调用 —— 组件要靠「当前正在加载的插件」才知道该写进
> 哪份 config.json。

#### 读取

```python
if core_api.group_control.is_enabled("lottery", gid):
    ...

core_api.group_control.groups_of("lottery")             # -> [619473451]
core_api.group_control.enabled_groups("lottery", gids)  # 从 gids 里筛出启用的
```

#### 语义：空列表 = 全都不生效

⚠️ 这是**白名单**，不是黑名单。**没勾任何群 = 本功能在所有群都不跑**，新装的插件
默认就是空的。想让某功能在所有群生效，就显式把群都勾上。

> 为什么不反过来（空 = 全部生效）：那样新群加入后会被静默纳入，机器人可能在你
> 没预期的地方开口。白名单出错时是「少干活」，黑名单出错时是「多干活」，
> 前者的代价小得多。

#### 存在哪

写回**插件自己的** `config.json`：

```json
{
  "main": { ... },
  "group_control": {
    "groups": [619473451],
    "updated_at": "2026-09-14 21:00:00"
  }
}
```

这样「一个功能有哪些群启用」属于这个功能自己的配置，面板核心不需要知道
「lottery」「wordcloud」这些功能名字 —— 否则你每加一个功能插件都得回头改核心。

#### 群列表与离线

页面上的群列表通过 QQ 连接实时拉取，拉到的群名会缓存到面板级的
`data/qq_group_cache.json`。所以 **QQ 离线时页面照样显示「619473451（风月小镇）」**
而不是一串数字。

QQ 离线时页面还会：

- 显示已配置的群号，并标注「已配置，但不在群列表里」
- 允许手动输入群号添加
- 顶部给出「QQ 未连接」的提示

> 保存后需要**重载该插件**才生效 —— 插件的 config.json 是 init 时读的。

\---

### 10.7 插件自身信息与数据

拆插件时发现每个功能插件都要做两件事：读自己的 config.json、读写自己的数据文件。
这两个提到了系统层。

> ⚠️ 下面这几个**只能在 `init()` 里调用** —— 它们依赖「当前正在加载的插件」这个
> 上下文。插件应当在 init 里把结果存进模块级变量，之后在任何线程、任何时刻
> （包括 Flask 请求线程里的后台页面）都用存下来的那份。

```python
_DATA = None      # 插件自己的 data/ 目录
_CFG = {}

def init(api_obj, core_api_obj):
    global _DATA, _CFG
    _DATA = core_api_obj.plugin_data_dir()   # 不存在会自动创建
    _CFG = core_api_obj.plugin_config()      # 读 config.json
```

#### `core_api.plugin_data_dir()`

当前插件的 `data/` 目录（绝对路径，不存在则创建）。**各插件各用各的目录**，
不会互相踩。

#### `core_api.plugin_config(section=None)`

读当前插件的 `config.json`；传 `section` 就只返回那一段。

注意是**加载时读一次**的 —— 改了配置要重载插件才生效。

#### `core_api.load_json(path, default=None)` / `core_api.save_json(path, data)`

读/写 JSON。写是**原子**的（临时文件 → fsync → rename），中途断电或进程被杀
只会留下一个临时文件，不会把原文件截断成半个 JSON —— 插件状态文件坏了通常意味着
用户的彩票、漂流瓶、语录全没了。

读这边出错一律返回默认值：数据文件损坏时让插件带着默认值起来，比整个插件加载
失败要好，用户至少还能进面板看到问题。

```python
data = core_api.load_json(os.path.join(_DATA, "state.json"), {"records": []})
core_api.save_json(os.path.join(_DATA, "state.json"), data)
```

要区分「没写权限」这类原因时用 `core_api.write_json()` —— 它失败会抛异常，
而 `save_json` 只返回 `False`。

\---

### 10.8 插件之间怎么互相调用

首选**不要**互相调用 —— 拆插件的目的就是让它们独立。

真需要共享时（历史上是封禁查询和误封反馈共用同一套 LibertyBans 查询层 ——
这两个插件已于 2026-09-24 删除，这里保留例子讲机制），用
`core_api` 的全局配置：

```python
# 提供方（qq_ban_query）的 init 里
core_api_obj.set_global_config("libertybans_service", sys.modules[__name__])

# 使用方（qq_ban_feedback）的 init 里
svc = core_api_obj.get_global_config("libertybans_service")
if svc is None:
    raise RuntimeError("依赖的 qq_ban_query 没有加载成功")
```

**加载顺序由 `config.json` 的 `dependencies` 保证**：

```json
{ "main": { "name": "qq_ban_feedback", "dependencies": ["qq_ban_query"] } }
```

框架会拓扑排序、先加载被依赖者；有依赖方在时单独卸载会被拒绝；级联重载会把
整条依赖链一起重来。

**取不到就抛异常、不要带着 None 跑起来** —— 带着一堆 None 的插件会在用户发命令
时才炸，那时候已经很难定位了；init 里直接失败能立刻在日志里看到原因。

\---

## 附录：完整示例插件

```python
# plugins/demo\\\_plugin/main.py

def init(api, core\\\_api):
    """初始化：创建必要的目录"""
    import os
    os.makedirs("data/demo", exist\\\_ok=True)
    api.show\\\_log("Demo 插件已初始化")

def main(api, core\\\_api):
    """主函数：注册页面和侧边栏"""
    # 注册 AJAX 页面
    page\\\_html = """
    <div class="container">
        <h2>Demo 页面</h2>
        <p>这是一个示例插件页面</p>
        <div id="sys-info"></div>
    </div>
    <script>
        // 可以通过 /api/plugins 获取插件列表
    </script>
    """
    api.register\\\_AJAX\\\_webpage(page\\\_html, "demo\\\_page")

    # 注册侧边栏
    api.register\\\_sidebar("演示插件", "fa-rocket", "demo\\\_page")

    # 订阅事件（新接口：支持 async、优先级、ev.stop() 拦截）
    @core_api.on("panel_ready")
    async def on_panel_ready(ev):
        api.show_log("面板已完全启动！", "info")

def unload():
    """卸载时清理"""
    print("Demo 插件已卸载")
```

```json
// plugins/demo\\\_plugin/config.json
{
  "main": {
    "name": "demo\\\_plugin",
    "main\\\_file": "main",
    "init\\\_def": "init",
    "main\\\_def": "main",
    "description": "一个完整的示例插件",
    "use": true,
    "load\\\_level": 2,
    "version": "1.0.0",
    "author": "xiaoliang",
    "priority": 10,
    "dependencies": \\\[],
    "lazy": false
  }
}
```
