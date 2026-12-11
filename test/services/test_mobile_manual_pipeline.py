"""Manual submission keeps identity through upload and streams only owned outputs."""
import subprocess
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.services import mobile_api as api, mobile_manual
from app.models import const

PREFIX = api.PREFIX


def test_manual_video_stages_reuse_one_record_and_stream_ranges(monkeypatch, tmp_path):
    def storage(name="", create=False):
        path = tmp_path / name
        if create:
            path.mkdir(parents=True, exist_ok=True)
        return str(path)

    monkeypatch.setattr(api.utils, "storage_dir", storage)
    monkeypatch.setattr(api.utils, "task_dir", lambda task_id: str(tmp_path / "tasks" / task_id))
    monkeypatch.setattr(api, "_settings", lambda *args, **kwargs: {"voice_name": "edge:test", "video_source": "local"})
    monkeypatch.setattr(api, "_requested_script_style", lambda body: "standard")
    owner = {"employee_id": "editor1", "role": "admin"}

    async def user(request):
        return owner if request.headers.get("x-owner") != "other" else {"employee_id": "editor2", "role": "editor"}

    monkeypatch.setattr(api, "_user", user)
    status = {}
    monkeypatch.setattr(api.news_jobs, "get_status", lambda key: status.get(key))
    monkeypatch.setattr(api.news_jobs, "can_cancel", lambda *a: True)
    calls = []

    def submit(job_id, params, user_id):
        calls.append(job_id)
        folder = api._task_folder(job_id)
        (folder / "news-job-request.json").write_text(params.model_dump_json())
        status[job_id] = {"state": const.TASK_STATE_PROCESSING, "progress": 0}

    monkeypatch.setattr(api.news_jobs, "submit_generation", submit)
    early = []
    monkeypatch.setattr(mobile_manual, "start_text", lambda folder, params: early.append(params.news_manual_text))
    client = TestClient(Starlette(routes=api.routes))
    body = {"idempotency_key": str(uuid4()), "mode": "rewrite", "source_intro_seconds": 5,
            "title": "测试标题", "text": "编辑提供整篇新闻文章供系统整理和改写成适合短视频播放的口播稿，保留正文事实和引用来源。"}
    response = client.post(PREFIX + "/jobs/upload/prepare", json=body)
    assert response.status_code == 201, response.text
    job_id = response.json()["id"]
    assert client.post(PREFIX + "/jobs/upload/prepare", json=body).json()["id"] == job_id
    assert early == [body["text"]]
    assert [(row["id"], row["phase"].startswith("等待素材上传"))
            for row in client.get(PREFIX + "/jobs").json()["jobs"]] == [(job_id, True)]
    movie = tmp_path / "raw.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=blue:s=80x60:r=5:d=6",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
                    "-c:v", "libx264", "-c:a", "aac", str(movie)], check=True)
    response = client.post(PREFIX + "/uploads", files={"file": ("clip.mp4", movie.read_bytes(), "video/mp4")})
    assert response.status_code == 201, response.text
    asset = response.json()
    assert (asset["width"], asset["height"], asset["duration"]) == (80, 60, 6)
    body.update(preparation_id=job_id, upload_ids=[asset["upload_id"]])
    for _ in range(2):
        response = client.post(PREFIX + "/jobs/upload", json=body)
        assert response.status_code == 201, response.text
        assert response.json()["id"] == job_id
    assert calls == [job_id]
    assert api._original_job_params(api._task_folder(job_id))["news_source_intro_seconds"] == 5
    assert api._original_job_params(api._task_folder(job_id))["news_upload_pending_checks"] == [1]
    target = PREFIX + f"/jobs/{job_id}/preview"
    assert client.post(target, json={}).status_code == 404
    status[job_id]["state"] = const.TASK_STATE_COMPLETE
    (api._task_folder(job_id) / "final-1.mp4").write_bytes(movie.read_bytes())
    assert client.post(target, headers={"x-owner": "other"}, json={}).status_code == 404
    ticket = client.post(target, json={}).json()["ticket"]
    result = client.get(target, params={"ticket": ticket}, headers={"Range": "bytes=0-31"})
    assert result.status_code == 206 and result.content == movie.read_bytes()[:32]
    assert client.get(target.replace(job_id, str(uuid4())), params={"ticket": ticket}).status_code == 401


def test_bad_staged_video_reports_exact_index_for_replacement(monkeypatch, tmp_path):
    from app.services import news_uploaded_media
    monkeypatch.setattr(news_uploaded_media.utils, "storage_dir", lambda *a, **kw: str(tmp_path))
    first, second = (tmp_path / name for name in ("first.mp4", "second.mp4"))
    first.write_bytes(b"already validated")
    second.write_bytes(b"corrupt")
    with patch.object(news_uploaded_media.material_upload, "_validate_video",
                      side_effect=news_uploaded_media.material_upload.MaterialUploadError("corrupt")) as check:
        try:
            news_uploaded_media.validate_pending_videos([str(first), str(second)], [2])
        except news_uploaded_media.InvalidUploadedMaterial as failure:
            assert failure.index == 2
        else:
            raise AssertionError("corrupt file accepted")
        check.assert_called_once_with(str(second))


def test_verbatim_upload_ignores_estimated_duration_keeps_rewrite_validation(monkeypatch):
    import pytest

    voice = {"id": "edge:test", "provider": "edge"}
    monkeypatch.setattr(api, "_voices", lambda: ([voice], [{"id": "edge", "ready": True}], voice["id"]))
    monkeypatch.setattr(api, "_music_choices", dict)
    monkeypatch.setattr(api, "_requested_script_style", lambda _: "standard")
    monkeypatch.setattr(api, "SITE_HOST", "thais.com")
    text = "这是一段已经确认过的中文口播稿，按原文配音。" * 3
    automatic = api._manual_params({"mode": "rewrite", "text": text}, "editor", "", preparing=True)
    assert automatic.news_duration_seconds is None
    selected = api._manual_params({"mode": "rewrite", "text": text, "target_duration": 45},
                                  "editor", "", preparing=True)
    assert selected.news_duration_seconds == 45
    overrides = api._regeneration_overrides(
        {"generation_settings": {"target_duration": 0}}, selected.model_dump())
    assert overrides["news_duration_seconds"] is None
    with pytest.raises(api.ApiError, match="请选择可用的成片时长档位"):
        api._regeneration_overrides(
            {"generation_settings": {"target_duration": 0}},
            {**selected.model_dump(), "news_source_trim_start": 0})
    for duration in (42, None):
        params = api._manual_params({"mode": "verbatim", "text": text, "duration": duration},
                                    "editor", "", preparing=True)
        assert params.news_duration_seconds is None
    for target in api.UPLOAD_DURATIONS:
        params = api._manual_params({"mode": "verbatim", "text": text, "duration": 42,
                                    "target_duration": target}, "editor", "", preparing=True)
        assert params.news_duration_seconds == target
    for invalid_target in (42, "45", 45.0, True):
        with pytest.raises(api.ApiError, match="请选择可用的成片时长档位"):
            api._manual_params({"mode": "verbatim", "text": text, "target_duration": invalid_target},
                               "editor", "", preparing=True)
    with pytest.raises(api.ApiError, match="目标时长不正确"):
        api._manual_params({"mode": "rewrite", "text": text, "duration": 42},
                           "editor", "", preparing=True)


def test_finished_work_upload_keeps_original_and_lists_owned_cover(monkeypatch, tmp_path):
    def storage(name="", create=False):
        folder = tmp_path / name
        if create:
            folder.mkdir(parents=True, exist_ok=True)
        return str(folder)

    async def user(request):
        owner = request.headers.get("x-owner", "editor")
        return {"employee_id": owner, "role": "admin" if owner == "editor" else "editor"}

    monkeypatch.setattr(api.utils, "storage_dir", storage)
    monkeypatch.setattr(api, "_user", user)
    monkeypatch.setattr(api.mobile_works, "enqueue", lambda _: False)
    monkeypatch.setattr(api.news_jobs, "submit_generation",
                        lambda *_: (_ for _ in ()).throw(AssertionError("started generation")))

    video = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=blue:s=80x60:r=10:d=2",
                    "-metadata", "title=作品内置标题", "-c:v", "libx264", str(video)], check=True)
    original = video.read_bytes()
    client = TestClient(Starlette(routes=api.routes))
    upload = client.post(PREFIX + "/uploads", files={"file": ("material-1.mp4", original, "video/mp4")})
    assert upload.status_code == 201, upload.text
    upload_id = upload.json()["upload_id"]

    target = PREFIX + "/jobs/import"
    payload = {"upload_id": upload_id, "original_filename": "回退文件名.mp4"}
    assert client.post(target, json=payload, headers={"x-owner": "another"}).status_code == 404
    imported = client.post(target, json=payload)
    assert imported.status_code == 201, imported.text
    job = imported.json()
    assert job["finished_work"] and job["uploaded"] and job["state"] == "complete"
    assert job["title"] == "作品内置标题"
    assert job["has_video"] and job["has_cover"] and not job["script_ready"]
    assert client.post(target, json=payload).json()["id"] == job["id"]

    second = client.post(PREFIX + "/uploads", files={"file": ("改名了.mp4", original, "video/mp4")})
    duplicate = client.post(target, json={"upload_id": second.json()["upload_id"]})
    assert duplicate.status_code == 409
    assert "这个视频已上传" in duplicate.json()["error"]

    other_headers = {"x-owner": "another"}
    from_other = client.post(PREFIX + "/uploads", headers=other_headers,
                             files={"file": ("another.mp4", original, "video/mp4")})
    duplicate = client.post(target, headers=other_headers, json={"upload_id": from_other.json()["upload_id"]})
    assert duplicate.status_code == 409
    assert "这个视频已上传" in duplicate.json()["error"]

    # Videos uploaded before content fingerprints were recorded still block re-uploads.
    request_path = api._task_folder(job["id"]) / "news-job-request.json"
    request = api._read_json(request_path)
    del request["upload_sha256"]
    mobile_manual.write(request_path, request)
    assert client.post(target, json={"upload_id": second.json()["upload_id"]}).status_code == 409

    jobs = client.get(PREFIX + "/jobs").json()["jobs"]
    assert jobs == []
    works = client.get(PREFIX + "/works").json()["works"]
    assert [row["id"] for row in works] == [job["id"]]
    address = PREFIX + f"/jobs/{job['id']}"
    assert client.get(address + "/video").content == original
    assert client.get(address + "/cover").content.startswith(b"\xff\xd8")
    assert client.get(address + "/cover", headers={"x-owner": "another"}).status_code == 404
    assert client.post(address + "/retry", json={}).status_code == 409


def test_manual_headline_survives_preparation_and_video_cover(monkeypatch, tmp_path):
    from app.models.schema import VideoParams
    from app.services import news, news_country, news_uploaded_media

    title = "泰国严查中国废弃物  追查源头收紧进口"
    script = "泰国当局加强检查进口废弃物，并追查来源。"
    monkeypatch.setattr(news, "SITE_HOST", "thais.com")
    monkeypatch.setattr(news_country, "SITE_HOST", "thais.com")
    monkeypatch.setattr(news.news_military, "in_render", lambda: False)
    monkeypatch.setattr(news, "_manual_video_narration_limit", lambda _: None)
    monkeypatch.setattr(news, "draft_manual_text", lambda *args, **kwargs: (script, "旧短标题"))
    monkeypatch.setattr(news, "_card_title", lambda *args: "泰国严查进口废料 四层筛查追源头")

    attrs = {
        "news_manual_upload": True,
        "news_manual_text": "泰国当局加强进口废弃物检查，并要求相关单位核实来源和单据。" * 2,
        "video_materials": [{"provider": "local", "url": str(tmp_path / "source.mp4")}],
    }
    written = mobile_manual._write_text(tmp_path, VideoParams(video_subject=title, news_manual_rewrite=True, **attrs))
    assert written["title"] == written["card_title"] == title
    automatic = mobile_manual._write_text(tmp_path, VideoParams(video_subject="", **attrs))
    assert automatic["card_title"] == "泰国严查进口废料 四层筛查追源头"

    monkeypatch.setattr(news, "prepare_manual_text", lambda *args, **kwargs: (script, "旧短标题"))
    monkeypatch.setattr(mobile_manual, "prepared_card_title", lambda params: automatic["card_title"])
    selected = []
    monkeypatch.setattr(news_uploaded_media, "prepare_cards", lambda paths, headline, narration, card_title, *a, **kw:
                        (selected.append(card_title) or [], "cover.jpg"))
    result = news.prepare_manual_params(VideoParams(video_subject=title, **attrs))
    assert result.video_subject == selected[-1] == title
    news.prepare_manual_params(VideoParams(video_subject="", **attrs))
    assert selected[-1] == automatic["card_title"]
    monkeypatch.setattr(news.news_military, "in_render", lambda: True)
    assert not mobile_manual.editor_card_title(VideoParams(video_subject=title, **attrs))


def test_subtitle_draft_appears_in_owner_history_before_export(monkeypatch, tmp_path):
    from app.services import mobile_subtitles

    monkeypatch.setattr(api, "_tasks_root", lambda: tmp_path)
    monkeypatch.setattr(api.news_jobs, "get_status", lambda task_id: None)
    owner, other = {"employee_id": "editor"}, {"employee_id": "other-editor"}
    folder = tmp_path / str(uuid4())
    folder.mkdir()
    mobile_manual.write(folder / mobile_subtitles.DRAFT, {"owner": owner["employee_id"]})
    mobile_manual.write(folder / mobile_subtitles.RESULT, {"state": "ready", "cues": [{"id": "1"}]})

    assert api._list_jobs(other, 10)["jobs"] == []
    draft, = api._list_jobs(owner, 10)["jobs"]
    assert draft["id"] == folder.name
    assert draft["subtitle_draft_state"] == "ready"
    assert draft["phase"] == "字幕已生成，待校对"
    assert draft["uploaded"] and not draft["has_video"] and not draft["can_cancel"]
    assert api._owned_folder(folder.name, owner, allow_subtitle_draft=True) == folder
    try:
        api._owned_folder(folder.name, other, allow_subtitle_draft=True)
    except api.ApiError:
        pass
    else:
        raise AssertionError("Other employee could access a private subtitle draft")

    mobile_manual.write(folder / mobile_subtitles.RESULT, {"state": "failed", "message": "字幕需重试"})
    failed, = api._list_jobs(owner, 10)["jobs"]
    assert failed["state"] == "failed" and failed["error"] == "字幕需重试"

    (folder / api.OWNER_FILE).write_text(owner["employee_id"], encoding="utf-8")
    mobile_manual.write(folder / "news-job-request.json", {"news_subtitle_only": True,
                                                           "news_manual_upload": True,
                                                           "video_subject": "已确认标题"})
    rendered, = api._list_jobs(owner, 10)["jobs"]
    assert rendered["id"] == draft["id"] and rendered["subtitle_draft_state"] is None
    assert rendered["title"] == "已确认标题"
