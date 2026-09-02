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

#### `register\\\_event\\\_listener(event\\\_name, listener\\\_func)`

注册事件监听器。

```python
def on\\\_user\\\_login(username):
    core\\\_api.show\\\_log(f"用户 {username} 登录了")

core\\\_api.register\\\_event\\\_listener("user\\\_login", on\\\_user\\\_login)
```

#### `trigger\\\_event(event\\\_name, \\\*\\\*event\\\_data)`

触发事件。

```python
core\\\_api.trigger\\\_event("user\\\_login", username="admin")
```

\---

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

Next-Gen 版本支持运行时重新加载插件，无需重启面板。

```python
# 在另一个插件或主程序中调用
controller.reload\\\_plugin("my\\\_plugin")
```

行为：

1. 卸载原插件（调用 `unload()`）
2. 重新扫描配置文件
3. 重新加载模块
4. 执行 `init` 和 `main`

**级联重载**：如果插件 A 依赖插件 B，重载 B 时会自动重载 A。

```python
controller.reload\\\_plugin("database\\\_lib", cascade=True)
```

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

    # 注册事件监听
    def on\\\_panel\\\_ready():
        api.show\\\_log("面板已完全启动！", "info")
    core\\\_api.register\\\_event\\\_listener("panel\\\_ready", on\\\_panel\\\_ready)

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

