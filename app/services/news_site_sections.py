"""Read published category lists and their source counts from the news site."""

from concurrent.futures import ThreadPoolExecutor
import re
from urllib.parse import urljoin, urlsplit

from app.services import news
from app.services.news_feed_cache import FeedCache


TOPIC_CATEGORIES = {"society": "社会", "economic": "经济", "royal": "王室",
                    "entertainment": "泰娱", "travel-food": "旅游美食"}
INDUSTRY_INVESTMENT = "industry-investment"
CATEGORIES = {"huaren": "华人", **TOPIC_CATEGORIES, INDUSTRY_INVESTMENT: "产业与投资"}
_caches = {
    (host, category): FeedCache()
    for host in ("thais.com", "damanews.com")
    for category in CATEGORIES
    if host == "thais.com" or category in {"huaren", "society"}
}


def _class(node, name):
    return name in node.attrs.get("class", "").split()


def parse_archive(content, host, category):
    rows, seen = [], set()
    root = news._HTML(content).root
    for card in root.walk():
        if card.tag != "article" or not _class(card, "news-row"):
            continue
        heading = next((node for node in card.walk() if node.tag == "h2"), None)
        anchor = next((node for node in heading.walk() if node.tag == "a"), None) if heading else None
        if anchor is None:
            continue
        parts = urlsplit(urljoin(f"https://{host}/", anchor.attrs.get("href", "")))
        if parts.hostname not in {host, f"www.{host}"} or not re.fullmatch(r"/news-\d+/?", parts.path):
            continue
        url = f"https://{host}{parts.path.rstrip('/')}/"
        title = news._clean(anchor.text())
        if not title or url in seen:
            continue
        timestamp = next((node for node in card.walk() if node.tag == "time"), None)
        count_node = next((node for node in card.walk() if _class(node, "media-count")), None)
        match = re.search(r"(\d+)\s*家媒体", count_node.text()) if count_node is not None else None
        topic = next((news._clean(node.text()) for node in card.walk() if _class(node, "category-chip")), "")
        media = next((news._clean(node.text()) for node in card.walk() if _class(node, "source")), "")
        seen.add(url)
        rows.append({"title": title, "url": url, "date": timestamp.attrs.get("datetime", "") if timestamp else "",
                     "media": media, "reason": "",
                     "topic": topic if category == "huaren" else CATEGORIES[category],
                     "media_count": int(match[1]) if match else 0,
                     "chinese": category == "huaren" or _class(card, "category-huaren")})
    return rows


def _load(host, category):
    path = f"economic/{category}" if category == INDUSTRY_INVESTMENT else category
    page, _ = news._fetch(f"https://{host}/{path}/", news_source=True, timeout=(4, 7))
    rows = parse_archive(page.decode("utf-8", errors="replace"), host, category)
    if not rows:
        raise news.NewsImportError("暂时无法读取网站栏目，请稍后刷新。")
    return {"latest": rows}


def read_archives(host, categories, refresh=False):
    def read(category):
        try:
            return _caches[host, category].get(lambda: _load(host, category), refresh=refresh)["latest"]
        except (news.NewsImportError, OSError, ValueError):
            return []

    with ThreadPoolExecutor(max_workers=3) as pool:
        return dict(zip(categories, pool.map(read, categories)))


def merge_archives(feed, host, refresh=False):
    categories = {
        key: CATEGORIES[key]
        for key in ("society", "huaren", "entertainment", INDUSTRY_INVESTMENT)
        if (host, key) in _caches
    }
    archives = read_archives(host, categories, refresh)
    sections = {section["id"]: section for section in feed["sections"]}
    for key, label in categories.items():
        if archives[key]:
            sections[key] = {"id": key, "name": label, "items": archives[key], "error": ""}
        elif key == INDUSTRY_INVESTMENT:
            sections[key] = {"id": key, "name": label, "items": [],
                             "error": "暂时无法读取产业与投资，请刷新重试。"}
    metadata = {}
    for rows in (*archives.values(), *(section["items"] for section in sections.values())):
        for row in rows:
            known = metadata.setdefault(row["url"].rstrip("/"), {"media_count": 0, "chinese": False})
            known["media_count"] = max(known["media_count"], row.get("media_count") or 0)
            known["chinese"] = known["chinese"] or bool(row.get("chinese"))
    return {**feed, "sections": [
        {**section, "items": [{**row, **metadata[row["url"].rstrip("/")]} for row in section["items"]]}
        for section in sections.values()
    ]}
