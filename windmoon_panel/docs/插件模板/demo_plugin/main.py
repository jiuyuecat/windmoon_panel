"""demo_plugin —— Windmoon Panel 插件模板（可直接复制改名使用）。

装好后它做四件事：
  1. 注册一段 AJAX 页面（`/page/demo_plugin_home`）并挂到侧边栏「插件与功能」；
  2. 注册一个 JSON 接口 `/demo_plugin/api/stats`，页面用它拉统计数据；
  3. 监听 QQ 群消息命令 `.demo`，回复「第几次收到」，并把计数落盘；
  4. 注册一项健康检查，显示在仪表盘「系统状态」卡片上。

数据放在 `<插件目录>/data/stats.json`（由 `plugin_data_dir()` 给出绝对路径），
用 `core_api.load_json()/save_json()` 原子读写。升级插件时只有 `data/` 会被保留，
所以「用户会改的数据」一律放这里，`config.json` 只放随代码发布的默认值。

本文件只依赖标准库 + 面板注入的 api_obj / core_api_obj，不 import 面板内部模块。
"""

import os
import threading
import time

# ---- 常量：改名时这几处要一起改（见 README.md「改名清单」）----
PAGE_NAME = "demo_plugin_home"          # AJAX 页面名，侧边栏的 page_name 用它
API_PATH = "/demo_plugin/api/stats"     # register_webpage 的路径，也必须是全局唯一
HEALTH_NAME = "demo_plugin"             # 健康检查的键名
COMMAND = ".demo"                       # 触发的群命令（第一个词）

# 想演示「群聊控制」时改成 True：只在你勾选过的群里响应 .demo。
# 注意语义是**白名单**：没勾任何群 = 所有群都不响应（见开发文档 9.3）。
USE_GROUP_CONTROL = False
GC_FEATURE = "demo"

# ---- 模块级状态：在 init() 里赋值，之后在任意线程读 ----
_core = None            # CoreAPI
_data_dir = None        # <插件目录>/data 的绝对路径
_stats_path = None      # <插件目录>/data/stats.json
_log = None             # logging.Logger

# 事件回调在 asyncio 线程上跑，页面请求在 Flask 线程上跑，两边都会读写
# stats.json，所以加一把锁。写的是小文件，直接同步写即可。
_stats_lock = threading.Lock()

DEFAULT_STATS = {
    "replies": 0,
    "last_gid": None,
    "last_uid": None,
    "last_at": "",
}

# 页面 HTML 直接内联：面板不会自动挂载插件自带的静态目录，
# 静态资源要么内联，要么自己用 register_webpage 开一条读文件的路由。
PAGE_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <title>示例插件</title>
  <style>
    body { font-family: system-ui, sans-serif; margin: 24px; color: #eee; }
    .card { background: rgba(255,255,255,.06); border-radius: 10px;
            padding: 16px 20px; max-width: 520px; }
    b { color: #6ee7b7; }
  </style>
</head>
<body>
  <div class="card">
    <h2>示例插件</h2>
    <p>在群里发送 <b>.demo</b> 试试，机器人会回复累计次数。</p>
    <p>已回复次数：<b id="replies">…</b></p>
    <p>最近一次：<span id="last">-</span></p>
  </div>
  <script>
    async function loadStats() {
      try {
        const res = await fetch("/demo_plugin/api/stats");
        const body = await res.json();
        const d = (body && body.data) || {};
        document.getElementById("replies").textContent = d.replies ?? 0;
        document.getElementById("last").textContent =
          d.last_at ? (d.last_at + " / 群 " + d.last_gid + " / " + d.last_uid) : "-";
      } catch (e) {
        document.getElementById("replies").textContent = "读取失败";
      }
    }
    loadStats();
    setInterval(loadStats, 5000);   // 每 5 秒刷新一次
  </script>
</body>
</html>
"""


def _read_stats() -> dict:
    """读统计。文件缺失或损坏时返回带默认值的 dict，不让插件因为一个坏文件崩掉。"""
    data = _core.load_json(_stats_path, {})
    stats = dict(DEFAULT_STATS)
    if isinstance(data, dict):
        for key in DEFAULT_STATS:
            if key in data:
                stats[key] = data[key]
    return stats


def _health():
    """健康检查函数：在 Flask 请求线程里同步调用，必须快，别做网络请求。

    返回 None 表示一切正常；也可以返回
    {"level": "ok|warn|danger|info", "text": "...", "page": "出问题时跳哪一页"}。
    """
    if not _stats_path or not os.path.exists(_stats_path):
        return {"level": "warn", "text": "数据文件不存在，可能还没收到过命令"}
    stats = _read_stats()
    return {"level": "ok", "text": f"正常，已回复 {stats['replies']} 次"}


def _stats_api():
    """页面用的 JSON 接口。Flask 视图：返回 jsonify(...)。"""
    from flask import jsonify
    return jsonify({"success": True, "data": _read_stats()})


def _bump_stats(gid, uid) -> int:
    """同步的读-改-写，交给 run_blocking 在线程池里跑，避免卡住事件循环。"""
    with _stats_lock:
        stats = _read_stats()
        stats["replies"] = int(stats.get("replies") or 0) + 1
        stats["last_gid"] = gid
        stats["last_uid"] = uid
        stats["last_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        _core.save_json(_stats_path, stats)
        return stats["replies"]


async def _on_group_message(ev):
    """群消息回调。必须 async，跑在系统唯一的 asyncio 循环上。"""
    # 只比第一个词：ev.cmd 是整条消息的大写形式，带参数时永远不相等（见文档 6.3）。
    if not ev.is_command(COMMAND):
        return
    # 想按群开关就用群聊控制（白名单：没勾任何群 = 全都不生效）。
    if USE_GROUP_CONTROL and not _core.group_control.is_enabled(GC_FEATURE, ev.gid):
        return
    # 出站接口在未连接时会抛 QQNotConnected，先判断再接发。
    if not _core.qq.is_connected():
        return
    # 同步的文件 IO 丢线程池，别在回调里直接做（见文档 8.2）。
    count = await _core.run_blocking(_bump_stats, ev.gid, ev.uid)
    await _core.qq.send_group_msg(ev.gid, f"模板插件收到了第 {count} 次 {COMMAND} 命令")


def init(api_obj, core_api_obj):
    """初始化钩子：在面板调它期间，才有可能拿到「当前插件」的上下文。"""
    global _core, _data_dir, _stats_path, _log
    _core = core_api_obj
    _log = api_obj.get_Logger()

    # plugin_data_dir() 只能在 init/main/unload 里调用；取一次存模块级变量，
    # 之后在 Flask 线程 / 事件回调里都用这份（见文档 2.3、10.1）。
    _data_dir = core_api_obj.plugin_data_dir()
    _stats_path = os.path.join(_data_dir, "stats.json")
    if not os.path.exists(_stats_path):
        # 首次加载先把默认值落盘，顺便确认 data/ 真的可写。
        core_api_obj.save_json(_stats_path, dict(DEFAULT_STATS))

    # 订阅事件。owner 默认取当前插件名，卸载时会自动摘除（见文档 6.5）。
    core_api_obj.on("qq.group_message", _on_group_message)

    # 页面 + 侧边栏：register_sidebar 的 page_name 必须是 AJAX 页面名。
    api_obj.register_AJAX_webpage(PAGE_HTML, PAGE_NAME)
    api_obj.register_sidebar("示例插件", "fa-rocket", PAGE_NAME, group="plugin")

    # JSON 接口。注意 methods 只在首次注册时生效；同一路径第二次注册会替换视图。
    if not api_obj.register_webpage(_stats_api, API_PATH, methods=["GET"]):
        _log.error("接口 %s 已被其它插件占用，本次注册被拒绝", API_PATH)

    # 健康检查：卸载时按 owner 自动摘除，只能在 init() 里注册。
    core_api_obj.register_health_check(HEALTH_NAME, _health, label="示例插件")

    # 想演示群聊控制就打开它（会自动建页面与侧边栏项）。
    if USE_GROUP_CONTROL:
        core_api_obj.register_group_control(
            GC_FEATURE, "示例插件", "选择哪些群启用 .demo 命令", "fa-rocket")

    _log.info("demo_plugin 已加载，数据目录：%s", _data_dir)


def main(api_obj, core_api_obj):
    """主钩子：init 之后调用。本模板没有额外逻辑，留空即可。"""
    if _log:
        _log.info("demo_plugin 主函数执行完毕")


def unload():
    """卸载钩子（可选）：重载 / 卸载时调用，用来落盘或收尾。

    面板会自动摘掉事件监听器、页面、侧边栏、健康检查和路由；
    但**不会**替你停掉 schedule_every / run_task 起的长循环（见文档 4.6、8.3）。
    """
    if _log:
        _log.info("demo_plugin 已卸载")
