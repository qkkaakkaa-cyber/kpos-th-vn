"""Import recent reports from Police News Varieties' public RSS feed."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from app.services import news_brain as brain


PUBLISHER = "Police News Varieties"
HOST = "policenewsvarieties.com"
FEED = f"https://{HOST}/feed/"
MAX_BYTES = 2 * 1024 * 1024


def _publisher_url(value):
    url = brain.public_url(value)
    parts = urlsplit(url)
    return url if parts.scheme == "https" and parts.netloc in {HOST, f"www.{HOST}"} else ""


def _reports(payload, now):
    if len(payload) > MAX_BYTES or b"<!doctype" in payload.lower():
        raise ValueError("Unexpected RSS document")
    channel = ElementTree.fromstring(payload).find("channel")
    if channel is None or not _publisher_url(channel.findtext("link")):
        raise ValueError("Unexpected RSS publisher")
    reports = []
    for item in channel.findall("item"):
        url = _publisher_url(item.findtext("link"))
        title = " ".join((item.findtext("title") or "").split())[:400]
        try:
            published = parsedate_to_datetime(item.findtext("pubDate") or "")
        except (ValueError, TypeError, OverflowError):
            continue
        if not url or not title or not published.tzinfo:
            continue
        if now - timedelta(days=7) <= published <= now + timedelta(minutes=5):
            reports.append((url, title, published.astimezone(timezone.utc).isoformat(timespec="seconds")))
    return reports


def merge(snapshot, cache):
    """Refresh the feed and merge it into the staging database before publication."""
    now = datetime.now(timezone.utc)
    try:
        request = Request(FEED, headers={"User-Agent": "KPOS-NewsBrain/1.0", "Accept": "application/rss+xml"})
        with urlopen(request, timeout=10) as response:
            if not _publisher_url(response.geturl()):
                raise ValueError("Unexpected RSS destination")
            payload = response.read(MAX_BYTES + 1)
        reports = _reports(payload, now)
    except (OSError, ValueError, ElementTree.ParseError) as exc:
        print(f"{PUBLISHER} RSS unavailable ({type(exc).__name__}); trying cached feed")
        try:
            reports = _reports(cache.read_bytes(), now)
        except (OSError, ValueError, ElementTree.ParseError):
            return 0
    else:
        with NamedTemporaryFile(dir=cache.parent, delete=False) as temp:
            staged = Path(temp.name)
            try:
                temp.write(payload)
                temp.close()
                staged.replace(cache)
            finally:
                staged.unlink(missing_ok=True)

    added = 0
    with closing(sqlite3.connect(snapshot)) as db, db:
        for url, title, published in reports:
            key = brain.url_key(url)
            if db.execute("SELECT 1 FROM sources WHERE url_key=?", (key,)).fetchone():
                continue
            identity = -1 - int(hashlib.sha256(key.encode()).hexdigest()[:13], 16)
            db.execute(
                """INSERT INTO sources (
                    id, event_id, state, title, title_zh, outlet, media_key, lang, url, url_key,
                    image_url, published_at, first_seen, body_available, editorial_score, body_hash, search_text
                ) VALUES (?, NULL, 'inbox', ?, '', ?, ?, 'th', ?, ?, '', ?, ?, 0, NULL, NULL, ?)""",
                (identity, title, PUBLISHER, HOST, url, key, published, published,
                 brain.search_text(f"{title} {PUBLISHER} {HOST}")),
            )
            added += 1
    print(f"{PUBLISHER} RSS reports={len(reports)} added={added}")
    return added
