"""
浏览器核心下载（设置 → 系统设置 → 图片渲染）
============================================

服务器上常见的困境：既没有 Chrome / Edge，也没装 Playwright —— 图片渲染整块用不了，
而要修就得登服务器敲命令。这一块把它变成页面上点一下：

    1. pip 安装 playwright   （已经装了就直接跳过）
    2. 下载浏览器核心         （Chrome for Testing 的正式发布包）
    3. 解压到 data/browsers/  （update.py 放行、.gitignore 排除，更新面板不会丢）
    4. 验证                   （core/render.py 的 find_browser() 能认出它）

**版本默认跟着 Playwright 自己走**：pip 装完读它自带的 `browsers.json`，照着里面那个
Chromium 版本号下 —— 引擎与内核配套，兼容性最好。用户嫌不合适也可以自己填版本。

**下载源可选**（这部分是照 EasyBot 的「下载代理」下拉抄的）：国内镜像走 npmmirror
（浏览器包）+ 清华 PyPI（Python 包）；官方源走 Google + pypi.org。EasyBot 当年也是
让用户选，默认推荐国内镜像。

**为什么整个流程跑在后台线程**：面板是 gevent WSGI 且没打 monkey patch，在请求里
下载一百多兆会把整个面板冻住（`core/async_runtime.py` 里有「一次试渲染把面板冻了
19.6 秒」的实测记录）。所以是「接口起一个线程 → 页面轮询进度」，状态放在这个模块的
单例里（面板单进程，不做持久化；页面刷新后重新查一次就有了）。
"""

import concurrent.futures
import importlib
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

from core import render as _render

# ======================================================================
# 下载源
# ======================================================================

MIRRORS = [
    {
        "id": "npmmirror",
        "name": "国内镜像（推荐）",
        "browser_base": "https://registry.npmmirror.com/-/binary/chrome-for-testing",
        "pypi": "https://pypi.tuna.tsinghua.edu.cn/simple",
        "desc": "浏览器包走 npmmirror，Python 包装清华源 —— 国内速度快",
    },
    {
        "id": "official",
        "name": "官方源",
        "browser_base": "https://storage.googleapis.com/chrome-for-testing-public",
        "pypi": "",
        "desc": "Google 官方 + PyPI 官方；国内可能很慢甚至连不上",
    },
]

DEFAULT_MIRROR = "npmmirror"

#: 自定义下载地址（页面上的 base_url）允许的主机名白名单。
#:
#: base_url 来自请求体，以前不校验就直接拼进下载 URL —— 等于让管理员接口变成
#: 「让面板去任意 https 地址下载一个 zip 回来解压」：内网地址能被拿来探测，
#: 不可信的主机会被拿来喂压缩包。现在只认 https + 白名单主机。白名单直接从
#: MIRRORS 的 browser_base 推出来（新增下载源自动放行）；想用自己的镜像得先在
#: 代码里加进 MIRRORS，页面上手填的地址不再能指向别处。
ALLOWED_HOSTS = frozenset(
    urllib.parse.urlparse(m["browser_base"]).hostname for m in MIRRORS)

#: 版本号形状：130.0.6723.69 这种点分数字。它会直接拼进下载路径，不校验的话
#: "../../x" 之类就能改变路径层级。
_VERSION_RE = re.compile(r"^\d+(?:\.\d+)*$")

#: 兜底版本：拿不到 Playwright 自带元数据时用它（EasyBot 当年用的那个，
#: 在线上服务器验证过能跑）。正常情况下用 Playwright 自带的版本。
FALLBACK_VERSION = "130.0.6723.69"

#: 内核包名前缀 —— chrome-for-testing 的发布物叫 `chrome-<平台>.zip`
PACKAGE_PREFIX = "chrome"

#: 一次读多少字节。256KB 是「进度够细」和「系统调用别太碎」之间的折中。
CHUNK = 256 * 1024

#: 进度写入的最小间隔（秒）—— 别为每 256KB 抢一次锁
_PROGRESS_EVERY = 0.25

#: 并发分段下载（借鉴 chaoxing-auto：纯标准库 Range 分段 + 预分配单文件按偏移写）。
#: 8 连接能把慢镜像的速度拉起来；源不支持 Range 或文件太小时自动退回单连接。
_DOWNLOAD_CONNECTIONS = 8
_MIN_SEGMENT_BYTES = 4 * 1024 * 1024

#: 单次 socket 读超时（秒）：下载源这么久一个字节都不回就判卡死，
#: 给明确中文错误让用户换源，而不是无限停在 0 B
_READ_TIMEOUT = 30

#: 状态里保留多少行输出（给「展开看详情」用）
LOG_KEEP = 60


class _Cancelled(Exception):
    """用户点了取消。内部用。"""


def mirrors() -> list:
    return [dict(m) for m in MIRRORS]


def _find_mirror(mid: str) -> dict:
    for m in MIRRORS:
        if m["id"] == (mid or "").strip():
            return m
    return {}


def validate_base_url(base_url: str) -> str:
    """校验页面传来的自定义下载地址，合格就返回去掉尾部斜杠的地址。

    不合格抛 ValueError，消息是给用户看的（main.py 接到后回 400）。
    规则：必须 https、主机名在白名单内（ALLOWED_HOSTS）、不带用户名密码 /
    查询串 / #片段 —— 下载路径只有「<base>/<版本>/<平台>/<包名>.zip」这一种形状。
    """
    base = (base_url or "").strip().rstrip("/")
    try:
        parsed = urllib.parse.urlsplit(base)
        host = parsed.hostname
    except ValueError:
        raise ValueError("下载地址格式不正确") from None
    if parsed.scheme.lower() != "https":
        raise ValueError("下载地址必须是 https://")
    if not host:
        raise ValueError("下载地址缺少主机名")
    if host not in ALLOWED_HOSTS:
        raise ValueError("下载地址的主机名不在白名单内（可用："
                         + "、".join(sorted(ALLOWED_HOSTS)) + "）")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("下载地址不能带用户名、密码、查询串或 # 片段")
    return base


def validate_version(version: str) -> str:
    """校验页面传来的版本号（数字(.数字)*），合格就返回去空白后的值；否则抛 ValueError。"""
    version = (version or "").strip()
    if not _VERSION_RE.match(version):
        raise ValueError("版本号格式不对，应形如 "
                         f"{FALLBACK_VERSION}（只用数字和点）")
    return version


# ======================================================================
# 小工具
# ======================================================================

def _has_playwright() -> bool:
    """装没装 playwright。刚 pip 装完时调用方先 invalidate_caches() 再问。"""
    try:
        return importlib.util.find_spec("playwright") is not None
    except (ImportError, ValueError):
        return False


def playwright_chrome_version() -> str:
    """Playwright 自带的 Chromium 版本号（拿它当默认下载版本）。

    读的是 playwright 包里的 `driver/package/browsers.json` —— 那是它自己用来
    决定「该下哪个 revision」的元数据，跟着它下就能保证引擎和内核配套。
    读不到返回空串（调用方回落 FALLBACK_VERSION）。
    """
    try:
        import playwright
        path = os.path.join(os.path.dirname(playwright.__file__),
                            "driver", "package", "browsers.json")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        for item in data.get("browsers") or []:
            if item.get("name") in ("chromium", "chromium-headless-shell"):
                version = str(item.get("browserVersion") or "").strip()
                if version:
                    return version
    except Exception:
        pass
    return ""


def _mb(n: int) -> str:
    return f"{n / 1024 / 1024:.1f} MB"


# ======================================================================
# 安装器
# ======================================================================

class BrowserInstaller:
    """下载浏览器核心的单例。线程安全：页面轮询和后台下载线程都要碰状态。"""

    def __init__(self, log=None, browser_dir: str = ""):
        self.log = log
        self._dir = browser_dir or _render.panel_browser_dir()
        self._lock = threading.Lock()
        self._thread = None
        self._proc = None                  # 正在跑的 pip 子进程（取消时要 kill）
        self._resps = set()                # 正在读的 HTTP 响应（并发时多个，取消要逐个 close）
        self._cancel = threading.Event()
        self._state = self._blank()

    # ------------------------------------------------------------------
    # 给页面看的
    # ------------------------------------------------------------------

    def status(self) -> dict:
        """给页面轮询的状态快照。

        只回前端真正读的字段（state/step/message/received/total/percent/
        error/mirror/mirror_name/version/tag/started_at/skipped），外加
        download_logs / install_logs 给「下载浏览器核心」小窗的两栏日志用，
        logs 保留两者的合并顺序作兼容。url/browser/finished_at 没人读，不出门。
        skipped 字段仅留作老状态兼容，现在点「下载」总会实际下载内核。
        """
        with self._lock:
            state = dict(self._state)
            for key in ("url", "browser", "finished_at"):
                state.pop(key, None)
            # 复制一份再出门：_say() 还在后台线程往列表里追加，别让 jsonify
            # 序列化时撞上原地修改
            for key in ("logs", "download_logs", "install_logs"):
                state[key] = list(state.get(key) or [])
            return state

    # ------------------------------------------------------------------
    # 控制
    # ------------------------------------------------------------------

    def start(self, *, mirror: str = "", version: str = "", base_url: str = "") -> dict:
        """开始下载。已经有一个在跑就抛 RuntimeError（页面回一句人话）。

        base_url / version 来自请求体，在这里校验（见 validate_base_url /
        validate_version）：不合格抛 ValueError，main.py 接到后回 400。
        version 留空 = 跟着 Playwright 自带的版本走（那一支是可信来源，不用校验）。
        """
        with self._lock:
            if self._state["state"] == "running":
                raise RuntimeError("已经有一个下载任务在跑，等它结束或先取消")
            picked = _find_mirror(mirror) or _find_mirror(DEFAULT_MIRROR)
            tag = _render.platform_tag()
            given_version = str(version or "").strip()
            version = (validate_version(given_version) if given_version
                       else playwright_chrome_version() or FALLBACK_VERSION)
            given_base = str(base_url or "").strip()
            base = validate_base_url(given_base) if given_base else picked["browser_base"]
            url = f"{base}/{version}/{tag}/{PACKAGE_PREFIX}-{tag}.zip"

            self._cancel.clear()
            self._state = self._blank()
            self._state.update({
                "state": "running", "step": "pip", "message": "准备中…",
                "mirror": picked["id"], "mirror_name": picked["name"],
                "version": version, "tag": tag, "url": url,
                "started_at": int(time.time()),
            })
            self._thread = threading.Thread(
                target=self._run, args=(picked, version, tag, url),
                name="wm-browser-install", daemon=True)
            self._thread.start()
            if self.log:
                self.log.info(f"[浏览器核心] 开始下载：{url}")
        # 注意别在 with 里调 status()：那把锁不可重入，会把自己锁死
        return self.status()

    def cancel(self) -> bool:
        """请求取消。返回 False 表示当前没有任务在跑。"""
        with self._lock:
            if self._state["state"] != "running":
                return False
            self._cancel.set()
            proc = self._proc
            resps = list(self._resps)
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass
        # 光设 Event 不够：下载线程可能正阻塞在 resp.read() 里，回不到
        # _check_cancel()。主动关掉全部连接，让每个 read 立刻抛出、线程马上退出。
        for resp in resps:
            try:
                resp.close()
            except Exception:
                pass
        self._say("收到取消，正在停下…", "download")
        return True

    # ------------------------------------------------------------------
    # 内部：状态
    # ------------------------------------------------------------------

    def _blank(self) -> dict:
        return {
            "state": "idle", "step": "", "message": "",
            "received": 0, "total": 0, "percent": None,
            "mirror": "", "mirror_name": "", "version": "", "tag": "",
            "url": "", "browser": "", "error": "",
            "logs": [], "download_logs": [], "install_logs": [],
            "started_at": 0, "finished_at": 0,
            "skipped": False,
        }

    def _set(self, **fields) -> None:
        with self._lock:
            self._state.update(fields)

    def _say(self, line: str, kind: str = "install", touch_message: bool = True) -> None:
        """往状态里记一行（小窗两栏日志用），可选同时刷 message。"""
        if not line:
            return
        with self._lock:
            for key in ("logs", "download_logs" if kind == "download" else "install_logs"):
                logs = self._state[key]
                if not logs or logs[-1] != line:
                    logs.append(line)
                    if len(logs) > LOG_KEEP:
                        del logs[:-LOG_KEEP]
            if touch_message:
                self._state["message"] = line

    def _finish(self, state: str, message: str, **extra) -> None:
        with self._lock:
            self._state.update(state=state, message=message,
                               finished_at=int(time.time()), **extra)

    def _check_cancel(self) -> None:
        if self._cancel.is_set():
            raise _Cancelled()

    # ------------------------------------------------------------------
    # 内部：主流程
    # ------------------------------------------------------------------

    def _run(self, mirror: dict, version: str, tag: str, url: str) -> None:
        try:
            if not _has_playwright():
                self._set(step="pip", message="正在安装 Playwright（pip）…")
                self._pip_install(mirror)
            self._check_cancel()

            # 本机有没有浏览器都照常下载：用户可能想强制用面板下载的固定版本
            # 内核（避免系统浏览器升级带来渲染差异），「点下载」就是明确的下载意图，
            # 不该擅自跳过。渲染时优先用哪个仍由 renderer.browser_preference 决定。
            self._set(step="download", message="正在下载浏览器核心…",
                      received=0, total=0, percent=None)
            zip_path = self._download(url, version, tag)
            self._check_cancel()

            self._set(step="unpack", message="正在解压…",
                      received=0, total=0, percent=0)
            exe = self._unpack(zip_path, version, tag)

            self._set(step="verify", message="正在验证…")
            if not (exe and os.path.isfile(exe)):
                raise RuntimeError("解压完了但没找到可执行文件（压缩包内容可能变了）")
            self._finish("done", f"浏览器核心已就绪：{exe}", browser=exe, percent=100)
            if self.log:
                self.log.info(f"[浏览器核心] 安装完成：{exe}")
                self.log.info("[浏览器核心] 去「图片渲染」卡点一下「自检」确认能出图")
        except _Cancelled:
            self._finish("cancelled", "已取消")
            if self.log:
                self.log.info("[浏览器核心] 下载已取消")
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            self._finish("failed", "下载失败", error=message)
            if self.log:
                self.log.warning(f"[浏览器核心] 下载失败：{message}")

    # ---- 第 1 步：pip ----

    def _pip_install(self, mirror: dict) -> None:
        """装 playwright 包。

        权限问题各退一步重试（`--user`，再不行 `--break-system-packages`）：
        服务器上的 Python 常常是系统 Python，直接装会撞 Permission denied 或
        PEP 668（externally-managed-environment），而用户没法在页面上换解释器。
        """
        base_cmd = [sys.executable, "-m", "pip", "install", "playwright"]
        if mirror.get("pypi"):
            base_cmd += ["-i", mirror["pypi"]]
        env = dict(os.environ, PIP_DISABLE_PIP_VERSION_CHECK="1")

        ok, lines = self._run_cmd(base_cmd, env=env)
        importlib.invalidate_caches()          # 刚落盘的包，让 find_spec 立刻看得见
        if ok and _has_playwright():
            self._say("Playwright 已装好")
            return

        text = "\n".join(lines)
        if "No module named pip" in text:
            raise RuntimeError(
                f"面板用的这个 Python 里没有 pip（{sys.executable}）。"
                f"先手动跑一次：{sys.executable} -m ensurepip --upgrade")

        if "externally-managed-environment" in text:
            retry = base_cmd + ["--user", "--break-system-packages"]
            note = "这个 Python 是系统管理的（PEP 668），加 --break-system-packages 重试"
        elif ("Permission denied" in text or "not permitted" in text.lower()
              or "PermissionError" in text):
            retry = base_cmd + ["--user"]
            note = "当前用户没权限写 site-packages，改用 --user 重试"
        else:
            raise RuntimeError("pip 装 playwright 失败：" + _last_line(lines))

        self._say(note)
        if self.log:
            self.log.info(f"[浏览器核心] {note}")
        ok, lines = self._run_cmd(retry, env=env)
        importlib.invalidate_caches()
        if not ok or not _has_playwright():
            raise RuntimeError("pip 装 playwright 失败：" + _last_line(lines))
        self._say("Playwright 已装好")

    def _run_cmd(self, cmd: list, env=None):
        """跑一个命令，输出一行一行收进状态（顺便查取消）。返回 (成功, 行列表)。"""
        lines = []
        try:
            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", env=env)
        except OSError as exc:
            return False, [f"{type(exc).__name__}: {exc}"]
        with self._lock:
            self._proc = proc
        try:
            assert proc.stdout is not None
            for raw in proc.stdout:
                line = raw.strip()
                if line:
                    lines.append(line)
                    self._say(line)
                self._check_cancel()
            code = proc.wait()
        except _Cancelled:
            try:
                proc.kill()
            except Exception:
                pass
            raise
        finally:
            with self._lock:
                self._proc = None
        return code == 0, lines

    # ---- 第 2 步：下载（Range 并发 + 单连接兜底） ----

    def _open(self, url: str, extra_headers: dict = None):
        """发一个带 UA 的 GET，并登记响应，取消时好统一 close 唤醒 read()。"""
        headers = {"User-Agent": "WindmoonPanel-BrowserInstaller/1.0"}
        if extra_headers:
            headers.update(extra_headers)
        resp = urllib.request.urlopen(
            urllib.request.Request(url, headers=headers), timeout=_READ_TIMEOUT)
        with self._lock:
            self._resps.add(resp)
        return resp

    def _close_resp(self, resp) -> None:
        with self._lock:
            self._resps.discard(resp)
        try:
            resp.close()
        except Exception:
            pass

    def _wrap_error(self, exc: Exception, url: str) -> Exception:
        """把底层异常翻成给用户的中文原因；取消标志优先。"""
        if isinstance(exc, _Cancelled):
            return exc
        if self._cancel.is_set():
            return _Cancelled()
        if isinstance(exc, urllib.error.HTTPError):
            if exc.code == 404:
                return RuntimeError(
                    f"这个版本在下载源上没有（HTTP 404）：{url}。"
                    "换个版本号，或换成官方源再试")
            return RuntimeError(f"下载失败：HTTP {exc.code}（{url}）")
        if isinstance(exc, urllib.error.URLError):
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                return RuntimeError(
                    f"下载源超过 {_READ_TIMEOUT} 秒没有响应（{url}），"
                    "可能网络不通或镜像限流，换个下载源再试")
            return RuntimeError(
                f"连不上下载源（{url}）：{exc.reason}。换个下载源再试")
        if isinstance(exc, (TimeoutError, socket.timeout)):
            return RuntimeError(
                f"下载源超过 {_READ_TIMEOUT} 秒没有响应（{url}），"
                "可能网络不通或镜像限流，换个下载源再试")
        if isinstance(exc, OSError):
            return RuntimeError(f"写文件失败：{exc}")
        if isinstance(exc, ValueError):
            return RuntimeError(f"下载流已关闭：{exc}")
        return exc

    def _probe_range(self, url: str):
        """Range: bytes=0-0 探测源是否支持分段，返回 (总长度, 是否支持)。

        不支持 / 解析不出总长时返回 (0, False) 走单连接；404 等真实故障直接抛出。
        """
        try:
            resp = self._open(url, {"Range": "bytes=0-0"})
        except Exception as exc:
            raise self._wrap_error(exc, url) from exc
        try:
            status = getattr(resp, "status", None) or resp.getcode()
            cr = resp.headers.get("Content-Range") or ""
            if status != 206 or "bytes" not in cr or "/" not in cr:
                return 0, False
            try:
                total = int(cr.rsplit("/", 1)[-1])
            except ValueError:
                return 0, False
            return total, total > 0
        except Exception as exc:
            raise self._wrap_error(exc, url) from exc
        finally:
            self._close_resp(resp)

    def _download_single(self, url: str, part: str) -> None:
        """单连接下载：read1 有多少读多少，慢速流下进度也实时动。"""
        try:
            resp = self._open(url)
        except Exception as exc:
            raise self._wrap_error(exc, url) from exc
        try:
            total = int(resp.headers.get("Content-Length") or 0)
            got = 0
            last = 0.0
            read_some = getattr(resp, "read1", resp.read)
            with open(part, "wb") as fp:
                while True:
                    self._check_cancel()
                    chunk = read_some(CHUNK)
                    if not chunk:
                        break
                    fp.write(chunk)
                    got += len(chunk)
                    now = time.time()
                    if now - last >= _PROGRESS_EVERY:
                        last = now
                        self._set(received=got, total=total,
                                  percent=(int(got * 100 / total) if total else None))
        except Exception as exc:
            raise self._wrap_error(exc, url) from exc
        finally:
            self._close_resp(resp)
        if got <= 0:
            raise RuntimeError(f"下载源返回了空文件（{url}）")

    def _download_parallel(self, url: str, part: str, total: int) -> None:
        """8 连接 Range 分段，预分配单文件、各线程按偏移并发写，不需合并。

        任一段失败就整体回退单连接重下（宁慢勿错，不留半截文件），
        与 chaoxing-auto 的策略一致；取消时 cancel() 会 close 掉所有连接。
        """
        conns = min(_DOWNLOAD_CONNECTIONS, max(1, total // _MIN_SEGMENT_BYTES))
        seg_len = total // conns
        ranges = []
        for i in range(conns):
            start = i * seg_len
            end = total - 1 if i == conns - 1 else (i + 1) * seg_len - 1
            ranges.append((i + 1, start, end))

        with open(part, "wb") as fp:
            fp.truncate(total)
        progress = {"written": 0, "last": 0.0}
        p_lock = threading.Lock()

        def bump(n: int) -> None:
            with p_lock:
                progress["written"] += n
                now = time.time()
                if now - progress["last"] >= _PROGRESS_EVERY:
                    progress["last"] = now
                    got = progress["written"]
                    self._set(received=got, total=total,
                              percent=int(got * 100 / total))

        def segment(idx: int, start: int, end: int) -> None:
            expect = end - start + 1
            got = 0
            try:
                resp = self._open(url, {"Range": f"bytes={start}-{end}"})
            except Exception as exc:
                raise self._wrap_error(exc, url) from exc
            try:
                status = getattr(resp, "status", None) or resp.getcode()
                if status != 206:
                    raise RuntimeError(
                        f"第 {idx}/{conns} 段：下载源未返回 206，分段不可用")
                read_some = getattr(resp, "read1", resp.read)
                with open(part, "r+b") as fp:
                    fp.seek(start)
                    while True:
                        self._check_cancel()
                        chunk = read_some(CHUNK)
                        if not chunk:
                            break
                        if got + len(chunk) > expect:
                            raise RuntimeError(
                                f"第 {idx}/{conns} 段：返回数据超出请求范围")
                        fp.write(chunk)
                        got += len(chunk)
                        bump(len(chunk))
            except Exception as exc:
                raise self._wrap_error(exc, url) from exc
            finally:
                self._close_resp(resp)
            if got != expect:
                raise RuntimeError(f"第 {idx}/{conns} 段只下到 {got}/{expect} 字节")
            self._say(f"分段 {idx}/{conns} 完成", "download", touch_message=False)

        error = None
        with concurrent.futures.ThreadPoolExecutor(max_workers=conns) as pool:
            futures = [pool.submit(segment, idx, start, end)
                       for idx, start, end in ranges]
            for fut in concurrent.futures.as_completed(futures):
                try:
                    fut.result()
                except Exception as exc:
                    if error is None:
                        error = exc
        if error is not None:
            if isinstance(error, _Cancelled) or self._cancel.is_set():
                raise _Cancelled()
            self._say(f"并发下载失败（{error}），回退单连接重下", "download")
            self._set(received=0, total=total, percent=0)
            self._download_single(url, part)
        else:
            self._set(received=total, total=total, percent=100)
            self._say(f"并发下载完成：{_mb(total)}（{conns} 连接）",
                      "download", touch_message=False)

    def _download(self, url: str, version: str, tag: str) -> str:
        folder = os.path.join(self._dir, "_download")
        os.makedirs(folder, exist_ok=True)
        part = os.path.join(folder, f"{PACKAGE_PREFIX}-{tag}-{version}.zip.part")
        final = part[:-5]

        try:
            total, ranged = self._probe_range(url)
            if ranged and total >= _MIN_SEGMENT_BYTES * _DOWNLOAD_CONNECTIONS:
                self._say("下载源支持分段，开始并发下载", "download")
                self._download_parallel(url, part, total)
            else:
                self._say("使用单连接下载", "download")
                self._download_single(url, part)
        except Exception:
            _quiet_remove(part)
            raise
        finally:
            with self._lock:
                self._resps.clear()

        size = os.path.getsize(part)
        os.replace(part, final)
        self._set(received=size, total=size, percent=100)
        self._say(f"下载完成：{_mb(size)}", "download")
        return final

    # ---- 第 3 步：解压 ----

    def _unpack(self, zip_path: str, version: str, tag: str) -> str:
        final_dir = os.path.join(self._dir, f"{PACKAGE_PREFIX}-{version}-{tag}")
        staging = os.path.join(self._dir, f".staging-{int(time.time())}")
        shutil.rmtree(staging, ignore_errors=True)
        os.makedirs(staging, exist_ok=True)

        try:
            with zipfile.ZipFile(zip_path) as zf:
                root = os.path.abspath(staging)
                infos = zf.infolist()
                for info in infos:
                    dest = os.path.abspath(os.path.join(staging, info.filename))
                    if dest != root and not dest.startswith(root + os.sep):
                        raise RuntimeError(f"压缩包里有不安全的路径：{info.filename}")
                total = sum(max(0, int(i.file_size)) for i in infos) or 1
                done = 0
                last = 0.0
                # 逐条自己写而不是 extractall：大文件能分块报解压进度，
                # 也能在解压中途响应「取消」
                for info in infos:
                    self._check_cancel()
                    dest = os.path.abspath(os.path.join(staging, info.filename))
                    if info.is_dir():
                        os.makedirs(dest, exist_ok=True)
                        continue
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    with zf.open(info) as src, open(dest, "wb") as fp:
                        while True:
                            self._check_cancel()
                            chunk = src.read(CHUNK)
                            if not chunk:
                                break
                            fp.write(chunk)
                            done += len(chunk)
                            now = time.time()
                            if now - last >= _PROGRESS_EVERY:
                                last = now
                                self._set(received=done, total=total,
                                          percent=int(done * 100 / total))
                self._set(received=total, total=total, percent=100)

            rel = _render.exe_in_package(tag)
            exe = os.path.join(staging, rel)
            if not os.path.isfile(exe):
                raise RuntimeError("压缩包里没有预期的可执行文件")
            if not tag.startswith("win"):
                # zipfile 不还原可执行位（Linux 上不 chmod 的话浏览器起不来）
                _chmod_exec(os.path.join(staging, f"{PACKAGE_PREFIX}-{tag}"))
                os.chmod(exe, 0o755)

            shutil.rmtree(final_dir, ignore_errors=True)
            os.replace(staging, final_dir)      # 一次性就位，不留半截目录
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        finally:
            _quiet_remove(zip_path)             # 一百多兆的安装包，装好就没用了

        self._say("解压完成")
        return os.path.join(final_dir, rel)


def _chmod_exec(package_dir: str) -> None:
    """把包目录里需要执行位的几个文件补上（zipfile 不带权限）。"""
    for name in ("chrome", "chrome_crashpad_handler", "chrome_sandbox",
                 "chrome-wrapper", "xdg-mime", "xdg-settings"):
        path = os.path.join(package_dir, name)
        if os.path.isfile(path):
            try:
                os.chmod(path, 0o755)
            except OSError:
                pass


def _quiet_remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _last_line(lines: list) -> str:
    for line in reversed(lines or []):
        if line.strip():
            return line.strip()
    return "（没有任何输出）"
