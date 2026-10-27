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
import os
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


def _install_missing(venv_python: Path, requirements: Path, root: Path,
                     missing: list[str]) -> None:
    print(f"[自举] .venv 里缺少 {len(missing)} 个包：{', '.join(missing)}", flush=True)

    # 国内几个源速度差十几倍（同一台机器上阿里云 0.5 MB/s、华为云 4 MB/s 很常见），
    # 所以先测速挑最快的；测完把结果缓存 12 小时，下次启动不再等。
    try:
        from . import pip_mirrors
        ranked = pip_mirrors.rank_indexes(
            root, log=lambda s: print(f"[自举] {s}", flush=True))
    except Exception as e:
        print(f"[自举] 测速失败（{e}），直接用默认源", flush=True)
        ranked = [{"name": "默认源", "url": DEFAULT_INDEX}]

    last_error = ""
    for item in ranked:
        index = item["url"]
        print(f"[自举] 正在从 {index} 安装（只有缺包时才会执行这一步）…", flush=True)
        cmd = [str(venv_python), "-m", "pip", "install",
               "-r", str(requirements), "-i", index,
               "--disable-pip-version-check", "--no-cache-dir"]
        try:
            subprocess.check_call(cmd, cwd=str(root))
            # 让当前进程也能立刻看到新装的包（一般用不到，稳妥起见）。
            importlib.invalidate_caches()
            return
        except (subprocess.CalledProcessError, OSError) as e:
            last_error = str(e)
            print(f"[自举] {item.get('name') or index} 安装失败，换下一个源…", flush=True)

    manual = subprocess.list2cmdline(cmd) if os.name == "nt" else " ".join(cmd)
    raise SystemExit(
        "[自举] 所有源都装失败了，请检查网络后重试。\n"
        f"  最后一次错误：{last_error}\n"
        f"  手动安装命令：{manual}")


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
    missing = _missing_packages(requirements)
    if missing:
        _install_missing(venv_python, requirements, root, missing)
