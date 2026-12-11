"""Editorial suggestions for readers following life and travel in Thailand.

This ranks existing headlines, not measured preferences of an entire population.
It adds no network requests and does not replace source or publication review.
"""

from collections import Counter
from datetime import datetime, timedelta, timezone
from html import unescape
import json
from pathlib import Path
import re
import unicodedata
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import toml

from app.config import config


_BANGKOK = ZoneInfo("Asia/Bangkok")
_DEFAULT_PRIORITIES = (
    "签证与出入境", "民航与行李安检", "旅游交通天气", "华人生活",
    "消费与生活政策", "美食旅游", "文化趣闻", "重要公共新闻",
)
_DEFAULT_EXCLUSIONS = frozenset({"血腥", "尸体", "毒品", "毒品器具", "电子烟", "烟袋", "烟斗"})
_TRADITIONAL = str.maketrans({
    "簽": "签", "證": "证", "與": "与", "華": "华", "僑": "侨", "機": "机",
    "場": "场", "國": "国", "遊": "游", "旅": "旅", "費": "费", "價": "价",
    "匯": "汇", "稅": "税", "電": "电", "煙": "烟", "屍": "尸", "體": "体",
    "藥": "药", "醫": "医", "療": "疗", "獲": "获", "險": "险", "賣": "卖",
    "門": "门", "學": "学", "會": "会", "議": "议", "總": "总", "統": "统",
    "氣": "气", "風": "风", "預": "预", "報": "报", "長": "长", "務": "务",
    "開": "开", "閉": "闭", "運": "运", "輸": "输", "鐵": "铁", "路": "路",
    "購": "购", "貿": "贸", "業": "业", "關": "关", "燈": "灯", "節": "节",
    "傳": "传", "說": "说", "趣": "趣", "兩": "两", "時": "时", "擄": "掳", "遺": "遗",
    "綁": "绑", "詐": "诈", "騙": "骗", "喪": "丧", "島": "岛", "樂": "乐",
})
_EXCLUSION_PATTERN = re.compile(
    r"血腥|尸体|尸骸|尸首|遗体|遗骸|毒品|禁毒|涉毒|贩毒|吸毒|藏毒|运毒|制毒|"
    r"冰毒|海洛因|可卡因|大麻|摇头丸|甲基苯丙胺|毒品器具|吸毒器具|吸毒工具|"
    r"电子烟|烟袋|烟斗|烟枪|"
    r"\b(?:gore|corpse|corpses|narcotics|methamphetamine|heroin|cocaine|cannabis|marijuana|"
    r"vapes?|vaping|e[ -]?cigarettes?|drug trafficking|drug paraphernalia|smoking pipe)\b",
    re.I,
)
_CRIME_PATTERN = re.compile(r"殴打|打架|掌掴|扇耳光|囚禁|拘禁|绑架|掳走|抢劫|谋杀|凶杀|杀害|诈骗|逮捕|涉案")
_GOODS_ENTRY = re.compile(r"货物|货运|矿石|矿企|开采|铅锰|商品|农产品|进出口|石油|天然气")
_PERSON_ENTRY = re.compile(r"签证|免签|护照|旅客|游客|公民|人员|乘客|移民|留学生|居留|入境者|行李")
_ENTERTAINMENT = re.compile(r"明星|艺人|演员|歌手|模特|红毯|闭幕秀|时装周|电影节|走秀|davika", re.I)
_AVIATION_SERVICE = re.compile(r"新规|托运|安检|行李规定|全体旅客|乘机|机场提醒|机场公告|航空公司提醒|旅客须知|大面积延误")
_COST_POLICY = re.compile(r"出境税|入境税|机票税|机票附加费|机场税|机场费|消费税|个人所得税|退税")
_TOPICS = (
    ("签证与出入境", 30, r"签证|免签|落地签|出入境|入境|移民局|居留|居住证|护照|回头签|永久居留|工作证|停留期限|\bvisa\b|\bimmigration\b",
     "赴泰手续与在泰停留，实用性较高。"),
    ("民航与行李安检", 28, r"机场|航班|航空|民航|机票|登机|行李|托运|安检|充电宝|航线|航站楼|飞机延误|\bairport\b|\bflight\b|\bbaggage\b",
     "航班、机场或行李资讯，方便安排出行。"),
    ("旅游交通天气", 26, r"交通|地铁|高铁|公交|巴士|列车|高速公路|道路|封路|油价|柴油|汽油|燃油|暴雨|降雨|洪水|山洪|台风|天气|气象|防汛|积水|防灾|\bweather\b|\btransport\b",
     "交通与天气变化，出行前值得留意。"),
    ("消费与生活政策", 25, r"物价|出境税|机票税|消费税|个税|个人所得税|生活成本|电费|水费|房租|汇率|人民币|泰铢兑换|换汇|银行手续费|补贴|补助|医保|社保|养老金|最低工资|消费者|退款|退税|召回|食品安全|\bcost of living\b|\bexchange rate\b",
     "涉及日常开支、消费权益或生活政策。"),
    ("华人生活", 24, r"华人|华侨|华商|中国游客|中国公民|中国留学生|中文学校|国际学校|中国使馆|中国大使馆|中国驻|领事|华文|华教|医疗|医院|就医|药物|药品|疫苗|公共卫生|供水|停水|停电|便民|求助|\bchinese community\b",
     "华人生活与公共服务，兼顾在泰读者需要。"),
    ("中泰交流", 24, r"中泰|泰中|中国企业|中国投资|中国市场|对华|赴华|汉语|中文教育|\bchina[ -]thailand\b",
     "中泰交流与往来，适合关注两国联系的读者。"),
    ("美食旅游", 22, r"旅游|游客|景点|景区|旅行|美食|餐厅|榴莲|夜市|酒店|度假|海滩|海岛|\btourism\b|\btravel\b|\bfood\b",
     "旅游、美食与目的地资讯，适合行程参考。"),
    ("文化趣闻", 18, r"文化|趣闻|趣事|奇闻|古寺|寺庙|民间传说|传说|水灯|宋干|节庆|音乐节|展览|艺术|博物馆|闭幕秀|时装周|电影节|走秀|\bculture\b|\bfestival\b",
     "文化与趣闻选题，丰富日常关注的内容。"),
    ("重要公共新闻", 8, r"总理|内阁|议会|政府|辩论|选举|外交|经济|财政|地震|事故|警方|警察|诈骗|火灾|救援|部长|边境|海关|查获|抓获|\bparliament\b",
     "兼顾当天公共事务，制作时继续核对具体事实。"),
)


def _text(value):
    if isinstance(value, dict):
        value = value.get("rendered", "")
    if not isinstance(value, str):
        return ""
    value = re.sub(r"<[^>]*>", "", unescape(value))
    return unicodedata.normalize("NFKC", value).translate(_TRADITIONAL).replace("\u200b", "").lower()


def _strings(value):
    if isinstance(value, str):
        return [value]
    return [item for item in value if isinstance(item, str)] if isinstance(value, (list, tuple, set)) else []


def _preferences(preferences):
    if preferences is None:
        path = config.app.get("news_editorial_config_path", "")
        # The WebUI may have loaded config.app before a local editor saved this
        # new field. Read just its persisted app setting without restarting it.
        if not path:
            try:
                saved = toml.loads(Path(config.config_file).read_text(encoding="utf-8"))
                path = saved.get("app", {}).get("news_editorial_config_path", "")
            except (OSError, ValueError, TypeError, UnicodeError, AttributeError):
                path = ""
        try:
            if isinstance(path, (str, Path)) and path:
                raw = Path(path).read_bytes()
                preferences = json.loads(raw) if len(raw) <= 1_048_576 else {}
        except (OSError, ValueError, TypeError, UnicodeError):
            preferences = {}
    values = preferences if isinstance(preferences, dict) else {}
    editorial = values.get("daily_editorial_selection", {})
    editorial = editorial if isinstance(editorial, dict) else {}
    priorities = _strings(editorial.get("priority_topics", values.get("priority_topics", [])))
    exclusions = set(_DEFAULT_EXCLUSIONS)
    exclusions.update(_strings(values.get("global_exclusions", [])))
    for key, field in (("user_content_and_word_exclusions", "global_exclusions"),
                       ("user_excluded_topics", "topics"), ("editorial_review_mode", "excluded_content")):
        section = values.get(key, {})
        if isinstance(section, dict):
            exclusions.update(_strings(section.get(field, [])))
    return priorities or list(_DEFAULT_PRIORITIES), {_text(item) for item in exclusions if item.strip()}


def _canonical_url(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = urlsplit(value.strip())
        if (parsed.scheme.lower() != "https" or parsed.hostname not in {"thais.com", "www.thais.com"}
                or parsed.username or parsed.password or parsed.port not in {None, 443}):
            return None
        match = re.fullmatch(r"/news-(\d{1,12})/?", parsed.path)
        if not match or int(match[1]) <= 0:
            return None
        return f"https://thais.com/news-{int(match[1])}/"
    except ValueError:
        return None


def _chinese_number(value):
    if value.isdigit():
        return int(value)
    digits = {char: index for index, char in enumerate("零一二三四五六七八九")}
    digits.update({"〇": 0, "两": 2})
    if not any(char in value for char in "十百千"):
        return int("".join(str(digits[char]) for char in value))
    total, current = 0, 0
    for char in value:
        if char in digits:
            current = digits[char]
        else:
            total += (current or 1) * {"十": 10, "百": 100, "千": 1000}[char]
            current = 0
    return total + current


def _timestamp(value):
    if isinstance(value, datetime):
        return value.replace(tzinfo=_BANGKOK) if value.tzinfo is None else value
    if not isinstance(value, str):
        return None
    normalized = unicodedata.normalize("NFKC", value.strip()).replace("時", "时")
    try:
        parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
        return parsed.replace(tzinfo=_BANGKOK) if parsed.tzinfo is None else parsed
    except ValueError:
        number = r"([0-9零〇一二两三四五六七八九十百千]+)"
        chinese = re.fullmatch(number + r"年" + number + r"月" + number + r"日"
                               r"(?:\s*" + number + r"(?:时|:)" + number + r"(?:分)?"
                               r"(?:(?:秒|:)" + number + r"(?:秒)?)?)?", normalized)
        if chinese:
            try:
                parts = [_chinese_number(item) if item is not None else 0 for item in chinese.groups()]
                return datetime(*parts[:3], *parts[3:], tzinfo=_BANGKOK)
            except (ValueError, KeyError):
                pass
    return None


def _rows(feeds):
    hot = feeds.get("hot", {})
    hot = hot if isinstance(hot, dict) else {}
    for source, rows in (("latest", feeds.get("latest", [])), ("day", hot.get("day", [])),
                         ("huaren", feeds.get("huaren", [])), ("week", hot.get("week", []))):
        if isinstance(rows, list):
            for index, row in enumerate(rows):
                if isinstance(row, dict):
                    yield source, index, row


def _topic(text):
    if _CRIME_PATTERN.search(text):
        return _TOPICS[-1]
    if _COST_POLICY.search(text):
        return _TOPICS[3]
    for spec in _TOPICS:
        topic = spec[0]
        if topic == "签证与出入境" and _GOODS_ENTRY.search(text) and not _PERSON_ENTRY.search(text):
            continue
        if topic == "民航与行李安检" and _ENTERTAINMENT.search(text) and not _AVIATION_SERVICE.search(text):
            continue
        if (topic == "文化趣闻" and re.search(r"部长|政府|外交|泰柬|柬方", text)
                and re.search(r"归还|拒绝|要求|主权|争议|正式函|抗议", text)):
            continue
        if re.search(spec[2], text, re.I):
            return spec
    return None


def recommend_articles(feeds, *, now=None, limit=12, preferences=None):
    """Rank real, fresh articles without mutating publisher lists or their titles."""
    if not isinstance(feeds, dict):
        return []
    current = _timestamp(now) if now is not None else datetime.now(timezone.utc)
    if current is None:
        return []
    try:
        limit = min(12, max(0, int(limit)))
    except (TypeError, ValueError, OverflowError):
        return []
    priorities, exclusions = _preferences(preferences)
    candidates = {}
    for source, rank, row in _rows(feeds):
        url = _canonical_url(row.get("url"))
        title = row.get("title")
        timestamp = _timestamp(row.get("date"))
        if not url or not isinstance(title, str) or not title.strip() or timestamp is None:
            continue
        age = current - timestamp
        if age > timedelta(days=7) or age < -timedelta(minutes=5):
            continue
        text = _text(title) + "\n" + _text(row.get("excerpt", ""))
        if _EXCLUSION_PATTERN.search(text) or any(word in text for word in exclusions):
            # A duplicate's richer excerpt can reveal an exclusion omitted in
            # another feed's headline. Mark that URL so it cannot return later.
            candidates[url] = None
            continue
        if url in candidates and candidates[url] is None:
            continue
        matched = _topic(text)
        if matched is None:
            continue
        topic, weight, _, reason = matched
        hours = max(0, age.total_seconds() / 3600)
        recency = 8 if hours <= 24 else 4 if hours <= 72 else -15
        bonus = {"latest": 0.5, "huaren": 0.6, "day": 1.5 if rank < 5 else 1, "week": 0.2}[source]
        priority = (len(priorities) - priorities.index(topic)) * 0.2 if topic in priorities else 0
        score = weight + recency + priority + bonus
        previous = candidates.get(url)
        if previous is not None:
            # Preserve the latest feed's exact headline and fields, while a hot
            # rank or community membership may add a small editorial signal.
            previous["score"] = max(previous["score"], score)
            continue
        candidates[url] = {"row": {**row, "url": url, "topic": topic, "reason": reason},
                           "topic": topic, "score": score, "timestamp": timestamp,
                           "order": len(candidates)}
    pool = [candidate for candidate in candidates.values() if candidate is not None]
    counts, selected = Counter(), []
    while pool and len(selected) < limit:
        eligible = [candidate for candidate in pool if counts[candidate["topic"]] < 3]
        if not eligible:
            break
        best = max(eligible, key=lambda candidate: (
            candidate["score"] - counts[candidate["topic"]] * 8,
            candidate["timestamp"], -candidate["order"],
        ))
        selected.append(best["row"])
        counts[best["topic"]] += 1
        pool.remove(best)
    return selected
