from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import os
import sqlite3

import pytest
from app.services import news_brain as brain, news_brain_discovery_web as web, news

URL = "https://thestandard.co/nikorn-sudawan-wedding-reception-thaksin-paetongtarn/"
TITLE = "他信主持订婚仪式 佩通坦主持婚宴"


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    root = tmp_path / "cache"; root.mkdir()
    monkeypatch.setattr(web, "_root", lambda: root)
    snapshot = tmp_path / "brain.sqlite"
    with sqlite3.connect(snapshot) as db:
        db.executescript(brain.SCHEMA)
        db.execute("INSERT INTO snapshot VALUES('schema','1')")
    return root, snapshot


def article(url=URL):
    return {"url": url, "title": "ทักษิณ แพทองธาร ฉลองสมรส", "text": "原稿正文" * 100,
            "published_date": datetime.now(timezone.utc).date().isoformat(), "image_urls": []}


def test_verified_collection_is_readable_without_changing_snapshot(cache):
    root, snapshot = cache
    before = hashlib.sha256(snapshot.read_bytes()).hexdigest()
    identity = web.save(article(), TITLE)
    assert identity < 0 and web.save(article(), TITLE) == identity
    with closing(brain.open_snapshot(snapshot)) as db:
        rows = brain.discover(db, ["他信", "婚宴"], required_groups=[["他信"], ["婚宴"]])["reports"]
        assert [r["id"] for r in rows] == [identity]
        assert brain.sources_by_ids(db, [identity])[0]["url"] == URL
    assert hashlib.sha256(snapshot.read_bytes()).hexdigest() == before
    assert (root / "reports.sqlite3").stat().st_mode & 0o077 == 0


def test_expired_cache_and_other_workspaces_are_not_projected(cache, monkeypatch):
    _, snapshot = cache
    web.save(article(), TITLE)
    with closing(web._db()) as db, db: db.execute("UPDATE reports SET expires=0")
    with closing(brain.open_snapshot(snapshot)) as db: assert brain.discover(db, ["他信"])["reports"] == []
    web.save(article(), TITLE)
    monkeypatch.setenv("KPOS_WORKSPACE", "vn")
    with closing(brain.open_snapshot(snapshot)) as db: assert brain.discover(db, ["他信"])["reports"] == []


def test_existing_source_is_not_duplicated_by_overlay(cache):
    _, snapshot = cache
    identity = web.save(article(), TITLE)
    with sqlite3.connect(snapshot) as db:
        db.execute("INSERT INTO sources(id,state,title,title_zh,outlet,media_key,lang,url,url_key,image_url,body_available,search_text) "
                   "VALUES(1,'published',?,?,?,?,?,?,?,?,?,?)",
                   (TITLE, TITLE, "媒体", "media", "zh", URL, brain.url_key(URL), "", 1, TITLE))
    with closing(brain.open_snapshot(snapshot)) as db:
        assert [r["id"] for r in brain.discover(db, ["他信"])["reports"]] == [1]
    with sqlite3.connect(snapshot) as db:
        db.execute("UPDATE sources SET state='filtered' WHERE id=1")
    with closing(brain.open_snapshot(snapshot)) as db:
        assert [r["id"] for r in brain.discover(db, ["他信"])["reports"]] == [identity]


@pytest.mark.parametrize("url", ["https://127.0.0.1/private", "https://thestandard.co.evil.test/a",
    "https://user@thestandard.co/a", "http://thestandard.co/a"])
def test_untrusted_urls_are_never_fetched(cache, monkeypatch, url):
    monkeypatch.setattr(news, "_fetch", lambda *a, **k: pytest.fail("untrusted URL must not be fetched"))
    assert web._read({"url": url}) is None


def test_search_reads_original_and_only_persists_reviewed_reports(cache, monkeypatch):
    from app.services import news_deep
    monkeypatch.setattr(news_deep, "web_search", lambda *a, **k: [
        {"url": URL}, {"url": "https://www.matichon.co.th/economy/news_5977532"}])
    read = []
    def original(row): read.append(row["url"]); return article(row["url"])
    monkeypatch.setattr(web, "_read", original)
    monkeypatch.setattr(web, "_review", lambda text, rows: [{"index": 1, "title_zh": TITLE}])
    added = web.collect("佩通坦他信主持婚礼", ["佩通坦", "婚礼"], [["แพทองธาร", "ทักษิณ"], ["งานแต่งงาน"]])
    assert added == 1 and len(read) == 2
    assert any("สมรส" in q for q in web._queries("主持婚礼", [], [["แพทองธาร", "ทักษิณ"], ["งานแต่งงาน"]]))
    with closing(web._db()) as db: assert db.execute("SELECT COUNT(*) FROM reports").fetchone()[0] == 1


def test_reviewed_event_remains_findable_with_the_users_original_terms(cache):
    _, snapshot = cache
    identity = web.save(article(), TITLE, matched_terms=["佩通坦", "婚礼", "งานแต่งงาน"])
    with closing(brain.open_snapshot(snapshot)) as db:
        rows = brain.discover(db, ["佩通坦", "婚礼"],
                              required_groups=[["佩通坦"], ["婚礼", "งานแต่งงาน"]])["reports"]
    assert [r["id"] for r in rows] == [identity]


def test_mixed_language_aliases_produce_thai_only_search_queries():
    required = [["佩通坦", "佩通坦 Paetongtarn Shinawatra แพทองธาร ชินวัตร",
                 "他信 Thaksin Shinawatra ทักษิณ ชินวัตร"], ["婚礼", "婚礼 wedding งานแต่งงาน"]]
    queries = web._queries("佩通坦他信主持婚礼", [], required)
    assert queries == ["แพทองธาร ทักษิณ ประธาน งานแต่งงาน", "แพทองธาร ทักษิณ ประธาน สมรส"]


def test_collected_but_filtered_original_is_rechecked_before_web_search(cache, monkeypatch):
    from app.services import news_deep
    _, snapshot = cache
    monkeypatch.setenv("KPOS_BRAIN_SNAPSHOT", str(snapshot))
    with sqlite3.connect(snapshot) as db:
        db.execute("INSERT INTO sources(id,state,title,title_zh,outlet,media_key,lang,url,url_key,image_url,body_available,search_text) "
                   "VALUES(1,'filtered',?,?,?,?,?,?,?,?,?,?)",
                   ("ทักษิณ แพทองธาร สมรส", "", "媒体", "media", "th", URL, brain.url_key(URL), "", 1,
                    "ทักษิณ แพทองธาร สมรส"))
    monkeypatch.setattr(news_deep, "web_search", lambda *a, **k: pytest.fail("recover readable collected original first"))
    monkeypatch.setattr(web, "_read", lambda row: article(row["url"]))
    monkeypatch.setattr(web, "_review", lambda *a: [{"index": 1, "title_zh": TITLE}])
    assert web.collect("他信佩通坦主持婚礼", ["佩通坦", "婚礼"], [["แพทองธาร", "ทักษิณ"], ["งานแต่งงาน"]]) == 1
    with closing(brain.open_snapshot(snapshot)) as db:
        assert len(brain.discover(db, ["佩通坦", "婚礼"])["reports"]) == 1


def test_unreadable_or_unrelated_sources_are_not_collected(cache, monkeypatch):
    from app.services import news_deep
    monkeypatch.setattr(news_deep, "web_search", lambda *a, **k: [{"url": URL}])
    monkeypatch.setattr(web, "_read", lambda row: None)
    monkeypatch.setattr(web, "_review", lambda *a: pytest.fail("no body to review"))
    assert web.collect("婚礼", ["婚礼"], []) == 0


def test_old_wedding_article_is_not_misrepresented_as_current(cache, monkeypatch):
    monkeypatch.setattr(news, "_fetch", lambda *a, **k: (b"html", URL))
    monkeypatch.setattr(news, "parse_article_html", lambda *a, **k: {
        **article(), "published_date": (datetime.now(timezone.utc) - timedelta(days=365)).date().isoformat()})
    assert web._read({"url": URL}) is None
