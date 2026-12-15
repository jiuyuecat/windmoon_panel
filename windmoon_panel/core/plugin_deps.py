#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
插件 pip 依赖管理

每个插件可以在自己目录下放 requirements.txt。插件加载前调用 ensure_sync()：
  · 缺包 / 版本不满足 → 先给几个国内 PyPI 源测速，从最快的开始装进面板自己的
    .venv，装失败自动换下一个源；
  · 装之前先 pip --dry-run --report 预检：会改动面板核心依赖、或别的插件
    已经拥有的包 → 直接拒绝并说明原因，绝不动手；
  · 装完把「这次真正新装/升级的包」（含传递依赖）记到 data/plugin_deps.json，
    记的是差集，所以 numpy、matplotlib 这种 pip 顺带装的也能追踪到；
  · 删除插件时只摘掉归属，不自动删包；清理走手动预览（cleanup_preview），
    面板核心包、安装前就存在的包、还有别的包依赖它的，都不给删。

依赖检查和清理规则都只依赖标准库 + packaging，不 import 任何第三方运行时。
"""

import importlib.metadata as metadata
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

# requirements 行解析与默认源都来自 bootstrap —— 它只用标准库，不会把第三方包
# 带进任何 import 链（bootstrap 本身是新机器自举的入口，见 core/bootstrap.py）。
from .bootstrap import DEFAULT_INDEX, parse_requirements_lines, requirement_name

try:
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name
except Exception:  # pragma: no cover - packaging 应该由面板 requirements 保证
    Requirement = None

    def canonicalize_name(name: str) -> str:
        return str(name).lower().replace("_", "-").replace(".", "-")


MANIFEST_NAME = "plugin_deps.json"
# 这几个是 Python 环境自身的工具，任何插件都不许通过依赖安装去动它们
PROTECTED_NAMES = {"pip", "setuptools", "wheel"}


def _load_pip_mirrors():
    """返回 core/pip_mirrors 模块（保留这个薄封装，方便测试时替换）。

    以前按文件路径加载项目根的 pip_mirrors.py；模块搬进 core/ 后直接相对导入，
    不会再受「从哪个目录启动」影响。
    """
    from . import pip_mirrors
    return pip_mirrors


@dataclass
class DepCheck:
    ok: bool = True
    needs_install: bool = False
    problems: List[str] = field(default_factory=list)


@dataclass
class DepResult:
    ok: bool
    message: str = ""
    installed: List[str] = field(default_factory=list)


class PluginDepManager:
    """线程安全：manifest 用 RLock；真正跑 pip 用单独的 install lock，同一时刻只有一个。"""

    def __init__(self, root_dir: str, plugin_dir: str, log=None,
                 index_url: str = DEFAULT_INDEX):
        self.root = Path(root_dir).resolve()
        plugin_path = Path(plugin_dir)
        self.plugin_dir = plugin_path if plugin_path.is_absolute() else self.root / plugin_path
        self.log = log
        self.index_url = (os.environ.get("WINDMOON_PIP_INDEX") or index_url).strip()
        self.data_dir = self.root / "data"
        self.manifest_path = self.data_dir / MANIFEST_NAME
        self._lock = threading.RLock()
        self._install_lock = threading.Lock()
        self._states: Dict[str, dict] = {}
        self._state_lock = threading.Lock()
        self._index_lock = threading.Lock()
        self._indexes_cache: Optional[List[dict]] = None
        self._manifest = self._load_manifest()
        self._core_names = self._read_core_names()

    # ------------------------------------------------------------------
    # 对外：检查 / 同步安装 / 后台安装 / 状态
    # ------------------------------------------------------------------

    def requirements_path(self, plugin_dir_name: str) -> Path:
        return self.plugin_dir / plugin_dir_name / "requirements.txt"

    def read_requirements(self, plugin_dir_name: str) -> List[str]:
        path = self.requirements_path(plugin_dir_name)
        if not path.is_file():
            return []
        return parse_requirements_lines(path.read_text(encoding="utf-8"))

    def check(self, plugin_dir_name: str) -> DepCheck:
        """只做本地检查，不联网。"""
        path = self.requirements_path(plugin_dir_name)
        if not path.is_file():
            return DepCheck(ok=True)
        return self._check_reqs(self._parse_requirements(path))

    def _check_reqs(self, reqs: List[Requirement]) -> DepCheck:
        """对已解析好的 requirement 列表做本地检查（check() 的实现体）。

        拆出来是为了复用解析结果：ensure_sync 一次调用里要查两遍（进安装锁
        前后各一次），requirements 文件读盘解析一次就够，重复的只是已装版本核对。
        """
        problems = []
        for req in reqs:
            try:
                installed = metadata.version(req.name)
            except metadata.PackageNotFoundError:
                problems.append(f"缺少 {req}")
                continue
            if req.specifier and not req.specifier.contains(installed, prereleases=True):
                problems.append(f"{req.name} 已装 {installed}，要求 {req.specifier}")
        return DepCheck(ok=not problems, needs_install=bool(problems), problems=problems)

    def _indexes(self) -> List[dict]:
        """按测速结果排好序的源列表（最快在前），进程内只算一次。

        测速结果本身由 pip_mirrors 缓存 12 小时，所以同一台机器一天只测一次。
        """
        with self._index_lock:
            if self._indexes_cache is not None:
                return self._indexes_cache
            try:
                ranked = _load_pip_mirrors().rank_indexes(
                    self.root, log=lambda s: self._say_global(s))
            except Exception as e:
                if self.log:
                    self.log.warning(f"[插件依赖] 源测速失败，用默认源: {e}")
                ranked = [{"name": "默认源", "url": self.index_url}]
            # env 指定源由 pip_mirrors.rank_indexes 统一处理
            self._indexes_cache = ranked
            return ranked

    def _say_global(self, line: str) -> None:
        """测速日志没有具体插件归属，写面板日志。"""
        if self.log:
            self.log.info(f"[插件依赖] {line}")

    def ensure_sync(self, plugin_dir_name: str) -> DepResult:
        """同步确保依赖就绪。启动阶段/后台线程里调用。"""
        path = self.requirements_path(plugin_dir_name)
        if not path.is_file():
            return DepResult(ok=True)

        reqs = self._parse_requirements(path)
        check = self._check_reqs(reqs)
        if not check.needs_install:
            # 依赖已满足也要登记归属：插件 B 复用插件 A 装的包时，A 被删不能把 B 的包带走
            self._claim_requirements(plugin_dir_name, reqs)
            return DepResult(ok=True)

        self._say(plugin_dir_name, "检查到缺包：" + "；".join(check.problems))

        with self._install_lock:
            # 拿到锁后重新检查，避免两个线程同时判断缺包（复用上面解析好的 reqs：
            # 防并发要重查的是已装版本，requirements 文件本身不会变）
            check = self._check_reqs(reqs)
            if not check.needs_install:
                self._claim_requirements(plugin_dir_name, reqs)
                return DepResult(ok=True)

            # 预检和安装必须用同一个源，否则「预检通过、安装时版本又变了」。
            # 所以先定源，再拿这个源做预检；装失败才换下一个源重来。
            last_error = ""
            # 快照要在所有尝试之前拍：万一第一个源装了一半才失败，换源补装的部分
            # 也得算进「这次新装的」，否则记账会漏。
            before = self._snapshot()
            for item in self._indexes():
                index = item["url"]
                label = item.get("name") or index
                speed = f"（{item['mbps']} MB/s）" if item.get("mbps") else ""

                conflicts = self._preflight(plugin_dir_name, path, index)
                if conflicts["conflicts"]:
                    msg = "依赖冲突，拒绝安装：" + "；".join(conflicts["conflicts"])
                    self._say(plugin_dir_name, msg)
                    return DepResult(ok=False, message=msg)
                if conflicts["error"]:
                    # 预检没跑通（多半是这个源连不上），换下一个源，别误报成依赖冲突
                    last_error = f"{label}：{conflicts['error']}"
                    self._say(plugin_dir_name, f"{label} 预检失败，换下一个源…")
                    continue

                self._say(plugin_dir_name, f"开始安装（{label}{speed}）…")
                code, output = self._run_pip(plugin_dir_name, [
                    str(sys.executable), "-X", "utf8", "-m", "pip", "install", "-r", str(path),
                    "-i", index, "--disable-pip-version-check", "--no-cache-dir",
                ])
                if code != 0:
                    tail = " | ".join(output[-4:]) if output else f"pip 退出码 {code}"
                    last_error = f"{label}：{tail}"
                    self._say(plugin_dir_name, f"{label} 安装失败，换下一个源…")
                    continue

                after = self._snapshot()
                installed = self._record_install(plugin_dir_name, before, after)
                self._claim_requirements(plugin_dir_name, reqs)
                self._say(plugin_dir_name, "依赖安装完成" +
                          (f"：{', '.join(installed)}" if installed else ""))
                return DepResult(ok=True, message="依赖安装完成", installed=installed)

            msg = f"依赖安装失败：所有源都试过了。最后一次：{last_error}"
            self._say(plugin_dir_name, msg)
            return DepResult(ok=False, message=msg)

    def start_install(self, plugin_dir_name: str, on_done: Optional[Callable] = None) -> dict:
        """后台线程安装。返回当前状态；装完调用 on_done(DepResult)。"""
        with self._state_lock:
            state = self._states.get(plugin_dir_name)
            if state and state.get("state") == "running":
                return dict(state)
            self._states[plugin_dir_name] = {
                "state": "running", "message": "准备安装依赖…", "logs": [],
                "started_at": int(time.time()), "finished_at": 0, "error": "",
            }

        def _run():
            try:
                result = self.ensure_sync(plugin_dir_name)
            except Exception as e:  # 不让后台线程炸掉整个进程
                result = DepResult(ok=False, message=f"依赖安装异常：{type(e).__name__}: {e}")
                self._say(plugin_dir_name, result.message)
            with self._state_lock:
                st = self._states.setdefault(plugin_dir_name, {})
                st["state"] = "done" if result.ok else "failed"
                st["message"] = result.message or ("依赖已就绪" if result.ok else "依赖安装失败")
                st["error"] = "" if result.ok else result.message
                st["finished_at"] = int(time.time())
            if on_done:
                try:
                    on_done(result)
                except Exception as e:
                    if self.log:
                        self.log.error(f"[插件依赖] {plugin_dir_name} 安装完成回调失败: {e}")

        threading.Thread(target=_run, name=f"wm-plugin-deps-{plugin_dir_name}",
                         daemon=True).start()
        return self.status(plugin_dir_name)

    def status(self, plugin_dir_name: str) -> dict:
        with self._state_lock:
            st = self._states.get(plugin_dir_name)
            if not st:
                return {"state": "idle", "message": "", "logs": [],
                        "started_at": 0, "finished_at": 0, "error": ""}
            out = dict(st)
            out["logs"] = list(st.get("logs", []))
            return out

    # ------------------------------------------------------------------
    # 对外：删除插件后的归属摘除 / 清理
    # ------------------------------------------------------------------

    def release_plugin(self, plugin_dir_name: str) -> None:
        """插件被删除：从所有包的 owner 列表里摘掉它，包本身留着等手动清理。"""
        with self._lock:
            changed = False
            for key, entry in self._manifest["packages"].items():
                owners = entry.get("plugins", [])
                if plugin_dir_name in owners:
                    entry["plugins"] = [p for p in owners if p != plugin_dir_name]
                    changed = True
            if changed:
                self._save_manifest()

    def cleanup_preview(self) -> dict:
        """列出所有「无主」包，分为可删 / 不可删（带原因）。"""
        return self._preview(self._reverse_map())

    def _preview(self, reverse: Dict[str, List[str]]) -> dict:
        """清理预览实现体。`reverse` 是本轮共享的反向依赖映射（见 _reverse_map）。"""
        with self._lock:
            entries = dict(self._manifest["packages"])
        orphans = {k: v for k, v in entries.items() if not v.get("plugins")}
        deletable = []
        blocked = []
        orphan_keys = set(orphans)
        for key, entry in sorted(orphans.items()):
            display = entry.get("name") or key
            reason = ""
            if key in self._core_names or key in PROTECTED_NAMES:
                reason = "面板核心依赖"
            elif entry.get("preexisting"):
                reason = "安装插件前就已存在（不是插件装的）"
            else:
                # 谁还在用它：非无主包用的是硬阻塞；同样无主的包是「要删就得一起勾」
                users = self._users_from_map(key, reverse, ignore={key})
                hard = [u for u in users if canonicalize_name(u) not in orphan_keys]
                if hard:
                    reason = "还被依赖：" + "、".join(hard[:5]) + ("…" if len(hard) > 5 else "")
            item = {"name": display, "key": key, "version": entry.get("version", "")}
            if reason:
                item["reason"] = reason
                blocked.append(item)
            else:
                same = [u for u in users if canonicalize_name(u) in orphan_keys]
                if same:
                    item["note"] = "同为无主包：" + "、".join(same[:5]) + "（要删就一起勾选）"
                deletable.append(item)
        return {"deletable": deletable, "blocked": blocked}

    def cleanup(self, packages: List[str]) -> dict:
        """
        卸载确认过的无主包。只允许 cleanup_preview 里 deletable 的，
        并且按**本次勾选**再算一遍依赖：另一个同样无主的包还在用它 → 不给删
        （它没被勾上就说明用户没打算一起删）。"""
        wanted = {canonicalize_name(p) for p in packages if p}
        # 整个调用只扫一遍环境建一次反向映射：预览、拿锁后复检、逐包核对共用。
        # 复检要防的是「清单（归属）在这期间变了」，那个由 _preview 每次现读
        # manifest 保证；环境快照复用一份反而比原来逐包各扫各的更一致。
        reverse = self._reverse_map()
        preview = self._preview(reverse)
        allowed = {item["key"]: item for item in preview["deletable"]}
        targets = [allowed[k] for k in wanted if k in allowed]
        if not targets:
            return {"ok": False, "message": "没有可安全删除的包", "removed": [], "skipped": []}

        with self._install_lock:
            # 拿到锁后重新确认，防止预览之后状态变了
            preview2 = self._preview(reverse)
            allowed2 = {item["key"]: item for item in preview2["deletable"]}
            targets = [t for t in targets if t["key"] in allowed2]
            if not targets:
                return {"ok": False, "message": "依赖状态已变化，没有可安全删除的包",
                        "removed": [], "skipped": []}

            chosen = {t["key"] for t in targets}
            kept = []
            skipped = []
            for t in targets:
                users = self._users_from_map(t["key"], reverse, ignore=chosen)
                if users:
                    skipped.append(f"{t['name']}（还被 {', '.join(users[:3])} 依赖，"
                                   f"要删就一起勾上）")
                else:
                    kept.append(t)
            if not kept:
                return {"ok": False, "message": "选中的包都还被依赖：" + "；".join(skipped),
                        "removed": [], "skipped": skipped}

            targets = kept
            names = [t["name"] for t in targets]
            cmd = [sys.executable, "-m", "pip", "uninstall", "-y", *names]
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True,
                                      encoding="utf-8", errors="replace",
                                      timeout=300)
            except Exception as e:
                return {"ok": False, "message": f"卸载失败：{e}", "removed": [], "skipped": skipped}
            if proc.returncode != 0:
                tail = (proc.stdout or proc.stderr or "").strip().splitlines()[-5:]
                return {"ok": False, "message": "卸载失败：" + " | ".join(tail),
                        "removed": [], "skipped": skipped}
            with self._lock:
                for t in targets:
                    self._manifest["packages"].pop(t["key"], None)
                self._save_manifest()
        msg = f"已删除 {len(names)} 个包"
        if skipped:
            msg += "；跳过：" + "；".join(skipped)
        return {"ok": True, "message": msg, "removed": names, "skipped": skipped}

    # ------------------------------------------------------------------
    # 内部：清单 / 需求解析
    # ------------------------------------------------------------------

    def _load_manifest(self) -> dict:
        if self.manifest_path.is_file():
            try:
                data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("packages"), dict):
                    return data
            except Exception as e:
                if self.log:
                    self.log.warning(f"[插件依赖] 读取 {self.manifest_path} 失败，按空清单处理: {e}")
        return {"version": 1, "packages": {}}

    def _save_manifest(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.manifest_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self._manifest, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        os.replace(tmp, self.manifest_path)

    def _read_core_names(self) -> set:
        """面板核心依赖 = 根目录 requirements.txt 里的包名。"""
        names = set(PROTECTED_NAMES)
        path = self.root / "requirements.txt"
        if not path.is_file():
            return names
        for line in parse_requirements_lines(path.read_text(encoding="utf-8")):
            name = requirement_name(line)
            if name:
                names.add(canonicalize_name(name))
        return names

    def _parse_requirements(self, path: Path) -> List[Requirement]:
        if Requirement is None:
            raise RuntimeError("缺少 packaging，无法解析插件依赖")
        out = []
        for line in parse_requirements_lines(path.read_text(encoding="utf-8")):
            try:
                req = Requirement(line)
            except Exception:
                # 写错的 requirement 交给 pip 去报错，这里跳过检查
                continue
            if req.marker is not None and not req.marker.evaluate():
                continue
            out.append(req)
        return out

    # ------------------------------------------------------------------
    # 内部：预检 / 安装 / 记账
    # ------------------------------------------------------------------

    def _preflight(self, plugin_dir_name: str, requirements: Path,
                   index: str) -> dict:
        """pip --dry-run --report 预检。

        返回 {"conflicts": [...], "error": "..."}：
          · conflicts 非空 → 真的会动核心包/别的插件的包，拒绝安装；
          · error 非空     → 预检本身没跑通（源连不上、解析失败），可以换源重试，
                            不能当成依赖冲突。
        """
        report_path = None
        try:
            fd, report_path = tempfile.mkstemp(prefix="wm-pip-report-", suffix=".json")
            os.close(fd)
            cmd = [str(sys.executable), "-X", "utf8", "-m", "pip", "install", "-r", str(requirements),
                   "--dry-run", "--report", report_path,
                   "-i", index, "--disable-pip-version-check", "--no-cache-dir"]
            code, output = self._run_pip(plugin_dir_name, cmd, quiet=True)
            if code != 0:
                tail = " | ".join(output[-4:]) if output else f"pip 退出码 {code}"
                return {"conflicts": [], "error": f"预检失败：{tail}"}
            data = json.loads(Path(report_path).read_text(encoding="utf-8"))
        except Exception as e:
            return {"conflicts": [], "error": f"预检异常：{type(e).__name__}: {e}"}
        finally:
            if report_path:
                try:
                    os.unlink(report_path)
                except OSError:
                    pass

        conflicts = []
        for item in data.get("install", []):
            meta = item.get("metadata") or {}
            name = meta.get("name")
            version = meta.get("version")
            if not name or not version:
                continue
            key = canonicalize_name(name)
            try:
                current = metadata.version(name)
            except metadata.PackageNotFoundError:
                current = None
            if current is None:
                continue  # 新装，放行
            if current == version:
                continue  # 没有变化，放行
            entry = self._manifest["packages"].get(key, {})
            owners = entry.get("plugins", [])
            if key in self._core_names or key in PROTECTED_NAMES:
                conflicts.append(f"{name} 是面板核心依赖（当前 {current}，插件要求 {version}）")
            elif owners and plugin_dir_name not in owners:
                conflicts.append(
                    f"{name} 已被插件 {'、'.join(owners)} 使用（当前 {current}，"
                    f"本插件要求 {version}）")
            elif not owners:
                conflicts.append(
                    f"{name} 是手动安装的，不在依赖记录里（当前 {current}，"
                    f"本插件要求 {version}）")
        return {"conflicts": conflicts, "error": ""}

    def _run_pip(self, plugin_dir_name: str, cmd: List[str], quiet: bool = False):
        output = []
        try:
            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                bufsize=1,
            )
            for line in proc.stdout or []:
                line = line.rstrip()
                if not line:
                    continue
                output.append(line)
                output = output[-200:]
                # pip 的原始行（Collecting / Downloading / Installing build
                # dependencies / 12.6/12.6 MB ...）只收集到 output 供失败诊断，
                # 不再逐行刷到面板日志——ensure_sync 已有「开始安装 / 安装完成 /
                # 换下一个源」的汇总提示。仅错误行保留输出，方便定位失败原因。
                if not quiet and line.lstrip().startswith(
                        ("ERROR:", "Traceback (most recent call last)")):
                    self._say(plugin_dir_name, line)
                    if self.log:
                        self.log.info(f"[插件依赖] {plugin_dir_name}: {line}")
            proc.wait()
            return proc.returncode, output
        except Exception as e:
            output.append(f"{type(e).__name__}: {e}")
            return 1, output

    @staticmethod
    def _snapshot() -> Dict[str, dict]:
        snap = {}
        for dist in metadata.distributions():
            try:
                name = dist.metadata["Name"]
                if name:
                    snap[canonicalize_name(name)] = {"name": name, "version": dist.version}
            except Exception:
                continue
        return snap

    def _record_install(self, plugin_dir_name: str, before: Dict[str, dict],
                        after: Dict[str, dict]) -> List[str]:
        installed = []
        now = int(time.time())
        with self._lock:
            for key, info in after.items():
                version = info["version"]
                old = before.get(key)
                if old is not None and old["version"] == version:
                    continue
                entry = self._manifest["packages"].get(key)
                if entry is None:
                    entry = {"name": info["name"], "plugins": [], "preexisting": False,
                             "installed_at": now}
                    self._manifest["packages"][key] = entry
                entry["name"] = info["name"]
                entry["version"] = version
                entry["preexisting"] = bool(old is not None or entry.get("preexisting"))
                owners = entry.setdefault("plugins", [])
                if plugin_dir_name not in owners:
                    owners.append(plugin_dir_name)
                installed.append(f"{info['name']}=={version}")
            self._save_manifest()
        return installed

    def _claim_requirements(self, plugin_dir_name: str, reqs: List[Requirement]) -> None:
        """即使没装包，也要把「这个插件在用这些包」记下来。"""
        if not reqs:
            return
        changed = False
        with self._lock:
            for req in reqs:
                key = canonicalize_name(req.name)
                # 面板核心依赖永远不可删，没必要进账本；否则清理弹窗里会堆一堆
                # 「面板核心依赖」的灰条，纯噪音。
                if key in self._core_names or key in PROTECTED_NAMES:
                    continue
                try:
                    version = metadata.version(req.name)
                except metadata.PackageNotFoundError:
                    continue
                entry = self._manifest["packages"].get(key)
                if entry is None:
                    entry = {"name": req.name, "version": version,
                             "preexisting": True, "plugins": []}
                    self._manifest["packages"][key] = entry
                    changed = True
                owners = entry.setdefault("plugins", [])
                if plugin_dir_name not in owners:
                    owners.append(plugin_dir_name)
                    changed = True
            if changed:
                self._save_manifest()

    def _reverse_map(self) -> Dict[str, List[str]]:
        """一次遍历已安装环境，构建 {被依赖包名 -> [直接依赖它的包显示名]}。

        以前每查一个包的依赖方都要 metadata.distributions() 全量扫一遍环境，
        无主包一多清理预览就是 O(包数 × 全环境)。这里扫一遍建好映射后整轮复用；
        单次对外调用内把环境当成不变的 —— 和原来每查一次现扫一遍的口径一致。
        """
        users: Dict[str, List[str]] = {}
        for dist in metadata.distributions():
            try:
                name = dist.metadata["Name"]
                if not name:
                    continue
                source = canonicalize_name(name)
                for raw in (dist.requires or []):
                    try:
                        req = Requirement(raw)
                    except Exception:
                        continue
                    if req.marker is not None and not req.marker.evaluate():
                        continue
                    dep = canonicalize_name(req.name)
                    if dep == source:
                        continue
                    users.setdefault(dep, []).append(name)
            except Exception:
                continue
        return {key: sorted(set(names)) for key, names in users.items()}

    @staticmethod
    def _users_from_map(target_key: str, reverse: Dict[str, List[str]],
                        ignore: set) -> List[str]:
        """从反向映射取 target 的依赖方（按 canonical 名排除 ignore），排序去重。"""
        return sorted({name for name in reverse.get(target_key, ())
                       if canonicalize_name(name) not in ignore})

    def _say(self, plugin_dir_name: str, line: str) -> None:
        with self._state_lock:
            st = self._states.setdefault(plugin_dir_name, {
                "state": "idle", "message": "", "logs": [],
                "started_at": 0, "finished_at": 0, "error": "",
            })
            logs = st.setdefault("logs", [])
            logs.append(line)
            del logs[:-100]
            st["message"] = line
