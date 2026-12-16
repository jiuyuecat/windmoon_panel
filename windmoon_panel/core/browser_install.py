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

import importlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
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

#: 兜底版本：拿不到 Playwright 自带元数据时用它（EasyBot 当年用的那个，
#: 在线上服务器验证过能跑）。正常情况下用 Playwright 自带的版本。
FALLBACK_VERSION = "130.0.6723.69"

#: 内核包名前缀 —— chrome-for-testing 的发布物叫 `chrome-<平台>.zip`
PACKAGE_PREFIX = "chrome"

#: 一次读多少字节。256KB 是「进度够细」和「系统调用别太碎」之间的折中。
CHUNK = 256 * 1024

#: 进度写入的最小间隔（秒）—— 别为每 256KB 抢一次锁
_PROGRESS_EVERY = 0.25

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
        self._cancel = threading.Event()
        self._state = self._blank()

    # ------------------------------------------------------------------
    # 给页面看的
    # ------------------------------------------------------------------

    def status(self) -> dict:
        """给页面轮询的状态快照。

        只回前端真正读的字段（state/step/message/received/total/percent/
        error/mirror/mirror_name/version/tag/started_at/skipped）。logs 只留给
        内部去重（页面没有展开日志的 UI），url/browser/finished_at 同样没人读
        —— 都不出门。skipped=True 表示检测到本机浏览器、跳过了内核下载。
        """
        with self._lock:
            state = dict(self._state)
            for key in ("logs", "url", "browser", "finished_at"):
                state.pop(key, None)
            return state

    # ------------------------------------------------------------------
    # 控制
    # ------------------------------------------------------------------

    def start(self, *, mirror: str = "", version: str = "", base_url: str = "") -> dict:
        """开始下载。已经有一个在跑就抛 RuntimeError（页面回一句人话）。"""
        with self._lock:
            if self._state["state"] == "running":
                raise RuntimeError("已经有一个下载任务在跑，等它结束或先取消")
            picked = _find_mirror(mirror) or _find_mirror(DEFAULT_MIRROR)
            tag = _render.platform_tag()
            version = (str(version or "").strip()
                       or playwright_chrome_version() or FALLBACK_VERSION)
            base = (str(base_url or "").strip() or picked["browser_base"]).rstrip("/")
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
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass
        self._say("收到取消，正在停下…")
        return True

    # ------------------------------------------------------------------
    # 内部：状态
    # ------------------------------------------------------------------

    def _blank(self) -> dict:
        return {
            "state": "idle", "step": "", "message": "",
            "received": 0, "total": 0, "percent": None,
            "mirror": "", "mirror_name": "", "version": "", "tag": "",
            "url": "", "browser": "", "error": "", "logs": [],
            "started_at": 0, "finished_at": 0,
            "skipped": False,
        }

    def _set(self, **fields) -> None:
        with self._lock:
            self._state.update(fields)

    def _say(self, line: str) -> None:
        """往状态里记一行（页面能展开看），同时刷 message。"""
        if not line:
            return
        with self._lock:
            logs = self._state["logs"]
            if not logs or logs[-1] != line:
                logs.append(line)
                if len(logs) > LOG_KEEP:
                    del logs[:-LOG_KEEP]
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

            # 下载内核之前先看本机有没有现成的 Chrome / Edge：有就直接用，
            # 不白下这一百多兆。只有系统里真的没有才走原来的下载流程。
            try:
                system_browser = _render.find_system_browser() or ""
            except Exception as exc:
                system_browser = ""
                if self.log:
                    self.log.warning(
                        f"[浏览器核心] 探测本机浏览器失败，继续下载内核：{exc}")
            if system_browser and os.path.isfile(system_browser):
                self._check_cancel()
                message = f"已检测到本机浏览器，直接使用，未下载内核：{system_browser}"
                self._finish("done", message, browser=system_browser,
                             percent=100, skipped=True, step="")
                if self.log:
                    self.log.info(f"[浏览器核心] {message}")
                return

            self._set(step="download", message="正在下载浏览器核心…",
                      received=0, total=0, percent=None)
            zip_path = self._download(url, version, tag)
            self._check_cancel()

            self._set(step="unpack", message="正在解压…", percent=None)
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

    # ---- 第 2 步：下载 ----

    def _download(self, url: str, version: str, tag: str) -> str:
        folder = os.path.join(self._dir, "_download")
        os.makedirs(folder, exist_ok=True)
        part = os.path.join(folder, f"{PACKAGE_PREFIX}-{tag}-{version}.zip.part")
        final = part[:-5]

        request = urllib.request.Request(
            url, headers={"User-Agent": "WindmoonPanel-BrowserInstaller/1.0"})
        try:
            with urllib.request.urlopen(request, timeout=30) as resp, open(part, "wb") as fp:
                total = int(resp.headers.get("Content-Length") or 0)
                got = 0
                last = 0.0
                while True:
                    self._check_cancel()
                    chunk = resp.read(CHUNK)
                    if not chunk:
                        break
                    fp.write(chunk)
                    got += len(chunk)
                    now = time.time()
                    if now - last >= _PROGRESS_EVERY:
                        last = now
                        self._set(received=got, total=total,
                                  percent=(int(got * 100 / total) if total else None))
        except _Cancelled:
            _quiet_remove(part)
            raise
        except urllib.error.HTTPError as exc:
            _quiet_remove(part)
            if exc.code == 404:
                raise RuntimeError(
                    f"这个版本在下载源上没有（HTTP 404）：{version}。"
                    f"换个版本号，或换成官方源再试") from exc
            raise RuntimeError(f"下载失败：HTTP {exc.code}（{url}）") from exc
        except urllib.error.URLError as exc:
            _quiet_remove(part)
            raise RuntimeError(
                f"连不上下载源（{url}）：{exc.reason}。换个下载源再试") from exc
        except OSError as exc:
            _quiet_remove(part)
            raise RuntimeError(f"写文件失败：{exc}") from exc

        os.replace(part, final)
        self._set(received=os.path.getsize(final), total=os.path.getsize(final),
                  percent=100)
        self._say(f"下载完成：{_mb(os.path.getsize(final))}")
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
                for name in zf.namelist():
                    dest = os.path.abspath(os.path.join(staging, name))
                    if dest != root and not dest.startswith(root + os.sep):
                        raise RuntimeError(f"压缩包里有不安全的路径：{name}")
                zf.extractall(staging)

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
