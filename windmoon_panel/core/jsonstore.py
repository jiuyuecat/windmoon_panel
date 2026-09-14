"""
JSON 文件读写助手
=================

插件的数据文件（以及系统层自己的配置）都通过它读写。存在的理由是**原子写**：

    写临时文件 → flush → fsync → os.replace

`os.replace` 在同一文件系统内是原子的，所以中途断电/进程被杀只会留下一个临时
文件，不会把原文件截断成半个 JSON。直接 `open(path, 'w')` 做不到这一点 ——
写到一半挂掉就是一份坏数据，而插件的状态文件坏了通常意味着用户的彩票、漂流瓶、
语录全没了。

读这边一律「出错返回默认值」：数据文件损坏时让插件带着默认值起来，比整个插件
加载失败要好 —— 用户至少还能进面板看到问题。
"""

import json
import os
import tempfile
from typing import Any


def ensure_dir(path: str) -> str:
    """确保目录存在，返回它。"""
    if path:
        os.makedirs(path, exist_ok=True)
    return path


def load_json(path: str, default: Any = None) -> Any:
    """
    读 JSON。文件不存在、读不动、内容不是合法 JSON —— 一律返回 `default`。

    刻意不抛异常：插件的状态文件坏了应该降级运行，而不是让插件起不来。
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def atomic_write_text(path: str, text: str) -> None:
    """
    原子写文本，**失败时抛异常**。同目录临时文件 + fsync + os.replace。

    写不进去时不会留下半个文件；原文件要么是旧内容，要么是新内容。
    """
    directory = os.path.dirname(os.path.abspath(path)) or "."
    ensure_dir(directory)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".tmp_", suffix=".swap")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise


def write_json(path: str, data: Any, indent: int = 2) -> None:
    """
    原子写 JSON，**失败时抛异常**。

    需要区分「没写权限」「磁盘满」这类原因时用这个（比如要回一句「请检查文件
    属主」给用户）；只是想尽力保存、失败就算了的话用 `save_json`。
    """
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=indent))


def save_json(path: str, data: Any, indent: int = 2) -> bool:
    """
    原子写 JSON。成功返回 True，失败返回 False。

    写不进去时**不会**留下半个文件；原文件要么是旧内容，要么是新内容。
    """
    try:
        write_json(path, data, indent=indent)
        return True
    except Exception:
        return False
