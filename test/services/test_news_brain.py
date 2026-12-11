from contextlib import closing
from datetime import date, datetime, timezone
import json
import os
import sqlite3
from time import monotonic, sleep

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.services import mobile_api, mobile_brain, mobile_download, mobile_editor_tools as tools
from app.services import news_brain, news_brain_import
from app.services.news_auth import StaffStore


@pytest.fixture
def snapshot(tmp_path):
    upstream = tmp_path / "wp.sqlite"
    with closing(sqlite3.connect(upstream)) as db:
        db.executescript("""
            CREATE TABLE wp_posts(ID INTEGER, post_title TEXT, post_content TEXT,
                post_date_gmt TEXT, post_type TEXT, post_status TEXT);
            CREATE TABLE wp_postmeta(meta_id INTEGER PRIMARY KEY, post_id INTEGER, meta_key TEXT, meta_value TEXT);
            CREATE TABLE wp_terms(term_id INTEGER, name TEXT);
            CREATE TABLE wp_term_taxonomy(term_taxonomy_id INTEGER, term_id INTEGER, taxonomy TEXT, description TEXT);
            CREATE TABLE wp_term_relationships(object_id INTEGER, term_taxonomy_id INTEGER);
            CREATE TABLE wp_termmeta(meta_id INTEGER PRIMARY KEY, term_id INTEGER, meta_key TEXT, meta_value TEXT);
            INSERT INTO wp_terms VALUES(10,'曼谷堤坝检查'),(11,'清迈水库检查'),(12,'旧的曼谷事件编号');
            INSERT INTO wp_term_taxonomy VALUES(20,10,'special','曼谷市政府检查堤坝'),
                (21,11,'special','清迈水库检查'),(22,12,'special','已合并');
            INSERT INTO wp_termmeta VALUES(1,12,'_tne_duplicate_event_of','10');
            INSERT INTO wp_term_relationships VALUES(1,22),(2,20),(3,20),(3,21);
        """)
        for item, title, seen in [
            (1, "บางกอก ทดสอบ", "2026-11-10T17:00:00Z"),
            (2, "曼谷堤坝转载", "2026-11-11T10:00:00+07:00"),
            (3, "两条归属的报道", "2026-11-11T12:00:00+07:00"),
            (4, "促销消息", "2026-11-11T12:00:00+07:00"),
            (5, "下一天", "2026-11-12T00:00:00+07:00"),
        ]:
            db.execute("INSERT INTO wp_posts VALUES(?,?,'摘要','2026-11-11 03:00:00','tn_source_report','private')", (item, title))
            meta = {
                "seen": seen, "published": "2026-11-11T01:00:00Z", "publisher": f"媒体{item}",
                "media": f"media-{item}", "url": f"https://news.example/item/{item}",
                "body": "同一篇正文" * 50, "body_hash": "same", "body_feed_hash": "new",
                "fingerprint": "new", "state": "filtered" if item == 4 else "published",
            }
            db.executemany("INSERT INTO wp_postmeta(post_id,meta_key,meta_value) VALUES(?,?,?)",
                           ((item, "_tne_" + k, v) for k, v in meta.items()))
        db.execute("INSERT INTO wp_posts VALUES(40,'发出的稿','','2026-11-11 03:00:00','post','publish')")
        db.execute("INSERT INTO wp_postmeta(post_id,meta_key,meta_value) VALUES(40,'_tne_event_id','10')")
        db.commit()
    original = upstream.read_bytes()
    path, archive = tmp_path / "brain.sqlite", tmp_path / "day.jsonl"
    result = news_brain_import.build(upstream, path, day=date(2026, 11, 11), days=1,
                                     site="https://thais.com", archive=archive)
    assert upstream.read_bytes() == original
    assert (result["reports"], result["published_with_event"], result["ambiguous_reports"]) == (4, 1, 1)
    assert archive.stat().st_mode & 0o077 == 0
    assert all("body" not in json.loads(line) for line in archive.read_text().splitlines())
    return path


def test_works_points_read_published_dates_and_outlets_from_snapshot(snapshot, monkeypatch):
    from app.services import mobile_works_pay

    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setenv("KPOS_BRAIN_SNAPSHOT", str(snapshot))
    found = mobile_works_pay.lookup({"terms": ["曼谷", "堤坝"]})
    assert found["event_id"] == 10
    assert {outlet for _, outlet in found["reports"]} == {"媒体1", "媒体2"}
    assert all(stamp == datetime(2026, 11, 11, 1, tzinfo=timezone.utc) for stamp, _ in found["reports"])
    assert mobile_works_pay.lookup({"terms": ["曼谷", "水库"]}) is None


def test_ambiguous_sources_and_copies_do_not_count_as_independent_outlets(snapshot):
    with closing(news_brain.open_snapshot(snapshot)) as db:
        [event] = news_brain.events(db, q="บางกอก")
        assert (event["id"], event["source_count"], event["media_count"], event["is_published"]) == (10, 2, 1, True)
        assert news_brain.event(db, 12)["merged_into"] == 10
        assert [row["id"] for row in news_brain.events(db, link="https://www.thais.com/news-40/#body")] == [10]
        assert [row["id"] for row in news_brain.unassigned(db, q="两条归属")] == [3]
        assert news_brain.unassigned(db, q="促销消息") == []


def test_topic_photo_sources_match_only_the_exact_article(snapshot, monkeypatch):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setenv("KPOS_BRAIN_SNAPSHOT", os.fspath(snapshot))
    related = news_brain.exact_article_sources("https://www.thais.com/news-40/#body")
    assert {row["id"] for row in related} == {1, 2}
    assert news_brain.exact_article_sources("https://thais.com/news-400/") == []
    assert [row["id"] for row in news_brain.exact_article_sources("https://news.example/item/1")] == [2]


@pytest.fixture
def staff(tmp_path, monkeypatch):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setenv("KPOS_EDITOR_TOOLS", "1")
    store = StaffStore(tmp_path / "staff.sqlite")
    store.configure_admin("mika", "test-password")
    for worker in ("6612345", "6612346"):
        store.create_staff("mika", employee_id=worker)
    monkeypatch.setattr(mobile_api, "_store", lambda: store)
    client = TestClient(Starlette(routes=[*mobile_api.routes, *mobile_brain.routes, *tools.routes, *mobile_download.routes]))
    return client, [{"Authorization": "Bearer " + client.post(
        "/api/mobile/v1/login", json={"employee_id": worker}).json()["token"]}
        for worker in ("6612345", "6612346")]


def test_news_brain_requires_authentication_and_thai_worker(snapshot, staff, monkeypatch):
    client, (headers, _) = staff
    monkeypatch.setenv("KPOS_BRAIN_SNAPSHOT", os.fspath(snapshot))
    root = "/api/mobile/v1/brain"
    assert client.get(root + "/events").status_code == 401
    data = client.get(root + "/events/10/sources", headers=headers, params={"limit": 1}).json()
    assert data["next_offset"] == 1 and len(data["items"]) == 1
    assert data["items"][0]["body_available"] is True and "body" not in data["items"][0]
    assert client.get(root + "/events/12", headers=headers).json()["merged_into"] == 10
    assert client.get(root + "/events/12/sources", headers=headers).status_code == 409
    monkeypatch.setenv("KPOS_WORKSPACE", "vn")
    assert client.get(root + "/events", headers=headers).status_code == 404


def test_vietnam_news_brain_uses_its_own_snapshot_and_counts_vietnamese_sources(snapshot, tmp_path, monkeypatch):
    monkeypatch.setenv("KPOS_WORKSPACE", "vn")
    monkeypatch.setenv("KPOS_VN_BRAIN_SNAPSHOT", os.fspath(snapshot))
    store = StaffStore(tmp_path / "staff-vn.sqlite")
    store.configure_admin("mika", "test-password")
    store.create_staff("mika", employee_id="8412345")
    monkeypatch.setattr(mobile_api, "_store", lambda: store)
    client = TestClient(Starlette(routes=[*mobile_api.routes, *mobile_brain.routes]))
    token = client.post("/api/mobile/v1/login", json={"employee_id": "8412345"}).json()["token"]
    headers = {"Authorization": "Bearer " + token}
    root = "/api/mobile/v1/brain"

    assert client.get(root + "/events").status_code == 401
    assert client.get(root + "/events", headers=headers).status_code == 503

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with sqlite3.connect(snapshot) as db:
        db.execute("UPDATE snapshot SET value='https://yuenan.com' WHERE key='site'")
        db.execute("UPDATE sources SET lang='vi', title='Hà Nội', search_text='hà nội', first_seen=? WHERE id=1", (now,))
    response = client.get(root + "/events", headers=headers, params={"hours": 3})
    assert response.status_code == 200
    payload = response.json()
    assert [(row["id"], row["source_count"]) for row in payload["items"]] == [(10, 1)]
    assert payload["snapshot"]["watch_topics"] == []
    response = client.get(root + "/events", headers=headers, params={"days": 7})
    assert response.json()["snapshot"]["range_timezone"] == "Asia/Ho_Chi_Minh"
    response = client.get(root + "/search", headers=headers, params={"q": "Hà Nội"})
    assert response.json()["events"][0]["id"] == 10
    assert client.get(root + "/watch", headers=headers).status_code == 404


def test_research_draft_searches_thai_and_returns_cited_timeline(snapshot, staff, monkeypatch):
    from app.services import mobile_tuwen_editorial as editorial, news_deep

    client, (owner, other) = staff
    monkeypatch.setenv("KPOS_BRAIN_SNAPSHOT", os.fspath(snapshot))
    facebook = "https://www.facebook.com/CIBTHAILAND/posts/example"
    amarin = "https://www.amarintv.com/news/crime/562824"
    queries = []

    def search(query, **kwargs):
        queries.append(query)
        return [{"url": amarin, "title": "泰媒报道", "site": "Amarin TV", "date": "2026-11-15"}]

    def extract(url, *, full_text):
        if url == facebook:
            raise tools.news.NewsImportError("无法访问")
        assert url == amarin and full_text
        return {"title": "泰媒原文", "text": "警方说抓捕发生于佛历2569年11月12日，11月15日公布调查经过。" * 6}

    def ask(prompt, **kwargs):
        assert "不能把发布日期写成案件日期" in prompt
        assert "泰媒原文" in prompt
        return {"chain": [{"key": "when_where", "value": "佛历2569年11月12日抓捕", "sources": [1]},
                          {"key": "response", "state": "ok", "value": "没有来源的回应", "sources": [99]}],
                "timeline": [{"date": "佛历2569年11月12日", "event": "警方抓捕", "sources": [1]},
                             {"date": "11月15日", "event": "没有对应引文的节点", "sources": [99]}],
                "article": {"headline": "曼谷警方拘捕一名男子",
                            "paragraphs": ["警方说，抓捕发生在佛历2569年11月12日。泰国中文社11月15日报道。"]}}

    monkeypatch.setattr(news_deep, "web_search", search)
    monkeypatch.setattr(tools.news, "extract_article", extract)
    monkeypatch.setattr(editorial, "_ask", ask)
    response = client.post("/api/mobile/v1/brain/draft", headers=owner, json={
        "research": True,
        "text": f"曼谷逾期居留案\n[官方帖子]({facebook})\n泰文搜索词：จับนายหลิว｜รัชดาภิเษก 3",
    })
    assert response.status_code == 202
    path = "/api/mobile/v1/tools/brain-draft/" + response.json()["job_id"]
    assert client.get(path, headers=other).status_code == 404
    limit = monotonic() + 5
    while monotonic() < limit:
        job = client.get(path, headers=owner).json()
        if job["state"] in {"done", "failed"}:
            break
        sleep(0.01)
    assert job["state"] == "done", job
    result = job["result"]
    assert result["style"] == "standard"
    assert result["text"] == "警方说，抓捕发生在2026年11月12日。"
    assert result["check"] == []
    response = next(row for row in result["chain"] if row["key"] == "response")
    assert response["state"] == "missing" and response["value"] == ""
    assert {"จับนายหลิว", "รัชดาภิเษก 3"} <= set(queries)
    assert result["timeline"] == [{"date": "2026年11月12日", "event": "警方抓捕", "source_ids": [2]}]
    assert [(source["url"], source["cited"]) for source in result["sources"]] == [(amarin, True)]
    assert [source["url"] for source in result["unread"]] == [facebook]


def test_restyle_flags_new_numbers_and_does_not_expose_another_editors_draft(staff, monkeypatch):
    from app.services import mobile_tuwen_editorial

    client, (owner, coworker) = staff
    monkeypatch.setattr(mobile_tuwen_editorial, "_ask",
                        lambda *_args, **_kw: {"title": "检测堤坝", "text": "最新进展：市政府称已检查15处堤坝。"})
    start = "/api/mobile/v1/tools/restyle"
    request = {"text": "曼谷市政府表示，今天派人检查了12处堤坝。", "styles": ["brief"], "form": "article"}
    response = client.post(start, headers=owner, json=request)
    assert response.status_code == 202, response.text
    job = start + "/" + response.json()["job_id"]
    assert client.get(job, headers=coworker).status_code == 404
    deadline = monotonic() + 3
    while monotonic() < deadline:
        body = client.get(job, headers=owner).json()
        if body["state"] in {"done", "failed"}:
            break
        sleep(0.02)
    assert body["state"] == "done", body
    [draft] = body["result"]["variants"]
    assert draft["text"] == "市政府称已检查15处堤坝。"
    assert [problem["value"] for problem in draft["check"]] == ["15"]


def test_event_compose_requires_reviewed_same_event_facts_and_links_paragraphs(snapshot, staff, monkeypatch, tmp_path):
    from app.services import mobile_tuwen_editorial

    client, (editor, _) = staff
    monkeypatch.setenv("KPOS_BRAIN_SNAPSHOT", os.fspath(snapshot))
    monkeypatch.setenv("KPOS_BRAIN_FACTS", os.fspath(tmp_path / "facts.sqlite"))
    admin = {"Authorization": "Bearer " + client.post(
        "/api/mobile/v1/login", json={"username": "mika", "password": "test-password"}).json()["token"]}
    root = "/api/mobile/v1/brain"
    facts_path = root + "/events/10/facts"
    text = "曼谷市政府称已检查12处堤坝。"
    assert client.post(facts_path, headers=editor, json={"kind": "update", "text": text, "source_ids": [3]}).status_code == 400
    response = client.post(facts_path, headers=editor, json={"kind": "update", "text": text, "source_ids": [1]})
    assert response.status_code == 201
    fact_id = response.json()["id"]
    assert client.patch(root + "/facts/" + fact_id, headers=editor, json={"state": "confirmed"}).status_code == 403
    arguments = {"fact_ids": [fact_id], "form": "article", "style": "timeline"}
    compose_path = root + "/events/10/compose"
    assert client.post(compose_path, headers=editor, json=arguments).status_code == 400
    assert client.patch(root + "/facts/" + fact_id, headers=admin, json={"state": "confirmed"}).status_code == 200

    monkeypatch.setattr(mobile_tuwen_editorial, "_ask", lambda *_a, **_k: {
        "title": "曼谷市政府检查堤坝", "title_fact_ids": [fact_id],
        "paragraphs": [{"text": text, "fact_ids": [fact_id]}],
    })
    queued = client.post(compose_path, headers=editor, json=arguments)
    assert queued.status_code == 202, queued.text
    path = "/api/mobile/v1/tools/event-compose/" + queued.json()["job_id"]
    deadline = monotonic() + 3
    while monotonic() < deadline:
        job = client.get(path, headers=editor).json()
        if job["state"] in {"done", "failed"}:
            break
        sleep(0.02)
    assert job["state"] == "done", job
    assert job["result"]["editor_review_required"] is True
    assert job["result"]["paragraphs"] == [{"text": text, "fact_ids": [fact_id], "check": []}]
    assert job["result"]["check"] == []


def wait_for_tool(client, url, headers):
    deadline = monotonic() + 3
    while monotonic() < deadline:
        result = client.get(url, headers=headers)
        assert result.status_code == 200, result.text
        body = result.json()
        if body["state"] in {"done", "failed"}:
            return body
        sleep(0.025)
    pytest.fail("job did not finish")


def test_plan_finds_existing_reports_and_omits_filtered_material(snapshot, staff, monkeypatch):
    client, (editor, _) = staff
    monkeypatch.setenv("KPOS_BRAIN_SNAPSHOT", os.fspath(snapshot))
    result = client.post("/api/mobile/v1/brain/discover", headers=editor, json={
        "text": "我计划做一段有关曼谷堤坝的内容，希望查一下两条归属的报道和促销消息。", "expand": False,
    })
    assert result.status_code == 200, result.text
    assert result.json()["events"][0]["id"] == 10
    ids = {row["id"] for row in result.json()["reports"]}
    assert {2, 3} <= ids and 4 not in ids


def test_download_accepts_share_text_and_protects_file(staff, monkeypatch, tmp_path):
    client, (owner, other) = staff
    monkeypatch.setenv("KPOS_DOWNLOAD_DIR", os.fspath(tmp_path / "downloads"))
    monkeypatch.setattr(mobile_download, "find_spec", lambda _name: object())
    def fake_download(payload):
        assert payload["url"] == "https://www.tiktok.com/@publisher/video/123"
        folder = mobile_download._base() / payload["job_id"]
        folder.mkdir()
        (folder / "media.mp4").write_bytes(b"test video")
        return {"file_type": "mp4", "description": "样本说明"}
    monkeypatch.setattr(mobile_download, "_fetch", fake_download)
    base = "/api/mobile/v1/tools/download"
    assert client.post(base, headers=owner, json={"text": "https://youtube.com/playlist?list=test"}).status_code == 400
    assert client.post(base, headers=owner, json={"text": "https://tiktok.com:8080/@publisher/video/123"}).status_code == 400
    result = client.post(base, headers=owner, json={"text": "复制分享 https://www.tiktok.com/@publisher/video/123。打开应用查看"})
    assert result.status_code == 202, result.text
    status = base + "/" + result.json()["job_id"]
    assert wait_for_tool(client, status, owner)["result"]["description"] == "样本说明"
    assert client.get(status + "/file", headers=other).status_code == 404
    assert client.get(status + "/file", headers=owner).content == b"test video"


@pytest.mark.parametrize("share_type", ["r", "v"])
def test_facebook_video_share_uses_public_post_permalink(staff, monkeypatch, tmp_path, share_type):
    client, (owner, _) = staff
    monkeypatch.setenv("KPOS_DOWNLOAD_DIR", os.fspath(tmp_path / "downloads"))
    short = f"https://www.facebook.com/share/{share_type}/abc123/"
    post = "https://www.facebook.com/12345/posts/67890/"
    video = "https://www.facebook.com/publisher/videos/thai-headline/23456/"
    redirects = {short: "/story.php?story_fbid=67890&id=12345&rdid=tracking", post: video}

    def redirect(url, **kwargs):
        assert kwargs["allow_redirects"] is False
        response = mobile_download.requests.Response()
        response.status_code = 302
        response.headers["Location"] = redirects[url]
        response._content_consumed = True
        return response

    def fetch(url, folder, **kwargs):
        assert url == video
        path = folder / "mock.mp4"
        path.write_bytes(b"video content")
        return {"file": str(path)}

    monkeypatch.setattr(mobile_download.requests, "get", redirect)
    monkeypatch.setattr(mobile_download.social_video, "fetch", fetch)
    base = "/api/mobile/v1/tools/download"
    result = client.post(base, headers=owner, json={"text": short + "?mibextid=tracking"})
    assert result.status_code == 202, result.text
    status = base + "/" + result.json()["job_id"]
    assert wait_for_tool(client, status, owner)["result"]["source_url"] == short
    assert client.get(status + "/file", headers=owner).content == b"video content"


def test_extract_script_uses_pasted_copy_without_fetching_links(staff, monkeypatch):
    client, (owner, _) = staff
    original = "曼谷市政府说已检查12处堤坝。参考网址 https://news.example/read"
    def draft(article, duration, report_date, **_options):
        assert article["text"] == original and duration == 30
        return "市政府表示已检查12处堤坝。\n" + tools.news.report_footer(report_date)
    def do_not_fetch(*_args, **_kwargs):
        pytest.fail("pasted text must not be fetched as a URL")
    monkeypatch.setattr(tools.news, "extract_article", do_not_fetch)
    monkeypatch.setattr(tools.news, "draft_script", draft)
    monkeypatch.setattr(tools.news, "_headline_from_script", lambda _text: "曼谷检查堤坝")
    base = "/api/mobile/v1/tools/script"
    start = client.post(base, headers=owner, json={"text": original, "seconds": 30})
    assert start.status_code == 202, start.text
    job = wait_for_tool(client, base + "/" + start.json()["job_id"], owner)
    assert job["result"]["title"] == "曼谷检查堤坝"
    assert job["result"]["script"] == "市政府表示已检查12处堤坝。"
    assert job["result"]["check"] == []


def test_snapshot_rebuild_does_not_claim_newer_coverage(snapshot, staff, monkeypatch):
    client, (headers, _) = staff
    monkeypatch.setenv("KPOS_BRAIN_SNAPSHOT", os.fspath(snapshot))
    response = client.get("/api/mobile/v1/brain/events", headers=headers)
    assert response.status_code == 200
    metadata = response.json()["snapshot"]
    assert metadata["window_end"] == "2026-11-11T03:00:00+00:00"
    assert metadata["planned_window_end"] == "2026-11-11T17:00:00+00:00"


def test_download_capacity_never_evicts_running_job(tmp_path, monkeypatch):
    from time import time

    monkeypatch.setenv("KPOS_DOWNLOAD_DIR", os.fspath(tmp_path))
    monkeypatch.setattr(mobile_download, "MAX_FOLDERS", 2)
    active, finished = (tmp_path / (c * 32) for c in ("a", "b"))
    for folder, age in ((active, 7200), (finished, 3600)):
        folder.mkdir()
        os.utime(folder, (time() - age,) * 2)
    monkeypatch.setattr(tools, "_JOBS", {active.name: {"kind": "download", "state": "running"}})
    with mobile_download._FOLDER_LOCK:
        mobile_download._prune()
    assert active.is_dir()
    assert not finished.exists()


def test_job_log_detail_is_only_returned_to_admin(monkeypatch, tmp_path):
    user = {"employee_id": "6612345", "role": "editor"}

    async def authenticate(_request):
        return user

    monkeypatch.setattr(mobile_api, "_user", authenticate)
    monkeypatch.setattr(mobile_api, "_owned_folder", lambda *_: tmp_path)
    monkeypatch.setattr(mobile_api, "_job", lambda *_: {"state": "failed", "error": "无法读取原文"})
    monkeypatch.setattr(mobile_api.news_jobs, "get_logs", lambda *_: ["a diagnostic message"])
    client = TestClient(Starlette(routes=mobile_api.routes))
    url = "/api/mobile/v1/jobs/" + "a" * 32 + "?logs=1"
    staff = client.get(url)
    assert staff.status_code == 200 and staff.json()["error"] == "无法读取原文"
    assert "logs" not in staff.json()
    user["role"] = "admin"
    assert client.get(url).json()["logs"] == ["a diagnostic message"]


def test_blocked_article_offers_only_exact_collected_reference(snapshot, staff, monkeypatch):
    client, (headers, _) = staff
    monkeypatch.setenv("KPOS_BRAIN_SNAPSHOT", os.fspath(snapshot))

    def blocked(_url):
        raise mobile_api.news.NewsImportError("原站拒绝读取")

    monkeypatch.setattr(mobile_api, "_article_preview", blocked)
    url = "https://news.example/item/1"
    route = "/api/mobile/v1/article"
    assert client.get(route, params={"url": url}, headers=headers).status_code == 400
    response = client.get(route, params={"url": url, "allow_reference": 1}, headers=headers)
    assert response.status_code == 200
    data = response.json()
    assert data["title_native"] == "บางกอก ทดสอบ"
    assert data["reference"]["event_id"] == 10
    assert not data["paragraphs"] and not data["images"]
    for suffix in ("4", "999"):
        response = client.get(route, params={"url": f"https://news.example/item/{suffix}", "allow_reference": 1},
                              headers=headers)
        assert response.status_code == 400


def test_interface_language_follows_authenticated_account(staff):
    client, (first, second) = staff
    account = "/api/mobile/v1/account-language"
    me = "/api/mobile/v1/me"
    assert client.put(account, json={"language": "th"}).status_code == 401
    assert client.put(account, json={"language": "xx"}, headers=first).status_code == 400
    assert client.put(account, json={"language": "th"}, headers=first).json()["language"] == "th"
    assert client.get(me, headers=first).json()["user"]["interface_language"] == "th"
    assert client.get(me, headers=second).json()["user"]["interface_language"] is None
    result = client.post("/api/mobile/v1/login", json={"employee_id": "6612345"})
    assert result.json()["user"]["interface_language"] == "th"


def test_news_cloud_category_filters_before_paginating(snapshot, staff, monkeypatch):
    from datetime import datetime

    span = mobile_brain.ranges.span
    now = datetime.fromisoformat("2026-11-11T20:00:00+07:00")
    monkeypatch.setattr(mobile_brain.ranges, "span", lambda *args, **kwargs: span(*args, now=now, **kwargs))
    with closing(sqlite3.connect(snapshot)) as db, db:
        db.execute("UPDATE events SET category='society' WHERE id=10")
        db.execute("UPDATE events SET category='royal' WHERE id=11")
    monkeypatch.setenv("KPOS_BRAIN_SNAPSHOT", os.fspath(snapshot))
    client, (headers, _) = staff
    path = "/api/mobile/v1/brain/events"
    result = client.get(path, headers=headers, params={
        "days": 1, "as_of": "2026-11-11T20:00:00+07:00", "category": "society", "limit": 1,
    })
    assert result.status_code == 200, result.text
    body = result.json()
    assert [r["id"] for r in body["items"]] == [10]
    assert body["next_offset"] is None
    assert {r["key"] for r in body["snapshot"]["category_filters"]} == {
        "society", "economic", "royal", "entertainment", "travel-food",
    }
