"""
插件包上传：版本判断、迁移执行与回滚
====================================

这个模块只做「纯逻辑」，不依赖 Flask —— 路由层负责收文件、把返回值转成 JSON。
这样版本比较、压缩包校验、迁移执行都能脱离面板单独测试。

约定：
    plugins/<插件目录>/update/migrations/<版本>.py
        插件自己的迁移脚本。只有升级（old < new）时才执行，脚本必须提供 run(ctx)。
    plugins/<插件目录>/data/migrations.json
        已执行的迁移记录，结构 {"applied": ["1.0.1", "1.1.0"]}，原子写入。

安全边界：
    · 支持两种包布局（校验后统一规范化成「相对插件根目录」的成员）：
        - 带外壳：mcsm/config.json、mcsm/main.py、mcsm/web/page.py
          安装目录名取唯一顶层目录 mcsm；
        - 根目录直装：config.json、main.py、web/page.py
          安装目录名取 config.json 里的 main.name；
    · 有且只有一个 config.json；根目录 config.json 与 xxx/config.json
      同时出现，或多个子目录各带 config.json，一律拒绝；
    · 拒绝绝对路径、..、盘符、反斜杠穿越、符号链接；
    · 上传前把旧插件目录整个移到回收站，迁移失败时原样移回。
"""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import re
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple, Union

__all__ = [
    "CORE_PLUGIN_NAMES",
    "PluginPackageError",
    "plan_upload",
    "apply_upload",
]

# 核心功能名：这些名字属于面板自身，不允许当作插件上传（否则会把核心代码盖掉）。
CORE_PLUGIN_NAMES = {"mc_console", "mc_bridge"}

# 迁移脚本文件名：1.0.1.py / 2.py 都认，但不认 1.0.1-beta.py。
_MIGRATION_STEM_RE = re.compile(r"(\d+(?:\.\d+)*)")
_VERSION_NUM_RE = re.compile(r"\d+")
_SYMLINK_MODE = 0o120000
_MAX_MESSAGE_PREVIEW = 300

PathLike = Union[str, os.PathLike]


class PluginPackageError(Exception):
    """插件包本身不合法：结构不对、路径不安全、config.json 缺失/损坏等。"""


# ======================================================================
# 版本
# ======================================================================

def parse_version(s: Any) -> Tuple[int, ...]:
    """把版本号解析成可比较的数字元组。

    容忍 "1.2"、"v1.2.3"、"1.2.3-beta"；None / 空字符串 / 没有数字时返回 (0,)。
    解析结果不做补零，比较时由 compare_versions 统一补。
    """
    if s is None:
        return (0,)
    text = str(s).strip()
    if not text:
        return (0,)
    nums = tuple(int(part) for part in _VERSION_NUM_RE.findall(text))
    return nums or (0,)


def compare_versions(a: Any, b: Any) -> int:
    """比较两个版本，返回 -1 / 0 / 1。1.2 与 1.2.0 视为相等。"""
    pa = list(parse_version(a))
    pb = list(parse_version(b))
    width = max(len(pa), len(pb))
    pa.extend([0] * (width - len(pa)))
    pb.extend([0] * (width - len(pb)))
    if pa < pb:
        return -1
    if pa > pb:
        return 1
    return 0


# ======================================================================
# 压缩包校验
# ======================================================================

def _normalize_member(name: str) -> str:
    """统一分隔符、去掉开头的 ./，方便做路径判断。"""
    text = str(name or "").replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text


def _check_member_path(raw_name: str, rel: str) -> Tuple[str, ...]:
    """校验单个 zip 成员的路径，返回规范化后的路径分段。"""
    if not rel:
        raise PluginPackageError("压缩包包含空文件名")

    # 绝对路径、盘符、UNC 路径
    if rel.startswith("/") or re.match(r"^[A-Za-z]:", rel):
        raise PluginPackageError(f"压缩包包含非法路径: {raw_name}")

    parts = tuple(part for part in rel.split("/") if part not in ("", "."))
    if not parts:
        raise PluginPackageError(f"压缩包包含非法路径: {raw_name}")
    if any(part == ".." for part in parts):
        raise PluginPackageError(f"压缩包包含非法路径: {raw_name}")
    # Windows 下 "name:stream" 会写到 NTFS 备用数据流，不属于正常插件内容。
    if any(":" in part for part in parts):
        raise PluginPackageError(f"压缩包包含非法路径: {raw_name}")
    return parts


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    """zip 里的符号链接由 external_attr 高 16 位的文件类型标记。"""
    mode = (info.external_attr >> 16) & 0o170000
    return mode == _SYMLINK_MODE


# 一条「已校验成员」：(ZipInfo, 相对插件根目录的规范化路径, 路径分段)。
# 无论原包是带外壳还是根目录直装，进入后续流程的 entries 都是这个形态，
# 且 rel / parts 都已经去掉外壳前缀（如果存在）。
Entry = Tuple[zipfile.ZipInfo, str, Tuple[str, ...]]


def _validated_entries(zf: zipfile.ZipFile) -> List[Entry]:
    """遍历所有成员并做安全校验，返回 (info, 规范化路径, 路径分段)。

    这里只管「路径本身是否安全」，不判断包布局 —— 带外壳与根目录直装
    都先经过这一层。布局识别交给后面的 _normalize_layout。
    """
    entries: List[Entry] = []
    for info in zf.infolist():
        raw_name = info.filename
        rel = _normalize_member(raw_name)
        if not rel and info.is_dir():
            continue
        if _is_symlink(info):
            raise PluginPackageError(f"压缩包包含符号链接，已拒绝: {raw_name}")

        parts = _check_member_path(raw_name, rel)
        entries.append((info, "/".join(parts), parts))

    if not entries:
        raise PluginPackageError("压缩包是空的")
    return entries


def _config_candidates(entries: Sequence[Entry]) -> Tuple[Optional[zipfile.ZipInfo],
                                                            Dict[str, zipfile.ZipInfo]]:
    """找出可作为插件入口的 config.json。

    只认两层：根目录的 config.json（根目录直装）和 <顶层目录>/config.json
    （带外壳）。更深层的同名文件（如 web/config.json）视为插件自身内容，不算入口。
    """
    root_cfg: Optional[zipfile.ZipInfo] = None
    nested: Dict[str, zipfile.ZipInfo] = {}
    for info, _rel, parts in entries:
        if info.is_dir():
            continue
        if len(parts) == 1 and parts[0] == "config.json":
            root_cfg = info
        elif len(parts) == 2 and parts[1] == "config.json":
            nested[parts[0]] = info
    return root_cfg, nested


def _normalize_layout(entries: Sequence[Entry]) -> Tuple[List[Entry], Optional[str], zipfile.ZipInfo]:
    """识别包布局，返回 (规范化 entries, 外壳 top, config.json 的 ZipInfo)。

    规范化 entries 的 rel / parts 都相对插件根目录：带外壳时去掉 <top>/ 前缀，
    根目录直装时保持原样。外壳 top 只有带外壳布局才有；根目录直装时为 None，
    由 _analyze_zip 从 config.json 的 main.name 取。

    两处「看起来像插件入口」的 config.json 同时存在时拒绝，避免把多个插件
    塞进一个包，或者把两种结构混在一起。
    """
    root_cfg, nested = _config_candidates(entries)

    if root_cfg is not None and nested:
        preview = "、".join(sorted(nested))
        raise PluginPackageError(
            "检测到两种结构混杂：压缩包根目录和子目录（" + preview +
            "）下都发现了 config.json，请使用「带插件目录」或「根目录直装」其中一种结构")
    if len(nested) > 1:
        preview = "、".join(sorted(nested))
        raise PluginPackageError(
            f"压缩包包含多个插件（在 {preview} 下都发现了 config.json），一次只能上传一个插件")
    if root_cfg is not None:
        # 根目录直装：top 稍后由 main.name 决定，成员路径保持原样。
        return list(entries), None, root_cfg
    if len(nested) == 1:
        top = next(iter(nested))
        # 带外壳：外壳之下必须是干净的单目录，不能混进别的外层文件。
        strays = sorted({parts[0] for _info, _rel, parts in entries
                         if parts[0] != top})
        if strays:
            raise PluginPackageError(
                f"压缩包顶层项不统一：插件目录 {top}/ 之外还有 " +
                "、".join(strays) + "，请只保留插件目录或改用根目录直装")
        normalized: List[Entry] = []
        for info, _rel, parts in entries:
            rest = parts[1:]           # 去掉外壳前缀
            if not rest:               # 外壳目录条目自身
                continue
            normalized.append((info, "/".join(rest), rest))
        if not normalized:
            raise PluginPackageError(f"插件目录 {top}/ 下没有文件")
        return normalized, top, nested[top]

    # 两种布局都没有 config.json —— 和「混杂」明确区分开。
    raise PluginPackageError(
        "压缩包中找不到 config.json：应位于根目录（根目录直装）或唯一的顶层插件目录中")


def _safe_extract(zf: zipfile.ZipFile, entries: Sequence[Entry], dest: Path) -> None:
    """按校验过的相对路径解压，绝不使用 zip 里的原始字符串拼目标路径。"""
    dest = Path(dest)
    dest_resolved = dest.resolve()
    for info, rel, parts in entries:
        out = dest.joinpath(*parts)
        try:
            out.resolve().relative_to(dest_resolved)
        except (ValueError, OSError):
            raise PluginPackageError(f"压缩包包含非法路径: {info.filename}")

        if info.is_dir():
            out.mkdir(parents=True, exist_ok=True)
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(info, "r") as src, open(out, "wb") as dst:
            shutil.copyfileobj(src, dst)


def _is_core_name(candidate: Any, core_names: Iterable[str]) -> bool:
    """核心名比较不区分大小写（Windows 的目录名本来就不区分）。"""
    value = str(candidate or "").casefold()
    return value in {str(name).casefold() for name in (core_names or ())}


def _extract_plugin_name(config: Any) -> str:
    """读出并校验 config.json 的 main.name，作为合法的插件目录名。"""
    if not isinstance(config, dict):
        raise PluginPackageError("config.json 顶层必须是 JSON 对象")
    main = config.get("main")
    if not isinstance(main, dict):
        raise PluginPackageError("config.json 缺少 main 节点")

    name_raw = main.get("name")
    if name_raw is None or not str(name_raw).strip():
        raise PluginPackageError("config.json 的 main.name 缺失")
    name = str(name_raw).strip()
    if name in (".", "..") or "/" in name or "\\" in name or ":" in name:
        raise PluginPackageError(f"config.json 的 main.name 不合法: {name}")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        raise PluginPackageError(f"config.json 的 main.name 含控制字符，不合法: {name!r}")
    return name


def _meta_from_config(top: str, config: Any) -> Dict[str, Any]:
    """从已读出的 config.json 里提取插件元信息（含全部字段校验）。"""
    name = _extract_plugin_name(config)
    version_raw = config.get("main", {}).get("version")
    version_missing = version_raw is None or (
        isinstance(version_raw, str) and not version_raw.strip())
    version = "0.0.0" if version_missing else str(version_raw).strip()

    return {
        "top": top,
        "name": name,
        "version": version,
        "version_missing": version_missing,
    }


def _analyze_zip(zf: zipfile.ZipFile) -> Tuple[Dict[str, Any], List[Entry]]:
    """对一个已打开的 zip 完成布局识别、安全校验与 config 解析。

    返回 (meta, entries)，其中 entries 已规范化成相对插件根目录的路径，
    两种布局从这里开始走同一套后续逻辑。
    """
    entries = _validated_entries(zf)
    normalized, top_hint, cfg_info = _normalize_layout(entries)

    try:
        raw = zf.read(cfg_info)
    except Exception as exc:  # 加密、损坏、CRC 错误等
        raise PluginPackageError(f"读取 config.json 失败: {exc}")
    try:
        config = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise PluginPackageError(f"config.json 不是合法的 UTF-8 JSON: {exc}")

    # 带外壳：top 是外壳目录名；根目录直装：top 就是 config 的 main.name。
    top = top_hint if top_hint is not None else _extract_plugin_name(config)
    return _meta_from_config(top, config), normalized


def _read_zip_all(zip_path: PathLike) -> Tuple[Dict[str, Any], List[Entry]]:
    """打开一次压缩包，完成全部结构校验与 config 解析，返回 (meta, entries)。

    plan_upload / apply_upload 都要「包元信息 + 校验过的成员列表」两样东西
    （后者为了列迁移脚本），在这里一次读完，省得各自把整个 zip 重复读一遍。
    """
    path = Path(zip_path)
    try:
        if not zipfile.is_zipfile(path):
            raise PluginPackageError("不是有效的 ZIP 文件")
        with zipfile.ZipFile(path, "r") as zf:
            return _analyze_zip(zf)
    except PluginPackageError:
        raise
    except (OSError, zipfile.BadZipFile) as exc:
        raise PluginPackageError(f"读取压缩包失败: {exc}")


# ======================================================================
# 已安装版本与迁移脚本
# ======================================================================

def _describe_exc(exc: BaseException) -> str:
    if isinstance(exc, FileNotFoundError):
        return "config.json 不存在"
    if isinstance(exc, NotADirectoryError):
        return "插件路径不是目录"
    if isinstance(exc, PermissionError):
        return "没有读取权限"
    if isinstance(exc, json.JSONDecodeError):
        return f"config.json 不是合法 JSON（{exc.msg}）"
    text = str(exc).strip()
    return text[:_MAX_MESSAGE_PREVIEW] if text else type(exc).__name__


def _read_installed_version(plugin_root: Path) -> Tuple[Optional[str], Optional[str]]:
    """读 plugins/<top>/config.json 的 main.version。

    返回 (版本, 错误说明)。目录不存在时返回 (None, "插件目录不存在")；
    文件存在但读不出来时返回 (None, 原因)。
    """
    root = Path(plugin_root)
    if not root.exists():
        return None, "插件目录不存在"
    try:
        with open(root / "config.json", "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as exc:
        return None, _describe_exc(exc)

    if not isinstance(data, dict):
        return None, "config.json 顶层不是对象"
    main = data.get("main")
    if not isinstance(main, dict):
        return None, "config.json 缺少 main 节点"
    raw = main.get("version")
    if raw is None or not str(raw).strip():
        return "0.0.0", None
    return str(raw).strip(), None


def _list_pending_migrations(plugin_root: Path, old_version: Any,
                             new_version: Any) -> List[str]:
    """列出已安装目录里 old < v <= new 的迁移脚本版本，按版本升序。"""
    root = Path(plugin_root) / "update" / "migrations"
    if not root.is_dir():
        return []
    found: List[str] = []
    try:
        candidates = list(root.iterdir())
    except OSError:
        return []
    for item in candidates:
        if not item.is_file() or item.suffix.lower() != ".py":
            continue
        match = _MIGRATION_STEM_RE.fullmatch(item.stem)
        if match:
            found.append(match.group(1))
    return _filter_versions(found, old_version, new_version)


def _filter_versions(versions: Iterable[str], old_version: Any,
                     new_version: Any) -> List[str]:
    """保留 old < v <= new 的版本，去重并按版本升序。"""
    kept: List[str] = []
    for version in versions:
        if compare_versions(version, old_version) > 0 and \
                compare_versions(version, new_version) <= 0:
            kept.append(str(version))
    kept = list(dict.fromkeys(kept))
    kept.sort(key=lambda v: parse_version(v))
    return kept


def _list_zip_migrations(entries: Sequence[Entry]) -> List[str]:
    """从**已校验、已规范化**的包成员里列出 update/migrations/<版本>.py。

    entries 的 rel 已经相对插件根目录（外壳前缀已去掉），所以两种布局
    都用同一个 update/migrations/ 前缀，不再关心外壳叫什么。

    新版本的迁移脚本通常只存在于新包里（老目录当然没有），所以计划阶段
    必须把这一份也算上，否则前端永远提示「0 个迁移」。
    """
    prefix = "update/migrations/"
    versions: List[str] = []
    for info, rel, _parts in entries:
        if info.is_dir() or not rel.startswith(prefix):
            continue
        tail = rel[len(prefix):]
        if "/" in tail or not tail.lower().endswith(".py"):
            continue
        match = _MIGRATION_STEM_RE.fullmatch(tail[:-3])
        if match:
            versions.append(match.group(1))
    return versions


# ======================================================================
# 上传计划
# ======================================================================

def plan_upload(zip_path: PathLike, plugin_dir: PathLike,
                core_names: Iterable[str] = CORE_PLUGIN_NAMES) -> Dict[str, Any]:
    """只读地判断这次上传属于安装 / 升级 / 降级 / 同版本。

    返回:
        {action, top, name, old_version, new_version, migrations, warning}
    """
    # 整个包只完整读这一次：元信息和迁移脚本列表共用同一次校验结果。
    meta, zip_entries = _read_zip_all(zip_path)
    top = meta["top"]
    name = meta["name"]
    new_version = meta["version"]

    forbidden = {str(x) for x in (core_names or ())}
    if _is_core_name(name, forbidden) or _is_core_name(top, forbidden):
        raise PluginPackageError(f"「{name}」是面板核心功能，不能作为插件上传")

    plugin_root = Path(plugin_dir)
    target = plugin_root / top
    local_exists = target.exists()

    installed_version: Optional[str] = None
    read_error: Optional[str] = None
    if local_exists:
        installed_version, read_error = _read_installed_version(target)

    warnings: List[str] = []
    old_version = ""
    migrations: List[str] = []

    if not local_exists:
        action = "install"
    elif read_error is not None:
        # 目录在、配置读不出来：不猜版本，按全新安装处理，但必须告诉用户。
        action = "install"
        warnings.append(
            f"本地插件目录 {top} 已存在，但 config.json 读取失败"
            f"（{read_error}），将按全新安装处理")
    else:
        old_version = installed_version or "0.0.0"
        cmp = compare_versions(new_version, old_version)
        if cmp > 0:
            action = "upgrade"
            # 迁移脚本可能只在旧目录里，也可能只在新包里 —— 两边合起来算。
            migrations = _filter_versions(
                list(_list_pending_migrations(target, old_version, new_version))
                + _list_zip_migrations(zip_entries),
                old_version, new_version)
        elif cmp < 0:
            action = "downgrade"
        else:
            action = "same"

    if meta["version_missing"]:
        warnings.append("压缩包未声明版本，按 0.0.0 处理")

    if action == "upgrade":
        if migrations:
            warnings.append(
                f"将从 {old_version} 升级到 {new_version}，"
                f"将执行 {len(migrations)} 个迁移脚本")
        else:
            warnings.append(
                f"将从 {old_version} 升级到 {new_version}，没有需要执行的迁移脚本")
    elif action == "downgrade":
        warnings.append(
            f"这是旧版本（{old_version} → {new_version}），"
            "不会执行迁移，数据可能不兼容")
    elif action == "same":
        warnings.append(
            f"版本相同（{new_version}），将直接覆盖，不会执行迁移")

    return {
        "action": action,
        "top": top,
        "name": name,
        "old_version": old_version,
        "new_version": new_version,
        "migrations": migrations,
        "warning": "；".join(warnings),
    }


# ======================================================================
# 迁移执行 / 记录
# ======================================================================

def _make_logger(logger: Any) -> Callable[[str, str], None]:
    """把 logging.Logger / 普通函数 / None 统一成一个 (message, level) 可调用。"""
    if logger is None:
        logger = logging.getLogger(__name__)

    if callable(logger) and not hasattr(logger, "info"):
        def _log(message: str, level: str = "INFO") -> None:
            try:
                logger(f"[{level}] {message}")
            except TypeError:
                logger(message)
            except Exception:
                pass
        return _log

    def _log(message: str, level: str = "INFO") -> None:
        text = f"[{level}] {message}"
        method = getattr(logger, level.lower(), None)
        if not callable(method):
            method = getattr(logger, "info", None)
        try:
            if callable(method):
                method(text)
            else:
                logger(text)
        except Exception:
            pass
    return _log


def _atomic_write_json(path: Path, payload: Any) -> None:
    """同目录临时文件 + fsync + os.replace，避免留下半个 JSON。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".migrations-",
                               suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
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


def _load_applied(record_path: Path) -> List[str]:
    try:
        data = json.loads(Path(record_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    applied = data.get("applied")
    if not isinstance(applied, list):
        return []
    return [str(v) for v in applied]


def _exec_migration(script: Path, ctx: Any, top: str, version: str) -> None:
    safe_name = re.sub(r"[^0-9A-Za-z_]+", "_", f"{top}_{version}")
    module_name = f"windmoon_plugin_migration_{safe_name}"
    spec = importlib.util.spec_from_file_location(module_name, str(script))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载迁移脚本: {script}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    entry = getattr(module, "run", None)
    if not callable(entry):
        raise RuntimeError(f"迁移脚本缺少可调用的 run(ctx): {script}")
    entry(ctx)


def _run_migrations(plugin_root: Path, versions: Sequence[str],
                    old_version: str, new_version: str,
                    backup_dir: Optional[Path],
                    log: Callable[[str, str], None]) -> List[str]:
    """按版本顺序执行迁移，每成功一个就原子更新 data/migrations.json。

    任何一步失败都抛 RuntimeError，由 apply_upload 统一回滚。
    """
    root = Path(plugin_root)
    migrations_dir = root / "update" / "migrations"
    data_dir = root / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    record_path = data_dir / "migrations.json"

    applied = _load_applied(record_path)
    applied_set = set(applied)
    executed: List[str] = []

    for version in versions:
        version = str(version)
        if version in applied_set:
            log(f"迁移 {version} 已有执行记录，跳过", "INFO")
            continue

        script = migrations_dir / f"{version}.py"
        if not script.is_file():
            # 新包里没带历史脚本时，从备份里找一份（升级包通常应当带全量迁移）。
            fallback = (Path(backup_dir) / "update" / "migrations" / f"{version}.py"
                        if backup_dir else None)
            if fallback and fallback.is_file():
                migrations_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(fallback), str(script))
                log(f"新插件包未包含迁移 {version}，已从旧目录取用", "WARN")
            else:
                raise RuntimeError(f"找不到迁移脚本: {script}")

        def ctx_log(message: str, level: str = "INFO") -> None:
            log(f"[迁移 {version}] {message}", level)

        ctx = SimpleNamespace(
            plugin_dir=root,
            data_dir=data_dir,
            old_version=old_version,
            new_version=new_version,
            version=version,
            migrations_dir=migrations_dir,
            backup_dir=Path(backup_dir) if backup_dir else None,
            log=ctx_log,
        )

        try:
            _exec_migration(script, ctx, top=root.name, version=version)
        except Exception as exc:
            raise RuntimeError(
                f"迁移 {version} 执行失败: {type(exc).__name__}: {exc}") from exc

        applied.append(version)
        applied_set.add(version)
        _atomic_write_json(record_path, {"applied": applied})
        executed.append(version)
        log(f"迁移 {version} 完成", "INFO")

    return executed


# ======================================================================
# 目录操作 / 回滚
# ======================================================================

def _remove_path(path: Path) -> None:
    p = Path(path)
    if p.is_symlink() or p.is_file():
        p.unlink()
    elif p.is_dir():
        shutil.rmtree(str(p))


def _unique_backup_path(trash_dir: Path, top: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    base = f"{top}-{stamp}"
    candidate = trash_dir / base
    index = 2
    while candidate.exists():
        candidate = trash_dir / f"{base}-{index}"
        index += 1
    return candidate


def _move_to_trash(target: Path, trash_dir: Path, top: str,
                   log: Callable[[str, str], None]) -> Path:
    """把旧插件目录移到回收站。move 失败时退回 copytree + rmtree。"""
    trash_dir = Path(trash_dir)
    trash_dir.mkdir(parents=True, exist_ok=True)
    backup = _unique_backup_path(trash_dir, top)

    try:
        shutil.move(str(target), str(backup))
        return backup
    except Exception as exc:
        log(f"移动旧插件目录失败（{exc}），改用复制", "WARN")

    # 部分移动可能留下半截目标，先清掉再复制。
    try:
        if backup.exists():
            _remove_path(backup)
        shutil.copytree(str(target), str(backup), symlinks=True)
        _remove_path(target)
        return backup
    except Exception as exc:
        raise RuntimeError(f"备份旧插件目录失败: {exc}") from exc


def _restore_backup(target: Path, backup: Optional[Path]) -> Tuple[bool, str]:
    """删掉新目录并把备份移回原位。返回 (是否成功, 错误说明)。"""
    try:
        _remove_path(target)
    except Exception as exc:
        return False, f"删除新插件目录失败: {exc}"

    if backup is None:
        return True, ""

    backup = Path(backup)
    try:
        shutil.move(str(backup), str(target))
        return True, ""
    except Exception as move_exc:
        try:
            shutil.copytree(str(backup), str(target), symlinks=True)
            _remove_path(backup)
            return True, ""
        except Exception as copy_exc:
            return False, f"移回失败: {move_exc}; 复制失败: {copy_exc}"


def _merge_old_data(backup: Optional[Path], target: Path,
                    log: Callable[[str, str], None]) -> None:
    """把旧插件的 data/ 合并进新目录，保留用户数据（迁移脚本要在这上面跑）。

    新包自带的 data/ 默认文件会被旧数据覆盖；备份目录本身仍然保留。
    """
    if backup is None:
        return
    src = Path(backup) / "data"
    if not src.is_dir():
        return
    dst = Path(target) / "data"
    dst.mkdir(parents=True, exist_ok=True)
    shutil.copytree(str(src), str(dst), dirs_exist_ok=True, symlinks=True)
    log(f"已保留旧插件数据目录: {dst}", "INFO")


def _scan_and_reload(controller: Any, name: str, was_loaded: bool,
                     action: str, log: Callable[[str, str], None]) -> Optional[str]:
    """扫描并（按需）重载插件。任何异常都只记录，不影响上传结果。"""
    if controller is None:
        return None

    try:
        controller.scan_plugins()
    except Exception as exc:
        log(f"上传后扫描插件失败: {exc}", "ERROR")

    if not (was_loaded or action == "upgrade"):
        return None

    try:
        if controller.is_loaded(name):
            controller.unload_plugin(name)
    except Exception as exc:
        log(f"上传后卸载插件 {name} 失败: {exc}", "ERROR")

    try:
        controller.load_plugin(name)
    except Exception as exc:
        log(f"上传后加载插件 {name} 失败: {exc}", "ERROR")
        return f"插件已上传，但重载失败：{exc}"
    return None


# ======================================================================
# 正式上传
# ======================================================================

def apply_upload(zip_path: PathLike, plugin_dir: PathLike, trash_dir: PathLike,
                 plan: Dict[str, Any], controller: Any = None,
                 logger: Any = None, preserve_data: bool = True) -> Dict[str, Any]:
    """按 plan 落盘：备份旧目录、解压新包、执行迁移、按需重载。

    preserve_data=True（默认）时，旧插件 data/ 里的用户数据会合并进新目录，
    迁移脚本在新数据上跑；置 False 则完全使用压缩包里的内容。

    返回:
        {ok, message, action, name, old_version, new_version, migrations, backup_dir}

    迁移失败会删除新目录并把备份移回原位，返回 ok=False、rollback=True。
    """
    log = _make_logger(logger)
    # 计划与落盘之间包可能被篡改，所以这里重新完整读一遍并重新校验；
    # 迁移脚本列表也直接取自这一次的成员列表，不再单独开包。
    meta, zip_entries = _read_zip_all(zip_path)
    plan = dict(plan or {})

    top = meta["top"]
    name = meta["name"]
    new_version = meta["version"]

    # 禁止覆盖核心功能：压缩包和 plan 里的名字都要查。
    for candidate in (name, top, str(plan.get("name") or ""),
                      str(plan.get("top") or "")):
        if _is_core_name(candidate, CORE_PLUGIN_NAMES):
            raise PluginPackageError(
                f"「{candidate}」是面板核心功能，不能作为插件上传")

    if plan.get("top") and str(plan.get("top")) != top:
        raise PluginPackageError("上传计划与压缩包不一致（顶层目录已变化）")
    if plan.get("name") and str(plan.get("name")) != name:
        raise PluginPackageError("上传计划与压缩包不一致（插件名已变化）")
    if plan.get("new_version") is not None and \
            str(plan.get("new_version")) != new_version:
        raise PluginPackageError("上传计划与压缩包不一致（版本已变化）")

    plugin_root = Path(plugin_dir)
    target = plugin_root / top

    was_loaded = False
    if controller is not None:
        try:
            was_loaded = bool(controller.is_loaded(name))
        except Exception as exc:
            log(f"读取插件 {name} 加载状态失败: {exc}", "WARN")

    installed_version, installed_error = _read_installed_version(target)
    if installed_error is not None and target.exists():
        log(f"读取已安装插件版本失败: {installed_error}", "WARN")

    action = str(plan.get("action") or "")
    if action not in {"install", "upgrade", "downgrade", "same"}:
        if installed_version is None:
            action = "install"
        else:
            cmp = compare_versions(new_version, installed_version)
            action = "upgrade" if cmp > 0 else "downgrade" if cmp < 0 else "same"

    old_version = str(plan.get("old_version") or "").strip()
    if not old_version and installed_version:
        old_version = installed_version

    if action == "upgrade":
        raw_migrations = plan.get("migrations")
        if raw_migrations is None:
            migrations = _filter_versions(
                list(_list_pending_migrations(target, old_version, new_version))
                + _list_zip_migrations(zip_entries),
                old_version, new_version)
        else:
            migrations = _filter_versions(
                [str(v) for v in raw_migrations], old_version, new_version)
    else:
        # 降级 / 同版本 / 安装一律不跑迁移。
        migrations = []

    def _result(ok: bool, message: str, backup: Optional[Path] = None,
                rollback: Optional[bool] = None) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "ok": ok,
            "message": message,
            "action": action,
            "name": name,
            "old_version": old_version,
            "new_version": new_version,
            "migrations": migrations,
            "backup_dir": str(backup) if backup else None,
        }
        if rollback is not None:
            data["rollback"] = rollback
        return data

    # ---- 1) 备份旧目录 ----
    backup: Optional[Path] = None
    if target.exists():
        try:
            backup = _move_to_trash(target, Path(trash_dir), top, log)
            log(f"旧插件目录已备份到: {backup}", "INFO")
        except Exception as exc:
            return _result(False, f"备份旧插件目录失败，未做任何修改：{exc}")

    # ---- 2) 解压到临时目录，再移动到 plugins/<top> ----
    tmp_root: Optional[Path] = None
    try:
        tmp_root = Path(tempfile.mkdtemp(prefix="wm-plugin-upload-"))
        with zipfile.ZipFile(zip_path, "r") as zf:
            # 计划与落盘之间包可能被换掉，这里重新完整校验一次；确认元信息一致。
            # _analyze_zip 返回的 entries 已规范化成相对插件根目录，两种布局通用。
            fresh_meta, extract_entries = _analyze_zip(zf)
            if fresh_meta["top"] != top or fresh_meta["name"] != name:
                raise PluginPackageError("压缩包内容在读取后发生变化")
            _safe_extract(zf, extract_entries, tmp_root)

        # 规范化 entries 直接落在 tmp_root 里，它本身就是插件根目录。
        extracted = tmp_root
        if not (extracted / "config.json").is_file():
            raise PluginPackageError("解压后找不到 config.json")
        if target.exists():
            raise RuntimeError(f"目标目录仍然存在: {target}")

        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(extracted), str(target))
    except Exception as exc:
        restored, restore_error = _restore_backup(target, backup)
        note = "已回滚到原版本" if restored else f"回滚失败：{restore_error}"
        return _result(False, f"解压/安装失败：{exc}；{note}", backup,
                       rollback=restored)
    finally:
        if tmp_root is not None:
            shutil.rmtree(str(tmp_root), ignore_errors=True)

    # ---- 3) 保留旧 data/（迁移要基于用户数据跑） ----
    if preserve_data:
        try:
            _merge_old_data(backup, target, log)
        except Exception as exc:
            restored, restore_error = _restore_backup(target, backup)
            note = "已回滚到原版本" if restored else f"回滚失败：{restore_error}"
            return _result(False, f"保留旧插件数据失败：{exc}；{note}", backup,
                           rollback=restored)

    # ---- 4) 升级才执行迁移 ----
    executed: List[str] = []
    if action == "upgrade" and migrations:
        try:
            executed = _run_migrations(target, migrations, old_version,
                                       new_version, backup, log)
        except Exception as exc:
            restored, restore_error = _restore_backup(target, backup)
            note = "已回滚到原版本" if restored else f"回滚失败：{restore_error}"
            return _result(False, f"迁移失败：{exc}；{note}", backup,
                           rollback=restored)

    # ---- 5) 扫描 / 重载（异常不影响上传成功的结论） ----
    reload_note = _scan_and_reload(controller, name, was_loaded, action, log)

    if action == "upgrade":
        message = f"插件 {name} 已从 {old_version or '未知版本'} 升级到 {new_version}"
        message += f"，执行了 {len(executed)} 个迁移" if executed else "（无需迁移）"
    elif action == "downgrade":
        message = (f"插件 {name} 已降级：{old_version or '未知版本'} → "
                   f"{new_version}（未执行迁移）")
    elif action == "same":
        message = f"插件 {name} v{new_version} 已覆盖（同版本，未执行迁移）"
    else:
        message = f"插件 {name} v{new_version} 已安装"

    if backup is not None:
        message += f"；旧目录备份在 {backup}"
    if reload_note:
        message += f"；{reload_note}"

    result = _result(True, message, backup)
    result["migrations"] = executed      # 成功时返回实际执行过的迁移
    return result
