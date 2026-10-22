#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PyPI 镜像源测速与选源（只用标准库）。

背景：pip 官方源在国内慢，但「国内的某个源」也不一定快 —— 同一台机器上拉同一个
playwright wheel，阿里云只有 0.6~0.8 MB/s，华为云 7~9 MB/s，能差十几倍。所以不
写死一个源，而是装包之前先并排测一遍，用最快的那个，失败就顺着往下换。

测速方式（贴近 pip 真实行为）：
  1. 取某个包的 simple 索引页，从里面拿一个真实 wheel 链接 —— 不能自己拼路径，
     各镜像的仓库布局都不一样（阿里云是 /pypi/packages/…，清华是 /packages/…）；
  2. 对这个 wheel 发 Range 请求只读前面一小段，算 字节数 / 耗时。

结果缓存到 data/pip_mirror.json（默认 12 小时），所以只有「真的要装包」时才付一次
几秒的测速成本；装好了再启动就直接读缓存，不联网。

环境变量：
  WINDMOON_PIP_INDEX     指定唯一源，跳过测速（特殊网络环境 / 测试用）
  WINDMOON_PIP_PROBE=0   不测速，按内置顺序用（仍是国内源优先）
"""

import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

USER_AGENT = "windmoon-panel-pip-mirror/1.0"

# 参与测速的国内源（顺序只是并列时的先后，实际按测速结果排）
MIRRORS = [
    ("华为云", "https://repo.huaweicloud.com/repository/pypi/simple/"),
    ("腾讯云", "https://mirrors.cloud.tencent.com/pypi/simple/"),
    ("南京大学", "https://mirror.nju.edu.cn/pypi/web/simple/"),
    ("中科大", "https://pypi.mirrors.ustc.edu.cn/simple/"),
    ("阿里云", "https://mirrors.aliyun.com/pypi/simple/"),
    ("清华大学", "https://pypi.tuna.tsinghua.edu.cn/simple/"),
]

# 不参与测速，永远排在最后当兜底：官方源在国内多数时候连不通或极慢，
# 测它纯属浪费启动时间（一测就要等满超时）。国内源都不行时才轮到它。
FALLBACK_MIRRORS = [
    ("PyPI 官方", "https://pypi.org/simple/"),
]

# 拿有几十兆 wheel 的包来测，小文件测出来的是延迟不是带宽
PROBE_PACKAGE = "playwright"
PROBE_FALLBACK_PACKAGES = ("pillow", "pip")
PROBE_BYTES = 1024 * 1024
PROBE_TIMEOUT = 5

CACHE_NAME = "pip_mirror.json"
CACHE_TTL = 12 * 3600


def _normalize(url: str) -> str:
    url = (url or "").strip()
    return url if url.endswith("/") else url + "/"


def _noop(_msg: str) -> None:
    pass


def _wheel_url(base: str, timeout: float) -> str:
    """从 simple 索引页里挑一个 wheel 链接（最新的那个版本）。"""
    for package in (PROBE_PACKAGE,) + PROBE_FALLBACK_PACKAGES:
        page = base + package + "/"
        try:
            req = urllib.request.Request(page, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                html = resp.read().decode("utf-8", "replace")
        except Exception:
            continue
        # 链接是相对的，并且常带 "#sha256=…" 片段（要去掉，否则 Range 请求带 hash 也能用，
        # 但 urljoin 之后看着脏）
        hrefs = re.findall(r'href="([^"#]+?\.whl)(?:#[^"]*)?"', html)
        if hrefs:
            return urllib.parse.urljoin(page, hrefs[-1])
    raise RuntimeError(f"索引里找不到 {PROBE_PACKAGE} 的 wheel 链接")


def probe_mirror(name: str, base: str, timeout: float = PROBE_TIMEOUT,
                 sample: int = PROBE_BYTES) -> dict:
    """测一个源：返回 {name, url, mbps, ...}；失败时 mbps 为 None。"""
    base = _normalize(base)
    result = {"name": name, "url": base, "mbps": None}
    try:
        wheel = _wheel_url(base, timeout)
        req = urllib.request.Request(wheel, headers={
            "User-Agent": USER_AGENT,
            "Range": f"bytes=0-{sample - 1}",
        })
        start = time.monotonic()
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read(sample)
        elapsed = max(time.monotonic() - start, 1e-6)
        got = len(data)
        if got < 4096:
            result["error"] = f"只收到 {got} 字节"
            return result
        result["bytes"] = got
        result["seconds"] = round(elapsed, 2)
        result["mbps"] = round(got / elapsed / 1e6, 2)
    except Exception as e:
        result["error"] = f"{type(e).__name__}: {e}"[:120]
    return result


def probe_all(mirrors=None, log=_noop, timeout: float = PROBE_TIMEOUT,
              sample: int = PROBE_BYTES) -> list:
    """并发测所有源，按从快到慢排（测不出来的排最后）。"""
    mirrors = mirrors or MIRRORS
    results = [None] * len(mirrors)

    def work(index, name, base):
        results[index] = probe_mirror(name, base, timeout, sample)

    threads = []
    for i, (name, base) in enumerate(mirrors):
        t = threading.Thread(target=work, args=(i, name, base), daemon=True)
        t.start()
        threads.append(t)

    deadline = time.monotonic() + timeout + 2
    for t in threads:
        t.join(max(0.05, deadline - time.monotonic()))

    out = []
    for i, (name, base) in enumerate(mirrors):
        item = results[i] or {"name": name, "url": _normalize(base), "mbps": None,
                              "error": "测速超时"}
        out.append(item)
    out.sort(key=lambda r: (r["mbps"] is None, -(r["mbps"] or 0)))
    for item in out:
        if item["mbps"] is None:
            log(f"  {item['name']}：不可用（{item.get('error', '未知原因')}）")
        else:
            log(f"  {item['name']}：{item['mbps']} MB/s（{item['bytes'] // 1024} KB / "
                f"{item['seconds']}s）")
    return out


def _cache_path(root) -> Path:
    return Path(root) / "data" / CACHE_NAME


def _load_cache(root) -> list:
    try:
        data = json.loads(_cache_path(root).read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(data, dict) or data.get("version") != 1:
        return []
    if time.time() - float(data.get("probed_at") or 0) > CACHE_TTL:
        return []
    results = data.get("results")
    if not isinstance(results, list) or not results:
        return []
    return [r for r in results if isinstance(r, dict) and r.get("url")]


def _save_cache(root, results: list) -> None:
    path = _cache_path(root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 1, "probed_at": int(time.time()), "results": results}
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        pass


def rank_indexes(root=None, log=None, force: bool = False,
                 timeout: float = PROBE_TIMEOUT, sample: int = PROBE_BYTES) -> list:
    """返回按速度排好的源列表（最快在前）。列表每个元素含 name / url / mbps。

    末尾一定跟着 FALLBACK_MIRRORS（官方源），保证「国内全挂了」时还有源可用。
    """
    say = log or _noop
    env = (os.environ.get("WINDMOON_PIP_INDEX") or "").strip()
    if env:
        return [{"name": "指定的源（WINDMOON_PIP_INDEX）", "url": _normalize(env), "mbps": None}]

    fallbacks = [{"name": n, "url": _normalize(u), "mbps": None} for n, u in FALLBACK_MIRRORS]

    if os.environ.get("WINDMOON_PIP_PROBE", "").strip().lower() in ("0", "false", "no", "off"):
        return [{"name": n, "url": _normalize(u), "mbps": None} for n, u in MIRRORS] + fallbacks

    if root and not force:
        cached = _load_cache(root)
        if cached:
            return cached + fallbacks

    say(f"正在测速 {len(MIRRORS)} 个 PyPI 源…")
    results = probe_all(log=say, timeout=timeout, sample=sample)
    if root and any(r.get("mbps") for r in results):
        _save_cache(root, results)
    return results + fallbacks


def first_index(root=None, log=None, **kwargs) -> str:
    """只想要一个最快的源。"""
    ranked = rank_indexes(root, log=log, **kwargs)
    return ranked[0]["url"]
