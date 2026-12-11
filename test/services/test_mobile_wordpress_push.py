from types import SimpleNamespace
from pathlib import Path

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.models import const
from app.models.schema import VideoParams
from app.services import mobile_api, mobile_wordpress_push as push, mobile_works, news, news_author_review, news_jobs


def test_wordpress_article_renders_without_waiting_and_enters_works(monkeypatch, tmp_path):
    task_root = tmp_path / "tasks"
    task_root.mkdir()
    for_db = tmp_path / "receipts"
    for_db.mkdir()
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setattr(push.utils, "storage_dir", lambda *_, **__: str(for_db))
    monkeypatch.setattr(push.utils, "task_dir", lambda task_id: str(task_root / task_id))
    monkeypatch.setattr(mobile_api, "_tasks_root", lambda: task_root)
    monkeypatch.setattr(mobile_api, "_job_index", {})
    monkeypatch.setattr(mobile_api, "_store", lambda: SimpleNamespace(
        get_user=lambda _: {"role": "editor", "name": push.WORKFLOW_NAME}))
    monkeypatch.setattr(mobile_api, "_settings", lambda *_, **__: {"news_duration_seconds": 45})
    monkeypatch.setattr(news_jobs, "_jobs", {})
    snapshots = {}
    monkeypatch.setattr(news_jobs, "_save", lambda task_id, fields: snapshots.update({task_id: fields}))
    monkeypatch.setattr(news_jobs, "get_status", snapshots.get)
    renders = []
    review_tasks = []
    monkeypatch.setattr(mobile_works, "enqueue", lambda folder: review_tasks.append(folder))
    monkeypatch.setattr(news_jobs._automatic_queue, "add_task", lambda _, task_id, job: renders.append(task_id))

    credential = tmp_path / "key"
    credential.write_text("a" * 64)
    monkeypatch.setattr(push, "CREDENTIAL", credential)
    headers = {"Authorization": "Bearer " + "a" * 64}
    app = Starlette(routes=push.routes(mobile_api))
    edge = "/api/mobile/v1/internal/wordpress/articles/123"
    url = "https://thais.com/news-123/"
    loopback = TestClient(app, client=("127.0.0.1", 1234))

    assert loopback.get(edge).status_code == 401
    assert TestClient(app, client=("192.0.2.4", 1234)).get(edge, headers=headers).status_code == 404
    assert loopback.get(edge, headers=headers).json() == {"state": "new"}
    for wrong in ("https://thais.com/news-124/", "https://other.example/news-123/", "https://thais.com:80/news-123/"):
        assert loopback.post(edge, headers=headers, json={"url": wrong}).status_code == 400
    related = "/api/mobile/v1/internal/wordpress/articles/124"
    for invalid in ([123], [124, 124], [False], ["124"]):
        assert loopback.post(edge, headers=headers, json={"url": url, "related_post_ids": invalid}).status_code == 400
    first = loopback.post(edge, headers=headers, json={"url": url, "related_post_ids": [124]}).json()
    task_id = first["id"]
    assert first["state"] == "processing" and renders == [task_id]
    editor = {"employee_id": "MK-6661986", "role": "editor", "workspace": "th"}
    outsider = {**editor, "role": "creator"}
    assert [job["id"] for job in mobile_api._list_jobs(editor, 20, automation_only=True)["jobs"]] == [task_id]
    assert not mobile_api._list_jobs(outsider, 20, automation_only=True)["jobs"]
    assert mobile_api._author_folder(task_id, editor, show_wordpress=True).name == task_id
    with pytest.raises(mobile_api.ApiError):
        mobile_api._author_folder(task_id, editor)
    assert loopback.post(edge, headers=headers, json={"url": url}).json() == first
    assert loopback.get(related, headers=headers).json() == first
    assert loopback.post(related, headers=headers, json={"url": "https://thais.com/news-124/"}).json() == first
    assert renders == [task_id]

    folder = task_root / task_id
    params = VideoParams.model_validate_json((folder / "news-job-request.json").read_text())
    assert news_author_review.assigned_owner(folder) == push.OWNER
    assert (folder / "wordpress-article-push").is_file() and not news_author_review.read(folder)
    assert news_jobs.wordpress_story_posts(folder) == (123, 124)
    assert params.news_source_url == url and not params.news_author_review and not params.video_materials
    assert params.news_title_tag == mobile_works.QUICK_TAG
    assert loopback.get(edge + "/preview", headers=headers).status_code == 409

    snapshots[task_id] = {"state": const.TASK_STATE_FAILED, "error": "图文快讯需要至少3张图片"}
    failed = loopback.post(edge, headers=headers, json={"url": url}).json()
    assert failed["id"] == task_id and failed["state"] == "failed" and "少于3张" in failed["reason"]
    response = loopback.post(related, headers=headers,
                             json={"url": "https://thais.com/news-124/", "retry_of": task_id}).json()
    retry = response["id"]
    assert retry != task_id and response["state"] == "processing"
    assert loopback.post(edge, headers=headers, json={"url": url, "retry_of": task_id}).json() == response
    assert renders == [task_id, retry]

    completed = task_root / retry
    assert news_jobs.wordpress_story_posts(completed) == (123, 124)
    (completed / "final-1.mp4").write_bytes(b"fixture clip")
    snapshots[retry] = {"state": const.TASK_STATE_COMPLETE, "video_subject": "泰国快讯标题"}
    push.deliver(retry)
    push.deliver(retry)
    assert mobile_works.is_work(completed) and mobile_works.is_automatic_work(completed)
    assert review_tasks == [completed]
    assert mobile_works._read(completed / mobile_works.WORK)["tag"] == mobile_works.QUICK_TAG
    assert not mobile_works._read(completed / mobile_works.WORK).get("shares")
    assert loopback.get(edge, headers=headers).json() == {"id": retry, "state": "in_works"}
    assert loopback.get(related, headers=headers).json() == {"id": retry, "state": "in_works"}
    assert loopback.post("/api/mobile/v1/internal/wordpress/articles/125", headers=headers, json={
        "url": "https://thais.com/news-125/", "related_post_ids": [123]}).json() == {"id": retry, "state": "in_works"}
    assert renders == [task_id, retry]
    preview = loopback.get(edge + "/preview", headers=headers).json()
    assert preview["id"] == retry and len(preview["ticket"]) == 43


@pytest.mark.parametrize("workflow_name", [push.WORKFLOW_NAME, push._LEGACY_WORKFLOW_NAME])
def test_automation_receipts_stay_in_work_detail_without_marking_staff_sent(monkeypatch, tmp_path, workflow_name):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    from app.services import mobile_postiz

    folder = tmp_path / "quick-work"
    folder.mkdir()
    (folder / "wordpress-article-push").touch()
    (folder / "news-owner").write_text(push.OWNER)
    (folder / "final-1.mp4").touch()
    mobile_works.push(folder, {"employee_id": push.OWNER}, "快讯标题")
    dog = {"by": "MK-6661986", "method": "weixiang", "platform": "小红书"}
    fb = {"by": workflow_name, "method": "postiz", "platform": "Facebook"}
    manual = {"by": "Jon", "method": "manual", "platform": "抖音"}
    mobile_works._update(folder, lambda row: row.update(shares=[dog]))
    monkeypatch.setattr(mobile_postiz, "confirmed_shares", lambda _: [fb])
    from app.services.news_country import NEWS_TIMEZONE
    import time

    editor = {"employee_id": "MK-6661986", "role": "editor"}
    now = time.time()
    assert mobile_works.item(folder, editor, now=now, zone=NEWS_TIMEZONE)["shares"][1] == fb
    assert mobile_works.listing(tmp_path, editor, show="unpublished")["works"][0]["shares"] == []
    assert not mobile_works.listing(tmp_path, editor, show="published")["works"]
    mobile_works._update(folder, lambda row: row["shares"].append(manual))
    assert not mobile_works.listing(tmp_path, editor, show="unpublished")["works"]
    assert mobile_works.listing(tmp_path, editor, show="published")["works"][0]["shares"][0]["platform"] == "抖音"


def test_automatic_facebook_sends_one_video_after_review_and_waits_for_receipt(monkeypatch, tmp_path):
    from contextlib import nullcontext
    from app.services import mobile_postiz

    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setattr(mobile_postiz.utils, "storage_dir", lambda *a, **kw: str(tmp_path))
    monkeypatch.setattr(mobile_postiz, "_config", lambda: ("fixture-secret", {"facebook": "page"}))
    monkeypatch.setattr(mobile_postiz, "_client", lambda _: nullcontext(SimpleNamespace(timeout=None)))
    monkeypatch.setattr(mobile_postiz, "_channels", lambda *_: [
        {"id": "page", "platform": "facebook", "name": "泰国中文社", "draft_only": False}])
    folder = tmp_path / "quick-work"
    folder.mkdir()
    marker = folder / push._FACEBOOK_PENDING
    marker.touch()
    (folder / "wordpress-article-push").touch()
    (folder / "news-owner").write_text(push.OWNER)
    video = folder / "final-1.mp4"
    video.touch()
    mobile_works.push(folder, {"employee_id": push.OWNER}, "快讯标题")
    monkeypatch.setattr(mobile_postiz, "_work", lambda _: (video, set()))
    submissions = []
    def send(record_id, secret, channel, text, file, pictures, owner, link, *, can_publish):
        assert can_publish() and channel["id"] == "page" and Path(file) == video and not pictures
        submissions.append(record_id)
        mobile_postiz._store(record_id, "submitted", remote_id="remote")
    monkeypatch.setattr(mobile_postiz, "_send", send)
    monkeypatch.setattr(mobile_postiz, "_refresh", lambda rows: mobile_postiz._store(
        rows[0]["id"], "published", remote_id="remote", permalink="https://www.facebook.com/example"))
    push._dispatch_facebook(folder)
    assert marker.is_file() and not submissions
    mobile_works._update(folder, lambda row: row.update(review={"state": "pass"}))
    push._dispatch_facebook(folder)
    assert marker.is_file() and len(submissions) == 1 and not mobile_postiz.confirmed_shares(folder)
    push._dispatch_facebook(folder)
    push._dispatch_facebook(folder)
    assert not marker.exists() and len(submissions) == 1
    assert mobile_postiz.confirmed_shares(folder)[0]["platform"] == "Facebook"


def test_new_kpos_works_auto_publish_only_after_pass_and_keep_confirmed_receipt(monkeypatch, tmp_path):
    from contextlib import closing, nullcontext
    import json
    import time
    from uuid import uuid4

    from app.services import mobile_postiz, news_author_review, news_military

    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setattr(mobile_postiz.utils, "storage_dir", lambda *a, **kw: str(tmp_path))
    monkeypatch.setattr(mobile_postiz, "_config", lambda: ("fixture-secret", {"facebook": "page"}))
    monkeypatch.setattr(mobile_postiz, "_client", lambda _: nullcontext(SimpleNamespace(timeout=None)))
    monkeypatch.setattr(mobile_postiz, "_channels", lambda *_: [
        {"id": "page", "platform": "facebook", "name": "泰国中文社", "draft_only": False}])
    cutoff = time.time() - 15
    with closing(mobile_postiz._db()) as db, db:
        db.execute("INSERT INTO settings VALUES(?,?)", (push._WORKS_FACEBOOK_AFTER, str(cutoff)))

    def work(state, uploaded, *, owner="MK-6661986", **fields):
        folder = tmp_path / str(uuid4())
        folder.mkdir()
        (folder / "news-owner").write_text(owner)
        (folder / "news-job-request.json").write_text(json.dumps({"news_finished_work": True,
                                                                 "video_subject": "编辑上传的视频"}))
        (folder / "final-1.mp4").touch()
        mobile_works.register(folder, now=uploaded)
        mobile_works._update(folder, lambda row: row.update(review={"state": state}, **fields))
        return folder

    passed = work("pass", cutoff + 1)
    held = work("look", cutoff + 1)
    ongoing = work("checking", cutoff + 1)
    blocked = work("block", cutoff + 1)
    old = work("pass", cutoff - 1)
    unadopted = work("pass", cutoff + 1, not_adopted=True)
    military = work("pass", cutoff + 1, owner=news_military.OWNER)
    news_author_review.write(military, {"takeover": {"owner": "MK-6661986"}})
    tagged = [work("pass", cutoff + 1, tag=tag) for tag in ("军事", "軍事")]
    queued = []
    monkeypatch.setattr(push, "_facebook_worker", SimpleNamespace(
        submit=lambda dispatch, folder, **kwargs: queued.append(folder)))
    for folder in (military, *tagged, passed):
        push.notify_work_ready(folder)
    assert queued == [passed]
    queued.clear()
    push.recover_deliveries(tmp_path)
    assert military not in queued and all(folder not in queued for folder in tagged)
    assert passed in queued

    reclassified = work("pass", cutoff + 1)
    submissions = []

    def send(record_id, secret, channel, text, file, pictures, owner, link, *, can_publish):
        assert can_publish() and owner == "MK-6661986"
        if file.parent == reclassified:
            mobile_works._update(reclassified, lambda row: row.update(tag="军事"))
            assert not can_publish()
            mobile_postiz._store(record_id, "skipped")
            return
        assert channel["platform"] == "facebook" and text == "编辑上传的视频 #泰国中文社"
        submissions.append(file.parent)
        mobile_postiz._store(record_id, "submitted", remote_id="remote")

    monkeypatch.setattr(mobile_postiz, "_send", send)
    monkeypatch.setattr(mobile_postiz, "_refresh", lambda rows: mobile_postiz._store(
        rows[0]["id"], "published", remote_id="remote", permalink="https://www.facebook.com/example"))
    monkeypatch.setattr(mobile_postiz.mobile_facebook.meta, "own_page", lambda: False)
    monkeypatch.setattr(mobile_postiz.api, "_tasks_root", lambda: tmp_path)
    for folder in (held, ongoing, blocked, old, unadopted, military, *tagged, reclassified, passed):
        push._dispatch_facebook(folder, uploaded_work=True)
    assert submissions == [passed]
    with closing(mobile_postiz._db()) as db:
        assert {row[0] for row in db.execute("SELECT content_id FROM publications")} == {
            "work:" + passed.name, "work:" + reclassified.name}
    assert not mobile_postiz.confirmed_shares(passed)
    push._dispatch_facebook(passed, uploaded_work=True)
    push._dispatch_facebook(passed, uploaded_work=True)
    assert submissions == [passed]
    [receipt] = mobile_postiz.confirmed_shares(passed)
    assert (receipt["platform"], receipt["by"]) == ("Facebook", push._WORKS_FACEBOOK_ACTOR)


def test_vietnam_new_works_and_news_have_independent_publication_targets(monkeypatch, tmp_path):
    from contextlib import closing, nullcontext
    import time
    from uuid import uuid4

    from app.services import mobile_postiz as postiz

    key = tmp_path / "key"
    key.write_text("fixture-secret")
    monkeypatch.setenv("KPOS_WORKSPACE", "vn")
    monkeypatch.setenv("KPOS_POSTIZ_KEY_FILE", str(key))
    monkeypatch.setenv("KPOS_POSTIZ_FACEBOOK_CHANNEL", "thai-page")
    assert not postiz.configured()
    monkeypatch.setenv("KPOS_VN_POSTIZ_FACEBOOK_CHANNEL", "vn-page")
    monkeypatch.setenv("KPOS_VN_POSTIZ_TIKTOK_BUSINESS_CHANNEL", "vn-tiktok")
    monkeypatch.setenv("KPOS_VN_WORDPRESS_OWNER", "MK-2204567")
    monkeypatch.setattr(postiz.utils, "storage_dir", lambda *a, **kw: str(tmp_path))
    monkeypatch.setattr(postiz, "_client", lambda _: nullcontext(SimpleNamespace(timeout=None)))
    monkeypatch.setattr(postiz, "_channels", lambda _, ids: [
        {"id": channel, "platform": platform, "name": "越南中文社", "draft_only": False}
        for platform, channel in ids.items()])
    assert postiz._config()[1] == {"facebook": "vn-page", "tiktok-business": "vn-tiktok"}
    cutoff = time.time() - 60
    with closing(postiz._db()) as db, db:
        db.execute("INSERT INTO settings VALUES(?,?)", (push._WORKS_VIETNAM_AFTER, str(cutoff)))
        db.execute("INSERT INTO settings VALUES(?,?)", (push._WORKS_VIETNAM_TIKTOK_AFTER, str(cutoff + 10)))

    def work(when, state, *, article=False, uploaded=False):
        folder = tmp_path / str(uuid4())
        folder.mkdir()
        owner = push._article_owner() if article else "MK-6623456"
        (folder / "news-owner").write_text(owner)
        (folder / "final-1.mp4").touch()
        if uploaded:
            (folder / "news-job-request.json").write_text('{"news_finished_work":true}')
        if article:
            (folder / "wordpress-article-push").write_text("[123,124]")
            (folder / push._FACEBOOK_PENDING).touch()
        mobile_works.push(folder, {"employee_id": owner}, "越南新闻", now=when)
        mobile_works._update(folder, lambda record: record.update(review={"state": state}))
        return folder

    passed = work(cutoff + 11, "checking", uploaded=True)
    before_tiktok = work(cutoff + 1, "look", uploaded=True)
    held = work(cutoff + 1, "look")
    old = work(cutoff - 1, "pass")
    article = work(cutoff + 1, "pass", article=True)
    held_article = work(cutoff + 1, "look", article=True)
    monkeypatch.setattr(postiz.api, "_tasks_root", lambda: tmp_path)
    monkeypatch.setattr(postiz.mobile_facebook.meta, "own_page", lambda: False)
    with pytest.raises(postiz.api.ApiError):
        postiz._work(passed.name)
    monkeypatch.setattr(push, "_facebook_worker", SimpleNamespace(submit=lambda fn, *a, **kw: fn(*a, **kw)))
    submitted = []

    def send(record, secret, channel, message, video, *args, can_publish):
        assert can_publish() and message == "越南新闻 #越南中文社"
        submitted.append((video.parent, channel["id"]))
        postiz._store(record, "submitted", remote_id=channel["id"])

    def receipt(rows):
        for row in rows:
            if row["platform"] == "facebook":
                postiz._store(row["id"], "published", remote_id=row["remote_id"],
                              permalink="https://www.facebook.com/reel/123")

    monkeypatch.setattr(postiz, "_send", send)
    monkeypatch.setattr(postiz, "_refresh", receipt)
    for folder in (held, old, held_article, article):
        push.notify_work_ready(folder)
    for folder in (before_tiktok, passed, passed):
        push.notify_uploaded_work(folder)
    assert submitted == [(article, "vn-page"), (before_tiktok, "vn-page"), (passed, "vn-page"), (passed, "vn-tiktok")]
    [share] = postiz.confirmed_shares(passed)
    assert (share["platform"], share["permalink"]) == ("Facebook", "https://www.facebook.com/reel/123")
    from app.services.news_country import NEWS_TIMEZONE

    detail = mobile_works.item(passed, {"employee_id": "MK-6623456"}, now=time.time(), zone=NEWS_TIMEZONE)
    assert detail["shares"] == [share]
    with closing(postiz._db()) as db:
        assert {tuple(row) for row in db.execute("SELECT platform,state FROM publications WHERE content_id=?",
                                                ("work:" + passed.name,))} == {
            ("facebook", "published"), ("tiktok-business", "submitted")}


def test_vietnam_wordpress_accepts_only_its_own_site_after_facebook_is_configured(monkeypatch, tmp_path):
    from app.services import mobile_postiz

    monkeypatch.setenv("KPOS_WORKSPACE", "vn")
    monkeypatch.setenv("KPOS_VN_WORDPRESS_OWNER", "MK-2204567")
    credential = tmp_path / "key"
    credential.write_text("a" * 64)
    monkeypatch.setattr(push, "CREDENTIAL", credential)
    monkeypatch.setattr(mobile_postiz, "_enabled", lambda: True)
    monkeypatch.setattr(mobile_postiz, "_config", lambda: ("", {}))
    deliveries = []

    def submit(api, post_id, retry, related):
        deliveries.append((post_id, related))
        return {"id": "fixture", "state": "processing"}

    monkeypatch.setattr(push, "_submit", submit)
    client = TestClient(Starlette(routes=push.routes(mobile_api)), client=("127.0.0.1", 1234))
    edge = "/api/mobile/v1/internal/wordpress/articles/123"
    headers = {"Authorization": "Bearer " + "a" * 64}
    article = {"url": "https://yuenan.com/news-123/", "related_post_ids": [124]}
    assert client.post(edge, headers=headers, json=article).status_code == 503
    monkeypatch.setattr(mobile_postiz, "_config", lambda: ("fixture-secret", {"facebook": "vn-page"}))
    assert client.post(edge, headers=headers, json={"url": "https://thais.com/news-123/"}).status_code == 400
    assert client.post(edge, headers=headers, json=article).json()["state"] == "processing"
    assert deliveries == [(123, (124,))]


@pytest.mark.parametrize(("files", "photos", "story"), [
    ([], 2, False), ([], 3, False), (["scene.mp4"], 2, False), ([], 2, True)])
def test_wordpress_picture_threshold_and_flexible_duration(monkeypatch, tmp_path, files, photos, story):
    from app.services import news_images, news_material_search, news_quick_footage

    (tmp_path / "wordpress-article-push").touch()
    if story:
        (tmp_path / "wordpress-article-push").write_text("[123, 124]")
    monkeypatch.setattr(news, "SITE_HOST", "thais.com")
    monkeypatch.setattr(news.utils, "task_dir", lambda _: str(tmp_path))
    monkeypatch.setattr(news.utils, "storage_dir", lambda *_, **__: str(tmp_path))
    urls = [f"https://thais.com/image-{i}.jpg" for i in range(photos)]
    article = {"title": "泰国快讯标题", "text": "泰国官方通报事件进展。", "image_urls": urls}
    prior_photo = "https://thais.com/earlier.jpg"
    earlier = {"title": "泰国此前提议", "text": "泰方上周提议暂停采矿六个月。", "image_urls": [urls[0], prior_photo]}
    monkeypatch.setattr(news, "extract_article",
                        lambda source, **_: earlier if source.endswith("news-124/") else article)
    monkeypatch.setattr(news, "translate_article", lambda source, *_, **__: source)
    searches = []
    monkeypatch.setattr(news_material_search, "production_leads", lambda source, *_, **__: searches.append(source["text"]) or [])
    def verified_footage(*_, allow_youtube):
        assert allow_youtube
        return files

    monkeypatch.setattr(news_quick_footage, "for_production", verified_footage)
    monkeypatch.setattr(news, "download_images", lambda data: data["image_urls"])
    monkeypatch.setattr(news, "distinct_article_images", lambda images: list(dict.fromkeys(images)))
    monkeypatch.setattr(news_images, "select_news_images", lambda _, images, *a, **kw: images)
    monkeypatch.setattr(news, "topic_photo_urls", lambda *_, **__: [])
    planned = []
    def write_pasted_text(settings, progress, *, save_draft=None, combined_story=False,
                          verify_spoken=False, flexible_length=False):
        assert settings.news_manual_rewrite
        assert flexible_length
        assert combined_story == story and verify_spoken != story
        assert settings.video_subject == article["title"]
        assert article["text"] in settings.news_manual_text
        if story:
            assert settings.news_manual_text.index(article["text"]) < settings.news_manual_text.index(earlier["text"])
        else:
            assert settings.news_manual_text == article["text"]
        planned.append(settings.news_duration_seconds)
        return settings.news_manual_text, settings.video_subject

    monkeypatch.setattr(news, "draft_manual_text", write_pasted_text)
    monkeypatch.setattr(news, "draft_script", lambda *a, **kw: pytest.fail("Website pushes use the pasted-text writer"))
    monkeypatch.setattr(news, "_display_news_title", lambda article, _: article["title"])
    monkeypatch.setattr(news, "_prepare_cover_and_title", lambda title, _, images, **kw: (images, title))
    monkeypatch.setattr(news, "prepare_cards", lambda article, images, _: [{"url": name} for name in images])
    monkeypatch.setattr(news, "cover_or_none", lambda *_, **__: None)
    params = VideoParams(video_subject="source", news_source_url="https://thais.com/news-123/", news_visual_effects=True)
    seconds = news_quick_footage.FLASH_MAX_SECONDS - 1
    if not files and photos < 3 and not story:
        with pytest.raises(news.NewsImportError, match="图文快讯需要至少3张"):
            news.prepare_video_params(params, task_id="article")
    else:
        prepared = news.prepare_video_params(params, task_id="article")
        assert prepared.news_duration_seconds == seconds and prepared.news_footage_files == files
        assert [material.url for material in prepared.video_materials] == urls[:2]
        assert bool((prepared.video_materials[0].source_info or {}).get("quick_verified_footage")) == bool(files)
    assert len(searches) == 1 and planned == ([seconds] if files or photos >= 3 or story else [])
    assert (earlier["text"] in searches[0]) == story


def test_thai_flash_keeps_short_source_grounded_copy_below_the_ceiling(monkeypatch):
    monkeypatch.setattr(news, "SITE_HOST", "thais.com")
    short = "曼谷市政府表示，周日上午将封闭部分道路，为排水设施安排例行维修。施工结束后，道路将恢复通行。"
    article = {"title": "曼谷安排道路临时维修", "text": short, "_kpos_flexible_flash": True}
    prompts = []

    def write(_context, requirements, **_options):
        prompts.append(requirements)
        return short

    monkeypatch.setattr(news, "_request_narration", write)
    script = news.draft_script(article, 49, "2026-12-10", upload_voice_rate=1.05, defer_review=True)
    assert script == short + news.report_footer("2026-12-10")
    assert len(prompts) == 1
    assert "按内容定长" in prompts[0] and "约44秒" not in prompts[0]


def test_automatic_wordpress_ignores_polluted_aliases_and_counts_only_today(tmp_path, monkeypatch):
    from contextlib import closing
    from datetime import datetime, timedelta
    import json
    import os
    from uuid import uuid4

    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setattr(push.utils, "storage_dir", lambda *_, **__: str(tmp_path))
    monkeypatch.setattr(push.utils, "task_dir", lambda task: str(tmp_path / task))
    monkeypatch.setattr(mobile_api, "_store", lambda: SimpleNamespace(
        get_user=lambda _: {"role": "editor", "name": push.WORKFLOW_NAME}))
    monkeypatch.setattr(mobile_api, "_settings", lambda *_, **__: {"news_duration_seconds": 30})
    now = datetime.now(push._THAILAND).replace(hour=13, minute=0)
    yesterday = (now - timedelta(days=1)).timestamp()
    old = str(uuid4())
    folder = tmp_path / old
    folder.mkdir()
    (folder / "wordpress-article-push").write_text("[501, 502]")
    request = folder / "news-job-request.json"
    request.write_text("{}")
    os.utime(request, (yesterday, yesterday))
    (folder / "final-1.mp4").write_bytes(b"old finished news")
    (folder / "work.json").write_text(json.dumps({"uploaded_at": yesterday, "pushed": True}))
    states = {old: {"state": const.TASK_STATE_COMPLETE}}

    def submit(task, params, owner, *, automatic, wordpress_article, wordpress_posts):
        assert automatic and wordpress_article
        target = tmp_path / task
        target.mkdir()
        (target / "news-job-request.json").write_text(params.model_dump_json())
        os.utime(target / "news-job-request.json", (now.timestamp(), now.timestamp()))
        (target / "wordpress-article-push").write_text(json.dumps(wordpress_posts))
        states[task] = {"state": const.TASK_STATE_PROCESSING}

    monkeypatch.setattr(news_jobs, "get_status", states.get)
    monkeypatch.setattr(news_jobs, "submit_generation", submit)
    with closing(push._database()) as db, db:
        push._associate(db, (501, 502, 712, 713), old)
        assert push._automatic_task(db, (712, 713), 102) is None
    assert push._quota(now.timestamp()) == {"state": "quota", "completed": 0, "pending": 0}

    prior = push._submit(mobile_api, 501, None, (502,), automatic_event=101)
    assert prior == {"id": old, "state": "in_works"}
    airport = push._submit(mobile_api, 712, None, (713,), automatic_event=102)
    assert airport["id"] != old and airport["state"] == "processing" and airport["submitted"]
    assert push._submit(mobile_api, 714, None, (712,), automatic_event=102) == {
        "id": airport["id"], "state": "processing",
    }
    independent = push._submit(mobile_api, 717, None, (712,), automatic_event=103)
    assert independent["id"] not in {old, airport["id"]}
    assert push._original_posts(independent["id"]) == (717,)
    with closing(push._database()) as db:
        assert push._task_id(db, 712) == airport["id"]
        assert push._task_id(db, 501) == old
    assert push._quota(now.timestamp()) == {"state": "quota", "completed": 0, "pending": 2}

    current = tmp_path / airport["id"]
    (current / "work.json").write_text(json.dumps({"uploaded_at": now.timestamp(), "pushed": True}))
    assert push._quota(now.timestamp()) == {"state": "quota", "completed": 1, "pending": 1}
