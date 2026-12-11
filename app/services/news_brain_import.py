"""Build a Thai KPOS pilot snapshot from WordPress SQLite without writing to WordPress.

Usage: python -m app.services.news_brain_import WORDPRESS.sqlite SNAPSHOT.sqlite
       --day YYYY-MM-DD --site https://thais.com [--archive ARCHIVE.jsonl]
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from html import unescape
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from app.services import news_brain as brain, news_brain_topics as topics


THAI_TIME = ZoneInfo("Asia/Bangkok")
SOURCE_FIELDS = (
    "url", "publisher", "media", "language", "published", "seen", "state",
    "title_zh", "summary_zh", "image_url", "importance", "body_hash",
    "body_feed_hash", "fingerprint", "body", "title_native",
)


def _plain(value):
    return unescape(re.sub(r"<[^>]+>", " ", value or "")).strip()


def _int(value):
    return int(value) if re.fullmatch(r"[0-9]{1,12}", str(value)) else None


def _meta(db, table, id_column, ids, keys):
    out = defaultdict(dict)
    keys = tuple(keys)
    for start in range(0, len(ids), 500):
        batch = ids[start:start + 500]
        for row in db.execute(
                f"SELECT {id_column},meta_key,meta_value FROM {table} "
                f"WHERE {id_column} IN ({','.join('?' for _ in batch)}) "
                f"AND meta_key IN ({','.join('?' for _ in keys)}) ORDER BY meta_id",
                (*batch, *keys)):
            out[row[0]].setdefault(row[1], row[2])
    return out


def _terms(db, prefix, ids):
    out = defaultdict(set)
    for start in range(0, len(ids), 500):
        batch = ids[start:start + 500]
        for row in db.execute(
                f"SELECT r.object_id,t.term_id FROM {prefix}term_relationships r "
                f"JOIN {prefix}term_taxonomy t ON t.term_taxonomy_id=r.term_taxonomy_id "
                f"WHERE t.taxonomy='special' AND r.object_id IN ({','.join('?' for _ in batch)})", batch):
            out[row[0]].add(row[1])
    return out


def _canonical_event(links, valid, raw):
    current = raw
    seen = set()
    while current in valid and current not in seen:
        nxt = links.get(current)
        if not nxt:
            return current
        seen.add(current)
        current = nxt
    return None


def _source_rows(db, prefix, start, end):
    # Restrict indexed wp_posts first; the engine sets _tne_seen when it inserts a report.
    # Filter by _tne_seen in Python so offset timestamps are interpreted correctly.
    buffer = timedelta(days=1)
    start_db = (start - buffer).strftime("%Y-%m-%d %H:%M:%S")
    end_db = (end + buffer).strftime("%Y-%m-%d %H:%M:%S")
    return db.execute(f"SELECT ID,post_title,post_content FROM {prefix}posts "
                      "WHERE post_type='tn_source_report' AND post_status='private' "
                      "AND post_date_gmt>=? AND post_date_gmt<? ORDER BY ID", (start_db, end_db)).fetchall()


def _wordpress(db, output, day, prefix, site, days, archive=None, include_body=False, topic_store=None):
    if not re.fullmatch(r"[A-Za-z0-9_]+", prefix):
        raise ValueError("Invalid WordPress table prefix")
    origin = urlsplit(brain.public_url(site))
    if (not origin.hostname or origin.scheme != "https" or origin.query or
            origin.path not in ("", "/")):
        raise ValueError("Use an HTTPS site origin for public article links")
    site = f"https://{origin.netloc}"
    day_start = datetime.combine(day, time.min, THAI_TIME).astimezone(timezone.utc)
    start = day_start - timedelta(days=days - 1)
    end = day_start + timedelta(days=1)
    source_rows = _source_rows(db, prefix, start, end)
    source_meta = _meta(db, prefix + "postmeta", "post_id", [r[0] for r in source_rows],
                        ("_tne_" + key for key in SOURCE_FIELDS))
    output_rows = db.execute(f"SELECT ID,post_title,post_date_gmt FROM {prefix}posts "
                             "WHERE post_type='post' AND post_status='publish' "
                             "AND post_date_gmt>=? AND post_date_gmt<? ORDER BY ID",
                             (start.strftime("%Y-%m-%d %H:%M:%S"),
                              end.strftime("%Y-%m-%d %H:%M:%S"))).fetchall()
    post_meta = _meta(db, prefix + "postmeta", "post_id", [r[0] for r in output_rows],
                      ("_tne_event_id",))
    membership = _terms(db, prefix, [r[0] for r in source_rows])
    terms = db.execute(f"SELECT t.term_id,t.name,x.description FROM {prefix}terms t "
                       f"JOIN {prefix}term_taxonomy x ON x.term_id=t.term_id "
                       "WHERE x.taxonomy='special' ORDER BY t.term_id").fetchall()
    term_ids = {r[0] for r in terms}
    term_meta = _meta(db, prefix + "termmeta", "term_id", sorted(term_ids),
                      ("_tne_category_slug", "_tn_event_category", "_tne_status", "_tne_duplicate_event_of"))
    aliases = {term: _int(m.get("_tne_duplicate_event_of")) for term, m in term_meta.items()}
    summary = Counter()
    states = Counter()
    for term, title, description in terms:
        m = term_meta[term]
        into = _canonical_event(aliases, term_ids, term) if aliases.get(term) else None
        if aliases.get(term) and not into:
            summary["invalid_event_alias"] += 1
            continue
        output.execute("INSERT INTO events(id,title,summary,category,website_state,merged_into,search_text) "
                       "VALUES(?,?,?,?,?,?,?)",
                       (term, _plain(title), _plain(description),
                        m.get("_tne_category_slug") or m.get("_tn_event_category") or "",
                        m.get("_tne_status") or "", into, brain.search_text(title + " " + description)))
    from_day, to_day = day_start.isoformat(), end.isoformat()
    from_window = start.isoformat()
    for src, headline, description in source_rows:
        m = source_meta[src]
        def value(key):
            return m.get("_tne_" + key) or ""
        seen = brain.timestamp(value("seen"))
        if not seen:
            summary["missing_first_seen_in_candidate_window"] += 1
            continue
        if not from_window <= seen < to_day:
            continue
        current_day = seen >= from_day
        if current_day:
            summary["reports"] += 1
            states[value("state") or "inbox"] += 1
        event_candidates = {_canonical_event(aliases, term_ids, e) for e in membership[src]} - {None}
        state = value("state") or "inbox"
        event_id = next(iter(event_candidates)) if len(event_candidates) == 1 and state != "filtered" else None
        if current_day:
            summary["assigned_reports"] += event_id is not None
            summary["ambiguous_reports"] += len(event_candidates) > 1
        url = brain.public_url(value("url"))
        if not url:
            if current_day:
                summary["invalid_source_url"] += 1
            continue
        body = value("body")
        fresh_body = bool(body and value("body_feed_hash") and
                          value("body_feed_hash") == value("fingerprint"))
        title, translated = _plain(headline), _plain(value("title_zh"))
        published_at = brain.timestamp(value("published"))
        image_url = brain.public_url(value("image_url"))
        output.execute("INSERT INTO sources VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (src, event_id, state, title, translated, _plain(value("publisher")),
                        value("media"), value("language"), url, brain.url_key(url), image_url,
                        published_at, seen, fresh_body, _int(value("importance")),
                        value("body_hash") if fresh_body and len(body) >= 100 else None,
                        brain.search_text(" ".join((title, translated, _plain(description), _plain(value("summary_zh")))))))
        native = _plain(value("title_native"))
        if topics.is_thai(native):
            # The Thai headline the upstream triage wrote; evidence for the event's Thai topic keyword.
            output.execute("INSERT INTO source_native VALUES(?,?)", (src, native[:600]))
        if current_day:
            summary["usable_reports"] += 1
            summary["reports_with_current_body"] += fresh_body
            if archive:
                item = {"type": "source", "id": src, "event_id": event_id, "state": state,
                        "title": title, "title_zh": translated, "outlet": _plain(value("publisher")),
                        "lang": value("language"), "url": url, "published_at": published_at,
                        "first_seen": seen, "image_url": image_url, "body_available": fresh_body}
                if include_body and fresh_body:
                    item["body"] = body
                print(json.dumps(item, ensure_ascii=False), file=archive)
    for post, title, publish_time in output_rows:
        published = brain.timestamp(publish_time)
        if not published:
            continue
        raw = _int(post_meta[post].get("_tne_event_id"))
        event_id = _canonical_event(aliases, term_ids, raw)
        url = f"{site}/news-{post}/"
        output.execute("INSERT INTO outputs VALUES(?,?,?,?,?,?)",
                       (post, event_id, _plain(title), url, brain.url_key(url), published))
        if published >= from_day:
            summary["published"] += 1
            summary["published_with_event"] += event_id is not None
            if archive:
                print(json.dumps({"type": "publication", "id": post, "event_id": event_id,
                                  "title": _plain(title), "url": url, "published_at": published},
                                 ensure_ascii=False), file=archive)
    # Only show media counts where we have source text to deduplicate. A lack
    # of data is unknown. This is coverage in this snapshot, not the site-wide count.
    previous = None
    keys = set()
    hashes = set()
    for event_id, outlet, digest in output.execute(
            "SELECT event_id,media_key,body_hash FROM sources WHERE event_id IS NOT NULL "
            "AND state='published' AND media_key<>'' AND body_hash IS NOT NULL "
            "ORDER BY event_id,published_at IS NULL,published_at,id"):
        if previous is not None and previous != event_id:
            output.execute("UPDATE events SET media_count=? WHERE id=?", (len(keys), previous))
            keys, hashes = set(), set()
        if digest not in hashes:
            keys.add(outlet)
            hashes.add(digest)
        previous = event_id
    if previous is not None:
        output.execute("UPDATE events SET media_count=? WHERE id=?", (len(keys), previous))
    output.execute("""WITH grouped AS (
        SELECT event_id,COUNT(DISTINCT url_key) n, MIN(first_seen) lo, MAX(first_seen) hi FROM sources
        WHERE event_id IS NOT NULL GROUP BY event_id
        ) UPDATE events SET source_count=g.n, first_seen=g.lo, last_seen=g.hi
        FROM grouped g WHERE g.event_id=events.id""")
    output.execute("""UPDATE events SET last_seen=COALESCE(last_seen,
        (SELECT MAX(published_at) FROM outputs WHERE event_id=events.id))""")
    snapshot = {"schema": "1", "site": site, "coverage": "wordpress_media_only", "day": day.isoformat(),
                "window_start": from_window, "window_end": to_day,
                "built_at": datetime.now(timezone.utc).isoformat()}
    output.executemany("INSERT INTO snapshot VALUES(?,?)", snapshot.items())
    # Names already decided are reused as they are; new events wait for `news_brain_topics name`.
    summary["topics_written"] = topics.write_topics(output, topics.load_store(topic_store))
    summary["thai_headlines"] = output.execute("SELECT COUNT(*) FROM source_native").fetchone()[0]
    snapshot["topics"] = topics.VERSION
    summary["visible_events"] = output.execute(
        "SELECT COUNT(*) FROM events e WHERE e.merged_into IS NULL AND "
        "(source_count>0 OR EXISTS(SELECT 1 FROM outputs o WHERE o.event_id=e.id))").fetchone()[0]
    return {**snapshot, **summary, "report_states": dict(states)}


def _temporary(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix="." + path.name + "-")
    os.close(fd)
    return Path(name)


def build(database, destination, *, day, site, prefix="wp_", days=7, archive=None,
          include_body=False, offline=False, topics=None):
    database, destination = Path(database).resolve(), Path(destination).resolve()
    archive = Path(archive).resolve() if archive else None
    if not database.is_file() or destination == database or (archive and archive in {database, destination}):
        raise ValueError("Use distinct input, snapshot, and archive files")
    if not 1 <= days <= 14 or (include_body and archive is None):
        raise ValueError("Use a 1–14 day window; raw bodies require an explicit private archive")
    tmp = _temporary(destination)
    archive_tmp = None
    try:
        archive_tmp = _temporary(archive) if archive else None
        from contextlib import nullcontext
        with (closing(sqlite3.connect(database.as_uri() + "?mode=ro" + ("&immutable=1" if offline else ""),
                                       uri=True, timeout=3)) as source,
              closing(sqlite3.connect(tmp)) as output,
              archive_tmp.open("w", encoding="utf-8") if archive_tmp else nullcontext() as stream):
            source.execute("PRAGMA query_only=ON")
            source.execute("BEGIN")
            output.execute("PRAGMA foreign_keys=ON")
            output.executescript(brain.SCHEMA)
            result = _wordpress(source, output, day, prefix, site, days, stream, include_body, topics)
            if not result.get("reports"):
                raise ValueError("No reports with a collection time in this Bangkok day; snapshot left unchanged")
            output.commit()
        if archive_tmp:
            os.replace(archive_tmp, archive)
        os.replace(tmp, destination)
        return result
    finally:
        tmp.unlink(missing_ok=True)
        if archive_tmp:
            archive_tmp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database")
    parser.add_argument("destination")
    parser.add_argument("--day", type=date.fromisoformat, required=True, help="Bangkok calendar day")
    parser.add_argument("--site", required=True)
    parser.add_argument("--prefix", default="wp_")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--archive")
    parser.add_argument("--include-body", action="store_true")
    parser.add_argument("--offline", action="store_true", help="Immutable backup only; never use for a live database")
    parser.add_argument("--topics", help="JSON store of topic names kept across rebuilds (see news_brain_topics)")
    options = vars(parser.parse_args())
    print(json.dumps(build(**options), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
