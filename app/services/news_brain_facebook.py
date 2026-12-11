"""Monitor Facebook news leads for the private News Brain snapshot."""

import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import Path
import re
import sqlite3
import sys
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit


def permalink(value):
    try:
        url = urlsplit(value)
        if (url.scheme != "https" or url.hostname not in {"facebook.com", "www.facebook.com", "m.facebook.com"}
                or url.username or url.password or url.port not in (None, 443)):
            return ""
    except ValueError:
        return ""
    path = url.path.rstrip("/")
    query = parse_qs(url.query)
    if re.fullmatch(r"/(?:[A-Za-z0-9._-]+/)?(?:posts|reel|videos|photos|permalink)/(?:[A-Za-z0-9._-]+/)*[A-Za-z0-9._-]+", path):
        return urlunsplit(("https", "www.facebook.com", path + "/", "", ""))
    post = query.get("story_fbid", [""])[0]
    author = query.get("id", [""])[0]
    if path in ("/story.php", "/permalink.php") and re.fullmatch(r"(?:\d+|pfbid[A-Za-z0-9]+)", post) and author.isdecimal():
        return "https://www.facebook.com/permalink.php?" + urlencode({"story_fbid": post, "id": author})
    return ""


def stamp(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else None
    except (ValueError, OverflowError):
        return None


def utc():
    return datetime.now(timezone.utc).replace(microsecond=0)


def collect(state, pages_file, radar_root, cookie):
    sys.path.insert(0, str(radar_root))
    from radar import scope, sources
    from playwright.sync_api import TimeoutError as BrowserTimeout

    login_pause = state.with_suffix(".login-required")
    cookie_mtime = cookie.stat().st_mtime_ns if cookie.is_file() else 0
    if login_pause.exists() and cookie_mtime <= login_pause.stat().st_mtime_ns:
        print("Facebook collection paused until its login is renewed")
        return
    if login_pause.exists():
        login_pause.unlink()
    cooldown = state.with_suffix(".rate-limited")
    if cooldown.exists() and utc().timestamp() - cooldown.stat().st_mtime < 7200:
        print("Facebook collection paused after an access restriction")
        return
    pages = sources.load_facebook_pages(pages_file)
    if not pages:
        raise ValueError("No Facebook Pages configured")
    for page in pages:
        url = urlsplit(page["url"])
        if url.scheme != "https" or url.netloc.lower() != "www.facebook.com":
            raise ValueError("Unexpected Facebook Page URL")
    now = utc()
    with closing(sqlite3.connect(state)) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS posts(
                url TEXT PRIMARY KEY, page TEXT NOT NULL, outlet TEXT NOT NULL,
                title TEXT NOT NULL, published_at TEXT, first_seen TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS progress(id INTEGER PRIMARY KEY CHECK(id=1), cycle INTEGER NOT NULL);
            INSERT OR IGNORE INTO progress VALUES(1,0);
        """)
        cycle = db.execute("SELECT cycle FROM progress").fetchone()[0]
        batch = sources.fb_batch(pages, cycle)
        browser = sources.Browser()
        checked = imported = unavailable = 0
        try:
            context, signed_in = browser.context(str(cookie))
            if not signed_in:
                raise sources.FacebookLoginRequired("Facebook session is unavailable")
            for page in batch:
                checked += 1
                try:
                    rows = sources.fetch_facebook_page(context, page["url"])
                except sources.FacebookPageUnavailable as exc:
                    if re.search(r"HTTP (403|429)\b", str(exc)):
                        cooldown.touch()
                        print(f"Facebook restricted this round: checked={checked} leads={imported}")
                        return
                    unavailable += 1
                    continue
                except BrowserTimeout:
                    unavailable += 1
                    continue
                for row in rows:
                    url = permalink(row.get("url", ""))
                    title = " ".join((row.get("text") or "").split())[:400]
                    if not url or len(title) < 30 or scope.excluded_news(title):
                        continue
                    published = stamp(row.get("published"))
                    if published and not now - timedelta(days=3) <= published <= now + timedelta(minutes=5):
                        continue
                    # Profile posts need an explicit public audience marker.
                    if (urlsplit(page["url"]).path == "/profile.php" or page["group"] == "记者/自媒体"):
                        if not re.search(r"(?:^|\|)\s*(?:public|สาธารณะ|公开)\s*(?:\||$)", row.get("detail") or "", re.I):
                            continue
                    recent = row.get("recent_minutes")
                    if published is None and (not isinstance(recent, int) or not 1 <= recent <= 60):
                        continue
                    db.execute("""
                        INSERT INTO posts VALUES(?,?,?,?,?,?)
                        ON CONFLICT(url) DO UPDATE SET outlet=excluded.outlet,title=excluded.title,
                        published_at=COALESCE(excluded.published_at,posts.published_at)
                    """, (url, page["url"], (row.get("source") or sources.fb_page_name(page["url"]))[:160],
                          title, published.isoformat() if published else None, now.isoformat()))
                    imported += 1
                db.commit()
        except sources.FacebookLoginRequired:
            login_pause.touch()
            print(f"Facebook login needs renewal: checked={checked} leads={imported}")
            return
        finally:
            browser.close()
        db.execute("UPDATE progress SET cycle=cycle+1 WHERE id=1")
        db.execute("DELETE FROM posts WHERE first_seen<?", ((now - timedelta(days=7)).isoformat(),))
        db.commit()
        print(f"Facebook Pages checked={checked} unavailable={unavailable} leads={imported}")


def health(state, now=None, quiet_after=timedelta(hours=3)):
    """Whether Facebook collection is working, from what the collectors leave behind. Reads only.

    state: "ok", "login_required" (the browser login expired; nothing is collected until it is renewed),
    "rate_limited" (Facebook restricted the account; collection resumes by itself), "stalled" (no run for
    a while, cause unknown) or "never" (nothing has been collected yet).
    """
    now = now or utc()
    state = Path(state)
    result = {"state": "never", "last_run": None, "last_post": None, "posts_24h": 0, "pages_24h": 0,
              "resumes_at": None, "official": {}}
    login, cooldown = state.with_suffix(".login-required"), state.with_suffix(".rate-limited")
    if state.is_file():
        result["last_run"] = datetime.fromtimestamp(state.stat().st_mtime, timezone.utc).replace(microsecond=0).isoformat()
        try:
            with closing(sqlite3.connect(state.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)) as db:
                day = (now - timedelta(hours=24)).isoformat()
                result["last_post"], result["posts_24h"], result["pages_24h"] = db.execute(
                    "SELECT MAX(first_seen), COUNT(CASE WHEN first_seen>=? THEN 1 END), "
                    "COUNT(DISTINCT CASE WHEN first_seen>=? THEN page END) FROM posts", (day, day)).fetchone()
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='graph_pages'").fetchone():
                    # The official API, Page by Page: how many can be read and how many still wait for access.
                    result["official"] = dict(db.execute("SELECT status, COUNT(*) FROM graph_pages GROUP BY status"))
        except sqlite3.Error:
            pass
    if login.exists():
        result["state"] = "login_required"
    elif cooldown.exists() and now.timestamp() - cooldown.stat().st_mtime < 7200:
        result["state"] = "rate_limited"
        result["resumes_at"] = datetime.fromtimestamp(cooldown.stat().st_mtime + 7200, timezone.utc).replace(microsecond=0).isoformat()
    elif result["last_run"]:
        result["state"] = "ok" if now - datetime.fromisoformat(result["last_run"]) <= quiet_after else "stalled"
    return result


def merge(snapshot, state):
    from app.services import news_brain as brain

    if not state.is_file():
        return
    now = utc()
    cutoff = (now - timedelta(days=3)).isoformat()
    try:
        with closing(sqlite3.connect(state.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)) as feed:
            # Posts collected through the Graph API also carry the article link they shared.
            columns = {row[1] for row in feed.execute("PRAGMA table_info(posts)")}
            link_column = "link" if "link" in columns else "NULL"
            text_column = "text" if "text" in columns else "NULL"
            # Our own Page is read only to prove the connection works; its posts are not news leads.
            rows = feed.execute(f"SELECT url,page,outlet,title,published_at,first_seen,{link_column},{text_column} "
                                "FROM posts WHERE COALESCE(published_at,first_seen)>=? "
                                + ("AND COALESCE(via,'')<>'graph-own' " if "via" in columns else "") + "ORDER BY first_seen",
                                (cutoff,)).fetchall()
            # Place of each page in the newsroom's list; earlier pages rank first among equal matches.
            listed = any(row[0] == "graph_pages" for row in feed.execute("SELECT name FROM sqlite_master WHERE type='table'"))
            order = dict(feed.execute("SELECT page, position FROM graph_pages WHERE position IS NOT NULL")) if listed else {}
    except sqlite3.Error as exc:
        print(f"Facebook leads unavailable: {exc}", file=sys.stderr)
        return
    with closing(sqlite3.connect(snapshot)) as db, db:
        added = joined = 0
        for url, page, outlet, title, published, seen, link, text in rows:
            if not permalink(url):
                continue
            key = brain.url_key(url)
            if db.execute("SELECT 1 FROM sources WHERE url_key=?", (key,)).fetchone():
                continue
            identity = -1 - int(hashlib.sha256(key.encode()).hexdigest()[:13], 16)
            # A post counts toward an event only when it shares a report that is already in that event.
            # Anything else stays a lead for an editor to check; it adds nothing to a topic's heat.
            event = None
            shared = brain.url_key(link or "")
            if shared and not brain.is_facebook(link):
                found = db.execute("SELECT DISTINCT event_id FROM sources WHERE url_key=? AND event_id IS NOT NULL "
                                   "AND state<>'filtered' LIMIT 2", (shared,)).fetchall()
                event = found[0][0] if len(found) == 1 else None
            joined += event is not None
            display = outlet + (" · Facebook" if event else " · Facebook 线索") + ("（发布时间待核对）" if not published else "")
            lang = "th" if re.search(r"[\u0e00-\u0e7f]", title) else ""
            db.execute("INSERT INTO sources VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (identity, event, "facebook_post" if event else "facebook_lead", title, "", display,
                        "facebook:" + urlsplit(page).path, lang, url, key, "",
                        published, seen, 0, 100000 - order[page] if page in order else None, None,
                        brain.search_text(f"{title} {text or ''} {outlet} {page}")))
            added += 1
        print(f"News Brain Facebook posts={added} joined_to_events={joined} leads={added - joined}")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="command", required=True)
    collector = sub.add_parser("collect")
    for name in ("state", "pages_file", "radar_root", "cookie"):
        collector.add_argument(name, type=Path)
    merger = sub.add_parser("merge")
    merger.add_argument("snapshot", type=Path)
    merger.add_argument("state", type=Path)
    args = vars(cli.parse_args())
    command = args.pop("command")
    (collect if command == "collect" else merge)(**args)


if __name__ == "__main__":
    main()
