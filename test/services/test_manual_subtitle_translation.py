import json
import subprocess
import time
from pathlib import Path
from uuid import uuid4

import numpy as np
import pytest
from PIL import Image, ImageDraw
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.models import const
from app.services import mobile_api as api, mobile_subtitles, news_layouts, news_subtitle_render, speech_to_text


def _video(path, color, frequency, *, inset=False):
    picture = f"color={color}:s=96x64:r=12:d=1"
    if inset:
        picture = "testsrc2=s=180x102:r=12:d=1,pad=180:320:0:109:color=gray"
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", picture,
        "-f", "lavfi", "-i", f"sine=frequency={frequency}:duration=1",
        "-c:v", "libx264", "-c:a", "aac", str(path),
    ], check=True)


def test_oneclick_source_mode_keeps_original_audio_after_trimming(tmp_path, monkeypatch):
    from app.services import mobile_oneclick

    def storage(name="", create=False):
        path = tmp_path / name
        if create:
            path.mkdir(parents=True, exist_ok=True)
        return str(path)

    async def user(request):
        return {"employee_id": request.headers.get("x-test-owner", "editor"), "role": "admin"}

    monkeypatch.setattr(api.utils, "storage_dir", storage)
    monkeypatch.setattr(api.utils, "task_dir", lambda job_id: str(tmp_path / "tasks" / job_id))
    monkeypatch.setattr(api, "_user", user)
    monkeypatch.setattr(api, "SITE_HOST", "thais.com")
    monkeypatch.setattr(speech_to_text, "transcribe", lambda *a, **kw: pytest.fail("Unexpected transcription"))
    monkeypatch.setattr(news_subtitle_render.video, "_get_configured_video_codec", lambda: "libx264")
    jobs = {}
    monkeypatch.setattr(api.news_jobs, "get_status", jobs.get)

    def submit(task_id, params, owner):
        assert params.news_subtitle_only and params.subtitle_enabled is False
        assert not params.video_script and not params.bgm_type and not params.bgm_volume
        folder = api._task_folder(task_id)
        folder.mkdir(parents=True)
        (folder / api.OWNER_FILE).write_text(owner)
        (folder / "news-job-request.json").write_text(params.model_dump_json())
        rendered = news_subtitle_render.render(task_id, params, lambda *_args, **_kwargs: None)
        jobs[task_id] = {"state": const.TASK_STATE_COMPLETE, **rendered}

    monkeypatch.setattr(api.news_jobs, "submit_generation", submit)
    _video(tmp_path / "first.mp4", "red", 440)
    _video(tmp_path / "second.mp4", "blue", 660)
    manifest = tmp_path / "parts.ffconcat"
    manifest.write_text("file first.mp4\nfile second.mp4\n")
    source = tmp_path / "original.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "concat", "-i", str(manifest),
                    "-c", "copy", str(source)], check=True)
    media = mobile_oneclick._register(source, "editor")
    body = {"upload_ids": [media], "idempotency_key": str(uuid4()), "mode": "source",
            "title": "原声成片", "source_trim_start": 1.1, "music": "auto", "bgm_volume": 100,
            "source_volume": 0, "text": ""}
    client = TestClient(Starlette(routes=api.routes))
    route = api.PREFIX + "/jobs/upload"
    assert client.post(route, json=body, headers={"x-test-owner": "other"}).status_code == 400
    response = client.post(route, json=body)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["has_video"] and result["subtitle_only"] and not result["script_ready"]
    assert client.post(route, json=body).json()["id"] == result["id"]
    assert len(jobs) == 1
    final = api._task_folder(result["id"]) / "final-1.mp4"
    samples = np.frombuffer(subprocess.check_output([
        "ffmpeg", "-nostdin", "-v", "error", "-ss", "0.12", "-i", str(final),
        "-t", "0.25", "-ac", "1", "-ar", "8000", "-f", "f32le", "-",
    ]), dtype="<f4")
    expected = np.fft.rfftfreq(samples.size, 1 / 8000)[np.abs(np.fft.rfft(samples)).argmax()]
    assert expected == pytest.approx(660, abs=5)
    assert np.sqrt(np.mean(samples ** 2)) > 0.06
    length = float(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(final),
    ], text=True))
    assert length == pytest.approx(0.92, abs=0.1)


def test_oneclick_reuses_subtitle_review_and_keeps_cues_aligned_after_trim(tmp_path, monkeypatch):
    from app.services import mobile_oneclick

    def storage(name="", create=False):
        path = tmp_path / name
        if create:
            path.mkdir(parents=True, exist_ok=True)
        return str(path)

    async def user(request):
        return {"employee_id": request.headers.get("x-test-owner", "editor"), "role": "admin"}

    monkeypatch.setattr(api.utils, "storage_dir", storage)
    monkeypatch.setattr(api.utils, "task_dir", lambda job_id: str(tmp_path / "tasks" / job_id))
    monkeypatch.setattr(api, "_user", user)
    monkeypatch.setattr(api, "SITE_HOST", "thais.com")
    monkeypatch.setattr(speech_to_text, "is_enabled", lambda: True)
    monkeypatch.setattr(speech_to_text, "transcribe", lambda *_args, **_kwargs: {"words": [
        {"type": "word", "start": 0.04, "end": 0.20, "text": "ก่อนตัด", "speaker_id": "one"},
        {"type": "word", "start": 0.36, "end": 0.90, "text": "สวัสดี", "speaker_id": "two"},
    ]})

    def translate(prompt, **_kwargs):
        values = json.loads(prompt.split("输入：\n", 1)[1])
        return json.dumps({key: "大家好。" for key in values}, ensure_ascii=False)

    monkeypatch.setattr(mobile_subtitles.llm, "_generate_response", translate)
    monkeypatch.setattr(news_subtitle_render.video, "_get_configured_video_codec", lambda: "libx264")
    captions = []

    def mask(text):
        captions.append(text)
        return np.full((24, 200, 3), (0, 255, 0), dtype=np.float32), np.ones((24, 200, 1), dtype=np.float32)

    monkeypatch.setattr(news_subtitle_render, "_caption_mask", mask)
    jobs = {}
    monkeypatch.setattr(api.news_jobs, "get_status", jobs.get)

    def submit(task_id, params, owner):
        assert params.news_source_trim_start == 0.30
        assert params.news_subtitle_only and params.subtitle_enabled and not params.video_script
        assert [row["text"] for row in params.news_subtitle_cues] == ["你好。"]
        folder = api._task_folder(task_id)
        (folder / api.OWNER_FILE).write_text(owner)
        (folder / "news-job-request.json").write_text(params.model_dump_json())
        rendered = news_subtitle_render.render(task_id, params, lambda *_args, **_kwargs: None)
        jobs[task_id] = {"state": const.TASK_STATE_COMPLETE, **rendered}

    monkeypatch.setattr(api.news_jobs, "submit_generation", submit)
    source = tmp_path / "original.mp4"
    _video(source, "red", 440)
    upload_id = mobile_oneclick._register(source, "editor")
    client = TestClient(Starlette(routes=api.routes))
    request = {"idempotency_key": str(uuid4()), "upload_ids": [upload_id], "source_trim_start": 0.30}
    response = client.post(api.PREFIX + "/subtitles", json=request)
    assert response.status_code == 201, response.text
    task_id = response.json()["id"]
    route = f"{api.PREFIX}/subtitles/{task_id}"
    assert client.get(route + "/source", headers={"x-test-owner": "other"}).status_code == 404
    assert client.get(route + "/source", headers={"Range": "bytes=0-15"}).status_code == 206
    for _ in range(100):
        state = client.get(route).json()
        if state["state"] != "processing":
            break
        time.sleep(0.03)
    assert state["state"] == "ready", state
    cue, = state["cues"]
    assert cue["original"] == "สวัสดี" and cue["text"] == "大家好。" and cue["start"] == 0.36
    clip, = state["materials"]
    assert clip["width"] > 0 and clip["height"] > 0 and clip["duration"] > 0
    assert "file" not in clip
    listed = client.get(f"{api.PREFIX}/jobs/{task_id}").json()
    assert listed["subtitle_draft_state"] == "ready" and listed["subtitle_only"]
    assert client.get(route + "/source/0", headers={"Range": "bytes=0-15"}).status_code == 206
    assert client.get(route + "/source/0", headers={"x-test-owner": "other"}).status_code == 404
    assert client.get(route + "/source/1").status_code == 404
    result = client.post(route + "/export", json={"title": "原声翻译", "subtitles": {cue["id"]: "你好。"}})
    assert result.status_code == 201, result.text
    assert captions == ["你好。"]
    final = api._task_folder(task_id) / "final-1.mp4"
    pixels = np.frombuffer(subprocess.check_output([
        "ffmpeg", "-nostdin", "-v", "error", "-ss", "0.12", "-i", str(final),
        "-vf", "crop=8:8:536:1345", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]), dtype=np.uint8).reshape(-1, 3)
    assert pixels[:, 1].mean() > 200


@pytest.mark.parametrize(("layout", "fit", "inset", "badges", "delete_second", "enabled"), [
    ("newsroom", "auto", False, (False, False), False, True),
    ("fullscreen", "contain", False, (False, False), False, True),
    ("fullscreen", "cover", False, (True, True), False, True),
    ("fullscreen", "cover", True, (False, True), False, True),
    ("fullscreen", "contain", False, (False, False), True, True),
    ("fullscreen", "contain", False, (False, False), True, False),
])
def test_review_then_export_preserves_source_timeline_and_logo(layout, fit, inset, badges, delete_second, enabled, tmp_path, monkeypatch):
    def storage(name="", create=False):
        path = tmp_path / name
        if create:
            path.mkdir(parents=True, exist_ok=True)
        return str(path)

    async def user(request):
        return {"employee_id": request.headers.get("x-test-owner", "editor"), "role": "admin"}

    monkeypatch.setattr(api.utils, "storage_dir", storage)
    monkeypatch.setattr(api.utils, "task_dir", lambda job_id: str(tmp_path / "tasks" / job_id))
    monkeypatch.setattr(api, "_user", user)
    monkeypatch.setattr(speech_to_text, "is_enabled", lambda: True)
    monkeypatch.setattr(speech_to_text, "transcribe", lambda *args, **kwargs: {"words": [
        {"type": "word", "start": 0.10, "end": 0.50, "text": "สวัสดี", "speaker_id": "one"},
        {"type": "word", "start": 0.62, "end": 0.95, "text": "ครับ", "speaker_id": "one"},
    ]})

    def translate(prompt, **kwargs):
        keys = json.loads(prompt.split("输入：\n", 1)[1])
        return json.dumps({key: "大家好。" for key in keys}, ensure_ascii=False)

    monkeypatch.setattr(mobile_subtitles.llm, "_generate_response", translate)
    monkeypatch.setattr(news_subtitle_render.video, "_get_configured_video_codec", lambda: "libx264")
    brand = tmp_path / "brand.png"
    image = Image.new("RGBA", news_layouts.SIZE)
    ImageDraw.Draw(image).rectangle((152, 180, 222, 250), fill="#EEAA22")
    image.save(brand)
    monkeypatch.setattr(news_layouts, "brand_path", lambda: brand)
    cover_brands = []
    add_cover_logo = news_layouts.add_cover_logo

    def track_cover_brand(picture, path):
        cover_brands.append(path)
        return add_cover_logo(picture, path)

    monkeypatch.setattr(news_layouts, "add_cover_logo", track_cover_brand)

    jobs, states = [], {}
    monkeypatch.setattr(api.news_jobs, "get_status", lambda task_id: states.get(task_id))

    def submit(task_id, params, owner):
        jobs.append(task_id)
        folder = api._task_folder(task_id)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / api.OWNER_FILE).write_text(owner, encoding="utf-8")
        (folder / "news-job-request.json").write_text(params.model_dump_json(), encoding="utf-8")
        result = news_subtitle_render.render(task_id, params, lambda *args, **kwargs: None)
        states[task_id] = {"state": const.TASK_STATE_COMPLETE, **result}

    monkeypatch.setattr(api.news_jobs, "submit_generation", submit)
    client = TestClient(Starlette(routes=api.routes))
    ids = []
    for index, (color, frequency) in enumerate([("red", 440), ("blue", 660)], 1):
        source = tmp_path / f"raw-{index}.mp4"
        _video(source, color, frequency, inset=inset and index == 1)
        uploaded = client.post(api.PREFIX + "/uploads",
                               files={"file": (source.name, source.read_bytes(), "video/mp4")})
        assert uploaded.status_code == 201, uploaded.text
        ids.append(uploaded.json()["upload_id"])

    request = {"idempotency_key": str(uuid4()), "upload_ids": ids}
    response = client.post(api.PREFIX + "/subtitles", json=request)
    assert response.status_code == 201, response.text
    task_id = response.json()["id"]
    route = f"{api.PREFIX}/subtitles/{task_id}"
    assert client.post(api.PREFIX + "/subtitles", json=request).json()["id"] == task_id
    assert client.get(route, headers={"x-test-owner": "other"}).status_code == 404
    for _ in range(100):
        state = client.get(route).json()
        if state["state"] != "processing":
            break
        time.sleep(0.03)
    assert state["state"] == "ready", state
    assert [cue["clip"] for cue in state["cues"]] == [0, 1]
    assert [cue["text"] for cue in state["cues"]] == ["大家好。", "大家好。"]
    assert len(state["materials"]) == 2 and client.get(route + "/source/1").status_code == 200
    assert not jobs
    pending, = client.get(api.PREFIX + "/jobs").json()["jobs"]
    assert pending["id"] == task_id and pending["subtitle_draft_state"] == "ready"
    assert not pending["has_video"]

    rendered_rows=[]
    render_clip=news_subtitle_render._write_clip
    def track_clip(source,work,index,rows,**kwargs):
        rendered_rows.append([row["text"] for row in rows])
        return render_clip(source,work,index,rows,**kwargs)
    monkeypatch.setattr(news_subtitle_render,"_write_clip",track_clip)
    approval = {"layout": layout, "frame_fit": fit, "title": "现场采访", "subtitle_enabled": enabled,
                "subtitles": {"1": "大家好。", "2": "" if delete_second else "欢迎观看。"}}
    result = client.post(route + "/export", json=approval)
    assert result.status_code == 201, result.text
    assert result.json()["subtitle_only"] and result.json()["has_video"]
    assert result.json()["script_ready"] is False
    assert client.post(route + "/export", json=approval).json()["id"] == task_id
    assert jobs == [task_id]
    assert rendered_rows == ([["大家好。"], [] if delete_second else ["欢迎观看。"]] if enabled else [[], []])
    assert cover_brands == ([brand] * 3 if badges[0] else [])

    final = api._task_folder(task_id) / "final-1.mp4"
    if not enabled:
        picture = subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-ss", "0.2", "-i", str(final),
            "-frames:v", "1", "-vf", "crop=850:140:115:1340", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
        pixels = np.frombuffer(picture,dtype=np.uint8).reshape(-1,3)
        assert not np.any(np.all(pixels>220,axis=1)), "disabled captions must not paint white text over the source"
    assert client.get(f"{api.PREFIX}/jobs/{task_id}/video").status_code == 200
    assert client.get(route + "/covers/2").status_code == 200
    assert client.post(route + "/cover", json={"number": 2}).status_code == 200
    assert (final.parent / "cover.jpg").read_bytes() == (final.parent / "subtitle-cover-2.jpg").read_bytes()
    probe = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height,duration", "-of", "json", str(final),
    ]))["streams"]
    assert (probe[0]["width"], probe[0]["height"]) == (1080, 1920)
    assert all(1.98 <= float(stream["duration"]) < 2.08 for stream in probe)
    for (start, expected), has_badge in zip(((0.2, 440), (1.2, 660)), badges):
        badge_rgb = subprocess.check_output([
            "ffmpeg", "-nostdin", "-v", "error", "-ss", str(start), "-i", str(final),
            "-frames:v", "1", "-vf", "crop=2:2:185:205", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
        ])
        rgb = np.frombuffer(badge_rgb, dtype=np.uint8).astype(int).reshape(-1, 3)
        assert bool(np.all(np.abs(rgb - [238, 170, 34]) < 15)) == has_badge
        pcm = subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-ss", str(start), "-i", str(final),
                                       "-vn", "-t", "0.25", "-ac", "1", "-ar", "8000", "-f", "f32le", "-"])
        power = np.abs(np.fft.rfft(np.frombuffer(pcm, dtype="<f4")))
        frequencies = np.fft.rfftfreq(len(np.frombuffer(pcm, dtype="<f4")), 1 / 8000)
        assert abs(frequencies[power.argmax()] - expected) < 5

    if delete_second:
        # Reopen the completed, edited job from the server, without ASR/translation.
        before = (final.parent / "news-job-request.json").read_bytes()
        old_movie = final.read_bytes()
        job_route = f"{api.PREFIX}/jobs/{task_id}"
        for suffix in ("/subtitle-review", "/subtitle-materials/0"):
            assert client.get(job_route + suffix, headers={"x-test-owner": "other"}).status_code == 404
        reopened = client.get(job_route + "/subtitle-review")
        assert reopened.status_code == 200, reopened.text
        assert reopened.json()["cues"][1]["text"] == ""
        assert reopened.json()["title"] == "现场采访"
        assert reopened.json()["subtitle_enabled"] is enabled
        assert "url" not in reopened.json()["materials"][0]
        assert client.get(job_route + "/subtitle-materials/0").content == Path(
            json.loads(before)["video_materials"][0]["url"]).read_bytes()
        monkeypatch.setattr(speech_to_text, "transcribe", lambda *a, **kw: pytest.fail("Regeneration must not recognize again"))
        monkeypatch.setattr(mobile_subtitles.llm, "_generate_response", lambda *a, **kw: pytest.fail("Must preserve manual edits"))
        approval = {**approval, "title": "手工输入的新标题", "subtitles": {"1": "修改后的字幕。", "2": ""}, "subtitle_enabled": True}
        payload = {"idempotency_key": str(uuid4()), "subtitle_settings": approval}
        regenerated = client.post(job_route + "/retry", json=payload)
        assert regenerated.status_code == 201, regenerated.text
        new_id = regenerated.json()["id"]
        assert new_id != task_id and regenerated.json()["title"] == "手工输入的新标题"
        assert client.post(job_route + "/retry", json=payload).json()["id"] == new_id
        assert jobs == [task_id, new_id]
        assert rendered_rows[-2:] == [["修改后的字幕。"], []]
        assert (final.parent / "news-job-request.json").read_bytes() == before
        assert final.read_bytes() == old_movie
        new_movie = api._task_folder(new_id) / "final-1.mp4"
        new_probe = json.loads(subprocess.check_output([
            "ffprobe", "-v", "error", "-show_entries", "stream=duration", "-of", "json", str(new_movie)
        ]))["streams"]
        assert all(1.98 <= float(stream["duration"]) < 2.08 for stream in new_probe)
        assert client.get(f"{api.PREFIX}/jobs/{new_id}/subtitle-review").json()["cues"][0]["text"] == "修改后的字幕。"
