#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Windmoon Panel 整仓更新脚本

用法:
    python update.py <工作区目录> --gitea-url http://jy.jiuyuecat.top:30000
                       [--owner jiuyuecat] [--repo windmoon_panel]
                       [--branch main] [--token <访问令牌>]

干什么：
    从 Gitea 下载整仓 zip 归档，以「仓库里跟踪的文件」为唯一依据同步到工作区 ——
      · 仓库里新增/修改的文件  → 覆盖到工作区
      · 上次部署有、这次归档没了 → 从工作区删掉（上游删了它）
      · 归档里没有的东西（logs/、未跟踪的运行时数据、__pycache__） → 一根手指都不碰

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
import io
import json
import os
import shutil
import sys
import tempfile
import time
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
]
# 上面 glob 的例外：静态只读、跟着仓库走的一言库（* 会跨 / 匹配，所以要显式放行）
RUNTIME_KEEP = {
    "plugins/qq_hitokoto/data/hitokoto_all.json",
    "plugins/qq_wordcloud/data/hitokoto_all.json",
}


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
    def run(self) -> int:
        if not self.workspace.is_dir():
            log("FATAL", f"工作区不存在: {self.workspace}")
            return 1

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
                if is_ignored(rel):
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
                return 2
        return 0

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
    parser.add_argument("workspace", help="面板工作区目录（仓库根所在处）")
    parser.add_argument("--gitea-url", default="http://jy.jiuyuecat.top:30000",
                        help="Gitea 地址")
    parser.add_argument("--owner", default="jiuyuecat", help="仓库属主")
    parser.add_argument("--repo", default="windmoon_panel", help="仓库名")
    parser.add_argument("--branch", default="main", help="分支名")
    parser.add_argument("--token", default=None, help="Gitea 访问令牌（私有仓库必需）")
    args = parser.parse_args()

    workspace = Path(args.workspace).resolve()
    token = resolve_token(args, workspace)
    if not token:
        log("INFO", "没有提供令牌，按公开仓库拉取。")

    updater = Updater(workspace, args.gitea_url, args.owner, args.repo,
                      args.branch, token)
    try:
        return updater.run()
    except Exception as e:
        log("FATAL", str(e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
