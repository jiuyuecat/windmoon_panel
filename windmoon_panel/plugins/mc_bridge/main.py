"""
MC 服务器桥（mc_bridge）
========================

**这个插件现在接管了 EasyBot** —— EasyBot 不再需要运行，它的全部功能（图片模板、
数据管理、绑定、命令、群服互通、退群事件、群名片、软件信息……）都搬进了面板。
详见 `文件地图.md`（目录导航）与 `更新日志/2026.10.15-2.1.0-mc_bridge.md`（这一版做了什么）。

本文件只干三件事：配置读写、注册页面与路由、起停双向桥。功能逻辑在 `core/`，
接口在 `routes/`，页面在 `web/pages/`。

## 跟 MC 服务器的一条路

    双向 WS   ws://<面板>:24770/mc/bridge  —— 状态上报 / 工单提交 / 命令下发 /
                                               PAPI 查询 / 玩家进退事件

面板与 MC 服务器之间**只有这一条**：状态、工单、玩家事件统统从这条 WS 进来，
面板上没有任何 HTTP 上报入口。插件侧配置里只有一个完整地址，不再有「网页地址 +
桥端口」拼两段这回事。密钥在面板「MC 服务器」页生成，每台服务器一把，泄露只
影响一台，随时可以重新生成。

因此 MC 服务器上的 WindmoonBridge **必须是 2.1.0 或更高**：低于 2.1 的版本只会走
HTTP 上报，而面板已经不收 —— 表现是根本连不上，状态、在线人数、工单都不会有。
服务器在线与否也只看双向桥的会话在不在（`core/bridge.py` 的 `_mark_offline` 在
会话断开时置 `online=False`）。

管理接口挂在 /api/mc/admin/* 下，这些是给面板页面用的，走面板自己的管理员校验
（core_api.admin_guard）。

## 和老插件 WindmoonTicket 的区别

老插件自己直连 OneBot 往群里发，面板完全不经手；现在先交给面板存档，再转发。
好处是工单在面板里能查、能标记已处理，QQ 掉线也不会把工单弄丢（面板会记下
「转发失败」，回头可以手动补发）。
"""

import glob
import json
import os
import time
from datetime import datetime

from flask import request, jsonify

from . import store
from .core import ctx as core_ctx
from .core import db, migrate, settings
from .core import runtime
from .core.bridge import BridgeServer
from .routes import register_all as register_routes
from .web import pages

# ---- 由 init() 注入 ----
_core = None
_log = None
_active = False
_bridge = None      # BridgeServer 实例

FEATURE = "mc_bridge"
SIDEBAR_NAME = "MC 服务器"
SIDEBAR_ICON = "fa-server"
AJAX_PAGE = "mc_bridge_page"
VERSION = "2.3.0"

# 2.3.0 之前仓库版 config.json 里占位的转发群号。只用于迁移时识别「这是示例值、
# 不是真配置」，识别到就丢掉（见 _migrate_bridge_cfg）。
LEGACY_PLACEHOLDER_GROUP = 123456

# 工单模板的默认值定义在 core/settings.py 的 `bridge.ticket_template` 里（那份配置
# 是要落库的），这里取个短名 —— 渲染兜底和页面的「恢复默认」都用它。
DEFAULT_TEMPLATE = settings.defaults("bridge")["ticket_template"]


# ======================================================================
# 桥设置（存在本地库，不在 config.json 里）
# ======================================================================
#
# `config.json` 跟着仓库走、每次 update.py 都会按仓库版覆盖，所以**凡是「每台服
# 自己的」值都不能放那儿** —— 否则转发群号、监听端口这些改一次丢一次。
# 它们现在统一落在 `data/mc_core.db` 的 config 表里（key = "bridge"）：
# 那个文件在 .gitignore 里，update.py 的保护清单（RUNTIME_PATTERNS）也覆盖了
# `plugins/*/data/*`，所以既不进 Gitea，也永不写删。
#
# `config.json` 从此只剩插件清单（main 段）和一份没人读的说明。

def _legacy_candidates():
    """升级前那份可能写着真实桥设置的 config.json，按可信度从高到低列出。

    - `_backup/<时间戳>/.../config.json`：走 `update.py` 升级时，它会**先用仓库
      版覆盖 config.json，覆盖前把旧文件备份到这儿** —— 所以真实设置通常只在
      备份里，而且越新的备份越接近现状。按时间倒序排。
    - 插件目录里那份 `config.json`：手工升级（git pull / 手动覆盖文件）时，如果
      用户还没重启过面板，它就还是旧的。
    """
    workspace = os.path.dirname(os.path.dirname(core_ctx.plugin_dir()))
    pattern = os.path.join(workspace, "_backup", "*", "plugins", "mc_bridge", "config.json")
    paths = sorted(glob.glob(pattern), reverse=True)        # 新的在前
    paths.append(os.path.join(core_ctx.plugin_dir(), "config.json"))

    for path in paths:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            continue
        section = data.get("bridge") if isinstance(data, dict) else None
        if isinstance(section, dict) and section:
            yield path, section


def _worth_migrating(section):
    """这份 bridge 段值不值得搬 —— 还是说它就等于仓库里那份占位默认值。

    只看**默认值里认得出来的键**：认不出的（配置里 `_readme` 这类说明、老版本
    删掉的字段）一律不算数，搬进库只会是垃圾。逐键和默认值比，一模一样就不值
    得搬 —— 默认值本来就会补上。唯一的例外是转发群号：仓库版写的是个示例号
    （`LEGACY_PLACEHOLDER_GROUP`），它和默认值不同，但它是「示例」不是「谁配
    的」，不能当成真实设置搬进库。
    """
    defaults = settings.defaults("bridge") or {}
    for key, default in defaults.items():
        value = section.get(key)
        if key == "forward_group" and value in (0, None, LEGACY_PLACEHOLDER_GROUP):
            continue
        if value is not None and value != default:
            return True
    return False


def _legacy_bridge_section():
    """挑出升级前那份真正写着桥设置的 bridge 段；没有值得搬的就返回 None。"""
    known = settings.defaults("bridge") or {}
    for path, section in _legacy_candidates():
        if not _worth_migrating(section):
            continue
        # 只搬现在还认识的键 —— 老版本删掉的字段（比如 2.2.0 拿掉的
        # `offline_after_seconds`）不该因为一次搬家又活过来。
        keep = {k: v for k, v in section.items()
                if k in known and k != "forward_group"}
        # 转发群号单独判：仓库里的示例号要丢掉（搬过去就成了一个看着像真的、
        # 其实发不出去的群号），真配过的才留。
        group = section.get("forward_group")
        if group not in (None, 0, LEGACY_PLACEHOLDER_GROUP):
            keep["forward_group"] = group
        if not keep:
            continue
        _info(f"从 {path} 找回升级前的桥设置")
        return keep
    return None


def _migrate_bridge_cfg():
    """把老 config.json 的 bridge 段搬进本地库（只做一次）。

    2.3.0 起桥设置存 `data/mc_core.db` —— 那个文件不进仓库，update.py 也永不
    写删，所以「每台服自己的」设置从此改一次就一直在。这里只负责把老版本留在
    config.json 里的那一份捞出来；库里已经有值就不动（免得覆盖用户后来改的）。
    """
    if db.get_config("bridge") is not None:
        return False
    section = _legacy_bridge_section()
    if not section:
        return False
    settings.save("bridge", section)
    _info(f"桥设置已从 config.json 迁入数据库（{', '.join(sorted(section))}）")
    return True


def _bridge_cfg():
    """当前的桥设置。库里有就深合并到默认值上，缺键不会 KeyError。"""
    try:
        return settings.get("bridge") or {}
    except Exception as e:
        # 数据库暂时读不出来（盘满、被别的进程锁住）也不该让整个页面 500 ——
        # 退回默认值，至少桥和页面还能用。
        _warn(f"读取桥设置失败，先用默认值: {e}")
        return settings.defaults("bridge") or {}


def _save_bridge_cfg(section):
    """整段写入桥设置（落本地库，原子写由 db 层负责）。

    `settings.save` 是**顶层浅合并**；这里传进来的本来就是一份完整的 bridge 段
    （上游先 `_bridge_cfg()` 读出来再改），所以效果等同整段替换。
    """
    return settings.save("bridge", section)


def _setting(key, default=None):
    value = _bridge_cfg().get(key, default)
    return default if value is None else value


def _forward_group():
    try:
        return int(_setting("forward_group", 0) or 0)
    except (TypeError, ValueError):
        return 0


def _bridge_host():
    host = str(_setting("ws_host", "") or "").strip()
    return host or "0.0.0.0"


def _bridge_port():
    try:
        return max(1, min(65535, int(_setting("ws_port", 24770) or 24770)))
    except (TypeError, ValueError):
        return 24770


# ======================================================================
# 发 QQ 群消息与工单渲染
# ======================================================================

def _send_group(gid, message):
    """在 Flask 请求线程里发群消息。返回 (ok, error)。"""
    if not gid:
        return False, "没有配置转发群号"
    if _core is None or _core.qq_sync is None:
        return False, "QQ 接口不可用"
    try:
        _core.qq_sync.send_group_msg(gid, message)
        return True, ""
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def _fmt_ts(ts):
    try:
        return datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return "-"


def _render_ticket(t):
    template = str(_setting("ticket_template") or DEFAULT_TEMPLATE)
    return (template
            .replace("{time}", _fmt_ts(t.get("time")))
            .replace("{player}", str(t.get("player") or "-"))
            .replace("{server}", str(t.get("server") or "-"))
            .replace("{issue}", str(t.get("issue") or ""))
            .replace("{reported_by}", str(t.get("reported_by") or "-")))


def _forward_ticket(t):
    if not _setting("forward_enabled", True):
        return False, "转发功能已关闭"
    return _send_group(_forward_group(), _render_ticket(t))


async def forward_ticket_async(t):
    """异步侧转发工单（桥的处理函数跑在系统 asyncio 循环线程上）。

    和同步的 `_forward_ticket` 逻辑一样，但**必须**走 `core_ctx.asend_group` ——
    同步门面在循环线程里调等于自己等自己。两者共用 `_render_ticket`，模板只维护一份。
    返回 (ok, error)，语义和同步那条一致。
    """
    if not _setting("forward_enabled", True):
        return False, "转发功能已关闭"
    group = _forward_group()
    if not group:
        return False, "没有配置转发群号"
    ok = await core_ctx.asend_group(group, _render_ticket(t))
    if ok:
        return True, ""
    return False, "QQ 发送失败（QQ 未连接或接口报错，详见面板日志）"


# ======================================================================
# 管理接口
# ======================================================================
# 鉴权统一由 panel 的全局守卫负责（见 register_webpage 那段的说明），
# 这里只管业务，不再自己包一层装饰器。


def _body():
    payload = request.get_json(silent=True)
    return payload if isinstance(payload, dict) else {}


def api_state():
    servers = []
    now = int(time.time())
    for s in store.list_servers():
        status = s.get("status") if isinstance(s.get("status"), dict) else {}
        last_seen = int(s.get("last_seen") or 0)
        sid = s.get("id")
        servers.append({
            "id": sid,
            "name": s.get("name"),
            "key": s.get("key"),
            "enabled": bool(s.get("enabled", True)),
            "created_at": s.get("created_at"),
            "online": bool(s.get("online")),
            # None 表示从来没上报过 —— 界面要提示「密钥还没填进插件」
            "ever_reported": s.get("online") is not None,
            "last_seen": last_seen,
            "seen_ago": (now - last_seen) if last_seen else None,
            "status": status,
            # 双向桥的实时会话：有值说明插件 2.0 连上来了，能下发命令
            "bridge": _bridge.session_of(sid) if _bridge else None,
        })

    tickets = list(reversed(store.list_tickets()))   # 新的在前
    qq_connected = bool(_core and _core.qq_sync and _core.qq_sync.is_connected())

    return jsonify({
        "success": True,
        "servers": servers,
        "tickets": tickets,
        "settings": _bridge_cfg(),
        "qq_connected": qq_connected,
        "bridge": _bridge.status() if _bridge else {"running": False, "servers": []},
    })


def api_bridge_restart():
    """改完桥的地址/端口后重启监听。"""
    global _bridge
    if _bridge is None:
        return jsonify({"success": False, "message": "双向桥未启用"}), 400
    host, port = _bridge_host(), _bridge_port()
    try:
        _core.call_in_loop(_bridge.restart(host=host, port=port),
                           timeout=15, what="重启 MC 桥")
    except Exception as e:
        return jsonify({"success": False,
                        "message": f"重启失败：{type(e).__name__}: {e}"}), 500
    return jsonify({"success": True, "message": f"双向桥已重启（{host}:{port}）"})


def api_bridge_players():
    """实时在线玩家（直接问服务器，不信缓存）。"""
    if _bridge is None:
        return jsonify({"success": False, "message": "双向桥未启用"}), 400
    sid = str(request.args.get("server_id") or "")
    if not _bridge.is_online(sid):
        return jsonify({"success": False, "message": "这台服务器不在线"}), 400
    try:
        lst = _core.call_in_loop(_bridge.player_list(sid), timeout=15, what="在线玩家")
    except Exception as e:
        return jsonify({"success": False,
                        "message": f"查询失败：{type(e).__name__}: {e}"}), 500
    if lst is None:
        return jsonify({"success": False, "message": "服务器没有响应"}), 504
    return jsonify({"success": True, "players": lst})


def api_server_add():
    body = _body()
    name = str(body.get("name") or "").strip()
    if not name:
        return jsonify({"success": False, "message": "服务器名不能为空"}), 400
    if len(name) > 32:
        return jsonify({"success": False, "message": "服务器名太长（最多 32 个字）"}), 400
    try:
        server = store.add_server(name)
    except ValueError as e:
        return jsonify({"success": False, "message": str(e)}), 400
    return jsonify({"success": True, "message": f"已添加「{name}」", "server": server})


def api_server_update():
    body = _body()
    sid = str(body.get("id") or "")
    action = str(body.get("action") or "")
    server = store.get_server(sid)
    if server is None:
        return jsonify({"success": False, "message": "服务器不存在"}), 404

    if action == "rename":
        name = str(body.get("name") or "").strip()
        if not name:
            return jsonify({"success": False, "message": "名字不能为空"}), 400
        if len(name) > 32:
            return jsonify({"success": False, "message": "名字太长（最多 32 个字）"}), 400
        store.update_server(sid, name=name)
        return jsonify({"success": True, "message": "已重命名"})

    if action == "toggle":
        now_enabled = not bool(server.get("enabled", True))
        store.update_server(sid, enabled=now_enabled)
        return jsonify({"success": True,
                        "message": "已启用" if now_enabled else "已停用（该密钥将无法上报）"})

    if action == "regenerate":
        updated = store.regenerate_key(sid)
        return jsonify({"success": True, "server": updated,
                        "message": "已重新生成密钥，记得去服务器上更新 config.yml"})

    return jsonify({"success": False, "message": "未知操作"}), 400


def api_server_delete():
    body = _body()
    if not store.delete_server(str(body.get("id") or "")):
        return jsonify({"success": False, "message": "服务器不存在"}), 404
    return jsonify({"success": True, "message": "已删除"})


def api_ticket_update():
    body = _body()
    tid = str(body.get("id") or "")
    if store.get_ticket(tid) is None:
        return jsonify({"success": False, "message": "工单不存在"}), 404
    handled = bool(body.get("handled", True))
    store.update_ticket(tid, handled=handled,
                        handled_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S") if handled else None)
    return jsonify({"success": True,
                    "message": "已标记为已处理" if handled else "已标记为未处理"})


def api_ticket_delete():
    body = _body()
    if not store.delete_ticket(str(body.get("id") or "")):
        return jsonify({"success": False, "message": "工单不存在"}), 404
    return jsonify({"success": True, "message": "已删除"})


def api_ticket_forward():
    body = _body()
    ticket = store.get_ticket(str(body.get("id") or ""))
    if ticket is None:
        return jsonify({"success": False, "message": "工单不存在"}), 404
    ok, err = _forward_ticket(ticket)
    store.update_ticket(ticket["id"], forwarded=ok, forward_error=err)
    return jsonify({"success": ok,
                    "message": "已转发到 QQ 群" if ok else f"转发失败：{err}"})


def api_tickets_clear():
    body = _body()
    mode = "all" if str(body.get("mode") or "") == "all" else "handled"
    removed = store.clear_tickets(mode)
    return jsonify({"success": True, "message": f"已清掉 {removed} 条工单"})


def api_settings_save():
    body = _body()
    section = _bridge_cfg()

    if "forward_enabled" in body:
        section["forward_enabled"] = bool(body["forward_enabled"])
    if "notify_online" in body:
        section["notify_online"] = bool(body["notify_online"])
    if "notify_offline" in body:
        section["notify_offline"] = bool(body["notify_offline"])

    if "forward_group" in body:
        raw = str(body.get("forward_group") or "").strip()
        if not raw:
            section["forward_group"] = 0
        else:
            try:
                section["forward_group"] = int(raw)
            except (TypeError, ValueError):
                return jsonify({"success": False, "message": "群号必须是数字"}), 400

    if "ticket_template" in body:
        template = str(body.get("ticket_template") or "").strip()
        section["ticket_template"] = template or DEFAULT_TEMPLATE

    if "ws_enabled" in body:
        section["ws_enabled"] = bool(body["ws_enabled"])

    if "ws_host" in body:
        host = str(body.get("ws_host") or "").strip()
        section["ws_host"] = host or "0.0.0.0"

    if "ws_port" in body:
        try:
            port = int(body["ws_port"])
        except (TypeError, ValueError):
            return jsonify({"success": False, "message": "端口必须是数字"}), 400
        if not (1 <= port <= 65535):
            return jsonify({"success": False, "message": "端口要在 1-65535 之间"}), 400
        section["ws_port"] = port

    if "heartbeat_timeout" in body:
        try:
            section["heartbeat_timeout"] = max(30, int(body["heartbeat_timeout"]))
        except (TypeError, ValueError):
            return jsonify({"success": False, "message": "心跳超时必须是数字"}), 400

    try:
        _save_bridge_cfg(section)
    except Exception as e:
        return jsonify({"success": False, "message": f"保存失败: {e}"}), 500

    # 桥参数改完要立刻对上，否则「保存了但没生效」会让人以为改坏了。
    # 按用户现在的意图分三种：关掉的要停、刚打开的要点、改了地址的要重启。
    if _bridge is None:
        return jsonify({"success": True, "message": "设置已保存"})

    enabled = section.get("ws_enabled", True) is not False
    running = bool(_bridge.status().get("running"))
    host, port = _bridge_host(), _bridge_port()

    def _restart():
        """把重启投回事件循环。投递失败要显式 close 掉协程 —— 不关的话它会以
        「coroutine was never awaited」的形式在日志里冒出来，看着像桥出事了。"""
        coro = _bridge.restart(host=host, port=port)
        try:
            _core.call_in_loop(coro, timeout=15, what="重启 MC 桥")
        except Exception:
            coro.close()
            raise

    try:
        if not enabled:
            # stop() 是同步的，它自己把关闭协程投回事件循环
            if running:
                _bridge.stop()
            return jsonify({"success": True, "message": "设置已保存，双向桥已停止"})
        if not running:
            _restart()
            return jsonify({"success": True,
                            "message": f"设置已保存，双向桥已启动（{host}:{port}）"})
        if any(k in body for k in ("ws_host", "ws_port")):
            _restart()
            return jsonify({"success": True,
                            "message": f"设置已保存，双向桥已重启（{host}:{port}）"})
    except Exception as e:
        return jsonify({"success": True,
                        "message": f"设置已保存，但桥没能跟着调整：{e}（稍后重启面板即可）"})

    return jsonify({"success": True, "message": "设置已保存"})


# ======================================================================
# 生命周期
# ======================================================================

def init(api_obj, core_api_obj):
    global _core, _log, _active, _bridge
    _core = core_api_obj
    _log = api_obj.get_Logger()
    _active = True

    # 面板的 `plugin_dir()` / `plugin_data_dir()` **只在 init 里能调**（它们依赖
    # 「当前正在加载的插件」这个线程局部变量）。模板包目录、出图落盘目录这些
    # 却是运行期才用的，所以这里抄一份绝对路径存进 ctx，之后一律走 ctx。
    core_ctx.bind_dirs(core_api_obj.plugin_dir(), core_api_obj.plugin_data_dir())

    store.bind(core_ctx.data_dir(),
               core_api_obj.load_json, core_api_obj.save_json)

    # ---- 数据库（玩家 / 社交账号 / 群组 / 配置） ----
    # 和 servers.json 分开：那边是「面板自己也要认的服务器清单」，格式不能动
    # （面板页面、双向桥的状态落库都按它读写）；这边是我们接管 EasyBot 之后新增
    # 的业务数据。迁移**不自动跑**：那是一次写库上千行的操作，得由人在页面上点。
    db.bind(core_ctx.data_dir(), _log)

    # 2.3.0 的搬家：老版本把桥设置写在 config.json 里，那个文件跟着仓库走、每次
    # 更新都被覆盖。趁第一次跑新版把它捞进本地库（详见 _migrate_bridge_cfg）。
    # 必须夹在 db.bind 之后、下面任何一次 _bridge_cfg() 之前。
    try:
        _migrate_bridge_cfg()
    except Exception as e:
        _warn(f"桥设置迁移失败（继续用默认值）: {type(e).__name__}: {e}")

    # ---- 管理接口 ----
    # 不再另外挂管理员校验：panel 的全局守卫已经按「这个插件在不在你的名单里」
    # 拦过了。再叠一层 admin_guard 等于要求「既被授予了 mc_bridge、又得是管理员」，
    # 那管理员特意把 mc_bridge 勾给某个人就没意义了（页面能开、按钮全 403）。
    #
    # 上报入口一条都没有了：状态、工单、玩家事件全部走双向 WS，路由清单在
    # routes/ 里按模块自报（见 routes/__init__.py 的 ROUTES）。
    core_ctx.bind(core_api_obj, _log)
    count = register_routes(api_obj)
    route_count = count

    # ---- 事件运行时（绑定/互通/命令/退群/群名片）----
    # 装配点在 core/runtime.py 里，这里只调一次。挂上之后全部行为都由事件驱动。
    listeners = runtime.install(core_api_obj)
    _log.info(f"mc_bridge 事件监听已注册（{listeners} 条）")

    # ---- 页面与侧边栏 ----
    # 页面清单、侧边栏树、"哪个页面用哪份 HTML" 全在 web/pages/__init__.py 里，
    # 这里只负责调一次注册 —— 新增页面不用再改本文件。
    pages.register(api_obj)

    # ---- 双向桥服务端 ----
    _bridge = BridgeServer(core_api_obj, _log,
                           host=_bridge_host(), port=_bridge_port())
    if _setting("ws_enabled", True) is not False:
        _bridge.start()
    else:
        _log.info("双向桥已在设置里关闭（MC 服务器 → 桥接参数）")

    _log.info(f"mc_bridge 已加载（{route_count} 个接口）")
def main(api, core_api):
    # 一次性启动动作已经全在 init() 里做完了
    pass


def bridge_server():
    """当前的双向桥实例（没启用或已卸载时是 None）。

    routes/ 里也走这个函数，而不是自己 import 一个模块级变量 —— 桥在
    unload 时被置空、重启时是同一个对象，缓存引用迟早会指向已经关掉的实例。
    """
    return _bridge


def unload():
    global _active, _bridge
    _active = False
    # 监听器由框架按 owner 自动摘（core_api.on 记的就是本插件名），这里再明着
    # 摘一遍是给「热重载」兜底 —— 万一某条注册发生在插件上下文之外，它会活过重载，
    # 表现为同一条消息被处理两次。
    try:
        removed = runtime.uninstall(_core)
        if removed:
            _info(f"mc_bridge 摘掉 {removed} 条残留监听器")
    except Exception as e:
        _warn(f"摘监听器失败: {type(e).__name__}: {e}")
    if _bridge is not None:
        _bridge.stop()
        _bridge = None
    _info("mc_bridge 已卸载")


def _info(msg):
    if _log:
        _log.info(msg)


def _warn(msg):
    if _log:
        _log.warning(msg)
