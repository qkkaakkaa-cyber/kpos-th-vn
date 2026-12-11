"""Collect the monitored Facebook Pages' posts through the official Graph API.

Writes the same state file as the browser collector, so `news_brain_facebook merge`
puts the posts into the News Brain snapshot unchanged. The Thai text, the Page and
the post time are kept as Facebook gave them. Search runs on that index; the Graph
API has no keyword search across Facebook and none is attempted.

    python -m app.services.news_brain_facebook_graph resolve PAGES.txt MAP.json
    python -m app.services.news_brain_facebook_graph collect STATE.sqlite PAGES.txt MAP.json
    python -m app.services.news_brain_facebook_graph status  STATE.sqlite

MAP.json is {"<page link path>": {"id": "<Page id>", "name": "…"}}. Only Pages with an
id are read. Off unless KPOS_META_READ=1 and a read token file are configured.
"""

from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
from urllib.parse import urlsplit

from app.services import meta_graph as meta, news_brain_facebook as browser


COLUMNS = {"link": "TEXT", "text": "TEXT", "post_id": "TEXT", "via": "TEXT"}
KEEP_DAYS = 7


def load_pages(pages_file):
    """[{"group", "starred", "url", "key"}] from the shared list (group | ★ | link)."""
    pages = []
    for line in Path(pages_file).read_text(encoding="utf-8").splitlines():
        parts = [part.strip() for part in line.split("|")]
        if len(parts) != 3 or line.lstrip().startswith("#"):
            continue
        url = urlsplit(parts[2])
        if url.scheme != "https" or url.netloc.lower() != "www.facebook.com":
            continue
        key = url.path.strip("/") + (("?" + url.query) if url.query else "")
        if key:
            pages.append({"group": parts[0], "starred": parts[1] == "★", "url": parts[2], "key": key})
    return sorted(pages, key=lambda page: not page["starred"])


def load_map(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {key: value for key, value in data.items()
            if isinstance(value, dict) and str(value.get("id") or "").isdigit()} if isinstance(data, dict) else {}


def _save_map(path, mapping):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix="." + path.name + "-")
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        json.dump(mapping, out, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(temporary, path)


def resolve(pages_file, map_path, graph=None):
    """Look up the Page id for every listed Page that has none yet. Stops at the first refusal."""
    graph = graph or meta.reader()
    mapping = load_map(map_path)
    report = {"known": len(mapping), "added": 0, "failed": [], "stopped": ""}
    for page in load_pages(pages_file):
        if page["key"] in mapping:
            continue
        name = page["key"].split("?id=")[-1] if page["key"].startswith("profile.php") else page["key"].split("/")[-1]
        try:
            found, title = graph.page_identity(name)
        except meta.MetaError as exc:
            if exc.kind in ("token", "permission", "rate"):
                report["stopped"] = str(exc)
                break
            report["failed"].append(page["key"])
            continue
        if found.isdigit():
            mapping[page["key"]] = {"id": found, "name": title}
            report["added"] += 1
        else:
            report["failed"].append(page["key"])
    _save_map(map_path, mapping)
    return report


def _article_link(post):
    """The outside page a post shares, if any."""
    for item in ((post.get("attachments") or {}).get("data") or []):
        for field in ("unshimmed_url", "url"):
            link = str(item.get(field) or "")
            host = (urlsplit(link).hostname or "").lower()
            if link.startswith("http") and host and not host.endswith(("facebook.com", "fb.watch", "fb.com", "fbcdn.net")):
                return link
    return ""


PAGE_TABLE = """
CREATE TABLE IF NOT EXISTS posts(
    url TEXT PRIMARY KEY, page TEXT NOT NULL, outlet TEXT NOT NULL,
    title TEXT NOT NULL, published_at TEXT, first_seen TEXT NOT NULL
);
-- One row per listed Page, in list order: what the API said last time, and when it last worked.
CREATE TABLE IF NOT EXISTS graph_pages(
    page TEXT PRIMARY KEY, status TEXT NOT NULL, checked_at TEXT NOT NULL,
    last_ok TEXT, position INTEGER, grp TEXT, detail TEXT
);
"""
STATUS_TEXT = {"ok": "可读", "no_permission": "待授权", "no_page_id": "缺主页 ID（待授权后查询）", "error": "读取出错",
               "pending": "等待轮采",
               "own": "本社主页（自测，不作新闻来源）"}
RETRY_DENIED = timedelta(hours=24)       # ask again about a refused Page once a day, not every round


def _open(state):
    db = sqlite3.connect(state)
    db.executescript(PAGE_TABLE)
    for table, columns in (("posts", COLUMNS), ("graph_pages", {"last_ok": "TEXT", "position": "INTEGER", "grp": "TEXT", "detail": "TEXT"})):
        have = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
        for column, kind in columns.items():
            if column not in have:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
    return db


def _mark(db, page, status, now, position=None, group="", detail="", ok=False):
    db.execute("""INSERT INTO graph_pages(page,status,checked_at,last_ok,position,grp,detail) VALUES(?,?,?,?,?,?,?)
                  ON CONFLICT(page) DO UPDATE SET status=excluded.status, checked_at=excluded.checked_at,
                      last_ok=COALESCE(excluded.last_ok, graph_pages.last_ok), position=excluded.position,
                      grp=excluded.grp, detail=excluded.detail""",
               (page, status, now.isoformat(), now.isoformat() if ok else None, position, group, detail))


def _store_posts(db, page_url, outlet, rows, now, via, report):
    for post in rows:
        text = str(post.get("message") or "").strip()
        published = browser.stamp(post.get("created_time"))
        url = browser.permalink(str(post.get("permalink_url") or ""))
        if (post.get("is_published") is False or len(" ".join(text.split())) < 20 or not url or published is None
                or not now - timedelta(days=KEEP_DAYS) <= published <= now + timedelta(minutes=5)):
            report["skipped"] += 1
            continue
        db.execute("""
            INSERT INTO posts(url,page,outlet,title,published_at,first_seen,link,text,post_id,via)
            VALUES(?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(url) DO UPDATE SET outlet=excluded.outlet, title=excluded.title, text=excluded.text,
                published_at=excluded.published_at, link=excluded.link, post_id=excluded.post_id, via=excluded.via
        """, (url, page_url, outlet[:160], " ".join(text.split())[:400], published.isoformat(), now.isoformat(),
              _article_link(post), text[:4000], str(post.get("id") or ""), via))
        report["posts"] += 1


def collect(state, pages_file, map_path, graph=None, now=None):
    """Read the newsroom's page list in its own order and store recent posts. Returns counts and every unread Page.

    Being switched on does not mean Meta has granted access: each Page is tried and the answer is recorded.
    A Page that was refused is asked again once a day. Nothing is reported as collected unless it was read.
    """
    if graph is None:
        if not meta.read_enabled():
            return {"enabled": False}
        graph = meta.reader()
    now = (now or datetime.now(timezone.utc)).replace(microsecond=0)
    mapping, pages = load_map(map_path), load_pages(pages_file)
    report = {"enabled": True, "pages": len(pages), "read": 0, "posts": 0, "skipped": 0, "stopped": "",
              "no_permission": [], "no_page_id": [], "error": [], "deferred": [], "own_page": ""}
    rotate = os.environ.get("FACEBOOK_ROTATE_PER_CYCLE", "10")
    rotate = min(int(rotate), len(pages)) if rotate.isascii() and rotate.isdecimal() and len(rotate) <= 3 else 10
    with closing(_open(state)) as db:
        earlier = {row[0]: (row[1], row[2]) for row in db.execute("SELECT page, status, checked_at FROM graph_pages")}
        def due(page):
            state, checked = earlier.get(page["url"], ("", ""))
            stamp = browser.stamp(checked)
            return state != "no_permission" or stamp is None or now - stamp >= RETRY_DENIED

        rotation = sorted((page for page in pages if not page["starred"] and page["key"] in mapping
                           and str(mapping[page["key"]]["id"]) != meta.own_page() and due(page)),
                          key=lambda page: earlier.get(page["url"], ("", ""))[1])
        selected = {page["url"] for page in rotation[:rotate]}
        for position, page in enumerate(pages):
            known = mapping.get(page["key"])
            if not known:
                _mark(db, page["url"], "no_page_id", now, position, page["group"])
                report["no_page_id"].append(page["key"])
                continue
            if str(known["id"]) == meta.own_page():
                continue                                   # our own Page is handled below, never as a news source
            if not due(page):
                db.execute("UPDATE graph_pages SET position=?, grp=? WHERE page=?", (position, page["group"], page["url"]))
                report["no_permission"].append(page["key"])
                continue
            if not page["starred"] and page["url"] not in selected:
                db.execute("""INSERT INTO graph_pages(page,status,checked_at,position,grp) VALUES(?,'pending','',?,?)
                              ON CONFLICT(page) DO UPDATE SET position=excluded.position, grp=excluded.grp""",
                           (page["url"], position, page["group"]))
                report["deferred"].append(page["key"])
                continue
            latest = db.execute("SELECT MAX(published_at) FROM posts WHERE page=? AND via='graph'", (page["url"],)).fetchone()[0]
            since = max(browser.stamp(latest) or now - timedelta(days=3), now - timedelta(days=3))
            try:
                rows = graph.page_posts(known["id"], since=since.timestamp())
            except meta.MetaError as exc:
                if exc.kind in ("token", "rate"):
                    report["stopped"] = str(exc)          # the whole round is refused; the rest keep their last status
                    break
                status = "no_permission" if exc.kind == "permission" else "error"
                _mark(db, page["url"], status, now, position, page["group"], detail=f"code {exc.code}" if exc.code else "")
                report[status].append(page["key"])
                continue
            report["read"] += 1
            _mark(db, page["url"], "ok", now, position, page["group"], ok=True)
            _store_posts(db, page["url"], str(known.get("name") or page["key"]), rows, now, "graph", report)
            db.commit()
        own, link = meta.own_page(), os.environ.get("KPOS_META_PAGE_URL", "").strip()
        if own and not report["stopped"]:
            # Self-test on the one Page we are certainly allowed to read. Stored apart; never merged as a lead.
            link = link or f"https://www.facebook.com/{own}"
            try:
                rows = graph.page_posts(own, since=(now - timedelta(days=3)).timestamp())
                _mark(db, link, "own", now, None, "本社", ok=True)
                _store_posts(db, link, "本社主页", rows, now, "graph-own", report)
                report["own_page"] = "ok"
            except meta.MetaError as exc:
                _mark(db, link, "no_permission" if exc.kind in ("permission", "token") else "error", now, None, "本社",
                      detail=f"code {exc.code}" if exc.code else "")
                report["own_page"] = str(exc)
        db.execute("DELETE FROM posts WHERE first_seen<?", ((now - timedelta(days=KEEP_DAYS)).isoformat(),))
        db.commit()
    return report


def status(state):
    """Every listed Page in list order: readable or waiting, and when it last worked."""
    with closing(_open(state)) as db:
        rows = db.execute("SELECT page, status, checked_at, last_ok, position, grp, detail FROM graph_pages "
                          "ORDER BY position IS NULL, position").fetchall()
    return [{"page": page, "group": group or "", "status": STATUS_TEXT.get(code, code), "code": code,
             "last_ok": last_ok, "checked_at": checked, "detail": detail or ""}
            for page, code, checked, last_ok, _, group, detail in rows]


def priority_posts(db, terms, limit=12):
    """Posts of the listed Pages that match any term, in list order, newest first within a Page.

    For the deep query: these go ahead of ordinary sources and are then checked like any other source.
    `db` is a News Brain snapshot.
    """
    from app.services import news_brain as brain

    terms = [brain.search_text(term) for term in terms if len(term.strip()) >= 2][:12]
    if not terms:
        return []
    where = " OR ".join("instr(search_text,?)>0" for _ in terms)
    return [dict(row) for row in db.execute(
        "SELECT id,title,outlet,url,published_at,first_seen,event_id,state FROM sources "
        f"WHERE state IN ('facebook_post','facebook_lead') AND editorial_score IS NOT NULL AND ({where}) "
        "ORDER BY editorial_score DESC, COALESCE(published_at,first_seen) DESC LIMIT ?",
        (*terms, limit))]


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = cli.add_subparsers(dest="command", required=True)
    finder = sub.add_parser("resolve")
    reader = sub.add_parser("collect")
    reader.add_argument("state", type=Path)
    for parser in (finder, reader):
        parser.add_argument("pages_file", type=Path)
        parser.add_argument("map_path", type=Path)
    sub.add_parser("status").add_argument("state", type=Path)
    args = vars(cli.parse_args())
    command = args.pop("command")
    if command == "status":
        for row in status(**args):
            print(f"{row['status']}\t最近成功 {row['last_ok'] or '从未'}\t{row['page']}\t{row['detail']}")
        return
    if not meta.read_enabled():
        raise SystemExit("Meta 读取未开通：需要 KPOS_META_READ=1 和读取用的 token 文件。")
    print(json.dumps((resolve if command == "resolve" else collect)(**args), ensure_ascii=False))


if __name__ == "__main__":
    main()
