"""
图片模板引擎
============

EasyBot 的图片模板是**一整套前端应用**（Vue + Vite 打包），不是一段 HTML 片段。
所以这里做的不是「套一个模板字符串」，而是**把模板包当静态站点托管起来，再让
无头浏览器去访问它**：

    ┌─ 面板 Flask（这个文件提供的 /template/* 路由）
    │     /template/proxy/<包id>/...      原样吐出模板包里的文件
    │     /template/api/<包id>/options    模板保存自己的配置（kvs）
    │     /template/api/<包id>/placeholder 解析 PAPI 变量（%player_name% 这类）
    └─ 渲染时注入 __internal_get_context()，模板靠它拿到「这次渲染的上下文」

## 为什么必须是「托管 + 浏览器访问」而不是「读 HTML 串塞进浏览器」

模板包里的资源引用全是相对路径（`./assets/info.html-xxx.js`），而且它的 JS 是
ES module、还会回头请求 `/template/api/...`。用 `set_content` 塞一段 HTML 串的话，
相对路径的基准变成 `about:blank`，module 也加载不了 —— 模板会白屏。所以必须让
浏览器按真实 URL（`http://127.0.0.1:面板端口/template/proxy/...`）去取。

`/template/proxy/` 与 `/template/api/` 这两个路径是**照 EasyBot 原样**实现的：
模板包的 JS 里硬编码了这两个前缀（`we()` 从 `location.pathname` 里正则提取包 id），
换成别的路径模板就找不到自己的 id 了。

## 上下文注入

模板里那句

    typeof __internal_get_context != "function" ? {预览假数据} : JSON.parse(await __internal_get_context())

是它能同时当「设置页预览」和「真渲染」用的开关。我们渲染时注入真的那个函数，
返回本次渲染的上下文（谁触发的、绑没绑、哪个玩家、哪个服务器），模板就画真数据。

## 关键词触发

`dp/template_keywords.json` 的结构照搬：

    {"kvs": {"<包id>": [{"key": "<模板key>", "keywords": [
        {"token": "<服务器id>", "key": "关键词", "is_regex": false}], …}]}}

**关键点：关键词是挂在「模板 + 服务器」上的**。同一个模板在不同服务器上可以有
不同的关键词（`原版服个人信息1` / `地皮服个人信息1`），运行时按玩家所在服务器
挑对应的那一条。
"""

import io
import json
import os
import posixpath
import re
import shutil
import time
import uuid
import zipfile
from typing import Optional, Tuple

from . import ctx, db, settings

# ======================================================================
# 模板包目录
# ======================================================================

# 一个包最多允许多少文件 / 多大（防手滑上传一个几 G 的压缩包把面板塞爆）
_MAX_FILES = 2000
_MAX_TOTAL = 64 * 1024 * 1024

# 文件名里不允许出现的东西（Windows 上还额外不允许 \ / : * ? " < > |）
_BAD_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def package_root() -> str:
    """模板包根目录：`<面板根>/data/mc/templates`（用户上传与内置种子都在这里）。"""
    root = ctx.templates_dir()
    if root and not os.path.isdir(root):
        os.makedirs(root, exist_ok=True)
    return root


def package_dir(pid: str) -> str:
    """某个包的目录。**做了路径穿越检查** —— 包 id 是从页面上来的。"""
    pid = str(pid or "").strip()
    if not pid or _BAD_NAME.search(pid) or pid in (".", ".."):
        return ""
    root = package_root()
    path = os.path.abspath(os.path.join(root, pid))
    if os.path.dirname(path) != os.path.abspath(root):
        return ""
    return path


# ======================================================================
# manifest
# ======================================================================

def read_manifest(path: str) -> Optional[dict]:
    """读一个包的 manifest.json。读不出来/格式不对返回 None（当作不是模板包）。"""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not data.get("id"):
        return None
    return data


def normalize_manifest(raw: dict, folder: str) -> dict:
    """把 manifest 洗成面板内部用的形状，同时**保留原始字段**。

    洗的目的只有一个：页面上不要出现 `undefined`。raw 原样留着（`_raw`），
    将来要拿哪个字段不至于回头改这里。
    """
    templates = []
    for item in (raw.get("template") or []):
        if not isinstance(item, dict) or not item.get("key") or not item.get("path"):
            continue
        templates.append({
            "key": str(item.get("key")),
            "name": str(item.get("name") or item.get("key")),
            "path": str(item.get("path")),
            # width 是**渲染宽度**（模板自报的），0 表示让它自己撑
            "width": int(item.get("width") or 0),
            "settings_path": str((item.get("settings") or {}).get("path") or ""),
            "settings_allow": bool((item.get("settings") or {}).get("allow")),
        })

    settings_block = raw.get("settings") or {}
    authors = raw.get("author") or []
    if isinstance(authors, str):
        authors = [authors]
    tags = raw.get("tag") or []
    if isinstance(tags, str):
        tags = [tags]

    return {
        "id": str(raw.get("id") or folder),
        "name": str(raw.get("name") or folder),
        "description": str(raw.get("description") or ""),
        "version": str(raw.get("version") or ""),
        "authors": [str(a) for a in authors],
        "tags": [str(t) for t in tags],
        "icon": str(raw.get("icon") or ""),
        "dependencies": [str(d) for d in (raw.get("dependencies") or [])],
        # 包级设置页（EasyBot 里是「这套模板的全局配置」）
        "settings_path": str(settings_block.get("path") or ""),
        "settings_allow": bool(settings_block.get("allow")),
        "templates": templates,
        "folder": folder,
        "_raw": raw,
    }


#: list_packages 的进程内缓存。这条是**热路径**：每条群消息的关键词匹配
#: （match_on_message）和关键词汇总（keyword_summary）都会扫一遍模板目录，
#: 不缓存的话每次都是全量 os.walk + 逐文件 stat。门控是指纹 —— 目录一变就失效，
#: 改包/装包/删包立刻生效，不需要任何手动刷新。
_pkg_cache = {"fp": None, "full": None, "lite": None}


def _root_fingerprint() -> tuple:
    """模板目录的轻量指纹：根目录 + 各一级子目录 + 各包的直接子项的 (mtime, size)。

    只做两层的 scandir/stat（一次系统调用就能拿到全部条目的 stat），不做递归
    walk —— 这正是要省掉的开销。包内**深层**文件的原地改写（不增删条目、不动
    上层目录 mtime）探测不到，但装包/删包/改 manifest 这类常规变动都盖得住。
    """
    root = package_root()
    fp = []
    try:
        st = os.stat(root)
        fp.append(("", st.st_mtime, st.st_size))
        entries = sorted(os.scandir(root), key=lambda e: e.name)
    except OSError:
        return ()
    for entry in entries:
        try:
            st = entry.stat()
            fp.append((entry.name, st.st_mtime, st.st_size))
        except OSError:
            continue
        if entry.is_dir():
            # 包目录的直接子项也进指纹：改 manifest.json、换模板文件这类
            # 「只改内容、不增删条目」的操作不会动包目录自身的 mtime。
            try:
                subs = sorted(os.scandir(entry.path), key=lambda e: e.name)
            except OSError:
                continue
            for sub in subs:
                try:
                    sst = sub.stat()
                    fp.append((f"{entry.name}/{sub.name}", sst.st_mtime, sst.st_size))
                except OSError:
                    continue
    return tuple(fp)


def list_packages(with_sizes: bool = True) -> list:
    """扫描模板包目录，返回所有**能认出来的**包。

    认不出来（没有 manifest.json / manifest 是坏的）的目录不返回，但会记进
    `broken` —— 页面上要能告诉用户「这里有个目录我没看懂」，而不是静默无视。

    with_sizes: False 走轻量路径，不算每个包的 mtime/size（那要递归 walk 整个包）。
    关键词匹配只需要 id → manifest，用 False；页面列表要显示大小，用默认 True。
    两种结果各缓存一份，共享同一个目录指纹门控。
    """
    fp = _root_fingerprint()
    key = "full" if with_sizes else "lite"
    if _pkg_cache["fp"] == fp and _pkg_cache[key] is not None:
        return _pkg_cache[key]

    out, broken = [], []
    for name in sorted(os.listdir(package_root())):
        path = os.path.join(package_root(), name)
        if not os.path.isdir(path):
            continue
        manifest_path = os.path.join(path, "manifest.json")
        if not os.path.isfile(manifest_path):
            broken.append({"folder": name, "reason": "没有 manifest.json"})
            continue
        raw = read_manifest(manifest_path)
        if raw is None:
            broken.append({"folder": name, "reason": "manifest.json 读不出来或缺少 id"})
            continue
        item = normalize_manifest(raw, name)
        if with_sizes:
            item["mtime"] = _dir_mtime(path)
            item["size"] = _dir_size(path)
        out.append(item)

    result = (out, broken)
    if _pkg_cache["fp"] != fp:
        # 目录变了：两份缓存一起作废（指纹还没变的话另一份仍然新鲜，可以留着）
        _pkg_cache["full"] = None
        _pkg_cache["lite"] = None
        _pkg_cache["fp"] = fp
    _pkg_cache[key] = result
    return result


def get_package(pid: str) -> Optional[dict]:
    path = package_dir(pid)
    if not path:
        return None
    manifest_path = os.path.join(path, "manifest.json")
    raw = read_manifest(manifest_path)
    if raw is None:
        return None
    item = normalize_manifest(raw, os.path.basename(path))
    item["mtime"] = _dir_mtime(path)
    item["size"] = _dir_size(path)
    item["has_viewport_protocol"] = package_has_viewport_protocol(
        path, (item["mtime"], item["size"]))
    return item


def get_template(pid: str, key: str) -> Optional[dict]:
    """取一个包里的某个模板（连包信息一起返回）。"""
    pkg = get_package(pid)
    if not pkg:
        return None
    for item in pkg["templates"]:
        if item["key"] == str(key):
            return {"package": pkg, "template": item}
    return None


def _dir_size(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def _dir_mtime(path: str) -> float:
    newest = 0.0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                newest = max(newest, os.path.getmtime(os.path.join(root, name)))
            except OSError:
                pass
    return newest


# ======================================================================
# 安装 / 删除
# ======================================================================


def install_zip(data: bytes, *, overwrite: bool = False) -> dict:
    """从 zip 字节装一个模板包。

    压缩包的结构两种都认：根目录直接是 manifest.json，或者外面套一层同名目录
    （从 GitHub 下下来的包基本都是后者）。返回 `{ok, id, name, message}`。

    **先解到临时目录再整体搬过去**：解压到一半失败了也不会在模板目录里留一个
    半成品 —— 那种目录页面上会显示成「坏包」，还得用户手动删。
    """
    import io
    import tempfile

    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        return {"ok": False, "message": f"这不是一个 zip 压缩包：{e}"}

    names = zf.namelist()
    if len(names) > _MAX_FILES:
        return {"ok": False, "message": f"压缩包里文件太多（{len(names)} 个，上限 {_MAX_FILES}）"}
    total = sum(getattr(i, "file_size", 0) for i in zf.infolist())
    if total > _MAX_TOTAL:
        return {"ok": False, "message": f"压缩包太大（{total // 1048576}MB，上限 {_MAX_TOTAL // 1048576}MB）"}

    # 找 manifest.json 在哪一层
    manifest_name = ""
    for name in names:
        parts = [p for p in name.split("/") if p]
        if parts and parts[-1] == "manifest.json":
            if len(parts) == 1:
                manifest_name = name
                break
            if len(parts) == 2:            # 套了一层目录
                manifest_name = name
                break
    if not manifest_name:
        return {"ok": False, "message": "压缩包里没有 manifest.json，不是模板包"}
    prefix = posixpath.dirname(manifest_name)

    tmp = tempfile.mkdtemp(prefix="wm-tpl-")
    try:
        for info in zf.infolist():
            if info.is_dir():
                continue
            norm = posixpath.normpath(info.filename)
            # 路径穿越（zip slip）检查：条目名里有 .. 或者绝对路径就跳过
            if norm.startswith("../") or norm.startswith("/") or ".." in norm.split("/"):
                continue
            if prefix:
                if not norm.startswith(prefix + "/"):
                    continue
                rel = norm[len(prefix) + 1:]
            else:
                rel = norm
            if not rel:
                continue
            target = os.path.join(tmp, *[p for p in rel.split("/") if p not in ("", ".")])
            if not os.path.abspath(target).startswith(os.path.abspath(tmp)):
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)

        raw = read_manifest(os.path.join(tmp, "manifest.json"))
        if raw is None:
            return {"ok": False, "message": "manifest.json 读不出来或缺少 id 字段"}
        pid = str(raw.get("id") or "").strip()
        if not pid or _BAD_NAME.search(pid):
            return {"ok": False, "message": f"包 id 不合法：{pid!r}"}

        target_dir = package_dir(pid)
        if not target_dir:
            return {"ok": False, "message": f"包 id 不合法：{pid!r}"}
        if os.path.exists(target_dir):
            if not overwrite:
                return {"ok": False, "conflict": True, "id": pid,
                        "name": str(raw.get("name") or pid),
                        "message": f"已经装过「{raw.get('name') or pid}」了。"
                                   "要覆盖就再点一次「覆盖安装」"}
            shutil.rmtree(target_dir)
        # 同分区内 rename 是原子的；跨分区会失败，那就退回复制
        try:
            os.rename(tmp, target_dir)
            tmp = ""
        except OSError:
            shutil.copytree(tmp, target_dir)
        item = get_package(pid)
        return {"ok": True, "id": pid, "name": item["name"] if item else pid,
                "templates": len(item["templates"]) if item else 0,
                "message": f"已安装「{item['name'] if item else pid}」"
                           f"（{len(item['templates']) if item else 0} 个模板）"}
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


def export_zip(pid: str) -> Optional[Tuple[bytes, str]]:
    """把一个模板包打成 zip，供浏览器下载。返回 `(zip字节, 文件名)`。

    打出来的包跟 `install_zip` 吃的布局一致：根目录直接是 manifest.json + 资源，
    所以导出的 zip 能原样再导回来。只含模板包自身的文件 —— 关键词、模板设置这些
    存在 kvs 里的运行时配置不属于包，不会混进去。包不存在/目录里没有 manifest.json
    时返回 None。
    """
    root = package_dir(pid)          # 已做 pid 校验与路径穿越防护
    if not root or not os.path.isdir(root):
        return None
    raw = read_manifest(os.path.join(root, "manifest.json"))
    if raw is None:
        return None

    root_abs = os.path.abspath(root)
    buf = io.BytesIO()
    count, total = 0, 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for base, dirs, files in os.walk(root):
            # 符号链接目录不跟进去，避免顺着链接把包外的文件打进来
            dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(base, d))]
            for name in files:
                path = os.path.join(base, name)
                if os.path.islink(path):
                    continue
                path_abs = os.path.abspath(path)
                # 二次防逃逸：归一化后必须仍在包目录内
                if os.path.commonpath([root_abs, path_abs]) != root_abs:
                    continue
                try:
                    total += os.path.getsize(path)
                except OSError:
                    continue
                count += 1
                # 复用安装侧的体量上限，别导一个 install_zip 自己都拒收的包出来
                if count > _MAX_FILES or total > _MAX_TOTAL:
                    return None
                arcname = os.path.relpath(path_abs, root_abs).replace(os.sep, "/")
                # zf.write 直接读原始字节：manifest.json 原样保留，不重新序列化
                zf.write(path, arcname)

    name = str(raw.get("name") or pid)
    version = str(raw.get("version") or "")
    stem = name + ("-" + version if version else "")
    stem = _BAD_NAME.sub("_", stem).strip(" .") or str(pid)
    return buf.getvalue(), stem + ".zip"


def delete_package(pid: str) -> dict:
    """删掉一个模板包。连它的关键词与模板设置一起清掉。

    设置一起清是有意的：包删了再装回来，那些设置对应的模板可能已经不是同一个了
    （key 相同内容不同），留着就是隐患。页面上会提示这一点。
    """
    path = package_dir(pid)
    if not path or not os.path.isdir(path):
        return {"ok": False, "message": "这个模板包不存在"}
    # 旧 EasyBot id 下的配置也一起清；否则同名包重新装回来会「继承」上一份设置。
    doomed = [str(pid)] + _legacy_pids(pid)
    shutil.rmtree(path, ignore_errors=True)

    kvs = dict((settings.get("template_keywords") or {}).get("kvs") or {})
    changed = False
    for old in doomed:
        if kvs.pop(old, None) is not None:
            changed = True
    if changed:
        settings.save("template_keywords", {"kvs": kvs})
    data = dict((settings.get("template_settings") or {}).get("data") or {})
    changed = False
    for old in doomed:
        if data.pop(old, None) is not None:
            changed = True
    if changed:
        settings.save("template_settings", {"data": data})
    return {"ok": True, "message": "模板包已删除（它的关键词与设置也一并清掉了）"}


# ======================================================================
# 托管：给浏览器吐模板包里的文件
# ======================================================================


def resolve_asset(pid: str, rel: str) -> Optional[str]:
    """把 `/template/proxy/<pid>/<rel>` 映射到磁盘文件。

    这是**公开路由**（无头浏览器没有面板登录态），所以路径穿越检查必须做死：
    归一化之后必须仍在包目录里，否则返回 None。

    ## single_file_router：路径不是文件时回落到 index.html

    有的模板包（`manifest.json` 里 `"single_file_router": true`）是**单页应用**：
    它的模板路径是**前端路由**不是文件 —— 玩家信息模板就是这种，`info` 的
    `path` 写的是 `/player`、设置页写的是 `/player_options`，包里根本没有叫
    `player` 的文件，靠 React Router 根据 `location.pathname` 显示对应界面。
    所以这类包请求「不存在、也不带扩展名」的路径要吐 index.html，否则无头浏览器
    打开 `/player` 拿到 404，表现是「出图一片空白」。
    """
    root = package_dir(pid)
    if not root or not os.path.isdir(root):
        return None
    rel = posixpath.normpath("/" + str(rel or "").replace("\\", "/")).lstrip("/")
    if not rel or rel == ".":
        rel = "index.html"
    if ".." in rel.split("/") or rel.startswith("/"):
        return None
    path = os.path.abspath(os.path.join(root, *rel.split("/")))
    if not path.startswith(os.path.abspath(root) + os.sep):
        return None
    if os.path.isfile(path):
        return path

    # 带扩展名的（js/css/png）找不到就是找不到 —— 不能拿 index.html 顶替，
    # 那会让浏览器把 HTML 当 JS 解析，报一个指向不明的语法错误。
    if os.path.splitext(rel)[1]:
        return None
    if not _is_single_file_router(root):
        return None
    index = os.path.join(root, "index.html")
    return index if os.path.isfile(index) else None


def _is_single_file_router(root: str) -> bool:
    """这个包是不是单页应用（manifest 里 `single_file_router: true`）。"""
    raw = read_manifest(os.path.join(root, "manifest.json")) or {}
    return bool(raw.get("single_file_router"))


#: 模板包自己实现的 EasyBot viewport 上报协议标志。模板在渲染完成后调用
#: `__internal_set_viewport({width, height})`，宿主据此把无头浏览器视口改成
#: 卡片实际尺寸再截图（否则会带一圈页面空白/黑边）。
_VIEWPORT_PROTOCOL_RE = re.compile(
    rb"(?<![A-Za-z0-9_$])__internal_set_viewport(?![A-Za-z0-9_$])")
_VIEWPORT_SCAN_EXTS = (".html", ".htm", ".js", ".mjs", ".cjs")

#: 包目录 → ((mtime, size), bool)。get_package 每次都要算 mtime/size，
#: 这里用同一份指纹做缓存，避免每次渲染都重新读一遍包里的 JS。
_viewport_protocol_cache = {}


def _file_has_viewport_protocol(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return False
    return bool(_VIEWPORT_PROTOCOL_RE.search(data))


def package_has_viewport_protocol(root: str, fingerprint=None) -> bool:
    """扫描模板包**自身文件**，判断它是否实现了 EasyBot viewport 协议。

    只扫 `.html` / `.js` 等模板源码；面板注入的 `window.__wm_viewport` 不在
    包目录里，不会参与判断。匹配用标识符边界，`__wm_...` 之类的名字即使
    出现在模板里也不会被误判成 `__internal_set_viewport`。

    fingerprint 传 `(mtime, size)` 可复用 get_package 已算好的结果；
    不传则现场计算。结果按包目录缓存，包内容变化（覆盖安装）后指纹变化自动失效。
    """
    if not root or not os.path.isdir(root):
        return False
    root = os.path.abspath(root)
    if fingerprint is None:
        fingerprint = (_dir_mtime(root), _dir_size(root))
    cached = _viewport_protocol_cache.get(root)
    if cached is not None and cached[0] == fingerprint:
        return cached[1]

    found = False
    for base, _dirs, files in os.walk(root):
        for name in files:
            if not name.lower().endswith(_VIEWPORT_SCAN_EXTS):
                continue
            if _file_has_viewport_protocol(os.path.join(base, name)):
                found = True
                break
        if found:
            break
    _viewport_protocol_cache[root] = (fingerprint, found)
    return found


_MIME = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".txt": "text/plain; charset=utf-8",
    ".map": "application/json; charset=utf-8",
}


def mime_of(path: str) -> str:
    return _MIME.get(os.path.splitext(path)[1].lower(), "application/octet-stream")


# ======================================================================
# 模板设置（kvs）与关键词
# ======================================================================

def _canonical_server_token(token: str) -> str:
    """把关键词里的服务器 token 归一成面板的服务器 id。

    迁移时 `template_keywords` 里的旧 Token 已经换成面板 id，所以这里只需
    原样返回；只有手改配置留下旧值时才对不上，保存时会被 `clean_keywords`
    丢掉。
    """
    return str(token or "")


def _normalize_keyword_item(item: dict) -> dict:
    """复制一份关键词配置，顺手把服务器 token 归一化、补上权限档。"""
    out = dict(item)
    words = []
    for word in (item.get("keywords") or []):
        if not isinstance(word, dict):
            continue
        w = dict(word)
        w["token"] = _canonical_server_token(w.get("token"))
        words.append(w)
    out["keywords"] = words
    out["permission"] = _permission_of(item.get("permission"))
    # 老配置没这个字段时按 EasyBot 的默认值（开）处理，别因为缺字段就静默关掉。
    out["multipleAccountTips"] = item.get("multipleAccountTips", True) is not False
    return out


def _legacy_pids(pid: str) -> list:
    """找这个包在 EasyBot 时代的旧包 id（只读兼容用）。

    迁移时 EasyBot 的模板配置是按它自己的「模板运行时 UUID」存的，而面板用
    `manifest.json` 的包 id。两者没有映射表，只能按**模板 key** 认：旧包里
    出现过与当前包完全相同的模板 key 组合，就把它当成同一个包的旧配置。
    EasyBot 的玩家信息模板（旧 id `301b...`，key `info`）和图片模板套装
    （旧 id `38bb...`，key `info_1`）都是这么对上的。

    只用来**读**旧配置；保存一律写当前包 id。这样既不用改历史数据，也不会让
    旧 id 在页面上再出现。
    """
    pkg = get_package(pid)
    if not pkg:
        return []
    keys = {str(t.get("key") or "") for t in pkg["templates"] if t.get("key")}
    if not keys:
        return []
    kvs = (settings.get("template_keywords") or {}).get("kvs") or {}
    out = []
    for old_pid, items in kvs.items():
        old_pid = str(old_pid)
        if old_pid == str(pid) or get_package(old_pid):
            continue
        old_keys = {str(i.get("key") or "") for i in (items or [])
                    if isinstance(i, dict) and i.get("key")}
        if old_keys == keys:
            out.append(old_pid)
    return out


def options_of(pid: str, key: str = "options") -> Optional[str]:
    """读模板自己存的一段配置。模板的 JS 调 `/template/api/<id>/options?key=`
    拿到的就是这个函数的返回值（**原样字符串** —— 它的约定就是这样，
    不替它解析成对象）。没存过返回 None。

    先读当前包 id；没有再回退到 EasyBot 旧包 id（见 `_legacy_pids`）。
    """
    data = (settings.get("template_settings") or {}).get("data") or {}
    for candidate in [str(pid)] + _legacy_pids(pid):
        item = data.get(candidate) or {}
        kvs = item.get("kvs") or {}
        if str(key) in kvs:
            value = kvs.get(str(key))
            return None if value is None else str(value)
    return None


def save_options(pid: str, key: str, value: str) -> None:
    data = dict((settings.get("template_settings") or {}).get("data") or {})
    item = dict(data.get(str(pid)) or {})
    kvs = dict(item.get("kvs") or {})
    kvs[str(key)] = str(value)
    item["kvs"] = kvs
    data[str(pid)] = item
    settings.save("template_settings", {"data": data})


def keywords_of(pid: str) -> list:
    kvs = (settings.get("template_keywords") or {}).get("kvs") or {}
    for candidate in [str(pid)] + _legacy_pids(pid):
        if candidate not in kvs:
            continue
        items = kvs.get(candidate) or []
        return [_normalize_keyword_item(i) for i in items if isinstance(i, dict)]
    return []


def save_keywords(pid: str, items: list) -> None:
    kvs = dict((settings.get("template_keywords") or {}).get("kvs") or {})
    if items:
        kvs[str(pid)] = items
    else:
        kvs.pop(str(pid), None)
    settings.save("template_keywords", {"kvs": kvs})


def clean_keywords(raw, server_ids: set, template_keys: set) -> list:
    """洗一遍关键词配置。

    - 认不出的模板 key 丢掉（模板包升级后 key 可能变了）
    - 认不出的服务器丢掉（服务器删了）
    - 空关键词丢掉
    - `token` 存的是**面板的服务器 id**（EasyBot 那边存的是它自己的 token，
      迁移时换过了）
    """
    out = []
    for item in (raw if isinstance(raw, list) else []):
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "").strip()
        if key not in template_keys:
            continue
        words, seen = [], set()
        for kw in (item.get("keywords") or []):
            if not isinstance(kw, dict):
                continue
            token = str(kw.get("token") or "").strip()
            text = str(kw.get("key") or "").strip()
            if not text or (token and token not in server_ids):
                continue
            dedup = (token, text, bool(kw.get("is_regex")))
            if dedup in seen:
                continue
            seen.add(dedup)
            words.append({"token": token, "key": text,
                          "is_regex": bool(kw.get("is_regex"))})
        out.append({
            "key": key,
            "keywords": words,
            "specifyOther": bool(item.get("specifyOther")),
            "multipleAccountTips": bool(item.get("multipleAccountTips", True)),
            # 权限档：跟「自定义命令」用同一套（0 所有人 / 3 已绑定 / 1 群管理 /
            # 2 仅群主）。EasyBot 那边的 customRoleId 是另一套角色编号，
            # 面板 3.9.4 起角色体系已废除，所以这里换成档位，旧值一律当
            # 「所有人」—— 宁可多出图，也不要让玩家的触发词静默失效。
            "permission": _permission_of(item.get("permission")),
        })
    return out


def _permission_of(raw) -> int:
    """把权限档洗成面板的四档之一。认不出的当「所有人」。"""
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return 0
    return value if value in (0, 1, 2, 3) else 0


# ======================================================================
# 关键词匹配（运行时要用的）
# ======================================================================

def match_on_message(text: str, server_id: str, *, max_hits: int = 5) -> list:
    """一条群消息命中了哪些模板。

    返回 `[{pid, key, package, template, keyword}]`。**按「该服务器」的条数
    优先**：同一个模板在 A 服和 B 服各配了关键词，玩家在 A 服就只触发 A 服那条
    （EasyBot 也是这个语义，否则一个人会同时收到两份图）。

    `server_id` 为空时（玩家没绑、或者不在任何已知服务器上）只看那些
    `token` 为空的关键词 —— 这种词是「不挑服务器」的。
    """
    text = str(text or "").strip()
    if not text:
        return []
    hits = []
    for pkg in list_packages(with_sizes=False)[0]:
        for item in keywords_of(pkg["id"]):
            key = item.get("key")
            found = None
            for kw in (item.get("keywords") or []):
                token = str(kw.get("token") or "")
                if token and token != str(server_id or ""):
                    continue
                word = str(kw.get("key") or "")
                if not word:
                    continue
                if kw.get("is_regex"):
                    try:
                        if re.search(word, text):
                            found = word
                            break
                    except re.error:
                        continue          # 用户写错的正则不该让整条消息处理挂掉
                elif word in text:
                    found = word
                    break
            if found is None:
                continue
            tpl = next((t for t in pkg["templates"] if t["key"] == key), None)
            if tpl is None:
                continue
            hits.append({"pid": pkg["id"], "key": key, "keyword": found,
                         "package": pkg, "template": tpl, "config": item})
            if len(hits) >= max_hits:
                return hits
    return hits


def permission_of(pid: str, key: str) -> int:
    """某个模板的权限档（0 所有人 / 3 已绑定 / 1 群管理 / 2 仅群主）。

    关键词按「模板」配置，所以权限也是模板级的一份，不是每条关键词一份。
    """
    for item in keywords_of(pid):
        if str(item.get("key") or "") == str(key):
            return _permission_of(item.get("permission"))
    return 0


def keyword_summary() -> dict:
    """给页面用的「这个模板在哪些服务器上配了什么词」。

    返回 `{pid: {key: [关键词, …]}}`（只列文本，页面上当徽标显示）。
    """
    out = {}
    for pkg in list_packages(with_sizes=False)[0]:
        for item in keywords_of(pkg["id"]):
            words = [k.get("key") for k in (item.get("keywords") or []) if k.get("key")]
            if words:
                out.setdefault(pkg["id"], {})[item.get("key")] = words
    return out


# ======================================================================
# 渲染
# ======================================================================

# 渲染时用的临时 token → 上下文。**渲染是异步的（无头浏览器在另一个线程里
# 回头请求 /template/api/...）**，所以上下文不能挂在请求对象上，得放这个
# 进程内的小表里，靠一次性的 token 关联。
_CONTEXTS = {}
_CONTEXT_TTL = 120.0


def new_context_token(payload: dict) -> str:
    token = uuid.uuid4().hex
    _CONTEXTS[token] = {"data": payload, "at": time.time()}
    _gc_contexts()
    return token


def take_context(token: str) -> Optional[dict]:
    """取一次上下文。**不删** —— 一次渲染里模板可能问好几次（先问上下文、
    再问 PAPI），删掉第二次就变空的了。靠 TTL 清理。"""
    item = _CONTEXTS.get(str(token or ""))
    if not item:
        return None
    if time.time() - item["at"] > _CONTEXT_TTL:
        _CONTEXTS.pop(str(token), None)
        return None
    return item["data"]


def _gc_contexts() -> None:
    now = time.time()
    for key, item in list(_CONTEXTS.items()):
        if now - item["at"] > _CONTEXT_TTL:
            _CONTEXTS.pop(key, None)


def render_context_html(context: dict) -> str:
    """拼注入脚本。模板里读的是 `JSON.parse(await __internal_get_context())`，
    所以这里返回的是一段**返回 JSON 字符串的 async 函数**。

    EasyBot 模板里还有一对 `__internal_get_viewport` / `__internal_set_viewport`：
    模板用它把卡片的实际宽高报给宿主的无头浏览器，宿主再按这个尺寸截图。
    不注入它们时模板会认为自己在设置页预览，变量只显示原文、不去请求 PAPI
    （玩家信息模板的 `_l()` 就是这么判断的）。所以这里必须提供完整的三个函数。

    顺手把 `window.__wm_context` 也放一份：排查问题时在控制台里能直接看到
    这次渲染的上下文是什么。
    """
    payload = json.dumps(context, ensure_ascii=False)
    return (
        "window.__wm_context = %s;\n"
        "window.__internal_get_context = async function () { return %s; };\n"
        "window.__wm_viewport = {width: 0, height: 0};\n"
        "window.__internal_get_viewport = async function () { "
        "return JSON.stringify(window.__wm_viewport || {width: 0, height: 0}); };\n"
        "window.__internal_set_viewport = async function (value) {\n"
        "  try { window.__wm_viewport = JSON.parse(value); } catch (e) {}\n"
        "};\n"
        % (payload, json.dumps(payload, ensure_ascii=False))
    )


def build_context(*, user_id: str = "", player_name: str = "",
                  player_names: Optional[list] = None, server_id: str = "",
                  is_bind: bool = False, extra: Optional[dict] = None) -> dict:
    """拼一次渲染的上下文。

    字段名照 EasyBot 模板里读的那些：`from_user_id` / `first_player_name` /
    `player_name_list` / `is_bind` / `from_server_token` / `type`。
    **`from_server_token` 里放的是面板的服务器 id** —— 迁移时换过了，
    模板只是把它当个不透明字符串回传给 `/placeholder`，不影响。
    """
    names = list(player_names or [])
    if player_name and player_name not in names:
        names.insert(0, player_name)
    out = {
        "type": "render",
        "from_user_id": str(user_id or ""),
        "from_server_token": str(server_id or ""),
        "is_bind": bool(is_bind),
        "first_player_name": str(player_name or (names[0] if names else "")),
        "player_name_list": names or [str(player_name or "")],
        "server_name": ctx.server_label(server_id) if server_id else "",
    }
    if extra:
        out.update(extra)
    return out


def render_template(pid: str, key: str, context: dict, *,
                    timeout_ms: int = 0) -> bytes:
    """渲染一个模板 → PNG 字节。**同步阻塞**。

    走面板的渲染服务（`core/render.py`），并注入上下文。渲染不出来抛异常，
    调用方决定降级（`render_or_empty` 会返回空串让上层发文字）。
    """
    found = get_template(pid, key)
    if not found:
        raise TemplateNotFound(f"模板不存在：{pid}/{key}")

    service = ctx.render_service()
    if service is None:
        raise TemplateNotFound("面板没有启用图片渲染服务")

    token = new_context_token(context)
    server = ctx.panel_base_url()
    # 模板的 path 两种写法都有：`info.html`（相对）和 `/player`（单页应用的前端
    # 路由，带前导斜杠）。统一洗成不带前导斜杠的，否则拼出来是 `//player`。
    rel = str(found["template"]["path"] or "index.html").replace("\\", "/").lstrip("/")
    url = f"{server}/template/proxy/{pid}/{rel}?ctx={token}"
    # 模板自报的宽度优先；没写就用 760（EasyBot 那几套常见宽度都在 500~900 之间）
    width = int(found["template"].get("width") or 0) or 760
    pkg = found["package"]
    has_viewport = pkg.get("has_viewport_protocol")
    if has_viewport is None:
        # 兼容手工构造的 package 字典（没经过 get_package）：现场扫一遍包目录
        has_viewport = package_has_viewport_protocol(package_dir(pid))
    return service.render(
        url=url,
        width=width,
        # EasyBot 模板自己报的是 CSS 像素尺寸；默认的 2 倍缩放会让输出翻倍，
        # 和模板设置页里「900px」的预期不一致。
        scale=1,
        inject=render_context_html(context),
        # 实现了 EasyBot viewport 协议（包内源码调用 __internal_set_viewport）
        # 的模板会把卡片实际宽高写进 __wm_viewport，渲染器读到后按它截图，
        # 才不会带一圈页面空白/黑边。是否等待上报只看协议实现，与
        # single_file_router（是否需要 index.html 回落）无关。
        fit_viewport=bool(has_viewport),
        timeout_ms=timeout_ms or 0,
    )


async def arender_template(pid: str, key: str, context: dict, *,
                           timeout_ms: int = 0) -> bytes:
    """`render_template` 的异步包装。

    渲染是**阻塞**的（无头浏览器要跑几秒），在事件循环里直接调会把整个面板
    的异步侧卡住（QQ 收发、心跳全跟着停）。所以异步侧一律走这个：它把渲染丢进
    线程池，循环该干嘛干嘛。

    Flask 线程（路由）那边反过来 —— 它不在循环里，要用 `ctx.call(arender_template(...))`
    把协程交回循环执行，详见 `routes/templates_api.py` 的试渲染。
    """
    # 无头浏览器渲染独占线程数秒，走独立的 render 池，别把读库/QQ 的 io 池堵住。
    return await ctx.ablocking(render_template, pid, key, context,
                               pool="render", timeout_ms=timeout_ms)


class TemplateError(RuntimeError):
    """模板相关错误基类。"""


class TemplateNotFound(TemplateError):
    pass
