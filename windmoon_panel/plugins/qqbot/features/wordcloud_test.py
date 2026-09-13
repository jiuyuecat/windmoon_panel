import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import tempfile
from datetime import datetime

from wordcloud_gen import generate_wordcloud, _find_font


# 内置样例词频（原 tests/test_wc.py 里的那份），用来验证字体解析与渲染排版是否正常。
# 故意做成词频跨度大（50 → 3），这样字号从最大到最小都会被用到。
SAMPLE_WORDS = {
    "人工智能": 50,
    "机器学习": 40,
    "深度学习": 35,
    "神经网络": 30,
    "自然语言处理": 25,
    "计算机视觉": 20,
    "强化学习": 18,
    "数据挖掘": 15,
    "大数据": 14,
    "云计算": 13,
    "边缘计算": 12,
    "物联网": 11,
    "区块链": 10,
    "算法": 9,
    "模型": 8,
    "训练": 7,
    "推理": 6,
    "部署": 5,
    "优化": 4,
    "评估": 3,
}


def generate_test_wordcloud(words: dict = None) -> str | None:
    """用样例词频渲染一张测试词云，图片落在系统临时目录。

    与真实词云的区别：不读也不写 data/wordcloud_data/，不碰任何群的真实词频，
    因此不必先选群、也不会污染当天数据。返回临时图片路径（调用方读完自行删除），
    渲染失败返回 None。
    """
    fd, path = tempfile.mkstemp(prefix="wc_test_", suffix=".png")
    os.close(fd)
    try:
        img_path = generate_wordcloud(
            datetime.now().strftime('%Y-%m-%d'),
            gid=0,
            words=words or SAMPLE_WORDS,
            out_path=path,
            title="测试词云（内置样例数据）",
            seed=42,   # 固定版式，方便前后两次输出对比
        )
    except Exception:
        _cleanup(path)
        raise
    if not img_path:
        _cleanup(path)
        return None
    return img_path


def font_metrics_info() -> dict:
    """返回当前字体在若干典型字号下的 bbox 和 mask_size，方便调布局时排查。
    测试文本为词云里最常见的几类字符：两字、四字、纯英文、符号。
    格式：{"font_path": "...", "tests": [{"text": "...", "size": N, "bbox": [...], "mask_size": [...]}]}
    字体缺失时 font_path 为 None、tests 为空列表。"""
    from PIL import Image, ImageDraw, ImageFont
    font_path = _find_font()
    if not font_path:
        return {"font_path": None, "tests": []}
    tests = []
    for text in ('你好', '测试', '词云', '人工智能', 'Hello', 'AI', 'a'):
        for size in (20, 40, 80):
            font = ImageFont.truetype(font_path, size)
            bbox = list(font.getbbox(text))
            mask_size = list(font.getmask(text).size)
            tests.append({"text": text, "size": size, "bbox": bbox, "mask_size": mask_size})
    return {"font_path": font_path, "tests": tests}


def _cleanup(path: str):
    try:
        os.remove(path)
    except OSError:
        pass


if __name__ == "__main__":
    # 手动跑：python features/wordcloud_test.py
    # 打印生成的临时图片路径（不会自动删），同时打印字体信息
    print("=== 测试词云 ===")
    print(generate_test_wordcloud())
    print()
    print("=== 字体信息 ===")
    import json
    print(json.dumps(font_metrics_info(), ensure_ascii=False, indent=2))
