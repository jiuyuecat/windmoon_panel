#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
并行下载 pip wheel（只用标准库 + 已经存在的 pip），供 core/bootstrap.py 自举使用。

设计要点（依赖一致性优先）：
  * 每个顶层 requirement 交给一个独立的 `pip download` 进程，下载到**各自的**
    临时子目录（pip 默认会把它的传递依赖一起下载进来）。进程之间不共享目录，
    避免多个 pip 并发写同一个目录产生冲突；
  * 所有下载进程用 ThreadPoolExecutor 并发跑，充分利用网络；并发度 =
    min(max_workers, 顶层 requirement 数量)；
  * 本模块**不负责安装**。调用方拿到全部 wheel 目录后，用一条
    `pip install --no-index --find-links=<dir1> --find-links=<dir2> ... -r requirements.txt`
    串行安装，让 pip 自己的 resolver 在全部 wheel 中挑出一组版本自洽的依赖。
    这样既并行利用了网络，又不会因「各自下载」漏掉传递依赖或挑出冲突版本。

进度显示：解析 pip 的 `Downloading ... (大小)` / `Saved` 行累计已下载字节，
把所有并发 pip 汇总成**一条**进度条。注意 pip 在 stdout 为管道时即使
`--progress-bar on` 也不打印 `X/Y MB 速度/s` 行，所以速度由本模块按
「字节增量 / 时间增量」自行估算（指数平滑），终端只显示这一条进度条，
不转发 Collecting/Downloading/Saved 原始日志（原始输出仍写入 bootstrap-pip.log）。

失败契约：任何环节（pip 报错、退出码非 0、目录里没有 wheel、OSError、
KeyboardInterrupt 取消）都以异常形式抛给调用方，由调用方回退到原始的串行
`pip install -r requirements.txt -i <index>` 流程。本模块绝不吞掉失败。
"""

from __future__ import annotations

import re
import shlex
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, List, Optional

# 顶层依赖就 8 个左右；再多的包也没必要开更多并发（每个 pip 进程本身有开销）。
DEFAULT_MAX_WORKERS = 8

_SIZE_UNITS = {"b": 1, "kb": 1000, "mb": 1000 ** 2, "gb": 1000 ** 3,
               "kib": 1024, "mib": 1024 ** 2, "gib": 1024 ** 3}
# 大小声明：Downloading <url> (1.7 MB)
_SIZE_DECL_RE = re.compile(r"\(([\d.]+)\s*(B|kB|MB|GB|KiB|MiB|GiB)\)", re.I)
# 进度行：------- 1.7/1.7 MB 127.6 kB/s eta 0:00:00
_PROGRESS_RE = re.compile(
    r"([\d.]+)/([\d.]+)\s*(B|kB|MB|GB|KiB|MiB|GiB)\s+"
    r"([\d.]+)\s*(B|kB|MB|GB|KiB|MiB|GiB)/s", re.I)
# URL basic-auth 兜底脱敏（本场景镜像是无鉴权的公网源，防万一）。
_URL_AUTH_RE = re.compile(r"(?<=://)[^/@\s]+:[^/@\s]+@")


def _to_bytes(num: str, unit: str) -> float:
    try:
        return float(num) * _SIZE_UNITS.get(unit.lower(), 1)
    except (TypeError, ValueError):
        return 0.0


def _fmt_bytes(n: float) -> str:
    for unit in ("B", "kB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return f"{n:.1f} {unit}"
        n /= 1000.0
    return f"{n:.1f} GB"


def _pip_download_cmd(venv_python, index: str, req_line: str, dest: Path) -> List[str]:
    """单个 requirement 的下载命令。

    --only-binary=:all: 保证拿到的都是 wheel：安装阶段是 --no-index，不能现场
    编译 sdist（离线环境拿不到 build 依赖）；万一某包在当前平台只有 sdist，
    下载会失败并触发调用方的串行回退——串行流程可以联网编译，不会因此起不来。

    --isolated 忽略 pip.conf 里可能存在的 extra-index-url。镜像测速已经选出了
    最快的源，这里必须真正只用那一个源，否则会被配置里慢/不可达的杂源拖死。

    --progress-bar on 让 pip 打印每个文件的 X/Y 大小与速度，供本模块解析汇总。
    pip 在 stdout 是管道时默认关闭进度条，必须显式 on。
    """
    return [
        str(venv_python), "-X", "utf8", "-m", "pip", "download", req_line,
        "-d", str(dest), "-i", index,
        "--only-binary=:all:",
        "--isolated",
        "--disable-pip-version-check", "--no-cache-dir", "--progress-bar", "on",
    ]


def build_install_cmd(venv_python, requirements: Path,
                      wheel_dirs: Iterable[Path]) -> List[str]:
    """用所有 wheel 目录拼出一条串行安装命令（--no-index 保证只用本地 wheel）。"""
    cmd = [str(venv_python), "-X", "utf8", "-m", "pip", "install", "--no-index"]
    for d in wheel_dirs:
        cmd += ["--find-links", str(d)]
    cmd += [
        "-r", str(requirements),
        "--disable-pip-version-check", "--no-cache-dir", "--progress-bar", "off",
    ]
    return cmd


def _terminate_all(procs: List[subprocess.Popen], lock: threading.Lock) -> None:
    with lock:
        for proc in procs:
            try:
                proc.terminate()
            except OSError:
                pass


def _stream_is_tty(stream) -> bool:
    try:
        return bool(stream is not None and stream.isatty())
    except (AttributeError, OSError, ValueError):
        return False


class _DownloadProgress:
    """把所有并发 pip 的下载进度汇总成**一条**进度条 + 总速度。

    每个 worker 把自己的状态（已完成字节、当前文件已下/总字节、速度）写进
    states[i]；渲染线程定期把所有 worker 汇总，得到：

        总进度 = Σ(已完成 + 当前已下) / Σ(已完成 + 当前总大小)
        总速度 = 已完成字节按时间增量估算（pip 管道模式不输出速度行）

    终端表现：
      * TTY：始终只有一行，\r + ANSI 清行原地刷新（0.2s 一次）
        `[自举] 下载 [=========---------] 50% | 12.3 MB/s | 4/8 完成 (5.2 MB/45 MB) | 已用 20s`
      * 非 TTY（管道/日志）：每秒打一行，不写控制字符。

    原始 pip 输出不打到控制台，只进日志文件。
    """

    TICK = 0.2
    IDLE_PRINT = 1.0
    BAR_WIDTH = 24
    # TTY 下用 \r + ANSI 清整行原地刷新，只有一行在跳；非 TTY（管道/日志）
    # 才逐行打印。现在只有进度条一条输出、没有别的日志跟它抢行，\r 不会叠字。
    ANSI_CLEAR = "\x1b[2K"

    def __init__(self, total: int, stream=None):
        self._stream = stream if stream is not None else sys.stdout
        self._total = total
        self._tty = _stream_is_tty(self._stream)
        self._last_len = 0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._started = 0.0
        # states[i] = {"finished": float, "done": float, "total": float}
        self._states: dict = {}
        self._completed = 0
        self._last_print = 0.0
        # 速度自算：pip 在管道模式下不输出速度行，改为按「已完成字节 / 时间」估算。
        self._last_done = 0.0
        self._last_t = 0.0
        self._speed = 0.0

    def start(self) -> None:
        if self._thread is not None:
            return
        self._started = time.monotonic()
        self._last_print = 0.0
        self._last_done = 0.0
        self._last_t = self._started
        self._speed = 0.0
        self._thread = threading.Thread(
            target=self._run, name="windmoon-download-progress", daemon=True)
        self._thread.start()

    def update(self, i: int, finished: float, done: float, total: float) -> None:
        """worker 汇报自己的字节进度（调用方持自己的数据，这里只存快照）。"""
        with self._lock:
            self._states[i] = {"finished": finished, "done": done, "total": total}

    def complete(self) -> None:
        """一个 requirement 完成：递增完成计数并即时刷新一次。"""
        with self._lock:
            self._completed += 1
            if not self._stop.is_set():
                self._refresh()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        # 收尾：清掉进度行，留一个换行，让后面的「下载完成」从新行开始。
        with self._lock:
            if self._tty and self._last_len:
                try:
                    self._stream.write("\r" + self.ANSI_CLEAR)
                    self._stream.flush()
                except (OSError, ValueError):
                    pass
                self._last_len = 0

    def _aggregate(self):
        """返回 (下载字节, 总字节)。"""
        done = total = 0.0
        for st in self._states.values():
            done += st["finished"] + st["done"]
            total += st["finished"] + st["total"]
        return done, total

    def _render(self) -> str:
        done, total = self._aggregate()
        now = time.monotonic()
        # 速度按字节增量 / 时间增量估算（pip 管道模式不输出速度行）。
        # 用指数平滑降低抖动；只有字节确实增长时才更新，避免静止时误报。
        dt = now - self._last_t
        if dt >= 0.3:
            delta = done - self._last_done
            if delta > 0:
                inst = delta / dt
                self._speed = inst if self._speed <= 0 else (self._speed * 0.6 + inst * 0.4)
            self._last_done = done
            self._last_t = now
        # 进度按「完成包数 / 总包数」算，符合直觉（4/8 完成 ≈ 50%），
        # 而不是按字节——一个大包（如 playwright 42MB）会把字节进度压到 1%。
        pct = (self._completed / self._total) if self._total > 0 else 0.0
        pct = max(0.0, min(1.0, pct))
        filled = int(pct * self.BAR_WIDTH)
        bar = "=" * filled + "-" * (self.BAR_WIDTH - filled)
        elapsed = now - self._started
        speed_txt = _fmt_bytes(self._speed) + "/s" if self._speed > 0 else "--"
        # 附加字节进度，让大包的下载也能看出在动。
        detail = f" ({_fmt_bytes(done)}/{_fmt_bytes(total)})" if total > 0 else ""
        return (f"[自举] 下载 [{bar}] {pct * 100:5.1f}% | {speed_txt} "
                f"| {self._completed}/{self._total} 完成{detail} | 已用 {elapsed:.0f}s")

    def _refresh(self) -> None:
        """刷新进度显示（调用方必须持 _lock）。

        TTY：\r + ANSI 清整行 + 新文本，始终只有一行在原地跳；
        非 TTY（管道/日志）：每秒打印一行，不写控制字符。
        """
        text = self._render()
        try:
            if self._tty:
                self._stream.write("\r" + self.ANSI_CLEAR + text)
                self._last_len = len(text)
            elif time.monotonic() - self._last_print >= self.IDLE_PRINT:
                self._stream.write(text + "\n")
            self._stream.flush()
        except (OSError, ValueError):
            pass
        self._last_print = time.monotonic()

    def _run(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                if self._stop.is_set():
                    break
                self._refresh()
            self._stop.wait(self.TICK)


def parallel_download(
    venv_python,
    index: str,
    req_lines: Iterable[str],
    dest_root,
    log_write: Optional[Callable[[str], None]] = None,
    say: Optional[Callable[[str], None]] = None,
    max_workers: int = DEFAULT_MAX_WORKERS,
    progress_stream=None,
) -> List[Path]:
    """并行下载所有 requirement（含传递依赖），返回存放 wheel 的目录列表。

    参数：
      venv_python : .venv 里的 Python 可执行文件（Path 或 str）
      index       : 测速选出的镜像 URL
      req_lines   : 顶层 requirement 行（保留版本约束，如 "Flask>=3.0"）
      dest_root   : 临时根目录；每个 requirement 用 reqN/ 子目录
      log_write   : 可选，写 bootstrap-pip.log 的回调（在主线程调用，不会交错）
      say         : 可选，控制台进度回调（每个包完成后的「下载完成」提示）
      max_workers : 并发上限，实际并发 = min(max_workers, req_lines 数量)
      progress_stream : 可选，进度条输出流（默认 sys.stdout）；仅用于测试注入

    返回：
      每个子目录的 Path 列表（顺序为完成顺序，对安装无影响）。

    异常：
      任一 requirement 下载失败 / 没有 wheel / 执行出错，抛 RuntimeError；
      用户按 Ctrl+C 则终止所有下载进程并抛 SystemExit（与串行安装一致）。
    """
    lines = list(dict.fromkeys(line.strip() for line in req_lines if line and line.strip()))
    if not lines:
        return []

    say = say or (lambda s: None)
    log_write = log_write or (lambda s: None)
    dest_root = Path(dest_root)
    workers = max(1, min(int(max_workers), len(lines)))

    progress = _DownloadProgress(len(lines), stream=progress_stream)

    # 记录正在运行的 pip 进程，取消 / 异常时统一终止，避免留下后台进程。
    procs: List[subprocess.Popen] = []
    procs_lock = threading.Lock()

    def work(i: int, req_line: str):
        dest = dest_root / f"req{i}"
        cmd = _pip_download_cmd(venv_python, index, req_line, dest)
        header = f"\n[{datetime.now().isoformat(timespec='seconds')}] {shlex.join(cmd)}\n"
        out: List[str] = []
        # 本 worker 的字节进度：已完成文件字节 + 当前文件已下/总字节。
        finished = done = total = 0.0
        rc = 1
        try:
            dest.mkdir(parents=True, exist_ok=True)
            proc = subprocess.Popen(
                cmd, cwd=str(dest_root), stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                errors="replace", bufsize=1,
            )
            with procs_lock:
                procs.append(proc)
            try:
                for raw in proc.stdout:
                    line = raw.rstrip()
                    out.append(line)  # 完整输出全部进日志
                    mdecl = _SIZE_DECL_RE.search(line)
                    if "Downloading" in line and mdecl:
                        # 声明新文件：上一个文件视为完成，累加其大小。
                        if total > 0:
                            finished += total
                        total = _to_bytes(mdecl.group(1), mdecl.group(2))
                        done = 0.0
                    mprog = _PROGRESS_RE.search(line)
                    if mprog:
                        done = _to_bytes(mprog.group(1), mprog.group(3))
                        total = _to_bytes(mprog.group(2), mprog.group(3))
                    if line.startswith("Saved") and total > 0:
                        done = total
                    progress.update(i, finished, done, total)
                rc = proc.wait()
            finally:
                with procs_lock:
                    if proc in procs:
                        procs.remove(proc)
        except OSError as e:
            out.append(f"无法执行 pip download：{e}")
            rc = 1
        finally:
            if total > 0:
                finished += total
            progress.update(i, finished, 0.0, 0.0)
        return req_line, dest, header, out, rc

    results = []
    try:
        progress.start()
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futures = [ex.submit(work, i, line) for i, line in enumerate(lines)]
            for fut in as_completed(futures):
                results.append(fut.result())
                progress.complete()
    except KeyboardInterrupt:
        _terminate_all(procs, procs_lock)
        raise SystemExit("[自举] 下载已取消，下次启动会继续检查缺少的依赖。")
    except Exception:
        _terminate_all(procs, procs_lock)
        raise
    finally:
        progress.stop()

    # 回到主线程后再写日志，避免多线程写同一个文件对象造成行交错。
    wheel_dirs: List[Path] = []
    for req_line, dest, header, out, rc in results:
        log_write(header)
        if out:
            log_write("\n".join(out) + "\n")
        if rc != 0:
            tail = _URL_AUTH_RE.sub("***:***@", " | ".join(out[-6:]) or "无输出")
            raise RuntimeError(f"下载 {req_line!r} 失败（pip 退出码 {rc}）：{tail}")
        if not any(dest.glob("*.whl")):
            raise RuntimeError(f"下载 {req_line!r} 完成但 {dest} 中没有 wheel")
        wheel_dirs.append(dest)
        say(f"[自举]   下载完成：{req_line}")

    return wheel_dirs
