"""Suggest explainable public issues from existing newsroom lists, without API calls.

Headline matches identify research leads, not verified conclusions. The normal
deep-production workflow still reads the article and checks external sources.
"""

from collections import Counter
from datetime import datetime, timedelta, timezone
import re

from app.services.news_recommendations import (
    _EXCLUSION_PATTERN, _canonical_url, _preferences, _rows, _text, _timestamp,
)


_POLICY = re.compile(
    r"政策|新规|法案|立法|条例|草案|监管|改革|税制|税改|签证制度|免签政策|禁令|"
    r"(?:财政部|政府|部门).{0,12}新标准|"
    r"(?:内阁|政府|议会|部门).{0,15}(?:批准|通过|调整|实施|审议|取消|延长)|"
    r"\b(?:legislation|regulation|policy reform)\b", re.I,
)
_ECONOMY = re.compile(
    r"央行|利率|通胀|通缩|货币政策|财政|预算|债务|关税|贸易协定|出口|进口|"
    r"经济增长|经济放缓|经济衰退|产业转型|就业|失业|最低工资|生活成本|"
    r"油价|电价|电费|能源价格|\bgdp\b|\binflation\b|\binterest rates?\b", re.I,
)
_SOCIETY = re.compile(
    r"养老|老龄化|社保|医保|公共卫生|教育改革|教育公平|学费|住房|房租|"
    r"劳动权益|劳工权益|食品安全|消费者权益|个人数据|数据泄露|网络安全|"
    r"空气污染|水污染|环境治理|出生率|人口结构|贫富差距|公共服务|"
    r"诈骗防范|反诈机制|防灾体系|防洪工程|医疗资源|医疗保障|"
    r"(?:医院|医疗).{0,12}(?:资金|财政|预算|亏损|负债|短缺|改革|成本|费用)|\bpm2[.]5\b", re.I,
)
_CASE = re.compile(
    r"案件|犯罪|刑事|诈骗|绑架|失踪|逮捕|抓获|拘捕|起诉|判决|法院|审判|"
    r"洗钱|走私|偷渡|枪击|谋杀|凶杀|杀害|伤人|盗窃|盗抢|涉案|"
    r"\b(?:crime|arrest|fraud|kidnap|trial|verdict)\b", re.I,
)
_IMPACT = re.compile(r"生效|实施|影响|调整|变化|争议|成本|补贴|补助|居民|企业|游客|家庭|工资|税|就业")
_ROUTINE = re.compile(r"出席|会见|合影|致辞|揭幕|开幕式|闭幕式|慰问|祝贺")
_QUOTE_ONLY = re.compile(r"今日(?:金价|油价|股价|汇率)|(?:金价|油价|股价|汇率)今日|每日行情")
_SPECS = {
    "政策解读": (42, "梳理政策的适用对象、生效时间和具体变化，核对执行细则。"),
    "经济观察": (39, "核对数据口径、变化原因，以及对企业和日常生活的影响。"),
    "社会议题": (37, "追溯问题背景、受影响群体和现有应对措施，核对各方资料。"),
    "案件追踪": (40, "核对案件时间线、调查与司法进展，区分指控、警方说法和法院认定。"),
    "热点追踪": (32, "从网站热榜出发核对事件背景、关键进展与各方说法，不以热度代替事实核验。"),
}


def _topic(text):
    policy = bool(_POLICY.search(text))
    if _QUOTE_ONLY.search(text) or _ROUTINE.search(text) and not policy:
        return None
    if _CASE.search(text):
        return "案件追踪"
    if policy:
        return "政策解读"
    if _ECONOMY.search(text):
        return "经济观察"
    if _SOCIETY.search(text):
        return "社会议题"
    return None


def recommend_deep_topics(feeds, *, now=None, limit=12, preferences=None):
    """Return up to three leads per topic, preserving original titles and URLs."""
    if not isinstance(feeds, dict):
        return []
    current = _timestamp(now) if now is not None else datetime.now(timezone.utc)
    if current is None:
        return []
    try:
        limit = min(12, max(0, int(limit)))
    except (TypeError, ValueError, OverflowError):
        return []
    _, exclusions = _preferences(preferences)
    candidates, excluded_urls, originals = {}, set(), {}
    for source, rank, row in _rows(feeds):
        url = _canonical_url(row.get("url"))
        title, published = row.get("title"), _timestamp(row.get("date"))
        if not url or not isinstance(title, str) or not title.strip() or published is None:
            continue
        age = current - published
        if age > timedelta(days=7) or age < -timedelta(minutes=5):
            continue
        text = _text(title) + "\n" + _text(row.get("excerpt", ""))
        if _EXCLUSION_PATTERN.search(text) or any(word in text for word in exclusions):
            excluded_urls.add(url)
            continue
        originals.setdefault(url, row)
        topic = _topic(text)
        if topic is None and source == "day" and rank < 5 and not _QUOTE_ONLY.search(text) and not _ROUTINE.search(text):
            topic = "热点追踪"
        if topic is None:
            continue
        weight, reason = _SPECS[topic]
        freshness = 10 if age <= timedelta(days=1) else 5 if age <= timedelta(days=3) else -8
        hot = 3 if source == "day" and rank < 5 else 1 if source in {"day", "week"} else 0
        score = weight + freshness + hot + min(5, len(_IMPACT.findall(text)))
        previous = candidates.get(url)
        if previous:
            previous["score"] = max(previous["score"], score)
            continue
        candidates[url] = {
            "row": {**originals[url], "url": url, "topic": topic, "reason": reason},
            "topic": topic, "score": score, "published": published,
            "headline": re.sub(r"[\W_]+", "", _text(title)),
            "order": len(candidates),
        }
    pool = [entry for url, entry in candidates.items() if url not in excluded_urls]
    counts, selected, headlines = Counter(), [], set()
    while pool and len(selected) < limit:
        eligible = [entry for entry in pool if counts[entry["topic"]] < 3]
        if not eligible:
            break
        best = max(eligible, key=lambda entry: (
            entry["score"] - counts[entry["topic"]] * 10,
            entry["published"], -entry["order"],
        ))
        pool.remove(best)
        # Only identical normalized headlines are merged. Similar subjects can
        # be separate events or material developments and are not suppressed.
        headline = best["headline"]
        if len(headline) >= 12 and headline in headlines:
            continue
        headlines.add(headline)
        selected.append(best["row"])
        counts[best["topic"]] += 1
    return selected
