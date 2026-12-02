"""
hello_windmoon —— Windmoon Panel 最小插件示例
=============================================

只用面板真实提供的接口，做三件事：

1. 侧边栏「问候示例」→ 页面 /page/hello_windmoon
2. 页面按钮 → AJAX 接口 /hello_windmoon/api/status
3. QQ 群命令 /hello → 回复一句问候

目录结构：

    hello_windmoon/
    ├── config.json         插件清单（面板加载器读它）
    ├── main.py             入口模块（config.json 里 main_file = "main"）
    └── requirements.txt    本示例没有第三方依赖，文件里只有说明

加载流程：面板扫描到 config.json → 导入 main.py → 调 init(api, core_api)
→ 调 main(api, core_api)。卸载/重载前调 unload()。
"""

import json
import os
from datetime import datetime

from flask import jsonify

# ---- 模块级状态：在 init() 里赋值，页面视图和事件回调里使用 ----
_API = None
_CORE = None
_LOG = None
_CFG = {}
_DATA_DIR = ""

# 插件名，必须与 config.json 的 main.name 一致
PLUGIN_NAME = "hello_windmoon"
# 页面 key：侧边栏指向它，浏览器访问 /page/<页面 key>
PAGE_KEY = "hello_windmoon"
# AJAX 接口路径：register_webpage 的第二个参数就是 URL 本身
API_PATH = "/hello_windmoon/api/status"


# ======================================================================
# 小工具
# ======================================================================

def _log_info(message):
    if _LOG:
        _LOG.info(message)


def _log_warning(message):
    if _LOG:
        _LOG.warning(message)


def _version():
    """从 init() 里存下的 config.json 读版本号。"""
    main_cfg = _CFG.get("main") if isinstance(_CFG, dict) else None
    return str((main_cfg or {}).get("version") or "未知")


def _state_path():
    """插件私有数据文件：<插件目录>/data/state.json。"""
    return os.path.join(_DATA_DIR, "state.json")


def _read_state():
    """
    读 data/state.json。

    面板没有提供 read_json，直接用标准库读；文件不存在或坏了就返回空字典，
    让插件带着默认值继续跑。
    """
    try:
        with open(_state_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_state(data):
    """
    原子写 data/state.json。

    core_api.write_json 内部是「临时文件 + fsync + replace」，失败时会抛异常，
    这里兜住只记日志，不让一次写盘失败打断请求。
    """
    try:
        _CORE.write_json(_state_path(), data)
    except OSError as e:
        _log_warning(f"写状态文件失败: {e}")


# ======================================================================
# AJAX 接口（register_webpage 注册）
# ======================================================================

def api_status():
    """
    页面按钮调用的接口，返回一句问候 + 访问次数。

    GET / POST 都走这一个视图。面板的全局守卫会先检查登录状态与插件权限，
    能进到这里说明调用者有权使用本插件。
    """
    state = _read_state()
    try:
        count = int(state.get("count") or 0) + 1
    except (TypeError, ValueError):
        # 数据文件被手改成非数字时不要让接口 500，按 0 重新开始计数
        count = 1
    state["count"] = count
    state["last_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    _write_state(state)

    return jsonify({
        "success": True,
        "message": "你好，Windmoon Panel！",
        "plugin": PLUGIN_NAME,
        "version": _version(),
        "count": count,
        "server_time": state["last_time"],
    })


# ======================================================================
# 网页（register_AJAX_webpage 注册，浏览器访问 /page/<页面 key>）
# ======================================================================

# __API_PATH__ 会在 register_AJAX_webpage 之前替换成真实的接口路径。
PAGE_HTML = """
<div class="page-head">
  <div>
    <h1>问候示例</h1>
    <p>这是 docs/插件模板/hello_windmoon 的最小页面。</p>
  </div>
</div>

<div class="card">
  <div class="card-body">
    <p id="hello-out">点下面的按钮调用插件的 AJAX 接口。</p>
    <button id="hello-btn" class="btn btn--primary" type="button">向面板问好</button>
  </div>
</div>

<script>
(function () {
    var btn = document.getElementById('hello-btn');
    var out = document.getElementById('hello-out');
    if (!btn || !out) return;

    // 用 onclick 赋值而不是 addEventListener：页面每次注入都会重建 DOM，
    // 赋值天然幂等，不会像匿名 addEventListener 那样越绑越多。
    btn.onclick = function () {
        var restore = window.WM ? WM.busy(btn, '请求中...') : function () { btn.disabled = false; };
        if (!window.WM) return restore();

        WM.fetchJSON('__API_PATH__', { method: 'POST', body: { from: 'page' } })
            .then(function (res) {
                restore();
                if (!res.ok) {
                    out.textContent = '调用失败：' + (res.message || '未知错误');
                    WM.toast(out.textContent, 'danger');
                    return;
                }
                var d = res.data || {};
                out.textContent = d.message + '（第 ' + d.count + ' 次调用，'
                                + d.server_time + '）';
                WM.toast('接口返回成功', 'ok');
            });
    };
})();
</script>
"""


# ======================================================================
# 生命周期钩子
# ======================================================================

def init(api, core_api):
    """
    插件初始化。面板导入模块后调用，只调一次。

    参数：
        api       MainAppAPI —— 注册网页 / AJAX 页面 / 侧边栏、取日志
        core_api  CoreAPI    —— 事件、QQ、后台任务、插件配置与数据目录

    返回值会被忽略；抛异常会被面板记录，插件标记为加载失败。
    """
    global _API, _CORE, _LOG, _CFG, _DATA_DIR
    _API = api
    _CORE = core_api
    _LOG = api.get_Logger()
    _CFG = core_api.plugin_config()
    _DATA_DIR = core_api.plugin_data_dir()

    # 1) AJAX 接口：第一个参数是视图函数，第二个参数是 URL 路径
    api.register_webpage(api_status, API_PATH, methods=["GET", "POST"])

    # 2) 网页：第一个参数是 HTML 字符串，第二个参数是页面 key
    api.register_AJAX_webpage(
        PAGE_HTML.replace("__API_PATH__", API_PATH), PAGE_KEY)

    # 3) 侧边栏：显示名、Font Awesome 图标、页面 key、分组
    #    分组只能是 main / mc / plugin；不传则落到「插件与功能」
    api.register_sidebar("问候示例", "fa-hand-sparkles", PAGE_KEY, group="plugin")

    # 4) QQ 群命令 /hello：订阅群消息事件。
    #    面板没有「注册命令」的接口，命令就是事件监听 + ev.is_command()。
    @core_api.on("qq.group_message")
    async def on_group_message(ev):
        if not ev.is_command("/hello"):
            return

        sender = ev.sender if isinstance(ev.sender, dict) else {}
        nick = str(sender.get("card") or sender.get("nickname") or "").strip()
        who = nick or str(ev.uid or "朋友")
        text = f"你好，{who}！这是 {PLUGIN_NAME} v{_version()} 的问候。"
        try:
            await core_api.qq.send_group_msg(ev.gid, text)
        except Exception as e:
            # QQ 未连接时 send_group_msg 会抛 QQNotConnected；
            # 插件不该因为一条消息发不出去就崩掉，记日志即可。
            _log_warning(f"发送 /hello 回复失败: {type(e).__name__}: {e}")

    _log_info(f"{PLUGIN_NAME} 已初始化：页面={PAGE_KEY}，接口={API_PATH}")


def main(api, core_api):
    """
    第二个生命周期钩子，在 init 之后调用。

    注意：即使 init 抛了异常，面板仍会继续调用 main —— 不要把
    「init 一定成功」当成前提。本示例不需要额外工作。
    """
    pass


def unload():
    """
    卸载钩子：面板在卸载 / 重载前调用，不带参数。

    事件监听器、AJAX 页面、侧边栏、路由由框架按插件归属自动清理，
    这里只清自己的模块级引用。

    如果插件用 core_api.run_task() / schedule_every() 起了后台任务，
    框架**不会**自动取消它们：请在 init 里把返回的 Future 存下来，
    在这里 future.cancel()，并让循环检查一个停止标记。
    """
    global _API, _CORE, _LOG, _CFG, _DATA_DIR
    _API = None
    _CORE = None
    _LOG = None
    _CFG = {}
    _DATA_DIR = ""
