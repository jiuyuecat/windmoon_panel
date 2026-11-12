#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Windmoon Panel 整仓更新脚本

用法:
    python update.py <工作区目录> --gitea-url http://jy.jiuyuecat.top:30000
                       [--owner jiuyuecat] [--repo windmoon_panel]
                       [--branch main] [--token <访问令牌>]
                       [--no-migrate | --migrate-only]

干什么：
    从 Gitea 下载整仓 zip 归档，以「仓库里跟踪的文件」为唯一依据同步到工作区 ——
      · 仓库里新增/修改的文件  → 覆盖到工作区
      · 上次部署有、这次归档没了 → 从工作区删掉（上游删了它）
      · 归档里没有的东西（logs/、未跟踪的运行时数据、__pycache__） → 一根手指都不碰

版本迁移：
    迁移脚本放在 update/migrations/，命名 <版本>.py（如 3.9.0.py），规则见
    update/README.md。同步前、同步后各读一次工作区 config/config.yaml 里的
    panel.version（正则解析，不依赖 PyYAML）；执行 old < 版本 <= new 且尚未记录在
    data/migrations.json 的脚本。版本没变时也会检查一遍：有「版本不高于当前、却
    还没记录」的脚本就补跑（从没有迁移机制的旧版 update.py 升上来时用得上）。
      · --no-migrate   只同步文件，不执行迁移
      · --migrate-only 不下载也不覆盖，只跑当前版本下还没记录的迁移（失败后可重跑）
    迁移失败时文件同步已完成，退出码用 2 区分，并提示如何重跑。
    data/mc/* 与 data/migrations.json 是运行时数据，更新器永不覆盖或删除。

安全网：
    每次覆盖或删除之前，旧文件会按目录结构备份到 <工作区>/_backup/<时间戳>/ 下。
    发现哪个数据被不该覆盖地盖了，直接从备份目录拷回来即可。

令牌从哪来（三选一，按顺序）：
    1) 命令行 --token
    2) 环境变量 WINDMOON_GITEA_TOKEN
    3) 工作区里的 deploy.token 文件（单行）——建议用这个，令牌不进命令行
    公开仓库不需要令牌，留空即可。
"""

import argparse
import fnmatch
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
import time
import traceback
import types
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

# --- 归档里出现、但绝对不往工作区部署的路径（匹配相对路径的任意一段）---------
# 注意：这里只需要列出「仓库跟踪了但不该部署」的东西。logs/ 之类本来就在
# .gitignore 里、根本不进归档，列在这里只是防御性写法。
IGNORE_DIRS = {"__pycache__", ".git", "_backup", "logs"}
IGNORE_SUFFIXES = {".pyc"}
IGNORE_FILES = {".deploy_manifest.json"}

MANIFEST_NAME = ".deploy_manifest.json"

# --- 版本迁移 ------------------------------------------------------------
# 迁移脚本目录（相对工作区，也相对 update.py 所在目录作兜底）与已执行记录文件。
MIGRATIONS_DIR = "update/migrations"
MIGRATION_STATE = "data/migrations.json"

# --- 运行时数据与密钥：仓库已不再跟踪（见 .gitignore），但工作区里那份必须永不动 ----
#
# 这份清单和 .gitignore 是同一份东西，故意写两遍：
#   第一次在新仓库上跑更新时，工作区里留着的还是「按旧跟踪集记下的清单」——
#   旧跟踪集包含这些文件，而新归档里没有它们。没有这份清单，第二步删除就会
#   把它们当「上游已删除」清掉，把服务器上的账号表、邀请码、QQ token 全删了。
#   .gitignore 管的是「仓库跟不跟踪」，这里管的是「部署脚本删不删」。
RUNTIME_PATTERNS = [
    "data/auth.yaml",
    "data/invites.yaml",
    "data/qq_group_cache.json",
    "data/plugin_deps.json",     # 插件 pip 依赖账本（哪台机器装了哪些包、谁在用）
    "data/plugin_trash/*",       # 删除插件时移进来的插件目录
    "data/pip_mirror.json",      # PyPI 源测速结果（每台机器的速度不一样，不能覆盖）
    "config/qqbot.yaml",
    "tools/private_key.pem",
    "plugins/quiz_system/questions.json",
    "plugins/*/data/*",          # 插件 data/ 下一切（含嵌套的 cache/、wordcloud_picture/）
    "data/browsers/*",           # 「下载浏览器核心」装的浏览器内核（一百多兆，绝不删）
    "data/tmp/*",                # 渲染器运行时临时产物（Playwright 的 artifacts）
    "data/mc/*",                 # mc_console 核心数据（mc_core.db、模板包）
    "data/migrations.json",      # 已执行的版本迁移记录
]
# 上面 glob 的例外：静态只读、跟着仓库走的一言库（* 会跨 / 匹配，所以要显式放行）
RUNTIME_KEEP = {
    "plugins/qq_hitokoto/data/hitokoto_all.json",
    "plugins/qq_wordcloud/data/hitokoto_all.json",
}

# --- 只对「删除」生效的保护名单 ---
#
# plugins/ 曾经是仓库跟踪的（85 个文件），后来整体改成「插件不进 git」。升级到
# 那个版本时，工作区里的 .deploy_manifest.json 还是按旧跟踪集记的、全是插件文件，
# 而新归档里没有它们 —— 没有这份名单，第二步删除会把服务器上的插件代码全部清空
# （data/ 有 RUNTIME_PATTERNS 兜着，代码没有）。
#
# 注意：**不能**塞进 RUNTIME_PATTERNS。那份名单还负责「解压归档时筛掉不写」，
# 塞进去等于以后连插件都不部署了；这里只需要「删的时候跳过」。
NO_DELETE_PATTERNS = [
    "plugins/*",
]


def is_no_delete(rel: str) -> bool:
    """删除步骤专用：这些路径即使上次部署过、这次归档里没有，也不删。"""
    return any(fnmatch.fnmatch(rel, pat) for pat in NO_DELETE_PATTERNS)


def is_ignored(rel: str) -> bool:
    """rel 是归档内 / 工作区内的相对路径，用 / 分隔"""
    if rel in RUNTIME_KEEP:
        return False
    parts = rel.split("/")
    if any(p in IGNORE_DIRS for p in parts):
        return True
    if parts[-1] in IGNORE_FILES:
        return True
    if any(parts[-1].endswith(s) for s in IGNORE_SUFFIXES):
        return True
    if any(fnmatch.fnmatch(rel, pat) for pat in RUNTIME_PATTERNS):
        return True
    return False


def log(level: str, msg: str) -> None:
    print(f"[{level}] {msg}", flush=True)


# ======================================================================
# 版本迁移
# ======================================================================

_PANEL_BLOCK_RE = re.compile(r"^panel:[ \t]*\n((?:[ \t]+.*(?:\n|$))*)", re.MULTILINE)
_VERSION_RE = re.compile(r"^[ \t]*version[ \t]*:[ \t]*[\"']?([^\"'\s#]+)",
                         re.MULTILINE)


def read_panel_version(workspace: Path) -> str | None:
    """从工作区 config/config.yaml 读 panel.version（正则解析，不依赖 PyYAML）。

    读不到（文件不存在、没有 panel 段、值不像版本号）返回 None。
    """
    path = workspace / "config" / "config.yaml"
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except Exception as e:
        log("WARN", f"读不到 {path}: {e}")
        return None
    block = _PANEL_BLOCK_RE.search(text)
    scope = block.group(1) if block else text
    m = _VERSION_RE.search(scope)
    if not m:
        return None
    version = m.group(1).strip()
    return version if re.fullmatch(r"\d+(?:\.\d+)*", version) else None


def version_key(version: str) -> tuple[int, ...]:
    """语义版本比较用的键：3.9.0 -> (3, 9, 0)，缺位补 0。"""
    nums = [int(p) for p in re.findall(r"\d+", str(version))]
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)


def migrations_dir(workspace: Path) -> Path:
    """迁移脚本目录：优先工作区，其次 update.py 自己所在目录。"""
    local = workspace / MIGRATIONS_DIR
    if local.is_dir():
        return local
    return Path(__file__).resolve().parent / MIGRATIONS_DIR


def list_migrations(workspace: Path) -> list[tuple[str, Path]]:
    """列出 <版本>.py 迁移脚本，按语义版本升序。"""
    root = migrations_dir(workspace)
    if not root.is_dir():
        return []
    found: list[tuple[str, Path]] = []
    for p in root.iterdir():
        if not p.is_file() or p.suffix != ".py":
            continue
        m = re.fullmatch(r"(\d+(?:\.\d+)*)", p.stem)
        if not m:
            continue
        found.append((m.group(1), p))
    found.sort(key=lambda item: version_key(item[0]))
    return found


def load_migration_state(workspace: Path) -> list[str]:
    path = workspace / MIGRATION_STATE
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        applied = data.get("applied", [])
        return [str(v) for v in applied]
    except Exception as e:
        log("WARN", f"迁移记录读不出来（当作还没执行过）: {e}")
        return []


def save_migration_state(workspace: Path, applied: list[str]) -> None:
    """原子写入 data/migrations.json（临时文件 + os.replace）。"""
    path = workspace / MIGRATION_STATE
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"applied": list(applied)}
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    os.replace(tmp, path)


def _run_one_migration(version: str, script: Path, ctx) -> None:
    """用 importlib 加载脚本并调用 run(ctx)。"""
    module_name = f"windmoon_migration_{version.replace('.', '_')}"
    spec = importlib.util.spec_from_file_location(module_name, str(script))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载迁移脚本: {script}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    entry = getattr(module, "run", None)
    if not callable(entry):
        raise RuntimeError(f"迁移脚本缺少可调用的 run(ctx): {script}")
    entry(ctx)


def pending_migrations(workspace: Path, new_version: str,
                       old_version: str = "0.0.0",
                       applied: list[str] | None = None) -> list[tuple[str, Path]]:
    """尚未记录、且版本落在 (old_version, new_version] 的迁移脚本。

    `applied` 传调用方已经读过的迁移记录（data/migrations.json），省得同一份文件
    在一次更新里被反复解析；不传（None）时才自己 load_migration_state。
    """
    if applied is None:
        applied = load_migration_state(workspace)
    old_key = version_key(old_version)
    new_key = version_key(new_version)
    applied_set = set(applied)
    return [(v, p) for v, p in list_migrations(workspace)
            if old_key < version_key(v) <= new_key and v not in applied_set]


def run_migrations(workspace: Path, old_version: str, new_version: str,
                   applied: list[str] | None = None) -> bool:
    """执行 old_version < v <= new_version 且尚未记录的迁移脚本。

    `applied` 传调用方已读过的迁移记录（见 pending_migrations 同名参数），
    不传时自己读。
    失败时打印 ERROR、不写入 applied、不再执行后续脚本，返回 False。
    """
    if version_key(old_version) >= version_key(new_version):
        log("INFO", f"版本未跨越（{old_version} -> {new_version}），不执行迁移。")
        return True

    if applied is None:
        applied = load_migration_state(workspace)
    pending = pending_migrations(workspace, new_version, old_version, applied=applied)

    if not pending:
        log("INFO", f"没有待执行的迁移（{old_version} -> {new_version}）。")
        return True

    data_dir = workspace / "data"
    for version, script in pending:
        log("INFO", f"执行迁移 {version}: {script}")
        ctx = types.SimpleNamespace(
            workspace=workspace,
            old_version=old_version,
            new_version=new_version,
            data_dir=data_dir,
            log=log,
        )
        try:
            _run_one_migration(version, script, ctx)
        except Exception as e:
            log("ERROR", f"迁移 {version} 失败: {type(e).__name__}: {e}")
            for line in traceback.format_exc().rstrip().splitlines():
                log("ERROR", line)
            log("ERROR", "后续迁移已停止；文件同步本身已完成。")
            log("ERROR", "修好后在面板根目录重跑迁移: python update.py --migrate-only")
            return False
        applied.append(version)
        try:
            save_migration_state(workspace, applied)
        except Exception as e:
            log("ERROR", f"迁移 {version} 已执行，但写入 {MIGRATION_STATE} 失败: {e}")
            log("ERROR", "后续迁移已停止，请检查 data/ 目录的写入权限。")
            return False
        log("OK", f"迁移 {version} 完成")
    return True


def run_migrate_only(workspace: Path) -> int:
    """--migrate-only：不下载、不覆盖文件，只按当前版本执行待迁移脚本。"""
    if not workspace.is_dir():
        log("FATAL", f"工作区不存在: {workspace}")
        return 1
    version = read_panel_version(workspace)
    if version is None:
        log("WARN", "读不到 config/config.yaml 里的 panel.version，"
                    "无法确定要执行哪些迁移。")
        return 1
    log("INFO", f"--migrate-only：当前版本 {version}，"
                "执行所有尚未记录的迁移脚本（不下载、不覆盖文件）。")
    if not run_migrations(workspace, "0.0.0", version):
        log("ERROR", "迁移失败（退出码 2）。修好后可再次运行 --migrate-only。")
        return 2
    return 0


class Updater:
    def __init__(self, workspace: Path, gitea_url: str, owner: str, repo: str,
                 branch: str, token: str | None):
        self.workspace = workspace
        self.gitea_url = gitea_url.rstrip("/")
        self.owner = owner
        self.repo = repo
        self.branch = branch
        self.token = token
        self.headers = {"User-Agent": "windmoon-panel-updater"}
        if token:
            self.headers["Authorization"] = f"token {token}"

    # ---------------- 下载与解压 ----------------
    def download_archive(self, dest_dir: Path) -> Path:
        url = (f"{self.gitea_url}/api/v1/repos/{self.owner}/{self.repo}"
               f"/archive/{self.branch}.zip")
        log("INFO", f"下载归档: {url}")
        req = urllib.request.Request(url, headers=self.headers)
        zip_path = dest_dir / "archive.zip"
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                zip_path.write_bytes(resp.read())
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="ignore")[:200]
            raise RuntimeError(
                f"下载失败 [{e.code}]。404=仓库/分支名不对或仓库已转私有但没带令牌；"
                f"401/403=令牌无效或没权限。{body}")
        except Exception as e:
            raise RuntimeError(f"下载异常: {e}")
        return zip_path

    def extract_archive(self, zip_path: Path, dest_dir: Path) -> Path:
        """解压并返回归档内容的根目录（Gitea 会套一层 <repo>-<branch>/）"""
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(dest_dir)
        entries = [e for e in dest_dir.iterdir() if e.is_dir()]
        if len(entries) == 1:
            return entries[0]
        return dest_dir

    # ---------------- 清单 ----------------
    def read_manifest(self) -> list[str]:
        path = self.workspace / MANIFEST_NAME
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return [str(p) for p in data.get("files", [])]
        except Exception as e:
            log("WARN", f"清单读不出来（当作首次部署）: {e}")
            return []

    def write_manifest(self, files: list[str]) -> None:
        payload = {
            "repo": f"{self.owner}/{self.repo}",
            "branch": self.branch,
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "files": sorted(files),
        }
        path = self.workspace / MANIFEST_NAME
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        os.replace(tmp, path)

    # ---------------- 主流程 ----------------
    def run(self, migrate: bool = True) -> int:
        if not self.workspace.is_dir():
            log("FATAL", f"工作区不存在: {self.workspace}")
            return 1

        # 同步前的版本：跨版本才需要跑迁移
        old_version = None
        if migrate:
            old_version = read_panel_version(self.workspace)
            if old_version is None:
                log("WARN", "同步前读不到 config/config.yaml 里的 panel.version，"
                            "本次跳过版本迁移。")
            else:
                log("INFO", f"同步前版本: {old_version}")

        sync_code = 0
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            zip_path = self.download_archive(tmp_path)
            root = self.extract_archive(zip_path, tmp_path)

            # 收集归档里的文件（相对 root）
            new_files: dict[str, Path] = {}
            for p in root.rglob("*"):
                if not p.is_file():
                    continue
                rel = p.relative_to(root).as_posix()
                if is_ignored(rel):
                    continue
                new_files[rel] = p

            if not new_files:
                log("FATAL", "归档里一个可部署文件都没有，八成是解压或路径不对，中止。")
                return 1

            old_files = set(self.read_manifest())
            new_set = set(new_files)

            log("INFO", f"归档可部署文件: {len(new_set)} 个，上次部署记录: {len(old_files)} 个")

            backup_dir = self.workspace / "_backup" / time.strftime("%Y%m%d-%H%M%S")
            stats = {"写": 0, "删": 0, "没变": 0, "失败": 0}

            # 1) 写入归档里的文件
            for rel, src in sorted(new_files.items()):
                dest = self.workspace / rel
                try:
                    src_bytes = src.read_bytes()
                    if dest.exists() and dest.read_bytes() == src_bytes:
                        stats["没变"] += 1
                        continue
                    if dest.exists():
                        self._backup(backup_dir, rel, dest)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    tmp_dest = dest.with_name(dest.name + ".tmp-update")
                    tmp_dest.write_bytes(src_bytes)
                    os.replace(tmp_dest, dest)
                    stats["写"] += 1
                except PermissionError:
                    stats["失败"] += 1
                    log("WARN", f"写不进去（文件被占用？）: {rel}")
                except Exception as e:
                    stats["失败"] += 1
                    log("WARN", f"写入失败 {rel}: {e}")

            # 2) 删除上次部署过、这次归档里没有的文件
            for rel in sorted(old_files - new_set):
                if is_ignored(rel) or is_no_delete(rel):
                    continue
                dest = self.workspace / rel
                if not dest.exists():
                    continue
                try:
                    self._backup(backup_dir, rel, dest)
                    dest.unlink()
                    stats["删"] += 1
                except Exception as e:
                    stats["失败"] += 1
                    log("WARN", f"删除失败 {rel}: {e}")

            # 3) 清掉因删除而空掉的多余目录（不动工作区里本来就存在的空目录外的东西）
            for rel in sorted(old_files - new_set):
                d = (self.workspace / rel).parent
                while d != self.workspace:
                    try:
                        if d.is_dir() and not any(d.iterdir()):
                            d.rmdir()
                        else:
                            break
                    except Exception:
                        break
                    d = d.parent

            self.write_manifest(sorted(new_set))

            log("OK", f"写入 {stats['写']} / 删除 {stats['删']} / 未变 {stats['没变']}"
                     + (f" / 失败 {stats['失败']}" if stats["失败"] else ""))
            if stats["写"] or stats["删"]:
                log("INFO", f"旧文件备份在: {backup_dir}")
            if stats["失败"]:
                log("WARN", "有文件没写成功，多半是面板正在运行占着文件。"
                           "停掉实例再更新一次即可。")
                sync_code = 2

        # ------- 文件同步结束，按需执行版本迁移 -------
        if not migrate:
            log("INFO", "--no-migrate：只同步文件，不执行版本迁移。")
            return sync_code
        if old_version is None:
            return sync_code

        new_version = read_panel_version(self.workspace)
        if new_version is None:
            log("WARN", "同步后读不到 config/config.yaml 里的 panel.version，"
                        "跳过版本迁移。")
            return sync_code

        # 迁移记录只读这一遍，往下传给 pending_migrations / run_migrations 用
        applied = load_migration_state(self.workspace)
        if version_key(old_version) == version_key(new_version):
            # 版本没变、却有迁移没跑过：典型情况是上一版 update.py 还没有迁移机制
            # （3.8.1 跑的是老脚本，只同步文件），补跑一遍免得用户卡在「数据没搬」。
            pending = pending_migrations(self.workspace, new_version, applied=applied)
            if not pending:
                log("INFO", f"版本未变化（{new_version}），没有待执行的迁移。")
                return sync_code
            log("WARN", f"版本未变化（{new_version}），但有 {len(pending)} 个迁移尚未"
                        f"执行（{'、'.join(v for v, _ in pending)}），现在补跑。")
            migrate_from = "0.0.0"
        else:
            log("INFO", f"版本变化: {old_version} -> {new_version}，检查待执行迁移。")
            migrate_from = old_version

        if sync_code != 0:
            log("WARN", "文件同步有失败项（见上面的警告）；仍继续执行迁移，"
                        "迁移只碰 data/，不受影响。")
        if not run_migrations(self.workspace, migrate_from, new_version, applied=applied):
            log("ERROR", "文件更新已成功，但版本迁移失败（退出码 2）。")
            log("ERROR", "修好上面报错的问题后，在面板根目录重跑迁移即可: "
                         "python update.py --migrate-only")
            return 2
        return sync_code

    def _backup(self, backup_dir: Path, rel: str, dest: Path) -> None:
        target = backup_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(dest, target)


def resolve_token(args, workspace: Path) -> str | None:
    if args.token:
        return args.token.strip()
    env = os.environ.get("WINDMOON_GITEA_TOKEN")
    if env:
        return env.strip()
    token_file = workspace / "deploy.token"
    if token_file.exists():
        content = token_file.read_text(encoding="utf-8").strip()
        if content:
            return content
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Windmoon Panel 整仓更新工具")
    parser.add_argument("workspace", nargs="?",
                        default=str(Path(__file__).resolve().parent),
                        help="面板工作区目录（默认：update.py 所在目录）")
    parser.add_argument("--gitea-url", default="http://jy.jiuyuecat.top:30000",
                        help="Gitea 地址")
    parser.add_argument("--owner", default="jiuyuecat", help="仓库属主")
    parser.add_argument("--repo", default="windmoon_panel", help="仓库名")
    parser.add_argument("--branch", default="main", help="分支名")
    parser.add_argument("--token", default=None, help="Gitea 访问令牌（私有仓库必需）")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--no-migrate", action="store_true",
                      help="只同步文件，不执行版本迁移")
    mode.add_argument("--migrate-only", action="store_true",
                      help="不下载不覆盖，只执行当前版本下尚未记录的迁移")
    args = parser.parse_args()

    workspace = Path(args.workspace).resolve()
    if args.migrate_only:
        try:
            return run_migrate_only(workspace)
        except Exception as e:
            log("FATAL", str(e))
            return 1

    token = resolve_token(args, workspace)
    if not token:
        log("INFO", "没有提供令牌，按公开仓库拉取。")

    updater = Updater(workspace, args.gitea_url, args.owner, args.repo,
                      args.branch, token)
    try:
        return updater.run(migrate=not args.no_migrate)
    except Exception as e:
        log("FATAL", str(e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
