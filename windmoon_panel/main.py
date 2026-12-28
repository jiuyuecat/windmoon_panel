'''
Windmoon Panel 主程序
内置登录、账户管理与邀请码系统
2025/9/20
'''
import sys

# ---- Python 版本检查：必须排在自举和 import flask 之前 ----
# update.py 和部分插件用了 `X | None` 这种 3.10 才有的类型写法，3.9 及以下会在
# 定义函数的那一行直接 TypeError。而自举（下面的 ensure_runtime）会先用当前这个
# 解释器建 .venv、把依赖全装一遍才退出 —— 报错时用户已经等了几分钟，还留下一个
# 用旧解释器建的 .venv 得手动删。所以放在自举**之前**：直接运行 main.py 时不合格
# 就当场停下并说清怎么办，不建 .venv。
# 只拦「直接运行」：被 import 时（测试、别的脚本）不拦，由调用方自己负责环境。
if __name__ == "__main__" and sys.version_info < (3, 10):
    print("")
    print("=" * 66)
    print("[启动中止] Python 版本过低：当前 %d.%d.%d，面板需要 3.10 或更新版本。"
          % sys.version_info[:3])
    print("  原因：update.py 和部分插件用了 3.10 才支持的类型写法（X | None）。")
    print("  请安装 Python 3.10 及以上（推荐 3.12）后重新启动；")
    print("  若之前用旧版本启动过，先删掉 windmoon_panel/.venv 再启动。")
    print("=" * 66)
    sys.exit(1)

# ---- 运行时自举：保证跑在项目 .venv 里、依赖齐全 ----
# 必须在下面导入 flask/gevent 之前执行。只有直接运行 main.py 时触发，
# 被别的模块 import 时（比如测试）不碰虚拟环境。
if __name__ == "__main__":
    from core.bootstrap import ensure_runtime
    ensure_runtime(__file__)

import os
import platform
import re
import json
import secrets
import time
import gzip
import hashlib
import math
import signal
import socket
import threading
import urllib.error
import urllib.request
from pathlib import Path
from collections import deque
from functools import wraps, lru_cache
from typing import Optional
from flask import (
    redirect, render_template, jsonify, session,
    request, stream_with_context, Response
)
import flask
import logging
from datetime import datetime, timedelta
import gevent
from gevent import pywsgi

# 系统资源采样（仪表盘的 CPU/内存/磁盘/网卡）。api/core.py 本来就在模块级导入它，
# 没装 psutil 面板根本起不来，所以放心提到顶部，不再在各函数里重复 import。
import psutil

# ---------- 导入插件系统 ----------
from core import lplugins
from core.jsonstore import write_json, atomic_write_text

# ---------- 导入 API 层 ----------
from api import CoreAPI, MainAppAPI
from api.state import AppState
from api.qq_admin import register_qq_admin_routes

# ---------- 导入认证核心 ----------
from core.auth import AuthManager, validate_username
from core.invite import InviteManager

# ---------- 导入系统级异步运行时与 QQ 连接 ----------
# 只用到标准库，模块级导入是安全的。真正的重量级依赖（websockets）由
# QQConnection.start() 内部延迟导入 —— 它出问题只会让 QQ 连不上，不会让面板起不来。
from core.async_runtime import AsyncRuntime
from core import sse_hub
from core.qq_connection import QQConnection

# ---------- 系统级图片渲染服务 ----------
# 同上：只依赖标准库。playwright 推迟到真正渲染时才导入 ——
# 面板不会因为「没装渲染引擎」而起不来，只会在渲染时明确报错。
from core.render import RenderService as _RenderService
# 浏览器核心下载（设置 → 系统设置 → 图片渲染 里那个按钮）。同理：只用标准库，
# 下载动作跑在它自己起的后台线程里，面板不会因为它在下载而卡住。
from core import browser_install as _browser_install
# 插件 pip 依赖：插件目录下的 requirements.txt，加载插件时自动装进面板的 .venv
from core.plugin_deps import PluginDepManager as _PluginDepManager

# ---------- 面板内置的 MC 社区管理模块（mc_console）----------
# 它不是插件：没有 config.json、不经 PluginController 加载，初始化与启停都由
# 本文件直接调用（见 core/mc/service.py 顶部说明）。
from core.mc import service as mc_console
from core.mc.routes import (
    PUBLIC_PREFIXES as MC_PUBLIC_PREFIXES,
    API_ANY_PAGE as MC_API_ANY_PAGE,
    pages_for_api as mc_pages_for_api,
)
# 插件上传：版本比较、插件自带的 update/migrations 执行、旧版本覆盖确认
from core import plugin_update as _plugin_update
# 面板自动更新：直接复用同目录的 update.py（后台下载 + 安装 + 状态轮询）。
# 用 importlib 按绝对路径加载，避免与第三方 update 模块或包同名冲突。
import importlib.util as _importlib_util
_PANEL_UPDATER_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "update.py")
_upd_spec = _importlib_util.spec_from_file_location("windmoon_panel_updater", _PANEL_UPDATER_PATH)
if _upd_spec is None or _upd_spec.loader is None:  # pragma: no cover - 正常部署不会走到
    raise RuntimeError(f"无法加载面板更新模块: {_PANEL_UPDATER_PATH}")
panel_updater = _importlib_util.module_from_spec(_upd_spec)
_upd_spec.loader.exec_module(panel_updater)
UpdateJob = panel_updater.UpdateJob

# ---------- 导入配置系统 ----------
from config import (
    get_config, get_server_config, get_logging_config, get_qqbot_config,
    get_layout_config, save_layout_config,
    get_panel_config, save_panel_config, as_bool,
    get_panel_update_config, save_panel_update_config,
)
from config import loader as _config_loader

# ==加载配置==
_cfg = get_config()
_srv_cfg = get_server_config()
_log_cfg = get_logging_config()

# 面板根目录（本文件所在目录）。data/、plugins/、update/ 都相对它定位。
PANEL_ROOT = os.path.dirname(os.path.abspath(__file__))

# 面板信息。版本号只有 config/config.yaml 的 panel.version 一处，
# 这里不再写第二份 —— 以前 main.py 里存了个兜底默认值、loader 的模板里又有一份，
# 改版本号漏改一处就会显示旧版本。
PANEL_NAME = _cfg.get("panel", {}).get("name", "windmoon panel")
PANEL_VERSION = _cfg.get("panel", {}).get("version", "0.0.0")
PANEL_AUTHOR = _cfg.get("panel", {}).get("author", "xiaoliang")

# 面板自己的启动时刻。这跟「系统运行时长」（开机多久，走 psutil.boot_time）是两码事，
# 仪表盘的「系统信息」卡片两个都显示。
_PANEL_START = time.time()

# 调试模式
ENABLE_DEBUG = _cfg.get("debug", False)

# 账户系统配置
AUTH_CONFIG = _cfg.get("auth", {})
ENABLE_REGISTRATION = AUTH_CONFIG.get("enable_registration", True)
DEFAULT_ROLE = AUTH_CONFIG.get("default_role", "user")
REQUIRE_INVITE = AUTH_CONFIG.get("require_invite", True)  # 注册是否需要邀请码
# 登录 cookie 是否只走 HTTPS（auth.cookie_secure）。缺省 false：面板走 http 时
# 打开它，浏览器不会保存/回传带 Secure 的 cookie，登录后会立刻被弹回登录页。
COOKIE_SECURE = as_bool(AUTH_CONFIG.get("cookie_secure"), False)

# 登录态空闲超时（小时）。默认的 Flask session 是**浏览器会话 cookie**：只要不关
# 浏览器就一直有效，关掉后 Chrome 之类的「继续上次的标签页」还会把它恢复，等于
# 永远不会过期。这里改成「最后一次请求之后 N 小时」：登录时把 session 标成
# permanent，Flask 每次请求都会刷新 cookie 的过期时间（SESSION_REFRESH_EACH_REQUEST
# 默认开启），所以它是空闲超时，不是从登录算起的绝对时长 —— 天天在用的人不会
# 被踢，长期挂着的页面到期后收到 401，由前端整页跳回登录页。
try:
    SESSION_TIMEOUT_HOURS = float(AUTH_CONFIG.get("session_timeout_hours", 24))
except (TypeError, ValueError):
    SESSION_TIMEOUT_HOURS = 24.0
if SESSION_TIMEOUT_HOURS <= 0:
    SESSION_TIMEOUT_HOURS = 24.0

# 插件目录。转成绝对路径：插件用 core_api.plugin_data_dir() 拿到它
# （文档里承诺是绝对路径），而且插件会把这些路径存进自己的 json，一旦进程切过 cwd
# 相对路径就失效了。配置里写绝对路径也照样能用。
PLUGIN_DIR = os.path.join(PANEL_ROOT, _cfg.get("plugin_dir", "plugins"))

# 服务器配置
SERVER_HOST = _srv_cfg.get("server", {}).get("host", "0.0.0.0")
SERVER_PORT = _srv_cfg.get("server", {}).get("port", 56789)

# 日志配置
LOG_LEVEL = _log_cfg.get("logging", {}).get("level", "INFO")
LOG_COLORED = _log_cfg.get("logging", {}).get("colored", True)
LOG_FILE_ENABLED = _log_cfg.get("logging", {}).get("file_logging", True)
LOG_DIR = _log_cfg.get("logging", {}).get("log_dir", "logs")
LOG_ROTATE_BY_DATE = _log_cfg.get("logging", {}).get("rotate_by_date", True)

# ==应用状态==
app_state = AppState()

# =====================================================================
# 登录 cookie 的签名密钥
# =====================================================================
# Flask 的 session 是「签了名、整个存在浏览器里」的 cookie，签名用的就是 secret_key。
# 以前写的是 os.urandom(64) —— 每次启动都是一把新钥匙，于是面板一重启（更新、
# 崩溃恢复、机器重启）所有人的登录态全部作废，全员被踢回登录页。
# 改成落盘到 data/secret_key：首次生成，之后每次启动读同一把。
#
# 它是签发登录态的唯一凭据，泄露 = 任何人都能伪造管理员 session，所以：
#   · 文件权限尽量收成「仅当前系统用户可读」（chmod 0o600；Windows 上这只会
#     影响只读位，真正的访问控制靠 NTFS ACL，设不上也不管）；
#   · .gitignore 已排除 data/secret_key，update.py 也不碰 data/。
_SECRET_KEY_FILE = os.path.join("data", "secret_key")   # 相对 PANEL_ROOT
_SECRET_KEY_BYTES = 64        # 512 位随机，远超签名所需
_SECRET_KEY_MIN_LEN = 32      # 文件里短于这个长度视为损坏（截断 / 手改），重新生成


def _load_or_create_secret_key() -> str:
    """读 data/secret_key；不存在 / 为空 / 太短 / 读不动就重新生成并写盘。

    写盘失败也不能让面板起不来 —— 退回「本次进程内有效」的临时密钥（行为等同于
    改造前：重启后掉线），并记一条 WARNING。返回十六进制文本，Flask 对 str /
    bytes 形式的 secret_key 一视同仁。这里还不能用下面那个 log（它到日志初始化
    那一段才挂上 handler），所以临时用同名 logger，WARNING 至少会打到 stderr。
    """
    path = os.path.join(PANEL_ROOT, _SECRET_KEY_FILE)
    try:
        with open(path, "r", encoding="utf-8") as f:
            key = f.read().strip()
        if len(key) >= _SECRET_KEY_MIN_LEN:
            return key
    except Exception:
        pass
    key = secrets.token_hex(_SECRET_KEY_BYTES)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        atomic_write_text(path, key)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except Exception as e:
        logging.getLogger(__name__).warning(
            f"登录密钥写入 {path} 失败（本次启动用临时密钥，重启后需重新登录）: "
            f"{type(e).__name__}: {e}")
    return key


# 前端资源与页面模板放在 core/ 下（跟这层代码一个包），URL 前缀仍是 /static ——
# 页面与插件里写死的是 URL，不是文件路径，所以搬目录不需要动任何 HTML/JS。
app = flask.Flask(__name__, static_folder="core/static", static_url_path="/static",
                  template_folder="core/templates")
app.secret_key = _load_or_create_secret_key()
# 配合 _do_login 里的 session.permanent：cookie 在最后一次请求后 N 小时过期。
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=SESSION_TIMEOUT_HOURS)
# 登录 cookie 的属性（写明是为了防止以后改配置时被无意关掉；前两项也是 Flask 默认值）：
#   HttpOnly —— 页面脚本读不到它，插件页面里万一有 XSS 也拿不走登录态；
#   SameSite=Lax —— 别的站点发起的跨站请求不带这个 cookie，挡住 CSRF。面板的
#     接口都是同源 fetch / JSON POST，正常使用不受影响。
#   Secure —— 只在面板走 HTTPS 时打开（config.yaml → auth.cookie_secure）。
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = COOKIE_SECURE


# ---- gzip 压缩（响应体） ----
# 面板是 AJAX 单页应用：外壳加载一次 stats-kit.js / stats-kit.css，页面片段不再内联，
# 性能页的数据接口还有 109KB 的曲线 JSON。这些内容 gzip 后
# 只剩 10~30KB。本机走 loopback 看不出差别，**远程访问差别很大**（面板常挂在
# 公网/内网另一端）。
#
# 为什么不用现成的中间件：gevent 的 pywsgi 没有 compression 参数，flask-compress
# 是多一个依赖。这里就三十行，只做三件事：认 Accept-Encoding、按类型判断该不该
# 压、够大才压。已压缩的格式（png/jpg/woff/zip）跳过，重复压只会白烧 CPU。
_GZIP_TYPES = (
    "text/", "application/json", "application/javascript",
    "application/xml", "image/svg+xml",
)
_GZIP_MIN = 1024        # 小于这个就别压了，gzip 头本身 + 抖动不值
_GZIP_MAX = 4 * 1024 * 1024     # 再大的一次性压会明显卡住请求，跳过


@app.after_request
def _gzip_response(resp):
    """按 Accept-Encoding 给文本类响应加 gzip。

    只处理：状态码 200、没有 Content-Encoding、Content-Type 在可压缩白名单里
    的响应。304 之类的空 body 响应直接跳过（没有内容可压）。静态文件
    （css / js / svg）也走这里 —— 它们只占首次加载，压完靠 `?v=` 缓存住。
    """
    try:
        if resp.status_code != 200:
            return resp
        if resp.headers.get("Content-Encoding"):
            return resp
        ctype = (resp.headers.get("Content-Type") or "").lower()
        # **SSE 流式响应必须放行**：`text/event-stream` 以 `text/` 开头会命中
        # 白名单，但下面的 `get_data()` 会去**耗尽响应生成器** —— /api/stream
        # 的生成器是无限循环，一耗尽就永远不返回，响应永远发不出去，
        # 浏览器的 EventSource 停在 CONNECTING（实测就是这个表现：
        # curl 不发 Accept-Encoding 走不到这里所以能正常收流，
        # 浏览器发 gzip 头就卡死）。流式响应也不该压 —— 压缩要攒够数据块。
        if 'text/event-stream' in ctype:
            return resp
        if not any(t in ctype for t in _GZIP_TYPES):
            return resp
        accept = (request.headers.get("Accept-Encoding") or "").lower()
        if "gzip" not in accept:
            return resp
        # 静态文件（css / js / svg）是 direct_passthrough：响应体是文件句柄，
        # `get_data()` 会直接抛错（下面被吞掉，表现就是「静态资源没压」）。
        # 这里把它关掉、让 Flask 把文件读进内存再压 —— 只影响这一条响应对象，
        # 文件最大几十 KB，读完就压，代价可以忽略。
        if resp.direct_passthrough:
            resp.direct_passthrough = False
        data = resp.get_data()
        if len(data) < _GZIP_MIN or len(data) > _GZIP_MAX:
            return resp
        packed = gzip.compress(data, 6)
        # 压不小（比如本来就是高熵的小 JSON）就别换，省得客户端多做一次解压
        if len(packed) >= len(data) * 0.9:
            return resp
        resp.set_data(packed)
        resp.headers["Content-Encoding"] = "gzip"
        resp.headers["Content-Length"] = str(len(packed))
        # Vary 必须带上：中间有缓存/代理时不加会把压缩版发给不支持的客户端
        vary = resp.headers.get("Vary")
        if not vary:
            resp.headers["Vary"] = "Accept-Encoding"
        elif "accept-encoding" not in vary.lower():
            resp.headers["Vary"] = vary + ", Accept-Encoding"
        return resp
    except Exception:
        # 压缩是纯优化，任何意外都退回原响应 —— 绝不能让页面因为压缩 500
        return resp


def _static_ver(rel_path: str) -> str:
    """静态资源的版本号（文件 mtime）。

    改了 windmoon.css 之后，浏览器手里那份缓存可能还是旧的（没有 Cache-Control
    时浏览器会按 Last-Modified 做启发式缓存），表现就是「改了没生效」。给 URL
    挂上 `?v=`，文件一变 URL 就变，缓存自然失效。

    用 PANEL_ROOT 拼绝对路径 —— 不依赖进程的当前工作目录，从别的目录启动面板
    也照样能拿到正确的 mtime。
    """
    try:
        return str(int(os.path.getmtime(os.path.join(PANEL_ROOT, "core", "static", rel_path))))
    except OSError:
        return "0"


@app.context_processor
def _inject_static_ver() -> dict:
    return {"css_ver": _static_ver("css/windmoon.css"),
            "js_ver": _static_ver("js/windmoon.js"),
            "auth_js_ver": _static_ver("js/auth-theme.js"),
            "stats_css_ver": _static_ver("css/stats-kit.css"),
            "stats_js_ver": _static_ver("js/stats-kit.js"),
            "logo_ver": _static_ver("logo-wm.svg")}

log = logging.getLogger(__name__)

# =====================================================================
# 日志初始化
# =====================================================================

_numeric_level = getattr(logging, LOG_LEVEL.upper(), logging.INFO)
if ENABLE_DEBUG and _numeric_level > logging.DEBUG:
    _numeric_level = logging.DEBUG

class _EasyConsoleFormatter(logging.Formatter):
    """控制台配色，仿 EasyBot 控制台：

        [00:51:12] [INFO] : 正文……
          ↑黄色     ↑绿色    ↑白色，路径/URL 染青

    时间戳黄、级别标签（INFO 绿 / WARNING 黄 / ERROR 红 / DEBUG 淡灰）、正文白。
    「重要的字」（插件名 / 玩家名 / 命令名这些专有名词）由**产生日志的地方**用
    `{blue}…{/}` 标记标出，formatter 只负责换成蓝色 ANSI —— 语义级的染色靠
    正则猜不可靠；外部内容（聊天正文等）不加标记，字面出现 {blue} 的概率也极低。
    文件日志不用它，且要把标记剥干净。
    """

    _TIME, _RESET = "\033[33m", "\033[0m"
    _LEVEL_COLOR = {"DEBUG": "90", "INFO": "92", "WARNING": "93",
                    "ERROR": "91", "CRITICAL": "91;107"}
    _BLUE, _CYAN = "\033[94m", "\033[96m"
    _HL = re.compile(
        r"(?P<url>(?:ws|wss|https?)://[A-Za-z0-9.:_\-/#?=&%+~@]+)"            # → 青
        # Windows 盘符路径允许空格与半角括号（C:\Program Files (x86)\...），
        # 遇到中文/全角标点停（消息后半句是中文说明，不是路径的一部分）；
        # POSIX 路径保持无空格（「已选 1 / 14」这种不会误染）。
        r"|(?P<path>[A-Za-z]:[\\/][^\u4e00-\u9fff，。；：」「』『“”‘’（）]+"
        r"|[\\/][A-Za-z0-9_.\-\\/]+)"                                         # → 青
    )
    _MARK = re.compile(r"\{(blue)\}(.*?)\{(/)\}", re.S)

    def format(self, record):
        message = record.getMessage()
        if record.exc_info:
            message += "\n" + self.formatException(record.exc_info)
        # 路径/URL 染青（EasyBot 同款）；{blue}…{/} 是业务侧标好的重要字。
        message = self._HL.sub(self._paint, message)
        message = self._MARK.sub(
            lambda m: f"{self._BLUE}{m.group(2)}{self._RESET}", message)
        ts = self.formatTime(record, "%H:%M:%S")
        level_color = self._LEVEL_COLOR.get(record.levelname, "0")
        return (f"{self._TIME}[{ts}]{self._RESET} "
                f"\033[{level_color}m[{record.levelname}]{self._RESET} > {message}")

    def _paint(self, m):
        text = m.group(0)
        # 路径允许空格后，贪婪匹配可能带出尾随空格 —— 空格留在色外
        stripped = text.rstrip()
        return f"{self._CYAN}{stripped}{self._RESET}{text[len(stripped):]}"


class _PlainFileFormatter(logging.Formatter):
    """文件日志：无色，但剥掉业务侧的 {blue}…{/} 染色标记（那是控制台专用的）。"""

    _MARK = re.compile(r"\{(blue)\}|\{(/)\}")

    def format(self, record):
        # msg 已是 getMessage() 拼好的成品，args 必须一并清掉：makeLogRecord
        # 照抄原 record 的 args 的话，下游再 getMessage() 会拿「拼好的字符串」
        # 再 % 一遍，插件用 %-风格写的日志（消息里带 % 字符）就抛 TypeError
        # 被 logging 吞掉，文件里丢日志。
        record = logging.makeLogRecord({
            **record.__dict__,
            "msg": self._MARK.sub("", record.getMessage()),
            "args": (),
        })
        return super().format(record)


to_cmd = logging.StreamHandler(sys.stdout)
to_cmd.setLevel(_numeric_level)

# 控制台和文件**各用各的** formatter：_EasyConsoleFormatter 会输出 ANSI 色码，
# 共用一份的话 LOG_COLORED=true（默认）时色码会混进日志文件。
if LOG_COLORED:
    to_cmd.setFormatter(_EasyConsoleFormatter())
else:
    to_cmd.setFormatter(_PlainFileFormatter(
        '[%(asctime)s] [%(name)s / %(levelname)s] > %(message)s'))
log.handlers = []
log.addHandler(to_cmd)
log.setLevel(_numeric_level)


class _MuteInfoFilter(logging.Filter):
    """把某个库的 INFO 全部静音（只留 WARNING 以上）。

    用 filter 而不是 setLevel：jieba 在自己模块**导入时**会把自己的 logger
    重设成 INFO（`default_logger.setLevel(logging.INFO)`），先 setLevel 会被它
    翻回去；filter 挂在 logger 对象上，setLevel 动不了它。预热那几行
    「Building prefix dict…」是纯噪音，任何级别下都不想看。
    """

    def filter(self, record):
        return record.levelno >= logging.WARNING


logging.getLogger("jieba").addFilter(_MuteInfoFilter())


class _NullLog:
    """什么都不要的日志对象（write/flush 协议）。给 pywsgi 的访问日志静音用。"""

    def write(self, *args):
        pass

    def flush(self):
        pass


class _FilteredErrorLog:
    """pywsgi 的错误日志：只吞「客户端乱发数据」的协议解析噪音，其余照写 stderr。

    公网上的 RDP / SSH 扫描器会往面板端口乱发二进制包，gevent 解析失败后会把
    「Expected GET method」「Invalid HTTP method」这类行打到 error_log。这些不是
    面板的错误，也没进过 Flask，没必要刷屏。真正的异常（应用 500、内部错误）
    走的是 loop.handle_error / flask logger，不经过这里，因此不会被吞。

    注意：gevent 还会把 error_log 当作 WSGI 的 environ['wsgi.errors']，
    所以这里按内容过滤而不是整体丢弃。
    """

    # gevent.pywsgi 里 _InvalidClientRequest / _InvalidClientInput 的全部消息形态
    _NOISE = (
        "Expected GET method; Got command=",
        "Invalid http version:",
        "Invalid HTTP method:",
        "Invalid headers status:",
        "Invalid Content-Length:",
        "Unexpected Content-Length",
        "Invalid request (from ",
    )

    def __init__(self, stream=None):
        self._stream = stream if stream is not None else sys.stderr

    def write(self, data):
        try:
            text = data if isinstance(data, str) else str(data)
        except Exception:
            return
        if any(marker in text for marker in self._NOISE):
            return
        try:
            self._stream.write(text)
        except Exception:
            pass

    def flush(self):
        try:
            self._stream.flush()
        except Exception:
            pass


# ---- 客户端断开导致的 Broken pipe：静音 ----
# 面板是单页应用：切页、关标签、刷新、或者「新请求顶掉还在跑的旧请求」时，
# 浏览器会主动 abort 在途连接。服务器这边算完了往已关闭的 socket 写，就抛
# BrokenPipeError / ConnectionResetError —— 这是所有 Web 服务器都会遇到的
# 常态，不是面板的错。
#
# **它不走 error_log**：异常从 pywsgi 的 handle() 逃出 greenlet 后，gevent 走
# 的是 hub.handle_error → hub.print_exception，直接写 sys.stderr。所以上面
# 那个 _FilteredErrorLog 拦不到它，只能在 hub 这一层拦。
#
# 只吞「连接级」错误（断连 / 重置 / 对端不读），其余异常原样交给默认处理 ——
# 真出问题时该看到的堆栈一条都不会少。
_CONN_NOISE = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)


def _install_quiet_disconnect():
    """把 hub 的异常上报包一层：连接级错误静音，其他照旧打印。"""
    try:
        from gevent.hub import get_hub
        hub = get_hub()
        original = hub.handle_error
        if getattr(original, "_wm_quiet", False):
            return

        def handle_error(context, type_, value, tb):
            if isinstance(value, _CONN_NOISE):
                return
            return original(context, type_, value, tb)

        handle_error._wm_quiet = True
        # hub.handle_error 是个方法，实例属性会遮住它（gevent 文档明确支持
        # 这种覆盖写法，签名保持一致即可）
        hub.handle_error = handle_error
    except Exception as e:
        # 装不上不影响功能，只是断连时控制台会多几行噪音
        log.debug(f"静音断连错误失败（不影响运行）: {type(e).__name__}: {e}")


if LOG_FILE_ENABLED:
    if not os.path.exists(LOG_DIR):
        os.makedirs(LOG_DIR)

    if LOG_ROTATE_BY_DATE:
        log_file = os.path.join(LOG_DIR, f"app_{datetime.now().strftime('%Y%m%d')}.log")
    else:
        log_file = os.path.join(LOG_DIR, f"app_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log")

    to_file = logging.FileHandler(log_file, encoding='utf-8')
    to_file.setLevel(_numeric_level)
    # 文件永远无色，并把业务侧的 {blue}…{/} 染色标记剥干净（那是控制台专用的）
    to_file.setFormatter(_PlainFileFormatter(
        '[%(asctime)s] [%(name)s / %(levelname)s] > %(message)s'))
    log.addHandler(to_file)


# =====================================================================
# 日志内存缓冲（「实时日志」页用）
# =====================================================================
# 落盘的日志文件只能事后翻，面板里看不到「现在正在发生什么」。这里在统一出口
# （本模块的 logger）上再挂一个环形缓冲 handler，最近 N 条留在内存里。
#
# 为什么挂在 log 上就够：插件是通过 api.get_Logger() 拿到**同一个** logger 对象的
# （api/standard.py 直接把它传进来的 self.log 返回），子模块 logger 也会往上传，
# 所以后台的日志基本都从这里过。文件日志照旧，互不影响。

_LOG_RING_SIZE = 500


class _RingLogHandler(logging.Handler):
    """把最近 N 条日志留在内存里，供「实时日志」页增量读取。

    每条带一个自增的 `seq`：前端拿着上次的 seq 当 `since` 再取，
    就不会重复也不会漏 —— 光比时间戳的话，同一秒里的多条日志会打架。
    """

    def __init__(self, capacity=_LOG_RING_SIZE):
        super().__init__()
        self._items = deque(maxlen=capacity)
        self._seq = 0
        self._lock = threading.Lock()

    def emit(self, record):
        # handler 里抛异常会顺着日志调用栈炸到业务代码里，所以一律吞掉
        try:
            msg = record.getMessage()
            if record.exc_info:
                msg += '\n' + _EXC_FORMATTER.formatException(record.exc_info)
        except Exception:
            return
        with self._lock:
            self._seq += 1
            seq = self._seq
            self._items.append({
                'seq': seq,
                'time': record.created,
                'level': record.levelname,
                'name': record.name,
                'msg': msg,
            })
        # SSE「有新日志」信号（带最新 seq，日志页拿它增量拉）。notify 全程
        # 非阻塞且覆盖式 —— 日志爆发时也是每条一次轻量写，队列不积压。
        try:
            sse_hub.hub.notify('log', {'seq': seq})
        except Exception:
            pass

    def last_seq(self) -> int:
        with self._lock:
            return self._seq

    def snapshot(self, since=0):
        """返回 (seq 大于 since 的条目, 当前最大 seq)。"""
        with self._lock:
            return [it for it in self._items if it['seq'] > since], self._seq


_EXC_FORMATTER = logging.Formatter()
log_capture = _RingLogHandler()
# 级别保持 NOTSET：logger 自己那层已经按 LOG_LEVEL 过滤过了，这里照单全收，
# 否则把控制台调成 WARNING 的人会在「实时日志」里连 INFO 都看不到。
log.addHandler(log_capture)

# 面板自动更新的后台任务（模块级单例，页面轮询它拿进度）。
# 下载/安装跑在它自己起的后台线程里，不阻塞 gevent 请求线程。
# 进度与取消由 UpdateJob 内部维护，Web 端只负责启任务 / 查状态 / 取消。
web_update_job = UpdateJob(workspace=PANEL_ROOT, panel_version=PANEL_VERSION,
                           log=log, source=get_panel_update_config()['source'])


def _panel_update_check_remote(source=None):
    """按当前 source 检查远端版本，统一返回 (latest, error)。

    源的唯一真值在 update.py：优先走它的 check_remote_version(source)，
    让「检查」和「下载安装」读同一个公开源，绝不跨源混用。
    """
    src = panel_updater.normalize_source(source)
    fn = getattr(panel_updater, "check_remote_version", None)
    if callable(fn):
        try:
            res = fn(src)
        except Exception as exc:
            return "", f"检查远端版本失败：{type(exc).__name__}: {exc}"
        if isinstance(res, dict):
            return str(res.get("latest") or res.get("version") or ""), \
                str(res.get("error") or "")
        return str(res or ""), ""

    # 兜底：update.py 没有 check_remote_version 时，用它的 Updater.raw_url() 保证同源。
    try:
        url = panel_updater.Updater(
            Path(PANEL_ROOT), panel_updater.api_root_for(src), source=src).raw_url()
        parse = panel_updater.parse_version_text
        req = urllib.request.Request(
            url, headers={"User-Agent": panel_updater.USER_AGENT})
        with urllib.request.urlopen(req, timeout=15) as resp:
            text = resp.read().decode("utf-8", errors="ignore")
        latest = parse(text) if callable(parse) else ""
        return str(latest or ""), ""
    except urllib.error.HTTPError as exc:
        return "", f"读取远端版本失败：HTTP {exc.code}"
    except urllib.error.URLError as exc:
        return "", f"连不上更新源：{getattr(exc, 'reason', exc)}"
    except Exception as exc:
        return "", f"检查远端版本失败：{type(exc).__name__}: {exc}"


def _panel_update_is_newer(latest: str, current: str, include_dev: bool) -> bool:
    """比较两个版本；预发布（含 -DEV）默认不算更新，除非打开测试版开关。"""
    compare = getattr(panel_updater, "compare_versions", None)
    if callable(compare):
        try:
            delta = compare(latest, current)
            if isinstance(delta, (int, float)):
                if delta <= 0:
                    return False
                if "-DEV" in str(latest or "").upper() and not include_dev:
                    return False
                return True
        except Exception:
            pass
    # 兜底：按圆点分段比数字
    def _key(v):
        parts = re.findall(r"\d+", str(v or ""))
        return tuple(int(p) for p in parts) or (0,)
    try:
        return _key(latest) > _key(current)
    except Exception:
        return False


# =====================================================================
# 认证系统初始化
# =====================================================================

try:
    app_user_auth = AuthManager()
except RuntimeError as exc:
    # 账号表坏了：AuthManager 已经把坏文件挪到 auth.broken-*.yaml。
    # 这里直接停下并说清怎么办 —— 早先的实现是静默当成空表、重建
    # admin/admin 覆盖原文件，用户的账号和密码就这么没了。
    print("")
    print("=" * 66)
    print("[启动中止] 账号表读取失败：")
    print("  %s" % exc)
    print("")
    print("  修好那个文件再启动；或者确认不需要旧账号时，")
    print("  把 auth.broken-*.yaml 删掉、data/auth.yaml 也删掉，")
    print("  下次启动会进入首启引导页 /setup，重新设置管理员。")
    print("=" * 66)
    sys.exit(1)

# ---- 首启引导（方案 B + C）----
# 旧版这里无条件 ensure_default_admin() 建 admin/admin，还在控制台打印明文
# 默认密码。现在改成：首启（一个用户都没有、且引导从未完成）跳过自动建号，
# 走 /setup 引导页；一次性 token 只存内存、只打印到 stdout，绝不写进日志。
is_first_start = (app_user_auth.user_count() == 0 and
                  not app_user_auth.is_setup_completed())
_setup_token = None          # 一次性引导口令：仅内存，提交成功或重启即失效
if is_first_start:
    # 口令不在模块加载阶段打印（那时日志还没开始，会被顶到最上面）。
    # 改到 WebUI 启动日志段统一输出，格式与位置见 wsgi_run。
    _setup_token = secrets.token_urlsafe(24)
elif not app_user_auth.is_setup_completed():
    # 非首启保持原逻辑（此时一定有用户，ensure_default_admin 是空操作）
    app_user_auth.ensure_default_admin()

invite_mgr = InviteManager(log=log)

# =====================================================================
# 认证装饰器
# =====================================================================

def _session_revoked(username) -> bool:
    """这个 session 是不是已经被服务端吊销（改过密码 / 改过角色 / 账号已删）。

    登录时 _do_login 把用户的「会话版本号」写进 session['sv']；AuthManager 在改
    密码、改角色时给那个用户的版本号加 1，账号删了则查无此人（版本号 -1）。
    两边对不上 = 这个 session 是在那次改动之前签发的，不再认。
    老 session 没有 sv（按 0）、老账号没有 session_version（按 0），所以升级后
    已登录的人不会被集体踢下线。
    """
    try:
        return session.get('sv', 0) != app_user_auth.get_session_version(username)
    except Exception:
        # 比对本身出错按「没吊销」处理，交给后面的权限检查（它们会再查一遍用户）
        return False


def require_auth(f):
    """要求已登录的装饰器。

    和全局请求守卫 _guard_request 查的是同一件事（登录态），两道都留是纵深防御：
    装饰器只护挂了它的路由，守卫负责兜住没挂装饰器的其余路由。
    """
    @wraps(f)
    def decorated(*args, **kwargs):
        username = session.get('username')
        if not username:
            if request.is_json or request.path.startswith('/api/'):
                return jsonify({'success': False, 'message': '未登录'}), 401
            return redirect('/login')
        if _session_revoked(username):
            # 当场清掉，别让浏览器带着一个已作废的身份继续打转
            session.clear()
            if request.is_json or request.path.startswith('/api/'):
                return jsonify({'success': False, 'message': '登录已失效，请重新登录'}), 401
            return redirect('/login')
        return f(*args, **kwargs)
    return decorated


def require_admin(f):
    """要求管理员权限的装饰器"""
    @wraps(f)
    def decorated(*args, **kwargs):
        username = session.get('username')
        if not username:
            if request.is_json or request.path.startswith('/api/'):
                return jsonify({'success': False, 'message': '未登录'}), 401
            return redirect('/login')
        if not app_user_auth.check_role(username, 'admin'):
            return jsonify({'success': False, 'message': '权限不足，需要管理员权限'}), 403
        return f(*args, **kwargs)
    return decorated


def _setup_pending() -> bool:
    """是否处于「首启未初始化」状态：没有用户、且 auth.yaml 里没写过
    setup_completed。引导页只在此时可用；一旦初始化完成就永久锁定。"""
    return (app_user_auth.user_count() == 0 and
            not app_user_auth.is_setup_completed())


# =====================================================================
# 全局请求守卫
# =====================================================================
#
# 改造前插件用 register_webpage 注册的接口**一道闸都没有** —— 谁能碰到面板端口
# 谁就能调（/qqbot_api/*、/qq_lottery/api/admin/* 当时是全部敞开的，连登录都不查）。
# 这里统一收口，按三种身份放行：
#
#   1. 免登录：登录/注册/静态资源；以及 mc_console 的 /template/* 宿主接口
#      （PUBLIC_PREFIXES 那几个前缀）—— 但它**不是无条件放行**，只认两类人：
#        (a) 本机回环（127.0.0.1 / ::1，含 IPv4 映射地址）且**没带**反向代理头
#            （X-Forwarded-For / X-Real-IP / X-Forwarded-Host / Forwarded）的请求：
#            无头浏览器里渲染的模板从 127.0.0.1 直连面板取自己的 js/css、读写
#            配置，没有面板 cookie（见 core/mc/ctx.py 的 panel_base_url）。带了
#            代理头说明是外部请求经本机反代转进来的，不能当成本机渲染；
#        (b) 已登录（且没被服务端吊销），并且是管理员或拥有系统页面
#            mc_page_ext_template 的权限：模板设置页里的 iframe，同源、带 cookie，
#            没有渲染 token（见 core/mc/web/pages/template.py）。
#      两类都不是就 403。以前这三个前缀无条件放行，匿名者能改任意模板配置、
#      伪造上下文让面板去问 MC 服务器解析 PAPI（template_host 自己的「上下文
#      token」只是形状检查，手写一份就能过）。其余安全边界仍由路径穿越检查兜住。
#   2. 管理员：全通，不受插件白名单 / 系统页面名单约束
#   3. 普通用户：
#      · 插件页面与接口 —— 查「插件权限」白名单（ajax_page_owners / web_endpoint_owners）
#      · 面板自带 / mc_console 页面 —— 查「系统权限」白名单（仪表盘始终可进）
#      · /api/mc/admin/* —— 按 API_PAGE_RULES 反查该接口属于哪个页面，再查名单；
#        没有登记的接口只给管理员（fail closed）
#
# 插件归属由注册框架自动记录；MC 接口没有注册表，映射表由 core/mc/routes 维护 ——
# 新增 MC 接口时必须同时补一条 API_PAGE_RULES，否则普通用户会被 403（这是故意的）。

# 免登录路径（rule 模板，不是实际 URL）
PUBLIC_RULES = {
    '/login', '/register', '/logout',
    '/api/login', '/api/register', '/api/logout',
    # 首启引导页和它的提交接口必须免登录：此时一个用户都没有，没人能登录。
    '/setup', '/api/setup',
    '/static/<path:filename>',
}

# 面板自带的管理页：只对管理员开放（普通用户连页面壳都拿不到）。
# 它们挂在「主菜单」里（3.9.1 起没有「系统管理」分组，「面板设置」中间层也拆了），
# 但权限跟分组无关，这里按**页面名**逐条拦 —— 用户管理 + 三个设置页。
ADMIN_ONLY_PAGES = {
    'admin_users',
    'settings_system', 'settings_logs',
    # 插件管理是管理员功能：普通用户既不该进得来，也不该看到侧边栏条目
    'plugins',
}

# mc_console 是核心模块，它的接口不在插件归属表（web_endpoint_owners）里。
# 3.13.17 起「MC 服务器」可以按页面授权给普通用户，接口不再整块按前缀封死，
# 而是按 core/mc/routes/__init__.py 的 API_PAGE_RULES 逐条对页面 —— 未登记的
# 接口仍然只给管理员（fail closed）。
MC_API_PREFIX = '/api/mc/admin/'

# SSE 主题 → 需要的系统页面权限。MC 页面能授权给普通用户后，实时推送也得跟着
# 页面走，否则页面进来了收不到更新。'log' 只服务管理员的面板日志页，不在表里
# （不在表里 = 管理员专属）。
SSE_TOPIC_PAGES = {
    'mc-state': {'mc_home'},
    'perf': {'mc_page_stats_perf'},
    'console-out': {'mc_page_cmd_console'},
    'feedback': {'mc_page_ext_feedback'},
}

# mc_console 的模板渲染接口：使用者是无头浏览器里的模板，没有面板登录 cookie。
# 安全边界由路径穿越检查 + 渲染上下文 token 兜住（见 core/mc/routes/template_host.py），
# 再加上下面 _template_route_allowed() 这一道来源检查。
PUBLIC_PREFIXES = MC_PUBLIC_PREFIXES

#: /template/* 的新守卫只认这个路径前缀（PUBLIC_PREFIXES 三个前缀都在它下面）
TEMPLATE_PREFIX = '/template/'
#: 经反向代理转进来的请求几乎都会带其中一个头（nginx 默认写 X-Real-IP /
#: X-Forwarded-For）；直连面板的无头浏览器不会带。带了就**不认作本机渲染**。
_PROXY_HEADERS = ('X-Forwarded-For', 'X-Real-IP', 'X-Forwarded-Host', 'Forwarded')
#: 模板设置页 iframe 需要的系统页面权限（管理员通过 can_use_page 自动放行）
TEMPLATE_PAGE_PERMISSION = 'mc_page_ext_template'

# 未登录时该跳登录页的规则 —— 只有这几个是给人看的 HTML 页面。
# 其余一律 401 JSON：插件接口全是 AJAX 调的，回一个 302 会让 fetch 跟着跳到
# 登录页、拿到一坨 HTML 再去 JSON.parse，报出来的错和真正的原因八竿子打不着。
HTML_RULES = {'/', '/main', '/page/<page_name>'}


def _forbidden(message: str):
    """403。统一返回 JSON —— 页面也是经 AJAX 注入 #content-container 的，
    前端会把 message 显示出来，比丢一个裸 HTML 错误页好看。"""
    return jsonify({'success': False, 'message': message}), 403


def _template_route_allowed() -> bool:
    """/template/* 这次请求放不放。两类合法使用者见 _guard_request 上方大注释。

    (a) request.remote_addr 是回环地址（127.0.0.1 / ::1，含 IPv4 映射形式）并且
        没带代理头 —— 无头浏览器里正在渲染的模板（它没有面板 cookie）；
    (b) 已登录（且没被服务端吊销），并且是管理员或拥有 mc_page_ext_template
        系统页面权限 —— 已登录用户浏览器模板设置页里的 iframe（没有渲染 token）。

    **request.remote_addr 在反向代理场景下不可靠**（前面挂了 nginx 而它没传
    X-Forwarded-For 时，这里看到的是 nginx 的回环地址），所以 (a) 必须同时检查
    代理头；绝不能用客户端可伪造的 X-Forwarded-For 来「证明」请求来自本机。
    """
    addr = request.remote_addr or ''
    if addr in ('127.0.0.1', '::1', '::ffff:127.0.0.1'):
        if not any(h in request.headers for h in _PROXY_HEADERS):
            return True
    username = session.get('username')
    if username and not _session_revoked(username):
        # can_use_page 对管理员直接短路返回 True，正好覆盖「管理员」这一支
        return app_user_auth.can_use_page(username, TEMPLATE_PAGE_PERMISSION)
    return False


@app.before_request
def _guard_request():
    rule = request.url_rule
    if rule is None:
        return None                     # 没匹配上任何路由，交给 Flask 出 404

    path = rule.rule

    # 首启未初始化：面板页面（含 / 和 /login）一律先去引导页。
    # 必须放在 PUBLIC_RULES 放行之前 —— /login 本身是免登录的，否则这里
    # 会先被放行，用户就看到一个「没有任何账号」的死登录页。
    if _setup_pending() and (path in HTML_RULES or path == '/login'):
        return redirect('/setup')

    if path in PUBLIC_RULES:
        return None

    # /template/* 的来源校验必须查在 PUBLIC_PREFIXES 放行**之前**：
    # 既不是本机回环渲染、也没有模板页面权限的匿名请求一律 403。
    if path.startswith(TEMPLATE_PREFIX) and not _template_route_allowed():
        return _forbidden('模板接口只对本机渲染进程或已授权用户开放')

    if path.startswith(PUBLIC_PREFIXES):
        return None

    username = session.get('username')
    if not username:
        if path in HTML_RULES:
            return redirect('/login')
        return jsonify({'success': False, 'message': '未登录'}), 401

    # 会话是否已被服务端吊销（改密码 / 改角色 / 账号被删）。
    # 必须放在「取到 username 之后、判断管理员之前」：session['role'] 是登录时的
    # 快照，被降级的管理员带着旧 cookie 还会带着 role=admin；这里对一遍版本号
    # 就能当场清掉 session，不让他继续走后面的管理员全通分支。
    if _session_revoked(username):
        session.clear()
        if path in HTML_RULES:
            return redirect('/login')
        return jsonify({'success': False, 'message': '登录已失效，请重新登录'}), 401

    if app_user_auth.get_role(username) == 'admin':
        return None

    # ---- 以下只针对普通用户 ----

    # 核心模块的管理接口（mc_console）：按「接口 → 页面」表校验。
    # 未登记的接口只给管理员（例如 about / migrate 这类没有页面对应的）。
    if path.startswith(MC_API_PREFIX):
        allowed = mc_pages_for_api(path, request.args)
        if allowed is None:
            return _forbidden('该接口只对管理员开放')
        if allowed is MC_API_ANY_PAGE:
            # 各页共用的下拉数据（服务器 / 群列表）：有任意一个 MC 页面权限即可
            if not app_user_auth.get_pages(username):
                return _forbidden('你没有该模块的系统权限')
        elif not any(app_user_auth.can_use_page(username, p) for p in allowed):
            return _forbidden('你没有该页面的系统权限')
        return None

    # 页面：/page/<page_name>
    if path == '/page/<page_name>':
        page = (request.view_args or {}).get('page_name')
        if page in ADMIN_ONLY_PAGES or _page_group(page) in ADMIN_ONLY_GROUPS:
            return _forbidden('该页面只对管理员开放')
        owner = app_state.ajax_page_owners.get(page)
        if owner:
            if not app_user_auth.can_use_plugin(username, owner):
                return _forbidden(f'你没有「{owner}」插件的使用权限')
            return None
        # 面板自带 / mc_console 页面：普通用户按「系统权限」白名单。
        # 历史别名先换成现役页面 key，别让老书签绕过授权。
        page_key = mc_console.canonical_page(page)
        if page_key in _system_page_keys() and not _can_use_system_page(username, page_key):
            return _forbidden('你没有该页面的系统权限')
        return None

    # 插件接口：URL 路径就是注册时的 endpoint，直接查归属
    owner = app_state.web_endpoint_owners.get(path)
    if owner:
        # 整组管理员可见的插件（MC 服务器栏目），其接口也一并对普通用户关闭 ——
        # 否则页面进不去、接口却还能调，等于没拦。
        if _owner_group(owner) in ADMIN_ONLY_GROUPS:
            return _forbidden('该模块只对管理员开放')
        if not app_user_auth.can_use_plugin(username, owner):
            return _forbidden(f'你没有「{owner}」插件的使用权限')
    return None


# =====================================================================
# Flask 路由
# =====================================================================

# ---- 登录相关（公开） ----

# =====================================================================
# 登录失败限速
# =====================================================================
# /api/login 免登录，以前能无限次试密码。现在按「用户名 + 客户端 IP」记连续失败：
# 满 5 次进锁定，之后每多失败一次锁定时长翻倍（30s → 60s → 120s …，上限 15 分钟）；
# 登录成功清零。锁定期间不校验密码，直接 HTTP 429 + 剩余秒数。
#
# 粒度选「用户名 + IP」而不是只按其中一项：只按 IP，一个公司/NAT 出口有人输错，
# 全员登不了；只按用户名，知道管理员名字就能把他永久锁在门外（拒绝服务）。
# 两个维度都占才锁，攻击者得同时换 IP 和换用户名。
#
# **IP 取 request.remote_addr，在反向代理场景下这个值不可靠**：面板前面挂了 nginx
# 而 nginx 没传 X-Forwarded-For（或面板没采信它）时，这里看到的是 nginx 的地址，
# 所有外部访客共用一个桶；反过来直接暴露时 X-Forwarded-For 是客户端想写什么就
# 写什么的，所以这里**绝不读 X-Forwarded-For** —— 宁可限速做「粗」，也不给伪造
# 请求头的人留绕过的口子。
#
# 进程内字典 + 一把锁，重启清零（可接受：重启后最多再试 5 次）。参考
# core/mc/sync.py 的 _send_window：表长到阈值才扫一遍过期项，登录路径平时不扫。

_LOGIN_MAX_FAILS = 5                        # 连续失败这么多次开始锁
_LOGIN_LOCK_BASE = 30.0                     # 第 5 次失败锁 30 秒
_LOGIN_LOCK_MAX = 15 * 60.0                 # 封顶 15 分钟
_LOGIN_FAIL_TTL = 30 * 60.0                 # 锁过期后这么久没再失败，清掉整条记录
_LOGIN_FAIL_SWEEP_AT = 500                  # 表长到这个数就顺手扫一遍过期项

#: (用户名, IP) -> {"count": 连续失败次数, "last": 最近失败时刻(monotonic),
#:                  "locked_until": 锁到什么时候(monotonic)，0 = 没锁}
_login_fails: dict = {}
_login_fails_lock = threading.Lock()


def _login_lock_remaining(key, now: float) -> float:
    """这个（用户名, IP）还剩几秒不能登录；没锁返回 0。调用方需持锁。"""
    item = _login_fails.get(key)
    if not item:
        return 0.0
    return max(0.0, item["locked_until"] - now)


def _login_sweep_locked(now: float) -> None:
    """清掉过期项；顺带给表长设个硬上限，防止随机用户名刷爆内存。调用方需持锁。"""
    if len(_login_fails) < _LOGIN_FAIL_SWEEP_AT:
        return
    for k in [k for k, it in _login_fails.items()
              if now - max(it["last"], it["locked_until"]) > _LOGIN_FAIL_TTL]:
        _login_fails.pop(k, None)
    if len(_login_fails) > _LOGIN_FAIL_SWEEP_AT * 2:
        # 高频撞库下 TTL 清理追不上新增，保留最近的一批，别让内存一直涨
        oldest = sorted(_login_fails, key=lambda k: _login_fails[k]["last"])
        for k in oldest[:len(_login_fails) - _LOGIN_FAIL_SWEEP_AT]:
            _login_fails.pop(k, None)


def _login_record_failure(key) -> float:
    """记一次失败，返回这次失败之后要锁的秒数（0 = 还没到锁定门槛）。"""
    now = time.monotonic()
    with _login_fails_lock:
        item = _login_fails.get(key)
        if item is None:
            item = {"count": 0, "last": now, "locked_until": 0.0}
            _login_fails[key] = item
        item["count"] += 1
        item["last"] = now
        lock = 0.0
        if item["count"] >= _LOGIN_MAX_FAILS:
            # 30s × 2^(超出的次数)，封顶 15 分钟。
            # 指数钳到 5（30×32=960s > 900s 上限），免得撞库几万次后
            # 2**大数 转 float 溢出把 /api/login 打成 500（限速反而失效）
            exponent = min(item["count"] - _LOGIN_MAX_FAILS, 5)
            lock = min(_LOGIN_LOCK_BASE * (2 ** exponent), _LOGIN_LOCK_MAX)
            item["locked_until"] = now + lock
        _login_sweep_locked(now)
        return lock


def _login_clear(key) -> None:
    with _login_fails_lock:
        _login_fails.pop(key, None)


def _do_login(username: str, password: str):
    """校验用户名密码，成功则写入登录 session。

    HTML 路由与 AJAX 路由共用，路由层只负责把结果摆成各自的响应格式。
    返回 (ok, 结果, 状态码)：ok=True 时结果是用户名、状态码 None；
    失败时结果是给用户看的错误信息、状态码是配套的 HTTP 码（含锁定时 429）。
    """
    username = (username or '').strip()
    password = password or ''
    if not username or not password:
        return False, '用户名和密码不能为空', 400

    # 失败限速：锁定期内不校验密码，直接 429（见上方大注释）
    ip = request.remote_addr or ''
    key = (username, ip)
    now = time.monotonic()
    with _login_fails_lock:
        remaining = _login_lock_remaining(key, now)
    if remaining > 0:
        return False, f'登录尝试过于频繁，请 {math.ceil(remaining)} 秒后再试', 429

    if app_user_auth.verify_password(username, password):
        # 会话版本号：服务端改密码 / 改角色后拿它作废这个 session。
        # -1 表示用户不存在（极端竞态：密码刚验完账号就被删了），不能给它签发会话。
        sv = app_user_auth.get_session_version(username)
        if sv < 0:
            return False, '用户不存在', 401
        # 标成 permanent，让 PERMANENT_SESSION_LIFETIME（auth.session_timeout_hours）
        # 生效；不标的话 Flask 只发会话 cookie，关浏览器之前永远不过期。
        session.permanent = True
        session['username'] = username
        session['role'] = app_user_auth.get_role(username)
        session['sv'] = sv
        _login_clear(key)
        log.info(f"用户 {username} 登录成功")
        return True, username, None
    log.warning(f"用户 {username} 登录失败（IP {ip}）")
    lock = _login_record_failure(key)
    if lock:
        # 锁定开始的那一刻记一条 WARNING，方便排查撞库 / 误锁
        log.warning(f"用户 {username}（IP {ip}）连续登录失败达到上限，"
                    f"锁定 {int(lock)} 秒")
    return False, '用户名或密码错误', 401


def _do_register(username: str, password: str, invite_code: str):
    """注册新用户（含邀请码校验与消耗）。返回值格式同 `_do_login`。

    HTML 路由与 AJAX 路由共用，路由层只负责把结果摆成各自的响应格式。
    """
    if not ENABLE_REGISTRATION:
        return False, '当前未开放注册', 403
    username = (username or '').strip()
    password = password or ''
    invite_code = (invite_code or '').strip() if REQUIRE_INVITE else ''
    ok, reason = validate_username(username)
    if not ok:
        return False, reason, 400
    if not password:
        return False, '密码不能为空', 400
    if len(password) < 4:
        return False, '密码至少 4 位', 400
    if REQUIRE_INVITE and not invite_code:
        return False, '需要邀请码', 400
    if REQUIRE_INVITE:
        valid, reason = invite_mgr.validate(invite_code)
        if not valid:
            return False, f'邀请码无效: {reason}', 400
    if app_user_auth.user_exists(username):
        return False, '用户名已存在', 409
    if not app_user_auth.create_user(username, password, role=DEFAULT_ROLE):
        return False, '注册失败', 500
    if REQUIRE_INVITE and invite_code:
        # use() 会在锁内重新校验 + 计数 + 落盘；没核销成（并发注册把一次性码
        # 抢先用掉了）就撤回刚建的用户 —— 否则等于凭失效的码白得一个账号
        used, reason = invite_mgr.use(invite_code, used_by=username)
        if not used:
            app_user_auth.delete_user(username)
            return False, f'邀请码无效: {reason}', 400
    log.info(f"新用户注册: {username} (角色: {DEFAULT_ROLE})")
    return True, username, None


@app.route('/login', methods=['GET'])
def login_page():
    """登录页面。提交走 /api/login（fetch JSON），这里只出页面壳。"""
    if 'username' in session:
        return redirect('/')
    return render_template('login.html')


@app.route('/setup', methods=['GET'])
def setup_page():
    """首启引导页。初始化完成后一律不可用（回到登录页）。"""
    if not _setup_pending():
        return redirect('/login')
    return render_template('setup.html')


@app.route('/api/setup', methods=['POST'])
def api_setup():
    """首启引导提交：校验一次性 token 后创建第一个管理员。

    前端契约：body {token, username, password, confirm}，
    返回 {success, message}。token 只存内存、提交成功或重启即失效；
    真正的「无用户且未初始化」二次检查与创建在 AuthManager 的锁内完成。
    """
    global _setup_token
    if not _setup_pending():
        return jsonify({'success': False, 'message': '初始化已完成，引导页不可用'}), 403

    data = request.get_json(silent=True) or {}
    token = str(data.get('token') or '')
    if (not _setup_token or not secrets.compare_digest(
            token.encode('utf-8'), _setup_token.encode('utf-8'))):
        return jsonify({'success': False, 'message': '引导口令无效或已失效'}), 403

    username = str(data.get('username') or '').strip()
    password = str(data.get('password') or '')
    confirm = str(data.get('confirm') or '')
    ok, reason = validate_username(username)
    if not ok:
        return jsonify({'success': False, 'message': reason}), 400
    if len(password) < 4:
        return jsonify({'success': False, 'message': '密码至少 4 位'}), 400
    if password != confirm:
        return jsonify({'success': False, 'message': '两次输入的密码不一致'}), 400
    if app_user_auth.user_exists(username):
        return jsonify({'success': False, 'message': '用户名已存在'}), 409

    # 锁内二次检查 + 创建管理员(role=admin) + 写 meta.setup_completed=true
    if not app_user_auth.setup_initial_admin(username, password, role="admin"):
        return jsonify({'success': False, 'message': '初始化失败：已完成初始化或已有用户'}), 409

    _setup_token = None                      # 一次性口令立即失效，重启也不会复活
    log.info("首启引导完成，已创建管理员 %s" % username)
    return jsonify({'success': True, 'message': '管理员已创建，请登录'})


@app.route('/register', methods=['GET'])
def register_page():
    """注册页面。提交走 /api/register（fetch JSON），这里只出页面壳。"""
    if not ENABLE_REGISTRATION:
        return redirect('/login')
    return render_template('register.html', require_invite=REQUIRE_INVITE)


# 只收 POST：GET 登出会被第三方页面 <img src=".../logout"> 之类跨域请求触发 CSRF 登出。
# 前端登出按钮实际调的是 /api/logout（POST），这个页面路由只保留给表单/显式 POST。
@app.route('/logout', methods=['POST'])
def logout():
    """登出"""
    username = session.pop('username', None)
    session.pop('role', None)
    if username:
        log.info(f"用户 {username} 已登出")
    return redirect('/login')


# ---- 受保护路由 ----

@app.route('/', methods=['GET', 'POST'])
@require_auth
def index():
    return redirect('/main')


@app.route('/main', methods=['GET', 'POST'])
@require_auth
def main_page():
    return render_template('base.html')


#: 页面片段的缓存策略：存下来，但每次都必须拿 ETag 回来验证（命中就 304 空响应）
_PAGE_CACHE_CONTROL = 'no-cache'


def _etag_matches(header_value, etag: str) -> bool:
    """请求的 If-None-Match 里有没有匹配这个 ETag。支持逗号列表、`*` 和 W/ 弱比较前缀。"""
    if not header_value:
        return False
    for raw in header_value.split(','):
        tag = raw.strip()
        if tag == '*':
            return True
        if tag.startswith('W/'):
            tag = tag[2:].strip()
        if tag == etag:
            return True
    return False


def _page_fragment_response(html: str):
    """给页面片段算 ETag，命中 If-None-Match 就回 304 空响应。

    ETag 基于**压缩前**的 utf-8 字节做 sha1：下面的 `_gzip_response` after_request
    只处理 200（304 直接跳过，绝不会把正文塞回去），而且压缩不改变 ETag —— 请求
    头带 If-None-Match 时比对的就是同一个值，gzip 与 304 两者兼容。

    页面片段在一次运行内内容是稳定的：mc_console 的页面是进程内缓存字符串，面板
    自带的 5 个 Jinja 页也是静态模板（只有静态资源版本号，mtime 不变就不变）。
    所以切回看过的页面必命中 304，省掉每页 70~110KB（gzip 后 10~30KB）正文。
    插件重载重新注册页面后内容变了，sha1 跟着变，浏览器自动拿新内容。
    """
    resp = Response(html, mimetype='text/html')
    etag = '"' + hashlib.sha1(html.encode('utf-8')).hexdigest() + '"'
    resp.headers['ETag'] = etag
    resp.headers['Cache-Control'] = _PAGE_CACHE_CONTROL
    if _etag_matches(request.headers.get('If-None-Match'), etag):
        # Werkzeug 对 304 会自动去掉 Content-Length / Content-Type 等实体头，
        # 且 get_app_iter() 返回空迭代器 —— 响应体一定是空的
        not_modified = Response(status=304)
        not_modified.headers['ETag'] = etag
        not_modified.headers['Cache-Control'] = _PAGE_CACHE_CONTROL
        not_modified.headers['Vary'] = 'Accept-Encoding'
        return not_modified
    return resp


@app.route('/page/<page_name>')
@require_auth
def load_page(page_name):
    templates_map = {
        'dashboard': 'dashboard.html',
        'settings_system': 'settings_system.html',
        'settings_logs': 'settings_logs.html',
        'admin_users': 'admin_users.html',
        # 「插件管理」独立成顶级页面了（原先塞在系统设置页里）
        'plugins': 'plugins.html',
    }
    if page_name in templates_map:
        return _page_fragment_response(render_template(templates_map[page_name]))

    # mc_console（核心模块）的页面：显式走它的取 HTML 接口，不经过插件注册表。
    html = mc_console.page_html(page_name)
    if html is not None:
        return _page_fragment_response(html) if isinstance(html, str) else html

    if page_name in app_state.ajax_webpages:
        body = app_state.ajax_webpages[page_name]
        return _page_fragment_response(body) if isinstance(body, str) else body
    return render_template('404.html')


@app.route('/api/sidebar')
@require_auth
def get_sidebar():
    # 分组、组内顺序、显示/隐藏都在服务端算好（见 build_sidebar_items），
    # 前端只管照着渲染 —— 布局是存在服务端的，不能让每个浏览器各算各的。
    # 按角色筛也在这里：普通用户看不到面板管理页和没权限的插件。
    return jsonify({'groups': build_sidebar_items(session.get('username'))})


@app.route('/api/user')
@require_auth
def api_user():
    """获取当前登录用户信息"""
    username = session.get('username')
    return jsonify({
        'success': True,
        'username': username,
        'role': session.get('role', 'user')
    })


# ---- 「系统信息」卡片要的三个值：psutil / platform 都给不全，按平台各读各的。
#      这三个值一次启动内不会变，缓存住，省得每次轮询都去读文件。----

@lru_cache(maxsize=1)
def _cpu_model() -> str:
    """处理器型号。Linux 翻 /proc/cpuinfo 的 model name，Windows 读注册表
    （platform.processor() 在 Windows 上只会给 "Intel64 Family 6 Model 158 …"
    这种没法看的东西），其余平台退回 platform.processor()。"""
    try:
        if platform.system() == 'Windows':
            import winreg
            with winreg.OpenKey(
                    winreg.HKEY_LOCAL_MACHINE,
                    r'HARDWARE\DESCRIPTION\System\CentralProcessor\0') as key:
                return str(winreg.QueryValueEx(key, 'ProcessorNameString')[0]).strip()
        with open('/proc/cpuinfo', encoding='utf-8', errors='ignore') as f:
            for line in f:
                if line.lower().startswith('model name'):
                    return line.split(':', 1)[1].strip()
    except Exception:
        pass
    try:
        return (platform.processor() or '').strip()
    except Exception:
        return ''


@lru_cache(maxsize=1)
def _os_display_name() -> str:
    """操作系统。Linux 上要的是发行版名（Ubuntu 24.04.1 LTS），
    platform.system() 那句干巴巴的 "Linux" 看不出是哪个系统。"""
    try:
        if os.path.exists('/etc/os-release'):
            with open('/etc/os-release', encoding='utf-8', errors='ignore') as f:
                for line in f:
                    if line.startswith('PRETTY_NAME='):
                        return line.split('=', 1)[1].strip().strip('"')
    except Exception:
        pass
    try:
        if platform.system() == 'Windows':
            return f"{platform.system()} {platform.release()}"
        return platform.platform()
    except Exception:
        return '未知'


@lru_cache(maxsize=1)
def _kernel_version() -> str:
    """系统内核。Linux 上 uname -r 给的是 6.8.0-142-generic，尾巴上那截
    -generic / -amd64 / -aws 是发行版的 flavor 后缀，面板上显示成
    linux-6.8.0-142 就够看了；Windows 上是 NT 版本号（10.0.26200）。"""
    try:
        if platform.system() == 'Windows':
            return platform.version()
        release = platform.release()
        if platform.system() == 'Linux':
            # 只取「主.次.修订[-ABI]」这一段，后面全丢掉
            m = re.match(r'\d+(?:\.\d+)*(?:-\d+)?', release)
            return 'linux-' + (m.group(0) if m else release)
        return release
    except Exception:
        return '未知'


# ---- 仪表盘要的网卡 / 磁盘采样 ----

# 网速要的是「每秒多少字节」，而 psutil 只给累计字节数，得自己留一份上次的采样相减。
# 这个状态只能挂在模块上：`/api/system` 是个无状态的视图函数，存不住东西。
# 键是网卡名，值是 (采样时刻, 累计发送, 累计接收)。
_NET_LAST = {}

# ---- 系统资源折线图的后台采样 ----
#
# 折线图要画「最近 60 个点」（= 前端 dashboard.html 的 HISTORY），这些点原来
# 全存在**浏览器**里 —— 一刷新页面就清零，图从空白重新画。用户看到的就是
# 「每次刷新都要重新等一会儿才有曲线」。
#
# 现在改成：面板启动时起一个后台任务按固定节奏采样，采样结果存在**服务端**
# 内存里（三个 deque，各留 60 个点，几 KB），`/api/system` 一起返回。前端
# 拿到就画，接着新数据往后滚 —— 刷新页面不用从头再来。
#
# 纯内存、不落盘、不读任何历史文件：面板刚启动时曲线是空的（本来就没数据），
# 重启后又从零开始。
#
# 为什么必须由后台固定节奏采样：`psutil.cpu_percent(interval=None)` 取的是
# 「距上次调用以来的平均占用」，谁调用它就等于把计时器的起点推后 —— 如果让
# 前端请求来采样，每次刷新页面都会把平均值重置，前端自己轮询还会互相干扰。
# 固定节奏后台采，值才连续。

#: 采样点数，与前端 dashboard.html 的 HISTORY 一致（不多留，显示不了那么多）。
#: 每秒一个点，30 个点 = 30 秒跨度 —— 折线图的时间轴标「实时 / 10秒前 /
#: 20秒前 / 30秒前」四个刻度，正好覆盖这一段。
SYS_SERIES_LEN = 30

#: 三条曲线各自的采样队列：cpu（百分比）、mem（百分比）、net（收发合计 字节/秒）
_SYS_SERIES = {
    'cpu': deque(maxlen=SYS_SERIES_LEN),
    'mem': deque(maxlen=SYS_SERIES_LEN),
    'net': deque(maxlen=SYS_SERIES_LEN),
}

#: 最近一次采样的完整结果（数字部分给「系统资源」卡显示，曲线部分在上面三条队列里）
_SYS_LATEST = {}


def _sample_system():
    """采一次系统资源，填进队列。返回这一次的完整采样。

    由后台任务按固定节奏调用。`psutil` 读的都是内核里的现成计数，很轻。
    """
    mem = psutil.virtual_memory()
    cpu_percent = psutil.cpu_percent(interval=None)

    # 网卡：沿用仪表盘的选择逻辑（配置里指定的那块，或流量最大的那块）
    panel_cfg = get_panel_config()
    interfaces = _net_interfaces()
    iface = _pick_interface(
        interfaces, str(panel_cfg.get('dashboard_net_interface') or '').strip())
    if iface:
        sent, recv = _net_speed(iface)
        net = {
            'interface': iface['name'],
            'sent_speed': round(sent, 1),
            'recv_speed': round(recv, 1),
            'sent_total': iface['sent_total'],
            'recv_total': iface['recv_total'],
        }
    else:
        net = None

    sample = {
        'cpu_percent': cpu_percent,
        'memory_total': mem.total,
        'memory_used': mem.used,
        'memory_percent': mem.percent,
        'net': net,
    }

    _SYS_SERIES['cpu'].append(float(cpu_percent or 0.0))
    _SYS_SERIES['mem'].append(float(mem.percent or 0.0))
    _SYS_SERIES['net'].append(
        float((net['sent_speed'] if net else 0) + (net['recv_speed'] if net else 0)))
    _SYS_LATEST.clear()
    _SYS_LATEST.update(sample)
    return sample


def _system_series():
    """三条曲线的历史采样，给前端画折线图。"""
    return {
        'cpu': list(_SYS_SERIES['cpu']),
        'mem': list(_SYS_SERIES['mem']),
        'net': list(_SYS_SERIES['net']),
    }


# 虚拟网卡不进下拉框：服务器上装了 docker 会凭空多出 docker0 / veth* / br-*，
# 列在「切换仪表盘网卡」里纯属噪声。tun / tap / wg 有可能是用户真在用的 VPN 口，
# 留着。注意 `lo` 只按**全名**匹配 —— 老 Windows 的网卡叫 "Local Area Connection"，
# 按前缀匹就把人家唯一的网卡滤没了。
_NET_SKIP_EXACT = ('lo', 'lo0')
_NET_SKIP_PREFIX = ('veth', 'docker', 'br-', 'virbr', 'vmnet', 'utun')


def _is_virtual_nic(name: str) -> bool:
    n = (name or '').strip().lower()
    if not n or 'loopback' in n or n in _NET_SKIP_EXACT:
        return True
    return n.startswith(_NET_SKIP_PREFIX)


def get_lan_ip() -> str:
    """挑一个最像「主网卡」的局域网 IPv4，仅用于启动日志展示。

    复用 _is_virtual_nic() 滤掉 docker/veth 等虚拟口；只收 AF_INET；
    排除 127.0.0.1 和 169.254.*；优先 isup 的网卡，再按累计流量排序。
    取不到就返回空串 —— 这是纯展示信息，任何异常都不能影响面板启动。
    """
    try:
        addrs = psutil.net_if_addrs()
    except Exception:
        addrs = {}
    try:
        stats = psutil.net_if_stats()
    except Exception:
        stats = {}
    try:
        counters = psutil.net_io_counters(pernic=True)
    except Exception:
        counters = {}

    def _traffic(name):
        c = (counters or {}).get(name)
        if not c:
            return 0
        try:
            return int(c.bytes_sent) + int(c.bytes_recv)
        except Exception:
            return 0

    candidates = []
    for name, entries in (addrs or {}).items():
        if _is_virtual_nic(name):
            continue
        st = (stats or {}).get(name)
        if not getattr(st, 'isup', False):
            continue
        for e in entries or []:
            if getattr(e, 'family', None) != socket.AF_INET:
                continue
            ip = getattr(e, 'address', '') or ''
            if not ip or ip.startswith('127.') or ip.startswith('169.254.'):
                continue
            candidates.append((_traffic(name), ip))
            break                       # 一块网卡只取第一个 IPv4
    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]

    # 兜底：UDP connect 不真的发包，只是让内核选出出口网卡和本机 IP
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
        finally:
            s.close()
        if ip and not ip.startswith('127.') and not ip.startswith('169.254.'):
            return ip
    except Exception:
        pass
    return ""


def _net_interfaces():
    """所有真实网卡 + 累计流量，按累计流量从大到小排（下拉框按这个顺序列，
    自动选择也取第一个）。拿不到就返回空列表 —— 虚拟机里可能一块网卡都没有。"""
    try:
        counters = psutil.net_io_counters(pernic=True)
    except Exception:
        return []
    try:
        stats = psutil.net_if_stats()
    except Exception:
        stats = {}

    out = []
    for name, c in counters.items():
        if _is_virtual_nic(name):
            continue
        st = stats.get(name)
        out.append({
            'name': name,
            'sent_total': int(c.bytes_sent),
            'recv_total': int(c.bytes_recv),
            'is_up': bool(getattr(st, 'isup', False)),
            'speed_mbps': int(getattr(st, 'speed', 0) or 0),
        })
    out.sort(key=lambda x: x['sent_total'] + x['recv_total'], reverse=True)
    return out


def _pick_interface(interfaces, want: str):
    """选中要显示的那块网卡。指定了就用指定的；指定的那块已经拔了（名字对不上）
    就悄悄退回自动 —— 配置里留着一个不存在的网卡不该让仪表盘空着。"""
    for it in interfaces:
        if want and it['name'] == want:
            return it
    pool = [it for it in interfaces if it['is_up']] or interfaces
    if not pool:
        return None
    return max(pool, key=lambda x: x['sent_total'] + x['recv_total'])


def _net_speed(iface: dict):
    """(发送, 接收) 字节/秒。第一次采样没有参照，只能是 0。"""
    name = iface['name']
    now = time.time()
    last = _NET_LAST.get(name)
    _NET_LAST[name] = (now, iface['sent_total'], iface['recv_total'])
    if not last:
        return 0.0, 0.0
    dt = now - last[0]
    if dt <= 0:
        return 0.0, 0.0
    # 网卡重连、系统休眠之后累计值会倒退，负数一律按 0 算。
    # 间隔就是仪表的刷新间隔（可能被设成 30/60 秒），所以这里给的是
    # 「距上次采样这段时间的平均速率」，不是瞬时值。
    return (max(0.0, (iface['sent_total'] - last[1]) / dt),
            max(0.0, (iface['recv_total'] - last[2]) / dt))


# 磁盘采样时跳过的文件系统。psutil 的 all=False 已经滤掉了 /proc/filesystems 里
# 那批 nodev 的，但服务器上还会有 snap 的 squashfs、容器的 overlay，
# 以及一堆 /dev/loop 设备 —— 它们不是「硬盘」。
_DISK_SKIP_FSTYPE = ('squashfs', 'overlay', 'aufs', 'tmpfs', 'devtmpfs',
                     'proc', 'sysfs', 'cgroup', 'cgroup2', 'ramfs', 'autofs')
_DISK_SKIP_MOUNT = ('/snap', '/var/snap', '/run/snapd')


def _disk_list():
    """所有真实分区的用量。多硬盘就全部列出来 —— 仪表盘上一块盘一行纯文字。

    这里**不再截断**（曾经最多 6 块）：盘多了会挡住新插的 U 盘，而「哪些盘要显示」
    已经交给「系统设置 → 仪表盘磁盘」那个勾选列表了，该藏哪块由用户说了算，
    不该由一个写死的数字决定。
    """
    try:
        parts = psutil.disk_partitions(all=False)
    except Exception:
        return []

    out, seen = [], set()
    for p in parts:
        mount = (p.mountpoint or '').strip()
        if not mount or (p.fstype or '').lower() in _DISK_SKIP_FSTYPE:
            continue
        if 'cdrom' in (p.opts or '') or mount.startswith(_DISK_SKIP_MOUNT):
            continue
        if p.device and p.device in seen:
            continue                # 同一个设备挂到多个点，只算一次
        try:
            usage = psutil.disk_usage(mount)
        except Exception:
            continue                # 没权限读、或者盘刚拔掉
        if not usage.total:
            continue
        seen.add(p.device)
        out.append({
            'name': mount,
            'device': p.device,
            'fstype': p.fstype,
            'total': int(usage.total),
            'used': int(usage.used),
            'percent': round(float(usage.percent), 1),
        })
    out.sort(key=lambda x: x['name'])
    return out


@app.route('/api/system')
@require_auth
def api_system():
    """
    面板所在机器的资源快照。只读，给仪表盘的「系统资源」和「系统信息」卡片用。

    与 `CoreAPI.get_system_resources()` 的分工：那边是给插件的轻量资源字典
    （CPU / 内存 / 磁盘几个数就完事）；本函数是仪表盘专用的大合集 —— 系统信息
    （系统名 / 内核 / CPU 型号）、逐盘清单、网速采样、面板自己的名字版本、
    mc_console 数据简报都在这里，一次请求把仪表盘要画的东西带全。

    **CPU / 内存 / 网速的数值来自后台采样**（`_sample_system`，每秒一次），
    本函数只读不采 —— 采样节奏必须固定，否则 `psutil.cpu_percent(interval=None)`
    的「距上次调用以来的平均」会被请求打乱，前端自己轮询还会互相干扰。
    顺带把三条曲线的历史采样一起返回，前端刷新页面不用从零开始画折线图。
    """
    try:
        body = _system_body()
        return jsonify(body)
    except Exception as e:
        log.error(f"读取系统资源失败: {type(e).__name__}: {e}")
        return jsonify({'success': False, 'message': f'读取失败: {type(e).__name__}: {e}'}), 500


# =====================================================================
# SSE：面板 → 浏览器的实时推送
# =====================================================================
# 浏览器侧原来全是 HTTP 轮询（仪表盘 1 秒 / MC 服务器页 10 秒 / 性能页 5 秒 /
# 日志页 2 秒 / 远程命令页 3 秒 / 反馈页 15 秒）。这些延迟全是「两次轮询之间的
# 空窗」，不是传输慢。SSE 是一条长连接，面板随时往里写事件，浏览器
# EventSource 收到即刷新。
#
# topics（浏览器按需订阅，/api/stream?topics=sys,mc-state）：
#   sys          1 秒  —— 仪表盘全量数据（= /api/system 的响应体，推数据）
#   mc-state     15 秒兜底 + 桥的 mc.* 事件即时 —— 信号，页面拉 /api/mc/admin/state
#   perf          5 秒 —— 信号，性能页实时档拉 lite 数据
#   log          15 秒兜底 + 新日志即时 —— 信号（带最新 seq），日志页拉增量
#   console-out   5 秒兜底 + 新命令输出即时 —— 信号，远程命令页拉增量
#   feedback     15 秒兜底 + 工单事件即时 —— 信号，反馈页刷新
#
# 非管理员订阅管理员专属 topic 会被静默忽略（见 sse_hub.ADMIN_TOPICS）。

#: 每个 topic 的兜底推信号间隔（秒）。SSE 信号丢了 / 页面刚连上，靠它保证
#: 最终一定刷新。数据型 sys 每秒推（本身就是采样节奏）。
_SSE_INTERVALS = {
    'sys': 1.0,
    'perf': 5.0,
    'console-out': 5.0,
    'mc-state': 15.0,
    'log': 15.0,
    'feedback': 15.0,
}


def _sse_payload(topic: str) -> dict:
    """一个 topic 推给浏览器的数据。信号型 topic 只带「拉取用的游标」。"""
    if topic == 'sys':
        body = _system_body()
        return body or {}
    if topic == 'log':
        return {'seq': log_capture.last_seq()}
    return {}


def _allowed_sse_topics(raw: str, username: str, is_admin: bool) -> list:
    """把 `?topics=` 里的原始清单过滤成当前用户能订阅的列表。

    `sys` 所有人可订；`log` 只给管理员（面板日志页是管理员专属）；其余 MC 主题
    按页面权限放行（SSE_TOPIC_PAGES）。空结果由 /api/stream 回 400。
    """
    topics = []
    for part in (raw or '').split(','):
        part = part.strip()
        # 管理员专属 topic：3.13.17 起 MC 页面可以授权给普通用户，实时主题
        # 按页面权限放行（SSE_TOPIC_PAGES）；不在表里的（log）仍只给管理员。
        if part in sse_hub.ADMIN_TOPICS and not is_admin:
            allowed = SSE_TOPIC_PAGES.get(part)
            if not allowed or not any(
                    app_user_auth.can_use_page(username, p) for p in allowed):
                continue
        if part in sse_hub.TOPICS and part not in topics:
            topics.append(part)
    return topics


@app.route('/api/stream')
@require_auth
def api_stream():
    """SSE 端点。见上方大注释。

    gevent 未打 monkey patch，每个连接是一个 greenlet —— 生成器里只允许
    非阻塞操作（gevent.sleep、内存读、hub 的 drain）。任何 SQL / 文件 IO
    都会卡住整个 WSGI 服务，所以数据型 payload 的构造（_system_body）
    虽有 SQLite 读，但量级是毫秒级、且原来 1 秒轮询就在跑同样的活。
    """
    raw = (request.args.get('topics') or '').strip()
    username = session.get('username')
    # 实时查服务端角色，不信 session['role'] 这个登录时的快照 —— 被降级的管理员
    # 不该因为 SSE 连接还开着就继续订阅管理员专属主题（log 等）
    is_admin = app_user_auth.get_role(username) == 'admin'
    topics = _allowed_sse_topics(raw, username, is_admin)
    if not topics:
        return jsonify({'success': False,
                        'message': '没有可订阅的主题（topics 为空或无权限）'}), 400

    client = sse_hub.hub.register(topics)

    def generate():
        try:
            # 注释行不是事件，浏览器会忽略 —— 但能让中间的代理别断这条空闲连接
            yield ': connected\n\n'
            last_sent = {}          # topic -> 上次推的时刻
            while True:
                now = time.time()
                # 1) 队列里积压的更新（事件/兜底 notify 写进来的）
                pending = {topic: payload for topic, payload in client.drain()}
                # 2) 各 topic 的兜底节奏到了也推一次
                for topic in topics:
                    if now - last_sent.get(topic, 0.0) >= _SSE_INTERVALS[topic]:
                        pending[topic] = _sse_payload(topic)
                for topic, payload in sorted(pending.items()):
                    last_sent[topic] = now
                    data = json.dumps(payload, ensure_ascii=False)
                    yield f'event: {topic}\ndata: {data}\n\n'
                gevent.sleep(0.2)
        finally:
            sse_hub.hub.unregister(client)

    resp = Response(stream_with_context(generate()),
                    mimetype='text/event-stream',
                    headers={'Cache-Control': 'no-cache',
                             'X-Accel-Buffering': 'no'})
    return resp


def _system_body() -> dict:
    """仪表盘的完整数据快照（/api/system 的响应体）。

    原来这段构造直接写在 api_system 视图里；SSE 的 `sys` topic 每秒推同一份
    数据给浏览器，抽成纯函数两处共用 —— 口径只有一份，不会漂移。

    纯读：psutil 现成计数、内存里的采样队列、mc_console 的数据简报。
    每秒被 SSE 调一次，开销与原来的 1 秒轮询完全一样。
    """
    try:
        # 后台还没采到第一次（面板刚起来的瞬间）就现采一次，省得显示一片空。
        latest = _SYS_LATEST or _sample_system()
        mem_used = latest.get('memory_used')
        mem_total = latest.get('memory_total')
        mem_percent = latest.get('memory_percent')
        net = latest.get('net')
        cpu_percent = latest.get('cpu_percent')

        try:
            uptime = int(time.time() - psutil.boot_time())
        except Exception:
            uptime = None
        try:
            load = os.getloadavg() if hasattr(os, 'getloadavg') else None
        except Exception:
            load = None

        # CPU 当前频率（任务管理器那个「16%（3.52 GHz）」里的括号就是它）。
        # 有些平台（部分虚拟机 / 容器）根本拿不到，拿不到就不显示括号。
        try:
            freq = psutil.cpu_freq()
            cpu_freq = round(float(freq.current), 1) if freq and freq.current else None
        except Exception:
            cpu_freq = None

        # 面板配置只读一次：刷新间隔和「看哪块网卡」都在里面，别为了两个键读两遍文件。
        panel_cfg = get_panel_config()

        body = {
            'success': True,
            'platform': platform.system(),
            'platform_version': platform.release(),
            'os_name': _os_display_name(),
            'kernel': _kernel_version(),
            'cpu_model': _cpu_model(),
            'python_version': platform.python_version(),
            'cpu_count': psutil.cpu_count(logical=True),
            'cpu_percent': cpu_percent,
            'cpu_freq_mhz': cpu_freq,
            'load_avg': round(load[0], 2) if load else None,
            'memory_total': mem_total,
            'memory_used': mem_used,
            'memory_percent': mem_percent,
            # 磁盘不再折线图显示，所以这里给的是「每块盘一行」的清单而不是单个根分区
            'disks': _disk_list(),
            # 这几块盘里哪些**不显示**（「系统设置 → 仪表盘磁盘」勾的）。空 = 全显示。
            # 传「藏了哪些」而不是「显示哪些」，是为了让新插上的 U 盘默认就露出来。
            'disks_hidden': panel_cfg.get('dashboard_disks_hidden') or [],
            # 三条曲线的顺序 / 开关 / 颜色。仪表盘每次轮询都照它排一遍 DOM，
            # 所以在「系统设置」里改完，不用刷新页面就能看到。
            'charts': panel_cfg.get('dashboard_charts') or [],
            # 三条曲线的历史采样（CPU% / 内存% / 网速收发合计 字节每秒）。
            # 服务端后台每秒采一次，留在内存里；前端刷新页面时直接拿这段历史
            # 把折线图铺上，不用从空白重新画。
            'series': _system_series(),
            # 网速（字节/秒）与网卡 —— 折线图画的是收发合计，文字给发送 / 接收两个数
            'net': net,
            'uptime': uptime,
            'panel_uptime': int(time.time() - _PANEL_START),
            # 仪表盘和「系统信息」卡片拿这个值决定多久轮询一次，省得再打一个接口
            'refresh_seconds': panel_cfg.get('dashboard_refresh_seconds', 1),
            'panel': {
                'name': PANEL_NAME,
                'version': PANEL_VERSION,
                'author': PANEL_AUTHOR,
            },
            'plugin_dir': os.path.abspath(PLUGIN_DIR),
        }
        # mc_console 的「数据简报」四个数。模块没初始化 / 读库出错时静默跳过 ——
        # 仪表盘不能因为 MC 数据挂掉（响应里缺 mc 键时前端把那张卡收起来）。
        try:
            body['mc'] = mc_console.dashboard_stats()
        except Exception:
            pass
        return body
    except Exception as e:
        # SSE 的生成器也调它 —— 单次构造失败不致命，返回 None 让那一帧跳过。
        # /api/system 视图层自己有 try 包着（返回 500）。
        log.error(f"读取系统资源失败: {type(e).__name__}: {e}")
        return None


# ---- AJAX 接口（公开） ----

@app.route('/api/login', methods=['POST'])
def api_login():
    """AJAX 登录接口"""
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        data = {}
    ok, result, status = _do_login(data.get('username', ''), data.get('password', ''))
    if ok:
        return jsonify({'success': True, 'message': '登录成功', 'redirect': '/'})
    return jsonify({'success': False, 'message': result}), status


@app.route('/api/logout', methods=['POST'])
def api_logout():
    """AJAX 登出接口"""
    username = session.pop('username', None)
    session.pop('role', None)
    if username:
        log.info(f"用户 {username} 通过 API 登出")
    return jsonify({'success': True, 'message': '登出成功'})


@app.route('/api/register', methods=['POST'])
def api_register():
    """AJAX 注册接口"""
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        data = {}
    ok, result, status = _do_register(
        data.get('username', ''), data.get('password', ''),
        data.get('invite_code', ''))
    if ok:
        return jsonify({'success': True, 'message': '注册成功'})
    return jsonify({'success': False, 'message': result}), status


# ---- 管理员 API ----

@app.route('/api/admin/users')
@require_admin
def admin_list_users():
    """管理员获取用户列表。顺带带上可分配的插件清单和系统页面树，让
    「插件权限」「系统权限」两个弹窗一次拿全，不用再打第二个接口。"""
    users = app_user_auth.list_users()
    safe = {}
    for name, info in users.items():
        safe[name] = {
            'username': name,
            'role': info.get('role', 'user'),
            'created_at': info.get('created_at'),
            'plugins': info.get('plugins') or [],
            'pages': info.get('pages') or [],
        }
    return jsonify({
        'success': True,
        'users': safe,
        'plugins': assignable_plugins(),
        'system_pages': system_page_catalog(),
    })


@app.route('/api/admin/users/create', methods=['POST'])
@require_admin
def admin_create_user():
    """管理员直接新建用户（不走邀请码），可指定角色 admin / user。

    前端契约：body {username, password, role}，
    返回 {success, message, username} —— 和其余 /api/admin/users/* 一样是
    flat 结构，不走 data 包装，WM.fetchJSON 会归一成 {ok,status,message,data}。
    """
    data = request.get_json(silent=True) or {}
    username = str(data.get('username') or '').strip()
    password = str(data.get('password') or '')
    role = str(data.get('role') or 'user')

    ok, reason = validate_username(username)
    if not ok:
        return jsonify({'success': False, 'message': reason}), 400
    if len(password) < 4:
        return jsonify({'success': False, 'message': '密码至少 4 位'}), 400
    if role not in ('admin', 'user'):
        return jsonify({'success': False, 'message': '无效的角色'}), 400
    if app_user_auth.user_exists(username):
        return jsonify({'success': False, 'message': f'用户名 {username} 已存在'}), 409

    if not app_user_auth.create_user(username, password, role=role):
        return jsonify({'success': False, 'message': '创建失败'}), 500

    log.info(f"管理员 {session.get('username')} 创建了用户 {username}")
    return jsonify({'success': True, 'message': f'用户 {username} 已创建',
                    'username': username})


@app.route('/api/admin/users/<username>/plugins', methods=['PUT'])
@require_admin
def admin_set_plugins(username):
    """设置某用户的插件权限白名单（整体替换）。

    管理员自己不受这份名单约束（`can_use_plugin` 里短路），但名单照存 ——
    万一哪天被降级成普通用户，之前配的还在。
    """
    data = request.get_json(silent=True) or {}
    plugins = data.get('plugins')
    if not isinstance(plugins, list):
        return jsonify({'success': False, 'message': 'plugins 必须是数组'}), 400
    if not app_user_auth.user_exists(username):
        return jsonify({'success': False, 'message': '用户不存在'}), 404

    # 只收真实存在的插件名 —— 别让一个手滑的请求把垃圾写进 auth.yaml
    known = {p['name'] for p in assignable_plugins()}
    clean = [str(p) for p in plugins if str(p) in known]

    if not app_user_auth.set_plugins(username, clean):
        return jsonify({'success': False, 'message': '保存失败'}), 500

    log.info(f"管理员 {session.get('username')} 设置用户 {username} 的插件权限: {clean}")
    return jsonify({
        'success': True,
        'message': f'{username} 的插件权限已保存',
        'plugins': app_user_auth.get_plugins(username),
    })


@app.route('/api/admin/users/<username>/pages', methods=['PUT'])
@require_admin
def admin_set_pages(username):
    """设置某用户的系统页面权限白名单（整体替换）。

    和插件权限一样，管理员自己不受名单约束，但名单照存 —— 降级成普通用户后
    之前配的还在。只收 system_page_catalog() 里真实存在的页面 key，防止把
    垃圾写进 auth.yaml。
    """
    data = request.get_json(silent=True) or {}
    pages = data.get('pages')
    if not isinstance(pages, list):
        return jsonify({'success': False, 'message': 'pages 必须是数组'}), 400
    if not app_user_auth.user_exists(username):
        return jsonify({'success': False, 'message': '用户不存在'}), 404

    known = _system_page_keys()
    clean = [str(p) for p in pages if str(p) in known]

    if not app_user_auth.set_pages(username, clean):
        return jsonify({'success': False, 'message': '保存失败'}), 500

    log.info(f"管理员 {session.get('username')} 设置用户 {username} 的系统权限: {clean}")
    return jsonify({
        'success': True,
        'message': f'{username} 的系统权限已保存',
        'pages': app_user_auth.get_pages(username),
    })


@app.route('/api/admin/users/<username>', methods=['DELETE'])
@require_admin
def admin_delete_user(username):
    """管理员删除用户"""
    current = session.get('username')
    if username == current:
        return jsonify({'success': False, 'message': '不能删除自己'}), 400
    if app_user_auth.delete_user(username):
        log.info(f"管理员 {current} 删除了用户 {username}")
        return jsonify({'success': True, 'message': f'用户 {username} 已删除'})
    return jsonify({'success': False, 'message': '用户不存在'}), 404


@app.route('/api/admin/users/<username>/role', methods=['PUT'])
@require_admin
def admin_change_role(username):
    """管理员修改用户角色"""
    data = request.get_json() or {}
    new_role = data.get('role')
    if new_role not in ('admin', 'user'):
        return jsonify({'success': False, 'message': '无效的角色'}), 400
    if app_user_auth.change_role(username, new_role):
        return jsonify({'success': True, 'message': f'用户 {username} 角色已改为 {new_role}'})
    return jsonify({'success': False, 'message': '用户不存在'}), 404


@app.route('/api/admin/users/<username>/rename', methods=['PUT'])
@require_admin
def admin_rename_user(username):
    """管理员改用户名（密码、角色、插件权限都跟着走）。"""
    data = request.get_json(silent=True) or {}
    new_name = str(data.get('new_username') or '').strip()

    if not app_user_auth.user_exists(username):
        return jsonify({'success': False, 'message': '用户不存在'}), 404
    ok, reason = validate_username(new_name)
    if not ok:
        return jsonify({'success': False, 'message': reason}), 400
    if new_name == username:
        return jsonify({'success': True, 'message': '用户名没有变化'})
    if app_user_auth.user_exists(new_name):
        return jsonify({'success': False, 'message': f'用户名 {new_name} 已存在'}), 409

    if not app_user_auth.rename_user(username, new_name):
        return jsonify({'success': False, 'message': '改名失败'}), 500

    # 把自己改名了：session 里还留着旧名字，下一次请求 get_role 就查无此人，
    # 等于当场把自己踢下线。同步换掉。
    if session.get('username') == username:
        session['username'] = new_name
    log.info(f"管理员 {session.get('username')} 把用户 {username} 改名为 {new_name}")
    return jsonify({'success': True, 'message': f'已改名为 {new_name}', 'username': new_name})


@app.route('/api/admin/users/<username>/password', methods=['PUT'])
@require_admin
def admin_set_password(username):
    """管理员直接重置某用户的密码（不需要原密码）。"""
    data = request.get_json(silent=True) or {}
    password = str(data.get('password') or '')

    if not app_user_auth.user_exists(username):
        return jsonify({'success': False, 'message': '用户不存在'}), 404
    if len(password) < 4:
        return jsonify({'success': False, 'message': '密码至少 4 位'}), 400

    if not app_user_auth.change_password(username, password):
        return jsonify({'success': False, 'message': '重置失败'}), 500
    log.info(f"管理员 {session.get('username')} 重置了用户 {username} 的密码")
    return jsonify({'success': True, 'message': f'{username} 的密码已重置'})


# ---- 邀请码管理 API ----

@app.route('/api/admin/invites')
@require_admin
def admin_list_invites():
    """管理员获取邀请码列表"""
    return jsonify({'success': True, 'invites': invite_mgr.list_invites()})


@app.route('/api/admin/invites', methods=['POST'])
@require_admin
def admin_create_invite():
    """管理员创建邀请码"""
    data = request.get_json() or {}
    max_uses = data.get('max_uses', 1)
    expires_days = data.get('expires_days')
    note = data.get('note', '')

    creator = session.get('username', 'system')
    code = invite_mgr.create_invite(
        max_uses=max_uses,
        expires_days=expires_days,
        created_by=creator,
        note=note
    )
    log.info(f"管理员 {creator} 创建了邀请码 {code}")
    return jsonify({'success': True, 'code': code, 'message': f'邀请码 {code} 创建成功'})


@app.route('/api/admin/invites/<code>', methods=['DELETE'])
@require_admin
def admin_delete_invite(code):
    """管理员删除邀请码"""
    if invite_mgr.delete_invite(code):
        return jsonify({'success': True, 'message': f'邀请码已删除'})
    return jsonify({'success': False, 'message': '邀请码不存在'}), 404


@app.route('/api/admin/invites/<code>/toggle', methods=['POST'])
@require_admin
def admin_toggle_invite(code):
    """启用/禁用邀请码"""
    if invite_mgr.toggle_invite(code):
        return jsonify({'success': True, 'message': '状态已更新'})
    return jsonify({'success': False, 'message': '邀请码不存在'}), 404


# =====================================================================
# 错误处理器
# =====================================================================

# 当前仓库内无触发路径（鉴权失败都由视图直接 return 或全局守卫拦截），
# 这两个 handler 保留是给第三方插件 abort() 兜底。
@app.errorhandler(401)
def handle_401(error):
    if request.is_json or request.path.startswith('/api/'):
        return jsonify({'success': False, 'message': '未登录'}), 401
    return redirect('/login')


@app.errorhandler(403)
def handle_403(error):
    return jsonify({'success': False, 'message': '权限不足'}), 403


@app.errorhandler(404)
def handle_404(error):
    if request.is_json or request.path.startswith('/api/'):
        return jsonify({'success': False, 'message': '接口不存在'}), 404
    return render_template('404.html'), 404


# =====================================================================
# 侧边栏布局
# =====================================================================
# 分组是固定的三个，布局管理只能调**组内顺序**和**显示/隐藏**。
# 这里（而不是前端 JS）持有分组定义：布局要存服务端，两边必须用同一份，
# 分开写迟早会不一致。

SIDEBAR_GROUPS = [
    {"key": "main",   "label": "主菜单"},
    {"key": "mc",     "label": "MC 服务器"},
    {"key": "plugin", "label": "插件与功能"},
]

# 面板自带页面归哪个组。按 page 名判断而不是注册顺序 —— 插件加载顺序不保证。
# 只登记**顶层**条目；跟着父项走的子页不在表里（见 build_sidebar_items）。
# 「用户管理」「系统设置」「插件管理」「面板日志」都直接挂在主菜单里（3.9.1 起
# 先取消「系统管理」分组，随后又拆掉了「面板设置」这个中间层）—— 分组只影响
# 画在哪、不影响权限，这几页仍然只对管理员开放，见 ADMIN_ONLY_PAGES。
SIDEBAR_BUILTIN_GROUP = {
    "dashboard": "main",
    "admin_users": "main",
    # 「插件管理」是顶级条目（不是子项），跟仪表盘 / 用户管理同一层
    "plugins": "main",
    "settings_system": "main",
    "settings_logs": "main",
}

# 整组只对管理员开放的组。
# 3.13.17 起「MC 服务器」不再整组封死：它在「用户管理 → 系统权限」里按页面
# 授权给普通用户（页面壳与接口都按 page key 校验，见 _guard_request）。
# 这个集合保留给以后确实需要整组管理员专属的分组；目前为空。
ADMIN_ONLY_GROUPS = set()

# 插件注册侧边栏时可以自报分组（register_sidebar(..., group="mc")），
# 这里就是那些分组允许用的 key。写错的分组名会被 _sidebar_group_of 忽略并回落。
SIDEBAR_KNOWN_GROUPS = {g["key"] for g in SIDEBAR_GROUPS}

# 这几个页面不允许隐藏：藏了就再也点不回来，只能去改配置文件。
# 「用户管理」和三个设置页都是各自唯一的入口，一律列上。
SIDEBAR_REQUIRED = {
    "dashboard", "admin_users",
    # 插件管理是插件的**唯一**入口，藏了就再也点不回来
    "plugins",
    "settings_system", "settings_logs",
}


# 面板配置（config/panel.yaml）里允许从网页改的键。白名单，别的键一概不收 ——
# 免得一个手滑的请求就把垃圾写进配置文件。
#   dashboard_refresh_seconds —— 「布局管理」页，仪表盘多久刷一次
#   dashboard_net_interface   —— 「系统设置」页，仪表盘的网速曲线看哪块网卡，
#                                空字符串 = 自动（挑流量最大的那块）
#   dashboard_disks_hidden    —— 「系统设置」页，磁盘那几行里藏起来哪几块
#   renderer                  —— 「系统设置」页，图片渲染用哪个引擎 / 哪个浏览器 /
#                                并发数 / 超时 / 倍率。**全插件共用**（core/render.py）
# （dashboard_charts 的网页配置入口已随「仪表盘曲线」卡删除 —— 曲线顺序 / 开关 /
#   颜色只能改 panel.yaml，仪表盘照读。）
_PANEL_KEYS = ("dashboard_refresh_seconds", "dashboard_net_interface",
               "dashboard_disks_hidden", "renderer")


def _sidebar_group_of(item) -> str:
    """条目归哪个分组。

    优先级：条目自带的 `group`（插件通过 register_sidebar(..., group=...) 指定）
    → 面板自带页面的固定映射 → 默认 plugin。插件报了一个不存在的分组名时
    回落到 plugin，而不是让整组消失（见 SIDEBAR_KNOWN_GROUPS）。
    """
    declared = item.get("group")
    if declared and declared in SIDEBAR_KNOWN_GROUPS:
        return declared
    return SIDEBAR_BUILTIN_GROUP.get(item.get("page"), "plugin")


def _group_by(key: str, value):
    """在侧边栏菜单里按 `key`（"page" / "owner"）找条目，顶层与 children 都查，
    返回它落到的分组；找不到返回 None。_page_group / _owner_group 共用的遍历。"""
    for item in (app_state.sidebar_data.get("menu") or []):
        if item.get(key) == value:
            return _sidebar_group_of(item)
        for child in (item.get("children") or []):
            if child.get(key) == value:
                return _sidebar_group_of(item)
    return None


def _page_group(page):
    """这个页面属于哪个分组（子项跟着父项走）。查不到返回 None。

    全局请求守卫用它判断「整组只对管理员开放」的模块 —— 页面壳和接口两条路径
    都要按分组拦，光拦页面等于只挡了窗户。
    """
    return _group_by("page", page)


def _owner_group(owner):
    """某个插件注册的侧边栏条目落在哪个分组（用来判 ADMIN_ONLY_GROUPS）。

    一个插件在同一分组下可能有多个条目（MC 服务器栏目就是这样），取第一个即可 ——
    分组是按插件整体报的，不存在同一插件横跨两个分组的情况。
    """
    return _group_by("owner", owner)


def _iter_pages(items):
    """把（可能两级的）菜单条目摊平成一串页面名，布局保存时用来做白名单校验。"""
    for item in items:
        page = item.get("page")
        if page:
            yield page
        for child in (item.get("children") or []):
            if child.get("page"):
                yield child["page"]


def _can_use_system_page(username: str, page: str) -> bool:
    """普通用户能不能进某个系统页面。仪表盘是登录后的默认落点，始终放行；
    其余页面查「系统权限」白名单（管理员在调用方已经短路）。"""
    if page == "dashboard":
        return True
    return app_user_auth.can_use_page(username, page)


def system_page_catalog() -> list:
    """「用户管理 → 系统权限」弹窗用的页面树。

    来源是**侧边栏注册表**，保证和真实菜单一致（插件以后再注册核心页面也
    自动出现）：

      · 排除插件页（`owner` 非空）—— 它们走「插件权限」；
      · 排除管理员专属页（ADMIN_ONLY_PAGES）和仪表盘（普通用户始终可进）；
      · 带 `children` 的一级项是纯分类，只作为分组展示、本身不参与授权；
        授权的原子是「没有子项的一级页」和「子页面」。

    返回 `[{key, label, items: [{key, label, icon, children}]}]`。
    """
    out = []
    label_of = {g["key"]: g["label"] for g in SIDEBAR_GROUPS}
    for item in (app_state.sidebar_data.get("menu") or []):
        if item.get("owner"):
            continue
        page = item.get("page")
        if not page or page in ADMIN_ONLY_PAGES or page == "dashboard":
            continue
        group_key = _sidebar_group_of(item)
        group = next((g for g in out if g["key"] == group_key), None)
        if group is None:
            group = {"key": group_key,
                     "label": label_of.get(group_key, group_key),
                     "items": []}
            out.append(group)
        children = [
            {"key": c["page"], "label": c.get("name") or c["page"]}
            for c in (item.get("children") or []) if c.get("page")
        ]
        group["items"].append({
            "key": page,
            "label": item.get("name") or page,
            "icon": item.get("icon") or "fa-cube",
            "children": children or None,
        })
    return out


def _system_page_keys() -> set:
    """catalog 里出现过的全部 page key（含分类节点与子页）。

    守卫用它判断「这是不是一个系统页面」：不在表里的页面（比如手敲的
    /page/xxx）照旧走 404，不要因为没授权就变成 403。
    """
    keys = set()
    for group in system_page_catalog():
        for item in group["items"]:
            if item.get("key"):
                keys.add(item["key"])
            for child in (item.get("children") or []):
                keys.add(child["key"])
    return keys


def build_sidebar_items(username: Optional[str] = None):
    """
    把扁平的 `sidebar_data['menu']` 按分组排好序，并带上显示/隐藏标记。

    返回 `[{key, label, items: [{name, icon, page, hidden, required, children}]}]`，
    空分组直接跳过（否则侧边栏会留一个光秃秃的组标题）。

    条目可以是两级：带 `children` 的父项本身不是页面，只是侧边栏里的一个可展开
    节点（目前只有 MC 的几个分类是这样）。子项跟着父项走，不参与顶层分组。

    `hidden` 里的页面照藏，但 `SIDEBAR_REQUIRED` 的例外 —— 这些页是唯一的入口
    （仪表盘、用户管理……），藏起来就没有地方把它放回来了，配置里翻出来也不认。

    排序是**稳定的**：只按存下来的顺序排，没存过的（比如新装的插件）保持
    注册顺序、排在后面。所以装个新插件不会把你调好的顺序打乱。

    `username` 传当前登录用户时按权限筛：普通用户看不到面板自带的管理页（用户管理 /
    系统设置 / 插件管理 / 面板日志），也看不到自己没权限的插件项；管理员和 None
    （布局管理页要完整列表）不筛。
    """
    menu = app_state.sidebar_data.get("menu") or []
    layout = get_layout_config()
    hidden = set(layout.get("hidden") or [])
    order = layout.get("order") or {}

    is_admin = True
    if username:
        is_admin = app_user_auth.get_role(username) == 'admin'

    def permitted(item) -> bool:
        """这个条目当前用户有没有资格看到（只看权限，不看布局里的隐藏开关）。"""
        page = item.get("page")
        if not page:
            return False
        if is_admin:
            return True
        # 面板自带的管理页（用户管理 / 系统设置 / 插件管理 / 面板日志）只给管理员
        if page in ADMIN_ONLY_PAGES:
            return False
        # 整组管理员专属的分组（目前为空，保留给以后的模块）
        if _sidebar_group_of(item) in ADMIN_ONLY_GROUPS:
            return False
        # 插件项：没这个插件的权限就不显示，免得点进去是 403
        owner = item.get("owner")
        if owner:
            return app_user_auth.can_use_plugin(username, owner)
        # 带 children 的一级项是纯分类，本身没有页面：只要有一个子页可见就留着，
        # 具体子项在 shape() 里逐个筛。仪表盘始终可进，其余查系统权限白名单。
        if item.get("children"):
            return any(permitted(c) for c in item["children"])
        return _can_use_system_page(username, page)

    def ranked(container_key, items):
        """按存下来的顺序排；没排过的保持原顺序、排在后面。"""
        rank = {page: i for i, page in enumerate(order.get(container_key) or [])}
        return sorted(items, key=lambda it: rank.get(it.get("page"), len(rank)))

    def shape(item):
        """整理成一个条目（含子项）。返回 None 表示这个条目整个不该出现。"""
        page = item.get("page")
        declared = item.get("children") or []
        kids = []
        for child in ranked(page, [c for c in declared if permitted(c)]):
            node = shape(child)
            # 隐藏的子项不渲染，父项只剩一个开合箭头没有意义，所以直接不返回
            if node is not None and not node["hidden"]:
                kids.append(node)
        if declared and not kids:
            # 父项自己不是页面，子项又全没了（权限或隐藏），那就别留个空壳
            return None
        return {
            "name": item.get("name"),
            "icon": item.get("icon") or "fa-cube",
            "page": page,
            "hidden": page in hidden and page not in SIDEBAR_REQUIRED,
            "required": page in SIDEBAR_REQUIRED,
            "children": kids,
        }

    buckets = {g["key"]: [] for g in SIDEBAR_GROUPS}
    for item in menu:
        if not permitted(item):
            continue
        buckets.setdefault(_sidebar_group_of(item), []).append(item)

    groups = []
    for group in SIDEBAR_GROUPS:
        items = buckets.get(group["key"]) or []
        if not items:
            continue
        shaped = [shape(it) for it in ranked(group["key"], items)]
        shaped = [s for s in shaped if s is not None]
        if not shaped:
            continue
        groups.append({"key": group["key"], "label": group["label"], "items": shaped})
    return groups


def assignable_plugins() -> list:
    """
    可分配给用户的插件清单（「用户管理 → 插件权限」那个弹窗用）。

    以**侧边栏条目**为主索引：用户能感知到的「插件」就是侧边栏里那几项，
    用侧边栏显示名当标签比 `qq_lottery` 这种标识符好认得多。再补上「注册了接口
    但没挂侧边栏」的插件，否则它们无从授权。

    列表同时兼作**白名单校验**（见 admin_set_plugins）：只收这里的名字，
    防止把手滑的请求写进 auth.yaml。
    """
    catalog: dict = {}

    desc_of = {p.get("name"): p.get("description") or ""
               for p in (app_state.plugins_data.get("plugins") or [])}

    for item in (app_state.sidebar_data.get("menu") or []):
        owner = item.get("owner")
        if owner and owner not in catalog:
            catalog[owner] = {
                "name": owner,
                "label": item.get("name") or owner,
                "description": desc_of.get(owner, ""),
            }

    for owner in (app_state.web_endpoint_owners.values()):
        if owner not in catalog:
            catalog[owner] = {
                "name": owner,
                "label": owner,
                "description": desc_of.get(owner, ""),
            }

    return [catalog[k] for k in sorted(catalog)]


# =====================================================================
# WSGI 启动辅助
# =====================================================================

# 需要「优雅收尾」的信号。某些平台（Windows 上的部分信号）可能没有对应常量，
# 所以只收集实际存在的那几个；注册失败也不影响启动。
_STOP_SIGNALS = tuple(
    (getattr(signal, name), name)
    for name in ("SIGTERM", "SIGINT") if hasattr(signal, name))
_STOP_SIGNAL_NAMES = {num: name for num, name in _STOP_SIGNALS}


class _NoDelayHandler(pywsgi.WSGIHandler):
    """关掉 Nagle 算法（TCP_NODELAY）。

    **为什么必须关**：gevent 的 `WSGIHandler._write_with_headers()` 是分两次
    `sendall` 写的 —— 先发响应头，再发 body：

        self._sendall(towrite)   # HTTP 头
        self._write(data)        # 响应体

    第一个包（头）发出去后，Nagle 算法会等对端的 ACK 才允许发第二个小包
    （「攒够一个大包再发」）。内网/本机 ACK 快到看不见；**跨公网就是每请求
    多出 40~70ms**。实测你那台服务器上一个 480 字节的 svg：
    TTFB 25~47ms，但 total 80~115ms —— 中间那 60ms 就是卡在这里。

    面板是 AJAX 单页应用，一次切页十几个小请求，每个都多付 60ms，叠起来就是
    「一直感觉挺慢，而且缓存命中也没变快」—— 因为慢的是连接层，跟数据算得快
    不快没关系。

    gevent 只在自己的 `backdoor.py` 里设了 NODELAY，`pywsgi` 没设；官方也没
    提供开关，所以只能自己挂一个 handler_class。
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        try:
            self.socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except Exception:
            # 设不上就退回原来的行为（只是慢一点，功能不受影响）
            pass


def wsgi_run(host="0.0.0.0", port=56789, app=None, after_listen=None):
    """
    启动 WSGI 服务器。

    `after_listen` 在**端口已经绑定、面板已经就绪**之后、进入阻塞服务循环之前
    调用。用来做「面板起来了再连 QQ」这件事 —— 连接失败不会影响面板，因为
    此时面板的监听套接字已经建好，且连接本身跑在独立的 daemon 线程上。
    """
    if not app:
        raise Exception("错误: Flask 实例传参错误")
    # 客户端断开（切页 / 关标签 / 请求被顶掉）时的 BrokenPipeError 静音，
    # 见 _install_quiet_disconnect 上方的说明。放在这里而不是模块顶层：
    # 要到真正开始服务才有意义，且能确保 hub 已就绪。
    _install_quiet_disconnect()
    # pywsgi 的访问日志（每个请求一行「GET /... 200」）是直接往 log 里 write 的，
    # 不走 logging 系统 —— 面板是 AJAX 单页应用，切一次页十几个请求、仪表盘每秒
    # 轮询一次，控制台全被它刷屏。平时指向垃圾桶；日志级别调成 DEBUG 排查问题时
    # 指回 stderr，访问行就回来了。应用错误（500 的堆栈）由 flask.app logger 记，
    # 不受影响。
    #
    # error_log 是另一个参数：gevent 把「解析不了客户端数据」的协议错误写进它
    # （公网扫描器往端口发 RDP 包就会触发）。平时挂过滤包装，只静音这类噪音；
    # DEBUG 级别下原样输出，方便排查。
    if _numeric_level <= logging.DEBUG:
        access_log = sys.stderr
        error_log = sys.stderr
    else:
        access_log = _NullLog()
        error_log = _FilteredErrorLog()
    server = pywsgi.WSGIServer((host, int(port)), app, log=access_log,
                               error_log=error_log,
                               handler_class=_NoDelayHandler)
    if after_listen is not None:
        try:
            after_listen()
        except Exception as e:
            # 这里绝不能往上抛：面板已经具备服务能力，不该因为一个可选组件启动失败
            # 而退回「什么都用不了」的状态。
            log.error(f"启动后置任务失败（面板继续运行）: {type(e).__name__}: {e}")

    # 启动可见性：端口已绑定、面板已就绪，把访问地址与首启口令打到这里
    # （原来口令在最开头模块加载阶段打印，会被顶到日志最上面，改到这里集中输出）。
    # get_lan_ip() 取不到时只打监听地址，绝不让 IP 获取失败影响启动。
    lan_ip = get_lan_ip()
    if lan_ip:
        log.info(f"[INFO] WebUI 已启动监听 {host},局域网可访问: http://{lan_ip}:{port}/")
    else:
        log.info(f"[INFO] WebUI 已启动监听 {host}")
    if is_first_start:
        log.info(f"[INFO] 首次启动请使用此口令创建管理员账户：{_setup_token}")
        setup_url = f"http://{lan_ip}:{port}/setup" if lan_ip else f"http://{host}:{port}/setup"
        log.info(f"[INFO] 请在浏览器打开 {setup_url} 完成管理员初始化")

    # ---- 停止信号：让 SIGTERM / SIGINT 都走到 run() 的 finally 收尾 ----
    # 以前只有 KeyboardInterrupt 能让 serve_forever() 退出；systemctl stop /
    # docker stop / 任务管理器杀进程发的是 SIGTERM，默认动作是直接终止，
    # 「关双向桥、摘事件监听、停异步运行时」一个都跑不到，MC 那边得等心跳超时
    # 才发现面板没了。这里用 gevent.signal_handler 注册（回调跑在 hub 的 greenlet
    # 里，不会像 signal.signal 那样打断正在执行的字节码），处理函数只调 server.stop()：
    # serve_forever() 正常返回，run() 的 finally 照常执行。
    def _on_stop_signal(signum=None):
        log.info(f"[INFO] 收到停止信号 "
                 f"{_STOP_SIGNAL_NAMES.get(signum, signum)}，正在停止 Web 服务…")
        try:
            server.stop()
        except Exception as e:
            log.warning(f"停止 Web 服务出错（忽略）: {type(e).__name__}: {e}")

    for signum, signame in _STOP_SIGNALS:
        try:
            gevent.signal_handler(signum, _on_stop_signal, signum)
        except Exception as e:
            # Windows 对 SIGTERM 支持有限，注册失败只记日志、绝不影响启动；
            # Ctrl+C 仍可能以 KeyboardInterrupt 走到 run() 的 except，收尾不受影响。
            log.warning(f"注册 {signame} 处理失败（不影响启动，收尾可能不完整）: "
                        f"{type(e).__name__}: {e}")

    server.serve_forever()

# =====================================================================
# 主程序类
# =====================================================================

class MainApplication:
    def __init__(self):
        self.api = MainAppAPI(app, log, app_state)
        self.core_api = CoreAPI(app, log, app_state)
        # 系统组件（群聊控制等）要用它注册页面与侧边栏
        self.core_api.attach_main_api(self.api)
        # 群聊控制是多个插件共用的一条路由，没法在注册时把权限绑死到某一个插件，
        # 所以把「这个用户有没有这个插件的权限」这个判断交给它，按 feature 现查。
        self.core_api.attach_plugin_permission(app_user_auth.can_use_plugin)

        # ---- 系统级异步运行时 ----
        # 先于插件加载启动，这样插件在 init() 里就能用 core_api.run_task() /
        # schedule_daily() 起自己的后台工作。只依赖标准库，起不来属于环境异常，
        # 但即便如此也降级运行（插件用不了异步功能，面板照常服务）。
        self.runtime = None
        try:
            self.runtime = AsyncRuntime(log)
            self.runtime.start()
            self.core_api.attach_runtime(self.runtime)
            log.info("系统级异步运行时已启动")
        except Exception as e:
            log.error(f"系统级异步运行时启动失败（面板继续运行，插件将无法使用"
                      f"定时任务与 QQ 功能）: {type(e).__name__}: {e}")

        # ---- 系统资源后台采样 ----
        # 每秒采一次 CPU / 内存 / 网速，留在服务端内存里（60 个点）。
        # 仪表盘的折线图从这段历史取数，刷新页面不用从空白重新画。
        # 采样失败只记日志、不影响面板 —— 采不到数最多是曲线空着。
        if self.runtime is not None and self.runtime.started:
            try:
                self.runtime.schedule_every(
                    1.0, _sample_system, name="系统资源采样", run_immediately=True)
            except Exception as e:
                log.error(f"系统资源采样启动失败（仪表盘曲线将为空）: "
                          f"{type(e).__name__}: {e}")

        # ---- 系统级图片渲染服务 ----
        # 全插件共用一份：找浏览器、起无头进程、等渲染、截图、收尾都是同一件事，
        # 让每个插件各做一遍既费内存又难排查。设置从 config/panel.yaml 的
        # renderer 段现读，在「系统设置」改完不用重启。
        #
        # 找不到浏览器/引擎也要建 —— 面板得照常服务，页面才有地方告诉用户
        # 「为什么渲染不了」。真渲染时才报错。
        self.render_service = _RenderService(log, config_loader=_config_loader)
        self.core_api.attach_render(self.render_service)
        # 「下载浏览器核心」的执行者。状态就存在它自己身上（单进程，不落盘）
        self.browser_installer = _browser_install.BrowserInstaller(log)
        _render_now = self.render_service.status()
        log.info(f"图片渲染服务已挂载（引擎: {_render_now.get('engine_effective') or '不可用'}"
                 f"，浏览器: {_render_now.get('browser') or '未找到'}）")

        self.qq_connection = None

        # ---- 面板内置的 MC 社区管理模块（mc_console）----
        # 在插件之前初始化：管理接口先挂上、库先建好、事件监听先按优先级排好；
        # 双向桥等插件加载完再起（run() 里调 start_bridge）。
        # 起不来只影响这个模块，面板照常服务（和运行时/渲染服务的降级策略一致）。
        try:
            mc_console.init(
                app=app,
                runtime=self.runtime,
                bus=app_state.event_bus,
                qq=self.core_api.qq,
                qq_sync=self.core_api.qq_sync,
                render=self.render_service,
                log=log,
                panel_root=PANEL_ROOT,
                panel_port=SERVER_PORT,
                panel_version=PANEL_VERSION,
                package_dir=os.path.join(PANEL_ROOT, "core", "mc"),
                data_dir=os.path.join(PANEL_ROOT, "data", "mc"),
            )
        except Exception as e:
            log.error(f"{mc_console.NAME} 初始化失败（模块不可用，面板继续运行）: "
                      f"{type(e).__name__}: {e}")
        else:
            # SSE 转发：把 bus 上的 mc.* 事件转成「mc-state 有更新」的信号 ——
            # MC 服务器页/仪表盘的事件实时到达（桥上线/掉线/状态帧不用等轮询）。
            try:
                sse_hub.install_event_forwarder(app_state.event_bus)
            except Exception as e:
                log.warning(f"SSE 事件转发注册失败（浏览器只能轮询）: {e}")

        # 插件依赖管理器：读各插件目录的 requirements.txt，缺包时装进面板 .venv。
        # 记录写在 data/plugin_deps.json（运行时数据，不进仓库、更新不覆盖）。
        self.plugin_dep_manager = _PluginDepManager(
            root_dir=PANEL_ROOT,
            plugin_dir=PLUGIN_DIR,
            log=log,
        )

        self.plugin_controller = lplugins.PluginController(
            log,
            main_api=self.api,
            core_api=self.core_api,
            plugin_dir=PLUGIN_DIR,
            dep_manager=self.plugin_dep_manager,
        )

        # ---- 管理路由：插件管理 (需要管理员权限) ----
        # 依赖检查结果按（插件目录, requirements.txt 的 mtime）做进程内短缓存：
        # check() 底下是 importlib.metadata 全量扫已装包，而依赖安装期间前端
        # 会轮询插件列表，不缓存的话每次轮询都白扫一遍。requirements 变了
        # （mtime 变）缓存键就变，自然失效。
        _dep_check_cache: dict = {}

        def _dep_check_cached(plugin_dir_name):
            req_path = self.plugin_dep_manager.requirements_path(plugin_dir_name)
            try:
                cache_key = (plugin_dir_name, os.path.getmtime(req_path))
            except OSError:
                cache_key = (plugin_dir_name, None)
            result = _dep_check_cache.get(cache_key)
            if result is None:
                result = self.plugin_dep_manager.check(plugin_dir_name)
                _dep_check_cache[cache_key] = result
            return result

        def _admin_plugins_list():
            # 用缓存的扫描结果，不每次重新扫目录 —— 首次调用或热重载后会刷新。
            # 手动改了 config.json 想立刻生效的话，调一次 /api/admin/plugins/reload。
            configs = self.plugin_controller._scanned_configs
            if not configs:
                configs = self.plugin_controller.scan_plugins()

            # 谁依赖我 —— 界面上用来提示「重载/卸载会牵连哪些插件」。
            # 按全部配置算（不只是已加载的）：一个被禁用的插件依赖我，
            # 我重载它照样会被牵连（它下次加载拿到的会是我的新模块）。
            dependents: dict = {name: [] for name in configs}
            for name, cfg in configs.items():
                for dep in cfg.dependencies:
                    if dep in dependents:
                        dependents[dep].append(name)

            items = []
            for name, cfg in configs.items():
                status = self.plugin_controller.get_plugin_status(name)
                dep_check = _dep_check_cached(cfg.plugin_dir_name)
                items.append({
                    'name': cfg.name,
                    'display_name': cfg.name,
                    'description': cfg.description,
                    'enabled': cfg.enabled,
                    'loaded': self.plugin_controller.is_loaded(name),
                    'status': status,
                    'version': cfg.version,
                    'author': cfg.author,
                    'dependencies': cfg.dependencies,
                    'dependents': dependents.get(name, []),
                    'plugin_dir': cfg.plugin_dir_name,
                    'requires': self.plugin_dep_manager.read_requirements(cfg.plugin_dir_name),
                    'missing': dep_check.problems,
                    'deps_status': self.plugin_dep_manager.status(cfg.plugin_dir_name),
                    'error': self.plugin_controller.get_load_error(name),
                })
            return flask.jsonify({'success': True, 'plugins': items})

        app.add_url_rule('/api/admin/plugins', 'admin_plugins_list', require_admin(_admin_plugins_list), methods=['GET'])

        def _admin_plugin_load(name):
            """
            加载插件。

            有缺的 pip 依赖时不在这里同步装 —— 面板是 gevent WSGI，在请求里跑 pip
            会把整个面板卡死。改成后台线程安装，装完自动加载；前端轮询插件列表里的
            deps_status 看进度。冲突/失败会写进 deps_status.error，插件不会被加载。
            """
            cfg = self._require_plugin_cfg(name)
            if not cfg:
                return flask.jsonify({'success': False, 'message': '未找到该插件'}), 404

            dep_check = self.plugin_dep_manager.check(cfg.plugin_dir_name)
            if dep_check.needs_install:
                state = self.plugin_dep_manager.status(cfg.plugin_dir_name)
                if state.get('state') == 'running':
                    return flask.jsonify({'success': True, 'installing': True,
                                          'message': '依赖安装中，装完会自动加载'})

                def _after_install(result, plugin_name=name):
                    if result.ok:
                        self.plugin_controller.load_plugin(plugin_name)

                self.plugin_dep_manager.start_install(cfg.plugin_dir_name, on_done=_after_install)
                return flask.jsonify({
                    'success': True, 'installing': True,
                    'message': '缺少依赖（' + '；'.join(dep_check.problems) + '），'
                               '正在后台安装，装完自动加载',
                })

            ok = self.plugin_controller.load_plugin(name)
            if ok:
                return flask.jsonify({'success': True, 'message': f'插件 {name} 加载成功'})
            err = self.plugin_controller.get_load_error(name)
            return flask.jsonify({'success': False, 'message': err or f'插件 {name} 加载失败'}), 500

        app.add_url_rule('/api/admin/plugins/<name>/load', 'admin_plugin_load', require_admin(_admin_plugin_load), methods=['POST'])

        def _admin_plugin_unload(name):
            ok = self.plugin_controller.unload_plugin(name)
            if ok:
                return flask.jsonify({'success': True, 'message': f'插件 {name} 卸载成功'})
            return flask.jsonify({'success': False, 'message': f'插件 {name} 卸载失败'}), 500

        app.add_url_rule('/api/admin/plugins/<name>/unload', 'admin_plugin_unload', require_admin(_admin_plugin_unload), methods=['POST'])

        def _admin_plugin_delete(name):
            """
            删除插件：先卸载，再把目录移到 data/plugin_trash/（不硬删，能反悔）。
            它装的 pip 包不自动删 —— 在「清理依赖」里预览后手动清，避免误删
            别的插件或面板还在用的包。
            """
            import shutil

            cfg = self._require_plugin_cfg(name)
            if not cfg:
                return flask.jsonify({'success': False, 'message': '未找到该插件'}), 404

            if self.plugin_controller.is_loaded(name):
                self.plugin_controller.unload_plugin(name)

            src = os.path.join(self.plugin_controller.plugin_dir, cfg.plugin_dir_name)
            if not os.path.isdir(src):
                return flask.jsonify({'success': False, 'message': '插件目录不存在'}), 404

            trash_root = os.path.join(PANEL_ROOT, 'data', 'plugin_trash')
            os.makedirs(trash_root, exist_ok=True)
            dst = os.path.join(
                trash_root,
                f"{cfg.plugin_dir_name}-{datetime.now().strftime('%Y%m%d-%H%M%S')}")
            try:
                shutil.move(src, dst)
            except Exception as e:
                log.error(f'删除插件 {name} 失败: {e}')
                return flask.jsonify({'success': False, 'message': f'删除失败：{e}'}), 500

            self.plugin_dep_manager.release_plugin(cfg.plugin_dir_name)
            self.plugin_controller.scan_plugins()
            return flask.jsonify({
                'success': True,
                'message': f'插件 {name} 已删除（目录移到 data/plugin_trash/）。'
                           f'它装的依赖可在「清理依赖」里查看并删除。',
            })

        app.add_url_rule('/api/admin/plugins/<name>/delete', 'admin_plugin_delete', require_admin(_admin_plugin_delete), methods=['POST'])

        def _admin_deps_cleanup_preview():
            return flask.jsonify({'success': True, **self.plugin_dep_manager.cleanup_preview()})

        app.add_url_rule('/api/admin/plugins/deps/cleanup', 'admin_plugin_deps_cleanup_preview',
                         require_admin(_admin_deps_cleanup_preview), methods=['GET'])

        def _admin_deps_cleanup():
            payload = flask.request.get_json(silent=True) or {}
            packages = payload.get('packages') or []
            if not isinstance(packages, list):
                return flask.jsonify({'success': False, 'message': 'packages 必须是数组'}), 400
            result = self.plugin_dep_manager.cleanup(packages)
            return flask.jsonify({
                'success': result['ok'],
                'message': result['message'],
                'removed': result.get('removed', []),
            }), (200 if result['ok'] else 500)

        app.add_url_rule('/api/admin/plugins/deps/cleanup', 'admin_plugin_deps_cleanup',
                         require_admin(_admin_deps_cleanup), methods=['POST'])

        def _admin_plugin_reload(name):
            """
            重载插件。

            `cascade` 默认 **true**：被别的插件依赖时，连带重载那些依赖方。
            不级联的话，依赖方手里还攥着已被卸载的旧模块的函数对象，会出现
            「重载了却还是老行为」这种极难排查的情况。
            传 cascade=false 可以只重载它自己。
            """
            payload = flask.request.get_json(silent=True) or {}
            raw = payload.get('cascade', flask.request.args.get('cascade', True))
            # 布尔解析统一走 config.as_bool（"false"/"0"/"no"/"off" 都算否，空值用默认）
            cascade = as_bool(raw, True)

            dependents = [
                p.name for p in self.plugin_controller.get_plugin_list()
                if name in p.config.dependencies
            ]
            ok = self.plugin_controller.reload_plugin(name, cascade=cascade)
            if ok:
                msg = f'插件 {name} 重载成功'
                if cascade and dependents:
                    msg += f'（已级联重载: {", ".join(dependents)}）'
                return flask.jsonify({'success': True, 'message': msg,
                                      'cascade': cascade, 'dependents': dependents})
            return flask.jsonify({'success': False, 'message': f'插件 {name} 重载失败'}), 500

        app.add_url_rule('/api/admin/plugins/<name>/reload', 'admin_plugin_reload', require_admin(_admin_plugin_reload), methods=['POST'])

        def _admin_plugin_toggle(name):
            # 切换 config.json 中的 use 字段。
            # 请求体可带 {"enabled": true|false} —— 设成指定状态；不带就是老行为（翻转）。
            # 前端是「开关」控件，必须能设定而不是只能翻转：一旦界面状态和
            # 服务器实际状态对不上（比如刷新前别人改过），翻转就会改反。
            cfg = self._require_plugin_cfg(name)
            if not cfg:
                return flask.jsonify({'success': False, 'message': '未找到该插件'}), 404

            cfg_path = self._plugin_config_path(cfg)
            if not os.path.exists(cfg_path):
                return flask.jsonify({'success': False, 'message': '配置文件不存在'}), 404

            # 解析请求体：只认布尔型的 enabled
            body = flask.request.get_json(silent=True) or {}
            if not isinstance(body, dict):
                body = {}
            raw_enabled = body.get('enabled')
            if 'enabled' in body and not isinstance(raw_enabled, bool):
                # 允许 0/1 这种数字写法，其余类型一律当参数错误 —— 悄悄按别的意思
                # 处理（比如当成翻转）只会让前端的开关和服务器状态越差越远
                if raw_enabled in (0, 1):
                    raw_enabled = bool(raw_enabled)
                else:
                    return flask.jsonify({'success': False,
                                          'message': 'enabled 必须是布尔值'}), 400
            has_target = 'enabled' in body

            try:
                with open(cfg_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)

                main = data.get('main')
                if not isinstance(main, dict):
                    # 配置文件被人手改坏了（main 不是对象）：当作空对象重写一份，
                    # 免得整个接口 500、插件再也切不动
                    main = {}
                current = main.get('use', True)
                # 有目标值就设成目标值，没有就翻转当前值
                main['use'] = bool(raw_enabled) if has_target else (not bool(current))
                data['main'] = main

                # 原子写走 core/jsonstore（临时文件 + fsync + os.replace，失败时
                # 自动清理临时文件）：写一半失败也不会把配置留成半截
                write_json(cfg_path, data)

                # 重新扫描以更新内存中的配置：load_plugin 按 _scanned_configs 里的
                # enabled 决定加不加载，不刷新的话切完马上点「加载」会被当成禁用拒掉
                self.plugin_controller.scan_plugins()
                new_state = bool(main['use'])
                return flask.jsonify({'success': True,
                                      'message': f'插件 {name} 已{"启用" if new_state else "禁用"}',
                                      # 把当前值回给前端：开关控件要按服务器的真实状态回画
                                      'enabled': new_state})
            except Exception as e:
                log.error(f'切换插件状态失败: {e}')
                return flask.jsonify({'success': False, 'message': '操作失败'}), 500

        app.add_url_rule('/api/admin/plugins/<name>/toggle', 'admin_plugin_toggle', require_admin(_admin_plugin_toggle), methods=['POST'])

        def _admin_plugin_config(name):
            cfg = self._require_plugin_cfg(name)
            if not cfg:
                return flask.jsonify({'success': False, 'message': '未找到该插件'}), 404
            cfg_path = self._plugin_config_path(cfg)
            if not os.path.exists(cfg_path):
                return flask.jsonify({'success': False, 'message': '配置文件不存在'}), 404
            try:
                with open(cfg_path, 'r', encoding='utf-8') as f:
                    content = f.read()
                return flask.jsonify({'success': True, 'config': content})
            except Exception as e:
                log.error(f'读取配置文件失败: {e}')
                return flask.jsonify({'success': False, 'message': '读取配置失败'}), 500

        app.add_url_rule('/api/admin/plugins/<name>/config', 'admin_plugin_config', require_admin(_admin_plugin_config), methods=['GET'])

        def _admin_plugin_config_save(name):
            cfg = self._require_plugin_cfg(name)
            if not cfg:
                return flask.jsonify({'success': False, 'message': '未找到该插件'}), 404
            cfg_path = self._plugin_config_path(cfg)
            if not os.path.exists(cfg_path):
                return flask.jsonify({'success': False, 'message': '配置文件不存在'}), 404

            body = flask.request.get_json(silent=True) or {}
            content = body.get('config')
            if not isinstance(content, str) or not content.strip():
                return flask.jsonify({'success': False, 'message': '内容为空'}), 400
            try:
                parsed = json.loads(content)
            except json.JSONDecodeError as e:
                return flask.jsonify({'success': False, 'message': f'JSON 格式不合法: {e}'}), 400
            if not isinstance(parsed, dict):
                return flask.jsonify({'success': False, 'message': '配置必须是一个 JSON 对象'}), 400

            try:
                # 原子写走 core/jsonstore（临时文件 + fsync + os.replace，失败时
                # 自动清理临时文件）：写一半失败也不会把配置留成半截
                write_json(cfg_path, parsed)
                # 只重读这一个插件的 config.json，把内存里的扫描结果刷新成新配置
                # —— 重扫的目的不是依赖状态（依赖另有 plugin_dep_manager 管），
                # 而是 load_plugin 按 _scanned_configs 里的 enabled 决定加不加载，
                # 不刷新的话保存完马上点「加载」读到的还是旧配置。不调全量的
                # scan_plugins()：一次保存没必要把所有插件目录重扫一遍。
                fresh = self.plugin_controller._parse_config(cfg_path, cfg.plugin_dir_name)
                if fresh is not None:
                    if fresh.name != name:
                        # 用户顺手改了 main.name：旧名字的条目挪到新名字下
                        self.plugin_controller._scanned_configs.pop(name, None)
                    self.plugin_controller._scanned_configs[fresh.name] = fresh
                log.info(f'插件 {name} 的配置文件已更新')
                return flask.jsonify({'success': True, 'message': f'插件 {name} 的配置已保存，重载插件后生效'})
            except PermissionError:
                # 典型场景：配置文件属主不是面板进程用户（比如用 sudo 改过这个文件）
                log.error(f'保存插件 {name} 配置失败: 没有写权限 {cfg_path}')
                return flask.jsonify({'success': False, 'message': '没有写权限，请检查该文件的属主/权限'}), 500
            except Exception as e:
                log.error(f'保存插件 {name} 配置失败: {e}')
                return flask.jsonify({'success': False, 'message': f'保存失败: {e}'}), 500

        app.add_url_rule('/api/admin/plugins/<name>/config', 'admin_plugin_config_save', require_admin(_admin_plugin_config_save), methods=['POST'])

        def _admin_plugin_upload():
            """上传插件包：先判版本（dry_run），确认后再落盘。

            新版本 → 自动执行插件自带的 update/migrations；
            旧版本 → 前端先弹警告，带 confirm_downgrade=1 回来才覆盖，且不跑迁移。
            判断与落盘都在 core/plugin_update.py 里（纯逻辑、可单测）。
            """
            if 'file' not in request.files:
                return flask.jsonify({'success': False, 'message': '未提交文件'}), 400
            file = request.files.get('file')
            if not file or file.filename == '':
                return flask.jsonify({'success': False, 'message': '未选择文件'}), 400

            dry_run = str(request.args.get('dry_run') or '').lower() in ('1', 'true', 'yes')
            confirmed = str(request.args.get('confirm_downgrade') or '').lower() in ('1', 'true', 'yes')

            try:
                from werkzeug.utils import secure_filename
                import tempfile

                filename = secure_filename(file.filename) or 'plugin.zip'
                # 临时目录用完就清 —— 以前只 mkdtemp 不删，每上传一次就在临时目录里
                # 留一个 zip（系统盘上攒着，谁也不会去清）。
                with tempfile.TemporaryDirectory(prefix='wm-plugin-upload-') as tmpdir:
                    tmp_path = os.path.join(tmpdir, filename)
                    file.save(tmp_path)

                    plugin_dir = self.plugin_controller.plugin_dir
                    plan = _plugin_update.plan_upload(tmp_path, plugin_dir)

                    if dry_run:
                        return flask.jsonify({
                            'success': True, 'plan': plan,
                            'message': plan.get('warning') or '',
                        })

                    # 降级必须由用户明确同意（前端弹过警告了）——直接覆盖会把
                    # 新版本的数据交给旧代码读，风险让用户自己知情后承担。
                    if plan['action'] == 'downgrade' and not confirmed:
                        return flask.jsonify({
                            'success': False, 'need_confirm': True, 'plan': plan,
                            'message': (plan.get('warning') or '') + '；确认覆盖请重试',
                        }), 409

                    result = _plugin_update.apply_upload(
                        tmp_path, plugin_dir,
                        os.path.join(PANEL_ROOT, 'data', 'plugin_trash'),
                        plan, controller=self.plugin_controller, logger=log)

                return flask.jsonify({
                    'success': bool(result.get('ok')),
                    'message': result.get('message') or
                               ('上传成功' if result.get('ok') else '上传失败'),
                    'plan': plan,
                    **{k: result.get(k) for k in
                       ('action', 'name', 'old_version', 'new_version',
                        'migrations', 'backup_dir', 'rollback')
                       if result.get(k) is not None},
                }), (200 if result.get('ok') else 500)
            except _plugin_update.PluginPackageError as e:
                return flask.jsonify({'success': False, 'message': str(e)}), 400
            except Exception as e:
                log.error(f'插件上传失败: {type(e).__name__}: {e}')
                return flask.jsonify({'success': False,
                                      'message': f'上传失败：{e}'}), 500

        app.add_url_rule('/api/admin/plugins/upload', 'admin_plugin_upload', require_admin(_admin_plugin_upload), methods=['POST'])

        # ---- 侧边栏布局（「布局管理」页用）----
        def _admin_layout_get():
            return flask.jsonify({
                'success': True,
                'groups': build_sidebar_items(session.get('username')),
                'required': sorted(SIDEBAR_REQUIRED),
            })

        def _admin_layout_save():
            body = flask.request.get_json(silent=True) or {}
            # 子页也算「存在的页面」—— order 的键既可能是分组（main/mc/plugin），
            # 也可能是父项（settings），值都是它底下那些页面名。
            known = set(_iter_pages(
                it for group in build_sidebar_items(session.get('username'))
                for it in group['items']))

            # 只接受真实存在的页面名 —— 别让一个手滑的请求把垃圾写进配置文件，
            # 那会让侧边栏下次渲染时冒出一个点不开的条目。
            raw_order = body.get('order')
            clean_order = {}
            if isinstance(raw_order, dict):
                for group_key, pages in raw_order.items():
                    if not isinstance(pages, list):
                        continue
                    picked = []
                    for page in pages:
                        page = str(page or '').strip()
                        if page in known and page not in picked:
                            picked.append(page)
                    if picked:
                        clean_order[str(group_key)] = picked

            raw_hidden = body.get('hidden')
            clean_hidden = []
            if isinstance(raw_hidden, list):
                for page in raw_hidden:
                    page = str(page or '').strip()
                    # 必须存在的页面不允许隐藏，藏了就再没有入口能把它放出来
                    if page in known and page not in SIDEBAR_REQUIRED and page not in clean_hidden:
                        clean_hidden.append(page)

            saved = save_layout_config({'order': clean_order, 'hidden': clean_hidden})
            log.info(f"侧边栏布局已更新: 隐藏 {len(saved['hidden'])} 个")
            return flask.jsonify({
                'success': True,
                'message': '布局已保存',
                'groups': build_sidebar_items(session.get('username')),
            })

        def _admin_layout_reset():
            save_layout_config({'order': {}, 'hidden': []})
            log.info("侧边栏布局已恢复默认")
            return flask.jsonify({
                'success': True,
                'message': '已恢复默认布局',
                'groups': build_sidebar_items(session.get('username')),
            })

        app.add_url_rule('/api/admin/layout', 'admin_layout_get',
                         require_admin(_admin_layout_get), methods=['GET'])
        app.add_url_rule('/api/admin/layout', 'admin_layout_save',
                         require_admin(_admin_layout_save), methods=['POST'])
        app.add_url_rule('/api/admin/layout/reset', 'admin_layout_reset',
                         require_admin(_admin_layout_reset), methods=['POST'])

        # ---- 面板全局设置（「布局管理」的刷新间隔、「系统设置」的仪表盘那几项）----
        def _admin_panel_get():
            """面板全局设置 + 网卡清单 + 实际生效的那块 + 磁盘清单 + 渲染器状态。
            「系统设置」页要拿网卡清单填下拉框、拿磁盘清单填勾选框，还要告诉
            用户「自动」时到底挑中了谁。渲染器那一段是**运行时状态**（探测到的
            浏览器、实际引擎、最近错误），和配置一起回，页面一次请求就能把
            那一块画全。"""
            cfg = get_panel_config()
            interfaces = _net_interfaces()
            want = str(cfg.get('dashboard_net_interface') or '').strip()
            picked = _pick_interface(interfaces, want)
            return flask.jsonify({
                'success': True,
                'panel': cfg,
                'net': {
                    'interfaces': interfaces,
                    'effective': picked['name'] if picked else '',
                    'auto': not want,
                },
                # 这里是**全部**真实分区（不管有没有被藏起来），勾选框要照它列
                'disks': _disk_list(),
                'renderer': self.render_service.status(),
            })

        def _admin_panel_save():
            body = flask.request.get_json(silent=True) or {}
            # 只认白名单里的键，别让一个手滑的请求往 panel.yaml 里塞垃圾
            patch = {k: body[k] for k in _PANEL_KEYS if k in body}
            if not patch:
                return flask.jsonify({'success': False, 'message': '没有可保存的设置'}), 400

            def _fmt(v):
                """值的人话版：[{key,enabled}] 压成 cpu开 mem开 net开，
                列表压成 a, b；空值写成（空），别让「→ wlan0」左边空一截。
                （空）的判定只吃 None/空串/空列表，不能吃 0 ——
                dashboard_refresh_seconds 的 0 是「关闭自动刷新」，合法值。"""
                if v is None or v == '' or (isinstance(v, (list, dict)) and not v):
                    return '（空）'
                if isinstance(v, list) and v and all(isinstance(i, dict) for i in v):
                    return ' '.join(
                        f"{i.get('key')}{'开' if i.get('enabled') else '关'}"
                        for i in v if isinstance(i, dict))
                if isinstance(v, list):
                    return ', '.join(str(i) for i in v)
                return str(v)

            old = get_panel_config()
            saved = save_panel_config({**old, **patch})
            # 日志只记「变了什么」：整份配置打出来是一面墙，而一次保存真正动的
            # 往往就一项（连存两次时第二份和第一份几乎全同，纯噪音）。
            # 没有任何键变化就不记 —— 存了个寂寞，日志里不该有这一行。
            diff = '；'.join(
                f"{k}：{_fmt(o)} → {_fmt(n)}"
                for k, o, n in ((k, old.get(k), nv)
                                for k, nv in patch.items() if old.get(k) != nv))
            if diff:
                log.info(f"面板配置已更新{{blue}}{diff}{{/}}")
            return flask.jsonify({
                'success': True,
                'message': '设置已保存',
                'panel': saved,
                # 渲染设置可能刚被改过（换了引擎/浏览器/并发），把新状态一并回，
                # 页面就不用再补一次请求
                'renderer': self.render_service.status(),
            })

        app.add_url_rule('/api/admin/panel', 'admin_panel_get',
                         require_admin(_admin_panel_get), methods=['GET'])
        app.add_url_rule('/api/admin/panel', 'admin_panel_save',
                         require_admin(_admin_panel_save), methods=['POST'])

        # ---- 渲染器（「系统设置 → 图片渲染」用）----
        def _admin_render_test():
            """自检：真渲染一张图，验证「引擎 + 浏览器 + 截图」整条链路。

            这是个**明确的检查动作**，所以失败也返回 200 + ok=False ——
            页面要显示的是结论（比如「没找到浏览器」），不是 500 错误页。
            """
            body = flask.request.get_json(silent=True) or {}
            sample = str(body.get('html') or '')
            result = self.render_service.probe(sample)
            if result.get('ok'):
                log.info(f"渲染自检通过：{result['message']}（{result['ms']}ms，"
                         f"引擎 {result.get('engine') or '不可用'}）")
            else:
                log.warning(f"渲染自检失败：{result.get('message')}")
            result['success'] = True
            result['status'] = self.render_service.status()
            return flask.jsonify(result)

        def _admin_render_browsers():
            """重新探测本机浏览器。用户装/挪了浏览器之后点一下就能刷新状态，
            不用重启面板。"""
            return flask.jsonify({
                'success': True,
                'status': self.render_service.status(),
                # 「下载浏览器核心」那一块要的东西：可选下载源、推荐版本、
                # 当前有没有任务在跑（页面加载时直接照着画）
                'mirrors': _browser_install.mirrors(),
                'default_mirror': _browser_install.DEFAULT_MIRROR,
                'default_version': (_browser_install.playwright_chrome_version()
                                    or _browser_install.FALLBACK_VERSION),
                'install': self.browser_installer.status(),
            })

        app.add_url_rule('/api/admin/render/test', 'admin_render_test',
                         require_admin(_admin_render_test), methods=['POST'])
        app.add_url_rule('/api/admin/render/browsers', 'admin_render_browsers',
                         require_admin(_admin_render_browsers), methods=['GET'])

        # ---- 浏览器核心下载（服务器上没有 Chrome / 没装 Playwright 时的救命按钮）----
        # 照 EasyBot 的「管理渲染器 → 安装专用浏览器」做的：选下载源 → 下载 →
        # 页面上看进度。三件事都必须在后台线程里干（面板是 gevent 且没 monkey
        # patch，请求里下载一百多兆会把整个面板冻住），所以是「POST 起任务，
        # 页面轮询 GET」两步。
        def _admin_render_install_start():
            body = flask.request.get_json(silent=True) or {}
            try:
                state = self.browser_installer.start(
                    mirror=str(body.get('mirror') or ''),
                    version=str(body.get('version') or ''),
                    base_url=str(body.get('base_url') or ''))
            except ValueError as exc:
                # base_url / version 没过白名单或格式校验：明确的 400 参数错误
                return flask.jsonify({'success': False, 'message': str(exc)}), 400
            except RuntimeError as exc:
                # 已经有一个在跑：不是错误用法，只是「现在不行」，用 409 让前端能分开处理
                return flask.jsonify({'success': False, 'message': str(exc)}), 409
            return flask.jsonify({'success': True, 'message': '已开始下载',
                                  'install': state})

        def _admin_render_install_status():
            """轮询用：任务状态 + 渲染器状态一起回，页面一次请求把徽标和进度都刷新。"""
            return flask.jsonify({
                'success': True,
                'install': self.browser_installer.status(),
                'renderer': self.render_service.status(),
            })

        def _admin_render_install_cancel():
            stopped = self.browser_installer.cancel()
            return flask.jsonify({
                'success': True,
                'cancelled': stopped,
                'message': '已请求取消' if stopped else '当前没有在跑的任务',
                'install': self.browser_installer.status(),
            })

        app.add_url_rule('/api/admin/render/browser/install',
                         'admin_render_install_start',
                         require_admin(_admin_render_install_start), methods=['POST'])
        app.add_url_rule('/api/admin/render/browser/install',
                         'admin_render_install_status',
                         require_admin(_admin_render_install_status), methods=['GET'])
        app.add_url_rule('/api/admin/render/browser/install/cancel',
                         'admin_render_install_cancel',
                         require_admin(_admin_render_install_cancel), methods=['POST'])

        # ---- 面板自动更新（管理员专属）----
        # 更新源配置只允许 gitee / github（不接受任何自建地址），与「接收测试版」
        # 一起走 config 接口即时保存。整套「检查 → 下载安装 → 轮询状态」仍复用
        # update.py 的 UpdateJob。生效方式：只覆盖文件 + 提示用户手动重启，
        # 绝不自动重启进程。
        def _admin_panel_update_config_get():
            cfg = get_panel_update_config()
            return flask.jsonify({
                'success': True,
                'source': cfg['source'],
                'include_dev': cfg['include_dev'],
            })

        def _admin_panel_update_config_save():
            body = flask.request.get_json(silent=True) or {}
            old = get_panel_update_config()
            patch = dict(old)
            # source 仅接受 gitee / github，其余由 loader 收拢为 gitee；
            # 绝不写入任何自建地址。
            if 'source' in body:
                patch['source'] = body.get('source')
            if 'include_dev' in body:
                patch['include_dev'] = bool(body.get('include_dev'))
            saved = save_panel_update_config(patch)
            return flask.jsonify({
                'success': True, 'message': '更新设置已保存',
                'source': saved['source'], 'include_dev': saved['include_dev'],
            })

        def _admin_panel_update_check():
            cfg = get_panel_update_config()
            # 检查与下面的安装都读同一份保存的 source，单源贯穿。
            latest, error = _panel_update_check_remote(cfg['source'])
            result = {
                'success': False if error else True,
                'current': PANEL_VERSION,
                'latest': latest,
                'version': latest,
                'has_update': (bool(latest) and not error and
                               _panel_update_is_newer(
                                   latest, PANEL_VERSION, cfg['include_dev'])),
                'published_at': '',
                'release_notes_url': '',
            }
            if error:
                result['error'] = error
            return flask.jsonify(result)

        def _panel_update_payload():
            """给前端的状态字典：保留 UpdateJob 的全部字段，但把 success 归一成
            「接口调用成功」语义。update.py 里 success 表示「任务已成功结束」，
            下载中/空闲时是 False；前端 WM.fetchJSON 靠 data.success 判 ok，
            直接回传会让它把正在跑的任务当成请求失败、进度条不刷新。
            """
            state = dict(web_update_job.status())
            state['success'] = True
            return state

        def _admin_panel_update_install():
            body = flask.request.get_json(silent=True) or {}
            target = str(body.get('target') or '').strip()
            # 下载源取当前保存的 source，和检查更新同源；前端老字段 url 仅兼容忽略。
            cfg = get_panel_update_config()
            try:
                web_update_job.start(target, source=cfg['source'])
            except RuntimeError as exc:
                return flask.jsonify({'success': False, 'message': str(exc)}), 409
            # 直接返回完整状态字典（和 status 路由同样的形状），前端按
            # res.data.state / progress / error / backup_path 读取。
            return flask.jsonify(_panel_update_payload())

        def _admin_panel_update_status():
            return flask.jsonify(_panel_update_payload())

        def _admin_panel_update_cancel():
            web_update_job.cancel()
            return flask.jsonify({
                'success': True,
                'message': '已请求取消',
            })

        def _admin_panel_update_current():
            return flask.jsonify({
                'success': True,
                'version': PANEL_VERSION,
                'source': get_panel_update_config()['source'],
            })

        app.add_url_rule('/api/admin/panel-update/config',
                         'admin_panel_update_config_get',
                         require_admin(_admin_panel_update_config_get), methods=['GET'])
        app.add_url_rule('/api/admin/panel-update/config',
                         'admin_panel_update_config_save',
                         require_admin(_admin_panel_update_config_save), methods=['POST'])
        app.add_url_rule('/api/admin/panel-update/check',
                         'admin_panel_update_check',
                         require_admin(_admin_panel_update_check), methods=['POST'])
        app.add_url_rule('/api/admin/panel-update/install',
                         'admin_panel_update_install',
                         require_admin(_admin_panel_update_install), methods=['POST'])
        app.add_url_rule('/api/admin/panel-update/status',
                         'admin_panel_update_status',
                         require_admin(_admin_panel_update_status), methods=['GET'])
        app.add_url_rule('/api/admin/panel-update/cancel',
                         'admin_panel_update_cancel',
                         require_admin(_admin_panel_update_cancel), methods=['POST'])
        app.add_url_rule('/api/admin/panel-update/current',
                         'admin_panel_update_current',
                         require_admin(_admin_panel_update_current), methods=['GET'])

        # ---- 实时日志（「实时日志」页用）----
        def _admin_logs():
            """增量取日志：带 since=上次拿到的最大 seq，只回新的那些。"""
            try:
                since = int(flask.request.args.get('since', 0))
            except (TypeError, ValueError):
                since = 0
            items, last = log_capture.snapshot(max(0, since))
            return flask.jsonify({'success': True, 'items': items, 'last': last})

        app.add_url_rule('/api/admin/logs', 'admin_logs',
                         require_admin(_admin_logs), methods=['GET'])

        # ---- QQ 连接管理（仪表盘上的「QQ 连接」卡片用）----
        register_qq_admin_routes(
            app, require_admin,
            get_status=self.qq_status,
            restart=self.restart_qq,
            log=log,
        )

        # ---- 管理路由结束 ----

    # =================================================================
    # 插件管理接口的公共小件（上面那批 admin 路由共用）
    # =================================================================

    def _require_plugin_cfg(self, name):
        """按名字取插件的扫描配置。缓存空了（首次调用/刚清空）才全量扫描插件目录；
        没有这个插件时返回 None，由调用方统一回 404。"""
        configs = self.plugin_controller._scanned_configs
        if not configs:
            configs = self.plugin_controller.scan_plugins()
        return configs.get(name)

    def _plugin_config_path(self, cfg) -> str:
        """插件 config.json 的路径。"""
        return os.path.join(self.plugin_controller.plugin_dir,
                            cfg.plugin_dir_name, 'config.json')

    # =================================================================
    # 启动后置：面板已经能服务了，再碰需要联网 / 第三方库的东西
    # =================================================================

    def _on_panel_listening(self):
        """
        由 wsgi_run 在端口绑定之后调用（见该函数的 after_listen 说明）。

        这里是「面板先起来，QQ 后连」这条约定的落地点：此方法内部的一切失败都
        只影响 QQ 功能，面板已经在服务了。
        """
        self._start_qq()
        self._notify_panel_ready()

    def _stop_qq(self):
        """停掉当前连接（如果有）。重连前要先走这一步。"""
        conn = self.qq_connection
        self.qq_connection = None
        if conn is None:
            return
        try:
            conn.stop()
            log.info("旧的 QQ 连接已停止")
        except Exception as e:
            log.warning(f"停止 QQ 连接出错（忽略）: {type(e).__name__}: {e}")
        # 别让 core_api.qq 还指着一个已经停掉的连接 —— 那会让 is_connected()
        # 之类的判断给出误导性的答案
        try:
            self.core_api.attach_qq(None)
        except Exception:
            pass

    def qq_status(self) -> dict:
        """给面板用的连接状态快照。`settings` 是配置文件里的内容。"""
        try:
            settings = get_qqbot_config()
        except Exception as e:
            log.warning(f"读取 QQ 设置失败: {type(e).__name__}: {e}")
            settings = {}

        status = dict(self.core_api.qq.status() or {})
        status["settings"] = settings
        status["running"] = self.qq_connection is not None
        return status

    def restart_qq(self):
        """
        重读配置并重连。返回 (ok, message)。

        由面板「保存并重连」和「立即重连」调用 —— 改完设置不用重启面板。
        """
        was_enabled = self.qq_connection is not None
        self._start_qq()
        if self.qq_connection is None:
            return True, ("QQ 连接已关闭（配置里 enabled 为 false）" if was_enabled
                          else "QQ 连接未启用（config/qqbot.yaml → enabled: false）")
        return True, "正在后台连接，稍候刷新看状态"

    def _start_qq(self):
        """按 config/qqbot.yaml 启动 QQ 连接。会先停掉已有的那个。"""
        self._stop_qq()

        try:
            qq_cfg = get_qqbot_config()
        except Exception as e:
            log.error(f"读取 QQ 配置失败: {type(e).__name__}: {e}")
            return
        if not qq_cfg.get("enabled", False):
            log.info("QQ 连接未启用（config/qqbot.yaml → enabled: false），跳过")
            return
        if self.runtime is None or not self.runtime.started:
            log.error("QQ 连接无法启动：系统级异步运行时不可用")
            return

        try:
            self.qq_connection = QQConnection(
                self.runtime, log,
                uri=qq_cfg.get("url", "ws://localhost:3002"),
                token=qq_cfg.get("token", "") or "",
                reconnect_delay=float(qq_cfg.get("reconnect_delay", 5)),
                bus=app_state.event_bus,
                heartbeat=qq_cfg.get("heartbeat"),
            )
            self.core_api.attach_qq(self.qq_connection)
            self.qq_connection.start()
        except Exception as e:
            self.qq_connection = None
            log.error(f"QQ 连接启动失败（面板继续运行）: {type(e).__name__}: {e}")

    def _notify_panel_ready(self):
        """
        广播 panel_ready 事件。

        API 教程 6.2 节演示过这个事件，但此前代码里**没有任何地方触发它** ——
        照教程写的插件注册了监听器也永远收不到。借这次改造补上。
        """
        if self.runtime is None or not self.runtime.started:
            return
        try:
            self.runtime.call(self.core_api.emit("panel_ready"), timeout=5.0,
                              what="广播 panel_ready")
        except Exception as e:
            log.warning(f"广播 panel_ready 失败: {type(e).__name__}: {e}")

    def register_builtin_sidebar(self):
        """登记面板自带的侧边栏（插件管理 / 用户管理 / 三个设置页 / mc_console 那一栏）。

        这些页面由本文件的路由和核心模块提供（见 load_page 的 templates_map），
        不属于任何插件，所以要在这里手动登记，否则侧边栏里根本点不到。
        抽成方法是为了能单独调 —— `run()` 会一直阻塞在服务循环里，测试没法只跑
        前半段。
        """
        # 全部平铺在主菜单里，和「仪表盘」（api/state.py 里注册、索引 0）同一层。
        # 分组只决定画在哪一栏；页面级权限由 ADMIN_ONLY_PAGES（管理员专属）和
        # 「用户管理 → 系统权限」白名单（MC 栏目）分别拦。
        #
        # 顺序就是这里 append 的顺序：用户管理 → 系统设置 → 插件管理 → 面板日志。
        # 「面板设置」这个中间层早就拆掉了，四项各自是独立页面、直接可点。
        for name, icon, page in (
            ('用户管理', 'fa-users',        'admin_users'),
            ('系统设置', 'fa-sliders',      'settings_system'),
            ('插件管理', 'fa-puzzle-piece', 'plugins'),
            ('面板日志', 'fa-terminal',     'settings_logs'),
        ):
            app_state.sidebar_data['menu'].append({
                'name': name,
                'icon': icon,
                'page': page,
            })

        # 光改注册顺序还不够：build_sidebar_items() 会优先按 config/layout.yaml
        # 里存过的 order 排序，老用户存过的旧顺序会把注册顺序整个盖掉。
        # 对齐由 config/loader.py 的 _LAYOUT_VERSION 负责（读配置时自动做一次），
        # 这里不用再补。

        log.debug("已注册用户管理 / 系统设置 / 插件管理 / 面板日志侧边栏")

        # ---- mc_console 的侧边栏（核心模块，不走插件注册表）----
        # 条目自带 group="mc"，不写 owner —— 它不参与插件权限/清理。
        items = mc_console.sidebar_items()
        app_state.sidebar_data['menu'].extend(items)
        log.debug(f"{mc_console.NAME} 侧边栏已注册（{len(items)} 项）")

    def run(self):
        log.info("喵呜~我来啦!")
        if not os.path.exists(PLUGIN_DIR):
            os.makedirs(PLUGIN_DIR)
            log.info(f"插件目录 {PLUGIN_DIR} 不存在，已创建")

        # ---- 自动注册面板自带的侧边栏 ----
        self.register_builtin_sidebar()

        # ---- 插件依赖后台预装（方案 A）----
        # 带 requirements.txt 的插件先在后台线程开装：start_install() 立即返回，
        # 不阻塞启动。load_plugin() 里的 ensure_sync() 仍是等待点 —— 它抢同一把
        # 安装锁，装完才 import，所以并发时序天然正确。不改加载顺序和服务时序。
        try:
            _pre_configs = self.plugin_controller.scan_plugins() or {}
            for _cfg in _pre_configs.values():
                try:
                    _req = self.plugin_dep_manager.requirements_path(_cfg.plugin_dir_name)
                    if _req and os.path.isfile(_req):
                        self.plugin_dep_manager.start_install(_cfg.plugin_dir_name)
                except Exception as _e:
                    log.warning(f"插件 {_cfg.name} 依赖预装启动失败（不影响加载）: {_e}")
        except Exception as _e:
            log.warning(f"插件依赖预装扫描失败（不影响启动）: {_e}")

        log.info("插件系统初始化完成，开始加载插件!")
        self.plugin_controller.plugins_loads()
        app_state.reset_plugins()
        for plugin in self.plugin_controller.get_plugin_list():
            app_state.add_plugin_info(
                plugin.config.name,
                plugin.config.description
            )

        log.info(f"插件加载完成! 共加载 {self.plugin_controller.get_plugin_num()} 个插件")
        log.debug(
            f"插件列表: {[p.config.name for p in self.plugin_controller.get_plugin_list()]}"
        )
        log.info("喵唔~! Flask 启动!")

        # 插件都挂完监听器了，这时再起双向桥 —— 服务器上线/状态事件不会漏给任何一方。
        try:
            mc_console.start_bridge()
        except Exception as e:
            log.error(f"{mc_console.NAME} 双向桥启动失败（可在 MC 服务器页面重启）: "
                      f"{type(e).__name__}: {e}")

        try:
            # after_listen: 端口绑定之后、进入阻塞服务循环之前执行 ——
            # 「面板先起来，QQ 后连」就落在这里。
            wsgi_run(host=SERVER_HOST, port=SERVER_PORT, app=app,
                     after_listen=self._on_panel_listening)
        except KeyboardInterrupt:
            log.info("主程序退出")
        finally:
            # 停服收尾：摘掉 mc_console 的事件监听、关掉双向桥，再停异步运行时。
            try:
                mc_console.stop()
            except Exception as e:
                log.warning(f"{mc_console.NAME} 停止时出错: {type(e).__name__}: {e}")
            if self.runtime is not None:
                self.runtime.shutdown()


# =====================================================================
# 程序入口
# =====================================================================
if __name__ == "__main__":
    log.info("主程序启动")
    mapp = MainApplication()
    mapp.run()
