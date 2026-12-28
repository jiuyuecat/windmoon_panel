#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Windmoon Panel 整仓更新脚本（唯一更新引擎）

用法:
    python update.py [workspace] [--source gitee|github] [--gitea-url <API 根>]
                       [--owner jiuyuecat] [--repo windmoon_panel] [--branch main]
                       [--no-migrate | --migrate-only | --repair]

**更新源只有 Gitee / GitHub 两个公开仓库**（默认 Gitee）：
    · Gitee  : https://gitee.com/jiuyuecat/windmoon_panel
    · GitHub : https://github.com/jiuyuecat/windmoon_panel
隐私红线：这里只有这两个公开源，不接受自建 Gitea 地址、令牌或任何自定义地址。
本脚本是面板更新的**唯一逻辑实现**：Web 面板端不再自己下载/解压/同步，
直接调用本文件的 UpdateJob / Updater 能力（见 UpdateJob 文档）。

干什么：
    按所选源下载整仓 zip 归档，以「仓库里跟踪的文件」为唯一依据同步到工作区 ——
      · 仓库里新增/修改的文件  → 覆盖到工作区
      · 上次部署有、这次归档没了 → 从工作区删掉（上游删了它）
      · 归档里没有的东西（logs/、未跟踪的运行时数据、__pycache__） → 一根手指都不碰

**仓库布局**：Git 仓库根上移后，面板本体在仓库的 `windmoon_panel/` 子目录，
同级还有 `docs/` 与 `WindmoonBridge/`（不属于面板部署，不往工作区同步）。
归档解压后以 `windmoon_panel/` 为部署根；找不到时退回归档根，兼容旧的
「仓库根就是面板根」的纯面板仓库。Gitee 归档顶层一般是 `windmoon_panel-main/`，
下面才有 `windmoon_panel/`，`panel_root_of()` 会自动认出来。

--repair（只修复、不联网）：
    如果上一次更新误把仓库根当面板根，工作区里会出现 `windmoon_panel/main.py`
    而根目录的 `main.py` 没了。这个模式把 `windmoon_panel/` 里的面板文件合并回
    工作区根（跳过 data/、config/qqbot.yaml、plugins/*/data 等运行时数据），
    把误放的 docs/、WindmoonBridge/、README.md 挪进 _backup/，并清掉错位的清单。
    普通更新在下载前也会自动做这一步。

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

每个源都是「单源贯穿」：检查版本和下载归档都读同一个源，不跨源混用。

两源都是双路下载（HTTP 归档优先，失败走 git clone 兜底）：
    · Gitee  归档: https://gitee.com/jiuyuecat/windmoon_panel/repository/archive/main.zip
              raw: https://gitee.com/jiuyuecat/windmoon_panel/raw/main/windmoon_panel/config/config.yaml
             clone: https://gitee.com/jiuyuecat/windmoon_panel.git
    · GitHub 归档: https://codeload.github.com/jiuyuecat/windmoon_panel/zip/refs/heads/main
              raw: https://raw.githubusercontent.com/jiuyuecat/windmoon_panel/main/windmoon_panel/config/config.yaml
             clone: https://github.com/jiuyuecat/windmoon_panel.git
      匿名 urllib + 非浏览器 UA + 跟随 302 重定向，校验响应魔数 PK 才是 zip；
      若返回登录验证页 HTML / 非 zip，不模拟 JS challenge，改用同源代码仓的
      `git clone --depth 1` 兜底。两路都失败给明确中文错误，绝不静默换源、绝不
      回退到第三个地址。**无令牌、无自建 Gitea 地址**（--gitea-url 参数名保留仅
      为兼容，只写入 Updater.api_root，不参与任何归档/raw/clone URL 构造）。
"""

import argparse
import fnmatch
import importlib.util
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import traceback
import types
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable, Optional

# --- 归档里出现、但绝对不往工作区部署的路径（匹配相对路径的任意一段）---------
# 注意：这里只需要列出「仓库跟踪了但不该部署」的东西。logs/ 之类本来就在
# .gitignore 里、根本不进归档，列在这里只是防御性写法。
IGNORE_DIRS = {"__pycache__", ".git", "_backup", "logs"}
IGNORE_SUFFIXES = {".pyc"}
IGNORE_FILES = {".deploy_manifest.json"}

MANIFEST_NAME = ".deploy_manifest.json"

# --- 源：只允许 Gitee / GitHub 两个公开仓库（默认 Gitee）----------------------
# 隐私红线：这里只有这两个公开源，不接受自建 Gitea 地址、令牌或任何自定义地址。
SOURCES = ("gitee", "github")
DEFAULT_SOURCE = "gitee"

GITEE_API_ROOT = "https://gitee.com/api/v5"
GITEE_BASE = "https://gitee.com/jiuyuecat/windmoon_panel"
GITEE_ARCHIVE = GITEE_BASE + "/repository/archive/{branch}.zip"
GITEE_RAW = ("https://gitee.com/{owner}/{repo}/raw/{branch}"
             "/windmoon_panel/config/config.yaml")
GIT_CLONE_URL = GITEE_BASE + ".git"
GITEE_BOTH_FAIL_ERROR = "Gitee 归档下载受限，请稍后重试或确认本机已安装 git"

# GitHub 公开仓库：用户未指定专用地址，沿用与 Gitee 同名的公开镜像仓库。
# 全部为公开路径常量，不接受任何运行时传入的自定义地址。
GITHUB_API_ROOT = "https://api.github.com"
GITHUB_BASE = "https://github.com/jiuyuecat/windmoon_panel"
GITHUB_ARCHIVE = "https://codeload.github.com/{owner}/{repo}/zip/refs/heads/{branch}"
GITHUB_RAW = ("https://raw.githubusercontent.com/{owner}/{repo}/{branch}"
              "/windmoon_panel/config/config.yaml")
GITHUB_CLONE_URL = "https://github.com/{owner}/{repo}.git"
GITHUB_BOTH_FAIL_ERROR = "GitHub 归档下载受限，请稍后重试或确认本机已安装 git"

USER_AGENT = "windmoon-panel-updater"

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
    "config/layout.yaml",        # 侧边栏布局（每台机器自己调）
    "config/panel.yaml",         # 面板全局设置（仪表盘刷新间隔等）
    "tools/private_key.pem",
    "plugins/quiz_system/questions.json",
    "plugins/*/data/*",          # 插件 data/ 下一切（含嵌套的 cache/、wordcloud_picture/）
    "plugins/*/config.json",     # 插件自己的群号/QQ 号配置，不入库也不覆盖
    "plugins/*/答题记录.xlsx",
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


# --- 内置图片模板种子目录：归档 / git 里有新模板也不随更新拉取 ----------------
# 用户实际在用的模板在 data/mc/templates/（已被 RUNTIME_PATTERNS 的 data/mc/*
# 保护，不用重复处理）。这里只挡面板仓库里的种子目录：不写入、不删除、不进清单。
# 不放进 RUNTIME_PATTERNS —— 那份清单还会用于别的逻辑，塞进去会误伤。
TEMPLATE_SEED_PREFIX = "core/mc/templates/"


def is_template_seed(rel: str) -> bool:
    """rel 是否位于内置图片模板种子目录 core/mc/templates/ 下。"""
    return rel == TEMPLATE_SEED_PREFIX.rstrip("/") or rel.startswith(TEMPLATE_SEED_PREFIX)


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


# --- 源选择：所有 URL 只由上面的公开常量构造，绝不从外部地址派生 ----------
def normalize_source(source: Any) -> str:
    """把 source 收拢到 'gitee' / 'github'；其它值（含任何自建地址）一律 gitee。"""
    s = str(source or "").strip().lower()
    return s if s in SOURCES else DEFAULT_SOURCE


def source_label(source: Any) -> str:
    """中文源名，用于日志与错误提示。"""
    return "GitHub" if normalize_source(source) == "github" else "Gitee"


def api_root_for(source: Any) -> str:
    return GITHUB_API_ROOT if normalize_source(source) == "github" else GITEE_API_ROOT


def archive_url_for(source: Any, owner: str, repo: str, branch: str) -> str:
    if normalize_source(source) == "github":
        return GITHUB_ARCHIVE.format(owner=owner, repo=repo, branch=branch)
    # Gitee 归档是固定公开仓库路径，保持原有 URL 不变。
    return GITEE_ARCHIVE.format(branch=branch)


def raw_url_for(source: Any, owner: str, repo: str, branch: str) -> str:
    if normalize_source(source) == "github":
        return GITHUB_RAW.format(owner=owner, repo=repo, branch=branch)
    return GITEE_RAW.format(owner=owner, repo=repo, branch=branch)


def clone_url_for(source: Any, owner: str, repo: str) -> str:
    if normalize_source(source) == "github":
        return GITHUB_CLONE_URL.format(owner=owner, repo=repo)
    return GIT_CLONE_URL


def both_fail_error_for(source: Any) -> str:
    if normalize_source(source) == "github":
        return GITHUB_BOTH_FAIL_ERROR
    return GITEE_BOTH_FAIL_ERROR


# --- 可注入日志（Web 端可重定向；CLI 仍用 print）--------------------------
def _default_log(level: str, msg: str) -> None:
    print(f"[{level}] {msg}", flush=True)


_LOG_FN: Callable[[str, str], None] = _default_log


def set_log_fn(fn: Optional[Callable[[str, str], None]]) -> None:
    """设置全局日志回调（level, message）。传 None 恢复默认 print。"""
    global _LOG_FN
    _LOG_FN = fn if fn is not None else _default_log


def log(level: str, msg: str) -> None:
    _LOG_FN(level, msg)


# ======================================================================
# 配置模板合并（更新时保留用户已改过的 config/config.yaml）
# ======================================================================
#
# 为什么不依赖 PyYAML：
#   config.yaml 里有大量注释、固定引号风格和排版，loader.py 明确说明不能
#   yaml.safe_dump 整体回写（会把注释冲掉、改掉引号风格）。若走
#   「反序列化 → 合并 → 序列化」，用户加的注释和排版就没了。所以这里做纯文本
#   合并：按「行 + 缩进」识别 mapping 块，只把模板里缺的整段原文追加进去；
#   用户已有的键（标量 / list / 空值 / 映射）一律原样保留。
#
# 规则（old_bytes = 用户现有文件，权威；new_bytes = 归档模板，默认值）：
#   · 模板有、用户没有的键 → 把该键整段（含前置注释）追加到该层末尾；
#   · 两边都有且都是 mapping → 递归补嵌套缺失键；
#   · 用户已有该键 → 原样保留，绝不覆盖 / 删除；
#   · 用户文件里模板没有的键保留，键顺序也保持用户原顺序；
#   · MANAGED_KEYS 里的键（panel.version）是例外：始终强制取模板值，否则
#     同步后读到的还是旧版本，版本迁移与 Web 更新核对都会失效。
#
# 安全退化：遇到块标量 |/>、锚点 &、别名 *、合并键 <<、显式 tag !!、跨行 flow
#   集合等无法可靠解析的写法时，不尝试嵌套合并，只在该顶层键缺失时追加整段，
#   并打一条 WARN —— 宁可少补一个键，也绝不误改用户的值。

CONFIG_REL = "config/config.yaml"

# 用户改过、但每次更新都必须强制跟模板走的键（tuple 表示层级路径）。
MANAGED_KEYS = {("panel", "version")}

def _indent_of(line: str) -> int:
    """行首空白字符数（空格 + tab 都算一格；配置统一用 2 空格缩进）。"""
    return len(line) - len(line.lstrip(' \t'))


def _section_re(section: str) -> re.Pattern:
    """匹配顶层 section 的整段（缩进续行），与版本模块用的面板块正则同构。"""
    return re.compile(r'^' + re.escape(section) + r':[ \t]*\r?\n'
                      r'((?:[ \t]+.*(?:\r?\n|$))*)', re.MULTILINE)


def _extract_scalar(text: str, section: str, key: str) -> Optional[str]:
    """从 text 的 section 段里读 key 的标量 token（含引号），读不到返回 None。"""
    sec = _section_re(section).search(text)
    if not sec:
        return None
    km = re.search(r'^[ \t]*' + re.escape(key) + r'[ \t]*:[ \t]*'
                   r'("[^\"]*"|\'[^\']*\'|[^\s#]+)', sec.group(1), re.MULTILINE)
    return km.group(1) if km else None


def _forced_scalar(text: str, section: str, key: str, value: str) -> str:
    """只替换 section 段里 key 的那一个标量 token，其余字符（含行内注释）不动。"""
    sec = _section_re(section).search(text)
    if not sec:
        return text
    body = sec.group(1)
    km = re.search(r'^([ \t]*' + re.escape(key) + r'[ \t]*:[ \t]*)'
                   r'("[^\"]*"|\'[^\']*\'|[^\s#]+)', body, re.MULTILINE)
    if not km:
        return text
    new_body = body[:km.start(2)] + value + body[km.end(2):]
    return text[:sec.start(1)] + new_body + text[sec.end(1):]


def _parse_level(lines: list, indent: int):
    """把 lines 按给定缩进解析成 (前置行, 块列表, 尾随行)。

    每个块 = {"prefix": 前置注释/空行, "key": 键名, "header": 键行, "body": 段内行}。
    缩进不深于本层的注释 / 空行归入「下一块的前置」，更深的归入当前块 body ——
    这样无论怎么拆，按原顺序拼回去都与原文逐字一致（无损）。
    """
    pat = re.compile(r'^ {' + str(indent) + r'}([A-Za-z_][\w-]*):')
    blocks: list = []
    pre: list = []
    pending: list = []
    cur = None
    for line in lines:
        m = pat.match(line)
        if m:
            cur = {"prefix": pending, "key": m.group(1),
                   "header": line, "body": []}
            blocks.append(cur)
            pending = []
            continue
        stripped = line.lstrip(' \t')
        if not stripped or stripped.startswith('#'):
            if _indent_of(line) <= indent or cur is None:
                pending.append(line)
            else:
                cur["body"].append(line)
            continue
        if cur is None:
            pre.append(line)
        else:
            cur["body"].append(line)
    return pre, blocks, pending


def _join_level(pre: list, blocks: list, trail: list) -> list:
    """_parse_level 的逆操作：把前置行、块、尾随行按原顺序拼回行列表。"""
    out = list(pre)
    for b in blocks:
        out.extend(b["prefix"])
        out.append(b["header"])
        out.extend(b["body"])
    out.extend(trail)
    return out


def _child_indent(body: list) -> Optional[int]:
    """body 里第一层子键的缩进（忽略注释/空行）；没有子键返回 None。"""
    inds = [_indent_of(line) for line in body
            if line.strip() and not line.lstrip(' \t').startswith('#')]
    return min(inds) if inds else None


def _is_complex(lines: list) -> bool:
    """块里是否出现无法可靠解析的 YAML 写法（需要退化为安全追加）。"""
    for line in lines:
        s = line.strip()
        if not s or s.startswith('#'):
            continue
        if re.search(r':\s*[|>][+-]?\d*\s*$', s):              # 块标量 | / >
            return True
        if re.search(r'(^|[\s:])[&*][A-Za-z_][\w-]*', s):    # 锚点 & / 别名 *
            return True
        if re.match(r'<<\s*:', s) or re.search(r'[\s:]<<\s*:', s):  # 合并键 <<
            return True
        if '!!' in s:                                          # 显式 tag
            return True
        if s.count('[') + s.count('{') > s.count(']') + s.count('}'):  # 跨行 flow
            return True
    return False


def _reindent(lines: list, old_indent: int, new_indent: int) -> list:
    """把追加块的行首缩进从模板缩进换算到用户文件的缩进。"""
    if old_indent == new_indent:
        return list(lines)
    delta = new_indent - old_indent
    out = []
    for line in lines:
        if not line.strip():
            out.append(line)
            continue
        n = _indent_of(line)
        out.append(' ' * max(0, n + delta) + line[n:])
    return out


def _merge_existing_block(ub: dict, tb: dict, warnings: list) -> dict:
    """用户已有该键：递归补嵌套缺失键，用户现有内容一律不动。"""
    ub_lines = ub["prefix"] + [ub["header"]] + ub["body"]
    tb_lines = tb["prefix"] + [tb["header"]] + tb["body"]
    if _is_complex(ub_lines) or _is_complex(tb_lines):
        warnings.append(ub["key"])
        return ub
    ti = _child_indent(tb["body"])
    ui = _child_indent(ub["body"])
    if ti is None or ui is None:
        # 非 mapping（标量 / list / 空值）：用户值权威，原样保留。
        return ub
    _, t_children, _ = _parse_level(tb["body"], ti)
    u_pre, u_children, u_trail = _parse_level(ub["body"], ui)
    t_map = {c["key"]: c for c in t_children}
    u_keys = {c["key"] for c in u_children}
    merged = []
    for uc in u_children:
        tc = t_map.get(uc["key"])
        merged.append(_merge_existing_block(uc, tc, warnings) if tc else uc)
    for tc in t_children:
        if tc["key"] not in u_keys:
            merged.append({
                "prefix": _reindent(tc["prefix"], ti, ui),
                "key": tc["key"],
                "header": _reindent([tc["header"]], ti, ui)[0],
                "body": _reindent(tc["body"], ti, ui),
            })
    body = u_pre + _join_level([], merged, []) + u_trail
    return {"prefix": ub["prefix"], "key": ub["key"],
            "header": ub["header"], "body": body}


def merge_config_template(old_bytes: bytes, new_bytes: bytes) -> bytes:
    """把归档模板的新键补进用户现有 config.yaml，保留用户所有已改过的值。

    归档模板是默认值，用户现有文件是权威值：只追加模板里用户缺的键 / 段，
    已存在的键（含空值、list、标量、映射）原样保留；MANAGED_KEYS 里的
    panel.version 例外，强制取模板值。纯文本处理，不动注释与排版。
    """
    try:
        old_text = old_bytes.decode("utf-8")
        new_text = new_bytes.decode("utf-8")
    except UnicodeDecodeError:
        log("WARN", "config/config.yaml 不是 UTF-8，跳过模板合并，保留用户文件原样。")
        return old_bytes

    u_pre, u_blocks, u_trail = _parse_level(old_text.splitlines(keepends=True), 0)
    t_pre, t_blocks, t_trail = _parse_level(new_text.splitlines(keepends=True), 0)

    warnings = []
    t_map = {b["key"]: b for b in t_blocks}
    u_keys = {b["key"] for b in u_blocks}

    merged_blocks = []
    for ub in u_blocks:
        tb = t_map.get(ub["key"])
        merged_blocks.append(_merge_existing_block(ub, tb, warnings) if tb else ub)
    # 模板里用户没有的顶层键：整段追加到末尾（含前置注释）；先查重避免重复键。
    for tb in t_blocks:
        if tb["key"] not in u_keys:
            merged_blocks.append(tb)

    merged_text = "".join(_join_level(u_pre, merged_blocks, u_trail))

    for section, key in sorted(MANAGED_KEYS):
        val = _extract_scalar(new_text, section, key)
        if val is None:
            log("WARN", f"归档模板缺少 {section}.{key}，无法强制同步，保留用户值。")
            continue
        merged_text = _forced_scalar(merged_text, section, key, val)

    if warnings:
        log("WARN", f"config/config.yaml 有 {len(warnings)} 个段结构复杂"
                    f"（{'、'.join(warnings)}），已跳过这些段的嵌套合并；"
                    "仅保留用户现有值，只在顶层键缺失时追加整段。")
    return merged_text.encode("utf-8")


# ======================================================================
# 仓库布局与错位修复
# ======================================================================
#
# 2026-12 起 Git 仓库根上移：面板本体在 `windmoon_panel/` 子目录，同级还有
# `docs/` 与 `WindmoonBridge/`（它们不参与面板部署）。旧版 update.py 把归档根
# 当面板根，结果把 `windmoon_panel/main.py` 写进工作区的 `windmoon_panel/`，
# 同时按旧清单删掉了根目录的面板文件 —— 更新后面板直接起不来。
#
# 这里负责两件事：
#   1) 正常更新时认出归档里的面板子目录（panel_root_of）；
#   2) 遇到上面那种残局时把文件合并回工作区根（repair_layout）。

PANEL_SUBDIR = "windmoon_panel"

#: 仓库根这些目录/文件不属于面板部署。修复残局时如果它们被误放进工作区根，
#: 挪到 _backup 下（不直接删），保持工作区干净。
REPO_ONLY_ITEMS = ("WindmoonBridge", "docs", "README.md")


def panel_root_of(extracted: Path) -> Path:
    """归档里真正的面板部署根。

    Gitee 归档套一层 `<repo>-<branch>/`（如 `windmoon_panel-main/`），由
    ``_archive_root()`` 剥掉后传进来的是仓库根：

      · 仓库根上移后，`<extracted>/windmoon_panel/main.py` 存在 → 用它当部署根；
      · 旧的纯面板仓库，`<extracted>/main.py` + `config/config.yaml` 就在根 →
        直接用 extracted；
      · 其它情况退回归档根（兼容）。
    """
    candidate = extracted / PANEL_SUBDIR
    if (candidate / "main.py").is_file():
        return candidate
    if (extracted / "main.py").is_file() and \
            (extracted / "config" / "config.yaml").is_file():
        return extracted
    return extracted


def looks_misplaced(workspace: Path) -> bool:
    """工作区里是否残留「仓库根当面板根」造成的错位目录。"""
    return (workspace / PANEL_SUBDIR / "main.py").is_file()


def _move_to_backup(src: Path, backup_dir: Path) -> None:
    """把 src 整个挪进备份目录（保留原相对名；重名时加时间后缀）。"""
    backup_dir.mkdir(parents=True, exist_ok=True)
    dst = backup_dir / src.name
    if dst.exists():
        dst = backup_dir / (src.name + "-" + time.strftime("%H%M%S"))
    shutil.move(str(src), str(dst))


def repair_layout(workspace: Path) -> bool:
    """把误放进 `<工作区>/windmoon_panel/` 的面板文件合并回工作区根。

    规则：
      · 只复制面板部署该有的文件；RUNTIME_PATTERNS 里的运行时数据一律跳过，
        **绝不覆盖** data/、config/qqbot.yaml、config/layout.yaml、plugins/*/data、
        plugins/*/config.json 这些线上数据；core/mc/templates/ 种子模板同样跳过；
      · config/config.yaml 目标已存在时走 merge_config_template（只补缺失键，
        保留用户改过的 server.port 等值），不做整文件覆盖；
      · 覆盖前把工作区原文件备份到 `<工作区>/_backup/repair-<时间戳>/overwritten/`；
      · 复制成功（根目录 main.py + config/config.yaml 都在）后，把整个
        windmoon_panel/ 挪进 _backup，再把误放的 docs/、WindmoonBridge/、README.md
        也挪进去；
      · 删掉 `.deploy_manifest.json`：它记录的是错位的仓库根路径，留着会让
        下一次更新按错误清单删文件；删掉后下次按首次部署同步，不会误删。
    返回是否做了修复。没有错位目录时返回 False。
    """
    src = workspace / PANEL_SUBDIR
    if not (src / "main.py").is_file():
        return False

    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup_dir = workspace / "_backup" / ("repair-" + stamp)
    copied = skipped = 0
    errors = []

    for p in sorted(src.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(src).as_posix()
        if is_ignored(rel) or is_template_seed(rel):
            skipped += 1
            continue
        dest = workspace / rel
        try:
            if dest.exists():
                old = backup_dir / "overwritten" / rel
                old.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dest, old)
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp_dest = dest.with_name(dest.name + ".tmp-repair")
            if dest.exists() and rel == CONFIG_REL:
                # 用户已改过的配置只补模板新键，别把 server.port 盖回模板值。
                tmp_dest.write_bytes(merge_config_template(dest.read_bytes(),
                                                           p.read_bytes()))
                shutil.copystat(str(p), str(tmp_dest))
            else:
                shutil.copy2(p, tmp_dest)
            os.replace(tmp_dest, dest)
            copied += 1
        except Exception as e:
            errors.append(f"{rel}: {e}")

    if errors:
        log("ERROR", "修复未完成：以下文件复制失败，windmoon_panel/ 保留不动：")
        for line in errors[:20]:
            log("ERROR", "  " + line)
        return False

    if not (workspace / "main.py").is_file() or \
            not (workspace / "config" / "config.yaml").is_file():
        log("ERROR", "修复未完成：合并后仍缺少 main.py 或 config/config.yaml，"
                    "windmoon_panel/ 保留不动。")
        return False

    _move_to_backup(src, backup_dir)
    for name in REPO_ONLY_ITEMS:
        item = workspace / name
        if item.exists():
            _move_to_backup(item, backup_dir)

    manifest = workspace / MANIFEST_NAME
    if manifest.exists():
        _move_to_backup(manifest, backup_dir)

    log("OK", f"布局已修复：合并 {copied} 个文件（跳过运行时 {skipped} 个）；"
             f"旧目录与误放文件备份在 {backup_dir}")
    return True


def run_repair_only(workspace: Path) -> int:
    """--repair：只修复错位布局，不下载、不覆盖其它文件。"""
    if not workspace.is_dir():
        log("FATAL", f"工作区不存在: {workspace}")
        return 1
    if not repair_layout(workspace):
        log("INFO", "没有检测到错位布局（windmoon_panel/main.py 不存在），不需要修复。")
        return 0
    log("INFO", "修复完成。下一步：python update.py（同步到最新版本并按需迁移）")
    return 0


# ======================================================================
# 版本
# ======================================================================

_PANEL_BLOCK_RE = re.compile(r"^panel:[ \t]*\n((?:[ \t]+.*(?:\n|$))*)", re.MULTILINE)
_VERSION_RE = re.compile(r"^[ \t]*version[ \t]*:[ \t]*[\"']?([^\"'\s#]+)",
                         re.MULTILINE)
# 规范化后的版本：3.13.19 / 3.13.19-DEV1（DEV 大写、无多余 0）
_VERSION_FULL_RE = re.compile(r"^(\d+(?:\.\d+)*)(?:-DEV(\d+))?$", re.IGNORECASE)


def read_panel_version(workspace: Path) -> str | None:
    """从工作区 config/config.yaml 读 panel.version（纯数字点分，正则解析）。

    用于版本迁移区间判断（迁移脚本按纯数字命名）。读到带 -DEV 后缀的版本
    时返回 None —— 版本核对请用 read_panel_version_full()。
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


def read_panel_version_full(workspace: Path) -> str | None:
    """读面板版本，支持 `-DEV\\d+` 后缀（预发布）。读不到返回 None。"""
    try:
        text = (workspace / "config" / "config.yaml").read_text(
            encoding="utf-8", errors="ignore")
    except OSError:
        return None
    return parse_version_text(text)


def parse_version_text(text: str) -> str | None:
    """从 config.yaml 文本里解析 panel.version，支持 `-DEV\\d+` 后缀。"""
    if not text or not isinstance(text, str):
        return None
    block = _PANEL_BLOCK_RE.search(text)
    scope = block.group(1) if block else text
    m = _VERSION_RE.search(scope)
    if not m:
        return None
    raw = m.group(1).strip()
    vm = _VERSION_FULL_RE.fullmatch(raw)
    if not vm:
        return None
    nums = tuple(int(part) for part in vm.group(1).split("."))
    base = ".".join(str(n) for n in nums)
    dev = vm.group(2)
    if dev is None:
        return base
    return f"{base}-DEV{int(dev)}"   # DEV01 -> DEV1


def check_remote_version(source: Any = DEFAULT_SOURCE, timeout: int = 15) -> dict:
    """按 source 读远端 config.yaml 里的 panel.version。

    这正是 Web「检查更新」和「下载安装」共用的同源入口：只读所选公开源，
    不跨源回退。返回 ``{'latest': str, 'error': str}``，不抛异常。
    """
    src = normalize_source(source)
    label = source_label(src)
    try:
        url = raw_url_for(src, "jiuyuecat", "windmoon_panel", "main")
        # 非浏览器 UA：避免触发 Gitee WAF 的验证码页。
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8", errors="ignore")
        latest = parse_version_text(text)
        return {"latest": str(latest or ""), "error": ""}
    except urllib.error.HTTPError as exc:
        return {"latest": "", "error": f"读取{label}远端版本失败：HTTP {exc.code}"}
    except urllib.error.URLError as exc:
        return {"latest": "", "error": f"连不上{label}更新源：{getattr(exc, 'reason', exc)}"}
    except Exception as exc:
        return {"latest": "",
                "error": f"检查{label}远端版本失败：{type(exc).__name__}: {exc}"}


def _version_tuple(s: Any) -> tuple[tuple[int, ...], int]:
    """把版本拆成 ((主版本号...), dev序号)。dev=0 表示正式版（最大）。

    预发布排在正式版前：3.13.18 < 3.13.19-DEV1 < 3.13.19-DEV2 < 3.13.19。
    """
    text = str(s or "").strip()
    m = _VERSION_FULL_RE.fullmatch(text)
    if not m:
        nums = tuple(int(p) for p in re.findall(r"\d+", text)) or (0,)
        return nums, 0
    nums = tuple(int(p) for p in m.group(1).split("."))
    dev = int(m.group(2)) if m.group(2) is not None else 0
    while len(nums) < 3:
        nums += (0,)
    return nums, dev


def compare_versions(a: Any, b: Any) -> int:
    """比较两个面板版本，返回 -1 / 0 / 1。

    **不能直接用 core/plugin_update.compare_versions()**：它把 "-DEV1" 里的 1
    当普通数字比较，结果是 3.13.19-DEV1 > 3.13.19，与「预发布排在正式版前」
    的约定相反。这里把 dev 序号单独拎出来，正式版(dev=0) 永远大于同一主版本
    号的预发布。
    """
    pa, da = _version_tuple(a)
    pb, db = _version_tuple(b)
    width = max(len(pa), len(pb))
    pa += (0,) * (width - len(pa))
    pb += (0,) * (width - len(pb))
    if pa != pb:
        return -1 if pa < pb else 1
    if da == db:
        return 0
    if da == 0:
        return 1
    if db == 0:
        return -1
    return -1 if da < db else 1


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


def _sqlite_backup(src: Path, dst: Path) -> None:
    """用 SQLite Backup API 把 src（含已提交 WAL）完整快照到 dst；失败直接抛异常。"""
    # 只读 URI 打开源库：Backup API 会读取 WAL 中已提交的内容，避免裸拷贝主库漏掉
    # 尚未 checkpoint 的事务；也不在备份过程中改动源库或创建多余的 -wal/-shm。
    source_uri = src.resolve().as_uri() + "?mode=ro"
    source = sqlite3.connect(source_uri, uri=True, timeout=15)
    try:
        target = sqlite3.connect(str(dst))
        try:
            source.backup(target)
            if target.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise RuntimeError(f"备份库完整性检查失败: {dst.name}")
        finally:
            target.close()
    finally:
        source.close()


def backup_migration_databases(workspace: Path, version: str) -> Path | None:
    """执行单个迁移脚本前，对 MC 的两个数据库做完整快照。

    为什么在框架层统一备份：多数迁移脚本改库前不备份，3.12.6.py 的备份只拷贝主库
    文件、漏掉 WAL（WAL 模式下未 checkpoint 的提交都在 -wal 里）。统一用 Backup API
    生成可独立打开的完整快照，放在 data/mc/_backup-<版本>-<时间戳>/（受
    RUNTIME_PATTERNS 的 data/mc/* 保护，更新器永不清理）。

    两个库存在才处理；备份失败立即抛异常，由 run_migrations 按原有错误处理停后续迁移、
    不写 applied 记录、返回 False（CLI 退出码 2），绝不只打 WARN 后继续。
    """
    mc_dir = Path(workspace) / "data" / "mc"
    dbs = [p for name in ("mc_core.db", "mc_stats.db")
           if (p := mc_dir / name).is_file()]
    if not dbs:
        return None
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup_dir = mc_dir / f"_backup-{version}-{stamp}"
    backup_dir.mkdir(parents=True, exist_ok=True)
    for src in dbs:
        dst = backup_dir / src.name
        try:
            _sqlite_backup(src, dst)
        except Exception as exc:
            raise RuntimeError(
                f"迁移 {version} 执行前数据库备份失败（{src.name}）: {exc}") from exc
    log("INFO", f"迁移 {version} 执行前已备份 {len(dbs)} 个数据库到 {backup_dir.name}/")
    return backup_dir


def _run_one_migration(version: str, script: Path, ctx) -> None:
    """执行单个迁移脚本：先做完整数据库快照，再用 importlib 加载并调用 run(ctx)。"""
    workspace = getattr(ctx, "workspace", None) or Path(".")
    backup_migration_databases(workspace, version)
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
    version = read_panel_version_full(workspace)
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


# ======================================================================
# 下载（Gitee / GitHub 单源贯穿；匿名 HTTP 优先，同源 git 兜底；分块 + 取消 + 进度）
# ======================================================================

_CHUNK = 256 * 1024
_PROGRESS_EVERY = 0.25
_HTTP_TIMEOUT = 120
# 两源各自的失败文案与 clone 地址已在文件头部定义（both_fail_error_for / clone_url_for）。


class DownloadCancelled(Exception):
    """下载被取消（UpdateJob / 调用方的 cancel_event 触发）。"""


class _ArchiveIsHTML(Exception):
    """内部信号：归档返回登录验证页 HTML / 非 zip，应切换到同源 git 兜底路。"""


def _download_archive_http(dest: Path, progress_cb, cancel_event, url: str,
                           timeout: int) -> Path:
    """第一路：匿名 urllib + 非浏览器 UA + 跟随重定向下载 zip。

    · 只发 ``User-Agent: windmoon-panel-updater`` —— **不要发浏览器 UA**，否则会
      触发 Gitee WAF 的 JS 验证码页。urllib 默认跟随 302 重定向。
    · 校验响应魔数：只有 ``PK\\x03\\x04`` 才是真 zip；HTML（验证码页）抛
      _ArchiveIsHTML，由 download_archive 切到同源 git 兜底路。
    """
    dest = Path(dest)
    part = dest / "archive.zip.part"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    log("INFO", f"下载归档（HTTP）: {url}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp, open(part, "wb") as fp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            first = resp.read(4)
            # 归档受限时可能返回登录验证页 HTML（200 text/html），不是 zip。
            # 不模拟 JS challenge（太脆弱），交给同源 git 兜底路。
            if first[:2] == b"PK":
                pass
            elif "html" in ctype or first[:2] in (b"<!", b"<h"):
                raise _ArchiveIsHTML()
            else:
                # 魔数未知也当受限处理（可能是 WAF 的其它拦截页）
                raise _ArchiveIsHTML()
            total = int(resp.headers.get("Content-Length") or 0)
            got = 0
            last = 0.0
            fp.write(first)
            got += len(first)
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise DownloadCancelled()
                chunk = resp.read(_CHUNK)
                if not chunk:
                    break
                fp.write(chunk)
                got += len(chunk)
                now = time.time()
                if progress_cb is not None and (
                        now - last >= _PROGRESS_EVERY or (total and got >= total)):
                    last = now
                    progress_cb(got, total)
    except DownloadCancelled:
        _quiet_remove(part)
        raise
    except _ArchiveIsHTML:
        _quiet_remove(part)
        raise
    except urllib.error.HTTPError as e:
        _quiet_remove(part)
        log("WARN", f"HTTP 路下载失败 [HTTP {e.code}]，尝试 git 兜底路")
        raise _ArchiveIsHTML() from e
    except Exception as e:
        _quiet_remove(part)
        log("WARN", f"HTTP 路下载异常: {e}，尝试 git 兜底路")
        raise _ArchiveIsHTML() from e
    if progress_cb is not None:
        progress_cb(got, total)
    zip_path = dest / "archive.zip"
    os.replace(part, zip_path)
    return zip_path


def _download_archive_git(dest: Path, progress_cb, cancel_event,
                          timeout: int, clone_url: str,
                          both_fail_error: str) -> Path:
    """第二路：git clone --depth 1 到临时目录，再打包成 zip（供统一解压流程）。

    ``clone_url`` 与 ``both_fail_error`` 都由调用方按当前 source 从公开常量构造，
    兜底路绝不跨源、也不读任何自定义地址。
    """
    import subprocess  # 仅在兜底路用到
    dest = Path(dest)
    clone_root = dest / "git-clone"
    if clone_root.exists():
        shutil.rmtree(clone_root, ignore_errors=True)
    clone_root.mkdir(parents=True, exist_ok=True)

    def _fail(reason: str, cause=None):
        """统一构造中文错误（cause 只用于拼错误文本，不做异常链）。"""
        detail = f": {cause}" if cause is not None else ""
        return RuntimeError(f"{both_fail_error}（git 兜底失败：{reason}{detail}）")

    if cancel_event is not None and cancel_event.is_set():
        raise DownloadCancelled()
    log("INFO", f"下载归档（git 兜底）: git clone --depth 1 {clone_url}")
    try:
        proc = subprocess.run(
            ["git", "clone", "--depth", "1", clone_url, str(clone_root)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=timeout,
        )
    except FileNotFoundError as e:
        raise _fail("本机未安装 git 或 git 不在 PATH", e)
    except subprocess.TimeoutExpired as e:
        raise _fail("git clone 超时", e)
    except Exception as e:
        raise _fail(str(e), e)
    if cancel_event is not None and cancel_event.is_set():
        shutil.rmtree(clone_root, ignore_errors=True)
        raise DownloadCancelled()
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="ignore").strip()[:300]
        shutil.rmtree(clone_root, ignore_errors=True)
        raise _fail(f"git clone 退出码 {proc.returncode}: {err}")

    # 去掉 git 元数据，只保留文件树（与归档解压后的布局一致）
    shutil.rmtree(clone_root / ".git", ignore_errors=True)
    zip_path = dest / "archive.zip"
    part = dest / "archive.zip.part"
    files = [p for p in clone_root.rglob("*") if p.is_file()]
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as zf:
            for i, p in enumerate(files, 1):
                if cancel_event is not None and cancel_event.is_set():
                    raise DownloadCancelled()
                zf.write(p, p.relative_to(clone_root).as_posix())
                if progress_cb is not None:
                    progress_cb(i, len(files))
    except DownloadCancelled:
        _quiet_remove(part)
        shutil.rmtree(clone_root, ignore_errors=True)
        raise
    except Exception as e:
        _quiet_remove(part)
        shutil.rmtree(clone_root, ignore_errors=True)
        raise _fail(f"git 克隆结果打包失败: {e}", e)
    os.replace(part, zip_path)
    shutil.rmtree(clone_root, ignore_errors=True)
    if progress_cb is not None:
        progress_cb(len(files), len(files))
    return zip_path


def download_archive(dest: Path, progress_cb: Optional[Callable[[int, int], None]] = None,
                     cancel_event: Optional[threading.Event] = None,
                     url: Optional[str] = None, timeout: int = _HTTP_TIMEOUT,
                     source: Any = DEFAULT_SOURCE) -> Path:
    """按 source 获取整仓 zip（同源双路降级），写到 ``dest`` / ``archive.zip``。

    1) 首选匿名 urllib（非浏览器 UA、跟随重定向）下载该源的归档 zip；魔数为 PK 才行。
    2) 若返回 HTML 验证码页（或其它失败），不模拟 JS challenge，改用**同一源**的
       ``git clone --depth 1`` 克隆公开仓库并打包成 zip。
    3) 两条路都失败：抛带该源中文错误文案的 RuntimeError。

    ``progress_cb(downloaded, total)`` 每块/每文件回调；``cancel_event`` 被 set
    时抛 DownloadCancelled（两路都检查）。``url`` 仅用于覆盖 HTTP 路地址（测试
    用）；git 兜底路与错误文案都来自 ``source`` 对应的公开常量，绝不跨源、绝不
    接受任何自建地址。
    """
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    src = normalize_source(source)
    label = source_label(src)
    url = url or archive_url_for(src, "jiuyuecat", "windmoon_panel", "main")
    clone_url = clone_url_for(src, "jiuyuecat", "windmoon_panel")
    fail_error = both_fail_error_for(src)
    try:
        return _download_archive_http(dest, progress_cb, cancel_event, url, timeout)
    except DownloadCancelled:
        raise
    except _ArchiveIsHTML:
        log("WARN", f"{label} 归档返回非 zip（疑似登录验证页），改用同源 git 兜底路")
        try:
            return _download_archive_git(dest, progress_cb, cancel_event,
                                         timeout, clone_url, fail_error)
        except DownloadCancelled:
            raise
        except RuntimeError as e:
            raise RuntimeError(fail_error) from e


def _quiet_remove(path: Path) -> None:
    try:
        Path(path).unlink()
    except OSError:
        pass


def _archive_root(zip_path: Path, dest_dir: Path) -> Path:
    """解压归档（标准库 zipfile）并返回归档内容的根目录。

    Gitee 归档套一层 `<repo>-<branch>/`（如 `windmoon_panel-main/`）；单顶层
    时返回该目录，否则退回归档根（兼容旧的纯面板仓库归档）。
    """
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(dest_dir)
    entries = [e for e in dest_dir.iterdir() if e.is_dir()]
    if len(entries) == 1:
        return entries[0]
    return dest_dir


# ======================================================================
# Updater：同步/备份/迁移的核心实现（CLI 与 UpdateJob 共用）
# ======================================================================

class Updater:
    """整仓更新引擎（source 决定 raw / 归档 / clone 三条 URL，单源贯穿）。

    ``api_root`` 仅为兼容旧 CLI 参数保留，**不参与任何 URL 构造** —— 三条 URL
    全部从 ``source`` 对应的公开常量生成，没有自建 Gitea 地址、没有令牌。

    典型用法（CLI）::

        Updater(workspace, GITEE_API_ROOT, "jiuyuecat", "windmoon_panel",
                "main", source="github").run(migrate=True)

    Web 端不要自己下载/同步，请直接用 UpdateJob（它复用本类的
    ``sync_from_archive`` / ``run_migrations``）。
    """

    def __init__(self, workspace: Path, api_root: str = GITEE_API_ROOT,
                 owner: str = "jiuyuecat", repo: str = "windmoon_panel",
                 branch: str = "main", source: Any = DEFAULT_SOURCE):
        self.workspace = workspace
        self.api_root = (api_root or GITEE_API_ROOT).rstrip("/")
        self.owner = owner
        self.repo = repo
        self.branch = branch
        self.source = normalize_source(source)

    # ---------------- URL 构造（只由 source 对应的公开常量生成）----------------
    def archive_url(self) -> str:
        return archive_url_for(self.source, self.owner, self.repo, self.branch)

    def raw_url(self) -> str:
        return raw_url_for(self.source, self.owner, self.repo, self.branch)

    # ---------------- 下载 ----------------
    def download_archive(self, dest_dir: Path,
                         progress_cb: Optional[Callable[[int, int], None]] = None,
                         cancel_event: Optional[threading.Event] = None) -> Path:
        return download_archive(dest_dir, progress_cb, cancel_event,
                                url=self.archive_url(), source=self.source)

    def extract_archive(self, zip_path: Path, dest_dir: Path) -> Path:
        return _archive_root(zip_path, dest_dir)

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

    # ---------------- 核心同步 ----------------
    def sync_from_archive(self, root: Path, migrate: bool = True,
                          cancel_event: Optional[threading.Event] = None,
                          progress_cb: Optional[Callable[[int, int], None]] = None) -> int:
        """把已解压归档 ``root`` 同步到工作区（备份/删除/清单/迁移）。

        这是 CLI run() 与 UpdateJob 共用的唯一同步实现。``cancel_event`` 被 set
        时抛 DownloadCancelled（已经覆盖的文件由 backup_dir 兜底）。

        返回 0 成功，1 致命错误，2 有文件写失败或迁移失败。
        """
        workspace = self.workspace
        if not workspace.is_dir():
            log("FATAL", f"工作区不存在: {workspace}")
            return 1

        # 上次更新如果按「仓库根 = 面板根」跑过，先就地修复。
        if looks_misplaced(workspace):
            log("WARN", "检测到上次更新的错位布局（windmoon_panel/ 子目录），先修复再更新。")
            if not repair_layout(workspace):
                log("FATAL", "错位布局修复失败，已中止；请先运行 python update.py --repair 排查。")
                return 1

        # 同步前的版本：跨版本才需要跑迁移（带 DEV 的版本用 full 版本识别）
        old_version = None
        if migrate:
            old_version = read_panel_version_full(workspace)
            if old_version is None:
                log("WARN", "同步前读不到 config/config.yaml 里的 panel.version，"
                            "本次跳过版本迁移。")
            else:
                log("INFO", f"同步前版本: {old_version}")

        # 归档根上移后，面板本体在 windmoon_panel/ 子目录；以它为部署根。
        deploy_root = panel_root_of(root)
        if deploy_root != root:
            log("INFO", f"归档布局：面板部署根 = {deploy_root.relative_to(root).as_posix()}/")

        new_files: dict[str, Path] = {}
        if deploy_root.is_dir():
            for p in deploy_root.rglob("*"):
                if cancel_event is not None and cancel_event.is_set():
                    raise DownloadCancelled()
                if not p.is_file():
                    continue
                rel = p.relative_to(deploy_root).as_posix()
                # 内置图片模板种子目录不随更新部署：不写入、不删除、不进清单。
                if is_ignored(rel) or is_template_seed(rel):
                    continue
                new_files[rel] = p
        if not new_files:
            # 带上实际检查过的路径与顶层内容，便于区分「解压根被提前删掉」
            # 「归档顶层多套/少套了一层目录」「文件全被忽略规则筛掉」这几种情况。
            def _describe(p: Path) -> str:
                if not p.exists():
                    return f"{p}（不存在）"
                if p.is_file():
                    return f"{p}（是文件，不是目录）"
                items = [e.name for e in p.iterdir()]
                return f"{p}（目录，顶层 {len(items)} 项: {items[:20]}）"

            log("FATAL", "归档里没有可部署文件，已中止。"
                f"检查过解压根: {_describe(root)}；"
                f"面板部署根: {_describe(deploy_root)}"
                f"（panel_root_of, PANEL_SUBDIR={PANEL_SUBDIR}）")
            return 1

        old_files = set(self.read_manifest())
        new_set = set(new_files)
        log("INFO", f"归档可部署文件: {len(new_set)} 个，上次部署记录: {len(old_files)} 个")

        backup_dir = workspace / "_backup" / time.strftime("%Y%m%d-%H%M%S")
        stats = {"写": 0, "删": 0, "没变": 0, "失败": 0}
        total = len(new_files) + len(old_files - new_set)
        done = 0

        # 1) 写入归档里的文件
        for rel, src in sorted(new_files.items()):
            if cancel_event is not None and cancel_event.is_set():
                raise DownloadCancelled()
            dest = workspace / rel
            try:
                src_bytes = src.read_bytes()
                dest_bytes = dest.read_bytes() if dest.exists() else None
                if dest_bytes is not None:
                    if rel == CONFIG_REL:
                        # 用户改过的 config.yaml 只补模板新键，保留 server.port 等值。
                        # panel.version 仍由 merge 内部强制取模板值，保证迁移/版本核对正常。
                        src_bytes = merge_config_template(dest_bytes, src_bytes)
                    if src_bytes == dest_bytes:
                        stats["没变"] += 1
                        done += 1
                        if progress_cb:
                            progress_cb(done, total)
                        continue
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
            done += 1
            if progress_cb:
                progress_cb(done, total)

        # 2) 删除上次部署过、这次归档里没有的文件
        for rel in sorted(old_files - new_set):
            if cancel_event is not None and cancel_event.is_set():
                raise DownloadCancelled()
            if is_ignored(rel) or is_no_delete(rel) or is_template_seed(rel):
                continue
            dest = workspace / rel
            if not dest.exists():
                done += 1
                if progress_cb:
                    progress_cb(done, total)
                continue
            try:
                self._backup(backup_dir, rel, dest)
                dest.unlink()
                stats["删"] += 1
            except Exception as e:
                stats["失败"] += 1
                log("WARN", f"删除失败 {rel}: {e}")
            done += 1
            if progress_cb:
                progress_cb(done, total)

        # 3) 清掉因删除而空掉的多余目录
        for rel in sorted(old_files - new_set):
            d = (workspace / rel).parent
            while d != workspace:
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

        # ------- 文件同步结束，按需执行版本迁移 -------
        if not migrate:
            log("INFO", "--no-migrate：只同步文件，不执行版本迁移。")
            return 2 if stats["失败"] else 0
        if old_version is None:
            return 2 if stats["失败"] else 0

        new_version = read_panel_version_full(workspace)
        if new_version is None:
            log("WARN", "同步后读不到 config/config.yaml 里的 panel.version，"
                        "跳过版本迁移。")
            return 2 if stats["失败"] else 0

        applied = load_migration_state(workspace)
        # version_key 只看数字部分；-DEV 后缀不影响迁移区间判断。
        if version_key(old_version) == version_key(new_version):
            pending = pending_migrations(workspace, new_version, applied=applied)
            if not pending:
                log("INFO", f"版本未变化（{new_version}），没有待执行的迁移。")
                return 2 if stats["失败"] else 0
            log("WARN", f"版本未变化（{new_version}），但有 {len(pending)} 个迁移尚未"
                        f"执行（{'、'.join(v for v, _ in pending)}），现在补跑。")
            migrate_from = "0.0.0"
        else:
            log("INFO", f"版本变化: {old_version} -> {new_version}，检查待执行迁移。")
            migrate_from = old_version

        if stats["失败"]:
            log("WARN", "文件同步有失败项（见上面的警告）；仍继续执行迁移，"
                        "迁移只碰 data/，不受影响。")
        if not run_migrations(workspace, migrate_from, new_version, applied=applied):
            log("ERROR", "文件更新已成功，但版本迁移失败（退出码 2）。")
            log("ERROR", "修好上面报错的问题后，在面板根目录重跑迁移即可: "
                         "python update.py --migrate-only")
            return 2
        return 2 if stats["失败"] else 0

    # ---------------- CLI 主流程 ----------------
    def run(self, migrate: bool = True) -> int:
        # 同步必须发生在临时目录有效期内：extract_archive() 只是把文件解压到
        # tmp 下，sync_from_archive() 随后要从那里读取。若先退出 with，临时目录
        # 已被删除，root 变成空路径，sync 就会误报「归档里没有可部署文件」——
        # HTTP zip 与 git clone 兜底两条路都会中招（CLI 走这里；Web 端 UpdateJob
        # 本来就把 extract+sync 放在同一个 with 里，所以只有 CLI 暴露了该问题）。
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            zip_path = self.download_archive(tmp_path)
            root = self.extract_archive(zip_path, tmp_path)
            rc = self.sync_from_archive(root, migrate=migrate)
        if rc == 0:
            log("OK", "更新安装完成。请手动重启面板使更新生效"
                      "（更新脚本不会自动重启进程）。")
        return rc

    def _backup(self, backup_dir: Path, rel: str, dest: Path) -> None:
        target = backup_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(dest, target)


# ======================================================================
# UpdateJob：给 Web 端调用的后台任务（状态/进度/取消/结构化结果）
# ======================================================================

class UpdateJob:
    """Web 面板唯一调用的更新任务（后台线程）。

    状态字典（``status()`` 返回副本，字段契约与旧 panel_update.py 一致）：:

        {
          "state": "idle|downloading|installing|done|error",
          "progress": 0..100,
          "message": str,
          "current": str, "latest": str, "target": str,
          "error": str, "backup_path": str,
          "success": bool,          # 任务是否成功结束（state == "done"）
          "started_at": int, "finished_at": int,
        }

    用法::

        job = UpdateJob(workspace, panel_version, log=logger)
        job.start(target="3.13.19-DEV1")
        job.status()   # 前端轮询
        job.cancel()   # 取消（下载/同步阶段检查取消事件）

    源只有 gitee / github（``start(target, source=...)`` 指定，默认 gitee），
    整个下载/安装过程单源贯穿；不需要 URL / token，匿名下载。
    """

    def __init__(self, workspace: str | Path, panel_version: str = "",
                 log=None, tmp_dir: str | Path = "", source: Any = DEFAULT_SOURCE):
        self.workspace = Path(workspace).resolve()
        self.current = str(panel_version or "")
        self._log = log
        self.tmp_dir = Path(tmp_dir) if tmp_dir else self.workspace / "data" / "tmp"
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._state = self._blank()
        self.source = normalize_source(source)
        self._updater = Updater(self.workspace, api_root_for(self.source),
                                "jiuyuecat", "windmoon_panel", "main",
                                source=self.source)

    # ---------------- 源切换（不改状态字段契约）----------------
    def set_source(self, source: Any) -> None:
        """任务空闲时切换下载源；忙时忽略（避免半途换源）。

        只替换内部 Updater 与 ``self.source``，``status()`` 的字段集合不变。
        """
        src = normalize_source(source)
        with self._lock:
            if self._busy() or src == self.source:
                return
            self.source = src
            self._updater = Updater(self.workspace, api_root_for(src),
                                    "jiuyuecat", "windmoon_panel", "main",
                                    source=src)

    # ---------------- 状态 ----------------
    def _blank(self) -> dict:
        return {
            "success": False,
            "state": "idle", "progress": 0, "message": "",
            "current": self.current, "latest": "", "target": "",
            "error": "", "backup_path": "",
            "started_at": 0, "finished_at": 0,
        }

    def status(self) -> dict:
        with self._lock:
            return dict(self._state)

    def _set(self, **fields) -> None:
        with self._lock:
            self._state.update(fields)

    def _say(self, msg: str) -> None:
        if not msg:
            return
        self._set(message=msg)
        self._emit("INFO", msg)

    def _emit(self, level: str, msg: str) -> None:
        if self._log is None:
            return
        try:
            fn = getattr(self._log, level.lower(), None)
            (fn or self._log.info)(f"[面板更新] {msg}")
        except Exception:
            pass

    def _finish(self, state: str, message: str, **extra) -> None:
        with self._lock:
            self._state.update(state=state, message=message,
                               finished_at=int(time.time()), **extra)
        self._emit("error" if state == "error" else "info", message)

    def _busy(self) -> bool:
        return self._state["state"] in ("downloading", "installing")

    def _check_cancel(self) -> None:
        if self._cancel.is_set():
            raise DownloadCancelled()

    # ---------------- 控制 ----------------
    def start(self, target: str, source: Any = None) -> dict:
        """启动后台下载+安装，立即返回状态。已有任务在跑时抛 RuntimeError。

        ``source`` 给定时先切换到该源（仅在空闲时生效），确保本次检查/下载
        与面板里保存的源一致；状态字段集合不变。
        """
        if source is not None:
            self.set_source(source)          # 在加锁前调用，避免嵌套取锁
        with self._lock:
            if self._busy():
                raise RuntimeError("已经有一个更新任务在跑，等它结束或先取消")
            target = str(target or "").strip()
            if not target:
                raise RuntimeError("缺少目标版本号")
            self._cancel.clear()
            self._state = self._blank()
            self._state.update(state="downloading", target=target,
                               message="准备下载…", started_at=int(time.time()))
        self._thread = threading.Thread(target=self._run, args=(target,),
                                        name="wm-panel-update", daemon=True)
        self._thread.start()
        return self.status()

    def cancel(self) -> bool:
        """请求取消。返回 False 表示当前没有在跑的任务。"""
        with self._lock:
            if not self._busy():
                return False
            self._cancel.set()
        self._say("收到取消请求，正在停下…")
        return True

    def join(self, timeout: float | None = None) -> None:
        """等待后台线程结束（测试用；Web 端用 status() 轮询即可）。"""
        if self._thread is not None:
            self._thread.join(timeout)

    # ---------------- 后台主流程 ----------------
    def _run(self, target: str) -> None:
        zip_path: Path | None = None
        try:
            self.tmp_dir.mkdir(parents=True, exist_ok=True)

            def dl_progress(got: int, total: int) -> None:
                self._check_cancel()
                pct = int(got * 100 / total) if total else 0
                self._set(progress=min(pct, 99),
                          message=f"正在下载更新归档…（{got // 1024} KB）")

            self._set(state="downloading", progress=0, message="正在下载更新归档…")
            zip_path = self._updater.download_archive(
                self.tmp_dir, progress_cb=dl_progress,
                cancel_event=self._cancel)

            self._check_cancel()
            self._set(state="installing", progress=99, message="正在安装更新…")

            def install_progress(done: int, total: int) -> None:
                self._check_cancel()
                pct = int(done * 100 / total) if total else 100
                self._set(progress=99 + min(pct // 100, 1) if total else 100,
                          message=f"正在安装更新…（{done}/{total}）")

            with tempfile.TemporaryDirectory(prefix="wm-panel-extract-") as td:
                root = self._updater.extract_archive(zip_path, Path(td))
                rc = self._updater.sync_from_archive(
                    root, migrate=True, cancel_event=self._cancel,
                    progress_cb=install_progress)

            backup = self.workspace / "_backup"
            candidates = sorted(backup.glob("*"), key=lambda p: p.name) \
                if backup.is_dir() else []
            backup_path = str(candidates[-1]) if candidates else ""

            # 核对版本：必须等于用户选的 target（支持 -DEV 后缀）
            actual = read_panel_version_full(self.workspace) or ""
            if compare_versions(actual, target) != 0:
                raise _InstallError(
                    f"更新后版本号是 {actual or '未知'}，与目标 {target} 不一致；"
                    f"文件已覆盖，备份在 {backup_path or '（见 _backup/）'}，"
                    "请检查后再重启面板", backup_path)
            if rc != 0:
                raise RuntimeError(f"文件同步完成但有 {rc} 项问题，详见日志；"
                                   f"备份在 {backup_path or '（见 _backup/）'}")

            self._finish("done", f"更新已安装到 {target}。请手动重启面板使更新生效。",
                         progress=100, success=True, target=target,
                         current=actual, backup_path=backup_path)
        except DownloadCancelled:
            self._finish("error", "更新已取消", error="用户取消")
        except Exception as exc:
            if isinstance(exc, RuntimeError) and exc.args:
                message = str(exc.args[0])
            else:
                message = f"更新失败：{type(exc).__name__}: {exc}"
            backup = getattr(exc, "backup_path", "")
            if backup:
                self._set(backup_path=backup)
            self._finish("error", message, error=message)
        finally:
            if zip_path is not None:
                _quiet_remove(zip_path)


class _InstallError(RuntimeError):
    """安装失败并附带备份目录（供状态里的 backup_path 使用）。"""

    def __init__(self, message: str, backup_dir: str = ""):
        super().__init__(message)
        self.backup_dir = backup_dir


# ======================================================================
# CLI
# ======================================================================

def main() -> int:
    parser = argparse.ArgumentParser(description="Windmoon Panel 整仓更新工具（唯一更新引擎）")
    parser.add_argument("workspace", nargs="?",
                        default=str(Path(__file__).resolve().parent),
                        help="面板工作区目录（默认：update.py 所在目录）")
    parser.add_argument("--source", choices=SOURCES, default=DEFAULT_SOURCE,
                        help=f"更新源（默认 {DEFAULT_SOURCE}，只允许两个公开源）")
    parser.add_argument("--gitea-url", default=GITEE_API_ROOT,
                        help=f"仅为兼容保留的 API 根参数（默认 {GITEE_API_ROOT}；"
                             "不参与归档/raw/clone URL 构造）")
    parser.add_argument("--owner", default="jiuyuecat", help="仓库属主")
    parser.add_argument("--repo", default="windmoon_panel", help="仓库名")
    parser.add_argument("--branch", default="main", help="分支名")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--no-migrate", action="store_true",
                      help="只同步文件，不执行版本迁移")
    mode.add_argument("--migrate-only", action="store_true",
                      help="不下载不覆盖，只执行当前版本下尚未记录的迁移")
    mode.add_argument("--repair", action="store_true",
                      help="只修复上次更新造成的错位布局（不下载、不覆盖）")
    args = parser.parse_args()

    workspace = Path(args.workspace).resolve()
    if args.repair:
        try:
            return run_repair_only(workspace)
        except Exception as e:
            log("FATAL", str(e))
            return 1
    if args.migrate_only:
        try:
            return run_migrate_only(workspace)
        except Exception as e:
            log("FATAL", str(e))
            return 1

    updater = Updater(workspace, args.gitea_url, args.owner, args.repo, args.branch,
                      source=args.source)
    try:
        return updater.run(migrate=not args.no_migrate)
    except Exception as e:
        log("FATAL", str(e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
