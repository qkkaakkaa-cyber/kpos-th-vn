import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.models import const
from app.models.schema import MaterialInfo, VideoParams
from app.services import mobile_api, news_jobs, task_artifacts


@pytest.fixture
def jobs(tmp_path, monkeypatch):
    monkeypatch.setattr(news_jobs.utils, "task_dir", lambda identity: str(tmp_path / identity))
    queued = []
    manager = SimpleNamespace(add_task=lambda func, *args: queued.append((func, args)))
    monkeypatch.setattr(news_jobs.webui_task, "_task_manager", manager)
    monkeypatch.setattr(news_jobs, "_manual_queue", manager)
    news_jobs._jobs.clear()
    return tmp_path, queued


def submit(jobs):
    identity = str(uuid4())
    news_jobs.submit_generation(identity, VideoParams(video_subject="新闻", news_source_url="https://thais.com/news-1/"), "owner")
    return identity


def test_failed_link_job_shows_saved_draft_in_detail_and_script(jobs, monkeypatch):
    identity = submit(jobs)
    folder = jobs[0] / identity
    draft = "这是配图处理之前保存的口播草稿。"
    task_artifacts.write_narration_draft(identity, draft)
    news_jobs._save(identity, {"state": const.TASK_STATE_FAILED, "error": "没有通过审核的新闻配图。"})

    async def user(_request):
        return {"employee_id": "owner"}

    monkeypatch.setattr(mobile_api, "_user", user)
    monkeypatch.setattr(mobile_api, "_tasks_root", lambda: jobs[0])
    client = TestClient(Starlette(routes=mobile_api.routes))
    route = f"{mobile_api.PREFIX}/jobs/{identity}"
    detail = client.get(route).json()
    assert detail["script_ready"] and not detail["has_video"]
    assert detail["state"] == "failed" and draft in detail["error"]
    assert "".join(client.get(route + "/script").json()["segments"]) == draft
    assert not (folder / "final-1.mp4").exists()


def test_queued_cancel_is_immediate_owned_and_never_starts_a_worker(jobs, monkeypatch):
    identity = submit(jobs)
    monkeypatch.setattr(news_jobs.subprocess, "Popen", lambda *a, **kw: pytest.fail("cancelled queued task started"))
    assert not news_jobs.cancel_generation(identity, "another-user")
    assert news_jobs.cancel_generation(identity, "owner")
    assert news_jobs.get_status(identity)["cancelled"]
    assert news_jobs.get_status(identity)["state"] == const.TASK_STATE_FAILED
    func, args = jobs[1][0]
    func(*args)
    assert identity not in news_jobs._jobs


@pytest.mark.parametrize("rewrite,draft", [(True, "精修前保存的口播。"), (True, ""), (False, "")])
def test_cancelled_upload_can_be_rescripted_before_preparation(jobs, monkeypatch, rewrite, draft):
    identity = str(uuid4())
    source = jobs[0] / "upload.mp4"
    source.touch()
    original_text = "编辑最初提交的内容。"
    params = VideoParams(
        video_subject="新闻", news_manual_upload=True, news_manual_rewrite=rewrite,
        news_manual_text=original_text, news_source_audio_volume=0.4, voice_name="原来的配音",
        video_materials=[MaterialInfo(provider="local", url=str(source))],
    )
    news_jobs.submit_generation(identity, params, "owner")
    if draft:
        task_artifacts.write_narration_draft(identity, draft)

    async def user(_request):
        return {"employee_id": "owner"}

    monkeypatch.setattr(mobile_api, "_user", user)
    monkeypatch.setattr(mobile_api, "_tasks_root", lambda: jobs[0])
    client = TestClient(Starlette(routes=mobile_api.routes))
    route = f"{mobile_api.PREFIX}/jobs/{identity}"
    edited = "这是编辑修改后确认的口播文案，直接用这段文字来配音和剪辑。"
    assert client.post(route + "/rescript", json={"segments": [edited]}).status_code == 409
    assert client.post(route + "/cancel").json()["script_editable"] is True
    script = client.get(route + "/script").json()
    assert script["editable"] is True
    assert "".join(script["segments"]) == (draft or ("" if rewrite else original_text))

    response = client.post(route + "/rescript", json={"segments": [edited]})
    assert response.status_code == 201, response.text
    new_id = response.json()["id"]
    assert new_id != identity
    submitted = VideoParams.model_validate_json((jobs[0] / new_id / "news-job-request.json").read_text())
    assert submitted.video_materials == params.video_materials
    assert submitted.voice_name == params.voice_name
    assert submitted.news_source_audio_volume == params.news_source_audio_volume
    assert submitted.news_manual_text == edited
    assert submitted.video_script == ""
    assert not submitted.news_manual_rewrite and not submitted.news_manual_signoff
    assert client.get(route).json()["state"] == "cancelled"


def test_manual_title_edit_reuses_approved_script_and_original_upload(jobs, monkeypatch):
    from app.services import mobile_idempotency

    root, queued = jobs
    cache = root / "idempotency"
    cache.mkdir()
    monkeypatch.setattr(mobile_idempotency, "_folder", lambda: cache)
    identity = str(uuid4())
    upload = root / "upload.mp4"
    upload.write_bytes(b"source")
    params = VideoParams(
        video_subject="旧标题", news_manual_upload=True, news_manual_rewrite=True,
        news_manual_text="原始新闻资料", voice_name="原来的配音",
        video_materials=[MaterialInfo(provider="local", url=str(upload))],
    )
    news_jobs.submit_generation(identity, params, "owner")
    folder = root / identity
    (folder / "final-1.mp4").write_bytes(b"original final")
    original_script = "这是审核完成的口播。原稿数字和事实保持一致。"
    prepared = {**params.model_dump(), "video_script": original_script,
                "news_cover_image": "original-cover.jpg", "video_materials": []}
    (folder / "script.json").write_text(json.dumps({"params": prepared}))
    news_jobs._save(identity, {"state": const.TASK_STATE_COMPLETE,
                              "progress": 100, "video_subject": params.video_subject})

    async def user(request):
        return {"employee_id": request.headers.get("x-test-owner", "owner")}

    monkeypatch.setattr(mobile_api, "_user", user)
    monkeypatch.setattr(mobile_api, "_tasks_root", lambda: root)
    client = TestClient(Starlette(routes=mobile_api.routes))
    route = f"{mobile_api.PREFIX}/jobs/{identity}"
    assert client.get(route).json()["title_editable"] is True
    assert client.post(route + "/rescript", json={"title": " "}).status_code == 400
    assert client.post(route + "/rescript", json={"title": "新标题"},
                       headers={"x-test-owner": "other"}).status_code == 404
    assert len(queued) == 1
    response = client.post(route + "/rescript", json={"title": "新标题"})
    assert response.status_code == 201, response.text
    new_id = response.json()["id"]
    assert client.post(route + "/rescript", json={"title": "新标题"}).json()["id"] == new_id
    assert len(queued) == 2
    revised = VideoParams.model_validate_json((root / new_id / "news-job-request.json").read_text())
    assert revised.news_replaces_job_id == identity
    assert revised.video_subject == revised.news_manual_card_title == "新标题"
    assert revised.news_manual_text == original_script and not revised.news_manual_rewrite
    assert revised.news_cover_image is None and revised.video_materials == params.video_materials
    assert revised.voice_name == params.voice_name
    assert (folder / "final-1.mp4").read_bytes() == b"original final"
    upload.unlink()
    assert client.get(route).json()["title_editable"] is False
    assert client.post(route + "/rescript", json={"title": "再次修改"}).status_code == 409


def test_longer_brief_rescript_keeps_approved_motion_and_number_cards(jobs, monkeypatch):
    from app.services import news_reviewed_visuals

    root, queued = jobs
    monkeypatch.setattr(news_jobs, "_deep_queue", SimpleNamespace(add_task=lambda *a: queued.append(a)))
    monkeypatch.setattr(mobile_api, "_tasks_root", lambda: root)
    monkeypatch.setattr(news_reviewed_visuals.utils, "storage_dir", lambda *a, **kw: str(root))

    async def user(_request):
        return {"employee_id": "owner"}

    monkeypatch.setattr(mobile_api, "_user", user)
    photo, animation = root / "poster.jpg", root / "animation.mp4"
    photo.touch()
    animation.touch()
    materials = [
        MaterialInfo(provider="local", url=str(photo), source_info={
            "kind": "video", "deep_asset": True, "ai_illustration": True,
            "file": str(animation), "start": 0.0, "end": 6.0, "weight": 40,
        }),
        MaterialInfo(provider="local", url=str(photo), source_info={
            "kind": "image", "deep_asset": True, "still": True, "weight": 30,
            "number_card_items": [{"value": "7亿元", "label": "涉案金额"}],
        }),
    ]
    folder = root / str(uuid4())
    folder.mkdir()
    (folder / "news-owner").write_text("owner")
    (folder / "final-1.mp4").touch()
    original = VideoParams(video_subject="测试新闻", video_script="原来的口播。",
                           news_deep=True, news_deep_kind="brief", news_duration_seconds=59,
                           news_source_url="https://thais.com/news-1/", video_materials=materials)
    (folder / "news-job-request.json").write_text(original.model_dump_json())
    (folder / "script.json").write_text(json.dumps({"params": original.model_dump(mode="json")}))
    edited = "编辑核对了原报道，补上了这段口播和案件背景。" * 15
    client = TestClient(Starlette(routes=mobile_api.routes))
    response = client.post(f"{mobile_api.PREFIX}/jobs/{folder.name}/rescript", json={"text": edited})

    assert response.status_code == 201, response.text
    request = root / response.json()["id"] / "news-job-request.json"
    submitted = VideoParams.model_validate_json(request.read_text())
    assert submitted.video_script == edited
    assert submitted.news_duration_seconds == 120
    assert submitted.video_materials == materials


def test_child_completion_bridges_state_logs_and_redacts_credentials(jobs, monkeypatch):
    identity = submit(jobs)
    original = subprocess.Popen
    events = [dict(event="state", data=dict(state=4, progress=50, news_phase="合成中")),
              dict(event="log", message="配音 sk-testsecretvalue 已完成"),
              dict(event="state", data=dict(state=1, progress=100, duration=45))]
    script = "import json\n" + "\n".join("print(" + repr(news_jobs.EVENT_PREFIX + json.dumps(e)) + ",flush=True)" for e in events)
    monkeypatch.setattr(news_jobs.subprocess, "Popen", lambda command, **kw: original([sys.executable, "-u", "-c", script], **kw))
    func, args = jobs[1][0]
    func(*args)
    assert news_jobs.get_status(identity)["state"] == const.TASK_STATE_COMPLETE
    assert news_jobs.get_status(identity)["duration"] == 45
    assert "sk-testsecretvalue" not in "\n".join(news_jobs.get_logs(identity))
    assert "[REDACTED]" in "\n".join(news_jobs.get_logs(identity))
    assert identity not in news_jobs._jobs


def test_thai_movie_completion_leaves_cover_choices_until_requested(jobs, monkeypatch):
    from app.services import mobile_cover_selection, mobile_work_similarity

    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    identity = submit(jobs)
    folder = jobs[0] / identity
    (folder / "final-1.mp4").touch()
    warmed = []
    monkeypatch.setattr(mobile_cover_selection, "prewarm", lambda _: pytest.fail("cover candidates were not requested"))
    monkeypatch.setattr(mobile_work_similarity, "prewarm_push", lambda item, owner: warmed.append((item, owner)))
    original = subprocess.Popen
    finish = news_jobs.EVENT_PREFIX + json.dumps({"event": "state", "data": {"state": 1, "progress": 100}})
    monkeypatch.setattr(news_jobs.subprocess, "Popen",
                        lambda command, **kw: original([sys.executable, "-u", "-c", f"print({finish!r})"], **kw))

    run, args = jobs[1][0]
    run(*args)

    assert news_jobs.get_status(identity)["state"] == const.TASK_STATE_COMPLETE
    assert warmed == [(folder, "owner")]


def test_thai_clip_does_not_keep_or_read_task_logs(jobs, monkeypatch):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    identity = submit(jobs)
    target = jobs[0] / identity / "news-task.log"
    assert not target.exists()
    target.write_text("old diagnostic")
    news_jobs._log(identity, "new diagnostic")
    assert target.read_text() == "old diagnostic"
    assert news_jobs.get_logs(identity) == []
    assert news_jobs.get_status(identity)["state"] == const.TASK_STATE_PROCESSING


@pytest.mark.skipif(os.name != "posix", reason="production process-group cancellation")
def test_cancel_stops_worker_and_its_encoder_without_stopping_other_processes(jobs, monkeypatch):
    identity = str(uuid4())
    news_jobs.submit_generation(identity, VideoParams(video_subject="新闻", news_manual_upload=True), "owner")
    heartbeat = jobs[0] / "encoder-heartbeat"
    grandchild = "import time,pathlib; p=pathlib.Path(" + repr(str(heartbeat)) + ");\nwhile True:\n p.open('a').write('x');time.sleep(.03)"
    event = {"event": "state", "data": {
        "state": const.TASK_STATE_PROCESSING, "progress": 0, "news_phase": "正在精修新闻口播…",
        "news_preparation_steps": [
            {"key": "prepare_draft", "name": "撰写和核对口播", "state": "running", "detail": "正在精修新闻口播…"},
            {"key": "prepare_cover", "name": "选择封面", "state": "pending", "detail": ""},
        ],
    }}
    worker = (
        "import subprocess,sys,time\n"
        f"print({news_jobs.EVENT_PREFIX + json.dumps(event)!r}, flush=True)\n"
        f"subprocess.Popen([sys.executable, '-u', '-c', {grandchild!r}])\n"
        "time.sleep(60)"
    )
    original = subprocess.Popen
    unrelated = original([sys.executable, "-c", "import time;time.sleep(60)"], start_new_session=True)
    monkeypatch.setattr(news_jobs.subprocess, "Popen", lambda command, **kw: original([sys.executable, "-u", "-c", worker], **kw))
    func, args = jobs[1][0]
    supervisor = threading.Thread(target=func, args=args)
    supervisor.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if heartbeat.exists() and news_jobs.get_status(identity).get("news_preparation_steps"):
                break
            time.sleep(.02)
        assert heartbeat.exists(), "encoder did not start"
        assert mobile_api._job(jobs[0] / identity, "owner")["steps"][0]["state"] == "running"
        assert news_jobs.cancel_generation(identity, "owner")
        supervisor.join(timeout=5)
        assert not supervisor.is_alive()
        assert news_jobs.get_status(identity)["cancelled"]
        cancelled = mobile_api._job(jobs[0] / identity, "owner")
        assert cancelled["state"] == "cancelled"
        assert cancelled["steps"][0]["state"] == "cancelled"
        assert cancelled["steps"][0]["detail"] == "已终止"
        assert all(step["state"] == "pending" for step in cancelled["steps"][1:])
        size = heartbeat.stat().st_size
        time.sleep(.15)
        assert heartbeat.stat().st_size == size
        assert unrelated.poll() is None
    finally:
        unrelated.terminate()
        unrelated.wait(timeout=3)


def test_quick_worker_can_complete_while_deep_worker_is_waiting(jobs, monkeypatch):
    monkeypatch.setattr(news_jobs.webui_task, "_task_manager", news_jobs.InMemoryTaskManager(1, 2))
    monkeypatch.setattr(news_jobs, "_deep_queue", news_jobs.InMemoryTaskManager(1, 2))
    deep_id, quick_id = str(uuid4()), str(uuid4())
    started = jobs[0] / "deep-started"
    finished = news_jobs.EVENT_PREFIX + json.dumps({"event": "state", "data": {
        "state": const.TASK_STATE_COMPLETE, "progress": 100,
    }})
    original = subprocess.Popen

    def start(command, **kwargs):
        if command[-1] == deep_id:
            script = f"import pathlib,time;pathlib.Path({str(started)!r}).touch();time.sleep(60)"
        else:
            script = f"print({finished!r}, flush=True)"
        return original([sys.executable, "-u", "-c", script], **kwargs)

    def wait_for(condition):
        deadline = time.monotonic() + 5
        while not condition() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert condition()

    monkeypatch.setattr(news_jobs.subprocess, "Popen", start)
    news_jobs.submit_generation(deep_id, VideoParams(video_subject="深度", news_deep=True), "owner")
    try:
        wait_for(started.exists)
        news_jobs.submit_generation(quick_id, VideoParams(video_subject="快讯"), "owner")
        wait_for(lambda: news_jobs.get_status(quick_id)["state"] == const.TASK_STATE_COMPLETE)
        assert news_jobs.get_status(deep_id)["state"] == const.TASK_STATE_PROCESSING
    finally:
        news_jobs.cancel_generation(deep_id, "owner")
        wait_for(lambda: deep_id not in news_jobs._jobs)


def test_unexpected_worker_exit_is_a_terminal_failure(jobs, monkeypatch):
    identity = submit(jobs)
    original = subprocess.Popen
    monkeypatch.setattr(news_jobs.subprocess, "Popen", lambda command, **kw: original([sys.executable, "-c", "raise SystemExit(3)"], **kw))
    func, args = jobs[1][0]
    func(*args)
    assert news_jobs.get_status(identity)["state"] == const.TASK_STATE_FAILED
    assert "异常退出" in news_jobs.get_status(identity)["error"]


def test_status_after_service_restart_does_not_stay_loading(jobs):
    identity = submit(jobs)
    target = jobs[0] / identity / "news-job-status.json"
    snapshot = json.loads(target.read_text())
    snapshot["supervisor_id"] = "old-service"
    target.write_text(json.dumps(snapshot))
    assert news_jobs.get_status(identity)["state"] == const.TASK_STATE_FAILED
    assert "服务重启" in news_jobs.get_status(identity)["error"]


def test_duplicate_submission_does_not_overwrite_running_request(jobs):
    identity = submit(jobs)
    target = jobs[0] / identity / "news-job-request.json"
    before = target.read_bytes()
    with pytest.raises(ValueError, match="已经提交"):
        news_jobs.submit_generation(identity, VideoParams(video_subject="另一篇"), "owner")
    assert target.read_bytes() == before
