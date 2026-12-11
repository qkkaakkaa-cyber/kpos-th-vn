"""Collect selected public feeds for editor research in the Thai KPOS workspace."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import json
import os
import re
import sqlite3
from urllib.parse import urlsplit
from xml.etree import ElementTree

from loguru import logger

from app.services import news_brain as brain, news_brain_discovery_web as discovery


@dataclass(frozen=True)
class Publisher:
    name: str
    language: str
    media_key: str


PUBLISHERS = {
    "the101.world": Publisher("The 101 World", "th", "the101.world"),
    "isranews.org": Publisher("Isranews", "th", "isranews.org"),
    "prachataienglish.com": Publisher("Prachatai English", "en", "prachatai.com"),
}
FEEDS = (
    "https://www.the101.world/category/economy/political-economy/feed/",
    "https://www.the101.world/category/thai-politics/feed/",
    "https://www.isranews.org/article/investigative/investigate-procure.html?format=feed&type=rss",
    "https://prachataienglish.com/rss.xml",
)
RETENTION = timedelta(days=30)


def publisher_host(url):
    try:
        parts = urlsplit(brain.public_url(url))
    except ValueError:
        return ""
    host = (parts.hostname or "").removeprefix("www.")
    return host if parts.scheme == "https" and parts.netloc == parts.hostname and host in PUBLISHERS else ""


def _items(raw, host, now):
    if re.search(rb"<!DOCTYPE|<!ENTITY", raw, re.IGNORECASE):
        raise ValueError("Unexpected RSS declaration")
    channel = ElementTree.fromstring(raw).find("channel")
    if channel is None or publisher_host(channel.findtext("link")) != host:
        raise ValueError("Unexpected RSS publisher")
    for item in channel.findall("item")[:30]:
        url = brain.public_url(item.findtext("link"))
        if not url or publisher_host(url) != host:
            continue
        try:
            published = parsedate_to_datetime(item.findtext("pubDate") or "")
            if published.tzinfo and now - RETENTION < published <= now + timedelta(minutes=10):
                yield url, published.astimezone(timezone.utc)
        except (TypeError, ValueError, OverflowError):
            continue


def _read(url, *, published=None):
    from app.services import news

    host = publisher_host(url)
    if not host:
        return None
    try:
        raw, final = news._fetch(url, news_source=True, timeout=(4, 12))
        if publisher_host(final) != host:
            return None
        article = news.parse_article_html(raw.decode("utf-8", "replace"), final, full_text=True)
        if not article.get("title") or len(article.get("text") or "") < 120:
            return None
        article["url"] = final
        if published:
            article["published_date"] = published.isoformat(timespec="seconds")
        return article
    except (OSError, ValueError, news.NewsImportError) as exc:
        logger.info("Deep source article unavailable ({}): {}", type(exc).__name__, host)
        return None


def refresh():
    from app.services import news

    if os.environ.get("KPOS_WORKSPACE") != "th":
        raise RuntimeError("Thai KPOS workspace required")
    now = datetime.now(timezone.utc)
    with closing(discovery._db()) as db, db:
        db.execute("DELETE FROM reports WHERE expires<=?", (now.timestamp(),))
        seen = {key for (key,) in db.execute("SELECT url_key FROM reports")}

    def fetch_feed(feed):
        host = publisher_host(feed)
        try:
            raw, final = news._fetch(feed, news_source=True, timeout=(4, 12))
            if publisher_host(final) != host:
                raise ValueError("Unexpected RSS destination")
            return list(_items(raw, host, now))
        except (OSError, ValueError, news.NewsImportError, ElementTree.ParseError) as exc:
            logger.warning("Deep source RSS unavailable ({}): {}", type(exc).__name__, feed)
            return None

    counts = {}
    pending = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for feed, items in zip(FEEDS, pool.map(fetch_feed, FEEDS)):
            counts[feed] = {"items": len(items) if items is not None else None, "added": 0, "unreadable": 0}
            for url, published in items or ():
                key = brain.url_key(url)
                if key not in seen:
                    pending.append((feed, url, published))
                    seen.add(key)
        results = pool.map(lambda item: _read(item[1], published=item[2]), pending)
        for (feed, url, published), article in zip(pending, results):
            if not article:
                counts[feed]["unreadable"] += 1
                continue
            host = publisher_host(url)
            publisher = PUBLISHERS[host]
            discovery.store_report(article, "", outlet=publisher.name, media_key=publisher.media_key,
                                   language=publisher.language, expires=(published + RETENTION).timestamp(),
                                   insert_only=True)
            counts[feed]["added"] += 1
    if all(entry["items"] is None for entry in counts.values()):
        raise RuntimeError("All deep source feeds unavailable")
    return counts


def _research_row(article, publisher):
    return {"url": article["url"], "title": article["title"], "site": publisher.name,
            "date": article.get("published_date") or "", "authority": "", "text": article["text"][:2500]}


def feed_items():
    """Show up to three recent readable originals per outlet in the Deep tab."""
    if not brain.configured():
        return []

    def read(db):
        return db.execute(
            """
            SELECT title,title_zh,url,published_at,outlet
            FROM (
                SELECT id,title,title_zh,url,published_at,outlet,
                       ROW_NUMBER() OVER (PARTITION BY outlet ORDER BY published_at DESC,id DESC) AS position
                FROM sources WHERE body_available=1 AND state<>'filtered' AND outlet IN (?,?,?)
            )
            WHERE position<=3 ORDER BY published_at DESC,id DESC
            """,
            tuple(publisher.name for publisher in PUBLISHERS.values()),
        ).fetchall()

    try:
        reports, _ = brain.read(read)
    except (brain.Unavailable, OSError, sqlite3.Error) as exc:
        logger.warning("Deep source list unavailable ({})", type(exc).__name__)
        return []
    return [{"title": row["title_zh"] or row["title"], "url": row["url"], "date": row["published_at"],
             "media": row["outlet"], "topic": row["outlet"], "tags": ["媒体原文"]} for row in reports]


def cached_sources(queries):
    """Rank recent reports locally, with at most two matches per publisher."""
    tokens = list(dict.fromkeys(re.findall(r"[\u0e00-\u0e7f]{3,}|[a-z0-9]{3,}|[\u4e00-\u9fff]{2,}",
                                          brain.search_text(" ".join(queries)))))[:30]
    if not tokens:
        return []
    try:
        path = discovery._root() / "reports.sqlite3"
        if not path.is_file():
            return []
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            rows = db.execute("SELECT url,title,published_at,body,search_text FROM reports WHERE expires>? "
                              "AND media_key IN (?,?,?) ORDER BY published_at DESC",
                              (datetime.now(timezone.utc).timestamp(), *(p.media_key for p in PUBLISHERS.values()))).fetchall()
    except (OSError, sqlite3.Error) as exc:
        logger.warning("Deep source cache unavailable ({})", type(exc).__name__)
        return []
    by_host = {host: [] for host in PUBLISHERS}
    for url, title, published, body, searchable in rows:
        host = publisher_host(url)
        if not host:
            continue
        title_text = brain.search_text(title)
        score = sum(3 if token in title_text else int(token in searchable) for token in tokens)
        if score >= 2:
            article = {"url": url, "title": title, "published_date": published, "text": body}
            by_host[host].append((score, _research_row(article, PUBLISHERS[host])))
    return [row for candidates in by_host.values()
            for _, row in sorted(candidates, key=lambda pair: pair[0], reverse=True)[:2]]


def web_sources(search, query, english_query, seen_urls):
    """Find archived coverage outside RSS and read the original articles."""
    if not query:
        return []
    search_queries = [(query, ("the101.world", "isranews.org"))]
    search_queries.append((english_query or query, ("prachataienglish.com",)))

    def candidates(args):
        text, sites = args
        results = search(text, limit=4, sites=sites, timeout=12)
        return [row["url"] for row in results if publisher_host(row["url"]) in sites]

    with ThreadPoolExecutor(max_workers=3) as pool:
        batches = pool.map(candidates, search_queries)
        urls = list(dict.fromkeys(url for batch in batches for url in batch if brain.url_key(url) not in seen_urls))[:6]
        reports = list(filter(None, pool.map(_read, urls)))
    return [_research_row(article, PUBLISHERS[publisher_host(article["url"])]) for article in reports]


if __name__ == "__main__":
    print(json.dumps(refresh(), ensure_ascii=False))
