"""EasyBot ``.ezimg`` 模板包解析与转换。

把 EasyBot 导出的 ``.ezimg`` 解成面板 ``templates.install_zip`` 能直接吃的
zip 字节（根目录直接放 ``manifest.json`` 与资源）。

.ezimg 二进制布局（小端）::

    0x00  u32    魔数 = 1
    0x04  u8     常数 1
    0x05  u8     封面标志：0 = 无封面，1 = 有封面 blob
    0x06  u8     常数 1
    0x07  u32    JSON 块字节长度 L（含尾部空白）
    0x0B  L 字节 JSON（UTF-8），内容为面板 manifest
     [可选] u32 封面长度 + 裸 JPEG 字节
    之后  目录表：u32 文件数 N；每个条目：
             u16 名字长度 + UTF-8 名字 + u64 原始大小 + u32 块数 C
             + C × (u32 块偏移, u32 块大小)
    目录表结束处 B = 数据段基址；块偏移相对 B，块在文件中可以乱序。
    文件内容 = b"".join(data[B+off : B+off+size] for off, size in chunks)

所有解析都做严格边界检查，坏数据一律抛 ``ValueError``（中文信息），
绝不越界读取、不写任何文件。
"""

import io
import json
import posixpath
import re
import struct
import zipfile

# 与 core/mc/templates.py 的模板安装限制保持一致
_MAX_FILES = 2000
_MAX_TOTAL = 64 * 1024 * 1024

# 解析时的辅助上限（防止畸形数据把内存/循环打爆）
_MAX_NAME_LEN = 4096          # 单个文件名长度上限
_MAX_CHUNKS = 1_000_000        # 单个文件的块数上限
_HEADER_MIN = 11              # 头部最短长度（到 JSON 起点）

_DRIVE_RE = re.compile(r"^[A-Za-z]:")


# ----------------------------------------------------------------------
# 边界受检的整数读取
# ----------------------------------------------------------------------
def _u16(data: bytes, pos: int) -> int:
    if pos < 0 or pos + 2 > len(data):
        raise ValueError(f"读取 u16 越界（偏移 {pos}，数据长度 {len(data)}）")
    return struct.unpack_from("<H", data, pos)[0]


def _u32(data: bytes, pos: int) -> int:
    if pos < 0 or pos + 4 > len(data):
        raise ValueError(f"读取 u32 越界（偏移 {pos}，数据长度 {len(data)}）")
    return struct.unpack_from("<I", data, pos)[0]


def _u64(data: bytes, pos: int) -> int:
    if pos < 0 or pos + 8 > len(data):
        raise ValueError(f"读取 u64 越界（偏移 {pos}，数据长度 {len(data)}）")
    return struct.unpack_from("<Q", data, pos)[0]


def _safe_name(name_raw: bytes) -> str:
    """校验并规范化条目名，拒绝路径穿越 / 绝对路径 / 盘符。"""
    if not name_raw:
        raise ValueError("文件名为空")
    if b"\x00" in name_raw:
        raise ValueError(f"文件名含空字节：{name_raw!r}")
    try:
        name = name_raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"文件名不是合法 UTF-8：{name_raw!r}") from exc

    # 统一分隔符，让 Windows 风格的反斜杠穿越也暴露出来
    norm = name.replace("\\", "/")
    if norm.startswith("/") or name.startswith("\\"):
        raise ValueError(f"文件名是绝对路径：{name!r}")
    if _DRIVE_RE.match(norm):
        raise ValueError(f"文件名含盘符（绝对路径）：{name!r}")
    if any(part == ".." for part in norm.split("/")):
        raise ValueError(f"文件名含路径穿越（..）：{name!r}")

    clean = posixpath.normpath(norm)
    if clean.startswith("/") or clean == ".." or clean.startswith("../"):
        raise ValueError(f"文件名规范化后越界：{name!r} → {clean!r}")
    return clean


def _header_json_raw(data: bytes) -> bytes:
    """取头部 JSON 原始字节（含尾部空白），带边界检查。"""
    if len(data) < _HEADER_MIN:
        raise ValueError(f"文件过短，不是有效的 .ezimg（{len(data)} 字节）")
    length = _u32(data, 7)
    if length <= 0 or _HEADER_MIN + length > len(data):
        raise ValueError(
            f"JSON 块长度异常（L={length}，数据长度={len(data)}）"
        )
    return data[_HEADER_MIN:_HEADER_MIN + length]


# ----------------------------------------------------------------------
# 公开 API
# ----------------------------------------------------------------------
def is_ezimg(data: bytes) -> bool:
    """判断是否像 EasyBot ``.ezimg``：只查魔数/头部，不抛异常。

    zip 包（以 ``PK\\x03\\x04`` 开头）魔数不是 1，返回 ``False``。
    """
    try:
        if not isinstance(data, (bytes, bytearray, memoryview)):
            return False
        buf = bytes(data)
        if len(buf) < _HEADER_MIN:
            return False
        if struct.unpack_from("<I", buf, 0)[0] != 1:
            return False
        if buf[4] != 1 or buf[6] != 1 or buf[5] not in (0, 1):
            return False
        length = struct.unpack_from("<I", buf, 7)[0]
        if length <= 0 or _HEADER_MIN + length > len(buf):
            return False
        manifest = json.loads(buf[_HEADER_MIN:_HEADER_MIN + length].decode("utf-8"))
        return isinstance(manifest, dict)
    except Exception:
        return False


def parse_ezimg(data: bytes) -> dict:
    """解析 ``.ezimg``，返回 ``{manifest, files, id, name}``。

    ``files`` 的键是相对路径（``/`` 分隔），值是解出的裸字节（不压缩）。
    ``manifest`` 优先取 ``files["manifest.json"]``，缺失时用头部 JSON。
    任何畸形输入都抛 ``ValueError``（中文信息）。
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise ValueError("输入必须是字节数据（bytes/bytearray/memoryview）")
    buf = bytes(data)
    size = len(buf)
    if size < _HEADER_MIN:
        raise ValueError(f"文件过短，不是有效的 .ezimg（{size} 字节）")

    # 头部魔数与标志
    if _u32(buf, 0) != 1:
        raise ValueError("ezimg 魔数错误（偏移 0 的 u32 不是 1）")
    if buf[4] != 1 or buf[6] != 1 or buf[5] not in (0, 1):
        raise ValueError(
            f"ezimg 头部标志错误（偏移 4/5/6 = {buf[4]}/{buf[5]}/{buf[6]}）"
        )

    # 头部 JSON
    json_raw = _header_json_raw(buf)
    try:
        header_manifest = json.loads(json_raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError("头部 JSON 不是合法的 UTF-8 JSON") from exc
    if not isinstance(header_manifest, dict):
        raise ValueError("头部 JSON 不是对象（manifest 必须是 JSON object）")

    pos = _HEADER_MIN + len(json_raw)

    # 可选封面 blob
    if buf[5] == 1:
        cover_len = _u32(buf, pos)
        pos += 4
        if cover_len < 0 or pos + cover_len > size:
            raise ValueError(f"封面 blob 长度异常（{cover_len}，数据长度={size}）")
        pos += cover_len

    # 目录表
    file_count = _u32(buf, pos)
    pos += 4
    if file_count > _MAX_FILES:
        raise ValueError(f"文件数异常（{file_count}，上限 {_MAX_FILES}）")

    entries = []
    seen = set()
    for index in range(file_count):
        tag = f"第 {index + 1} 个文件"

        name_len = _u16(buf, pos)
        pos += 2
        if name_len == 0 or name_len > _MAX_NAME_LEN:
            raise ValueError(f"{tag}名字长度异常（{name_len}）")
        if pos + name_len > size:
            raise ValueError(f"{tag}名字越界")
        name = _safe_name(buf[pos:pos + name_len])
        pos += name_len
        if name in seen:
            raise ValueError(f"重复文件名：{name!r}")
        seen.add(name)

        original_size = _u64(buf, pos)
        pos += 8

        chunk_count = _u32(buf, pos)
        pos += 4
        if chunk_count > _MAX_CHUNKS:
            raise ValueError(f"{tag}块数异常（{chunk_count}）")
        if pos + chunk_count * 8 > size:
            raise ValueError(f"{tag}块表越界（块数={chunk_count}）")

        chunks = []
        for _ in range(chunk_count):
            chunk_off = _u32(buf, pos)
            chunk_size = _u32(buf, pos + 4)
            pos += 8
            chunks.append((chunk_off, chunk_size))
        entries.append((name, original_size, chunks))

    # 目录表结束处即数据段基址 B；块偏移相对 B
    base = pos
    remaining = size - base
    files = {}
    total = 0
    for name, original_size, chunks in entries:
        pieces = []
        actual = 0
        for chunk_off, chunk_size in chunks:
            # chunk_off/chunk_size 是 u32，非负；用 remaining 做整体边界检查
            if chunk_off > remaining or chunk_size > remaining - chunk_off:
                raise ValueError(
                    f"文件 {name!r} 的块越界（偏移={chunk_off}，大小={chunk_size}，"
                    f"数据段={remaining}）"
                )
            start = base + chunk_off
            pieces.append(buf[start:start + chunk_size])
            actual += chunk_size
        if actual != original_size:
            raise ValueError(
                f"文件 {name!r} 大小不一致（原始={original_size}，块合计={actual}）"
            )
        total += actual
        if total > _MAX_TOTAL:
            raise ValueError(
                f"解压总大小超限（>{_MAX_TOTAL // 1048576}MB）"
            )
        files[name] = b"".join(pieces)

    # 结果里的 manifest 优先使用 files 内解出的那份
    manifest = header_manifest
    if "manifest.json" in files:
        try:
            decoded = json.loads(files["manifest.json"].decode("utf-8"))
            if isinstance(decoded, dict):
                manifest = decoded
        except (UnicodeDecodeError, ValueError):
            pass  # files 里那份坏了就退回头部 JSON

    return {
        "manifest": manifest,
        "files": files,
        "id": str(manifest.get("id", "")),
        "name": str(manifest.get("name", "")),
    }


def ezimg_to_zip(data: bytes) -> bytes:
    """把 ``.ezimg`` 转成面板可直接 ``install_zip`` 的 zip 字节。

    - 调用 :func:`parse_ezimg`（坏数据直接抛 ``ValueError``）；
    - 根目录直接放 ``manifest.json`` 与各资源，使用 ``ZIP_DEFLATED``；
    - ``manifest.json`` 用 files 里解出的那份（原样）；若 files 里没有、
      但头部有，则补写头部 JSON（去尾部空白）；
    - 文件数 ≤2000、解压总大小 ≤64MB。
    """
    result = parse_ezimg(data)
    files = result["files"]

    if len(files) > _MAX_FILES:
        raise ValueError(f"文件数超过上限（{len(files)} > {_MAX_FILES}）")
    total = sum(len(content) for content in files.values())
    if total > _MAX_TOTAL:
        raise ValueError(
            f"解压总大小超限（{total} > {_MAX_TOTAL}，即 {_MAX_TOTAL // 1048576}MB）"
        )

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        if "manifest.json" not in files:
            # 头部 JSON 去掉尾部空白后补写
            archive.writestr("manifest.json", _header_json_raw(bytes(data)).rstrip())
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()
