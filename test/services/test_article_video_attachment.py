import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.services import mobile_api, mobile_download, mobile_editor_tools


ARTICLE = "https://thais.com/news-382721/"
VIDEO = "https://www.youtube.com/watch?v=gBshDBaYRuE"
UPLOAD_ID = "a" * 32


def test_article_download_returns_owned_video_receipt(tmp_path, monkeypatch):
    download = tmp_path / UPLOAD_ID
    download.mkdir()
    (download / "media.mp4").write_bytes(b"video")
    monkeypatch.setattr(mobile_download, "_base", lambda: tmp_path)
    monkeypatch.setattr(mobile_download, "_fetch", lambda _: {"file_type": "mp4", "source_url": VIDEO})

    def stage(name, file, owner, upload_id):
        assert (name, file.read(), owner, upload_id) == ("media.mp4", b"video", "editor", UPLOAD_ID)
        return {"kind": "video", "upload_id": upload_id}

    monkeypatch.setattr(mobile_api, "_stage_upload_file", stage)
    result = mobile_download._fetch_article_video({"job_id": UPLOAD_ID, "owner": "editor"})
    assert result == {"file_type": "mp4", "source_url": VIDEO, "upload_id": UPLOAD_ID}

    monkeypatch.setattr(mobile_download, "_fetch", lambda _: {"file_type": "zip"})
    with pytest.raises(mobile_editor_tools.ToolError, match="图集"):
        mobile_download._fetch_article_video({"job_id": UPLOAD_ID, "owner": "editor"})


@pytest.mark.parametrize("attach", [False, True])
def test_download_route_keeps_regular_download_independent(attach, monkeypatch):
    async def user(_):
        return "editor"

    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setattr(mobile_download, "owner_for", user)
    monkeypatch.setattr(mobile_download, "_prune", lambda: None)

    def enqueue(owner, kind, payload, worker):
        from starlette.responses import JSONResponse

        assert (owner, kind, payload["url"]) == ("editor", "download", VIDEO)
        assert worker is (mobile_download._fetch_article_video if attach else mobile_download._fetch)
        return JSONResponse({"state": "queued"}, status_code=202)

    monkeypatch.setattr(mobile_editor_tools, "_enqueue", enqueue)
    client = TestClient(Starlette(routes=mobile_download.routes))
    assert client.post(f"{mobile_api.PREFIX}/tools/download", json={"text": VIDEO, "attach_video": attach}).status_code == 202


@pytest.mark.parametrize("kind", ["quick", "deep", "brief"])
def test_article_url_and_video_are_submitted_as_distinct_inputs(kind, tmp_path, monkeypatch):
    async def user(_):
        return {"employee_id": "editor"}

    filename = str(tmp_path / "video.mp4")
    monkeypatch.setattr(mobile_api, "_user", user)
    monkeypatch.setattr(mobile_api, "IS_MALAYSIA", False)
    monkeypatch.setattr(mobile_api, "_settings", lambda *_, **__: {})

    def material(ids, account):
        assert ids == [UPLOAD_ID] and account["employee_id"] == "editor"
        return [{"provider": "local", "url": filename}]

    monkeypatch.setattr(mobile_api, "_uploaded_materials", material)
    monkeypatch.setattr(mobile_api, "_submit", lambda params, _: {
        "article": params.news_source_url, "quick_video": params.news_quick_video_file,
        "deep_video": params.news_deep_video_file,
    })
    client = TestClient(Starlette(routes=mobile_api.routes))
    video_key = "quick_video_upload_id" if kind == "quick" else "deep_video_upload_id"
    response = client.post(f"{mobile_api.PREFIX}/jobs", json={"url": ARTICLE, video_key: UPLOAD_ID,
                                                         "deep": kind == "deep", "brief": kind == "brief"})
    assert response.status_code == 201, response.text
    assert response.json() == {"article": ARTICLE, "quick_video": filename if kind == "quick" else "",
                               "deep_video": filename if kind != "quick" else ""}


def test_article_video_worker_keeps_draft_and_tracks_video_analysis(tmp_path, monkeypatch):
    from app.models.schema import MaterialInfo, VideoParams
    from app.services import news, news_uploaded_media, task_artifacts, webui_task

    video = str(tmp_path / "source.mp4")
    poster = str(tmp_path / "poster.jpg")
    narration = "这是此前已经保存的口播。"
    params = VideoParams(video_subject="新闻", news_source_url=ARTICLE,
                         news_quick_video_file=video, video_script=narration)
    saved, updates = [], []
    monkeypatch.setattr(news, "extract_article", lambda *a, **kw: {
        "url": ARTICLE, "title": "新闻", "text": narration, "image_urls": [], "published_date": "2026-12-03",
    })
    monkeypatch.setattr(news, "translate_article", lambda article, *a, **kw: article)
    monkeypatch.setattr(news, "with_story_background", lambda article, _: article)
    monkeypatch.setattr(news, "draft_script", lambda *a, **kw: pytest.fail("已有口播须直接复用"))
    monkeypatch.setattr(task_artifacts, "write_narration_draft", lambda _, script: saved.append(script))
    monkeypatch.setattr(webui_task.sm.state, "update_task", lambda _, **fields: updates.append(fields))
    monkeypatch.setattr(webui_task.tm, "start", lambda **kw: kw["params"])

    def prepare(paths, title, script, *args, report_progress, **kwargs):
        assert paths == [video] and script == narration
        for message in ("正在分析上传视频…", "正在分析第1个素材，检查原视频能否播放…",
                        "上传视频分析结束。", "正在并行挑选封面图和准备新闻标题…",
                        "正在准备新闻画面…"):
            report_progress(message)
        return [MaterialInfo(provider="local", url=poster)], poster

    monkeypatch.setattr(news_uploaded_media, "prepare_cards", prepare)
    rendered = webui_task._run_generation("test", params, capture_logs=False)
    assert saved == [narration] and rendered.video_script == narration
    snapshots = [entry for entry in updates if "news_preparation_steps" in entry]
    assert any({step["key"]: step["state"] for step in entry["news_preparation_steps"]}.get(
        "prepare_upload_analysis") == "running" for entry in snapshots)
    assert all(step["state"] == "done" for step in snapshots[-1]["news_preparation_steps"])
