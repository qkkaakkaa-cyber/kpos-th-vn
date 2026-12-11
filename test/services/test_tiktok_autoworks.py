import json
from pathlib import Path

import pytest

from app.services import mobile_editor_tools, mobile_works, tiktok_autoworks, tiktok_monitor


def fixture(tmp_path):
    workflow = tiktok_autoworks.AutoWorks(tiktok_monitor.Store(tmp_path))
    workflow.enable("https://www.tiktok.com/@armymilitaryforce", now=1000)
    return workflow


def material(workflow, vid, *, handle="armymilitaryforce", published=1100, discovered=1101):
    url = f"https://www.tiktok.com/@{handle}/video/{vid}"
    with workflow.monitor.db() as db:
        db.execute("""INSERT INTO items (id,handle,url,description,published,discovered,state,completed)
                       VALUES (?,?,?,?,?,?,'ready',?)""", (vid, handle, url, "新闻描述", published, discovered, 1110))
    return url


def test_only_new_videos_for_enabled_accounts_are_clipped_and_resumed_once(tmp_path, monkeypatch):
    workflow = fixture(tmp_path)
    workflow.monitor.register("https://www.tiktok.com/@another")
    material(workflow, "7000000000000000001", published=900)
    material(workflow, "7000000000000000002", discovered=999)
    material(workflow, "7000000000000000003", handle="another")
    url = material(workflow, "7000000000000000004")
    drafts, renders = [], []

    def draft(link, owner):
        assert owner == mobile_works.TIKTOK_AUTO_OWNER
        drafts.append(link)
        return {"title": "可用稿件"}

    def render(job, owner):
        renders.append((job["task_id"], json.loads(job["draft"])))
        return len(renders) == 2

    monkeypatch.setattr(workflow, "_draft", draft)
    monkeypatch.setattr(workflow, "_render_and_push", render)
    workflow.tick(now=1120)
    restarted = tiktok_autoworks.AutoWorks(workflow.monitor)
    monkeypatch.setattr(restarted, "_draft", draft)
    monkeypatch.setattr(restarted, "_render_and_push", render)
    monkeypatch.setattr(tiktok_autoworks.time, "time", lambda: 1130)
    restarted.tick(now=1130)
    restarted.tick(now=1130 + tiktok_autoworks.INTERVAL * 2)
    assert drafts == [url]
    assert len(renders) == 2 and renders[0] == renders[1]
    assert [job["state"] for job in restarted.status()["jobs"]] == ["in_works"]


def test_unverified_caption_is_retained_for_editors(tmp_path, monkeypatch):
    workflow = fixture(tmp_path)
    material(workflow, "7000000000000000010")

    def reject(*_args):
        raise mobile_editor_tools.ToolError("原视频标题和描述的信息不足，请补充资料后再制作。")

    monkeypatch.setattr(workflow, "_draft", reject)
    workflow.tick(now=1120)
    workflow.tick(now=2000)
    job, = workflow.status()["jobs"]
    assert job["state"] == "needs_editor"
    assert job["attempt"] == 1
    assert "信息不足" in job["error"]


def test_screened_sources_deliver_only_eligible_new_items_to_dedicated_account(tmp_path, monkeypatch):
    from app.services import news_thairath_live, news_tiktok_visual_screen

    workflow = fixture(tmp_path)
    owner = "MK-2229451"
    workflow.enable_screened_sources(owner, now=1100)
    workflow.enable_screened_sources(owner, now=1190)
    handle = tiktok_monitor.SCREENED_SOURCE
    material(workflow, "7000000000000000041", handle=handle, published=1099)
    blocked = material(workflow, "7000000000000000042", handle=handle)
    accepted = material(workflow, "7000000000000000043", handle=handle, published=1101)
    renders = []

    def draft(url, recipient):
        assert recipient == owner
        if url == blocked:
            raise news_thairath_live.OutsideScope(news_tiktok_visual_screen.TEXT_HEAVY)
        assert url == accepted
        return {"title": "现场"}

    monkeypatch.setattr(workflow, "_screened_draft", draft)
    monkeypatch.setattr(workflow, "_render_and_push", lambda job, recipient: renders.append((job["url"], recipient)) or True)
    for tick in range(1120, 1125):
        workflow.tick(now=tick)
    assert renders == [(accepted, owner)]
    status = workflow.status()
    assert [(row["state"], row["owner"]) for row in status["jobs"]] == [("in_works", owner), ("skipped", owner)]
    assert {row["handle"] for row in status["sources"] if row["owner"] == owner} == {
        tiktok_monitor.SCREENED_SOURCE, tiktok_monitor.ONSITE_SOURCE}


@pytest.mark.parametrize(("states", "expected"), [
    (["scene", "scene", "scene", "text"], "source"),
    (["text", "text", "scene", "scene"], "skip"),
    (["scene", "unknown", "empty", "unknown"], "retry"),
    (["scene"], "retry"),
])
def test_visual_screen_only_registers_videos_with_a_clear_picture(tmp_path, monkeypatch, states, expected):
    from app.services import mobile_oneclick, news_deep, news_thairath_live, news_tiktok_visual_screen as screen

    path = tmp_path / "clip.mp4"
    facts = {"duration": 10, "width": 576, "height": 1024}
    registrations = []
    monkeypatch.setattr(news_thairath_live, "_sample", lambda *_: [None] * 4)
    monkeypatch.setattr(news_deep, "_vision_json", lambda *_a, **_k: {"frames": states, "title": "活动现场"})
    monkeypatch.setattr(mobile_oneclick, "_register", lambda *args: registrations.append(args) or "upload")
    if expected == "source":
        draft = screen.prepare(path, facts, "editor")
        assert draft["mode"] == expected and draft["layout"] == "fullscreen"
        assert registrations == [(path, "editor")]
    else:
        with pytest.raises(news_thairath_live.OutsideScope if expected == "skip" else mobile_editor_tools.ToolError):
            screen.prepare(path, facts, "editor")
        assert not registrations


@pytest.mark.parametrize("description, failed", [("原帖说明有清楚的时间、地点和经过。", False),
                                                ("#新闻 https://example.com", False),
                                                ("原帖说明有清楚的时间、地点和经过。", True)])
def test_screened_video_prepares_narration_for_editor_without_changing_source_audio(tmp_path, monkeypatch,
                                                                            description, failed):
    from app.services import mobile_oneclick, news_deep, news_narration_review, news_thairath_live
    from app.services import news_tiktok_visual_screen as screen

    calls = []
    script = "泰国国王和王后在纪念像前献花致敬。"

    def write(request):
        calls.append(request)
        if failed:
            raise mobile_editor_tools.ToolError("暂时不可用")
        return {"title": "纪念仪式", "script": script}

    monkeypatch.setattr(news_thairath_live, "_sample", lambda *_: [None] * 3)
    monkeypatch.setattr(news_deep, "_vision_json", lambda *_a, **_k: {"frames": ["scene"] * 3})
    monkeypatch.setattr(mobile_oneclick, "_register", lambda *_: "upload")
    monkeypatch.setattr(mobile_oneclick, "_write_fast", write)
    monkeypatch.setattr(news_narration_review, "inspect_style", lambda *_a, **_k: {})
    draft = screen.prepare(tmp_path / "clip.mp4", {"duration": 60, "width": 576, "height": 1024},
                           "editor", description=description)
    assert draft["mode"] == "source" and draft["upload_ids"] == ["upload"]
    if description.startswith("#"):
        assert not calls and "review_narration" not in draft
    else:
        assert calls == [{"title": "", "text": description, "seconds": 25, "style": "standard", "caption_only": True}]
        assert draft["caption"] == description
        if failed:
            assert "review_narration" not in draft and draft["style_check"]["notes"]
        else:
            assert draft["review_narration"] == script


def test_retrying_internal_push_keeps_the_original_render_task(tmp_path, monkeypatch):
    workflow = fixture(tmp_path)
    material(workflow, "7000000000000000020")
    tasks = []
    monkeypatch.setattr(workflow, "_draft", lambda *_: {"title": "确认稿"})

    def render(job, _owner):
        tasks.append(job["task_id"])
        if len(tasks) == 1:
            raise OSError("temporary disk failure")
        return True

    monkeypatch.setattr(workflow, "_render_and_push", render)
    workflow.tick(now=1120)
    workflow.tick(now=1121)
    workflow.tick(now=2000)
    assert len(tasks) == 2 and tasks[0] == tasks[1]
    assert workflow.status()["jobs"][0]["state"] == "in_works"


def test_finished_render_is_pushed_and_queued_for_regular_works_review(tmp_path, monkeypatch):
    from app.models import const
    from app.services import mobile_api, mobile_works_pay, news_jobs

    owner = mobile_works.TIKTOK_AUTO_OWNER
    folder = tmp_path / "rendered"
    folder.mkdir()
    (folder / "news-job-request.json").write_text("{}")
    (folder / "news-owner").write_text(owner)
    (folder / "final-1.mp4").write_bytes(b"fixture")
    monkeypatch.setattr(mobile_api, "_task_folder", lambda _: folder)
    monkeypatch.setattr(news_jobs, "get_status", lambda _: {"state": const.TASK_STATE_COMPLETE})
    checked = []
    monkeypatch.setattr(mobile_works, "enqueue", checked.append)

    job = {"task_id": folder.name, "draft": json.dumps({"title": "成片测试"})}
    assert tiktok_autoworks.AutoWorks._render_and_push(job, owner)
    assert checked == [folder]
    assert mobile_works.pushed(folder)
    assert mobile_works._read(folder / mobile_works.WORK)["title"] == "成片测试"
    assert mobile_works_pay.record(folder) is None


def test_thairath_uses_manual_video_route_and_pushes_with_pending_tag(tmp_path, monkeypatch):
    from app.models import const
    from app.models.schema import MaterialInfo, VideoParams
    from app.services import material_upload, mobile_api, news_jobs, news_layouts, news_thairath_live

    owner = mobile_works.TIKTOK_AUTO_OWNER
    url = 'https://www.tiktok.com/@thairath_news/video/7000000000000000001'
    media = MaterialInfo(url='source.mp4', source_info={'oneclick': True})
    params = VideoParams(video_subject='新闻标题', video_materials=[media], news_manual_upload=True)
    monkeypatch.setattr(mobile_api, '_task_folder', lambda _: tmp_path)
    monkeypatch.setattr(mobile_api, '_manual_params', lambda *_args, **_kwargs: params)
    monkeypatch.setattr(news_layouts, 'request_settings', lambda _: {'news_layout': 'fullscreen'})
    submitted = []
    monkeypatch.setattr(news_jobs, 'submit_generation', lambda _, data, *_args, **_kwargs: submitted.append(data))
    draft = {'title': '新闻标题', 'mode': 'verbatim', 'layout': 'fullscreen', 'fixed_mark_cropped': False}
    job = {'task_id': tmp_path.name, 'handle': news_thairath_live.HANDLE, 'url': url, 'draft': json.dumps(draft)}

    assert tiktok_autoworks.AutoWorks._render_and_push(job, owner) is False
    assert not submitted[0].news_source_url
    assert submitted[0].video_materials[0].source_info['source_url'] == url
    assert not submitted[0].news_bgm_auto

    (tmp_path / 'news-job-request.json').write_text('{}')
    (tmp_path / 'news-owner').write_text(owner)
    (tmp_path / 'final-1.mp4').write_bytes(b'fixture')
    monkeypatch.setattr(news_jobs, 'get_status', lambda _: {'state': const.TASK_STATE_COMPLETE})
    monkeypatch.setattr(material_upload, 'mobile_video_metadata',
                        lambda _: {'duration': 39, 'width': 1080, 'height': 1920})
    monkeypatch.setattr(mobile_works, 'enqueue', lambda _: (_ for _ in ()).throw(AssertionError('auto public flow')))

    assert tiktok_autoworks.AutoWorks._render_and_push(job, owner)
    work = mobile_works._read(tmp_path / mobile_works.WORK)
    assert work['pushed'] and work['review']['state'] == 'look'
    assert work['tag'] == news_thairath_live.TAG and work['seconds'] == 39


@pytest.mark.parametrize("action", ["abandon", "expired", "legacy", "original", "narration",
                                    "full-source", "full-narration", "subtitles"])
def test_existing_screened_draft_can_still_be_taken_over(tmp_path, monkeypatch, action):
    from uuid import uuid4

    from starlette.applications import Starlette
    from starlette.testclient import TestClient

    from app.models import const
    from app.models.schema import MaterialInfo, VideoParams
    from app.services import mobile_api, mobile_onsite_review, mobile_work_similarity, news_author_review, news_jobs, news_retry
    from app.services import material_upload, mobile_oneclick, mobile_subtitles, news_layouts, speech_to_text

    task_id = "73c6c805-28bf-49b6-a9b5-b9635c16d908"
    folder = tmp_path / task_id
    folder.mkdir()
    footage = tmp_path / "source.mp4"
    footage.write_bytes(b"original clip")
    original_audio = action in {"original", "full-source", "subtitles"}
    params = VideoParams(video_subject="现场视频", news_manual_upload=True,
                         news_subtitle_only=not original_audio,
                         news_layout="fullscreen", news_frame_fit="contain",
                         news_subtitle_layout="fullscreen", news_subtitle_frame_fit="contain",
                         video_materials=[MaterialInfo(provider="local", url=str(footage))])
    recipient = mobile_onsite_review.REVIEWER
    editor = "MK-6661888"
    producer = "MK-2221234"
    handle = tiktok_monitor.SCREENED_SOURCE
    link = f"https://www.tiktok.com/@{handle}/video/7000000000000000001"
    suggested_script = "参观者在展厅查看直升机。" if action in {"full-source", "full-narration"} else ""
    job = {"task_id": task_id, "handle": handle, "url": link,
           "draft": json.dumps({"title": params.video_subject, "mode": "source",
                                "layout": "fullscreen", "subtitle_cues": [], "caption": "原帖说明",
                                "review_narration": suggested_script,
                                "style_check": {"notes": ["检查时长"]} if suggested_script else {}})}
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setattr(mobile_api, "_tasks_root", lambda: tmp_path)
    monkeypatch.setattr(mobile_api, "_manual_params", lambda *_args, **_kwargs: params)
    monkeypatch.setattr(news_jobs, "_folder", lambda _: folder)
    def storage(name, create=False):
        path = tmp_path if name == "tasks" else tmp_path / name
        if create:
            path.mkdir(exist_ok=True)
        return str(path)

    monkeypatch.setattr(news_retry.utils, "storage_dir", storage)
    monkeypatch.setattr(mobile_api, "_voices", lambda: (
        [{"id": "test-voice", "provider": "test"}], [{"id": "test", "ready": True}], "test-voice"))
    monkeypatch.setattr(mobile_api, "_music_choices", lambda: {})
    metadata = {"width": 720, "height": 1280, "duration": 34.0}
    monkeypatch.setattr(mobile_oneclick, "probe", lambda _: {**metadata, "has_audio": True})
    monkeypatch.setattr(news_layouts, "brand_path", lambda: tmp_path)
    monkeypatch.setattr(mobile_work_similarity, "enabled", lambda: False)
    monkeypatch.setattr(mobile_works, "_pay", lambda _: None)
    monkeypatch.setattr(mobile_works, "can_share", lambda *_: False)
    rendered, queued = [], []
    monkeypatch.setattr(mobile_works, "enqueue", queued.append)
    monkeypatch.setattr(news_jobs.webui_task._task_manager, "add_task", lambda *args: rendered.append(args[1]))
    monkeypatch.setattr(news_jobs, "_jobs", {})

    async def user(request):
        return {"employee_id": request.headers["x-test-owner"], "name": "阿明", "role": "editor"}

    monkeypatch.setattr(mobile_api, "_user", user)
    client = TestClient(Starlette(routes=mobile_api.routes), headers={"x-test-owner": recipient})
    other = TestClient(Starlette(routes=mobile_api.routes), headers={"x-test-owner": editor})
    prefix = mobile_api.PREFIX + "/jobs"
    detail = f"{prefix}/{task_id}"
    inbox = mobile_api.PREFIX + "/works?show=automatic"
    with monkeypatch.context() as legacy:
        legacy.setattr(tiktok_autoworks, "_record_recipient", lambda *_args, **_kwargs: recipient)
        assert tiktok_autoworks.AutoWorks._render_and_push(job, producer) == "in_records"
    assert not mobile_works.is_work(folder)
    assert not rendered
    assert client.get(prefix).json()["jobs"][0]["automation_draft"] is True
    assert client.get(detail, headers={"x-test-owner": producer}).status_code == 404
    draft = client.get(detail).json()
    assert draft["state"] == "review" and draft["source_url"] == link
    assert other.get(inbox).json()["automation_drafts"][0]["id"] == task_id
    assert other.get(detail).json()["automation_takeover_mine"] is False
    assert not other.get(prefix).json()["jobs"]
    assert client.post(detail + "/push").status_code == 409
    assert client.post(detail + "/author/generate").status_code == 409
    recovered_params = VideoParams.model_validate_json((folder / "news-job-request.json").read_text())
    footage.unlink()
    assert Path(recovered_params.video_materials[0].url).read_bytes() == b"original clip"

    confirm = detail + "/author/confirm"
    generate = detail + "/author/generate"
    takeover = detail + "/author/takeover"
    abandon_path = detail + "/author/abandon"
    script = "参观者在室内展厅查看现场陈列的直升机。"
    edits = {"title": "修改标题", "script": script, "audio_mode": action}
    assert client.post(confirm, json={"title": "修改标题", "script": ""}).status_code == 409
    assert client.post(generate, json=edits).status_code == 409
    assert client.post(abandon_path, headers={"x-test-owner": producer}).status_code == 404
    if action == "abandon":
        response = other.post(abandon_path)
        assert response.status_code == 200
        assert response.json()["author_abandoned"] is True
        assert response.json()["state"] == "cancelled"
        assert response.json()["phase"] == "已放弃"
        assert other.post(abandon_path).status_code == 200
        for editor_client in (client, other):
            assert editor_client.get(inbox).json()["automation_drafts"] == []
            assert editor_client.get(prefix).json()["jobs"] == []
        assert client.post(takeover).status_code == 409
        assert client.post(confirm, json={"title": "新标题", "script": ""}).status_code == 409
        assert client.post(detail + "/author/generate").status_code == 409
        assert client.post(detail + "/retry", json={}).status_code == 409
        assert client.post(detail + "/push").status_code == 409
        assert not rendered and not queued
        return

    claimed = other.post(takeover)
    assert claimed.status_code == 200 and claimed.json()["automation_takeover_name"] == "阿明"
    assert claimed.json()["automation_takeover_mine"] is True
    assert "takeover" not in claimed.json()["author_draft"]
    assert other.post(takeover).status_code == 200
    assert client.post(takeover).status_code == 404
    assert client.post(generate, json=edits).status_code == 404
    assert client.get(detail + "/author/editor").status_code == 404
    assert not client.get(inbox).json()["automation_drafts"]
    assert not client.get(prefix).json()["jobs"]
    client = other
    if action == "expired":
        from app.services import automation_review

        started = news_jobs.get_status(task_id)["automation_review_started_at"]
        monkeypatch.setattr(news_jobs.time, "time", lambda: started + automation_review.WINDOW_SECONDS)
        response = client.post(generate, json=edits)
        assert response.status_code == 409
        assert automation_review.EXPIRED_NOTICE in response.text
        assert client.get(inbox).json()["automation_drafts"] == []
        assert client.get(prefix).json()["jobs"] == []
        assert client.get(detail).json()["state"] == "cancelled"
        assert news_jobs.get_status(task_id)["automation_review_expired_at"] == started + automation_review.WINDOW_SECONDS
        assert Path(recovered_params.video_materials[0].url).is_file()
        assert not rendered and not queued
        return
    editor_data = client.get(detail + "/author/editor")
    assert editor_data.status_code == 200
    assert editor_data.json()["title"] == "现场视频" and editor_data.json()["duration"] == 34
    assert editor_data.json()["source_url"] == link and editor_data.json()["layout"] == "fullscreen"
    assert editor_data.json()["caption"] == "原帖说明" and editor_data.json()["script"] == suggested_script
    assert editor_data.json()["review_items"] == (["检查时长"] if suggested_script else [])
    assert news_author_review.read(folder)["confirmed"] is False
    if action == "legacy":
        assert client.post(confirm, json={"title": "修改标题", "script": ""}).status_code == 200
        assert news_author_review.apply_confirmed(folder, recovered_params).news_subtitle_only
        assert client.post(confirm, json={"title": "修改标题", "script": script}).status_code == 200
        assert not rendered
        assert client.post(generate).status_code == 200
    elif action in {"original", "narration"}:
        assert client.post(generate, json={**edits, "audio_mode": "unknown"}).status_code == 409
        assert client.post(generate, json={**edits, "audio_mode": "narration", "script": ""}).status_code == 409
        assert not client.get(detail).json()["author_draft"]["confirmed"]
        with monkeypatch.context() as temporary:
            def full(*_args):
                from app.controllers.manager.base_manager import TaskQueueFullError

                raise TaskQueueFullError("满了")

            temporary.setattr(news_jobs.webui_task._task_manager, "add_task", full)
            assert client.post(generate, json=edits).status_code == 429
        assert client.get(detail).json()["state"] == "review"
        assert not client.get(detail).json()["author_draft"]["confirmed"]
        response = client.post(generate, json=edits)
        assert response.status_code == 200
        assert response.json()["title"] == "修改标题"
        assert client.post(generate, json=edits).status_code == 200
    elif action == "subtitles":
        monkeypatch.setattr(speech_to_text, "is_enabled", lambda: True)
        monkeypatch.setattr(material_upload, "mobile_video_metadata", lambda _: metadata)
        monkeypatch.setattr(mobile_subtitles, "start", lambda *_args: None)
        monkeypatch.setattr(mobile_subtitles, "view", lambda _: {"state": "ready", "cues": [
            {"id": "1", "clip": 0, "start": 1, "end": 4, "original": "ต้นฉบับ", "text": "自动翻译"}]})
        endpoint = mobile_api.PREFIX + "/subtitles"
        request = {"idempotency_key": str(uuid4()), "takeover_job_id": task_id, "source_trim_start": 2}
        create = client.post(endpoint, json=request)
        assert create.status_code == 201
        subtitle = endpoint + "/" + create.json()["id"]
        assert client.get(subtitle + "/source").content == b"original clip"
        body = {"title": "修改标题", "layout": "fullscreen", "frame_fit": "contain",
                "subtitle_enabled": True, "subtitles": {"1": "人工校对"}}
        export = client.post(subtitle + "/export", json=body)
        assert export.status_code == 201 and export.json()["id"] == task_id
        assert client.post(subtitle + "/export", json=body).json()["id"] == task_id
    else:
        body = {"title": "修改标题", "text": script, "mode": "source" if original_audio else "verbatim",
                "layout": "fullscreen", "frame_fit": "contain", "source_trim_start": 2.5,
                "voice": "test-voice", "voice_rate": 0.92, "source_volume": 25, "bgm_volume": 0}
        assert client.post(generate, json={**body, "source_trim_start": 40}).status_code == 409
        assert client.get(detail).json()["state"] == "review"
        assert client.post(generate, json=body).status_code == 200
    assert client.post(abandon_path).status_code == 409
    assert rendered == [task_id]
    retry_params = VideoParams.model_validate_json((folder / "news-job-request.json").read_text())
    assert retry_params.news_manual_text == ("" if original_audio else script)
    assert retry_params.news_subtitle_only == original_audio
    if original_audio:
        assert retry_params.news_subtitle_layout == "fullscreen" and retry_params.news_subtitle_frame_fit == "contain"
    else:
        assert retry_params.news_layout == "fullscreen" and retry_params.news_frame_fit == "contain"
    assert not retry_params.news_author_review and not retry_params.bgm_volume
    if action in {"full-source", "full-narration"}:
        assert retry_params.news_source_trim_start == 2.5
    if action == "full-narration":
        assert retry_params.voice_rate == 0.92 and retry_params.news_source_audio_volume == 0.25
    if action == "subtitles":
        assert retry_params.subtitle_enabled and retry_params.news_subtitle_cues[0]["text"] == "人工校对"
        assert retry_params.news_subtitle_cues[0]["start"] == 2
    (folder / "final-1.mp4").write_bytes(b"rendered video")
    news_jobs._save(task_id, {"state": const.TASK_STATE_COMPLETE, "video_subject": "修改标题"})
    assert not mobile_works.is_work(folder)
    assert client.post(detail + "/push").status_code == 201
    assert mobile_works.pushed(folder) and queued == [folder]
    assert mobile_works._read(folder / mobile_works.WORK)["title"] == "修改标题"
    result = client.get(inbox).json()
    assert result["automation_drafts"] == []
    assert result["works"][0]["uploader"] == "自动推送-接管人：阿明"
    assert tiktok_autoworks.AutoWorks._render_and_push(job, producer) == "in_records"


def test_wintery_news_goes_to_shared_takeover_with_original_tiktok_source(tmp_path, monkeypatch):
    from app.models.schema import MaterialInfo, VideoParams
    from app.services import mobile_api, mobile_onsite_review, news_author_review, news_jobs

    producer = "MK-2229837"
    recipient = mobile_onsite_review.REVIEWER
    source = "https://www.tiktok.com/@wintery_jp/video/7715784515507080466"
    task_id = "d4282119-630e-481f-b8ed-f885b4afdfa5"
    folder = tmp_path / task_id
    folder.mkdir()
    footage = tmp_path / "video.mp4"
    footage.write_bytes(b"original footage")
    params = VideoParams(video_subject="国王一行向九世王纪念像敬献花篮", news_manual_upload=True,
                         news_manual_text="泰国国王与王后、公主一同向九世王纪念像敬献花篮。",
                         news_layout="fullscreen", video_materials=[MaterialInfo(provider="local", url=str(footage))])
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setattr(mobile_api, "_tasks_root", lambda: tmp_path)
    monkeypatch.setattr(news_jobs, "_folder", lambda _: folder)
    monkeypatch.setattr(mobile_api, "_manual_params", lambda *args, **kwargs: params)
    job = {"task_id": task_id, "handle": "wintery_jp", "url": source,
           "draft": json.dumps({"title": params.video_subject, "mode": "verbatim", "layout": "fullscreen"})}

    assert tiktok_autoworks.AutoWorks._render_and_push(job, producer) == "in_records"
    assert news_author_review.assigned_owner(folder) == recipient
    assert news_author_review.read(folder)["automatic"] is True
    assert news_jobs.get_status(task_id)["news_source_url"] == source
    stored = VideoParams.model_validate_json((folder / "news-job-request.json").read_text())
    assert not stored.news_source_url and not stored.bgm_volume
    assert stored.video_materials[0].source_info["source_url"] == source
    assert not mobile_works.is_work(folder)


def test_military_account_uses_only_its_source_and_keeps_queued_owners(tmp_path, monkeypatch):
    import pytest
    from app.services import news_military

    workflow = fixture(tmp_path)
    regular_id = "7000000000000000031"
    military_id = "7000000000000000032"
    material(workflow, regular_id)
    assert workflow._next(1120)["owner"] is None
    monkeypatch.setattr(news_military, "require_artwork", lambda: None)
    with pytest.raises(ValueError, match="只处理指定"):
        workflow.enable("https://www.tiktok.com/@another", military=True)
    workflow.enable("https://www.tiktok.com/@armymilitaryforce", military=True)
    material(workflow, military_id)

    drafts = []
    monkeypatch.setattr(workflow, "_draft",
                        lambda url, owner: drafts.append((url.rsplit("/", 1)[1], owner)) or {"title": "频道试稿"})
    monkeypatch.setattr(workflow, "_render_and_push", lambda *_: True)
    workflow.tick(now=1130)
    workflow.tick(now=1140)
    workflow.tick(now=1150)
    workflow.tick(now=1160)

    assert drafts == [(regular_id, mobile_works.TIKTOK_AUTO_OWNER), (military_id, news_military.OWNER)]
    assert all(job["state"] == "in_works" for job in workflow.status()["jobs"])


def test_military_template_assets_are_required_and_only_selected_in_thai_worker(tmp_path, monkeypatch):
    import pytest
    from PIL import Image
    from app.services import news_layouts, news_military

    output_size = news_layouts.SIZE
    background = tmp_path / news_military.NEWSROOM_BACKGROUND
    overlay = tmp_path / news_military.FULLSCREEN_OVERLAY
    monkeypatch.setattr(news_layouts.utils, "public_dir", lambda: str(tmp_path))
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    assert news_military.worker_environment(mobile_works.TIKTOK_AUTO_OWNER) is None
    with pytest.raises(ValueError, match="军事频道模板未就绪"):
        news_military.worker_environment(news_military.OWNER)

    Image.new("RGB", output_size, "#233324").save(background)
    Image.new("RGBA", output_size, (23, 33, 25, 255)).save(overlay)
    with pytest.raises(ValueError, match="透明画面区"):
        news_military.worker_environment(news_military.OWNER)
    artwork = Image.new("RGBA", output_size)
    artwork.putpixel((0, 0), (255, 255, 255, 255))
    artwork.save(overlay)
    with pytest.raises(ValueError, match=news_military.FULLSCREEN_MOTION):
        news_military.worker_environment(news_military.OWNER)
    (tmp_path / news_military.FULLSCREEN_MOTION).write_bytes(b"motion fixture")
    assert news_layouts.brand_path() is None
    environment = news_military.worker_environment(news_military.OWNER)
    monkeypatch.setenv("KPOS_NEWS_TEMPLATE_PROFILE", environment["KPOS_NEWS_TEMPLATE_PROFILE"])
    assert news_layouts.brand_path() == overlay
    monkeypatch.setenv("KPOS_WORKSPACE", "vn")
    assert news_layouts.brand_path() is None
    assert news_military.worker_environment(news_military.OWNER) is None


def test_military_motion_changes_in_place_and_loops():
    import numpy as np
    from app.services import news_military

    artwork = Path(__file__).resolve().parents[2] / "resource" / "public"
    with news_military.open_motion(artwork) as motion:
        assert motion.duration == 16
        frame = np.full((1920, 1080, 3), 128, dtype=np.uint8)
        first = news_military.apply_motion(frame.copy(), motion, 0)
        second = news_military.apply_motion(frame.copy(), motion, 3.2)
        looped = news_military.apply_motion(frame.copy(), motion, motion.duration)
        assert np.array_equal(first, looped)
        assert not np.array_equal(first, second)
        assert np.array_equal(second[624:, :], frame[624:, :])


def test_military_cover_headline_uses_gold_fill_and_black_outline(monkeypatch):
    from PIL import Image
    from app.services import news

    font = Path(news.utils.font_dir()) / news.NEWS_TITLE_FONT
    standard = Image.new("RGB", (1080, 1920), "#516159")
    military = standard.copy()
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.delenv("KPOS_NEWS_TEMPLATE_PROFILE", raising=False)
    news._draw_cover_headline(standard, "军事频道现场画面", str(font), None)
    monkeypatch.setenv("KPOS_NEWS_TEMPLATE_PROFILE", "military")
    news._draw_cover_headline(military, "军事频道现场画面", str(font), None)
    assert (255, 211, 78) in {colour for _, colour in military.getcolors(military.width * military.height)}
    assert (0, 0, 0) in {colour for _, colour in military.getcolors(military.width * military.height)}
    assert (255, 211, 78) not in {colour for _, colour in standard.getcolors(standard.width * standard.height)}


def test_upgrade_keeps_previous_auto_work_source_settings(tmp_path):
    store = tiktok_monitor.Store(tmp_path)
    store.register("https://www.tiktok.com/@armymilitaryforce")
    with store.db() as db:
        db.execute("CREATE TABLE auto_work_sources (handle TEXT PRIMARY KEY, enabled_since REAL NOT NULL)")
        db.execute("INSERT INTO auto_work_sources VALUES (?,?)", ("armymilitaryforce", 997))

    workflow = tiktok_autoworks.AutoWorks(store)
    source, = workflow.status()["sources"]
    assert source["enabled_since"] == 997 and source["owner"] is None



def test_screened_automation_renders_before_adding_work_for_review(tmp_path, monkeypatch):
    from app.models import const
    from app.models.schema import MaterialInfo, VideoParams
    from app.services import material_upload, mobile_api, news_author_review, news_jobs

    owner = "MK-2229837"
    source = "https://www.tiktok.com/@pugydgf_366/video/7716572664046898450"
    params = VideoParams(video_subject="现场视频", news_manual_upload=True, news_subtitle_only=True,
                         news_subtitle_layout="fullscreen",
                         video_materials=[MaterialInfo(provider="local", url=str(tmp_path/"source.mp4"))])
    job = {"task_id": "66dd84ff-7ed7-5597-996c-58a5405242ad", "handle": tiktok_monitor.SCREENED_SOURCE,
           "url": source, "draft": json.dumps({"title": "现场视频", "mode": "source", "layout": "fullscreen",
                                              "subtitle_cues": [], "caption": "原帖说明"})}
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setattr(mobile_api, "_task_folder", lambda _: tmp_path)
    monkeypatch.setattr(mobile_api, "_manual_params", lambda *_args, **_kwargs: params)
    monkeypatch.setattr(news_author_review, "stage_automatic",
                        lambda *_args, **_kwargs: pytest.fail("screened video entered pre-edit review"))
    def submit(task, actual, author, automatic):
        assert task == job["task_id"] and author == owner and automatic
        assert actual.news_subtitle_only and not actual.news_bgm_auto
        assert actual.video_materials[0].source_info["source_url"] == source
        assert actual.video_materials[0].source_info["caption"] == "原帖说明"
        (tmp_path/"news-owner").write_text(owner)
        (tmp_path/"news-job-request.json").write_text(actual.model_dump_json())
    monkeypatch.setattr(news_jobs, "submit_generation", submit)
    monkeypatch.setattr(news_jobs, "get_status", lambda _: {"state": const.TASK_STATE_PROCESSING})

    assert tiktok_autoworks.AutoWorks._render_and_push(job, owner) is False
    assert tiktok_autoworks.AutoWorks._render_and_push(job, owner) is False
    assert not mobile_works.is_work(tmp_path)

    monkeypatch.setattr(material_upload, "mobile_video_metadata",
                        lambda _: {"duration": 39, "width": 1080, "height": 1920})
    monkeypatch.setattr(news_jobs, "get_status", lambda _: {"state": const.TASK_STATE_COMPLETE})
    monkeypatch.setattr(mobile_works, "enqueue", lambda _: pytest.fail("work bypassed waiting for an editor"))
    (tmp_path/"final-1.mp4").write_bytes(b"fixture")
    assert tiktok_autoworks.AutoWorks._render_and_push(job, owner) is True
    assert tiktok_autoworks.AutoWorks._render_and_push(job, owner) is True
    work = mobile_works._read(tmp_path/mobile_works.WORK)
    assert work["pushed"] and work["review"]["state"] == "look"
    assert work["source_url"] == source and not work.get("shares")
