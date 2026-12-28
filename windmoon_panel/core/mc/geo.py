"""
IP 地理位置（离线 ip2region v4）
================================

用 ip2region 的 xdb 文件离线解析 IP，不联网、不依赖第三方服务。数据文件放在
`data/mc/geoip/ip2region_v4.xdb`（约 11 MB，运行时目录，更新面板不会删）。

第一次用到时如果文件不存在，面板会尝试从一个固定地址下载；下载失败也不影响
其它功能 —— 地理页会显示「地理库未安装」，玩家国家留空。

ip2region 的解析结果是竖线分隔的中文串：

    中国|0|广东省|深圳市|电信
    美国|0|加利福尼亚州|洛杉矶|0
    0|0|0|0|0                 ← 内网/未知

这里把「0」当成空串，省份/城市拆开方便页面展示。
"""

import ipaddress
import os
import threading
import urllib.request

from .geoip import searcher, util

#: 下载源（按顺序尝试）。jsdelivr 在国内一般可达；失败时用户也可以手动放文件。
_XDB_URLS = (
    "https://cdn.jsdelivr.net/gh/lionsoul2014/ip2region@master/data/ip2region_v4.xdb",
    "https://raw.githubusercontent.com/lionsoul2014/ip2region/master/data/ip2region_v4.xdb",
)

_XDB_NAME = "ip2region_v4.xdb"

_lock = threading.Lock()
_searcher = None
_path = ""
_log = None


def bind(data_dir: str, log=None) -> None:
    """由 service.init() 调用：定下数据文件位置（不阻塞下载）。"""
    global _path, _log
    _path = os.path.join(data_dir, "geoip", _XDB_NAME)
    _log = log


def available() -> bool:
    return os.path.isfile(_path) if _path else False


def ensure_download(block: bool = False) -> bool:
    """确保 xdb 存在。默认后台线程下载，不阻塞页面请求。"""
    if not _path or os.path.isfile(_path):
        return True
    folder = os.path.dirname(_path)
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        return False

    def _fetch():
        tmp = _path + ".part"
        for url in _XDB_URLS:
            try:
                with urllib.request.urlopen(url, timeout=60) as resp:
                    with open(tmp, "wb") as out:
                        while True:
                            chunk = resp.read(1024 * 256)
                            if not chunk:
                                break
                            out.write(chunk)
                os.replace(tmp, _path)
                if _log:
                    _log.info(f"地理库已下载: {_path}")
                return
            except Exception as exc:
                if _log:
                    _log.warning(f"地理库下载失败（{url}）: {type(exc).__name__}: {exc}")
        try:
            os.remove(tmp)
        except OSError:
            pass

    if block:
        _fetch()
        return os.path.isfile(_path)
    threading.Thread(target=_fetch, name="wm-geoip-download", daemon=True).start()
    return False


def _get() -> "searcher.Searcher | None":
    global _searcher
    if _searcher is not None:
        return _searcher
    if not available():
        return None
    with _lock:
        if _searcher is None:
            try:
                # 用内存缓冲模式：xdb 约 11 MB，一次性读进不可变 bytes 后
                # Searcher.read() 只是切片，不像文件句柄那样共享 seek/read 游标，
                # 渲染/IO 线程池里并发 lookup 不会互相串位，也免去全局大锁。
                with open(_path, "rb") as f:
                    _searcher = searcher.new_with_buffer(util.IPv4, f.read())
            except Exception as exc:
                if _log:
                    _log.warning(f"地理库加载失败: {type(e).__name__}: {exc}")
                return None
    return _searcher



def _clean(part: str) -> str:
    return "" if part in ("", "0", "未知") else part


def lookup(ip: str) -> dict:
    """返回 {country, province, city, isp, code}；解析不了返回空值。"""
    ip = str(ip or "").strip()
    if not ip:
        return {"country": "", "province": "", "city": "", "isp": "", "code": ""}
    try:
        addr = ipaddress.ip_address(ip)
        if (addr.is_private or addr.is_loopback or addr.is_link_local
                or addr.is_multicast or addr.is_reserved):
            return {"country": "", "province": "", "city": "", "isp": "", "code": ""}
    except ValueError:
        return {"country": "", "province": "", "city": "", "isp": "", "code": ""}
    s = _get()
    if s is None:
        return {"country": "", "province": "", "city": "", "isp": "", "code": ""}
    try:
        raw = s.search(ip)
    except Exception:
        return {"country": "", "province": "", "city": "", "isp": "", "code": ""}
    parts = (raw or "").split("|")
    while len(parts) < 5:
        parts.append("")
    return {
        "country": _clean(parts[0]),
        "province": _clean(parts[1]),
        "city": _clean(parts[2]),
        "isp": _clean(parts[3]),
        "code": _clean(parts[4]).lower(),
    }
