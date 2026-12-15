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
  2. 对这个 wheel 发 Range 请求只读前面 8MB，算 字节数 / 耗时。

竞速模式：所有源同时开测，谁先成功读完 8MB 就立刻用谁，不等其它慢节点；失败的
源（超时 / 异常 / 测不出速度）不参与。每次调用都重新测，不读也不写缓存 —— 网络
环境会变，缓存会选到「小样本快、大文件限速」的源。

环境变量：
  WINDMOON_PIP_INDEX     指定唯一源，跳过测速（特殊网络环境 / 测试用）
  WINDMOON_PIP_PROBE=0   不测速，按内置顺序用（仍是国内源优先）
"""

import os
import queue
import re
import threading
import time
import urllib.parse
import urllib.request

USER_AGENT = "windmoon-panel-pip-mirror/1.0"

# 参与测速的国内源（顺序只是并发启动的先后，实际由竞速结果决定谁胜出）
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

# 拿有几十兆 wheel 的包来测，小文件测出来的是延迟不是带宽；样本取 8MB，
# 慢源（如阿里云对 playwright 限速 0.5MB/s）才会明显落后，快源半秒左右就完成。
PROBE_PACKAGE = "playwright"
PROBE_FALLBACK_PACKAGES = ("pillow", "pip")
PROBE_BYTES = 8 * 1024 * 1024
PROBE_TIMEOUT = 12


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
    """竞速测速：所有源并发，第一个成功测完的源立刻胜出返回，不等其它慢源。

    返回列表通常只有一个元素（胜出的源）；全部失败时返回空列表，由调用方兜底。
    失败的源（超时 / 异常 / mbps 为 None）不会进入结果队列。拿到首胜后设置 stop，
    其余线程是 daemon 且不再写入队列，不阻塞进程退出。
    """
    mirrors = mirrors or MIRRORS
    winner_q = queue.Queue()
    stop = threading.Event()

    def work(name, base):
        result = probe_mirror(name, base, timeout, sample)
        # 只有真正测出速度的源才算成功；首胜产生后其它线程不再往队列写。
        if result.get("mbps") is not None and not stop.is_set():
            winner_q.put(result)

    for name, base in mirrors:
        threading.Thread(target=work, args=(name, base), daemon=True).start()

    # 最坏等到超时上限；期间只要有一个源成功就立刻取走返回。失败源不会 put，
    # 于是自然继续等下一个成功的源。
    deadline = time.monotonic() + timeout + 2
    try:
        winner = winner_q.get(timeout=max(0.05, deadline - time.monotonic()))
    except queue.Empty:
        return []
    stop.set()

    log(f"竞速选中 {winner['name']}：{winner['mbps']} MB/s"
        f"（{winner['bytes'] // 1024} KB / {winner['seconds']}s）")
    return [winner]


def rank_indexes(root=None, log=None, force: bool = False,
                 timeout: float = PROBE_TIMEOUT, sample: int = PROBE_BYTES) -> list:
    """返回源列表（每个元素含 name / url / mbps / bytes / seconds）。

    每次调用都实时竞速测速，不读也不写 data/pip_mirror.json。竞速模式通常只返回
    一个源；末尾仍带 FALLBACK_MIRRORS（官方源），保证国内源全挂时调用方还有兜底。
    root / force 仅为兼容既有调用方保留，现已不使用。
    """
    say = log or _noop
    env = (os.environ.get("WINDMOON_PIP_INDEX") or "").strip()
    if env:
        return [{"name": "指定的源（WINDMOON_PIP_INDEX）", "url": _normalize(env), "mbps": None}]

    fallbacks = [{"name": n, "url": _normalize(u), "mbps": None} for n, u in FALLBACK_MIRRORS]

    if os.environ.get("WINDMOON_PIP_PROBE", "").strip().lower() in ("0", "false", "no", "off"):
        return [{"name": n, "url": _normalize(u), "mbps": None} for n, u in MIRRORS] + fallbacks

    say(f"正在竞速测速 {len(MIRRORS)} 个 PyPI 源…")
    results = probe_all(log=say, timeout=timeout, sample=sample)
    return results + fallbacks
