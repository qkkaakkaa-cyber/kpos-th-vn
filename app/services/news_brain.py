"""Read-only Thai newsroom pilot, backed by an atomic projection of WordPress."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, time, timedelta, timezone
import math
import os
from pathlib import Path
import re
import sqlite3
import unicodedata
from urllib.parse import urlsplit, urlunsplit

from app.services import news_brain_topics as topics


SCHEMA = """
CREATE TABLE snapshot(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE events(
    id INTEGER PRIMARY KEY, title TEXT NOT NULL, summary TEXT NOT NULL,
    category TEXT NOT NULL, website_state TEXT NOT NULL, merged_into INTEGER,
    first_seen TEXT, last_seen TEXT, source_count INTEGER DEFAULT 0,
    media_count INTEGER, search_text TEXT NOT NULL
);
CREATE TABLE sources(
    id INTEGER PRIMARY KEY, event_id INTEGER REFERENCES events(id), state TEXT NOT NULL,
    title TEXT NOT NULL, title_zh TEXT NOT NULL, outlet TEXT NOT NULL, media_key TEXT NOT NULL,
    lang TEXT NOT NULL, url TEXT NOT NULL, url_key TEXT NOT NULL, image_url TEXT NOT NULL,
    published_at TEXT, first_seen TEXT, body_available INTEGER NOT NULL,
    editorial_score INTEGER, body_hash TEXT, search_text TEXT NOT NULL
);
CREATE TABLE outputs(
    id INTEGER PRIMARY KEY, event_id INTEGER REFERENCES events(id), title TEXT NOT NULL,
    url TEXT NOT NULL, url_key TEXT NOT NULL, published_at TEXT NOT NULL
);
CREATE INDEX sources_event ON sources(event_id, published_at DESC, id DESC);
CREATE INDEX sources_url ON sources(url_key);
CREATE INDEX outputs_event ON outputs(event_id, published_at DESC, id DESC);
CREATE INDEX outputs_url ON outputs(url_key);
CREATE INDEX events_latest ON events(last_seen DESC, id DESC);
""" + topics.TABLES.replace(" IF NOT EXISTS", "")


class Unavailable(Exception):
    pass


def search_text(value):
    return unicodedata.normalize("NFKC", str(value or "")).casefold().strip()


def public_url(value):
    if not isinstance(value, str) or len(value) > 4096 or re.search(r"[\x00-\x20\\]", value):
        return ""
    try:
        url = urlsplit(value)
        if (url.scheme not in {"http", "https"} or not url.hostname or
                url.username is not None or url.password is not None):
            return ""
        return urlunsplit((url.scheme, url.netloc, url.path, url.query, ""))
    except ValueError:
        return ""


def url_key(value):
    clean = public_url(value)
    if not clean:
        return ""
    url = urlsplit(clean)
    host = url.netloc.lower().removeprefix("www.")
    return host + (url.path.rstrip("/") or "/") + (("?" + url.query) if url.query else "")


def timestamp(value):
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return (stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).isoformat(timespec="seconds")
    except (ValueError, OverflowError):
        return None


def configured():
    return os.environ.get("KPOS_WORKSPACE", "") == "th" and bool(os.environ.get("KPOS_BRAIN_SNAPSHOT"))


def browsing_workspace():
    if configured():
        return "th"
    if os.environ.get("KPOS_WORKSPACE") == "vn":
        path = os.environ.get("KPOS_VN_BRAIN_SNAPSHOT")
        if path and Path(path).is_file():
            return "vn"
    return None


def editor_configured():
    workspace = browsing_workspace()
    return workspace == "th" or (workspace == "vn" and os.environ.get("KPOS_VN_BRAIN_EDITOR") == "1")


def open_snapshot(path=None):
    path = path or os.environ.get("KPOS_BRAIN_SNAPSHOT")
    if not path:
        raise Unavailable
    try:
        db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        db.row_factory = sqlite3.Row
        topics.ensure_tables(db, temporary=True)      # snapshots built before topic names existed
        from app.services import news_brain_discovery_web
        news_brain_discovery_web.attach(db)
        return db
    except sqlite3.Error as exc:
        raise Unavailable from exc


def meta(db):
    try:
        values = dict(db.execute("SELECT key, value FROM snapshot"))
    except sqlite3.Error as exc:
        raise Unavailable from exc
    if values.get("schema") != "1":
        raise Unavailable
    values.setdefault("topics", topics.VERSION)
    return values


_LABEL_BREAK = re.compile(r"[，,：:；;。！!？?｜|\s]+")


def _short_label(title):
    title = (title or "").strip()
    speaker, colon, statement = title.replace(":", "：", 1).partition("：")
    if colon and len(speaker) <= 8 and len(statement.strip()) >= 4:
        title = statement.strip()
    clause = next((part for part in _LABEL_BREAK.split(title) if len(part) >= 4), title)
    return clause if len(clause) <= 14 else clause[:13] + "…"


def _event(row):
    result = dict(row)
    result["is_published"] = bool(result["is_published"])
    # topic: Chinese name translated from the Thai keyword chosen in the Thai reports; None while it waits.
    result["topic"] = result.get("topic") or None
    result["topic_native"] = result.get("topic_native") or None
    result["topic_basis"] = result.get("topic_basis") or None
    result["label"] = result["topic"] or "话题待补"
    return result


def _source(row):
    result = dict(row)
    result["body_available"] = bool(result["body_available"])
    return result


_EVENT_FIELDS = """
 e.id,e.title,e.summary,e.category,e.website_state,e.merged_into,e.first_seen,e.last_seen,
 e.source_count,e.media_count,
 EXISTS(SELECT 1 FROM outputs o WHERE o.event_id=e.id) AS is_published,
 (SELECT t.topic_zh FROM event_topics t WHERE t.event_id=e.id) AS topic,
 (SELECT t.topic_th FROM event_topics t WHERE t.event_id=e.id) AS topic_native,
 (SELECT t.basis FROM event_topics t WHERE t.event_id=e.id) AS topic_basis
"""
_SOURCE_FIELDS = """
 id,title,title_zh,outlet,lang,url,image_url,published_at,first_seen,body_available,state
"""


THAI_TIME = timezone(timedelta(hours=7))
RANGES = (1, 3, 7)


def range_start(days, now=None):
    """UTC timestamp of Thai midnight, `days` calendar days back counting today."""
    today = (now or datetime.now(timezone.utc)).astimezone(THAI_TIME).date()
    start = datetime.combine(today, time.min, THAI_TIME) - timedelta(days=days - 1)
    return start.astimezone(timezone.utc).isoformat(timespec="seconds")


def heat_levels(counts):
    """Five display levels for a set of source counts; returns {count: level}.

    Log scale, so 79 and 41 stay apart from 5 and 2. One runaway event (more than
    three times the runner-up) is measured against the runner-up, so it cannot
    flatten everything else. Level 5 is reserved for the leader.
    """
    ordered = sorted((int(n) for n in counts if n and n > 0), reverse=True)
    if not ordered:
        return {}
    lead = ordered[0]
    reference = ordered[1] if len(ordered) > 1 and lead > 3 * ordered[1] else lead
    scale = math.log2(1 + max(16, reference))
    levels = {}
    for n in set(ordered):
        share = min(1.0, math.log2(1 + n) / scale)
        if n == lead and n >= 8 and share >= 0.85:
            levels[n] = 5
        else:
            levels[n] = 4 if share >= 0.85 else 3 if share >= 0.6 else 2 if share >= 0.4 else 1
    return levels


_RANGE_COUNTS = """
SELECT event_id, COUNT(*) n, MAX(first_seen) hi
FROM (
    SELECT event_id, MIN(first_seen) first_seen
    FROM sources
    WHERE event_id IS NOT NULL AND state<>'filtered' AND url_key<>''
    GROUP BY event_id, url_key
    HAVING MIN(first_seen)>=?
)
GROUP BY event_id
"""


def events_in_range(db, *, days, limit=30, offset=0, now=None):
    """Events with reports first seen in the range, hottest first.

    source_count is the number of distinct report links first seen inside the range;
    total_count is everything this snapshot holds for the event.
    """
    start = range_start(days, now)
    visible = ("e.merged_into IS NULL AND (r.n>0 OR EXISTS(SELECT 1 FROM outputs o "
               "WHERE o.event_id=e.id AND o.published_at>=?))")
    levels = heat_levels(row[0] for row in db.execute(
        f"WITH r AS ({_RANGE_COUNTS}) SELECT r.n FROM events e JOIN r ON r.event_id=e.id "
        "WHERE e.merged_into IS NULL", (start,)))
    rows = db.execute(
        f"WITH r AS ({_RANGE_COUNTS}) SELECT {_EVENT_FIELDS}, COALESCE(r.n,0) AS range_count, "
        "COALESCE(r.hi,e.last_seen) AS range_latest FROM events e LEFT JOIN r ON r.event_id=e.id "
        f"WHERE {visible} ORDER BY range_count DESC, range_latest DESC, e.id DESC LIMIT ? OFFSET ?",
        (start, start, limit + 1, offset)).fetchall()
    result = []
    for row in rows:
        item = _event(row)
        count = item.pop("range_count")
        item["total_count"] = item["source_count"]
        item["source_count"] = count
        item["last_seen"] = item.pop("range_latest")
        item["heat"] = levels.get(count, 1)
        result.append(item)
    return result


def events(db, *, q="", link="", limit=30, offset=0, category=""):
    q = search_text(q)
    key = url_key(link)
    where = ["e.merged_into IS NULL", "(e.source_count > 0 OR EXISTS(SELECT 1 FROM outputs o WHERE o.event_id=e.id))"]
    args = []
    if category:
        where.append("e.category=?")
        args.append(category)
    if link:
        if not key:
            raise ValueError("请输入有效的新闻链接。")
        where.append("(EXISTS(SELECT 1 FROM sources s WHERE s.event_id=e.id AND s.url_key=?) "
                     "OR EXISTS(SELECT 1 FROM outputs o WHERE o.event_id=e.id AND o.url_key=?))")
        args.extend([key, key])
    if q:
        where.append("(instr(e.search_text,?)>0 OR EXISTS(SELECT 1 FROM sources s "
                     "WHERE s.event_id=e.id AND instr(s.search_text,?)>0))")
        args.extend([q, q])
    rows = db.execute(f"SELECT {_EVENT_FIELDS} FROM events e WHERE {' AND '.join(where)} "
                      "ORDER BY e.last_seen DESC, e.id DESC LIMIT ? OFFSET ?", (*args, limit + 1, offset)).fetchall()
    return [_event(row) for row in rows]


def event(db, event_id):
    row = db.execute(f"SELECT {_EVENT_FIELDS} FROM events e WHERE e.id=?", (event_id,)).fetchone()
    if row is None:
        return None
    result = _event(row)
    result["outputs"] = [dict(out) for out in db.execute(
        "SELECT id,title,url,published_at FROM outputs WHERE event_id=? ORDER BY published_at DESC,id DESC LIMIT 50",
        (event_id,))]
    return result


def sources(db, event_id, *, limit=30, offset=0):
    return [_source(row) for row in db.execute(f"SELECT {_SOURCE_FIELDS} FROM sources WHERE event_id=? "
                                            "ORDER BY published_at DESC,id DESC LIMIT ? OFFSET ?",
                                            (event_id, limit + 1, offset))]


def exact_article_sources(url, *, limit=4):
    """Return sources only when an exact article URL identifies a single event."""
    if not configured() or not url_key(url):
        return []

    def query(db):
        matches = events(db, link=url, limit=1)
        if len(matches) != 1:
            return []
        rows = db.execute(
            f"SELECT {_SOURCE_FIELDS} FROM sources WHERE event_id=? AND url_key<>? "
            "AND state NOT IN ('filtered','facebook_lead','facebook_post') "
            "AND url_key NOT LIKE 'facebook.com/%' AND url_key NOT LIKE '%.facebook.com/%' "
            "AND url_key NOT LIKE 'fb.watch/%' ORDER BY published_at DESC,id DESC LIMIT ?",
            (matches[0]["id"], url_key(url), limit),
        )
        return [_source(row) for row in rows]

    try:
        rows, _ = read(query)
        return rows
    except Unavailable:
        return []


def article_reference(url):
    """Find a collected copy of the link, not a fuzzy title or topic match."""
    key = url_key(url)
    if not key or not configured():
        return None

    def query(db):
        row = db.execute(
            f"SELECT {_SOURCE_FIELDS},event_id FROM sources WHERE url_key=? "
            "AND state NOT IN ('filtered','facebook_lead') ORDER BY body_available DESC,id DESC LIMIT 1",
            (key,),
        ).fetchone()
        if row is None:
            return None
        source = _source(row)
        event_id = source.pop("event_id")
        source["event_id"] = event_id
        source["event_summary"] = ""
        if event_id is not None:
            event = db.execute("SELECT summary FROM events WHERE id=?", (event_id,)).fetchone()
            source["event_summary"] = event["summary"] if event else ""
        return source

    try:
        return read(query)[0]
    except Unavailable:
        return None


def unassigned(db, *, q="", link="", limit=10, monitored_only=False):
    if not q and not link:
        return []
    if link:
        clause, term = "url_key=?", url_key(link)
        if not term:
            raise ValueError("请输入有效的新闻链接。")
    else:
        clause, term = "instr(search_text,?)>0", search_text(q)
    monitored = "state='facebook_lead' AND editorial_score IS NOT NULL"
    scope = f" AND {monitored}" if monitored_only else ""
    order = f"CASE WHEN {monitored} THEN editorial_score END DESC,first_seen DESC,id DESC"
    return [_source(row) for row in db.execute(f"SELECT {_SOURCE_FIELDS} FROM sources WHERE event_id IS NULL AND state<>'filtered' "
                                            f"AND {clause}{scope} ORDER BY {order} LIMIT ?", (term, limit))]


def discover(db, terms, *, required_groups=()):
    terms = list(dict.fromkeys(search_text(t) for t in terms if 2 <= len(t.strip()) <= 65))[:32]
    if not terms:
        return {"events": [], "reports": []}
    required = [list(dict.fromkeys(search_text(t) for t in group if isinstance(t, str) and 2 <= len(t.strip()) <= 65))[:12]
                for group in required_groups[:4]]
    required = [group for group in required if group]
    def ranked(fields, table, where, limit, order="matches DESC,id DESC"):
        score = "+".join("CASE WHEN instr(search_text,?)>0 THEN 1 ELSE 0 END" for _ in terms)
        constraints = "".join(" AND (" + " OR ".join("instr(search_text,?)>0" for _ in group) + ")" for group in required)
        return db.execute(f"SELECT * FROM (SELECT {fields},({score}) AS matches FROM {table} WHERE {where}{constraints}) "
                          f"WHERE matches>0 ORDER BY {order} LIMIT ?",
                          (*terms, *(term for group in required for term in group), limit)).fetchall()
    # Rank monitored Facebook pages before the result limit, including when many ordinary reports match.
    listed = "state IN ('facebook_post','facebook_lead') AND editorial_score IS NOT NULL"
    order = f"CASE WHEN {listed} THEN 0 ELSE 1 END,matches DESC,CASE WHEN {listed} THEN editorial_score END DESC,id DESC"
    reports = [_source(row) for row in ranked(_SOURCE_FIELDS + ",editorial_score", "sources", "state<>'filtered'", 18, order)]
    for item in reports:
        item["facebook"] = is_facebook(item["url"])
        item.pop("editorial_score", None)
    return {
        "events": [_event(row) for row in ranked(_EVENT_FIELDS, "events e", "merged_into IS NULL AND source_count>0", 8)],
        "reports": reports,
    }


def is_facebook(url):
    host = (urlsplit(url or "").hostname or "").lower()
    return host == "fb.watch" or host == "facebook.com" or host.endswith(".facebook.com")


def sources_by_ids(db, ids):
    """The chosen reports, in the order given. Filtered and unknown ids are dropped."""
    ids = list(dict.fromkeys(int(i) for i in ids))[:12]
    if not ids:
        return []
    marks = ",".join("?" for _ in ids)
    rows = {row["id"]: _source(row) for row in db.execute(
        f"SELECT {_SOURCE_FIELDS} FROM sources WHERE id IN ({marks}) AND state NOT IN ('filtered','facebook_lead')", ids)}
    return [rows[i] for i in ids if i in rows]


def read(fn, *args, **kwargs):
    vietnam = os.environ.get("KPOS_WORKSPACE") == "vn"
    path = os.environ.get("KPOS_VN_BRAIN_SNAPSHOT") if vietnam else None
    if vietnam and not path:
        raise Unavailable
    with closing(open_snapshot(path)) as db:
        metadata = meta(db)
        if vietnam and metadata.get("site") != "https://yuenan.com":
            raise Unavailable
        return fn(db, *args, **kwargs), metadata
