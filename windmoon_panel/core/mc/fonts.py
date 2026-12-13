"""
自定义命令图片模式的字体
========================

图片模式的卡片由 `render.py` 拼成 HTML 后交给面板渲染服务。系统字体通常够用，
但用户可能想换成像素字体、手写字体之类，所以这里单独收一份「命令字体」：
出图时读成 base64 塞进 `@font-face`，无头浏览器就不用依赖本机装没装这个字体。

单字体模式，固定落在 `<ctx.data_dir()>/fonts/`：

    command-font.<ext>    字体二进制（同一时间只有一份）
    command-font.json     原始文件名 name、扩展名 ext、大小 size、上传时间 uploaded_at

**这里不 import Flask**：`save_font()` 只认 Werkzeug `FileStorage` 的
`filename` / `stream` / `save` 这几个成员，路由层直接把 `request.files` 里的
对象传进来即可。出图路径（`command_font_css()`）任何异常都吞掉返回空串 ——
字体坏了只是没套上自定义字体，不能让整张卡片出不来。
"""

import base64
import json
import os
import time
import uuid
from typing import Optional

from . import ctx

#: 单文件上限 10MB。字体一般几 MB，超过这个数多半是传错了文件。
_MAX_SIZE = 10 * 1024 * 1024

#: 只认这四种，顺序也决定了目录里意外存在多份时优先取哪一个。
_ALLOWED_EXTS = (".ttf", ".otf", ".woff", ".woff2")

#: 单字体模式的固定文件名（扩展名按上传文件换）。
_FONT_STEM = "command-font"
_META_FILE = "command-font.json"

#: 页面 CSS 里引用的字体族名，`render.py` 的 body font-family 会把它放最前面。
FONT_FAMILY = "WMCommandFont"

#: CSS `@font-face` 的 format() 取值。
_FORMATS = {
    ".ttf": "truetype",
    ".otf": "opentype",
    ".woff": "woff",
    ".woff2": "woff2",
}

#: data URI 用的 MIME。
_MIMES = {
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
}


# ======================================================================
# 路径与元信息
# ======================================================================

def font_dir() -> str:
    """字体目录：`<面板 data/mc>/fonts/`。数据目录没绑定时返回空串。"""
    root = ctx.data_dir()
    if not root:
        return ""
    path = os.path.join(root, "fonts")
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        # 建目录失败不在查询函数里抛；save_font 会把它转成中文 ValueError。
        pass
    return path


def _norm_ext(ext) -> str:
    """把 `ttf` / `.TTF` 统一成 `.ttf`。"""
    value = str(ext or "").strip().lower()
    if value and not value.startswith("."):
        value = "." + value
    return value


def _meta_path() -> str:
    directory = font_dir()
    return os.path.join(directory, _META_FILE) if directory else ""


def _find_font():
    """找当前字体文件，返回 (绝对路径, 扩展名)；没有返回 ("", "")。"""
    directory = font_dir()
    if not directory:
        return "", ""
    for ext in _ALLOWED_EXTS:
        path = os.path.join(directory, _FONT_STEM + ext)
        if os.path.isfile(path):
            return path, ext
    return "", ""


def _read_meta() -> dict:
    path = _meta_path()
    if not path:
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def font_path() -> str:
    """当前字体的绝对路径；没有字体返回空串。"""
    path, _ext = _find_font()
    return path


def current_font() -> Optional[dict]:
    """当前字体信息 `{name, ext, size, uploaded_at}`；没有字体返回 None。

    以磁盘上真实存在的 `command-font.<ext>` 为准：json 丢了也能从文件本身
    补出信息（原始文件名退化成磁盘文件名），json 与文件扩展名对不上时同样
    按文件重新构造，避免旧元信息「张冠李戴」。
    """
    path, ext = _find_font()
    if not path:
        return None

    try:
        actual_size = int(os.path.getsize(path))
        mtime = os.path.getmtime(path)
    except OSError:
        actual_size = 0
        mtime = time.time()

    meta = _read_meta()
    if _norm_ext(meta.get("ext")) == ext:
        try:
            size = int(meta.get("size"))
        except (TypeError, ValueError):
            size = actual_size
        uploaded_at = meta.get("uploaded_at")
        if uploaded_at is None:
            uploaded_at = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(mtime))
        return {
            "name": str(meta.get("name") or os.path.basename(path)),
            "ext": ext.lstrip("."),
            "size": size,
            "uploaded_at": str(uploaded_at),
        }

    return {
        "name": os.path.basename(path),
        "ext": ext.lstrip("."),
        "size": actual_size,
        "uploaded_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(mtime)),
    }


def font_mime(ext: str) -> str:
    """扩展名 → 字体 MIME。`ttf` / `.ttf` 都收，认不出给 octet-stream。"""
    return _MIMES.get(_norm_ext(ext), "application/octet-stream")


# ======================================================================
# 上传 / 删除
# ======================================================================

def _upload_name(file_storage) -> str:
    """取原始文件名（只留 basename，防止路径混进存储和展示）。"""
    raw = str(getattr(file_storage, "filename", "") or "").strip()
    raw = raw.replace("\\", "/")
    return os.path.basename(raw).strip()


def _probe_size(file_storage):
    """探上传文件大小，返回 (字节数, 已读出的数据或 None)。

    优先用 stream 的 seek 探大小，不把文件读进内存；stream 不支持 seek 时
    才退回一次 read（有 10MB 上限兜底）。
    """
    stream = getattr(file_storage, "stream", None)
    if stream is not None:
        try:
            stream.seek(0, os.SEEK_END)
            size = int(stream.tell())
            stream.seek(0)
            return size, None
        except Exception:
            try:
                stream.seek(0)
            except Exception:
                pass

    read = getattr(file_storage, "read", None)
    if callable(read):
        try:
            data = read()
        except Exception:
            data = b""
        if isinstance(data, str):
            data = data.encode("utf-8")
        data = data or b""
        return len(data), data

    length = getattr(file_storage, "content_length", None)
    try:
        return int(length or 0), None
    except (TypeError, ValueError):
        return 0, None


def _write_storage(file_storage, target: str, data) -> None:
    """把上传对象写到 target。有 save() 用 save()，否则按流/内存数据写。"""
    if data is not None:
        with open(target, "wb") as f:
            f.write(data)
        return

    save = getattr(file_storage, "save", None)
    if callable(save):
        save(target)
        return

    stream = getattr(file_storage, "stream", None)
    if stream is None:
        raise OSError("无法读取上传文件")
    try:
        stream.seek(0)
    except Exception:
        pass
    with open(target, "wb") as f:
        while True:
            chunk = stream.read(64 * 1024)
            if not chunk:
                break
            f.write(chunk)


def _discard(path: str) -> bool:
    """尽量删掉文件，返回「原路径是否已经不存在」。

    Windows 上文件可能被杀毒/浏览器短暂占用，直接删会 PermissionError：
    先小睡重试几次；还不行就改名挪到同目录的 `.deleted-xxxx`（改名通常比
    删除容易成功），再试着清掉。删不掉的垃圾文件不影响新字体落盘。
    """
    if not path:
        return True
    for i in range(4):
        try:
            os.remove(path)
            return True
        except FileNotFoundError:
            return True
        except PermissionError:
            # 只读属性也会导致 PermissionError，先试着清掉再重试。
            try:
                os.chmod(path, 0o666)
            except OSError:
                pass
            time.sleep(0.05 * (i + 1))
        except OSError:
            break

    trash = "%s.deleted-%s" % (path, uuid.uuid4().hex[:8])
    try:
        os.replace(path, trash)
    except FileNotFoundError:
        return True
    except OSError:
        return False

    for _i in range(2):
        try:
            os.remove(trash)
            break
        except FileNotFoundError:
            break
        except OSError:
            try:
                os.chmod(trash, 0o666)
            except OSError:
                pass
            time.sleep(0.05)
    return True


def save_font(file_storage) -> dict:
    """保存上传的字体，返回 `current_font()` 同结构；失败抛中文 ValueError。

    校验扩展名与大小 → 新文件先写临时名 → 删旧字体/旧 json → 换上新文件
    → 写 json。先落临时文件是为了「新文件写失败时旧字体还能用」；删旧
    文件失败（被占用）也不会把半个文件留在正式名字上。
    """
    filename = _upload_name(file_storage)
    if not filename:
        raise ValueError("没有收到字体文件")

    ext = _norm_ext(os.path.splitext(filename)[1])
    if ext not in _ALLOWED_EXTS:
        raise ValueError("只支持 .ttf / .otf / .woff / .woff2 字体文件")

    size, data = _probe_size(file_storage)
    if size <= 0:
        raise ValueError("字体文件是空的")
    if size > _MAX_SIZE:
        raise ValueError("字体文件太大（超过 10MB）")

    directory = font_dir()
    if not directory:
        raise ValueError("数据目录不可用，无法保存字体")
    try:
        os.makedirs(directory, exist_ok=True)
    except OSError:
        raise ValueError("无法创建字体目录")

    target = os.path.join(directory, _FONT_STEM + ext)
    temp = os.path.join(directory, ".%s-%s.tmp" % (_FONT_STEM, uuid.uuid4().hex[:8]))
    uploaded_at = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        _write_storage(file_storage, temp, data)
        actual = int(os.path.getsize(temp))
        if actual <= 0:
            raise ValueError("字体文件是空的")
        if actual > _MAX_SIZE:
            raise ValueError("字体文件太大（超过 10MB）")

        # 单字体模式：先清掉所有允许扩展名的旧字体（正常只会有一份）。
        for old_ext in _ALLOWED_EXTS:
            old = os.path.join(directory, _FONT_STEM + old_ext)
            if os.path.isfile(old) and not _discard(old):
                raise ValueError("旧字体文件被占用，请稍后重试")

        meta_path = os.path.join(directory, _META_FILE)
        if os.path.isfile(meta_path):
            _discard(meta_path)          # 删不掉时下面写入会报错并回滚

        try:
            os.replace(temp, target)
        except OSError:
            raise ValueError("保存字体文件失败，请稍后重试")

        meta = {
            "name": filename,
            "ext": ext.lstrip("."),
            "size": actual,
            "uploaded_at": uploaded_at,
        }
        try:
            with open(meta_path, "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)
        except OSError:
            # 字体已落盘、信息没写进去，回滚二进制，保持「有 json 才有字体」。
            _discard(target)
            raise ValueError("写入字体信息失败，请稍后重试")
    except ValueError:
        _discard(temp)
        raise
    except Exception:
        _discard(temp)
        raise ValueError("保存字体失败，请检查文件后重试")

    return current_font() or {
        "name": filename,
        "ext": ext.lstrip("."),
        "size": actual,
        "uploaded_at": uploaded_at,
    }


def delete_font() -> bool:
    """删除当前字体与 json，返回是否真的删掉了字体文件。"""
    directory = font_dir()
    if not directory:
        return False

    removed = False
    for ext in _ALLOWED_EXTS:
        path = os.path.join(directory, _FONT_STEM + ext)
        if os.path.isfile(path):
            removed = _discard(path) or removed

    meta_path = os.path.join(directory, _META_FILE)
    if os.path.isfile(meta_path):
        _discard(meta_path)
    return removed


# ======================================================================
# 出图用 CSS
# ======================================================================

def command_font_css() -> str:
    """当前字体的 `@font-face` CSS（base64 data URI）；没有/读失败返回空串。

    每次出图现读现编码。字体最大 10MB，base64 后约 13MB，无头浏览器加载
    一段时间内的同一张卡片没问题；换来的是用户换字体后下一张图立即生效，
    不用维护进程内缓存。读文件失败必须安静返回空串 —— 字体不能拖垮出图。
    """
    try:
        path = font_path()
        if not path:
            return ""
        ext = _norm_ext(os.path.splitext(path)[1])
        fmt = _FORMATS.get(ext)
        if not fmt:
            return ""
        with open(path, "rb") as f:
            raw = f.read()
        if not raw:
            return ""
        encoded = base64.b64encode(raw).decode("ascii")
        return (
            "@font-face { font-family: '%s'; "
            "src: url('data:%s;base64,%s') format('%s'); "
            "font-weight: normal; font-style: normal; font-display: swap; }"
            % (FONT_FAMILY, font_mime(ext), encoded, fmt)
        )
    except Exception:
        return ""
