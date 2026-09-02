#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gitea 插件自动更新程序
用法: python gitea_plugin_updater.py <plugins_folder> [--gitea-url URL] [--token TOKEN]

auto_git_updata.json 配置示例:
{
    "name": "PluginName",
    "updata_config": false,      // 是否覆盖 config.json（false=保留旧版）
    "ignore_db": true,           // 是否保留本地所有 .db 文件
    "ignore_json": ["data.json", "settings.json"]  // 保留指定的 JSON 文件（true=保留所有json）
}
"""

import argparse
import json
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

import urllib.request
import urllib.error


class GiteaPluginUpdater:
    def __init__(self, gitea_url: str, token: str | None = None):
        self.gitea_url = gitea_url.rstrip("/")
        self.token = token
        self.org_name = "Windmoon_Plugins"
        self.headers = {}
        if token:
            self.headers["Authorization"] = f"token {token}"

    def _api_request(self, endpoint: str) -> dict | list:
        """发送 Gitea API 请求并返回 JSON"""
        url = f"{self.gitea_url}/api/v1{endpoint}"
        req = urllib.request.Request(url, headers=self.headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"API 请求失败 [{e.code}]: {url}\n{e.read().decode('utf-8', errors='ignore')}")
        except Exception as e:
            raise RuntimeError(f"请求异常: {url} -> {e}")

    def _download_file(self, url: str, dest: Path) -> Path:
        """下载文件到指定路径"""
        req = urllib.request.Request(url, headers=self.headers)
        with urllib.request.urlopen(req, timeout=60) as resp:
            dest.write_bytes(resp.read())
        return dest

    def get_org_repos(self) -> list[dict]:
        """获取组织下的所有仓库"""
        repos = []
        page = 1
        while True:
            chunk = self._api_request(f"/orgs/{self.org_name}/repos?page={page}&limit=50")
            if not chunk:
                break
            repos.extend(chunk)
            if len(chunk) < 50:
                break
            page += 1
        return repos

    def fetch_repo_archive(self, repo_name: str, default_branch: str, dest_dir: Path) -> Path:
        """下载仓库 zip 归档到临时目录"""
        url = f"{self.gitea_url}/api/v1/repos/{self.org_name}/{repo_name}/archive/{default_branch}.zip"
        zip_path = dest_dir / f"{repo_name}.zip"
        self._download_file(url, zip_path)
        return zip_path

    def extract_archive(self, zip_path: Path, extract_to: Path) -> Path:
        """解压 zip，返回解压后的根目录（Gitea 会生成一个嵌套文件夹）"""
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(extract_to)

        entries = [e for e in extract_to.iterdir() if e.is_dir()]
        if len(entries) == 1:
            return entries[0]
        return extract_to

    def read_update_config(self, repo_dir: Path) -> dict:
        """读取仓库中的 auto_git_updata.json"""
        config_path = repo_dir / "auto_git_updata.json"
        if not config_path.exists():
            raise FileNotFoundError(f"仓库中缺少 auto_git_updata.json")

        with open(config_path, "r", encoding="utf-8") as f:
            return json.load(f)

    def _collect_files_to_preserve(self, target_dir: Path, config: dict) -> dict[Path, bytes]:
        """
        根据配置收集需要保留的本地文件
        返回: {相对路径: 文件内容}
        """
        preserved = {}
        if not target_dir.exists():
            return preserved

        ignore_db = config.get("ignore_db", False)
        ignore_json = config.get("ignore_json", False)
        updata_config = config.get("updata_config", True)

        # 1. 处理 .db 文件
        if ignore_db:
            for db_file in target_dir.rglob("*.db"):
                rel = db_file.relative_to(target_dir)
                preserved[rel] = db_file.read_bytes()

        # 2. 处理 JSON 文件
        if ignore_json is True:
            # 保留所有 JSON 文件
            for json_file in target_dir.rglob("*.json"):
                rel = json_file.relative_to(target_dir)
                # 如果 updata_config=false，config.json 已由专门逻辑处理，这里跳过避免重复
                if not updata_config and rel.name == "config.json":
                    continue
                preserved[rel] = json_file.read_bytes()
        elif isinstance(ignore_json, list):
            # 保留指定名称的 JSON 文件（支持任意层级匹配）
            for json_file in target_dir.rglob("*.json"):
                rel = json_file.relative_to(target_dir)
                if rel.name in ignore_json:
                    if not updata_config and rel.name == "config.json":
                        continue
                    preserved[rel] = json_file.read_bytes()

        # 3. 兼容旧版 updata_config=false（保留 config.json）
        if not updata_config:
            config_path = target_dir / "config.json"
            if config_path.exists():
                preserved[Path("config.json")] = config_path.read_bytes()

        return preserved

    def _restore_preserved_files(self, target_dir: Path, preserved: dict[Path, bytes]) -> list[str]:
        """将备份的文件写回目标目录，返回恢复的文件列表"""
        restored = []
        for rel_path, content in preserved.items():
            dest = target_dir / rel_path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content)
            restored.append(str(rel_path))
        return restored

    def update_plugin(self, repo: dict, plugins_folder: Path) -> dict:
        """
        更新单个插件
        返回: {"repo": ..., "name": ..., "status": "success|skipped|error", "detail": ...}
        """
        repo_name = repo["name"]
        default_branch = repo.get("default_branch", "master")
        result = {"repo": repo_name, "name": None, "status": "error", "detail": ""}

        try:
            # 1. 下载并解压
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                zip_path = self.fetch_repo_archive(repo_name, default_branch, tmp_path)
                extracted = self.extract_archive(zip_path, tmp_path)

                # 2. 读取配置
                config = self.read_update_config(extracted)
                plugin_name = config.get("name")

                if not plugin_name:
                    raise ValueError("auto_git_updata.json 中缺少 name 字段")

                result["name"] = plugin_name
                target_dir = plugins_folder / plugin_name

                # 3. 收集需要保留的本地文件
                preserved = self._collect_files_to_preserve(target_dir, config)

                # 4. 清理旧目录并复制新文件
                if target_dir.exists():
                    shutil.rmtree(target_dir)

                shutil.copytree(extracted, target_dir, ignore=shutil.ignore_patterns("auto_git_updata.json"))

                # 5. 恢复保留的文件
                restored = self._restore_preserved_files(target_dir, preserved)

                # 6. 生成详细报告
                details = []
                if restored:
                    details.append(f"保留 {len(restored)} 个文件: {', '.join(restored)}")
                else:
                    details.append("完全覆盖")

                result["detail"] = "; ".join(details)
                result["status"] = "success"

        except Exception as e:
            result["detail"] = str(e)

        return result

    def run(self, plugins_folder: Path) -> list[dict]:
        """执行全部更新流程"""
        if not plugins_folder.exists():
            plugins_folder.mkdir(parents=True, exist_ok=True)

        print(f"[INFO] 正在获取组织 {self.org_name} 的仓库列表...")
        repos = self.get_org_repos()
        print(f"[INFO] 发现 {len(repos)} 个仓库")

        results = []
        for repo in repos:
            print(f"[INFO] 处理: {repo['name']} (branch: {repo.get('default_branch', 'master')}) ...", end=" ")
            res = self.update_plugin(repo, plugins_folder)
            results.append(res)
            print(f"{res['status']} | {res.get('name', '-')} | {res['detail']}")

        return results


def main():
    parser = argparse.ArgumentParser(description="Gitea 插件自动更新工具")
    parser.add_argument("plugins_folder", help="插件存放目录路径")
    parser.add_argument("--gitea-url", default="http://localhost:3000", help="Gitea 地址 (默认: http://localhost:3000)")
    parser.add_argument("--token", default=None, help="Gitea API Token（私有仓库必需）")

    args = parser.parse_args()

    plugins_folder = Path(args.plugins_folder).resolve()
    updater = GiteaPluginUpdater(args.gitea_url, args.token)

    try:
        results = updater.run(plugins_folder)

        success = sum(1 for r in results if r["status"] == "success")
        failed = len(results) - success
        print(f"\n[SUMMARY] 成功: {success}, 失败: {failed}")

        if failed > 0:
            for r in results:
                if r["status"] != "success":
                    print(f"  - {r['repo']}: {r['detail']}")
            sys.exit(1)

    except Exception as e:
        print(f"[FATAL] {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()