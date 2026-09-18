import os
import json
import asyncio
import re
import random
import math
import threading
import logging
from datetime import datetime, timedelta

from PIL import Image, ImageDraw, ImageFont
import jieba

logger = logging.getLogger(__name__)

# 由插件 init() 注入。本模块只做词云的采集/统计/渲染，不自己去够全局状态 ——
# 原来它直接读 configq 和 utils（qqbot 的扁平模块），拆出来后不该再依赖别人。
_core = None


def set_core(core_api) -> None:
    global _core
    _core = core_api

# 本文件就在插件根目录（原来是 features/ 下，上溯两级才是插件根）
DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "wordcloud_data")

# 停用词
STOP_WORDS = set([
    '的', '了', '在', '是', '我', '有', '和', '就', '不', '人', '都', '一', '一个',
    '上', '也', '很', '到', '说', '要', '去', '你', '会', '着', '没有', '看', '好',
    '自己', '这', '他', '她', '它', '们', '那', '里', '为', '什么', '吗', '吧', '啊',
    '呢', '嗯', '哦', '哈', '呀', '嘛', '啦', '哎', '唉', '嗨', '嘿', '喂', '嗨',
    '这个', '那个', '怎么', '可以', '没', '还', '但', '而', '且', '或', '如果', '因为',
    '所以', '虽然', '但是', '然后', '已经', '还是', '只是', '不是', '可能', '应该',
    '比较', '非常', '真的', '其实', '知道', '觉得', '现在', '时候', '什么', '一下',
    '大家', '你们', '我们', '他们', '她们', '它们', '一些', '这里', '那里', '这样',
    '那样', '每个', '有些', '这些', '那些', '所有', '任何', '东西', '出来', '起来',
    '一下', '一些', '一样', '一切', '一般', '不会', '不能', '不要', '不过', '不',
    '太', '最', '更', '越', '才', '又', '再', '将', '把', '被', '让', '给', '对',
    '从', '向', '往', '以', '于', '与', '及', '等', '之', '其', '中', '上', '下',
    '前', '后', '左', '右', '大', '小', '多', '少', '有', '无', '能', '可', '该',
    '做', '说', '想', '看', '来', '去', '走', '跑', '吃', '喝', '睡', '玩',
    '嗯', '额', '呃', 'emm', 'emmm', 'hhh', 'haha', '哈哈哈', '嘿嘿', '233',
    '666', 'hhh', 'www', 'xswl', 'yyds', '啊啊啊', '嗯嗯', '好的', '行', 'ok', 'OK',
    '哈哈哈', '哈哈', '嘿嘿嘿', '呜呜呜', '嘤嘤嘤', 'qwq', 'QAQ', 'TAT',
    'qwq', 'Orz', 'orz', '...', '..', '。。。', '！！！', '？？？',
])

# CQ 码正则
_CQ_CODE_RE = re.compile(r'\[CQ:[^\]]+\]')
# URL 正则
_URL_RE = re.compile(r'https?://\S+')
# 纯数字/单字符
_NUM_RE = re.compile(r'^\d+$')

# 词云配色池。只留对白底对比度够的颜色——词条字号很大，
# 淡粉/淡紫/淡绿/浅青那几个（#fabed4 #dcbeff #aaffc3 #ffd8b1 #e6beff #bfef45 #42d4f4）
# 铺满一大片时几乎看不见，灰色 #a9a9a9 混在彩色里还容易被当成渲染出错，一并去掉。
_COLORS = [
    '#e6194b', '#3cb44b', '#4363d8', '#f58231', '#911eb4',
    '#f032e6', '#469990', '#9A6324', '#800000', '#808000',
    '#000075', '#1abc9c', '#2ecc71', '#3498db', '#9b59b6',
    '#34495e', '#16a085', '#27ae60', '#2980b9', '#8e44ad',
    '#d35400', '#c0392b',
]


def _ensure_dir():
    os.makedirs(DATA_DIR, exist_ok=True)


def _word_path(date_str: str) -> str:
    return os.path.join(DATA_DIR, f"{date_str}.json")


def _find_font() -> str:
    base = os.path.dirname(os.path.abspath(__file__))  # 插件根（本文件就在插件根）
    candidates = [
        os.path.join(base, 'assets', 'zt.TTF'),
        os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts', 'msyh.ttc'),
        os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts', 'simhei.ttf'),
        os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts', 'simsun.ttc'),
        '/usr/share/fonts/truetype/wqy/wqy-microhei.ttc',
        '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
    ]
    for p in candidates:
        if os.path.exists(p):
            return p
    return None


def collect_words(text: str) -> list:
    text = _CQ_CODE_RE.sub('', text)
    text = _URL_RE.sub('', text)
    text = text.strip()
    if not text:
        return []
    words = jieba.lcut(text)
    result = []
    for w in words:
        w = w.strip()
        if len(w) < 2:
            continue
        if w.lower() in STOP_WORDS or w in STOP_WORDS:
            continue
        if _NUM_RE.match(w):
            continue
        if all(c in '.,!?;:，。！？；：、""''（）()[]【】{}《》<>/\\|@#$%^&*~`+=' for c in w):
            continue
        result.append(w)
    return result


def preload_jieba():
    """
    启动期加载 jieba 词典，把首次分词的那 ~0.8s 挪到启动阶段。

    缓存目录显式指到本插件自己的 `data/cache/`。默认情况下 jieba 会把算好的前缀
    词典 dump 到 `tempfile.gettempdir()`（Linux 上是 `/tmp`），那里有两个问题：

    1. 文件名固定（`jieba.cache`），又是共享目录。**换个用户跑就撞属主** ——
       `/tmp` 带 sticky 位，只有文件属主能覆盖它，于是 `os.rename` 被拒，
       每次启动都在日志里刷一段 `Dump cache file failed` 的 traceback。
    2. `/tmp` 可能被 systemd-tmpfiles 或重启清掉。清了只是退化成重算，
       但落在那儿本来也没什么意义 —— 这是**本插件自己的**缓存。

    放到插件目录下，属主天然就是跑面板的用户，上面两条都不存在。
    """
    cache_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "cache")
    try:
        os.makedirs(cache_dir, exist_ok=True)
        # 两个旋钮一起设：tmp_dir 换目录，cache_file 换成不含路径的固定名
        jieba.dt.tmp_dir = cache_dir
        jieba.dt.cache_file = "jieba.cache"
    except Exception as e:
        # 目录建不出来（比如没写权限）不该拦住插件加载 —— 退回默认的 /tmp 继续跑，
        # 顶多是启动时多算一次 + 日志里有那行 traceback，功能不受影响。
        logger.warning(f"jieba 缓存目录不可用，退回默认临时目录: {type(e).__name__}: {e}")

    try:
        jieba.initialize()
    except Exception as e:
        # 原先这里是 `except: pass`，把问题全吞了 —— 于是只有 jieba 自己打到 stderr
        # 的那行 traceback 能看出端倪。记一条日志，至少面板日志里有据可查。
        logger.warning(f"jieba 词典预热失败（首次分词会慢一点）: {type(e).__name__}: {e}")


# ---- 词频内存缓冲 + 批量落盘 ----
# 每条消息只更新内存（极快、无 await），由 flush_loop 定时同步落盘，
# 避免过去「每条消息全量读+写+fsync」的开销。仍是单事件循环内串行，不改并发模型。
# 注意：后台 Web 线程也会调用 generate_wordcloud → flush_pending，故用锁保护跨线程访问。
_pending = {}           # {date_str: {gid_key: {word: count}}}
_pending_msgs = {}      # {date_str: {gid_key: 消息条数增量}}
_pending_lock = threading.Lock()

# 日文件里的保留键，存消息条数这类元信息。群号都是纯数字串，不会和它撞。
_META_KEY = '_meta'


def save_words(date_str: str, words: list, gid: int = 0):
    if not words:
        return
    gid_key = str(gid)
    with _pending_lock:
        day = _pending.setdefault(date_str, {})
        freq = day.setdefault(gid_key, {})
        for w in words:
            freq[w] = freq.get(w, 0) + 1


def count_message(date_str: str, gid: int = 0, n: int = 1):
    """记一条参与词云统计的消息。分词后一个词都没留下也照记，
    这样「共统计了 N 条消息」说的是真实进过统计的消息数，而不是有效词条数。
    与词频共用同一份缓冲和落盘时机。"""
    gid_key = str(gid)
    with _pending_lock:
        day = _pending_msgs.setdefault(date_str, {})
        day[gid_key] = day.get(gid_key, 0) + n


def flush_pending():
    """把内存缓冲（词频 + 消息条数）合并进当天 JSON（原子写）。全程持锁，保证跨线程调用互斥。"""
    with _pending_lock:
        if not _pending and not _pending_msgs:
            return
        snapshot = {d: {g: dict(f) for g, f in gd.items()} for d, gd in _pending.items()}
        msgs_snapshot = {d: dict(gd) for d, gd in _pending_msgs.items()}
        _pending.clear()
        _pending_msgs.clear()
        _ensure_dir()
        for date_str in sorted(set(snapshot) | set(msgs_snapshot)):
            groups_inc = snapshot.get(date_str, {})
            path = _word_path(date_str)
            data = {}
            if os.path.exists(path):
                try:
                    with open(path, 'r', encoding='utf-8') as f:
                        data = json.load(f)
                except Exception:
                    data = {}
            # 归一到 {gid: freq}
            if 'groups' in data:
                groups = data['groups']
            elif 'words' in data:
                groups = {'0': data['words']}
            else:
                groups = data
            for gid_key, inc in groups_inc.items():
                freq = groups.get(gid_key, {})
                for w, c in inc.items():
                    freq[w] = freq.get(w, 0) + c
                groups[gid_key] = freq
            msgs_inc = msgs_snapshot.get(date_str)
            if msgs_inc:
                meta = groups.get(_META_KEY)
                if not isinstance(meta, dict):
                    meta = {}
                counts = meta.get('msgs')
                if not isinstance(counts, dict):
                    counts = {}
                for gid_key, c in msgs_inc.items():
                    counts[gid_key] = counts.get(gid_key, 0) + c
                meta['msgs'] = counts
                groups[_META_KEY] = meta
            tmp = path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(groups, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)


async def flush_loop(interval: int = 60):
    """定时把词频缓冲落盘。异常不退出循环。"""
    while True:
        await asyncio.sleep(interval)
        try:
            flush_pending()
        except Exception as e:
            logger.warning(f"词云缓冲落盘失败: {e}", exc_info=True)


def load_words(date_str: str, gid: int = 0) -> dict:
    path = _word_path(date_str)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        # 新格式：顶层直接是 {gid: freq}
        if str(gid) in data:
            return data[str(gid)]
        # 旧格式：{groups: {gid: freq}}
        if 'groups' in data:
            return data['groups'].get(str(gid), {})
        # 最旧格式：{words: {w: n}}（无群号）
        if gid == 0 and 'words' in data:
            return data['words']
        return {}
    except Exception:
        return {}


def load_msg_count(date_str: str, gid: int = 0) -> int:
    """当天该群参与词云统计的消息条数。没有记录（含旧数据文件）返回 0。"""
    path = _word_path(date_str)
    if not os.path.exists(path):
        return 0
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        meta = data.get(_META_KEY)
        if not isinstance(meta, dict):
            return 0
        counts = meta.get('msgs')
        if not isinstance(counts, dict):
            return 0
        return int(counts.get(str(gid), 0))
    except Exception:
        return 0


def clear_words(date_str: str, gid: int = 0):
    path = _word_path(date_str)
    if not os.path.exists(path):
        return
    try:
        if gid:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            # 兼容两种格式
            if str(gid) in data:
                data.pop(str(gid))
            elif 'groups' in data:
                data['groups'].pop(str(gid), None)
            else:
                return
            # 消息条数一并清掉，否则下一轮统计会把今天的数带上
            meta = data.get(_META_KEY)
            if isinstance(meta, dict) and isinstance(meta.get('msgs'), dict):
                meta['msgs'].pop(str(gid), None)
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        else:
            os.remove(path)
    except Exception:
        pass



# ---------- 群名缓存 ----------
# 图上标题用群名。群消息事件本身不带群名，只能调 get_group_list 拿；
# 而后台 Web 线程里没有事件循环、没法 await，所以拿到就落盘，渲染时同步读文件。
_NAMES_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "group_names.json")
_names_cache = None      # (mtime, {gid_str: name})


def load_group_name(gid: int) -> str | None:
    """从缓存文件取群名，没有就返回 None。按 mtime 判断是否重新解析。"""
    global _names_cache
    try:
        mtime = os.path.getmtime(_NAMES_PATH)
    except OSError:
        return None
    if _names_cache is None or _names_cache[0] != mtime:
        try:
            with open(_NAMES_PATH, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if not isinstance(data, dict):
                data = {}
        except Exception:
            data = {}
        _names_cache = (mtime, data)
    return _names_cache[1].get(str(gid)) or None


async def refresh_group_names() -> dict:
    """
    拉群列表刷新群名缓存并原子落盘，返回 {gid_str: name}。

    改走 `core_api.qq` —— 原来传的是 qqbot 的 WSClient，还得在注释里记「必须在
    独立任务里调用，否则 send_and_wait 会挡住唯一读帧的协程」。系统层把那套
    底层细节封装掉了，这里直接 await 就行。
    """
    if _core is None:
        return {}
    try:
        groups = await _core.qq.get_group_list(timeout=8.0)
    except Exception as e:
        logger.warning(f"拉取群列表失败，词云标题回退到群号: {e}")
        return {}

    names = {}
    for g in groups or []:
        if not isinstance(g, dict):
            continue
        gid = g.get("group_id")
        name = (g.get("group_name") or "").strip()
        if gid is not None and name:
            names[str(gid)] = name
    if not names:
        return {}
    os.makedirs(os.path.dirname(_NAMES_PATH), exist_ok=True)
    tmp = _NAMES_PATH + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(names, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, _NAMES_PATH)
    return names


# ---------- 纯 Pillow 词云渲染 ----------

# 顶部标题带 / 底部时间戳带的高度，词条只在这两条带子中间摆放，不会压到字上
_TITLE_BAND = 62
_FOOTER_BAND = 32


def _get_font(font_path: str, size: int):
    try:
        return ImageFont.truetype(font_path, size)
    except Exception:
        return ImageFont.load_default()


def _text_bbox(draw, text, font):
    bb = draw.textbbox((0, 0), text, font=font)
    return bb[2] - bb[0], bb[3] - bb[1]


def _rects_overlap(r1, r2):
    return not (r1[2] <= r2[0] or r1[0] >= r2[2] or r1[3] <= r2[1] or r1[1] >= r2[3])


def _draw_caption(draw, W: int, H: int, font_path: str, title: str):
    """顶部居中标题（群名）+ 左下角生成时间。"""
    f_title = _get_font(font_path, 30)
    tw, th = _text_bbox(draw, title, f_title)
    draw.text(((W - tw) // 2, max((_TITLE_BAND - th) // 2 - 4, 4)), title, font=f_title, fill=(31, 41, 55))

    stamp = f"生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
    f_stamp = _get_font(font_path, 15)
    _, sh = _text_bbox(draw, stamp, f_stamp)
    draw.text((16, H - _FOOTER_BAND + max((_FOOTER_BAND - sh) // 2 - 4, 0)), stamp, font=f_stamp, fill=(0, 0, 0))


_MAX_WORDS = 40          # 上图的词条上限（按词频取前 N）
_MIN_FONT_SIZE = 14      # 再小手机上就看不清了
_VERTICAL_RATIO = 0.15   # 竖排词占比，用来填缝、让版面不那么齐整
_WORD_MARGIN = 20        # 词条外扩的空白（px）。实测这个值下相邻词净间隙约 12px，
                         # 词数和字号几乎不受影响；调小到 2（库的默认）只有 3px，字会挨上
_wc_lib_warned = False   # 库缺失的告警只打一次，别每天刷日志

# 顺时针 90°。Pillow 9.1 起常量挪进了 Image.Transpose，旧版还在模块级。
try:
    _ROTATE_CW = Image.Transpose.ROTATE_270
except AttributeError:
    _ROTATE_CW = Image.ROTATE_270


def _wc_color_func(word=None, font_size=None, position=None, orientation=None,
                   font_path=None, random_state=None):
    """给 wordcloud 库用的取色器：走我们自己的 _COLORS 调色板。
    顺带绕开它默认的 colormap 取色——那条路径会 import matplotlib。"""
    rng = random_state or random
    return rng.choice(_COLORS)


def _draw_wc_layout(wc, w: int, h: int):
    """按 wordcloud 算好的版式自己重画一遍，只为把竖排词改成顺时针旋转。
    库里把竖排写死成 ROTATE_90（逆时针），中文转完是躺倒着从下往上读；
    顺时针（ROTATE_270）则是从上往下读，和中文竖排的阅读方向一致。
    两种旋转的外接矩形完全相同（宽高互换），所以版式不受影响，只是字的朝向变了。"""
    if not getattr(wc, 'layout_', None):
        return None
    img = Image.new('RGB', (w, h), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    for (word, _), font_size, position, orientation, color in wc.layout_:
        font = ImageFont.truetype(wc.font_path, font_size)
        if orientation is not None:
            orientation = _ROTATE_CW
            font = ImageFont.TransposedFont(font, orientation=orientation)
        # anchor 必须显式写 'lt'。库占位时按 anchor='lt' 量的尺寸（wordcloud.py:512），
        # 自己画的时候却用默认的 'la'（:536），墨迹比预留的框低十几到二十像素、从下边溢出，
        # 字号越大溢得越多，相邻的词就贴上了——只有横排词有这个偏差，
        # 竖排的 TransposedFont 不认 anchor，但它量和画本来就一致，不受影响。
        draw.text((position[1], position[0]), word, fill=color, font=font, anchor='lt')
    return img


def _render_with_lib(freq: dict, w: int, h: int, font_path: str, seed: int = None):
    """用 wordcloud 库渲染词云主体，返回 w×h 的 RGB 图。
    库没装或渲染失败返回 None，由调用方回落到内置排布。
    只做词条排布，标题和生成时间由 _draw_caption 画在外层画布上。"""
    global _wc_lib_warned
    try:
        from wordcloud import WordCloud
    except Exception as e:
        if not _wc_lib_warned:
            _wc_lib_warned = True
            logger.warning(
                f"未安装 wordcloud 库（{type(e).__name__}: {e}），词云改用内置 Pillow 排布。"
                f"执行 pip install wordcloud 可获得更紧密的排版"
            )
        return None
    try:
        wc = WordCloud(
            font_path=font_path,
            width=w,
            height=h,
            background_color='white',
            mode='RGB',
            max_words=_MAX_WORDS,
            min_font_size=_MIN_FONT_SIZE,
            max_font_size=int(h * 0.42),
            relative_scaling=0.5,
            # 留一成半的词竖排。库里的竖排是逆时针旋转（中文变成从下往上读），
            # 所以这里只借它算版式，实际绘制交给 _draw_wc_layout 改成顺时针。
            prefer_horizontal=1 - _VERTICAL_RATIO,
            margin=_WORD_MARGIN,
            color_func=_wc_color_func,
            random_state=seed,       # 生产不固定种子，测试词云才固定，方便比对输出
        )
        wc.generate_from_frequencies(freq)
        return _draw_wc_layout(wc, w, h)
    except Exception as e:
        logger.warning(f"wordcloud 库渲染失败，回落到内置 Pillow 排布: {e}", exc_info=True)
        return None


def _render_pillow(draw, freq: dict, W: int, y_top: int, y_bottom: int,
                   font_path: str, rng) -> int:
    """内置的纯 Pillow 排布，wordcloud 库不可用时的兜底。返回实际放下的词数。
    矩形碰撞 + 阿基米德螺旋，排出来比 wordcloud 库松散（小词钻不进大字的空隙），
    但零额外依赖，装不上库时至少还有图。"""
    max_count = max(freq.values())
    min_count = min(freq.values())
    count_range = max(max_count - min_count, 1)

    cx, cy = W // 2, (y_top + y_bottom) // 2
    placed = 0
    occupied_rects = []

    for word, count in sorted(freq.items(), key=lambda x: x[1], reverse=True):
        ratio = (count - min_count) / count_range
        font_size = int(36 + ratio * (120 - 36))
        font = _get_font(font_path, font_size)
        color = rng.choice(_COLORS)

        tw, th = _text_bbox(draw, word, font)
        tw += 20
        th += 20

        angle = rng.uniform(0, 2 * math.pi)
        radius = 0.0
        step_angle = 0.2
        step_radius = 2.0
        max_radius = max(W, y_bottom - y_top) * 0.85

        while radius < max_radius:
            x = int(cx + radius * math.cos(angle) - tw / 2)
            y = int(cy + radius * math.sin(angle) - th / 2)
            rect = (x, y, x + tw, y + th)

            if 0 <= x and x + tw <= W and y_top <= y and y + th <= y_bottom:
                if not any(_rects_overlap(rect, r) for r in occupied_rects):
                    draw.text((x + 10, y + 10), word, font=font, fill=color)
                    occupied_rects.append(rect)
                    placed += 1
                    break

            angle += step_angle
            radius += step_radius / (2 * math.pi)

    return placed


def generate_wordcloud(date_str: str, gid: int = 0, words: dict = None, out_path: str = None,
                       title: str = None, seed: int = None) -> str | None:
    """渲染词云图，返回图片路径；没数据/没字体/一个词都放不下时返回 None。
    词条排布优先交给 wordcloud 库（紧密），库不可用时回落到内置的 Pillow 矩形排布；
    标题和生成时间两种情况都由 _draw_caption 画。
    words 传了就直接用这份词频（不读 data/wordcloud_data/，给测试词云用）；
    out_path 传了就存到指定路径（不落在 data/wordcloud_data/ 里）；
    title 传了就用它当图上标题，默认取群名（`data/group_names.json`），
    群名还没缓存到就退成「群 619473451」；
    seed 传了就固定随机版式（只给测试词云用，生产留 None 才有每天的变化）。"""
    if words is None:
        # 先把内存缓冲落盘，保证读到最新词频（每日任务与后台按需生成都走这里）
        flush_pending()
        freq = load_words(date_str, gid)
    else:
        freq = dict(words)
    if not freq:
        return None

    font_path = _find_font()
    if not font_path:
        return None

    freq = dict(sorted(freq.items(), key=lambda x: x[1], reverse=True)[:_MAX_WORDS])
    if not freq:
        return None

    W, H = 1200, 800
    bg_color = (255, 255, 255)
    img = Image.new('RGB', (W, H), bg_color)
    draw = ImageDraw.Draw(img)

    # 先画标题和生成时间，词条只在上下两条带子之间摆放
    if title is None:
        title = load_group_name(gid) or (f"群 {gid}" if gid else "群聊词云")
    _draw_caption(draw, W, H, font_path, title)
    y_top, y_bottom = _TITLE_BAND, H - _FOOTER_BAND

    cloud = _render_with_lib(freq, W, y_bottom - y_top, font_path, seed=seed)
    if cloud is not None:
        img.paste(cloud, (0, y_top))
    else:
        rng = random.Random(seed) if seed is not None else random
        if _render_pillow(draw, freq, W, y_top, y_bottom, font_path, rng) == 0:
            return None

    _ensure_dir()
    suffix = f"_g{gid}" if gid else ""
    img_path = out_path or os.path.join(DATA_DIR, f"wc_{date_str}{suffix}.png")
    img.save(img_path, 'PNG')
    return img_path


async def generate_daily(gid_list: list = None):
    """
    跑一轮每日词云：刷群名 → 逐个群生成并推送 → 清空当天词频。

    `gid_list` 省略 / 为 None 时表示**所有启用了词云的群**。定时任务就是这么调的
    （`schedule_daily(hour, generate_daily)`，框架直接调函数、传不了参数）。

    ⚠️ 这里以前写的是 `gid_list or []` —— `None or []` 是 `[]`，于是
    `enabled_groups(FEATURE, [])` 筛出来永远是空列表，**每日任务从没真正生成过
    任何一张图**，但 `clear_words(today)` 照跑不误，把当天的词频白清一遍。
    证据：`data/wordcloud_data/` 里 09-13 之后再没有自动生成的 png。

    单轮异常不往外抛（否则一次失败就会让定时任务整个停掉）。
    """
    if _core is None:
        return
    try:
        # 按群功能开关：本群关了词云就不生成也不推送。每次都重筛一遍，
        # 且不覆盖 gid_list 本身——否则以后重新开启的群再也回不来。
        targets = _core.group_control.enabled_groups("wordcloud", gid_list)
        if not targets:
            logger.info("词云每日生成：没有启用词云的群，跳过（不清词频）")
            return
        today = datetime.now().strftime('%Y-%m-%d')
        # 图上标题要用群名，发之前先刷一遍
        try:
            await refresh_group_names()
        except Exception as e:
            logger.warning(f"刷新群名失败，词云标题回退到群号: {e}")

        for gid in targets:
            try:
                # PIL 渲染是秒级的同步重活，必须丢线程池 —— 直接在事件循环里跑
                # 会把所有插件一起卡住
                img_path = await _core.run_blocking(generate_wordcloud, today, gid)
                if img_path and os.path.exists(img_path):
                    abs_path = os.path.abspath(img_path).replace('\\', '/')
                    n = load_msg_count(today, gid)
                    logger.info(f"词云每日生成：群 {gid} 已发送，共 {n} 条消息")
                    # 这几行和 main.py 的 _send_today_wordcloud() 必须保持一致 ——
                    # `.词云` 命令发的就是这些，两边不同步就会出现「手动发的和
                    # 定时发的不一样」
                    await _core.qq.send_group_msg(
                        gid,
                        f"今日词云生成成功，共统计了{n}条消息[CQ:image,file=file:///{abs_path}]")
                else:
                    logger.info(f"词云每日生成：群 {gid} 今天没有数据，跳过")
            except Exception as e:
                logger.warning(f"生成/发送群 {gid} 词云失败: {e}", exc_info=True)
        clear_words(today)
        logger.info(f"词云每日生成完成，已清空 {today} 的词频（{len(targets)} 个群）")
    except Exception as e:
        logger.error(f"每日词云任务异常，跳过本轮: {e}", exc_info=True)


async def daily_task(gid_list: list, hour: int = 22):
    """自己算时间的常驻循环。插件里改用框架的 schedule_daily，这个留着手动用。"""
    while True:
        now = datetime.now()
        target = now.replace(hour=hour, minute=0, second=0, microsecond=0)
        if now >= target:
            target += timedelta(days=1)
        await asyncio.sleep((target - now).total_seconds())
        await generate_daily(gid_list)
