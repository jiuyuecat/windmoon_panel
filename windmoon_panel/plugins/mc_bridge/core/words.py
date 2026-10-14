"""
内置违禁词
==========

群服互通里的「违禁词检测」用它。EasyBot 的 `sync.json` 有一个
`use_internal_prohibited_word_detection` 开关（用内置词库）和 `custom_prohibited_words`
（自定义词），所以这里要有一份内置的。

## 这份表怎么用

  - 检测在**归一化之后**做：全角转半角、去掉空格和常见分隔符（`你 好`、`你-好`）、
    把 `1`/`!`/`|` 这类形近字符统一。不然加个空格或符号就绕过去了。
  - 替换（`replace_prohibited_word`）时按**原文**替换命中区间，不替换归一化后的文本，
    否则发出去的消息会莫名其妙变成全角/去空格的样子。
  - 词库故意**不长**：内置表只兜最常见的脏话和广告词，剩下的靠自定义词。
    内置表越长越容易误伤（比如「干」这种单字，正常说话天天用）。

## 想加词

面板「群服互通」页里的自定义词就够了，不用改这个文件 —— 这里的表是给
「新装的、还没配自定义词」的情况兜底的。
"""

import re
from typing import List, Tuple

#: 内置词库。都是「单独出现也基本可以确定是违规」的词，不做单字匹配。
INTERNAL_WORDS: List[str] = [
    # 广告 / 引流
    "加群", "进群", "私服", "开服", "外挂", "辅助", "脚本", "代练", "代充",
    "刷物品", "刷金币", "出售金币", "低价出", "工作室", "秒到账",
    # 辱骂（保留少量最典型的，够用就行）
    "傻逼", "煞笔", "沙比", "智障", "弱智", "脑残", "废物", "垃圾玩意",
    "操你", "草你", "日你", "你妈", "尼玛", "去死", "死全家",
    # 涉政/涉黄是最容易出事的两类，只放最基础的两个词根
    "色情", "裸聊",
]

#: 归一化时要抹掉的分隔符（用户插在词中间的干扰符）
_SEPARATORS = " \t\u3000-_·.,，。！!？?*~+|=()（）[]【】<>《》\"'`^&$#@%:：;；/\\"

#: 全角 → 半角。先做这一步，再做下面的形近替换，两步不能合（合起来会让
#: `０` 和 `0` 归一化成两个不同的结果）。
_FULLWIDTH = {
    "０": "0", "１": "1", "２": "2", "３": "3", "４": "4",
    "５": "5", "６": "6", "７": "7", "８": "8", "９": "9",
    "ａ": "a", "ｂ": "b", "ｃ": "c", "ｄ": "d", "ｅ": "e", "ｆ": "f",
    "ｇ": "g", "ｈ": "h", "ｉ": "i", "ｊ": "j", "ｋ": "k", "ｌ": "l",
    "ｍ": "m", "ｎ": "n", "ｏ": "o", "ｐ": "p", "ｑ": "q", "ｒ": "r",
    "ｓ": "s", "ｔ": "t", "ｕ": "u", "ｖ": "v", "ｗ": "w", "ｘ": "x",
    "ｙ": "y", "ｚ": "z",
}

#: 形近字符统一。字母替数字（`sh1t` → `shit`）这类绕过手法很常见。
#: **注意**：这些键不能在 _SEPARATORS 里 —— 那样会被当分隔符丢掉，永远轮不到这里。
_FOLD = {
    "0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t",
    "丨": "i", "l": "i",
}


def _fold(ch: str) -> str:
    return _FOLD.get(_FULLWIDTH.get(ch, ch), ch)


def normalize(text: str) -> str:
    """归一化：小写、抹分隔符、形近字符统一。只用于**检测**，不用于替换。"""
    out = []
    for ch in str(text or "").lower():
        if ch in _SEPARATORS:
            continue
        out.append(_fold(ch))
    return "".join(out)


def split_words(raw) -> List[str]:
    """把自定义词拆成列表。EasyBot 那边是一个字符串，换行/逗号/分号都能当分隔符。"""
    if isinstance(raw, (list, tuple)):
        items = [str(w) for w in raw]
    else:
        items = re.split(r"[\n,，;；、]+", str(raw or ""))
    seen, out = set(), []
    for w in items:
        w = w.strip()
        if w and w not in seen:
            seen.add(w)
            out.append(w)
    return out


def build(words_raw, *, use_internal: bool = True) -> List[str]:
    """本次要用到的词表：内置（可选）+ 自定义。自定义词短的排前面，先匹配更准。"""
    words = list(INTERNAL_WORDS) if use_internal else []
    words += split_words(words_raw)
    # 长的先匹配：命中「傻逼玩意」时不该先被「傻逼」切走，不然替换出来少一截
    return sorted(set(w for w in words if w), key=len, reverse=True)


def detect(text: str, words: List[str]) -> List[Tuple[str, int, int]]:
    """找出命中的词。返回 [(命中的词, 在**原文**里的起止位置), …]。

    归一化会改变长度（抹掉分隔符），所以不能拿归一化后的下标去切原文。
    做法：在归一化文本上找到命中位置，再用「逐字符映射」把位置还原回原文。
    """
    if not text or not words:
        return []
    norm, indexes = _normalize_with_map(text)
    hits = []
    for word in words:
        key = normalize(word)
        if not key:
            continue
        start = 0
        while True:
            at = norm.find(key, start)
            if at < 0:
                break
            # 映射回原文的区间：norm[at] 对应 text 的 indexes[at]，结尾同理
            begin = indexes[at]
            end = indexes[at + len(key) - 1] + 1
            hits.append((word, begin, end))
            start = at + len(key)
    return _merge(hits)


def _normalize_with_map(text: str) -> Tuple[str, List[int]]:
    """归一化，同时记下每个归一化字符来自原文的哪个下标。"""
    chars, indexes = [], []
    for i, ch in enumerate(str(text or "").lower()):
        if ch in _SEPARATORS:
            continue
        chars.append(_fold(ch))
        indexes.append(i)
    return "".join(chars), indexes


def _merge(hits: List[Tuple[str, int, int]]) -> List[Tuple[str, int, int]]:
    """去掉互相重叠的命中（同一个词被两个词条同时命中时只留一个）。"""
    out: List[Tuple[str, int, int]] = []
    for word, begin, end in sorted(hits, key=lambda h: (h[1], -h[2])):
        if out and begin < out[-1][2]:
            continue
        out.append((word, begin, end))
    return out


def mask(text: str, hits: List[Tuple[str, int, int]], mask_char: str = "*") -> str:
    """把命中的区间替换成遮挡字符。按**原文**下标切，不动其余字符。"""
    if not hits:
        return text
    out, cursor = [], 0
    for _word, begin, end in hits:
        out.append(text[cursor:begin])
        out.append(mask_char * max(1, end - begin))
        cursor = end
    out.append(text[cursor:])
    return "".join(out)
