"""
赞我
====

`.赞我` —— 连着给对方点赞：每轮 10 次，累计到 100 次为止，轮间停 1 秒；
某轮被后端明确拒绝时按 LIKE_TIMES_LADDER 降到 1 个赞再试一次（超时不降）。

**必须开后台任务**，不能在事件回调里直接等：

    事件总线是串行派发的（为了保住「违禁词命中就拦掉后面」的顺序语义），
    点赞跑满要十来轮、每轮可能等满超时 —— 直接 await 会把整个面板的事件循环
    占住十秒，所有插件一起卡。

所以这里用 `core_api.run_task()` 把它扔出去，立刻返回。

局限（原实现就有的，不是本次引入）：只认得后端**报出来的**失败。若后端回 ok
却根本没落地（实测 NapCat 给非好友点赞就是回 ok 但对方收不到），这里看到全是
成功，会一路点到上限。那是后端能力边界，改参数解决不了。
"""

import asyncio
import threading

_core = None
_log = None

# 在途点赞任务的 Future 集合：卸载/重载时主动 cancel，避免旧模块的任务
# 还在十来轮点赞循环中继续跑、结束后往群里发一条旧版本的回报。
_active_futures = set()
_active_lock = threading.Lock()


def _track_future(fut):
    with _active_lock:
        _active_futures.add(fut)
    fut.add_done_callback(_untrack_future)


def _untrack_future(fut):
    with _active_lock:
        _active_futures.discard(fut)

FEATURE = "like"
COMMAND = ".赞我"

# 每轮 10 次，累计上限 100 次。上限同时是防死循环的兜底：total 每轮必增，
# 加上下面的下限钳制，循环一定收敛。
LIKE_BATCH = 10
LIKE_MAX_TOTAL = 100
LIKE_INTERVAL = 1.0
LIKE_TIMEOUT = 5.0

# 点赞失败降级梯（1.0.2 引入，独立成插件时丢了，这里恢复）：一轮请求被后端
# 明确拒绝（非好友等）时，降到下一档用 1 个赞再试一次 —— 有的账号只是连发
# 被风控/当日额度挡住，单发能成；两档都被拒才真的算这轮失败。
# 超时（响应为 None）**不降级**：那次请求可能其实已经成功，重发只会白占当日额度。
LIKE_TIMES_LADDER = (10, 1)


def _failed_reason(resp) -> str:
    """把后端返回里的失败原因抠成一句能直接发群里的话。"""
    if not resp:
        return "没等到后端回应"
    return str(resp.get("wording") or resp.get("message")
               or f"retcode={resp.get('retcode')}")[:60]


async def _like_loop(uid: int, batch: int = LIKE_BATCH, max_total: int = LIKE_MAX_TOTAL,
                     interval: float = LIKE_INTERVAL, timeout: float = LIKE_TIMEOUT) -> dict:
    """
    返回 {"total": 已成功累计次数, "rounds": 成功轮数, "resp": 最后一次响应,
          "timed_out": bool, "error": 异常文本或 None}

    超时（resp 为 None）**不重试**：那一轮可能其实已经成功，重发只会白占额度，
    也让调用方分不清到底成没成。
    每轮被后端**明确拒绝**时按 LIKE_TIMES_LADDER 降档重试一次（10 个被拒 →
    用 1 个再试），降级档成功则只把该档次数记入累计，继续下一轮。
    """
    batch = max(1, int(batch))
    max_total = max(1, int(max_total))

    total = 0
    rounds = 0
    resp = None
    while total < max_total:
        if rounds:
            await asyncio.sleep(interval)
        times = min(batch, max_total - total)   # 末轮按剩余额度收口，不越上限
        try:
            resp = await _core.qq.send_like(uid, times=times, timeout=timeout)
        except Exception as e:
            return {"total": total, "rounds": rounds, "resp": None,
                    "timed_out": False, "error": f"{type(e).__name__}: {e}"}
        _info(f"send_like(uid={uid}, times={times}) 第{rounds + 1}轮返回: {resp}")
        if resp is None:
            return {"total": total, "rounds": rounds, "resp": None,
                    "timed_out": True, "error": None}
        if resp.get("status") != "ok" and times > LIKE_TIMES_LADDER[-1]:
            # 后端明确拒绝 → 降级梯：降到最后一档（1 个赞）再试一次
            _warn(f"send_like(uid={uid}, times={times}) 被拒，"
                  f"按降级梯用 {LIKE_TIMES_LADDER[-1]} 个重试: {resp}")
            try:
                resp = await _core.qq.send_like(uid, times=LIKE_TIMES_LADDER[-1],
                                                timeout=timeout)
            except Exception as e:
                return {"total": total, "rounds": rounds, "resp": None,
                        "timed_out": False, "error": f"{type(e).__name__}: {e}"}
            _info(f"send_like(uid={uid}, times={LIKE_TIMES_LADDER[-1]}) 降级重试返回: {resp}")
            if resp is None:
                return {"total": total, "rounds": rounds, "resp": None,
                        "timed_out": True, "error": None}
            if resp.get("status") == "ok":
                times = LIKE_TIMES_LADDER[-1]   # 降级档成功，本轮只记这一档的次数
        if resp.get("status") != "ok":
            # 两档都被拒（或本轮本来就是单发）：这轮真的失败，带最后响应交回调用方
            return {"total": total, "rounds": rounds, "resp": resp,
                    "timed_out": False, "error": None}
        total += times
        rounds += 1
    return {"total": total, "rounds": rounds, "resp": resp,
            "timed_out": False, "error": None}


async def _like_and_report(uid: int, gid: int):
    """跑完点赞，把结果发回群里。"""
    try:
        r = await _like_loop(uid)
        total = r["total"]

        if r["error"]:
            await _core.qq.send_group_msg(
                gid, f"[CQ:at,qq={uid}] 点赞出错了喵：{r['error'][:60]}")
            return

        if r["timed_out"]:
            if total:
                await _core.qq.send_group_msg(
                    gid, f"[CQ:at,qq={uid}] 已经点了 {total} 次，"
                         f"但最后一轮没等到后端回应，不确定成没成~")
            else:
                await _core.qq.send_group_msg(
                    gid, f"[CQ:at,qq={uid}] 点赞请求发出去了，"
                         f"但没等到后端回应，不确定成没成~")
            return

        if r["resp"] is not None and r["resp"].get("status") == "ok":
            await _core.qq.send_group_msg(gid, f"[CQ:at,qq={uid}] 赞你{total}次了哦~")
            return

        # 中途被后端拒了：点上的照实报，一次都没成时沿用原来那句
        if total:
            await _core.qq.send_group_msg(
                gid,
                f"[CQ:at,qq={uid}] 点赞中断了喵：{_failed_reason(r['resp'])}\n"
                f"（这次点上了 {total} 次）")
        else:
            await _core.qq.send_group_msg(
                gid,
                f"[CQ:at,qq={uid}] 点赞失败了喵：{_failed_reason(r['resp'])}\n"
                f"（可能是今天赞的次数用完了，或者后端点不了非好友~）")
    except Exception as e:
        # 独立任务里的异常没人接，兜住免得只剩一句 "Task exception was never retrieved"
        _error(f"点赞任务异常: {type(e).__name__}: {e}")
        try:
            await _core.qq.send_group_msg(
                gid, f"[CQ:at,qq={uid}] 点赞出错了喵：{type(e).__name__}: {str(e)[:40]}")
        except Exception:
            pass


def init(api_obj, core_api_obj):
    global _core, _log
    _core = core_api_obj
    _log = api_obj.get_Logger()

    core_api_obj.register_group_control(
        FEATURE, "赞我", "选择哪些群启用 .赞我", "fa-thumbs-up"
    )

    @core_api_obj.on("qq.group_message")
    async def on_group_message(ev):
        if not ev.is_command(COMMAND):
            return
        if not core_api_obj.group_control.is_enabled(FEATURE, ev.gid):
            return
        # 结果由后台任务回报；这里立刻返回，别占住事件派发
        fut = core_api_obj.run_task(_like_and_report(ev.uid, ev.gid), what="点赞")
        _track_future(fut)


def main(api, core_api):
    pass


def unload():
    # 取消尚未跑完的点赞任务。CancelledError 不是 Exception，不会被
    # _like_and_report 的兜底 except 吞掉，也不会再发结果消息。
    with _active_lock:
        pending = list(_active_futures)
    for fut in pending:
        fut.cancel()


def _info(msg):
    if _log:
        _log.info(msg)


def _warn(msg):
    if _log:
        _log.warning(msg)


def _error(msg):
    if _log:
        _log.error(msg)
