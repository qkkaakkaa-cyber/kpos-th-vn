import json
from pathlib import Path
import time
from uuid import uuid4

from PIL import Image
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.services import mobile_api, mobile_tuwen, mobile_visuals, news_audio_mix, voice
from app.services.news_auth import StaffStore
from app.ui import news_audio


def test_deep_visuals_enforce_job_and_picture_ownership(tmp_path, monkeypatch):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    storage = tmp_path / "storage"
    monkeypatch.setattr(mobile_api.utils, "root_dir", lambda: str(tmp_path))
    store = StaffStore(tmp_path / "staff.sqlite3")
    store.configure_admin("mika", "test-password")
    monkeypatch.setattr(mobile_api, "_store", lambda: store)

    def auth(employee_id):
        staff = store.create_staff("mika", employee_id=employee_id)
        token = store.create_session(staff["employee_id"], "192.0.2.1", 600)
        return {"Authorization": f"Bearer {token}"}

    owner, other = auth("6611111"), auth("6622222")
    task_id = str(uuid4())
    folder = storage / "tasks" / task_id
    folder.mkdir(parents=True)
    (folder / mobile_api.OWNER_FILE).write_text("MK-6611111")
    (folder / "final-1.mp4").touch()

    def image(name):
        path = storage / name
        Image.new("RGB", (20, 30), "red").save(path)
        return path

    frames = [image("first.png"), image("second.png")]
    shots = [{"provider": "local", "url": str(frame), "duration": 0,
              "source_info": {"deep_asset": True, "kind": "image", "weight": weight}}
             for frame, weight in zip(frames, (20, 40))]
    (folder / "script.json").write_text(json.dumps({"params": {
        "news_deep": True, "video_subject": "深度测试", "video_script": "原始文案", "video_materials": shots,
    }}))
    picture, rendered = image("candidate.jpg"), image("rendered.png")
    records = tmp_path / "private" / "tuwen-records"
    records.mkdir(parents=True)
    monkeypatch.setattr(mobile_tuwen, "_record_root", lambda: records)
    owned_picture = mobile_tuwen._register_file(picture, "MK-6611111", record="test-record")
    monkeypatch.setattr(mobile_tuwen, "_files", {
        "a" * 24: ("MK-6622222", picture, time.time() + 60),
    })
    monkeypatch.setattr(mobile_api.news, "prepare_cards", lambda article, sources, date: [
        {"provider": "local", "url": str(rendered), "duration": 0} for _ in sources
    ])
    monkeypatch.setattr(mobile_api.news, "cover_or_none", lambda *args, **kwargs: None)
    queued = []
    monkeypatch.setattr(mobile_api, "_submit", lambda params, user: queued.append(params) or {"id": "queued"})

    client = TestClient(Starlette(routes=[*mobile_api.routes, *mobile_visuals.routes]), base_url="https://kpos.com")
    url = f"/api/mobile/v1/jobs/{task_id}"
    assert client.get(url + "/visuals").status_code == 401
    assert client.get(url + "/visuals", headers=other).status_code == 404
    listing = client.get(url + "/visuals", headers=owner).json()
    assert listing["editable"]
    first, second = listing["items"]
    thumbnail = "/api/mobile/v1" + first["frame"]
    assert client.get(thumbnail, headers=owner).headers["Content-Type"] == "image/jpeg"
    assert client.get(thumbnail, headers=other).status_code == 404

    changes = [{"key": first["key"], "action": "remove"},
               {"key": second["key"], "action": "replace", "picture": "/tuwen/files/" + "a" * 24}]
    assert client.post(url + "/revisuals", headers=owner, json={"changes": changes}).status_code == 404
    assert not queued
    changes[1]["picture"] = "/tuwen/files/" + owned_picture
    response = client.post(url + "/revisuals", headers=owner, json={"changes": changes})
    assert response.status_code == 201, response.text
    material, = queued[0].video_materials
    assert material.url == str(rendered)
    assert material.source_info["weight"] == 60
    original = rendered.with_suffix(".photo.png")
    assert material.source_info["original_photo"] == str(original)
    assert original.is_file()
    assert queued[0].video_script == "原始文案"
    assert json.loads((folder / "script.json").read_text())["params"]["video_materials"] == shots


def test_voice_controls_keep_old_defaults_and_cache_preview(tmp_path, monkeypatch):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setattr(mobile_api.utils, "root_dir", lambda: str(tmp_path))
    store = StaffStore(tmp_path / "staff.sqlite3")
    store.configure_admin("mika", "test-password")
    staff = store.create_staff("mika", employee_id="6612345")
    token = store.create_session(staff["employee_id"], "192.0.2.1", 600)
    monkeypatch.setattr(mobile_api, "_store", lambda: store)
    selection = news_audio.DEFAULT_NEWS_VOICE
    monkeypatch.setattr(mobile_api, "_voices", lambda: (
        [{"id": selection, "provider": "minimax"}], [{"id": "minimax", "ready": True}], selection,
    ))
    monkeypatch.setattr(mobile_api, "_music_choices", dict)
    monkeypatch.setattr(mobile_api.config, "ui", {"news_voice_rate": 1.05, "news_voice_volume_percent": 150})
    defaults = mobile_api._settings({}, duration_choices=mobile_api.DURATIONS)
    assert (defaults["voice_rate"], defaults["voice_volume"], defaults["bgm_volume"]) == (1.05, 1.5, 0.15)
    loud = mobile_api._settings({"bgm_volume": 100}, duration_choices=mobile_api.DURATIONS)
    assert loud["bgm_volume"] == 1.0
    settings = mobile_api._settings({"voice_rate": 1.25, "voice_volume_percent": 175}, duration_choices=mobile_api.DURATIONS)
    assert (settings["voice_rate"], settings["voice_volume"]) == (1.25, 1.75)
    calls = []

    def synthesize(_text, chosen, rate, output):
        calls.append((chosen, rate))
        Path(output).write_bytes(b"preview")
        return [object()]

    monkeypatch.setattr(voice, "tts", synthesize)

    def gain(path, volume):
        assert volume == 1.75
        return path

    monkeypatch.setattr(news_audio_mix, "prepare_preview_volume", gain)
    client = TestClient(Starlette(routes=mobile_api.routes), base_url="https://kpos.com")
    auth = {"Authorization": f"Bearer {token}"}
    url = "/api/mobile/v1/options/voice-preview"
    body = {"voice": selection, "voice_rate": 1.25, "voice_volume_percent": 175}
    assert client.post(url, json=body).status_code == 401
    assert client.post(url, headers=auth, json={**body, "voice": "unknown"}).status_code == 400
    for _ in range(2):
        response = client.post(url, headers=auth, json=body)
        assert response.status_code == 200, response.text
        assert response.content == b"preview"
    assert calls == [(selection, 1.25)]
