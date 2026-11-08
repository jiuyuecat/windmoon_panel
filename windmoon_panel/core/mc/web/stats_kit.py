# -*- coding: utf-8 -*-
"""
「服务器数据」栏目共享图表库
============================

和 `kit.py` 一样，这里只导出裸的 CSS / JS 字符串（**不含** `<style>` / `<script>`
标签），由页面自己塞进去：

    from ..stats_kit import STATS_CSS, STATS_JS
    return '<div id="mc-root"><style>%s</style>%s<script>%s</script></div>' % (
        STATS_CSS, body, STATS_JS)

JS 侧在全局（或页面 IIFE 内）定义一个 `SC` 对象，提供七种图：

    SC.line(box, {series:[{name, points:[{x,y}], color}], yMax, yTicks, xLabels, unit, height})
    SC.bars(box, {labels, values, color, height})
    SC.stacked(box, {labels, series:[{name, values, color}], height})
    SC.pie(box, {items:[{label, value, color}], height})
    SC.calendar(box, {days:[{ts, value}], weeks, height})
    SC.punch(box, {cells:[{weekday, hour, count}], height})
    SC.world(box, {values:{iso2小写: count}, height})

设计要点（为什么这么写）：

1. **文字一律不进被拉伸的 SVG**。折线 / 柱状 / 堆叠这三个图的坐标轴必须填满
   容器，只能 `preserveAspectRatio="none"`，于是 SVG 里的 `<text>` 会被
   非等比拉伸成一团糊。所以这三个图的 SVG 只画线条和色块，坐标轴文字用绝对定位
   的 HTML `<span>` 铺在 `.sc-layer` 上 —— 字号永远是 11px，怎么拉都不变形。
   饼图 / 日历 / 打卡 / 地图则反过来用 `meet`（几何不能变形），文字留在 SVG 里
   也是清晰的。
2. **颜色只用 CSS 变量**（`--primary / --ok / --warn / --danger / --muted /
   --surface-2 / --border-strong / --chart-*`）。全文件唯一写死的颜色是地图
   无数据时的底色 `#D4E6F8`，因为要和 `world.svg` 里 `<g fill="#D4E6F8">` 对上。
   注：契约里提到的 `--text-2` 在 `core/static/css/windmoon.css` 里并不存在，
   所以这里用 `--sc-text2: var(--text-2, var(--muted))` 兜一层，将来主题真加了
   `--text-2` 也能自动跟上。
3. **空数据不抛错、不留白框**：没有点 / 全 0 / 空数组一律居中显示「暂无数据」。
   地图是例外 —— 地图本身就是内容，没数据时照常画全球底图，再叠一个「暂无数据」小胶囊。
4. **每个函数先清空 box 再画**：页面切服务器 / 切区间会反复调同一个 box。
"""

import json

# --------------------------------------------------------------------------
# 中文/英文国家地区名 → world.svg 的 `<path id>`
# --------------------------------------------------------------------------
# 这份表的 value 是 **Highcharts 地图 2.3.3 的 hc-key**（也就是 world.svg 里
# `<path id="xx">` 的 id、小写），不是标准 ISO2 —— 拿它去给地图上色才对得上。
#
# 核对过 world.svg 的 212 条 path 之后，有 9 条 hc-key 跟真 ISO2 不一样，
# 照标准 ISO 表硬套会全错：
#
#   sp  = Spratly Islands（南沙群岛）  ← 不是西班牙，西班牙是 es
#   bu  = Bajo Nuevo Bank              ← 不是缅甸，缅甸是 mm
#   sh  = Scarborough Reef             ← 不是圣赫勒拿，本图里没有圣赫勒拿
#   sw  = Serranilla Bank
#   jk  = Siachen Glacier（锡亚琴冰川）
#   nc  = Northern Cyprus（北塞浦路斯） ← 不是新喀里多尼亚
#   cnm = Cyprus No Mans Area（塞浦路斯无人区）
#   kv  = Kosovo（科索沃）
#   sx  = Somaliland（索马里兰）        ← 不是荷属圣马丁
#
# 另外本图**没有** hk / mo / tw 几何，香港、澳门、台湾按惯例并入 cn；因为
# `SC.world` 对同一个 id 的数值是**求和**的，三者不会互相覆盖。
#
# 还有一批小属地（法属圭亚那、开曼、泽西……）world.svg 里根本没有面，value
# 给的是真 ISO2 小写，`SC.world` 找不到对应 path 就自然跳过，不会报错；
# 圣赫勒拿 / 新喀里多尼亚 / 荷属圣马丁这三个因为 sh / nc / sx 在本图里被别的
# 政权占用了，硬塞会张冠李戴，所以直接不收。
COUNTRY_ISO = {
    # ---------------- 中国及港澳台（本图统一并入 cn） ----------------
    "中国": "cn",
    "中国大陆": "cn",
    "中华人民共和国": "cn",
    "中国香港": "cn",
    "中国台湾": "cn",
    "中国澳门": "cn",
    "香港": "cn",
    "香港特别行政区": "cn",
    "香港岛": "cn",
    "台湾": "cn",
    "台湾省": "cn",
    "澳门": "cn",
    "澳门特别行政区": "cn",

    # ---------------- 亚洲 ----------------
    "日本": "jp",
    "韩国": "kr",
    "大韩民国": "kr",
    "朝鲜": "kp",
    "蒙古": "mn",
    "新加坡": "sg",
    "马来西亚": "my",
    "印度尼西亚": "id",
    "印度尼西亚共和国": "id",
    "菲律宾": "ph",
    "泰国": "th",
    "越南": "vn",
    "缅甸": "mm",
    "柬埔寨": "kh",
    "老挝": "la",
    "文莱": "bn",
    "文莱达鲁萨兰国": "bn",
    "东帝汶": "tl",
    "印度": "in",
    "巴基斯坦": "pk",
    "孟加拉国": "bd",
    "尼泊尔": "np",
    "斯里兰卡": "lk",
    "不丹": "bt",
    "马尔代夫": "mv",
    "阿富汗": "af",
    "哈萨克斯坦": "kz",
    "吉尔吉斯斯坦": "kg",
    "塔吉克斯坦": "tj",
    "土库曼斯坦": "tm",
    "乌兹别克斯坦": "uz",
    "伊朗": "ir",
    "伊朗伊斯兰共和国": "ir",
    "伊拉克": "iq",
    "叙利亚": "sy",
    "约旦": "jo",
    "黎巴嫩": "lb",
    "以色列": "il",
    "巴勒斯坦": "ps",          # world.svg 无 ps 面，不会着色
    "沙特阿拉伯": "sa",
    "阿联酋": "ae",
    "阿拉伯联合酋长国": "ae",
    "卡塔尔": "qa",
    "科威特": "kw",
    "巴林": "bh",
    "阿曼": "om",
    "也门": "ye",
    "土耳其": "tr",
    "塞浦路斯": "cy",
    "北塞浦路斯": "nc",
    "塞浦路斯无人区": "cnm",
    "格鲁吉亚": "ge",
    "亚美尼亚": "am",
    "阿塞拜疆": "az",

    # ---------------- 欧洲 ----------------
    "俄罗斯": "ru",
    "俄罗斯联邦": "ru",
    "乌克兰": "ua",
    "白俄罗斯": "by",
    "波兰": "pl",
    "捷克": "cz",
    "捷克共和国": "cz",
    "斯洛伐克": "sk",
    "匈牙利": "hu",
    "罗马尼亚": "ro",
    "保加利亚": "bg",
    "摩尔多瓦": "md",
    "立陶宛": "lt",
    "拉脱维亚": "lv",
    "爱沙尼亚": "ee",
    "芬兰": "fi",
    "瑞典": "se",
    "挪威": "no",
    "丹麦": "dk",
    "冰岛": "is",
    "爱尔兰": "ie",
    "英国": "gb",
    "大不列颠及北爱尔兰联合王国": "gb",
    "法国": "fr",
    "德国": "de",
    "荷兰": "nl",
    "尼德兰": "nl",
    "比利时": "be",
    "卢森堡": "lu",
    "瑞士": "ch",
    "奥地利": "at",
    "意大利": "it",
    "西班牙": "es",
    "葡萄牙": "pt",
    "希腊": "gr",
    "斯洛文尼亚": "si",
    "克罗地亚": "hr",
    "波黑": "ba",
    "波斯尼亚和黑塞哥维那": "ba",
    "塞尔维亚": "rs",
    "黑山": "me",
    "北马其顿": "mk",
    "阿尔巴尼亚": "al",
    "马耳他": "mt",
    "摩纳哥": "mc",
    "安道尔": "ad",
    "圣马力诺": "sm",
    "梵蒂冈": "va",
    "列支敦士登": "li",
    "科索沃": "kv",
    "法罗群岛": "fo",
    "格陵兰": "gl",
    "直布罗陀": "gi",          # 无面
    "泽西岛": "je",            # 无面
    "根西岛": "gg",            # 无面
    "马恩岛": "im",            # 无面
    "奥兰群岛": "ax",          # 无面

    # ---------------- 非洲 ----------------
    "埃及": "eg",
    "利比亚": "ly",
    "突尼斯": "tn",
    "阿尔及利亚": "dz",
    "摩洛哥": "ma",
    "西撒哈拉": "eh",
    "毛里塔尼亚": "mr",
    "马里": "ml",
    "尼日尔": "ne",
    "乍得": "td",
    "苏丹": "sd",
    "南苏丹": "ss",
    "埃塞俄比亚": "et",
    "厄立特里亚": "er",
    "吉布提": "dj",
    "索马里": "so",
    "索马里兰": "sx",
    "肯尼亚": "ke",
    "乌干达": "ug",
    "坦桑尼亚": "tz",
    "卢旺达": "rw",
    "布隆迪": "bi",
    "刚果（金）": "cd",
    "刚果民主共和国": "cd",
    "刚果（布）": "cg",
    "刚果共和国": "cg",
    "中非": "cf",
    "中非共和国": "cf",
    "喀麦隆": "cm",
    "尼日利亚": "ng",
    "贝宁": "bj",
    "多哥": "tg",
    "加纳": "gh",
    "科特迪瓦": "ci",
    "利比里亚": "lr",
    "塞拉利昂": "sl",
    "几内亚": "gn",
    "几内亚比绍": "gw",
    "塞内加尔": "sn",
    "冈比亚": "gm",
    "佛得角": "cv",
    "圣多美和普林西比": "st",
    "加蓬": "ga",
    "赤道几内亚": "gq",
    "安哥拉": "ao",
    "赞比亚": "zm",
    "马拉维": "mw",
    "莫桑比克": "mz",
    "津巴布韦": "zw",
    "纳米比亚": "na",
    "博茨瓦纳": "bw",
    "南非": "za",
    "莱索托": "ls",
    "斯威士兰": "sz",
    "马达加斯加": "mg",
    "毛里求斯": "mu",
    "塞舌尔": "sc",
    "科摩罗": "km",
    "留尼汪": "re",            # 无面
    "马约特": "yt",            # 无面

    # ---------------- 北美洲 / 中美洲 / 加勒比 ----------------
    "美国": "us",
    "美利坚合众国": "us",
    "加拿大": "ca",
    "墨西哥": "mx",
    "古巴": "cu",
    "海地": "ht",
    "多米尼加": "do",
    "多米尼加共和国": "do",
    "牙买加": "jm",
    "巴哈马": "bs",
    "特立尼达和多巴哥": "tt",
    "巴巴多斯": "bb",
    "圣卢西亚": "lc",
    "格林纳达": "gd",
    "圣文森特和格林纳丁斯": "vc",
    "安提瓜和巴布达": "ag",
    "多米尼克": "dm",
    "圣基茨和尼维斯": "kn",
    "伯利兹": "bz",
    "危地马拉": "gt",
    "洪都拉斯": "hn",
    "萨尔瓦多": "sv",
    "尼加拉瓜": "ni",
    "哥斯达黎加": "cr",
    "巴拿马": "pa",
    "波多黎各": "pr",
    "关岛": "gu",
    "美属维尔京群岛": "vi",
    "美属萨摩亚": "as",
    "北马里亚纳群岛": "mp",
    "百慕大": "bm",            # 无面
    "开曼群岛": "ky",          # 无面
    "特克斯和凯科斯群岛": "tc",  # 无面
    "英属维尔京群岛": "vg",     # 无面
    "安圭拉": "ai",            # 无面
    "蒙特塞拉特": "ms",        # 无面
    "马提尼克": "mq",          # 无面
    "瓜德罗普": "gp",          # 无面
    "圣巴泰勒米": "bl",        # 无面
    "圣马丁": "mf",            # 无面
    "圣皮埃尔和密克隆": "pm",   # 无面
    "阿鲁巴": "aw",            # 无面
    "库拉索": "cw",            # 无面
    "加勒比荷兰": "bq",        # 无面

    # ---------------- 南美洲 ----------------
    "哥伦比亚": "co",
    "委内瑞拉": "ve",
    "圭亚那": "gy",
    "苏里南": "sr",
    "法属圭亚那": "gf",        # 无面
    "厄瓜多尔": "ec",
    "秘鲁": "pe",
    "巴西": "br",
    "玻利维亚": "bo",
    "巴拉圭": "py",
    "乌拉圭": "uy",
    "阿根廷": "ar",
    "智利": "cl",
    "福克兰群岛": "fk",        # 无面

    # ---------------- 大洋洲 / 极地 ----------------
    "澳大利亚": "au",
    "新西兰": "nz",
    "斐济": "fj",
    "巴布亚新几内亚": "pg",
    "所罗门群岛": "sb",
    "瓦努阿图": "vu",
    "萨摩亚": "ws",
    "汤加": "to",
    "图瓦卢": "tv",
    "基里巴斯": "ki",
    "瑙鲁": "nr",
    "帕劳": "pw",
    "密克罗尼西亚": "fm",
    "马绍尔群岛": "mh",
    "新喀里多尼亚": "nc-nc",   # 无面；本图 nc 被北塞浦路斯占用，值只作占位
    "法属波利尼西亚": "pf",     # 无面
    "纽埃": "nu",              # 无面
    "库克群岛": "ck",          # 无面
    "托克劳": "tk",            # 无面
    "瓦利斯和富图纳": "wf",     # 无面
    "诺福克岛": "nf",          # 无面
    "皮特凯恩": "pn",          # 无面
    "南极洲": "aq",            # 无面
    "英国印度洋领地": "io",     # 无面
    "斯瓦尔巴和扬马延": "sj",   # 无面

    # ---------------- 争议地 / 特殊区域（world.svg 真有的非标准条目） ----------------
    "南沙群岛": "sp",
    "斯普拉特利群岛": "sp",
    "斯卡伯勒浅滩": "sh",
    "黄岩岛": "sh",
    "塞拉尼利亚浅滩": "sw",
    "巴霍努埃沃浅滩": "bu",
    "锡亚琴冰川": "jk",

    # ---------------- 英文名（ip2region v4 实测国家字段就是英文） ----------------
    # 说明：把 xdb 的 55.4 万条段索引全枚举了一遍，242 个不同的国家字段里
    # 只有「中国 / 印度 / 美国」是中文，其余全是英文（United States、France…）。
    # 所以只覆盖中文名的话，境外玩家的地图会整片不上色 —— 这些英文名必须收进来。
    "United States": "us",
    "United States of America": "us",
    "France": "fr",
    "India": "in",
    "Japan": "jp",
    "Germany": "de",
    "Spain": "es",
    "Russia": "ru",
    "Canada": "ca",
    "United Kingdom": "gb",
    "Italy": "it",
    "Brazil": "br",
    "Thailand": "th",
    "Indonesia": "id",
    "Australia": "au",
    "Netherlands": "nl",
    "Viet Nam": "vn",
    "Vietnam": "vn",
    "Philippines": "ph",
    "Switzerland": "ch",
    "Türkiye": "tr",
    "Turkey": "tr",
    "Hungary": "hu",
    "Malaysia": "my",
    "Ireland": "ie",
    "Norway": "no",
    "Sweden": "se",
    "Czechia": "cz",
    "Czech Republic": "cz",
    "Poland": "pl",
    "Mexico": "mx",
    "Finland": "fi",
    "Argentina": "ar",
    "Romania": "ro",
    "Bulgaria": "bg",
    "Colombia": "co",
    "New Zealand": "nz",
    "Singapore": "sg",
    "South Korea": "kr",
    "Korea": "kr",
    "Austria": "at",
    "Ukraine": "ua",
    "Belgium": "be",
    "South Africa": "za",
    "Portugal": "pt",
    "Denmark": "dk",
    "Bangladesh": "bd",
    "Kazakhstan": "kz",
    "Pakistan": "pk",
    "Peru": "pe",
    "Chile": "cl",
    "Iraq": "iq",
    "Venezuela": "ve",
    "Greece": "gr",
    "Israel": "il",
    "Ecuador": "ec",
    "Slovenia": "si",
    "Nigeria": "ng",
    "Iran": "ir",
    "Puerto Rico": "pr",
    "United Arab Emirates": "ae",
    "Saudi Arabia": "sa",
    "Cambodia": "kh",
    "Dominican Republic": "do",
    "Luxembourg": "lu",
    "Myanmar": "mm",
    "Croatia": "hr",
    "Malta": "mt",
    "Moldova": "md",
    "Serbia": "rs",
    "Slovakia": "sk",
    "Honduras": "hn",
    "Egypt": "eg",
    "Lithuania": "lt",
    "Kenya": "ke",
    "Panama": "pa",
    "Estonia": "ee",
    "Paraguay": "py",
    "Latvia": "lv",
    "Albania": "al",
    "El Salvador": "sv",
    "Jordan": "jo",
    "North Macedonia": "mk",
    "Cyprus": "cy",
    "Nepal": "np",
    "Costa Rica": "cr",
    "Lebanon": "lb",
    "Morocco": "ma",
    "Qatar": "qa",
    "Kuwait": "kw",
    "Tanzania": "tz",
    "United Republic of Tanzania": "tz",
    "Tunisia": "tn",
    "Afghanistan": "af",
    "Georgia": "ge",
    "Ghana": "gh",
    "Uzbekistan": "uz",
    "Guatemala": "gt",
    "Oman": "om",
    "Syria": "sy",
    "Armenia": "am",
    "Bolivia": "bo",
    "Montenegro": "me",
    "Trinidad and Tobago": "tt",
    "DR Congo": "cd",
    "Democratic Republic of the Congo": "cd",
    "Iceland": "is",
    "Mauritius": "mu",
    "Algeria": "dz",
    "Belarus": "by",
    "Guam": "gu",
    "Papua New Guinea": "pg",
    "Antigua and Barbuda": "ag",
    "Azerbaijan": "az",
    "Laos": "la",
    "Liechtenstein": "li",
    "Palestine": "ps",
    "Sri Lanka": "lk",
    "Bahrain": "bh",
    "Côte d'Ivoire": "ci",
    "Ivory Coast": "ci",
    "Mongolia": "mn",
    "Nicaragua": "ni",
    "Bosnia and Herzegovina": "ba",
    "Cameroon": "cm",
    "Kyrgyzstan": "kg",
    "Seychelles": "sc",
    "United States Virgin Islands": "vi",
    "Uruguay": "uy",
    "Yemen": "ye",
    "Barbados": "bb",
    "Belize": "bz",
    "Tajikistan": "tj",
    "Uganda": "ug",
    "Guyana": "gy",
    "Mozambique": "mz",
    "Namibia": "na",
    "Saint Vincent and the Grenadines": "vc",
    "San Marino": "sm",
    "Zambia": "zm",
    "Angola": "ao",
    "Burkina Faso": "bf",
    "Burundi": "bi",
    "Cayman Islands": "ky",
    "Fiji": "fj",
    "Grenada": "gd",
    "Jamaica": "jm",
    "Kosovo": "kv",
    "Martinique": "mq",
    "Saint Lucia": "lc",
    "Brunei Darussalam": "bn",
    "Brunei": "bn",
    "Cuba": "cu",
    "Dominica": "dm",
    "Gabon": "ga",
    "Libya": "ly",
    "Malawi": "mw",
    "Réunion": "re",
    "Sudan": "sd",
    "Zimbabwe": "zw",
    "American Samoa": "as",
    "Andorra": "ad",
    "Bahamas": "bs",
    "The Bahamas": "bs",
    "Bermuda": "bm",
    "Bhutan": "bt",
    "Chad": "td",
    "Gambia": "gm",
    "Greenland": "gl",
    "Madagascar": "mg",
    "Maldives": "mv",
    "Monaco": "mc",
    "Nauru": "nr",
    "Niger": "ne",
    "Rwanda": "rw",
    "Saint Kitts and Nevis": "kn",
    "Samoa": "ws",
    "Senegal": "sn",
    "Somalia": "so",
    "Timor-Leste": "tl",
    "East Timor": "tl",
    "Anguilla": "ai",
    "Benin": "bj",
    "Botswana": "bw",
    "Cabo Verde": "cv",
    "Cape Verde": "cv",
    "Caribbean Netherlands": "bq",
    "Comoros": "km",
    "Congo": "cg",
    "Republic of Congo": "cg",
    "Curaçao": "cw",
    "Djibouti": "dj",
    "Equatorial Guinea": "gq",
    "Guinea": "gn",
    "Haiti": "ht",
    "Micronesia": "fm",
    "Federated States of Micronesia": "fm",
    "Sao Tome and Principe": "st",
    "South Sudan": "ss",
    "Central African Republic": "cf",
    "Eswatini": "sz",
    "Ethiopia": "et",
    "Falkland Islands": "fk",
    "Faroe Islands": "fo",
    "French Polynesia": "pf",
    "Gibraltar": "gi",
    "Guadeloupe": "gp",
    "Guernsey": "gg",
    "Guinea-Bissau": "gw",
    "Isle of Man": "im",
    "Jersey": "je",
    "Kiribati": "ki",
    "Mali": "ml",
    "Palau": "pw",
    "Saint Barthélemy": "bl",
    "Saint Martin": "mf",
    "Saint Pierre and Miquelon": "pm",
    "Sierra Leone": "sl",
    "Solomon Islands": "sb",
    "Suriname": "sr",
    "Tonga": "to",
    "Tuvalu": "tv",
    "Vanuatu": "vu",
    "Åland": "ax",
    "Aruba": "aw",
    "Eritrea": "er",
    "French Guiana": "gf",
    "Lesotho": "ls",
    "Liberia": "lr",
    "Marshall Islands": "mh",
    "New Caledonia": "nc-nc",
    "Niue": "nu",
    "Northern Mariana Islands": "mp",
    "Togo": "tg",
    "Tokelau": "tk",
    "Turkmenistan": "tm",
    "Wallis and Futuna": "wf",
    "Antarctica": "aq",
    "British Indian Ocean Territory": "io",
    "British Virgin Islands": "vg",
    "Cook Islands": "ck",
    "Holy See": "va",
    "Vatican": "va",
    "Montserrat": "ms",
    "Turks and Caicos Islands": "tc",
    "Mauritania": "mr",
    "Mayotte": "yt",
    "Norfolk Island": "nf",
    "North Korea": "kp",
    "Pitcairn": "pn",
    "Somaliland": "sx",
    "Northern Cyprus": "nc",
    "Cyprus No Mans Area": "cnm",
    "Siachen Glacier": "jk",
    "Spratly Islands": "sp",
    "Scarborough Reef": "sh",
    "Serranilla Bank": "sw",
    "Bajo Nuevo Bank (Petrel Is.)": "bu",
    "Western Sahara": "eh",
    "United States Minor Outlying Islands": "um",
    "Svalbard and Jan Mayen": "sj",
    "Reserved": "",            # xdb 占位值，不上色
}


def _has_cjk(text: str) -> bool:
    """字符串里有没有汉字（用来把中文名挑出来做反查）。"""
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def _build_iso_name() -> dict:
    """反查表：ISO2 → 首选中文名（地图 hover 用）。

    `COUNTRY_ISO` 是按「中国 → 组内第一条优先」的顺序写的，所以直接取第一次
    出现的那个中文名就是最规范的简称（如 cn → 中国、us → 美国）。
    """
    out = {}
    for name, iso in COUNTRY_ISO.items():
        if iso and _has_cjk(name) and iso not in out:
            out[iso] = name
    return out


#: ISO2（= world.svg path id）→ 首选中文名
ISO_NAME = _build_iso_name()


# --------------------------------------------------------------------------
# CSS
# --------------------------------------------------------------------------

STATS_CSS = r"""
/* ==================== 服务器数据：共享图表库 SC ====================
   全部挂在 .sc- 前缀下，不碰面板既有的类名。颜色一律走 CSS 变量。 */
.sc-wrap { --sc-text2: var(--text-2, var(--muted)); position: relative; width: 100%;
           font-size: 12px; color: var(--text); }
.sc-wrap * { box-sizing: border-box; }
.sc-plot { position: relative; width: 100%; }

/* SVG 本体：坐标轴图让它填满 plot（外面的 HTML 文字层负责挡拉伸）；
   地图 / 饼图 / 网格用 meet，几何不许变形 */
.sc-svg { display: block; }

/* 绝对定位的 HTML 文字层：字号是 px，不会被 preserveAspectRatio 拉伸 */
.sc-layer { position: absolute; inset: 0; pointer-events: none; }
.sc-xlab, .sc-ylab { position: absolute; font-size: 11px; line-height: 1;
                     color: var(--sc-text2); white-space: nowrap; pointer-events: none; }
.sc-ylab { text-align: right; transform: translateY(50%); }
/* x 轴标签比 y 轴再淡一档：它是「参考」，不该跟数据抢视线 */
.sc-xlab { transform: translateX(-50%); color: var(--sc-text2); opacity: .82; }

/* 图例 */
.sc-legend { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 16px;
             margin-bottom: 8px; font-size: 12px; color: var(--sc-text2); }
.sc-legend > span { display: inline-flex; align-items: center; white-space: nowrap; }
.sc-legend i { width: 10px; height: 10px; border-radius: 3px; margin-right: 6px; flex: none; }
.sc-legend--col { flex-direction: column; align-items: flex-start; gap: 7px;
                  margin: 0; min-width: 0; }
.sc-legend--col > span { white-space: normal; }
.sc-legend .sc-legend-val { color: var(--text); margin-left: 6px; }

/* 空态 */
.sc-empty { display: flex; align-items: center; justify-content: center; width: 100%;
            color: var(--muted); font-size: 12.5px; }
/* 叠在图上的小胶囊（地图没数据时用） */
.sc-ovl { position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%);
          padding: 4px 12px; border-radius: var(--r-sm, 8px); background: var(--surface-solid);
          border: 1px solid var(--border-strong); color: var(--muted); font-size: 12.5px;
          pointer-events: none; }

/* tooltip：position:fixed 的单例 div */
.sc-tip { position: fixed; left: 0; top: 0; z-index: 99999; display: none;
          padding: 5px 9px; border-radius: var(--r-sm, 8px); background: var(--surface-solid);
          border: 1px solid var(--border-strong); color: var(--text); font-size: 12px;
          line-height: 1.55; white-space: nowrap; box-shadow: var(--sh);
          pointer-events: none; }
.sc-tip .sc-tip-h { font-weight: 600; }
.sc-tip .sc-tip-r { display: flex; align-items: center; gap: 6px; }
.sc-tip .sc-tip-r i { width: 8px; height: 8px; border-radius: 2px; flex: none; }
.sc-tip .sc-tip-r b { font-weight: 600; margin-left: auto; padding-left: 12px; }

/* 折线 / 柱状 / 堆叠：网格线、坐标轴、悬浮热区
   网格线是「几乎看不见的实线」（不要虚线，虚线在深色主题下会抢视线）；
   0.35 的透明度够定位刻度又不会把图切成几块。折线图不画最底下那根 0 线
   （面积渐变正好淡出到那里，压一根线显脏），基线只留给柱状 / 堆叠。 */
.sc-svg .sc-gl { stroke: var(--border-strong); stroke-width: 1; stroke-opacity: .35;
                 pointer-events: none; }
.sc-svg .sc-axis { stroke: var(--border-strong); stroke-width: 1; pointer-events: none; }
.sc-svg .sc-hit { fill: transparent; }
.sc-svg .sc-bar { transition: fill-opacity .12s ease; }
.sc-svg .sc-bar:hover { fill-opacity: .78; }
.sc-svg .sc-dot { position: absolute; width: 7px; height: 7px; border-radius: 50%;
                  transform: translate(-50%, 50%); }

/* 饼图：左边圆环，右边竖向图例 */
.sc-pie { display: flex; align-items: center; gap: 18px; flex-wrap: wrap; }
.sc-pie-svg { flex: none; }
.sc-pie .sc-legend { flex: 1 1 180px; margin: 0; }

/* 月历（会话页）：7 列格子，格子里写日期，可点 */
.sc-mcal { width: 100%; border-collapse: separate; border-spacing: 3px; table-layout: fixed; }
.sc-mcal th { font-size: 11px; font-weight: 500; color: var(--sc-text2);
              padding: 2px 0 5px; text-align: center; }
.sc-mcal th.sc-mcal-sun { color: var(--ok); }
.sc-mcal td { padding: 0; vertical-align: top; }
.sc-mcal-cell { display: flex; align-items: center; justify-content: center;
                min-height: 38px; border-radius: 6px; cursor: pointer;
                font-size: 11.5px; color: var(--text);
                border: 1px solid var(--border-strong); background: transparent;
                transition: border-color .12s ease, background .12s ease; }
.sc-mcal-cell:hover { border-color: var(--primary); }
.sc-mcal-cell.is-out { color: var(--muted); opacity: .45; }
.sc-mcal-cell.is-today { border-color: var(--primary); border-width: 1.5px; }
.sc-mcal-cell.is-on { border-color: var(--primary); border-width: 2px;
                      box-shadow: 0 0 0 2px var(--primary) inset; }

/* 日历 / 打卡网格 */
.sc-grid-svg { display: block; width: 100%; }
.sc-cell { stroke: var(--border-strong); stroke-width: .5; }
.sc-cell:hover { stroke: var(--primary); stroke-width: 1; }
.sc-grid-text { font-size: 9px; fill: var(--sc-text2); }
.sc-legend-cells { display: flex; align-items: center; gap: 4px; margin-top: 6px;
                   font-size: 11px; color: var(--sc-text2); }
.sc-legend-cells i { width: 11px; height: 11px; border-radius: 2px; display: inline-block;
                     border: 1px solid var(--border-strong); }
"""


# --------------------------------------------------------------------------
# JS
# --------------------------------------------------------------------------

_STATS_JS_TMPL = r"""
/* ==================== SC：「服务器数据」共享图表库 ====================
   纯 SVG、零依赖。七种图 + 地图 + 分档配色。
   所有绘制函数都会先清空 box 再画，可以反复调用（切服务器 / 切区间）。 */
var SC = (function () {
  'use strict';

  var NS = 'http://www.w3.org/2000/svg';
  /* 折线 / 柱状 / 堆叠的边距：左边留给 y 轴刻度，下边留给 x 轴刻度 */
  var PAD = { l: 46, r: 12, t: 10, b: 20 };

  var SC = {};

  /* ---------------- 0. 常量 ---------------- */

  /* 地图里「没有数据」的国家底色。全文件唯一写死的颜色：必须和 world.svg
     里 <g fill="#D4E6F8"> 对上，不然没数据的国家和有数据但最浅的一档会分不清。 */
  SC.BASE = '#D4E6F8';

  /* 多序列回退色（全是面板 style.css 里已定义的变量，顺序即优先级） */
  SC.COLORS = ['var(--primary)', 'var(--ok)', 'var(--warn)', 'var(--danger)',
               'var(--chart-net)', 'var(--chart-cpu)', 'var(--chart-mem)', 'var(--muted)'];

  /* 5 档色阶的透明度（给日历 / 打卡 / 不支持 color-mix 的地图用） */
  SC.LEVEL_ALPHA = [0, 0.18, 0.4, 0.62, 0.82, 1];

  /* 地图深浅：能 color-mix 就直接混出渐变色，否则退回「单色 + fill-opacity」 */
  var MIX = (function () {
    try {
      return !!(window.CSS && CSS.supports &&
                CSS.supports('color', 'color-mix(in srgb, red 50%, blue)'));
    } catch (e) { return false; }
  })();
  var MIX_PCT = [0, 16, 36, 58, 80, 100];

  /* ---------------- 1. 小工具 ---------------- */

  /* box 既可以是 DOM 元素，也可以是元素 id */
  SC.pick = function (box) {
    if (!box) return null;
    if (typeof box === 'string') return document.getElementById(box);
    return box.nodeType === 1 ? box : null;
  };
  SC.el = function (tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  };
  SC.svgEl = function (tag) { return document.createElementNS(NS, tag); };
  SC.attr = function (el, map) {
    for (var k in map) { if (map[k] != null) el.setAttribute(k, String(map[k])); }
    return el;
  };
  SC.clear = function (box) { if (box) box.innerHTML = ''; };

  /* 数值显示：整数不给小数点，小数最多两位 */
  SC.num = function (v) {
    var n = Number(v);
    if (!isFinite(n)) return '\u2013';
    var a = Math.abs(n);
    if (a >= 1000) return String(Math.round(n));
    if (a >= 10) return String(Math.round(n * 10) / 10);
    return String(Math.round(n * 100) / 100);
  };
  /* 带单位：拉丁单位前面加空格，「人 / 次」这类中文单位直接接 */
  SC.fmt = function (v, unit) {
    var s = SC.num(v);
    if (!unit) return s;
    return s + (/^[A-Za-z(%]/.test(unit) ? ' ' : '') + unit;
  };

  SC.maxOf = function (arr) {
    var m = -Infinity;
    for (var i = 0; i < arr.length; i++) { if (arr[i] > m) m = arr[i]; }
    return m === -Infinity ? 0 : m;
  };
  SC.sum = function (arr) {
    var s = 0;
    for (var i = 0; i < arr.length; i++) { s += Number(arr[i]) || 0; }
    return s;
  };

  /* 只许整数的 y 轴（人数、次数这类量）：步长从 1/2/5/10… 里挑，
     不会出现「0.5 人」这种刻度。整数轴的最小段数是 3 段，值太小时抬上界。 */
  var INT_STEPS = [1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500,
                   1000, 2000, 2500, 5000, 10000, 20000, 50000, 100000];
  SC.intAxis = function (maxValue) {
    var v = Number(maxValue);
    if (!(v > 0)) v = 1;
    var step = INT_STEPS[INT_STEPS.length - 1], top = 0, i, k;
    for (i = 0; i < INT_STEPS.length; i++) {
      if (v / INT_STEPS[i] <= 6) { step = INT_STEPS[i]; break; }
    }
    top = Math.ceil(v / step - 1e-9) * step;
    if (top / step < 3) top = step * 3;
    var ticks = [];
    for (k = 0; k * step <= top + step * 1e-6; k++) ticks.push(k * step);
    return { top: top, ticks: ticks };
  };

  /* y 轴上界取整：1 / 2 / 2.5 / 5 / 10 × 10^n（照 dashboard.html 的 niceMax） */
  SC.niceMax = function (v) {
    if (!(v > 0)) return 1;
    var exp = Math.pow(10, Math.floor(Math.log10(v)));
    var n = v / exp;
    return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * exp;
  };

  /* 坐标轴：最大值 → { top, ticks }。刻度取整（步长 1/2/2.5/5/10 × 10^n），
     避免出现 6.67 / 13.3 / 33.3 这种读不出来的刻度。target 是想要的档数，
     实际落在 3~7 档之间。 */
  SC.axis = function (maxValue, target) {
    var v = Number(maxValue);
    if (!(v > 0)) v = 1;
    target = Math.max(4, Math.min(7, Number(target) || 5));
    var raw = v / (target - 1);
    var exp = Math.pow(10, Math.floor(Math.log10(raw)));
    var n = raw / exp;
    var step = (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * exp;
    var top = Math.ceil(v / step - 1e-9) * step;
    if (top / step < 3) { step /= 2; top = Math.ceil(v / step - 1e-9) * step; }
    if (top / step > 7) { step *= 2; top = Math.ceil(v / step - 1e-9) * step; }
    var ticks = [];
    for (var i = 0; i * step <= top + step * 1e-6; i++) ticks.push(i * step);
    return { top: top, ticks: ticks };
  };

  /* x 值显示：unix 秒 → 跨度小给 HH:mm，跨度大给 M-D；其它原样 */
  SC.xText = function (v, span) {
    if (typeof v === 'number' && v > 1e9) {
      var d = new Date(v * 1000);
      var p = function (n) { return (n < 10 ? '0' : '') + n; };
      if (span != null && span <= 172800) return p(d.getHours()) + ':' + p(d.getMinutes());
      return (d.getMonth() + 1) + '-' + p(d.getDate());
    }
    return v == null ? '' : String(v);
  };

  /* 稀疏取样：最多 max 个下标，首尾一定在内（避免刻度挤成一团） */
  SC.pickIdx = function (n, max) {
    var out = [], i;
    if (n <= max) { for (i = 0; i < n; i++) out.push(i); return out; }
    for (i = 0; i < max; i++) out.push(Math.round(i * (n - 1) / (max - 1)));
    return out.filter(function (v, k, a) { return k === 0 || v !== a[k - 1]; });
  };

  /* x 轴标签最多画几个：按容器宽度算，每个标签至少留 ~62px。
     窄屏（两列变一列 / 弹窗里）不再把 8 个日期叠在一起。 */
  SC.labelCount = function (plot, cap) {
    var w = plot && plot.clientWidth ? plot.clientWidth : 0;
    if (!w) return cap || 8;                       /* 还没布局（隐藏 tab）就别乱猜 */
    var n = Math.floor(w / 62);
    return Math.max(2, Math.min(cap || 8, n));
  };

  /* 分档：0 = 无数据 / 无效值，1..5 由小到大 */
  SC.level = function (v, max) {
    var n = Number(v) || 0;
    if (!(n > 0)) return 0;
    var r = Number(max) > 0 ? n / max : 1;
    if (r > 0.8) return 5;
    if (r > 0.6) return 4;
    if (r > 0.4) return 3;
    if (r > 0.2) return 2;
    return 1;
  };
  /* 地图着色：0 返回 null（调用方保留底色 SC.BASE），其余按档给色 */
  SC.color = function (v, max) {
    var lv = SC.level(v, max);
    if (!lv) return null;
    return MIX
      ? ('color-mix(in srgb, var(--primary) ' + MIX_PCT[lv] + '%, ' + SC.BASE + ')')
      : 'var(--primary)';
  };
  /* 与 SC.color 配套的 fill-opacity：color-mix 可用时恒为 1（颜色已经够浅了） */
  SC.alpha = function (v, max) {
    return MIX ? 1 : SC.LEVEL_ALPHA[SC.level(v, max)];
  };
  /* 网格类（日历 / 打卡）取色：档位 → { fill, alpha } */
  SC.gridColor = function (v, max, color) {
    var lv = SC.level(v, max);
    if (!lv) return { fill: 'var(--surface-2)', alpha: 1, level: 0 };
    return { fill: color || 'var(--ok)', alpha: SC.LEVEL_ALPHA[lv], level: lv };
  };

  SC.colorOf = function (s, i) {
    return (s && s.color) || SC.COLORS[i % SC.COLORS.length];
  };

  /* ---------------- 2. 骨架：容器 / 图例 / 空态 / 文字层 ---------------- */

  SC.emptyInto = function (el, height, text) {
    SC.clear(el);
    var d = SC.el('div', 'sc-empty', text || '暂无数据');
    d.style.height = (height || 240) + 'px';
    el.appendChild(d);
  };
  /* 叠在已画内容上的空态小胶囊（地图用） */
  SC.overlay = function (host, text) {
    host.appendChild(SC.el('div', 'sc-ovl', text || '暂无数据'));
  };

  SC.frame = function (el, height) {
    var wrap = SC.el('div', 'sc-wrap');
    var plot = SC.el('div', 'sc-plot');
    plot.style.height = (height || 240) + 'px';
    wrap.appendChild(plot);
    el.appendChild(wrap);
    return { wrap: wrap, plot: plot };
  };

  /* 图例：items = [{name, color, value}] */
  SC.legend = function (wrap, items, column) {
    if (!items || !items.length) return null;
    var box = SC.el('div', column ? 'sc-legend sc-legend--col' : 'sc-legend');
    items.forEach(function (it) {
      var s = SC.el('span');
      if (it.color) {
        var i = SC.el('i');
        i.style.background = it.color;
        s.appendChild(i);
      }
      s.appendChild(document.createTextNode(it.name == null ? '' : String(it.name)));
      if (it.value != null) {
        s.appendChild(SC.el('b', 'sc-legend-val', SC.num(it.value)));
      }
      box.appendChild(s);
    });
    wrap.insertBefore(box, wrap.firstChild);
    return box;
  };

  /* 坐标轴图的 SVG：填满 plot 区（preserveAspectRatio=none），文字另铺 HTML 层

     宽高必须显式给。SVG 带 viewBox 就有固有宽高比，绝对定位 + height:auto 时
     CSS 会把高度解析成固有高度（viewBox 是 1:1 → 高=宽），结果比绘图区高一大截，
     折线和面积填充直接溢出到下面的卡片上。所以这里用 calc 写死宽高。 */
  SC.plotArea = function (plot) {
    var svg = SC.svgEl('svg');
    SC.attr(svg, {
      'class': 'sc-svg',
      'viewBox': '0 0 1000 1000',
      'preserveAspectRatio': 'none',
      'style': 'position:absolute;left:' + PAD.l + 'px;top:' + PAD.t + 'px;' +
               'width:calc(100% - ' + (PAD.l + PAD.r) + 'px);' +
               'height:calc(100% - ' + (PAD.t + PAD.b) + 'px);overflow:visible',
      'aria-hidden': 'true'
    });
    var layer = SC.el('div', 'sc-layer');
    plot.appendChild(svg);
    plot.appendChild(layer);
    return { svg: svg, layer: layer };
  };

  /* y 轴刻度文字：bottom 直接按 px 算（容器高度是定值），加 translateY(50%) 居中 */
  SC.yLabel = function (layer, height, frac, text) {
    var d = SC.el('div', 'sc-ylab', text);
    d.style.left = '0px';
    d.style.width = (PAD.l - 6) + 'px';
    d.style.bottom = (PAD.b + frac * (height - PAD.t - PAD.b)).toFixed(2) + 'px';
    layer.appendChild(d);
    return d;
  };
  /* x 轴刻度文字：宽度是流式的，所以 left 用「px + %」拼出来，随容器缩放 */
  SC.xLabel = function (layer, frac, text) {
    var d = SC.el('div', 'sc-xlab', text);
    d.style.left = 'calc(' + (PAD.l - frac * (PAD.l + PAD.r)).toFixed(2) + 'px + ' +
                   (frac * 100).toFixed(4) + '%)';
    if (frac <= 0.0001) d.style.transform = 'translateX(0)';
    else if (frac >= 0.9999) d.style.transform = 'translateX(-100%)';
    d.style.top = 'calc(100% - ' + (PAD.b - 5) + 'px)';
    layer.appendChild(d);
    return d;
  };

  /* ---------------- 3. tooltip（单例，position:fixed） ---------------- */

  SC.tipEl = function () {
    if (!SC._tip) {
      SC._tip = SC.el('div', 'sc-tip');
      document.body.appendChild(SC._tip);
    }
    return SC._tip;
  };
  SC.tipShow = function (html, ev) {
    var d = SC.tipEl();
    d.innerHTML = html;
    d.style.display = 'block';
    SC.tipMove(ev);
  };
  SC.tipMove = function (ev) {
    var d = SC._tip;
    if (!d || d.style.display === 'none' || !ev) return;
    var w = d.offsetWidth, h = d.offsetHeight;
    var x = ev.clientX + 14, y = ev.clientY - h - 12;
    if (x + w > window.innerWidth - 6) x = ev.clientX - w - 14;
    if (x < 4) x = 4;
    if (y < 4) y = ev.clientY + 18;
    d.style.left = x + 'px';
    d.style.top = y + 'px';
  };
  SC.tipHide = function () { if (SC._tip) SC._tip.style.display = 'none'; };

  /* 把一块热区绑上 tooltip；make() 返回 HTML 字符串，每次移入时现算 */
  SC.tipBind = function (el, make) {
    el.addEventListener('mouseenter', function (ev) {
      var html;
      try { html = make(); } catch (e) { html = ''; }
      if (html) SC.tipShow(html, ev);
    });
    el.addEventListener('mousemove', SC.tipMove);
    el.addEventListener('mouseleave', SC.tipHide);
  };
  /* tooltip 内容拼装：标题 + 每行「色块 名字 值」 */
  SC.tipHtml = function (head, rows) {
    var out = head ? '<div class="sc-tip-h">' + head + '</div>' : '';
    out += (rows || []).map(function (r) {
      return '<div class="sc-tip-r">' +
             (r.color ? '<i style="background:' + r.color + '"></i>' : '') +
             (r.name ? '<span>' + r.name + '</span>' : '') +
             '<b>' + (r.text == null ? SC.num(r.value) : r.text) + '</b></div>';
    }).join('');
    return out;
  };

  /* ---------------- 4. 折线图 ---------------- */

  /* 渐变 id 自增：同一页可能同时有好几张折线图，id 撞了就会串色 */
  var GRAD_SEQ = 0;
  function gradId() { return 'scg' + (++GRAD_SEQ); }

  /* 控制点的 y 夹在 0..1000：smooth 时别让曲线冲出绘图区（overflow 是 visible） */
  function clampY(v) {
    return (v < 0 ? 0 : v > 1000 ? 1000 : v).toFixed(2);
  }

  /* 折线 / 面积的 d。pts 已经是 0..1000 的 viewBox 坐标。
     smooth 时按 Catmull-Rom 转三次贝塞尔，系数 0.2（标准值是 1/6≈0.167，
     再往上加就会在拐点处过冲，把线甩出刻度外）。 */
  function linePath(pts, smooth) {
    var n = pts.length, i, d, a, b, c, e;
    if (!n) return '';
    d = 'M ' + pts[0].x.toFixed(2) + ' ' + pts[0].y.toFixed(2);
    if (!smooth || n < 3) {
      for (i = 1; i < n; i++) d += ' L ' + pts[i].x.toFixed(2) + ' ' + pts[i].y.toFixed(2);
      return d;
    }
    for (i = 0; i < n - 1; i++) {
      a = pts[i > 0 ? i - 1 : 0];
      b = pts[i];
      c = pts[i + 1];
      e = pts[i + 2 < n ? i + 2 : n - 1];
      d += ' C ' + (b.x + (c.x - a.x) * 0.2).toFixed(2) + ' ' + clampY(b.y + (c.y - a.y) * 0.2) +
           ' ' + (c.x - (e.x - b.x) * 0.2).toFixed(2) + ' ' + clampY(c.y - (e.y - b.y) * 0.2) +
           ' ' + c.x.toFixed(2) + ' ' + c.y.toFixed(2);
    }
    return d;
  }

  /* opt: {series:[{name, points:[{x,y}], color}], yMax, yTicks, xLabels, unit,
           height, area, smooth}
     area   默认 true：画「线色 28% → 全透明」的垂直渐变面积
     smooth 默认 false：折线变平滑曲线 */
  SC.line = function (box, opt) {
    var el = SC.pick(box);
    if (!el) return;
    opt = opt || {};
    var height = opt.height || 240;

    var series = (opt.series || []).filter(function (s) {
      return s && s.points && s.points.length;
    });
    var all = [];
    series.forEach(function (s) {
      s.points.forEach(function (p) { all.push(Number(p.y) || 0); });
    });
    /* 没点 / 全 0 → 空态；有负数或全是 0 也算没数据 */
    if (!series.length || !all.length || SC.maxOf(all) <= 0) {
      SC.emptyInto(el, height, opt.emptyText);
      return;
    }

    SC.clear(el);
    var f = SC.frame(el, height);
    if (series.length > 1) {
      SC.legend(f.wrap, series.map(function (s, i) {
        return { name: s.name || ('系列' + (i + 1)), color: SC.colorOf(s, i) };
      }));
    }
    var A = SC.plotArea(f.plot);
    var want = Number(opt.yMax) > 0 ? Number(opt.yMax) : SC.maxOf(all);
    var axis = (opt.yInt && !(Number(opt.yMax) > 0))
      ? SC.intAxis(want) : SC.axis(want, opt.yTicks);
    var max = axis.top;
    var n = series[0].points.length;
    var span = null;
    if (typeof series[0].points[0].x === 'number' && typeof series[0].points[n - 1].x === 'number') {
      span = Math.abs(series[0].points[n - 1].x - series[0].points[0].x);
    }

    /* x 轴：有数值 x 就按真实值铺（留存曲线这种各系列长度不同的图，
       短的系列必须在自己的周数处收住，不能拉满整宽；时间序列的缺口也能如实反映）。
       没有数值 x 才退回按序号均分。 */
    var xMin = Infinity, xMax = -Infinity, xNumeric = true;
    series.forEach(function (s) {
      s.points.forEach(function (p) {
        var x = Number(p.x);
        if (!isFinite(x)) { xNumeric = false; return; }
        if (x < xMin) xMin = x;
        if (x > xMax) xMax = x;
      });
    });
    if (isFinite(Number(opt.xMin))) xMin = Number(opt.xMin);
    if (isFinite(Number(opt.xMax))) xMax = Number(opt.xMax);
    if (!xNumeric || !(xMax > xMin)) xNumeric = false;
    var xs = function (x, i, len) {
      if (xNumeric) return (Number(x) - xMin) / (xMax - xMin) * 1000;
      return len === 1 ? 500 : i * 1000 / (len - 1);
    };
    var yv = function (v) { return 1000 - Math.min(1, Math.max(0, (Number(v) || 0) / max)) * 1000; };

    /* y 轴：整齐的刻度线 + 左侧刻度值。
       最底下那根（0 线）跳过：面积渐变正好淡到那里，再压一根线会把
       「无边框」的观感破坏掉。柱状 / 堆叠才需要基线。 */
    for (var t = 0; t < axis.ticks.length; t++) {
      var frac = axis.ticks[t] / max;
      SC.yLabel(A.layer, height, frac, SC.fmt(axis.ticks[t], opt.unit));
      if (frac <= 0) continue;
      A.svg.appendChild(SC.attr(SC.svgEl('line'), {
        'class': 'sc-gl', x1: 0, x2: 1000, y1: 1000 - frac * 1000, y2: 1000 - frac * 1000,
        'vector-effect': 'non-scaling-stroke'
      }));
    }

    /* 每条线：渐变面积 + 折线；单点系列画一个 HTML 圆点（SVG 里会被拉成椭圆） */
    var useArea = opt.area !== false;
    var smooth = !!opt.smooth;
    series.forEach(function (s, si) {
      var color = SC.colorOf(s, si);
      var pts = [], i, len = s.points.length;
      for (i = 0; i < len; i++) {
        pts.push({ x: xs(s.points[i].x, i, len), y: yv(s.points[i].y) });
      }
      if (len > 1) {
        var d = linePath(pts, smooth);
        var base = ' L ' + pts[len - 1].x.toFixed(2) + ' 1000 L ' + pts[0].x.toFixed(2) + ' 1000 Z';
        if (useArea) {
          /* 每个系列一个独立 <defs><linearGradient>：不同颜色共用 def 会串色。
             x1/y1 → x2/y2 = 上 → 下，objectBoundingBox 下正好铺满这条线的
             包围盒，所以面积自然收在自己的 x 范围里（留存曲线各系列长短不一，
             短的不会拉满整宽）。 */
          var gid = gradId();
          var defs = SC.svgEl('defs');
          var grad = SC.attr(SC.svgEl('linearGradient'), {
            id: gid, x1: 0, y1: 0, x2: 0, y2: 1
          });
          grad.appendChild(SC.attr(SC.svgEl('stop'), {
            offset: '0%', 'stop-color': color, 'stop-opacity': 0.28
          }));
          grad.appendChild(SC.attr(SC.svgEl('stop'), {
            offset: '100%', 'stop-color': color, 'stop-opacity': 0
          }));
          defs.appendChild(grad);
          A.svg.appendChild(defs);
          A.svg.appendChild(SC.attr(SC.svgEl('path'), {
            d: d + base, fill: 'url(#' + gid + ')', stroke: 'none', 'pointer-events': 'none'
          }));
        }
        A.svg.appendChild(SC.attr(SC.svgEl('path'), {
          d: d, fill: 'none', stroke: color, 'stroke-width': 2,
          'stroke-linejoin': 'round', 'stroke-linecap': 'round',
          'vector-effect': 'non-scaling-stroke', 'pointer-events': 'none'
        }));
      } else {
        var dot = SC.el('i', 'sc-dot');
        dot.style.background = color;
        var fracX = xs(s.points[0].x, 0, 1) / 1000;
        dot.style.left = 'calc(' + (PAD.l - fracX * (PAD.l + PAD.r)).toFixed(2) + 'px + ' +
                         (fracX * 100).toFixed(4) + '%)';
        dot.style.bottom = (PAD.b + (height - PAD.t - PAD.b) * (1 - yv(s.points[0].y) / 1000)).toFixed(2) + 'px';
        A.layer.appendChild(dot);
      }
    });

    /* x 轴刻度：个数跟着图宽走，避免挤成一团。按首条线每个点的真实 x 定位。 */
    var labels = opt.xLabels || [];
    SC.pickIdx(n, SC.labelCount(f.plot)).forEach(function (i) {
      var frac = n === 1 ? 0.5 : xs(series[0].points[i].x, i, n) / 1000;
      var text = labels[i] != null ? labels[i] : SC.xText(series[0].points[i].x, xNumeric ? (xMax - xMin) : span);
      if (text !== '') SC.xLabel(A.layer, frac, text);
    });

    /* 悬浮热区：每个 x 一条通高透明矩形，边界取相邻两点的中点 */
    var centers = [];
    for (var c = 0; c < n; c++) centers.push(xs(series[0].points[c].x, c, n));
    for (var k = 0; k < n; k++) {
      var x0 = k === 0 ? 0 : (centers[k - 1] + centers[k]) / 2;
      var x1 = k === n - 1 ? 1000 : (centers[k] + centers[k + 1]) / 2;
      var hot = SC.attr(SC.svgEl('rect'), {
        'class': 'sc-hit', x: Math.max(0, x0), y: 0,
        width: Math.max(1, Math.min(1000, x1) - Math.max(0, x0)), height: 1000,
        'pointer-events': 'all'
      });
      A.svg.appendChild(hot);
      SC.tipBind(hot, (function (idx) {
        return function () {
          var rows = [];
          series.forEach(function (s, si2) {
            var p = s.points[idx];
            if (!p) return;
            rows.push({
              color: SC.colorOf(s, si2),
              name: series.length > 1 ? (s.name || ('系列' + (si2 + 1))) : '',
              text: SC.fmt(p.y, opt.unit)
            });
          });
          return SC.tipHtml(SC.xText(series[0].points[idx].x, xNumeric ? (xMax - xMin) : span), rows);
        };
      })(k));
    }
  };

  /* ---------------- 5. 柱状图 ---------------- */

  /* opt: {labels, values, color, unit, height} */
  SC.bars = function (box, opt) {
    var el = SC.pick(box);
    if (!el) return;
    opt = opt || {};
    var height = opt.height || 240;
    var labels = opt.labels || [];
    var vals = (opt.values || []).map(function (v) { return Number(v) || 0; });
    if (!vals.length || SC.maxOf(vals) <= 0) {
      SC.emptyInto(el, height, opt.emptyText);
      return;
    }

    SC.clear(el);
    var f = SC.frame(el, height);
    var A = SC.plotArea(f.plot);
    var want = Number(opt.yMax) > 0 ? Number(opt.yMax) : SC.maxOf(vals);
    var axis = (opt.yInt && !(Number(opt.yMax) > 0))
      ? SC.intAxis(want) : SC.axis(want, opt.yTicks);
    var max = axis.top;
    var n = vals.length;
    var bw = 1000 / n;
    /* 单根 / 两根柱子时按比例算会宽得离谱，固定上限避免变成一大块色块 */
    var barW = Math.min(bw * 0.62, 90);
    var color = opt.color || 'var(--primary)';
    /* 可选：opt.colors[i] 逐柱指定颜色（分组配色那种「一柱一色」用） */
    var colorOf = function (i) {
      var c = opt.colors;
      return (c && c[i]) || color;
    };

    for (var t = 0; t < axis.ticks.length; t++) {
      var frac = axis.ticks[t] / max;
      A.svg.appendChild(SC.attr(SC.svgEl('line'), {
        'class': 'sc-gl', x1: 0, x2: 1000, y1: 1000 - frac * 1000, y2: 1000 - frac * 1000,
        'vector-effect': 'non-scaling-stroke'
      }));
      SC.yLabel(A.layer, height, frac, SC.fmt(axis.ticks[t], opt.unit));
    }
    /* 基线 */
    A.svg.appendChild(SC.attr(SC.svgEl('line'), {
      'class': 'sc-axis', x1: 0, x2: 1000, y1: 1000, y2: 1000, 'vector-effect': 'non-scaling-stroke'
    }));

    for (var i = 0; i < n; i++) {
      var h = Math.min(1, vals[i] / max) * 1000;
      var rect = SC.attr(SC.svgEl('rect'), {
        'class': 'sc-bar', x: (i * bw + (bw - barW) / 2).toFixed(2), y: (1000 - h).toFixed(2),
        width: barW.toFixed(2), height: Math.max(0.6, h).toFixed(2),
        fill: colorOf(i), rx: 1.5, 'pointer-events': 'all'
      });
      A.svg.appendChild(rect);
      SC.tipBind(rect, (function (idx) {
        return function () {
          return SC.tipHtml(labels[idx] != null ? String(labels[idx]) : '',
            [{ color: colorOf(idx), name: '', text: SC.fmt(vals[idx], opt.unit) }]);
        };
      })(i));
    }

    SC.pickIdx(n, SC.labelCount(f.plot)).forEach(function (i) {
      var text = labels[i] != null ? String(labels[i]) : '';
      if (text !== '') SC.xLabel(A.layer, (i + 0.5) / n, text);
    });
  };

  /* ---------------- 6. 堆叠柱状图 ---------------- */

  /* opt: {labels, series:[{name, values, color}], unit, height} */
  SC.stacked = function (box, opt) {
    var el = SC.pick(box);
    if (!el) return;
    opt = opt || {};
    var height = opt.height || 240;
    var labels = opt.labels || [];
    var series = (opt.series || []).filter(function (s) { return s && s.values; });
    var n = 0;
    series.forEach(function (s) { n = Math.max(n, s.values.length); });
    var totals = [], any = 0, i, t;
    for (i = 0; i < n; i++) {
      t = 0;
      series.forEach(function (s) { t += Number(s.values[i]) || 0; });
      totals.push(t);
      any += t;
    }
    if (!series.length || !n || any <= 0) {
      SC.emptyInto(el, height, opt.emptyText);
      return;
    }

    SC.clear(el);
    var f = SC.frame(el, height);
    SC.legend(f.wrap, series.map(function (s, si) {
      return { name: s.name || ('系列' + (si + 1)), color: SC.colorOf(s, si) };
    }));
    var A = SC.plotArea(f.plot);
    var want = Number(opt.yMax) > 0 ? Number(opt.yMax) : SC.maxOf(totals);
    var axis = (opt.yInt && !(Number(opt.yMax) > 0))
      ? SC.intAxis(want) : SC.axis(want, opt.yTicks);
    var max = axis.top;
    var bw = 1000 / n;
    /* 同上：柱子再少也不让它撑成一块大色块 */
    var barW = Math.min(bw * 0.62, 90);

    for (t = 0; t < axis.ticks.length; t++) {
      var frac = axis.ticks[t] / max;
      A.svg.appendChild(SC.attr(SC.svgEl('line'), {
        'class': 'sc-gl', x1: 0, x2: 1000, y1: 1000 - frac * 1000, y2: 1000 - frac * 1000,
        'vector-effect': 'non-scaling-stroke'
      }));
      SC.yLabel(A.layer, height, frac, SC.fmt(axis.ticks[t], opt.unit));
    }

    for (i = 0; i < n; i++) {
      var base = 0;
      series.forEach(function (s, si) {
        var v = Number(s.values[i]) || 0;
        if (v <= 0) return;
        var color = SC.colorOf(s, si);
        var h = Math.min(1, v / max) * 1000;
        var y = 1000 - Math.min(1000, base + h);
        var rect = SC.attr(SC.svgEl('rect'), {
          'class': 'sc-bar', x: (i * bw + (bw - barW) / 2).toFixed(2), y: y.toFixed(2),
          width: barW.toFixed(2), height: h.toFixed(2), fill: color, 'pointer-events': 'all'
        });
        A.svg.appendChild(rect);
        base += h;
        SC.tipBind(rect, (function (col, name, idx, val, total) {
          return function () {
            return SC.tipHtml(labels[idx] != null ? String(labels[idx]) : '', [
              { color: col, name: name, text: SC.fmt(val, opt.unit) },
              { name: '合计', text: SC.fmt(total, opt.unit) }
            ]);
          };
        })(color, s.name || ('系列' + (si + 1)), i, v, totals[i]));
      });
    }

    SC.pickIdx(n, SC.labelCount(f.plot)).forEach(function (idx) {
      var text = labels[idx] != null ? String(labels[idx]) : '';
      if (text !== '') SC.xLabel(A.layer, (idx + 0.5) / n, text);
    });
  };

  /* ---------------- 7. 饼图（圆环） ---------------- */

  /* opt: {items:[{label, value, color}], height} */
  SC.pie = function (box, opt) {
    var el = SC.pick(box);
    if (!el) return;
    opt = opt || {};
    var height = opt.height || 240;
    var items = (opt.items || []).filter(function (it) {
      return it && Number(it.value) > 0;
    });
    if (!items.length) {
      SC.emptyInto(el, height, opt.emptyText);
      return;
    }

    SC.clear(el);
    var wrap = SC.el('div', 'sc-wrap');
    var row = SC.el('div', 'sc-pie');
    row.style.minHeight = height + 'px';
    wrap.appendChild(row);
    el.appendChild(wrap);

    var total = SC.sum(items.map(function (it) { return it.value; }));
    var size = Math.max(120, Math.min(height, 260));
    var R = 100, r = 58, cx = 100, cy = 100;
    var svg = SC.svgEl('svg');
    SC.attr(svg, {
      'class': 'sc-svg sc-pie-svg',
      viewBox: '0 0 200 200',
      preserveAspectRatio: 'xMidYMid meet',
      style: 'height:' + size + 'px;width:' + size + 'px;max-width:100%',
      'aria-hidden': 'true'
    });
    row.appendChild(svg);

    var pt = function (rad, a) {
      return [(cx + rad * Math.cos(a)).toFixed(3), (cy + rad * Math.sin(a)).toFixed(3)];
    };
    var a0 = -Math.PI / 2;
    items.forEach(function (it, i) {
      var color = it.color || SC.COLORS[i % SC.COLORS.length];
      var value = Number(it.value) || 0;
      var a1 = a0 + value / total * Math.PI * 2;
      var elSlice;
      if (items.length === 1) {
        /* 只有一个分类：整圆环。用「粗描边圆」而不是两个圆弧拼的 path ——
           圆弧起点和终点只差 0.01 时浏览器会画出一条缺口（顶部像被咬掉一块）。 */
        elSlice = SC.attr(SC.svgEl('circle'), {
          cx: cx, cy: cy, r: (R + r) / 2,
          fill: 'none', stroke: color, 'stroke-width': R - r
        });
      } else {
        var big = (a1 - a0) > Math.PI ? 1 : 0;
        var p1 = pt(R, a0), p2 = pt(R, a1), p3 = pt(r, a1), p4 = pt(r, a0);
        elSlice = SC.attr(SC.svgEl('path'), {
          d: 'M ' + p1[0] + ' ' + p1[1] + ' A ' + R + ' ' + R + ' 0 ' + big + ' 1 ' + p2[0] + ' ' +
             p2[1] + ' L ' + p3[0] + ' ' + p3[1] + ' A ' + r + ' ' + r + ' 0 ' + big + ' 0 ' +
             p4[0] + ' ' + p4[1] + ' Z',
          fill: color
        });
      }
      elSlice.setAttribute('class', 'sc-slice');
      elSlice.style.cursor = 'default';
      svg.appendChild(elSlice);
      SC.tipBind(elSlice, function () {
        return SC.tipHtml(it.label, [
          { color: color, name: '', text: SC.num(value) + '（' + (value / total * 100).toFixed(1) + '%）' }
        ]);
      });
      a0 = a1;
    });

    /* 右侧竖向图例：色块 + 名称 + 值 + 占比 */
    SC.legend(wrap, items.map(function (it, i) {
      return {
        name: (it.label == null ? '' : String(it.label)) + '  ' +
              (Number(it.value) / total * 100).toFixed(1) + '%',
        color: it.color || SC.COLORS[i % SC.COLORS.length],
        value: it.value
      };
    }), true);
  };

  /* ---------------- 8. 日历贡献图 ---------------- */

  var CAL_CELL = 11, CAL_GAP = 2, CAL_LBL_L = 26, CAL_LBL_T = 15;
  var WEEK_CN = ['一', '二', '三', '四', '五', '六', '日'];
  var DAY_MS = 86400000;

  function dayStart(ts) {
    var d = new Date(ts * 1000);
    d.setHours(0, 0, 0, 0);
    return d;
  }
  function dayKey(d) { return d.getFullYear() * 10000 + (d.getMonth() + 1) * 100 + d.getDate(); }

  /* opt: {days:[{ts, value}], weeks, height} */
  SC.calendar = function (box, opt) {
    var el = SC.pick(box);
    if (!el) return;
    opt = opt || {};
    var height = opt.height || 150;
    var days = (opt.days || []).filter(function (d) { return d && d.ts; });
    if (!days.length) {
      SC.emptyInto(el, height, opt.emptyText);
      return;
    }

    /* 按本地「天」聚合（面板时区，ts 是 unix 秒） */
    var byDay = {}, minD = null, maxD = null, i;
    days.forEach(function (d) {
      var key = dayStart(d.ts);
      var k = dayKey(key);
      byDay[k] = (byDay[k] || 0) + (Number(d.value) || 0);
      if (!minD || key < minD) minD = key;
      if (!maxD || key > maxD) maxD = key;
    });
    /* 起点对齐到 min 那一天所在周的周一 */
    var start = new Date(minD.getTime());
    var off = (start.getDay() + 6) % 7;          // 0=周一
    start.setDate(start.getDate() - off);

    var weeks = Number(opt.weeks) > 0 ? Math.floor(Number(opt.weeks))
      : Math.ceil((Math.round((maxD - start) / DAY_MS) + 1) / 7);
    weeks = Math.max(1, Math.min(53, weeks));

    var max = SC.maxOf(Object.keys(byDay).map(function (k) { return byDay[k]; }));
    var cols = weeks;
    var W = CAL_LBL_L + cols * (CAL_CELL + CAL_GAP) + 4;
    var H = CAL_LBL_T + 7 * (CAL_CELL + CAL_GAP) + 4;

    SC.clear(el);
    var wrap = SC.el('div', 'sc-wrap');
    var svg = SC.svgEl('svg');
    SC.attr(svg, {
      'class': 'sc-svg sc-grid-svg',
      viewBox: '0 0 ' + W + ' ' + H,
      preserveAspectRatio: 'xMinYMid meet',
      style: 'height:' + height + 'px',
      'aria-hidden': 'true'
    });
    wrap.appendChild(svg);
    el.appendChild(wrap);

    var txt = function (x, y, s, anchor) {
      var t = SC.svgEl('text');
      SC.attr(t, { x: x, y: y, 'class': 'sc-grid-text', 'text-anchor': anchor || 'start' });
      t.textContent = s;
      svg.appendChild(t);
      return t;
    };

    /* 月份标签：月份变了的列才写一次 */
    var lastMonth = -1;
    for (var c = 0; c < cols; c++) {
      var colDate = new Date(start.getTime() + c * 7 * DAY_MS);
      var m = colDate.getMonth();
      if (m !== lastMonth && c < cols) {
        lastMonth = m;
        txt(CAL_LBL_L + c * (CAL_CELL + CAL_GAP), CAL_LBL_T - 5, (m + 1) + '月');
      }
    }
    /* 行标签：周一 / 三 / 五 / 日 */
    [0, 2, 4, 6].forEach(function (r) {
      txt(CAL_LBL_L - 5,
          CAL_LBL_T + r * (CAL_CELL + CAL_GAP) + CAL_CELL - 1.5,
          WEEK_CN[r], 'end');
    });

    for (var cc = 0; cc < cols; cc++) {
      for (var rr = 0; rr < 7; rr++) {
        var d = new Date(start.getTime() + (cc * 7 + rr) * DAY_MS);
        if (d > maxD) continue;
        var v = byDay[dayKey(d)] || 0;
        var gc = SC.gridColor(v, max, 'var(--ok)');
        var rect = SC.attr(SC.svgEl('rect'), {
          'class': 'sc-cell',
          x: CAL_LBL_L + cc * (CAL_CELL + CAL_GAP),
          y: CAL_LBL_T + rr * (CAL_CELL + CAL_GAP),
          width: CAL_CELL, height: CAL_CELL, rx: 2,
          fill: gc.fill, 'fill-opacity': gc.alpha
        });
        svg.appendChild(rect);
        var ttl = SC.svgEl('title');
        ttl.textContent = (d.getMonth() + 1) + '月' + d.getDate() + '日 ' + v + (opt.unit || '');
        rect.appendChild(ttl);
      }
    }
    /* 档位图例：少 → 多 */
    var lg = SC.el('div', 'sc-legend-cells');
    lg.appendChild(document.createTextNode('少'));
    for (i = 0; i <= 5; i++) {
      var gi = SC.el('i');
      var g2 = SC.gridColor(i === 0 ? 0 : max * (i / 5), max, 'var(--ok)');
      gi.style.background = g2.fill;
      gi.style.opacity = g2.alpha;
      lg.appendChild(gi);
    }
    lg.appendChild(document.createTextNode('多'));
    wrap.appendChild(lg);
  };

  /* ---------------- 8.5 月历（可点，会话页用） ----------------
     opt: {cells:[{ts, inMonth, value, players, selected, today}], weeks,
           weekNames, max, unit}
     跟 SC.calendar 的区别：这个是「一个月的方格」，7 列 × N 行，格子里写
     日期数字，能点、能高亮选中日和今天；SC.calendar 是 GitHub 那种一年长条。 */
  /* 「13日」——只给月历格子用，别跟页面里的日期格式混在一起 */
  function calDayText(ts) {
    var d = new Date(Number(ts) * 1000);
    return isNaN(d.getTime()) ? '' : (d.getDate() + '日');
  }

  SC.calMonth = function (box, opt) {
    var el = SC.pick(box);
    if (!el) return;
    opt = opt || {};
    var cells = opt.cells || [];
    var weeks = Math.max(1, Number(opt.weeks) || Math.ceil(cells.length / 7));
    var names = opt.weekNames || WEEK_CN.map(function (w) { return '周' + w; });
    var max = Number(opt.max) > 0 ? Number(opt.max) : 0;
    var unit = opt.unit || '';

    SC.clear(el);
    var wrap = SC.el('div', 'sc-wrap');
    el.appendChild(wrap);

    /* 用 table 而不是 SVG：格子里的日期数字要清晰、能点，HTML 最省事，
       也不会因为容器缩放把文字拉变形。 */
    var table = SC.el('table', 'sc-mcal');
    var thead = SC.el('thead');
    var hrow = SC.el('tr');
    names.forEach(function (n) {
      var th = SC.el('th', null, n);
      if (n === '周日') th.className = 'sc-mcal-sun';
      hrow.appendChild(th);
    });
    thead.appendChild(hrow);
    table.appendChild(thead);

    var tbody = SC.el('tbody');
    for (var w = 0; w < weeks; w++) {
      var tr = SC.el('tr');
      for (var d = 0; d < 7; d++) {
        var c = cells[w * 7 + d];
        var td = SC.el('td');
        if (!c) { tr.appendChild(td); continue; }
        var v = Number(c.value) || 0;
        var cell = SC.el('div', 'sc-mcal-cell', calDayText(c.ts));
        if (!c.inMonth) cell.className += ' is-out';
        if (c.today) cell.className += ' is-today';
        if (c.selected) cell.className += ' is-on';
        if (max > 0 && v > 0) {
          var g = SC.gridColor(v, max, 'var(--ok)');
          cell.style.background = g.fill;
          cell.style.opacity = (0.35 + g.alpha * 0.65).toFixed(2);
        }
        cell.dataset.day = c.ts;
        cell.title = calDayText(c.ts) + ' ' + v + ' 个会话' +
                     (Number(c.players) ? '，' + Number(c.players) + ' 人' : '');
        td.appendChild(cell);
        tr.appendChild(td);
      }
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    wrap.appendChild(table);
  };

  /* ---------------- 9. 打卡热力图（7 行 × 24 列） ---------------- */

  /* opt: {cells:[{weekday, hour, count}], height}  weekday 0=周一 */
  SC.punch = function (box, opt) {
    var el = SC.pick(box);
    if (!el) return;
    opt = opt || {};
    var height = opt.height || 150;
    var cells = (opt.cells || []).filter(function (c) { return c; });
    if (!cells.length) {
      SC.emptyInto(el, height, opt.emptyText);
      return;
    }

    var map = {}, max = 0, any = 0, i;
    cells.forEach(function (c) {
      var w = Math.max(0, Math.min(6, Math.floor(c.weekday)));
      var hh = Math.max(0, Math.min(23, Math.floor(c.hour)));
      var v = Number(c.count) || 0;
      var k = w + '_' + hh;
      map[k] = (map[k] || 0) + v;
      any += v;
    });
    if (any <= 0 && !cells.length) {
      SC.emptyInto(el, height, opt.emptyText);
      return;
    }
    for (var kk in map) { if (map[kk] > max) max = map[kk]; }

    var CW = 13, CH = 13, LBL_L = 22, LBL_T = 10, LBL_B = 14;
    var W = LBL_L + 24 * CW + 4;
    var H = LBL_T + 7 * CH + LBL_B;

    SC.clear(el);
    var wrap = SC.el('div', 'sc-wrap');
    var svg = SC.svgEl('svg');
    SC.attr(svg, {
      'class': 'sc-svg sc-grid-svg',
      viewBox: '0 0 ' + W + ' ' + H,
      preserveAspectRatio: 'xMinYMid meet',
      style: 'height:' + height + 'px',
      'aria-hidden': 'true'
    });
    wrap.appendChild(svg);
    el.appendChild(wrap);

    var txt = function (x, y, s, anchor) {
      var t = SC.svgEl('text');
      SC.attr(t, { x: x, y: y, 'class': 'sc-grid-text', 'text-anchor': anchor || 'start' });
      t.textContent = s;
      svg.appendChild(t);
    };

    for (var r = 0; r < 7; r++) {
      txt(LBL_L - 4, LBL_T + r * CH + 10, WEEK_CN[r], 'end');
      for (var c = 0; c < 24; c++) {
        var v = map[r + '_' + c] || 0;
        var gc = SC.gridColor(v, max, 'var(--primary)');
        var rect = SC.attr(SC.svgEl('rect'), {
          'class': 'sc-cell', x: LBL_L + c * CW + 1, y: LBL_T + r * CH + 1,
          width: 11, height: 11, rx: 2, fill: gc.fill, 'fill-opacity': gc.alpha
        });
        svg.appendChild(rect);
        var ttl = SC.svgEl('title');
        ttl.textContent = '周' + WEEK_CN[r] + ' ' + (c < 10 ? '0' : '') + c + ':00 ' + v +
                          (opt.unit || '');
        rect.appendChild(ttl);
      }
    }
    /* 小时刻度：0 / 6 / 12 / 18 */
    [0, 6, 12, 18].forEach(function (hh) {
      txt(LBL_L + hh * CW + 1, H - 4, hh + '时');
    });
    /* 档位图例 */
    var lg = SC.el('div', 'sc-legend-cells');
    lg.appendChild(document.createTextNode('少'));
    for (i = 0; i <= 5; i++) {
      var gi = SC.el('i');
      var g2 = SC.gridColor(i === 0 ? 0 : max * (i / 5), max, 'var(--primary)');
      gi.style.background = g2.fill;
      gi.style.opacity = g2.alpha;
      lg.appendChild(gi);
    }
    lg.appendChild(document.createTextNode('多'));
    wrap.appendChild(lg);
  };

  /* ---------------- 10. 世界地图 ---------------- */

  SC._worldCache = null;     /* 解析好的 world.svg 根节点，只取一次 */
  SC._worldReq = null;       /* 正在飞的请求，多个图同时画时共用 */

  SC.loadWorld = function () {
    if (SC._worldCache) return Promise.resolve(SC._worldCache);
    if (SC._worldReq) return SC._worldReq;
    SC._worldReq = fetch('/static/world.svg', { credentials: 'same-origin' })
      .then(function (res) {
        if (!res.ok) throw new Error('HTTP ' + res.status);
        return res.text();
      })
      .then(function (text) {
        var doc = new DOMParser().parseFromString(text, 'image/svg+xml');
        var root = doc && doc.documentElement;
        if (!root || root.nodeName.toLowerCase() !== 'svg') throw new Error('world.svg 解析失败');
        SC._worldCache = root;
        return root;
      })
      .catch(function (err) { SC._worldReq = null; throw err; });
    return SC._worldReq;
  };

  /* 把 values 的键统一成 world.svg 的 path id：
     字符串键先查 COUNTRY_ISO（中文名 / 英文名 / ISO3 都收），
     查不到又是两位的就当 ISO2 直接小写；同 id 求和（中国 + 香港 + 台湾 不会互相覆盖） */
  SC.worldValues = function (values) {
    var out = {};
    for (var k in (values || {})) {
      var n = Number(values[k]) || 0;
      if (!n) continue;
      var raw = String(k).trim();
      var id = SC.COUNTRY_ISO[raw];
      if (!id && raw.length === 2) id = raw.toLowerCase();
      if (!id) continue;
      out[id] = (out[id] || 0) + n;
    }
    return out;
  };

  /* 从 path 的 <desc> 里读英文名（只读不改，<desc> 原样保留） */
  SC.worldName = function (p) {
    var d = p.getElementsByTagName('desc')[0];
    if (!d) return '';
    var n = d.getElementsByTagName('name')[0];
    return n ? n.textContent : '';
  };

  /* opt: {values:{iso2小写: count}, height} */
  SC.world = function (box, opt) {
    var el = SC.pick(box);
    if (!el) return;
    opt = opt || {};
    var height = opt.height || 320;
    var byId = SC.worldValues(opt.values);

    SC.clear(el);
    var wrap = SC.el('div', 'sc-wrap');
    var holder = SC.el('div', 'sc-plot');
    holder.style.height = height + 'px';
    wrap.appendChild(holder);
    el.appendChild(wrap);

    SC.loadWorld().then(function (root) {
      if (!document.body.contains(wrap)) return;      /* 页面已经切走了 */
      var svg = root.cloneNode(true);                  /* 深拷贝，<desc> 原样带过来 */
      SC.attr(svg, {
        'class': 'sc-svg sc-world',
        preserveAspectRatio: 'xMidYMid meet',           /* 地图不能拉伸，否则投影会变形 */
        style: 'display:block;width:100%;height:' + height + 'px'
      });
      var max = 0, any = false, k;
      for (k in byId) {
        if (byId[k] > max) max = byId[k];
        if (byId[k] > 0) any = true;
      }
      var paths = svg.getElementsByTagName('path');
      for (var i = 0; i < paths.length; i++) {
        var p = paths[i], id = p.getAttribute('id');
        if (!id) continue;
        var v = byId[id];
        if (v == null || v <= 0) {
          p.setAttribute('fill', SC.BASE);
          p.removeAttribute('fill-opacity');
        } else {
          var col = SC.color(v, max);
          p.setAttribute('fill', col || 'var(--primary)');
          p.setAttribute('fill-opacity', String(SC.alpha(v, max)));
        }
        var tip = SC.svgEl('title');                   /* hover 显示：国家名 + 数量 */
        tip.textContent = (SC.ISO_NAME[id] || SC.worldName(p) || id) + ' ' + SC.num(v || 0) + ' 人';
        p.appendChild(tip);
      }
      holder.innerHTML = '';
      holder.appendChild(svg);
      if (!any) SC.overlay(holder, opt.emptyText || '暂无数据');
    }).catch(function () {
      if (!document.body.contains(wrap)) return;
      SC.clear(el);
      SC.emptyInto(el, height, '地图加载失败');
    });
  };

  /* ---------------- 11. 数据表：色阶 / 名称反查也一起挂出来 ---------------- */

  SC.COUNTRY_ISO = __COUNTRY_ISO__;
  SC.ISO_NAME = __ISO_NAME__;

  return SC;
})();
"""

STATS_JS = (_STATS_JS_TMPL
            .replace("__COUNTRY_ISO__", json.dumps(COUNTRY_ISO, ensure_ascii=False))
            .replace("__ISO_NAME__", json.dumps(ISO_NAME, ensure_ascii=False)))
