# Windmoon Panel Next-Gen 更新日志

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
