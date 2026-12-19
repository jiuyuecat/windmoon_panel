"""
渲染服务（系统级）
==================

面板上**所有插件共用**的「把 HTML 变成图片」的服务。放系统层而不是某个插件里，
是因为不止 mc_console 要用：QQ 群里的图片卡片（玩家信息、服务器状态、帮助图、
抽奖结果…）都是同一件事 —— 拼一段 HTML，交给无头浏览器截一张 PNG。

它对外只暴露两件事：

    RenderService.render(html, *, width=..., height=..., scale=..., selector=...)
        渲染一段 HTML，返回 PNG 的字节。同步阻塞，只能在
        `await core_api.run_blocking(...)` 或 Flask 线程里调。

    RenderService.status()          当前渲染器状态（引擎、浏览器路径、并发、最近错误）

以及一个系统级的自检接口 `probe()`：真渲染一张图，验证链路通不通。

## 引擎

只有一个后端：**playwright**。能等页面渲染完（`networkidle`）、能注入变量、
能按元素裁剪（`selector`），画质与稳定性都最好。复用系统已装的 Chrome / Edge
（直接给 `executable_path`），**不下载浏览器**。需要 `pip install playwright`
（只要包本身，不用再跑 `playwright install` 下载 Chromium）。

> 早先还留过一个 html2image 兜底后端，后来删了：它走浏览器的 `--screenshot`，
> 不能等异步渲染完成、不能注入变量、不能按网址加载 —— 而图片模板**必须**按
> 网址加载（那是个完整的 Vue 应用），所以它对真正要用的场景根本使不上劲，
> 只会让人以为「引擎切过去就能用」。少一个后端也少一条没人跑的代码路径。

**playwright 面板不自带**，装到面板用的那个 Python 环境里才生效。没装时
`status()` 会报 `engine_effective=""`，`render()` 抛 RenderUnavailable 并带上
原因；系统设置页的「图片渲染」卡会把缺的包直接写在页面上（`pip install …`）。
渲染需要本机有 Chrome 或 Edge —— 面板只借用，不安装浏览器。

## 并发

无头浏览器很吃内存（一个实例几十到几百 MB），所以同时渲染的张数有上限
（`renderer.concurrency`，默认 2）。用 `threading.Semaphore` 在**调用方线程**
里排队，不是把活丢进一个线程池 —— 调用方本来就多半在
`run_blocking` 的线程池里，再套一层池会互相等死。

## 为什么放在 core/ 而不是插件里

放这儿之后，插件不必各自实现一遍「找浏览器 / 起进程 / 等渲染 / 截图 / 收尾」，
也不必各自在系统设置里塞一套浏览器路径配置。插件只需要
`core_api.render` 拿到服务、调 `render()`。
"""

import os
import platform
import shutil
import sys
import threading
import time
from contextlib import contextmanager
from typing import Optional

# ======================================================================
# 浏览器探测
# ======================================================================
# 顺序即优先级：Chrome 的画质和兼容性最好，Edge 是 Chromium 内核同样可用。
# 允许用户在系统设置里手动指定路径，指定了就用指定的（放在最前）。

_WINDOWS_CHROME_CANDIDATES = [
    r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
    r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
    r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
]

_WINDOWS_EDGE_CANDIDATES = [
    r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
    r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe",
]

_WINDOWS_CANDIDATES = _WINDOWS_CHROME_CANDIDATES + _WINDOWS_EDGE_CANDIDATES

_LINUX_CANDIDATES = [
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/snap/bin/chromium",
    "/usr/lib/chromium/chromium",
    "/usr/lib/chromium-browser/chromium-browser",
    "/usr/lib/google-chrome/google-chrome",
    "/opt/google/chrome/chrome",
]

_MAC_CANDIDATES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
]

# PATH 兜底的常见可执行文件名（有些发行版装在非标准位置）
_PATH_BROWSER_NAMES = (
    "google-chrome", "google-chrome-stable", "chromium",
    "chromium-browser", "chrome", "msedge",
)


def _windows_registry_paths(exe: str) -> list:
    """Windows 注册表 App Paths 里某个浏览器可执行文件的登记路径。

    有些机器把 Chrome / Edge 装在非默认目录，静态候选扫不到，但安装器通常
    会在 App Paths 里留下登记。winreg 只在 Windows 上存在，读注册表也可能
    因权限或键缺失失败 —— 全部吞掉，不影响其它探测。
    """
    if not sys.platform.startswith("win"):
        return []
    try:
        import winreg
    except Exception:
        return []
    out = []
    base = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
    try:
        hives = (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER)
    except Exception:
        return []
    for hive in hives:
        try:
            with winreg.OpenKey(hive, base + "\\" + exe) as key:
                value, _kind = winreg.QueryValueEx(key, "")
        except Exception:
            continue
        if not value:
            continue
        try:
            path = os.path.expandvars(str(value).strip().strip('"'))
            exists = bool(path) and os.path.isfile(path)
        except Exception:
            continue
        if exists and path not in out:
            out.append(path)
    return out


def _windows_registry_candidates() -> list:
    return (_windows_registry_paths("chrome.exe")
            + _windows_registry_paths("msedge.exe"))


def _system_candidate_paths() -> list:
    if sys.platform.startswith("win"):
        raw = (list(_WINDOWS_CHROME_CANDIDATES)
               + _windows_registry_paths("chrome.exe")
               + list(_WINDOWS_EDGE_CANDIDATES)
               + _windows_registry_paths("msedge.exe"))
    elif sys.platform == "darwin":
        raw = list(_MAC_CANDIDATES)
    else:
        raw = list(_LINUX_CANDIDATES)
    out = []
    for p in raw:
        try:
            expanded = os.path.expandvars(p)
        except Exception:
            continue
        if expanded:
            out.append(expanded)
    return out


def _which_candidate_paths() -> list:
    out = []
    for name in _PATH_BROWSER_NAMES:
        try:
            found = shutil.which(name)
        except Exception:
            found = None
        if found:
            out.append(found)
    return out


def _candidates() -> list:
    """系统标准安装位置（含 Windows 注册表 App Paths）的候选路径。"""
    return _system_candidate_paths()


def _browser_kind(path: str) -> str:
    """从路径猜浏览器类型：chrome / msedge / chromium / 空串。"""
    if not path:
        return ""
    low = path.replace("\\", "/").lower()
    base = os.path.basename(low)
    if (base.startswith("msedge") or "microsoft edge" in low
            or "/microsoft/edge/" in low):
        return "msedge"
    if "chromium" in base or "/chromium/" in low or "/chromium-" in low:
        return "chromium"
    if "chrome" in base or "google-chrome" in base or "chrome for testing" in low:
        return "chrome"
    return ""


def _suggest_channel(kind: str, source: str) -> str:
    """系统 Chrome / Edge 优先尝试对应的 Playwright channel；其余直接走路径。"""
    if source != "system":
        return ""
    if kind == "chrome":
        return "chrome"
    if kind == "msedge":
        return "msedge"
    return ""


_BROWSER_NAMES = {
    "chrome": "Google Chrome",
    "msedge": "Microsoft Edge",
    "chromium": "Chromium",
    "": "未知浏览器",
}


def _make_candidate(path: str, source: str) -> dict:
    """构造一个候选。name 是给用户看的中文名，其余字段渲染和设置页都要用。"""
    kind = _browser_kind(path)
    return {
        "name": "面板下载内核" if source == "panel" else _BROWSER_NAMES.get(kind, "未知浏览器"),
        "path": path,
        "kind": kind,
        "source": source,
        "channel": _suggest_channel(kind, source),
    }


# ---- 面板自己下载的浏览器核心 -----------------------------------------------
# 服务器上常常没有任何系统浏览器。设置 → 系统设置 → 图片渲染 里那个「下载浏览器核心」
# 会把 Chrome for Testing 解压到这个目录，布局固定：
#
#     <面板根>/data/browsers/chrome-<版本>-<平台>/chrome-<平台>/chrome
#
# 放 data/ 下是因为它同时被 `.gitignore` 和 `update.py` 的 RUNTIME_PATTERNS 护着 ——
# 更新面板不会把它删掉。

PANEL_BROWSERS_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "browsers")

# Playwright 的驱动进程会在临时目录里建 `playwright-artifacts-*`（浏览器
# profile、截图中间产物）。默认是系统临时目录，但有些 Windows 机器上那里
# 不可写（`EPERM: operation not permitted, mkdtemp ...`），所以统一放到
# 面板自己的 data/tmp 下 —— 面板能写 data/，这里就一定写得进去。
# 该目录同时由 .gitignore 和 update.py 的 RUNTIME_PATTERNS 保护。
PANEL_TMP_DIR = os.path.join(
    os.path.dirname(PANEL_BROWSERS_DIR), "tmp")

_PW_ENV_LOCK = threading.Lock()


def panel_tmp_dir() -> str:
    """面板自己的临时目录；建不出来返回空串（调用方退回系统临时目录）。"""
    try:
        os.makedirs(PANEL_TMP_DIR, exist_ok=True)
        return PANEL_TMP_DIR
    except OSError:
        return ""


@contextmanager
def _playwright_with_tmp():
    """`sync_playwright()` 的上下文，但驱动进程的临时目录指向 `data/tmp`。

    驱动是 `sync_playwright().start()` 时 spawn 的 Node 进程，spawn 那一刻
    拷贝一份 `os.environ`；之后建 `playwright-artifacts-*` 用的都是这份拷贝。
    所以只需要在 `start()` 前后临时改 `TEMP` / `TMP` / `TMPDIR`，start 完
    立刻恢复 —— 面板其它地方的 `tempfile` 行为不受影响。
    """
    from playwright.sync_api import sync_playwright

    tmp = panel_tmp_dir()
    cm = sync_playwright()
    if not tmp:
        with cm as pw:
            yield pw
        return
    with _PW_ENV_LOCK:
        keys = ("TMPDIR", "TEMP", "TMP")
        old = {k: os.environ.get(k) for k in keys}
        for k in keys:
            os.environ[k] = tmp
        try:
            pw = cm.__enter__()
        finally:
            for k, old_value in old.items():
                if old_value is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = old_value
    try:
        yield pw
    finally:
        cm.__exit__(None, None, None)


def panel_browser_dir() -> str:
    return PANEL_BROWSERS_DIR


def platform_tag() -> str:
    """chrome-for-testing 的平台名（也是它压缩包与目录名里的那个）。"""
    if sys.platform.startswith("win"):
        return "win64" if sys.maxsize > 2 ** 32 else "win32"
    if sys.platform == "darwin":
        return "mac-arm64" if platform.machine().lower() in ("arm64", "aarch64")             else "mac-x64"
    return "linux64"


def exe_in_package(tag: str) -> str:
    """解压出来之后，可执行文件在包内的相对路径。"""
    if tag.startswith("win"):
        return os.path.join(f"chrome-{tag}", "chrome.exe")
    if tag.startswith("mac"):
        return os.path.join(f"chrome-{tag}", "Google Chrome for Testing.app",
                            "Contents", "MacOS", "Google Chrome for Testing")
    return os.path.join(f"chrome-{tag}", "chrome")


def _panel_browser_installs() -> list:
    """已装好的面板内核，按目录名倒序（新版本在前）返回 [(目录名, 可执行文件)]。

    直接从 data/browsers/ 扫，不从可执行文件路径反推目录 —— macOS 的可执行文件
    埋在 `.app/Contents/MacOS/` 里，dirname 两次根本回不到内核目录。
    """
    root = panel_browser_dir()
    if not root or not os.path.isdir(root):
        return []
    rel = exe_in_package(platform_tag())
    found = []
    for name in os.listdir(root):
        if name.startswith(".") or not name.startswith("chrome-"):
            continue
        path = os.path.join(root, name, rel)
        if os.path.isfile(path):
            found.append((name, path))
    found.sort(reverse=True)          # chrome-<版本>-<平台>，按名字倒序 = 新版本在前
    return found


def find_panel_browser() -> Optional[str]:
    """面板自己下载的内核（装了多个就挑版本最新的那个）。找不到返回 None。"""
    installs = _panel_browser_installs()
    return installs[0][1] if installs else None


def panel_browser_version() -> str:
    """已下载内核的版本号，从 data/browsers/ 的目录名读（不执行浏览器）。

    目录名形如 `chrome-<版本>-<平台>`，例如 `chrome-130.0.6723.69-win64`。
    平台标签里可能自带连字符（mac-arm64），所以按已知标签从尾部剥，而不是
    简单 rsplit('-', 1)。没有面板内核或目录名不合格式时返回空串。
    """
    for name, _ in _panel_browser_installs():
        rest = name[len("chrome-"):]
        for tag in ("win32", "win64", "linux64", "mac-x64", "mac-arm64"):
            suffix = "-" + tag
            if rest.endswith(suffix):
                return rest[:-len(suffix)]
    return ""


def _under_panel_dir(path: str) -> bool:
    root = panel_browser_dir()
    if not root or not path:
        return False
    return os.path.abspath(path).startswith(os.path.abspath(root) + os.sep)


def _renderer_config() -> dict:
    """读 renderer 配置（偏好与手动路径）。读不到就当空字典 = 全部默认值。"""
    try:
        from config.loader import get_renderer_config
        cfg = get_renderer_config()
        return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


def browser_candidates(cfg: Optional[dict] = None) -> list:
    """按用户偏好返回**本机实际存在**的浏览器候选。

    每项是 dict：name（给用户看的中文名）、path、kind（chrome/msedge/chromium/
    空串）、source（system / panel）、channel（建议优先尝试的 Playwright channel，
    空串表示直接走 executable_path）。同一份列表也由 status() 暴露给设置页渲染
    浏览器选择下拉，避免两处重复扫描。

    排序由 renderer.browser_preference 决定（非法值已由配置层收拢成 auto）：

      auto   （默认）系统标准路径（含注册表）→ 面板内核 → PATH，同老行为
      system 系统来源（标准路径 + PATH）全部排在面板内核前面
      panel  面板内核排第一，其后是系统来源

    browser_path 非空且确实是个文件时，作为第一个候选，上面那套偏好照常排它
    后面兜底。**启动失败自动回退不用这里管**：`_render_playwright()` 本来就按
    这个列表逐个尝试，某个启动失败会试下一个。
    """
    if cfg is None:
        cfg = _renderer_config()
    pref = str(cfg.get("browser_preference") or "auto").strip().lower()
    if pref not in ("auto", "system", "panel"):
        pref = "auto"
    manual = str(cfg.get("browser_path") or "").strip()

    out = []
    seen = set()

    def add(path: str, source: str) -> None:
        if not path:
            return
        try:
            if not os.path.isfile(path):
                return
            key = os.path.normcase(os.path.abspath(path))
        except OSError:
            return
        if key in seen:
            return
        seen.add(key)
        out.append(_make_candidate(path, source))

    # 手动指定的路径优先级最高；它不存在/打不开时，后面的偏好候选照常兜底
    if manual:
        add(manual, "system")

    panel = find_panel_browser()
    standard = _system_candidate_paths()
    path_names = _which_candidate_paths()

    if pref == "panel":
        if panel:
            add(panel, "panel")
        for path in standard:
            add(path, "system")
        for path in path_names:
            add(path, "system")
    elif pref == "system":
        for path in standard:
            add(path, "system")
        for path in path_names:
            add(path, "system")
        if panel:
            add(panel, "panel")
    else:                                   # auto：保持原来的顺序
        for path in standard:
            add(path, "system")
        if panel:
            add(panel, "panel")
        for path in path_names:
            add(path, "system")
    return out


def find_system_browser() -> Optional[str]:
    """只探测**设备本身**已安装的浏览器（标准路径 / Windows 注册表 / PATH）。

    不包含 data/browsers/ 下面板自己下载的内核。找不到返回 None。
    """
    for path in _system_candidate_paths():
        if os.path.isfile(path):
            return path
    for path in _which_candidate_paths():
        if os.path.isfile(path):
            return path
    return None


def find_browser() -> Optional[str]:
    """找可用的浏览器可执行文件。返回绝对路径，找不到返回 None。

    浏览器由面板自己下载（系统设置 →「下载浏览器核心」），所以顺序是：
    系统已装的候选路径（含注册表）→ 面板下载的内核 → PATH 里的常见名字。
    """
    for path in _system_candidate_paths():
        if os.path.isfile(path):
            return path
    # 系统里没有，就轮到面板自己下载的那个内核（设置页「下载浏览器核心」装的）
    downloaded = find_panel_browser()
    if downloaded:
        return downloaded
    # 最后再试 PATH 里的名字（有些发行版装在非标准位置）
    for path in _which_candidate_paths():
        if os.path.isfile(path):
            return path
    return None


# ======================================================================
# 渲染服务
# ======================================================================

DEFAULT_TIMEOUT_MS = 20000
DEFAULT_CONCURRENCY = 2
DEFAULT_SCALE = 2


class RenderService:
    """渲染服务实例。由 main.py 在启动时建一个，挂在 `core_api.render` 上。

    状态（引擎、浏览器、并发、超时）从 `config/panel.yaml` 的 `renderer` 段读，
    每次渲染现读 —— 系统设置里改完不用重启面板。
    """

    def __init__(self, log=None, config_loader=None):
        self.log = log
        self._loader = config_loader          # config/loader.py 模块，取 renderer 段
        self._sem = threading.Semaphore(DEFAULT_CONCURRENCY)
        self._sem_size = DEFAULT_CONCURRENCY
        self._lock = threading.Lock()
        self._last_error = ""
        self._stats = {"ok": 0, "fail": 0, "last_ms": 0}

    # ------------------------------------------------------------------
    # 配置
    # ------------------------------------------------------------------

    def settings(self) -> dict:
        """当前渲染设置（已经和默认值合并过）。没有 engine 项 —— 后端只有一个。"""
        base = {
            "concurrency": DEFAULT_CONCURRENCY,
            "timeout_ms": DEFAULT_TIMEOUT_MS,
            "device_scale": DEFAULT_SCALE,
            "headless": True,
            "browser_preference": "auto",
            "browser_path": "",
        }
        if self._loader is not None:
            try:
                cfg = self._loader.get_renderer_config()
                if isinstance(cfg, dict):
                    base.update(cfg)
            except Exception as exc:
                self._log("warning", f"读渲染设置失败，用默认值: {exc}")
        return base

    def _sync_semaphore(self, size: int) -> None:
        """并发数变了就换一个新的信号量。

        在 `render()` 和 `status()` 里都调：`status()` 那次是为了让系统设置页
        立刻看到新并发数（改完设置不用等下一次渲染）。size 没变时是空操作。

        正在渲染的那几张持有的是旧信号量的许可，换掉之后它们 release 的是旧对象，
        不会把新信号量的计数搞乱 —— 代价只是那一瞬间实际并发可能短暂超过新上限，
        这是可接受的（总量很小，且用户在改设置时本来就预期会有个切换过程）。
        """
        size = max(1, int(size))
        with self._lock:
            if size != self._sem_size:
                self._sem = threading.Semaphore(size)
                self._sem_size = size

    # ------------------------------------------------------------------
    # 状态
    # ------------------------------------------------------------------

    def status(self) -> dict:
        """给系统设置页看的当前状态。"""
        cfg = self.settings()
        candidates = browser_candidates(cfg)
        browser = candidates[0]["path"] if candidates else ""
        browser_kind = candidates[0]["kind"] if candidates else ""
        system_browser = find_system_browser() or ""
        panel_browser = find_panel_browser() or ""
        if browser and panel_browser and os.path.abspath(browser) == os.path.abspath(panel_browser):
            source = "panel"
        elif browser:
            source = "system"
        else:
            source = ""
        engine = self._pick_engine(browser)
        # 先把信号量跟当前配置对齐再报并发数。只在 render() 里对齐的话，
        # 用户在系统设置里把并发从 2 改成 8 之后，页面上的「并发」还显示 2，
        # 直到下一次渲染才变 —— 看起来像是设置没保存成功。
        self._sync_semaphore(cfg.get("concurrency") or DEFAULT_CONCURRENCY)
        return {
            "engine_effective": engine,
            "browser": browser or "",
            "browser_found": bool(browser),
            "browser_source": source,
            "browser_kind": browser_kind or "",
            # 本机（系统）检测到的浏览器路径 —— 和实际使用的 browser 分开报，
            # 这样即使用了面板内核，页面也能告诉用户「本机其实有浏览器」
            "system_browser": system_browser,
            # 面板自己下载的那个（不管这次实际用的是不是它）—— 页面要能显示
            # 「已经下过一个内核了」，用户才知道「重新探测」为什么没换浏览器
            "panel_browser": panel_browser,
            # 已下载内核的版本号（从解压目录名读），给图片渲染卡显示用
            "panel_browser_version": panel_browser_version(),
            "playwright": _has_module("playwright"),
            "concurrency": self._sem_size,
            "timeout_ms": cfg.get("timeout_ms"),
            "device_scale": cfg.get("device_scale"),
            "headless": bool(cfg.get("headless", True)),
            # 当前偏好与手动路径，给信息行解释「这次为什么选了这个浏览器」
            "browser_preference": str(cfg.get("browser_preference") or "auto"),
            "browser_path": str(cfg.get("browser_path") or ""),
            # 完整候选（含名称/路径/source/kind/channel），给浏览器选择下拉用。
            # 与上面 browser/browser_kind 来自同一次扫描，不会两处探测不一致。
            "browsers": [dict(c) for c in candidates],
            "last_error": self._last_error,
            "stats": dict(self._stats),
        }

    def _pick_engine(self, browser_path: Optional[str] = None) -> str:
        """实际能用哪个引擎。只有一个后端，所以就是「装了没」+「有浏览器没」。

        返回空串表示不可用（`status()` 与 `render()` 都靠它判断）。
        `browser_path` 已经解析过的话直接传入，省一次 find_browser() 的探测。
        """
        if not _has_module("playwright"):
            return ""
        if browser_path is None:
            browser_path = find_browser()
        if not browser_path:
            return ""
        return "playwright"

    # ------------------------------------------------------------------
    # 渲染
    # ------------------------------------------------------------------

    def render(self, html: str = "", *, url: str = "", width: int = 0,
               height: int = 0, scale: int = 0, selector: str = "",
               timeout_ms: int = 0, inject: str = "", wait_ms: int = 0,
               full_page: bool = True, omit_background: bool = False,
               fit_viewport: bool = False) -> bytes:
        """渲染成 PNG 字节。**同步阻塞**。

        两种入口，给哪个都行（`url` 优先）：

          html      直接给一段 HTML，用 `set_content` 加载。适合拼好的卡片。
          url       给一个网址，用 `goto` 加载。**模板包必须走这条** ——
                    EasyBot 那些模板是完整的 Vue 应用，要按原路径加载自己的
                    相对资源（`./assets/...`）、还要能回头请求宿主的
                    `/template/api/...`，给一段 HTML 串是喂不动的。

        width/height 是视口尺寸（0 = 用默认值，按内容截）；scale 是像素倍率
        （0 = 用设置里的）；selector 给了就只截这个元素；inject 是一段
        **在页面脚本之前**执行的 JS（模板靠它拿到宿主上下文）；wait_ms 是
        截图前额外等一会儿（给异步渲染留时间，仅 playwright 支持）；
        omit_background 截图时不画页面默认的白色底 —— 页面本身透明时
        得到带透明通道的 PNG（卡片圆角四角就是透的）；
        fit_viewport 会读页面里的 `window.__wm_viewport`（EasyBot 模板通过
        `__internal_set_viewport` 写进去的卡片实际尺寸），把浏览器视口改成
        这个尺寸再截图 —— 这样输出就是卡片本身，不带页面四周的留白。

        渲染不出来抛 RenderError —— 调用方自己决定降级成文字还是报错。
        """
        if not html and not url:
            raise RenderFailed("既没给 html 也没给 url")
        # 设置和浏览器路径都只读/解析一次，往下传：以前一次渲染要跑两遍
        # settings() 和两遍 find_browser()（后者是实打实的文件系统探测）。
        # 改动设置不用重启的语义没变 —— 每次渲染仍然现读，只是同一次渲染内复用。
        cfg = self.settings()
        candidates = browser_candidates(cfg)
        browser_path = candidates[0]["path"] if candidates else ""
        engine = self._pick_engine(browser_path)
        if not engine:
            # 这条也在 `_set_error` 之外（下面那个 try 还没进），所以得单独记一笔：
            # 否则系统设置页上的「最近错误」永远是空的，用户只看到「不可用」却
            # 不知道为什么 —— 而这里恰恰是最需要给出原因的一条。
            # 分开说清是「缺包」还是「缺浏览器」：这两种要装的东西完全不一样，
            # 含糊成一句「都没装或者没找到浏览器」等于让人自己猜。
            if not _has_module("playwright"):
                message = ("没有可用的渲染引擎：缺少 playwright 包。"
                           "去「系统设置 → 图片渲染」点「下载浏览器核心」"
                           "（面板会连包带浏览器一起装好），"
                           "或者在面板用的那个 Python 里执行 pip install playwright。"
                           "playwright 是 requirements.txt 依赖，正常自举应已装好，"
                           "缺失时需要手动安装。")
            else:
                message = ("未检测到本机浏览器（Chrome / Edge）。"
                           "去「系统设置 → 图片渲染」点「下载浏览器核心」下载内核，"
                           "或直接使用本机已安装的 Chrome / Edge（装好后重新打开面板即可识别）。")
            self._set_error(f"RenderUnavailable: {message}")
            with self._lock:
                self._stats["fail"] += 1
            raise RenderUnavailable(message)

        scale = int(scale or cfg.get("device_scale") or DEFAULT_SCALE)
        timeout = int(timeout_ms or cfg.get("timeout_ms") or DEFAULT_TIMEOUT_MS)
        self._sync_semaphore(cfg.get("concurrency") or DEFAULT_CONCURRENCY)

        started = time.time()
        # 在调用方线程里排队，别把阻塞的活塞进线程池（调用方多半已经在池里）
        with self._sem:
            try:
                png = self._render_playwright(html, url, width, height, scale,
                                              selector, timeout, cfg,
                                              inject, wait_ms, full_page,
                                              omit_background, browser_path,
                                              fit_viewport, candidates=candidates)
            except Exception as exc:
                self._set_error(f"{type(exc).__name__}: {exc}")
                with self._lock:
                    self._stats["fail"] += 1
                raise
        ms = int((time.time() - started) * 1000)
        with self._lock:
            self._stats["ok"] += 1
            self._stats["last_ms"] = ms
        self._set_error("")
        return png

    def _render_playwright(self, html, url, width, height, scale, selector,
                           timeout, cfg, inject, wait_ms, full_page,
                           omit_background, browser_path, fit_viewport=False,
                           candidates=None):
        if not candidates:
            if not browser_path:
                raise RenderUnavailable("找不到浏览器（Chrome / Edge / Chromium）")
            # 直接调用（绕过 render）时只有路径，按面板内核/系统浏览器构造一个候选
            source = "panel" if _under_panel_dir(browser_path) else "system"
            candidates = [_make_candidate(browser_path, source)]

        viewport = {"width": int(width) if width else 900,
                    "height": int(height) if height else 600}
        headless = bool(cfg.get("headless", True))
        with _playwright_with_tmp() as pw:
            browser = None
            failures = []
            for cand in candidates:
                path = str(cand.get("path") or "")
                if not path:
                    continue
                kind = cand.get("kind") or _browser_kind(path)
                source = cand.get("source") or (
                    "panel" if _under_panel_dir(path) else "system")
                channel = cand.get("channel") or ""
                if not channel and source == "system":
                    channel = _suggest_channel(kind, source)

                notes = []
                # 系统 Chrome / Edge 优先用对应的 channel（playwright 会自己加
                # 对参数）；channel 失败再退回 executable_path 试同一个候选。
                # 面板下载的内核和未知浏览器直接走 executable_path。
                if channel and source == "system":
                    try:
                        browser = pw.chromium.launch(
                            headless=headless, channel=channel)
                    except Exception as exc:
                        notes.append(f"channel={channel} 启动失败：{_short_error(exc)}")
                        browser = None
                    if browser is not None:
                        break
                try:
                    browser = pw.chromium.launch(
                        headless=headless, executable_path=path)
                except Exception as exc:
                    notes.append(f"executable_path 启动失败：{_short_error(exc)}")
                    browser = None
                if browser is not None:
                    break
                failures.append(f"{path}（{kind or '未知'}）: " + "；".join(notes))

            if browser is None:
                summary = "；".join(failures) if failures else "没有可用的浏览器候选"
                raise RenderUnavailable(f"所有浏览器候选都启动失败：{summary}")
            try:
                page = browser.new_page(viewport=viewport,
                                        device_scale_factor=max(1, int(scale)))
                page.set_default_timeout(timeout)
                if inject:
                    # init script 在**页面自己的脚本之前**跑，模板里那句
                    # 「没注入就用预览假数据」的分支才不会走假数据那条路
                    page.add_init_script(inject)
                if url:
                    page.goto(url, wait_until="networkidle")
                else:
                    page.set_content(html, wait_until="networkidle")
                if wait_ms:
                    page.wait_for_timeout(int(wait_ms))
                fitted = False
                if fit_viewport:
                    # EasyBot 的模板会在卡片渲染完后调
                    # `__internal_set_viewport({width, height})`。等它写进
                    # `window.__wm_viewport`，再把 Playwright 的视口改成同样大小。
                    # 等待上限压到 5 秒：模板不报尺寸（普通模板）时不能在这里
                    # 白等到整个渲染超时。
                    try:
                        page.wait_for_function(
                            "() => window.__wm_viewport && "
                            "Number(window.__wm_viewport.width) >= 100 && "
                            "Number(window.__wm_viewport.height) >= 100",
                            timeout=min(5000, max(1000, int(timeout))))
                        vp = page.evaluate("window.__wm_viewport") or {}
                        vw, vh = int(vp.get("width") or 0), int(vp.get("height") or 0)
                        if vw > 0 and vh > 0:
                            page.set_viewport_size({
                                "width": max(100, min(vw, 4096)),
                                "height": max(100, min(vh, 4096)),
                            })
                            fitted = True
                            # 视口变了，模板里基于 100vw/vh 的布局可能再算一次
                            page.wait_for_timeout(120)
                    except Exception:
                        # 模板没实现 viewport 协议：保持原视口，退化为整页截图。
                        pass
                if selector:
                    el = page.query_selector(selector)
                    if el is None:
                        raise RenderFailed(f"页面上找不到选择器 {selector!r}")
                    return el.screenshot(type="png",
                                         omit_background=bool(omit_background))
                # 真按卡片尺寸改过视口时才禁用 full_page —— 否则页面里任何一点
                # 溢出都会把图重新撑大；没改成功就照旧整页截，别把内容裁掉。
                return page.screenshot(
                    type="png",
                    full_page=bool(full_page and not fitted),
                    omit_background=bool(omit_background))
            finally:
                try:
                    browser.close()
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # 自检
    # ------------------------------------------------------------------

    def probe(self, sample_html: str = "") -> dict:
        """真渲染一张小图，验证整条链路。给系统设置的「自检」按钮用。

        返回 `{ok, message, ms, bytes, engine}` —— **不抛异常**，失败也返回 ok=False，
        因为这是个「检查」动作，用户要的是结论而不是堆栈。
        """
        html = sample_html or _PROBE_HTML
        try:
            started = time.time()
            png = self.render(html, width=280, height=120)
            ms = int((time.time() - started) * 1000)
        except Exception as exc:
            return {"ok": False, "message": f"{type(exc).__name__}: {exc}",
                    "ms": 0, "bytes": 0, "engine": self._pick_engine()}
        if not png or len(png) < 100:
            return {"ok": False, "message": "渲染出来的图是空的（可能是浏览器启动失败）",
                    "ms": ms, "bytes": len(png or b""),
                    "engine": self._pick_engine()}
        return {"ok": True,
                "message": f"渲染成功，得到一张 {len(png)} 字节的 PNG",
                "ms": ms, "bytes": len(png),
                "engine": self._pick_engine()}

    # ------------------------------------------------------------------

    def _set_error(self, message: str) -> None:
        with self._lock:
            self._last_error = message

    def _log(self, level: str, message: str) -> None:
        if not self.log:
            return
        try:
            getattr(self.log, level, self.log.info)(message)
        except Exception:
            pass


# ======================================================================
# 异常与工具
# ======================================================================

class RenderError(RuntimeError):
    """渲染相关的错误基类。插件捕获它来决定「降级成文字」还是「报错」。"""


class RenderUnavailable(RenderError):
    """没有可用的引擎 / 浏览器 —— 环境问题，不是这一张图的问题。"""


class RenderFailed(RenderError):
    """环境没问题，但这一张图没渲染出来。"""


def _has_module(name: str) -> bool:
    import importlib.util
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _short_error(exc: Exception, limit: int = 240) -> str:
    """把浏览器启动异常压成一行摘要，避免错误提示被完整堆栈淹没。"""
    text = " ".join(str(exc).split())
    if len(text) > limit:
        text = text[:limit] + "…"
    return f"{type(exc).__name__}: {text}"


_PROBE_HTML = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><style>
  body { margin:0; font-family: system-ui, "Microsoft YaHei", sans-serif;
         display:flex; align-items:center; justify-content:center;
         height:120px; background:#1f2430; color:#e8ecf3; }
  .box { text-align:center; }
  .t { font-size:18px; font-weight:600; }
  .s { font-size:12px; opacity:.6; margin-top:6px; }
</style></head>
<body><div class="box">
  <div class="t">Windmoon 渲染器自检</div>
  <div class="s">这张图是面板渲染服务画的</div>
</div></body></html>"""
