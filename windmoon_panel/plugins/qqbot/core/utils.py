import sys
import os
import asyncio
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def send_msg(group_id: int, msg: str) -> dict:
    return {"action": "send_group_msg", "params": {"group_id": group_id, "message": msg}}


def send_like(user_id: int, times: int = None) -> dict:
    if times is None:
        times = 1
    if times > 10:
        times = 10
    return {"action": "send_like", "params": {"user_id": user_id, "times": times}}


def set_group_ban(group_id: int, user_id: int, duration: int = 0) -> dict:
    return {"action": "set_group_ban", "params": {"group_id": group_id, "user_id": user_id, "duration": duration}}


def set_group_kick(group_id: int, user_id: int, reject_add_request: bool = False) -> dict:
    return {"action": "set_group_kick", "params": {"group_id": group_id, "user_id": user_id, "reject_add_request": reject_add_request}}


def set_group_whole_ban(group_id: int, enable: bool = True) -> dict:
    return {"action": "set_group_whole_ban", "params": {"group_id": group_id, "enable": enable}}


def delete_msg(message_id: int) -> dict:
    return {"action": "delete_msg", "params": {"message_id": message_id}}


def get_group_member_info(group_id: int, user_id: int, no_cache: bool = False) -> dict:
    return {"action": "get_group_member_info", "params": {"group_id": group_id, "user_id": user_id, "no_cache": no_cache}}


def get_group_member_list(group_id: int, no_cache: bool = False) -> dict:
    return {"action": "get_group_member_list", "params": {"group_id": group_id, "no_cache": no_cache}}


def get_group_info(group_id: int, no_cache: bool = False) -> dict:
    return {"action": "get_group_info", "params": {"group_id": group_id, "no_cache": no_cache}}


def get_group_list() -> dict:
    return {"action": "get_group_list", "params": {}}


# ---- 点赞（含降级重试） ----

# 点赞次数档位：先按单次上限 10 次请求，后端明确回非 ok 时退回 1 次再试一次。
LIKE_TIMES_LADDER = (10, 1)

# `.赞我` 的连点参数：每轮 10 次，累计到 100 次为止，轮间停 1 秒（别把请求瞬时打满）。
# 上限同时是防死循环的兜底：total 每轮必增，加上下面的 batch/max_total 下限钳制，循环一定会收敛。
LIKE_BATCH = 10
LIKE_MAX_TOTAL = 100
LIKE_INTERVAL = 1.0


async def like_user(client, user_id: int, timeout: float = 5.0,
                    ladder=LIKE_TIMES_LADDER, log=None):
    """带降级重试的点赞，返回 (最终使用的 times, 最后一次的后端响应)。

    只在后端明确回了非 ok 时降到下一档。超时（响应为 None）**不**降级：那次请求
    可能其实已经成功，重发只会白占额度，也让调用方分不清到底成没成。

    局限：本函数只认得后端「报出来的」失败。若后端回 ok 却根本没落地
    （实测 NapCat 给非好友点赞就是回 ok 但对方收不到），这里没有任何信号可用，
    降级重试也不会被触发 —— 那是后端能力边界，改参数解决不了。
    """
    resp = None
    times = ladder[0] if ladder else 1
    for idx, times in enumerate(ladder):
        resp = await client.send_and_wait(send_like(user_id, times=times), timeout=timeout)
        if log:
            try:
                log(f"send_like(user_id={user_id}, times={times}) 后端返回: {resp}")
            except Exception:
                pass
        if resp is None:
            break
        if resp.get("status") == "ok":
            return times, resp
        if idx + 1 >= len(ladder):
            break
    return times, resp


def like_failed_reason(resp) -> str:
    """把后端返回里的失败原因抠成一句能直接发群里的话。"""
    if not resp:
        return "没等到后端回应"
    return str(resp.get("wording") or resp.get("message") or f"retcode={resp.get('retcode')}")[:60]


async def like_user_loop(client, user_id: int, batch: int = LIKE_BATCH,
                         max_total: int = LIKE_MAX_TOTAL, interval: float = LIKE_INTERVAL,
                         timeout: float = 5.0, log=None):
    """连着给对方点赞：每轮 `batch` 次，累计到 `max_total` 次为止，轮间停 `interval` 秒。

    与 `like_user()` 的区别：这里**不做降级**——哪一轮后端明确回非 ok 就停，已经点上的次数
    由调用方照实回报；超时（响应为 None）同样停，但结果里用 `timed_out` 标出来，因为那一轮
    可能其实已经成功，不该和「被拒」混为一谈。

    返回 {"total": 已成功累计次数, "rounds": 成功轮数, "resp": 最后一次后端响应, "timed_out": bool}。
    收尾时 resp 为 ok 表示「点满上限」正常结束；非 ok / None 表示那一轮断了。

    局限同 `like_user()`：只认得后端报出来的失败。后端回 ok 却没落地（NapCat 给非好友点赞
    就是如此）时这里看到的全是成功，会一路点到上限——那是后端能力边界，改参数解决不了。
    """
    # 循环靠 total 递增收敛，先钳死两个下限，避免 batch<=0 时原地空转
    batch = max(1, int(batch))
    max_total = max(1, int(max_total))

    total = 0
    rounds = 0
    resp = None
    while total < max_total:
        if rounds:
            await asyncio.sleep(interval)
        times = min(batch, max_total - total)   # 末轮按剩余额度收口，不会越过上限
        resp = await client.send_and_wait(send_like(user_id, times=times), timeout=timeout)
        if log:
            try:
                log(f"send_like(user_id={user_id}, times={times}) 第{rounds + 1}轮后端返回: {resp}")
            except Exception:
                pass
        if resp is None:
            return {"total": total, "rounds": rounds, "resp": None, "timed_out": True}
        if resp.get("status") != "ok":
            return {"total": total, "rounds": rounds, "resp": resp, "timed_out": False}
        total += times
        rounds += 1
    return {"total": total, "rounds": rounds, "resp": resp, "timed_out": False}
