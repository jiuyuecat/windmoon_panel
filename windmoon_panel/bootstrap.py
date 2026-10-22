#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
面板的运行时自举（只依赖标准库，必须在导入 flask 等第三方包之前调用）。

目标：直接 `python main.py` 就行 ——
  1. 不在项目自己的 .venv 里？创建（没有的话）并用它重新启动 main.py；
  2. 在 .venv 里但 requirements.txt 里有包没装？自动用阿里云源补齐；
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

# 统一用阿里云源；想换源就改这里（或设置环境变量 WINDMOON_PIP_INDEX）
ALIYUN_INDEX = "https://mirrors.aliyun.com/pypi/simple/"

_REQ_NAME = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)")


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


def _requirement_names(requirements: Path) -> list[str]:
    """从 requirements.txt 里取出包名（忽略注释、空行、-r/--index-url 等选项）。"""
    names = []
    for raw in requirements.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        m = _REQ_NAME.match(line)
        if m:
            names.append(m.group(1))
    return names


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
    index = os.environ.get("WINDMOON_PIP_INDEX", ALIYUN_INDEX)
    print(f"[自举] .venv 里缺少 {len(missing)} 个包：{', '.join(missing)}", flush=True)
    print(f"[自举] 正在从 {index} 安装（只有缺包时才会执行这一步）…", flush=True)
    cmd = [str(venv_python), "-m", "pip", "install",
           "-r", str(requirements), "-i", index,
           "--disable-pip-version-check", "--no-cache-dir"]
    try:
        subprocess.check_call(cmd, cwd=str(root))
    except subprocess.CalledProcessError:
        manual = subprocess.list2cmdline(cmd) if os.name == "nt" else " ".join(cmd)
        raise SystemExit(
            "[自举] 依赖安装失败，请检查网络后重试。\n"
            f"  手动安装命令：{manual}")
    # 让当前进程也能立刻看到新装的包（一般用不到，稳妥起见）。
    importlib.invalidate_caches()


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
