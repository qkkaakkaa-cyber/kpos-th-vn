from hashlib import sha256
import importlib
import json
import threading
import time
from unittest.mock import patch
from uuid import uuid4

from PIL import Image
import pytest

from app.models import const
from app.services import news_material_review as review, webui_task


SCRIPT = "曼谷警方在公寓查获125罐笑气，并将涉案男子移交当地警察局继续处理。"


@pytest.fixture
def owned_review(tmp_path, monkeypatch):
    def storage(name, create=False):
        path = tmp_path / name
        if create:
            path.mkdir(parents=True, exist_ok=True)
        return str(path)
    monkeypatch.setattr(review.utils, "storage_dir", storage)
    identity = str(uuid4())
    folder = tmp_path / "local_videos/news-reviews" / identity
    folder.mkdir(parents=True)
    picture = folder / "image.jpg"
    Image.new("RGB", (320, 180), "red").save(picture)
    candidate = {"id": uuid4().hex, "kind": "image", "platform": "泰国中文社",
                 "title": "警方查获笑气", "source_url": "https://thais.com/news-1/",
                 "date": "2026-10-21", "publisher": "泰国中文社",
                 "file": str(picture), "poster": str(picture), "duration": 0,
                 "sha256": sha256(picture.read_bytes()).hexdigest(),
                 "poster_sha256": sha256(picture.read_bytes()).hexdigest(),
                 "review": "same_event", "reason": "画面文字与具体查获事件对应。"}
    record = {"id": identity, "owner": review._owner("employee-a"), "created_at": time.time(),
              "script": SCRIPT, "digest": review.script_digest(SCRIPT), "event_date": "",
              "research_version": review.CASE_REVIEW_VERSION,
              "status": "ready", "percent": 100, "phase": "等待确认", "candidates": [candidate]}
    review._save(record)
    yield record


@pytest.mark.parametrize("url", [
    "https://www.facebook.com/thairath/videos/123", "https://www.facebook.com/reel/123",
    "https://www.facebook.com/watch/?v=123", "https://fb.watch/abc/",
    "https://www.tiktok.com/@news/video/123456789", "https://vm.tiktok.com/Zabc/",
    "https://x.com/ThaiPBS/status/123456789", "https://twitter.com/ThaiPBS/status/123456789/video/1",
])
def test_concrete_public_social_links_are_supported(url):
    assert review.media_url(url)[0] == url


@pytest.mark.parametrize("url", [
    "https://tiktok.com.evil.test/@news/video/123", "https://127.0.0.1/video/123",
    "https://user:password@www.facebook.com/reel/123", "http://www.facebook.com/reel/123",
    "https://www.tiktok.com/@news", "https://www.facebook.com/thairath",
    "https://www.tiktok.com:8080/@news/video/123", "file:///tmp/test.mp4",
    "https://x.com.evil.test/user/status/123", "https://x.com/user", "https://x.com/i/lists/123",
])
def test_other_hosts_credentials_and_profile_playlists_are_rejected(url):
    with pytest.raises(ValueError):
        review.media_url(url)


def test_refresh_reads_saved_result_without_search_or_generation(owned_review):
    with patch.object(review, "_search_web") as search, patch.object(webui_task.tm, "start") as generate:
        assert review.get_review(owned_review["id"], "employee-a")["status"] == "ready"
        assert review.get_review(owned_review["id"], "employee-a")["candidates"]
        assert review.get_review(owned_review["id"], "employee-b") is None
    search.assert_not_called()
    generate.assert_not_called()


@pytest.mark.parametrize("change", ["script", "owner", "empty", "other_asset", "ad", "uncertain"])
def test_confirmation_rejects_stale_or_unowned_or_unusable_materials(owned_review, change):
    script, owner = SCRIPT, "employee-a"
    selected = [{"id": owned_review["candidates"][0]["id"]}]
    if change == "script":
        script += "此案仍在调查。"
    elif change == "owner":
        owner = "employee-b"
    elif change == "empty":
        selected = []
    elif change == "other_asset":
        selected = [{"id": uuid4().hex}]
    else:
        owned_review["candidates"][0]["review"] = change
        review._save(owned_review)
    with pytest.raises(ValueError):
        review.confirm_selection(owned_review["id"], owner, script, selected, str(uuid4()), 45)


def test_confirmation_is_a_snapshot_and_makes_no_paid_generation_call(owned_review):
    task_id = str(uuid4())
    selected = [{"id": owned_review["candidates"][0]["id"]}]
    with patch.object(webui_task.tm, "start") as start:
        capability = review.confirm_selection(owned_review["id"], "employee-a", SCRIPT, selected, task_id, 45)
    start.assert_not_called()
    params = review.ReviewedVideoParams(video_subject="unused", video_script=SCRIPT, news_review_id=capability)
    with (patch.object(review.news, "prepare_cards", return_value=[{"provider": "local", "url": "card.png"}]),
          patch.object(review, "_editorial_review", return_value=[]) as editorial):
        prepared = review.prepare_confirmed_params(params, task_id)
    editorial.assert_called_once()
    assert prepared.video_script == SCRIPT
    assert prepared.video_subject == SCRIPT.rstrip("。")
    assert prepared.video_materials[0].source_info["reviewed_script_asset"] is True
    assert prepared.news_facebook_search is False
    assert prepared.news_source_url is None


@pytest.mark.parametrize("change", ["no_confirmation", "changed_script", "other_task", "file_changed"])
def test_worker_rejects_invalid_confirmation_before_entering_tts_pipeline(owned_review, change):
    task_id = str(uuid4())
    capability = owned_review["id"] + "." + uuid4().hex
    if change != "no_confirmation":
        capability = review.confirm_selection(owned_review["id"], "employee-a", SCRIPT,
                                              [{"id": owned_review["candidates"][0]["id"]}], task_id, 45)
    params = review.ReviewedVideoParams(video_subject="fixture", video_script=SCRIPT, news_review_id=capability)
    if change == "changed_script":
        params.video_script += "另有发现。"
    elif change == "other_task":
        task_id = str(uuid4())
    elif change == "file_changed":
        from pathlib import Path
        Path(owned_review["candidates"][0]["file"]).write_bytes(b"different content")
    with patch.object(webui_task.tm, "_run_pipeline") as start:
        result = webui_task._run_generation(task_id, params, capture_logs=False)
    assert result["state"] == const.TASK_STATE_FAILED
    start.assert_not_called()


def test_only_explicit_confirmed_record_reaches_generation(owned_review):
    task_id = str(uuid4())
    capability = review.confirm_selection(owned_review["id"], "employee-a", SCRIPT,
                                          [{"id": owned_review["candidates"][0]["id"]}], task_id, 45)
    params = review.ReviewedVideoParams(video_subject="fixture", video_script=SCRIPT, news_review_id=capability)
    with (patch.object(review.news, "prepare_cards", return_value=[{"provider": "local", "url": "card.png"}]),
          patch.object(review, "_editorial_review", return_value=[]),
          patch.object(webui_task.tm, "_run_pipeline", return_value={"ok": True}) as start):
        assert webui_task._run_generation(task_id, params, capture_logs=False) == {"ok": True}
    assert start.call_count == 1
    assert start.call_args.args[1].video_materials[0].source_info["id"] == owned_review["candidates"][0]["id"]


def test_search_runs_video_first_excludes_ad_and_does_not_start_tts(owned_review):
    record = {**owned_review, "status": "searching", "candidates": []}
    event = threading.Event()
    video = {**owned_review["candidates"][0], "kind": "video", "platform": "TikTok"}
    ad = {**owned_review["candidates"][0], "id": uuid4().hex, "review": "ad"}
    def search(query, _settings):
        if "site:tiktok.com" in query:
            return [{"url": "https://www.tiktok.com/@news/video/123"}]
        if "site:thais.com" in query:
            return [{"url": "https://thais.com/news-1/"}]
        return []
    with (patch.object(review.llm, "_generate_response", return_value='{"thai":"ตำรวจ ก๊าซหัวเราะ 125","chinese":"曼谷 笑气 125"}'),
          patch.object(review, "_search_web", side_effect=search) as search_api,
          patch.object(review, "_video_candidate", return_value=video),
          patch.object(review, "_photo_candidates", return_value=[ad, owned_review["candidates"][0]]),
          patch.object(webui_task.tm, "start") as start):
        review._run_search(record, {}, event)
    assert search_api.call_count == 5
    queries = [call.args[0] for call in search_api.call_args_list]
    assert "site:thais.com 曼谷 笑气 125" in queries
    assert "site:tiktok.com ตำรวจ ก๊าซหัวเราะ 125" in queries
    assert any("ThaiCrime.Net" in query and "RoyalthaiPoliceTV" in query for query in queries)
    saved = review.get_review(record["id"], "employee-a")
    assert saved["status"] == "ready"
    assert saved["candidates"][0]["kind"] == "video"
    assert all(row["review"] != "ad" for row in saved["candidates"])
    assert saved["excluded"] == 1
    start.assert_not_called()


def test_cancel_is_scoped_to_the_owner(owned_review):
    identity = owned_review["id"]
    owned_review["status"] = "searching"
    review._save(owned_review)
    event = threading.Event()
    with patch.dict(review._running, {identity: event}):
        assert not review.cancel_search(identity, "employee-b")
        assert not event.is_set()
        assert review.cancel_search(identity, "employee-a")
        assert event.is_set()
    assert review.get_review(identity, "employee-a")["status"] == "cancelled"


def test_hot_update_preserves_pending_search_registry_and_executor():
    identity = str(uuid4())
    event = threading.Event()
    pool, registry, lock = review._pool, review._running, review._lock
    review._running[identity] = event
    try:
        importlib.reload(review)
        assert review._pool is pool and review._running is registry and review._lock is lock
        assert review._running[identity] is event
    finally:
        review._running.pop(identity, None)


def test_case_draft_keeps_its_factual_sources_and_original_report_date():
    source = SCRIPT + "泰国中文社10月23日报道。"
    facts = {"facts": [
        {"text": "曼谷警方查获125罐笑气", "source_id": "input", "evidence": "警方在公寓查获125罐笑气", "section": "核心进展"},
        {"text": "警方称，此前接到居民举报", "source_id": "S1", "evidence": "警方称，此前接到居民举报", "section": "起因"},
    ]}
    draft, audit = review._validate_case_draft(facts, source, [{"id": "S1", "text": "警方称，此前接到居民举报，随后开展调查。"}])
    assert draft.endswith("泰国中文社10月23日报道。")
    assert "居民举报" in draft and audit[1]["source_id"] == "S1"


@pytest.mark.parametrize("change", ["invented_source", "invented_evidence", "opaque_grade"])
def test_case_draft_cannot_fill_a_background_gap_without_evidence(change):
    fact = {"text": "曼谷警方查获125罐笑气", "source_id": "input", "evidence": "警方在公寓查获125罐笑气"}
    if change == "invented_source":
        fact["source_id"] = "S999"
    elif change == "invented_evidence":
        fact["evidence"] = "警方收到居民举报后调查"
    else:
        fact["text"] = "泰柬关系为1.5级"
    with pytest.raises(ValueError):
        review._validate_case_draft({"facts": [fact]}, SCRIPT, [])


def test_case_draft_rejects_a_number_added_to_an_otherwise_real_quote():
    with pytest.raises(ValueError, match="数字"):
        review._validate_case_draft({"facts": [{"text": "警方依1976年药品法提出指控", "source_id": "input",
                                               "evidence": "警方在公寓查获125罐笑气"}]}, SCRIPT, [])


def test_researched_narration_enforces_target_length_including_signoff():
    sentence = "警方接报后开展调查。" * 10
    fact = {"text": sentence, "source_id": "S1", "evidence": sentence}
    with pytest.raises(ValueError, match="字数上限396字"):
        review._validate_case_draft({"facts": [fact] * 4}, SCRIPT,
                                    [{"id": "S1", "text": sentence}], allow_input=False)


def test_independent_case_fact_check_requires_boolean_approval():
    with patch.object(review.llm, "_generate_response", return_value='{"valid": "true"}'):
        with pytest.raises(ValueError, match="逐句核对"):
            review._check_case_facts(SCRIPT, [], SCRIPT, [], {})
    with patch.object(review.llm, "_generate_response", return_value='{"valid": true, "issues": []}'):
        review._check_case_facts(SCRIPT, [], SCRIPT, [], {})


def test_manual_mode_can_request_90_seconds_even_with_a_cached_base_schema():
    params = review.ReviewedVideoParams(video_subject="fixture", news_review_id="fixture", news_duration_seconds=90)
    assert params.news_duration_seconds == 90


def test_picture_search_reviews_past_promotions_before_finding_actual_news(tmp_path):
    originals = []
    for index in range(6):
        path = tmp_path / f"original-{index}.jpg"
        Image.new("RGB", (320, 180), (index * 35, 20, 80)).save(path)
        originals.append(str(path))
    article = {"title": "警方查获笑气", "url": "https://thais.com/news-1/", "text": SCRIPT,
               "published_date": "2026-10-21", "image_urls": ["image-" + str(i) for i in range(6)]}
    calls = []
    def inspect(_provider, _model, _endpoint, _key, _context, pictures):
        calls.append(len(pictures))
        return {"images": [{"index": i + 1, "kind": "ad" if len(pictures) == 4 else "news",
                             "evidence": "警方在公寓查获125罐笑气", "reason": "配图核对"} for i in range(len(pictures))]}
    with (patch.object(review.news, "extract_article", return_value=article),
          patch.object(review.news, "download_images", return_value=originals),
          patch.object(review.news.news_images, "_review_response", side_effect=inspect)):
        candidates = review._photo_candidates({"url": article["url"]}, tmp_path, SCRIPT, "", {"llm_provider": "moonshot"})
    assert sorted(calls) == [2, 4]
    assert [row["review"] for row in candidates] == ["ad"] * 4 + ["same_event"] * 2


def test_background_research_does_not_fetch_unknown_or_private_sources():
    with patch.object(review.news, "_fetch") as fetch:
        with pytest.raises(ValueError):
            review._background_article({"url": "https://127.0.0.1/private"})
        with pytest.raises(ValueError):
            review._background_article({"url": "https://thais.com.evil.test/story"})
    fetch.assert_not_called()


def test_research_fetches_source_script_urls_first_and_never_promotes_input_to_evidence():
    url = "https://thais.com/news-234128/"
    article = {
        "title": "辩论方案仍待协商", "url": url, "published_date": "2026-10-25",
        "text": "政府提出从3天增至4天的不信任辩论方案。具体辩论日期仍须三方党鞭协商，尚未最终确定。",
    }
    unverified = "来稿声称已经确定日期，但尚无核实依据。"
    record = {
        "source_script": f"来源：{url}。{unverified}泰国中文社10月25日报道。",
        "clues": f"同一来源（{url}），以及https://thais.com.evil.test/story。",
    }
    payload = {"facts": [
        {"text": "政府提出从3天增至4天的不信任辩论方案", "source_id": "S1",
         "evidence": "政府提出从3天增至4天的不信任辩论方案"},
        {"text": "具体辩论日期仍须三方党鞭协商，尚未最终确定", "source_id": "S1",
         "evidence": "具体辩论日期仍须三方党鞭协商，尚未最终确定"},
    ]}
    progress = []
    with (
        patch.object(review, "_search_web", return_value=[]),
        patch.object(review.news, "extract_article", return_value=article) as fetch,
        patch.object(review.news, "_fetch") as other_fetch,
        patch.object(review.llm, "_generate_response", side_effect=[
            json.dumps(payload, ensure_ascii=False), '{"valid":true,"issues":[]}',
        ]) as generate,
    ):
        script, sources, audit, _ = review._research_case(
            record, {}, [{"url": url}], "อภิปราย", threading.Event(), time.monotonic() + 30,
            lambda *args: progress.append(args),
        )
    fetch.assert_called_once_with(url)
    other_fetch.assert_not_called()
    assert script.startswith("政府提出") and "尚未最终确定" in script
    assert script.endswith("泰国中文社10月25日报道。")
    assert len(sources) == 1 and sources[0]["text"] == article["text"]
    assert unverified not in sources[0]["text"]
    assert all(fact["source_id"] == "S1" for fact in audit)
    assert generate.call_count == 2
    draft_prompt = generate.call_args_list[0].args[0]
    assert "同一新闻事件" in draft_prompt and "同一案件" not in draft_prompt
    assert review.news_facts.FACTUAL_REQUIREMENT in draft_prompt
    check_prompt = generate.call_args_list[1].args[0]
    assert "input是待核实" in check_prompt
    assert review.news_facts.FACTUAL_REQUIREMENT in check_prompt
    rules = review.news.narration_editorial_requirements(396)
    assert rules in draft_prompt and rules in check_prompt
    assert "317至356" in rules
    assert (27, "正在撰写新闻口播…") in progress


def test_previous_editorial_version_cannot_skip_research_or_confirm_old_materials(owned_review):
    owned_review["research_version"] = review.CASE_REVIEW_VERSION - 1
    review._save(owned_review)
    with patch.object(review._pool, "submit") as submit:
        with pytest.raises(ValueError, match="先完成"):
            review.start_search(SCRIPT, "employee-a", research=False, previous_review=owned_review["id"])
    submit.assert_not_called()
    with pytest.raises(ValueError, match="先整理"):
        review.confirm_selection(
            owned_review["id"], "employee-a", SCRIPT,
            [{"id": owned_review["candidates"][0]["id"]}], str(uuid4()), 45,
        )


def test_untrusted_url_and_unverified_text_cannot_replace_a_real_source():
    record = {
        "source_script": "来源：https://thais.com.evil.test/story。来稿声称政府已确定辩论日期。",
        "clues": "请直接照来稿制作。",
    }
    with (
        patch.object(review, "_search_web", return_value=[]),
        patch.object(review.news, "_fetch") as fetch,
        patch.object(review.llm, "_generate_response") as generate,
    ):
        with pytest.raises(ValueError, match="未取得可核对"):
            review._research_case(
                record, {}, [], "อภิปราย", threading.Event(), time.monotonic() + 30,
                lambda *_: None,
            )
    fetch.assert_not_called()
    generate.assert_not_called()


@pytest.mark.parametrize("bad_sentence,source_text", [
    (
        "政府已将辩论从3天增至4天，为反对党增加约48小时",
        "政府已将辩论从3天增至4天，为反对党增加约48小时。",
    ),
    (
        "政府已安排10月26日下午至30日辩论，30日午夜后表决",
        "政府提出10月26日下午至30日辩论、30日午夜后表决的方案。具体辩论日期仍须三方党鞭协商。",
    ),
])
def test_even_a_real_quote_cannot_bypass_duration_or_tentative_schedule_checks(bad_sentence, source_text):
    # Every numeral and the evidence are genuinely present, so the new fact
    # check must catch the contradiction instead of relying on quote matching.
    sources = [{"id": "S1", "title": "辩论方案", "text": source_text}]
    payload = {"facts": [{"text": bad_sentence, "source_id": "S1", "evidence": source_text}]}
    with pytest.raises(ValueError, match="新闻事实表述未通过"):
        review._validate_case_draft(payload, "待核实的辩论新闻", sources, allow_input=False)
    with patch.object(review.llm, "_generate_response") as check:
        with pytest.raises(ValueError, match="新闻事实表述未通过"):
            review._check_case_facts(bad_sentence, payload["facts"], "来稿中也这样写", sources, {})
    check.assert_not_called()


def test_final_research_error_preserves_the_concrete_reason_and_bounds_its_length():
    url = "https://thais.com/news-234128/"
    record = {"source_script": f"请核对同一新闻事件。来源：{url}。", "clues": ""}
    article = {"title": "辩论日期", "url": url, "text": "具体日期仍待协商。"}
    reason = "具体日期仍待协商，不能说成已确定。" + "核对依据" * 400
    with (
        patch.object(review, "_search_web", return_value=[]),
        patch.object(review, "_background_article", return_value=article),
        patch.object(review.llm, "_generate_response", return_value='{"facts":[]}') as generate,
        patch.object(review, "_validate_case_draft", side_effect=ValueError(reason)),
    ):
        with pytest.raises(ValueError, match="具体日期仍待协商") as error:
            review._research_case(
                record, {}, [], "อภิปราย", threading.Event(), time.monotonic() + 30,
                lambda *_: None,
            )
    assert len(str(error.value)) <= 630
    assert generate.call_count == 2
    assert "上一稿校验未通过：具体日期仍待协商" in generate.call_args_list[1].args[0]


def test_new_clues_and_links_are_saved_and_cannot_reuse_an_old_draft(owned_review):
    links = ["https://x.com/ThaiPBS/status/123456789"]
    with patch.object(review._pool, "submit") as submit:
        identity = review.start_search("", "employee-a", clues="曼谷拉抛区，查案件后续", video_links=links)
    try:
        saved = review.get_review(identity, "employee-a")
        assert saved["input_script"] == ""
        assert saved["clues"] == "曼谷拉抛区，查案件后续"
        assert saved["source_video_urls"] == links
        submit.assert_called_once()
    finally:
        review._running.pop(identity, None)
    with pytest.raises(ValueError, match="线索或链接"):
        review.start_search(SCRIPT, "employee-a", research=False, previous_review=owned_review["id"], clues="改变地点")


@pytest.mark.parametrize("change", ["clues", "video_links"])
def test_changed_lookup_inputs_cannot_confirm_stale_candidates(owned_review, change):
    kwargs = {"clues": "另一个地点"} if change == "clues" else {"video_links": "https://x.com/ThaiPBS/status/123"}
    with pytest.raises(ValueError, match="线索或视频链接"):
        review.confirm_selection(owned_review["id"], "employee-a", SCRIPT,
                                 [{"id": owned_review["candidates"][0]["id"]}], str(uuid4()), 90, **kwargs)


def test_link_only_search_uses_readable_post_description_and_prioritizes_provided_video(owned_review):
    url = "https://x.com/ThaiPBS/status/123456789"
    record = {**owned_review, "status": "searching", "source_video_urls": [url],
              "input_script": "", "script": review.input_text("", [url]), "clues": "查曼谷拉抛区案件后续"}
    metadata = {"title": "曼谷警方查获笑气", "description": SCRIPT, "publisher": "ThaiPBS", "date": "2026-10-21"}
    candidate = {**owned_review["candidates"][0], "kind": "video", "platform": "X", "source_url": url}
    with (patch.object(review, "_video_metadata", return_value=({"duration": 20}, metadata)),
          patch.object(review.llm, "_generate_response", return_value='{"thai":"ตำรวจ ก๊าซหัวเราะ 125","chinese":"曼谷 笑气 125"}') as generate_query,
          patch.object(review, "_search_web", return_value=[]),
          patch.object(review, "_video_candidate", return_value=candidate) as video):
        review._run_search(record, {}, threading.Event())
    assert video.call_args.args[0]["url"] == url
    assert SCRIPT in generate_query.call_args.args[0]
    assert record["clues"] in generate_query.call_args.args[0]
    assert record["video_sources"][0]["id"] == "P1"
    assert record["status"] == "ready" and record["candidates"][0]["platform"] == "X"


def test_unreadable_link_only_input_stops_without_inventing_a_case(owned_review):
    record = {**owned_review, "status": "searching", "source_video_urls": ["https://x.com/ThaiPBS/status/123"], "input_script": ""}
    with (patch.object(review, "_video_metadata", side_effect=ValueError("private")),
          patch.object(review.llm, "_generate_response") as llm):
        review._run_search(record, {}, threading.Event())
    assert record["status"] == "failed" and "无法公开读取" in record["phase"]
    llm.assert_not_called()


def test_editorial_rejection_stops_the_pipeline_before_speech(owned_review):
    task_id = str(uuid4())
    capability = review.confirm_selection(owned_review["id"], "employee-a", SCRIPT,
                                          [{"id": owned_review["candidates"][0]["id"]}], task_id, 90)
    params = review.ReviewedVideoParams(video_subject="fixture", video_script=SCRIPT, news_review_id=capability)
    with (patch.object(review, "_editorial_review", side_effect=ValueError("素材属于另一案件")),
          patch.object(webui_task.tm, "_run_pipeline") as pipeline):
        result = webui_task._run_generation(task_id, params, capture_logs=False)
    assert result["state"] == const.TASK_STATE_FAILED
    pipeline.assert_not_called()


def test_editorial_review_checks_the_final_script_and_rejects_unclear_visuals(owned_review):
    approval = {"script": SCRIPT, "source_script": SCRIPT, "assets": owned_review["candidates"]}
    with (patch.object(review, "_check_case_facts") as facts,
          patch.object(review, "_safe_review", return_value={"review": "uncertain", "reason": "不能确认地点"}) as visuals):
        with pytest.raises(ValueError, match="终审未通过"):
            review._editorial_review(approval, {})
    facts.assert_called_once()
    visuals.assert_called_once()
    assert visuals.call_args.args[0] == SCRIPT


def test_a_short_event_hint_is_valid_but_cannot_serve_as_verified_facts():
    hint = review.input_text("拉廊山洪男童遇难")
    assert "拉廊山洪男童遇难" in hint
    with pytest.raises(ValueError, match="缺少原文依据"):
        review._validate_case_draft({"facts": [{"text": "拉廊山洪男童遇难", "source_id": "input", "evidence": "拉廊山洪男童遇难"}]}, hint, [], allow_input=False)


def test_available_editing_modes_require_approved_material_types():
    assert review.editing_modes([{"kind": "image", "review": "same_event"}, {"kind": "video", "review": "uncertain"}]) == ["图文剪辑"]
    assert review.editing_modes([{"kind": "video", "review": "same_event"}]) == ["视频剪辑"]
    assert review.editing_modes([{"kind": "image", "review": "same_event"}, {"kind": "video", "review": "same_event"}]) == ["图文剪辑", "视频剪辑", "混合剪辑"]


def test_a_video_edit_cannot_silently_use_photos(owned_review):
    with pytest.raises(ValueError, match="剪辑方式不符"):
        review.confirm_selection(owned_review["id"], "employee-a", SCRIPT,
                                 [{"id": owned_review["candidates"][0]["id"]}], str(uuid4()), 90, edit_mode="视频剪辑")


def test_automatic_selection_skips_uncertain_and_advertising_materials(owned_review):
    record = {**owned_review, "candidates": owned_review["candidates"] + [
        {"id": "uncertain", "kind": "video", "review": "uncertain"},
        {"id": "logo", "kind": "video", "review": "unsuitable"}]}
    mode, selection = review.automatic_selection(record, "视频剪辑")
    assert mode == "图文剪辑" and len(selection) == 1
    assert selection[0]["id"] == owned_review["candidates"][0]["id"]


def test_automatic_one_click_saves_the_task_without_another_human_approval(owned_review):
    from app.services import news_jobs
    request = {"owner": "employee-a", "settings": {"news_duration_seconds": 90}, "edit_mode": None}
    with patch.object(news_jobs, "submit_generation") as submit:
        task_id = review.submit_automatic_generation(owned_review, request)
    submit.assert_called_once()
    assert submit.call_args.args[1].news_review_id
    assert review.get_review(owned_review["id"], "employee-a")["generation_task_id"] == task_id


@pytest.mark.parametrize("overlay,reusable,expected", [
    ("obstructive", True, "unsuitable"), ("small", False, "unsuitable"),
    (None, True, "uncertain"), ("small", True, "same_event")])
def test_large_logos_or_unsuitable_recutting_cannot_pass_video_review(overlay, reusable, expected):
    import json
    from types import SimpleNamespace
    payload = {"kind": "same_event", "evidence": "警方在公寓查获125罐笑气", "reason": "画面审核",
               "overlay": overlay, "reusable": reusable, "start": 0.1, "end": 10}
    result = SimpleNamespace(choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=json.dumps(payload)))])
    with (patch.object(review, "OpenAI"), patch.object(review, "trace_sdk_call", return_value=result)):
        decision = review._review_media(SCRIPT, {"sample_times": [0.1, 5, 10]}, [], {"moonshot_api_key": "test"})
    assert decision["review"] == expected


def test_web_workflow_keeps_the_approved_script_and_submits_reviewed_assets_once(owned_review, monkeypatch):
    from starlette.applications import Starlette
    from starlette.testclient import TestClient

    from app.services import mobile_api, mobile_editor_tools, mobile_web_workflow, news_jobs

    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setenv("KPOS_EDITOR_TOOLS", "1")

    async def staff(request):
        return {"employee_id": request.headers["X-Test-Employee"], "workspace": "th"}

    monkeypatch.setattr(mobile_api, "_user", staff)
    monkeypatch.setattr(mobile_api, "_settings", lambda body, **kwargs: {"news_duration_seconds": body["duration"]})
    source = {"id": "S1", "title": "警方查获笑气", "url": "https://thais.com/news-1/",
              "date": "2026-10-21", "text": SCRIPT}

    def search(query, _settings):
        if "site:thais.com" in query:
            return [{"url": source["url"]}]
        return []

    application = Starlette(routes=mobile_editor_tools.routes)
    owner = {"X-Test-Employee": "employee-a"}
    other = {"X-Test-Employee": "employee-b"}
    path = mobile_web_workflow._PREFIX
    with (TestClient(application) as client,
          patch.object(review.llm, "_generate_response", return_value='{"thai":"ตำรวจ ก๊าซหัวเราะ 125","chinese":"曼谷 笑气 125"}'),
          patch.object(review, "_search_web", side_effect=search),
          patch.object(review, "_research_sources", return_value=[source]),
          patch.object(review, "_research_case", side_effect=AssertionError("approved copy cannot be rewritten")),
          patch.object(review, "_photo_candidates", return_value=owned_review["candidates"]),
          patch.object(news_jobs, "submit_generation") as submit):
        start = client.post(path, json={"script": SCRIPT, "event_date": "2026-10-21"}, headers=owner)
        assert start.status_code == 202, start.text
        run_path = path + "/" + start.json()["id"]
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            response = client.get(run_path, headers=owner)
            assert response.status_code == 200, response.text
            row = response.json()
            if row["status"] != "searching":
                break
            time.sleep(0.02)
        assert row["status"] == "ready", row
        assert row["script"] == SCRIPT and row["mode"] == "图文剪辑"
        assert row["sources"] == [{key: source[key] for key in ("title", "url", "date")}]
        assert "file" not in row["assets"][0]
        poster = mobile_api.PREFIX + row["assets"][0]["poster_path"]
        assert client.get(poster, headers=owner).headers["content-type"].startswith("image/")
        assert client.get(poster, headers=other).status_code == 404
        assert client.get(run_path, headers=other).status_code == 404
        submit.assert_not_called()
        first = client.post(run_path + "/generate", json={"duration": 45}, headers=owner)
        second = client.post(run_path + "/generate", json={"duration": 45}, headers=owner)
        assert first.status_code == 201, first.text
        assert second.json() == first.json()
        assert submit.call_args.args[1].video_script == SCRIPT
        submit.assert_called_once()
        assert client.get(run_path, headers=owner).json()["task_id"] == first.json()["task_id"]

        monkeypatch.setenv("KPOS_WORKSPACE", "vn")
        assert client.post(path, json={"script": SCRIPT}, headers=owner).status_code == 404


def test_web_workflow_starts_word_cloud_event_with_source_backed_draft(owned_review, monkeypatch):
    from starlette.applications import Starlette
    from starlette.testclient import TestClient

    from app.services import mobile_api, mobile_editor_tools, mobile_web_workflow, news_brain

    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setenv("KPOS_EDITOR_TOOLS", "1")
    source = {"id": "S1", "title": "警方查获笑气", "url": "https://thais.com/news-1/",
              "date": "2026-10-21", "text": SCRIPT}
    event = {"title": "曼谷查获笑气", "summary": "警方查获125罐笑气，调查仍在进行。",
             "merged_into": None, "outputs": [{"url": source["url"]}]}

    async def staff(_):
        return {"employee_id": "employee-a", "workspace": "th"}

    monkeypatch.setattr(mobile_api, "_user", staff)
    monkeypatch.setattr(news_brain, "read", lambda load: (load(object()), {}))
    monkeypatch.setattr(news_brain, "event", lambda _db, identity: event if identity == 42 else None)
    monkeypatch.setattr(news_brain, "sources", lambda *_args, **_kwargs: [{"url": source["url"]}])

    with (TestClient(Starlette(routes=mobile_editor_tools.routes)) as client,
          patch.object(review.llm, "_generate_response", return_value='{"thai":"ตำรวจ ก๊าซหัวเราะ 125","chinese":"曼谷 笑气 125"}'),
          patch.object(review, "_search_web", return_value=[]),
          patch.object(review, "_research_case", return_value=(SCRIPT, [source], [], [])) as write,
          patch.object(review, "_photo_candidates", return_value=owned_review["candidates"])):
        path = mobile_web_workflow._PREFIX
        assert client.post(path, json={"event_id": True}).status_code == 400
        assert client.post(path, json={"event_id": 43}).status_code == 404
        start = client.post(path, json={"event_id": 42, "script": "来自客户端的文案", "clues": "查获地点"})
        assert start.status_code == 202, start.text
        run_path = path + "/" + start.json()["id"]
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            response = client.get(run_path)
            assert response.status_code == 200, response.text
            row = response.json()
            if row["status"] != "searching":
                break
            time.sleep(0.02)
        assert row["status"] == "ready", row
        assert row["script"] == SCRIPT
        assert row["sources"][0]["url"] == source["url"]
        assert row["mode"] == "图文剪辑"
        found = write.call_args.args[0]
        assert found["source_script"] == event["title"] + "\n" + event["summary"]
        assert found["clues"] == "查获地点\n" + source["url"]
        assert not found.get("approved_script")


def test_thai_pbs_public_program_clip_is_selected_in_web_search(owned_review, monkeypatch):
    url = "https://www.thaipbs.or.th/program/EveningNews/watch/sameEvent"
    title = "คลิปเฉลิมฉลองชุดไทย"
    entry = {"@type": "VideoObject", "title": title, "name": "ข่าวค่ำ",
             "contentUrl": "https://thaipbst5urlwj.stream-playlist.byteark.com/streams/demo/playlist.m3u8",
             "uploadDate": "2026-12-02T18:00:00+07:00"}
    html = ('<div data-title="分享"><a aria-current="page"></a></div>'
            '<li data-title="其他新闻" data-section-name="playlist"><!--[0]--><a href="/program/EveningNews/watch/other"></a></li>'
            '<li data-title="' + title + '" data-section-name="playlist"><!--[0]-->'
            '<a href="/program/EveningNews/watch/sameEvent" aria-current="page"></a></li>'
            '<div id="item-description"><p>งานฉลองชุดไทย</p></div>'
            '<script type="application/ld+json">' + json.dumps(entry) + '</script>')
    monkeypatch.setattr(review.news, "_fetch", lambda *_args, **_kwargs: (html.encode(), url))
    metadata, preview = review._video_metadata(url, threading.Event())
    assert metadata["thai_pbs_playlist"] == entry["contentUrl"]
    assert preview["platform"] == "Thai PBS" and preview["title"] == title
    assert preview["date"] == "2026-12-02"

    entry_json = json.dumps(entry).replace("thaipbst5urlwj.stream-playlist.byteark.com", "example.com")
    forged = '<script type="application/ld+json">' + entry_json + '</script>'
    monkeypatch.setattr(review.news, "_fetch", lambda *_args, **_kwargs: (forged.encode(), url))
    with pytest.raises(ValueError, match="没有可读取的公开视频"):
        review._video_metadata(url, threading.Event())

    monkeypatch.setattr(review.llm, "_generate_response", lambda *_args, **_kwargs: (
        '{"thai":"ชุดไทย ยูเนสโก","chinese":"泰服 非遗"}'
    ))
    monkeypatch.setattr(review, "_search_web", lambda query, _settings: [{"url": url}]
                        if "site:thaipbs.or.th/program" in query else [])
    photo = owned_review["candidates"][0]
    video = {**photo, "id": "video", "kind": "video", "source_url": url,
             "auto_start": 7, "auto_end": 14.2}
    with patch.object(review, "_video_candidate", return_value=video) as inspect:
        record = {**owned_review, "web_workflow": True, "status": "searching", "candidates": []}
        review._run_search(record, {}, threading.Event())
    inspect.assert_called_once()
    assert inspect.call_args.args[0]["url"] == url
    saved = review.get_review(record["id"], "employee-a")
    mode, selection = review.automatic_selection(saved)
    assert mode == "视频剪辑"
    assert selection == [{"id": "video", "start": 7, "end": 14.2}]
