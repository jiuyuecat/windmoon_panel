import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import re


# ---- CQ 码（@某人、表情等）----
# 违禁词比对、漂流瓶内容清洗前先剥掉 —— 否则「@某某 妈妈」这种消息在 full
# （整条相等）模式下永远匹配不上。原来 main.py / handlers.py / quotes.py
# 三处各拷一份正则，收敛到这里。
CQ_RE = re.compile(r"\[CQ:[^\]]*\]")


def strip_cq(text: str) -> str:
    """去掉消息里的 CQ 码（@某人、表情等）并去掉首尾空白。"""
    return CQ_RE.sub("", text).strip()


# ---- @ 定位 ----
# 群管指令（.禁言 等）定位目标、`.语录 @某人` 查别人的语录。原来 main.py 的
# .语录 分支和 handlers.py 的 _extract_at_qq 各拷一份内联正则，收敛到这里。
AT_RE = re.compile(r"\[CQ:at,qq=(\d+)\]")


def extract_at_qq(text: str) -> int | None:
    """取消息里第一个 @ 的 QQ 号；没有 @ 返回 None。"""
    m = AT_RE.search(text)
    return int(m.group(1)) if m else None
