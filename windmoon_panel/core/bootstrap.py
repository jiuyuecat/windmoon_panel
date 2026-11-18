#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
面板的运行时自举（只依赖标准库，必须在导入 flask 等第三方包之前调用）。

由 main.py 在最顶上以 `from core.bootstrap import ensure_runtime` 引入 ——
这个包的 __init__ 也必须是「不碰第三方包」的，否则新机器上第一次启动会
还没开始自举就先 ImportError（见 core/__init__.py）。

目标：直接 `python main.py` 就行 ——
  1. 不在项目自己的 .venv 里？创建（没有的话）并用它重新启动 main.py；
  2. 在 .venv 里但 requirements.txt 里有包没装？先给几个国内 PyPI 源测速，
     从最快的开始装，装失败自动换下一个源；
  3. 都齐了就直接返回，main.py 继续正常启动，不再碰 pip。

依赖全部装在 <项目>/.venv/Lib/site-packages（Linux 是 .venv/lib/...），
不会写系统 Python 的 site-packages，也不会往项目根目录散文件。
"""

import importlib
import importlib.metadata as metadata
from collections import deque
from datetime import datetime
import os
import shlex
import re
import subprocess
import sys
from pathlib import Path

# 默认源（测速都失败时的兜底）；想强制指定就设置环境变量 WINDMOON_PIP_INDEX
DEFAULT_INDEX = "https://mirrors.aliyun.com/pypi/simple/"

_REQ_NAME = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)")


def parse_requirements_lines(text: str) -> list[str]:
    """requirements 文本的公共解析：去注释、去空行、跳过 `-r`/`--index-url`
    这类选项行，返回剩下的 requirement 行（保留版本约束，如 `requests>=2.31`）。

    自举装包（本模块）和插件依赖管理（core/plugin_deps）都要同一套预处理，
    抽到这里共用 —— 本模块只依赖标准库，谁 import 它都不会把第三方包带进
    新机器的自举流程。
    """
    lines = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if line and not line.startswith("-"):
            lines.append(line)
    return lines


def requirement_name(line: str) -> str:
    """取一行 requirement 的包名（丢弃版本约束 / 环境标记）。取不到返回空串。"""
    m = _REQ_NAME.match(line)
    return m.group(1) if m else ""


def _requirement_names(requirements: Path) -> list[str]:
    """从 requirements.txt 里取出包名。"""
    names = []
    for line in parse_requirements_lines(requirements.read_text(encoding="utf-8")):
        name = requirement_name(line)
        if name:
            names.append(name)
    return names


def _venv_dir(root: Path) -> Path:
    return root / ".venv"


def _venv_python(venv_dir: Path) -> Path:
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def _running_in(venv_dir: Path) -> bool:
    try:
        return Path(sys.prefix).resolve() == venv_dir.resolve()
    except OSError:
        return False


def _missing_packages(requirements: Path) -> list[str]:
    missing = []
    for name in _requirement_names(requirements):
        try:
            metadata.version(name)
        except metadata.PackageNotFoundError:
            missing.append(name)
    return missing


def _create_venv(venv_dir: Path) -> None:
    print(f"[自举] 没找到虚拟环境，正在创建 {venv_dir} …", flush=True)
    try:
        subprocess.check_call([sys.executable, "-m", "venv", str(venv_dir)])
    except (subprocess.CalledProcessError, OSError):
        hint = ("请确认 python 可用，并且 python -m venv 能正常运行。"
                if os.name == "nt" else
                "Debian/Ubuntu 需要先执行：apt install python3-venv")
        raise SystemExit(f"[自举] 创建虚拟环境失败。{hint}")


def _relaunch(venv_python: Path, script: Path, root: Path) -> None:
    print(f"[自举] 使用虚拟环境：{_venv_dir(root)}", flush=True)
    try:
        code = subprocess.call([str(venv_python), str(script), *sys.argv[1:]],
                               cwd=str(root))
    except KeyboardInterrupt:
        code = 130
    raise SystemExit(code)


def _pip_failure(output: list[str]) -> tuple[str, bool]:
    """返回简短原因与是否值得换源；只对明确的本地错误停止重试。"""
    text = "\n".join(output).lower()
    local_errors = (
        (("unicodedecodeerror", "unicodeencodeerror"),
         "依赖文件或安装输出存在编码错误，请确认文件使用 UTF-8 编码"),
        (("invalid requirement", "could not open requirements file"),
         "依赖文件格式错误或无法读取，请检查 requirements.txt"),
        (("permission denied", "access is denied", "winerror 5"),
         "没有文件写入权限，请检查 .venv 和临时目录的权限或文件占用"),
        (("no space left on device", "not enough space on the disk", "winerror 112"),
         "磁盘空间不足，请清理虚拟环境所在盘及临时目录所在盘"),
        (("no module named pip",),
         "虚拟环境缺少 pip，请使用 .venv 的 Python 执行 -m ensurepip --upgrade"),
        (("resolutionimpossible", "conflicting dependencies"),
         "依赖版本存在冲突，请检查 requirements.txt 中的版本约束"),
        (("microsoft visual c++", "failed building wheel", "could not build wheels"),
         "依赖编译失败，请检查 Python 版本、平台及编译工具，详见安装日志"),
    )
    for markers, reason in local_errors:
        if any(marker in text for marker in markers):
            return reason, False
    if "traceback (most recent call last)" in text:
        errors = [line.strip() for line in output
                  if re.match(r"^[\w.]+(?:Error|Exception):", line)]
        reason = errors[-1] if errors else "pip 执行异常，详细原因见安装日志"
        return reason[:400], True
    errors = [line.strip() for line in output if line.lstrip().startswith("ERROR:")]
    reason = errors[-1] if errors else next((line.strip() for line in reversed(output)
                                          if line.strip()), "pip 未输出具体原因")
    return reason[:400], True


def _write_pip_log(log, text: str) -> None:
    if log is None or log.closed:
        return
    try:
        log.write(text)
        log.flush()
    except OSError as e:
        try:
            log.close()
        except OSError:
            pass
        print(f"[自举] 安装日志写入失败：{e}；将继续安装，可用手动命令查看完整输出。",
              flush=True)


def _run_pip_install(cmd: list[str], root: Path, log) -> tuple[int, list[str]]:
    """正常进度照常显示，错误和 traceback 只写完整日志。"""
    output = deque(maxlen=200)
    _write_pip_log(log, f"\n[{datetime.now().isoformat(timespec='seconds')}] {shlex.join(cmd)}\n")
    with subprocess.Popen(
        cmd, cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", bufsize=1,
    ) as proc:
        failed = False
        try:
            for raw in proc.stdout:
                _write_pip_log(log, raw)
                line = raw.rstrip()
                output.append(line)
                if line.lstrip().startswith(("ERROR:", "Traceback (most recent call last)")):
                    failed = True
                if not failed and line:
                    print(line, flush=True)
            return proc.wait(), list(output)
        except KeyboardInterrupt:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            raise SystemExit("[自举] 安装已取消，下次启动会继续检查缺少的依赖。")


def _install_missing(venv_python: Path, requirements: Path, root: Path,
                     missing: list[str]) -> None:
    print(f"[自举] .venv 里缺少 {len(missing)} 个包：{', '.join(missing)}", flush=True)

    # 先测速挑最快的；测完缓存 12 小时，只有真的缺包时才联网。
    try:
        from . import pip_mirrors
        ranked = pip_mirrors.rank_indexes(
            root, log=lambda s: print(f"[自举] {s}", flush=True))
    except Exception as e:
        print(f"[自举] 测速失败（{e}），直接用默认源", flush=True)
        ranked = [{"name": "默认源", "url": DEFAULT_INDEX}]

    log_path = root / "logs" / "bootstrap-pip.log"
    log = None
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log = log_path.open("a", encoding="utf-8")
    except OSError as e:
        print(f"[自举] 无法写入安装日志：{e}", flush=True)

    try:
        for attempt, item in enumerate(ranked):
            index = item["url"]
            print(f"[自举] 正在从 {index} 安装…", flush=True)
            cmd = [str(venv_python), "-X", "utf8", "-m", "pip", "install",
                   "-r", str(requirements), "-i", index,
                   "--disable-pip-version-check", "--no-cache-dir",
                   "--progress-bar", "off"]
            try:
                code, output = _run_pip_install(cmd, root, log)
            except OSError as e:
                code, output = 1, [str(e)]
                reason, retry = f"无法执行安装或写入日志：{e}", False
            else:
                if code == 0:
                    importlib.invalidate_caches()
                    print("[自举] 依赖安装完成。", flush=True)
                    return
                reason, retry = _pip_failure(output)

            print(f"[自举] 安装失败：{reason}", flush=True)
            if retry and attempt + 1 < len(ranked):
                print(f"[自举] 尝试下一个源（{attempt + 2}/{len(ranked)}）…", flush=True)
                continue

            manual = subprocess.list2cmdline(cmd) if os.name == "nt" else shlex.join(cmd)
            details = (f"\n  完整日志：{log_path}" if log is not None and not log.closed else
                       "\n  诊断输出：" + " | ".join(output[-8:]))
            message = ("[自举] 已尝试所有源，依赖仍未安装成功；请根据上述原因处理。"
                       if retry else "[自举] 检测到非镜像源错误，已停止重复安装。")
            raise SystemExit(f"{message}{details}\n  手动安装命令：{manual}")
    finally:
        if log:
            try:
                log.close()
            except OSError:
                pass


def ensure_runtime(script_path: str) -> None:
    """确保当前进程跑在项目 .venv 里且依赖齐全。

    不在 .venv 里会重新启动自己，正常情况下不会返回；
    已经在 .venv 里则补完缺包后返回，由调用方继续执行。
    """
    script = Path(script_path).resolve()
    root = script.parent
    try:
        os.chdir(root)          # 面板用相对路径找 core/static、logs
    except OSError as e:
        raise SystemExit(f"[自举] 进不去项目目录 {root}：{e}")

    venv_dir = _venv_dir(root)
    venv_python = _venv_python(venv_dir)

    if not _running_in(venv_dir):
        if not venv_python.is_file():
            _create_venv(venv_dir)
        _relaunch(venv_python, script, root)
        return

    requirements = root / "requirements.txt"
    if not requirements.is_file():
        return
    try:
        missing = _missing_packages(requirements)
    except UnicodeError:
        raise SystemExit(f"[自举] 依赖文件编码错误，请将 {requirements} 保存为 UTF-8 后重试。")
    except OSError as e:
        raise SystemExit(f"[自举] 无法读取依赖文件 {requirements}：{e}")
    if missing:
        _install_missing(venv_python, requirements, root, missing)
