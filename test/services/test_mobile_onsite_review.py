import json
import time
from types import SimpleNamespace

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.services import mobile_api, mobile_onsite_review, tiktok_autoworks, tiktok_monitor


def test_backlog_is_private_and_reviewer_decides_before_rendering(tmp_path, monkeypatch):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    now = time.time()
    backend = tiktok_autoworks.AutoWorks(tiktok_monitor.Store(tmp_path))
    producer = "MK-2221234"
    backend.enable_screened_sources(producer, now=now - 500)
    target = "7714731890929896726"
    rejected = "7714731890929896727"
    skipped = "7714731890929896728"
    separate = "7714731890929896729"
    with backend.monitor.db() as db:
        for vid, handle, status in (
            (target, tiktok_monitor.ONSITE_SOURCE, "needs_editor"),
            (rejected, tiktok_monitor.ONSITE_SOURCE, "needs_editor"),
            (skipped, tiktok_monitor.ONSITE_SOURCE, "skipped"),
            (separate, tiktok_monitor.SCREENED_SOURCE, "needs_editor"),
        ):
            film = backend.monitor.file(vid)
            film.parent.mkdir(parents=True)
            film.write_bytes(b"original video")
            url = f"https://www.tiktok.com/@{handle}/video/{vid}"
            db.execute("""INSERT INTO items(id,handle,url,description,published,discovered,state,completed,bytes)
                          VALUES (?,?,?,?,?,?,'ready',?,?)""",
                       (vid, handle, url, "Caption", now - 250, now - 240, now - 230, film.stat().st_size))
            db.execute("INSERT INTO auto_work_jobs(id,state,owner) VALUES(?,?,?)", (vid, status, producer))
    assert mobile_onsite_review.assign_backlog(now=now, workflow=backend) == 2
    assert mobile_onsite_review.assign_backlog(now=now, workflow=backend) == 0

    async def user(request):
        return {"employee_id": request.headers.get("fake-user"), "role": "editor"}

    monkeypatch.setattr(mobile_api, "_user", user)
    monkeypatch.setattr(mobile_api, "_store", lambda: SimpleNamespace(workspace="th"))
    monkeypatch.setattr(mobile_onsite_review.tiktok_autoworks, "AutoWorks", lambda: backend)
    client = TestClient(Starlette(routes=mobile_onsite_review.routes(mobile_api)))
    prefix = "/api/mobile/v1/tools/onsite-reviews"
    route = f"{prefix}/{target}"
    other = {"fake-user": producer}
    reviewer = {"fake-user": mobile_onsite_review.REVIEWER}
    assert client.get(prefix, headers=other).status_code == 403
    assert client.post(route + "/decision", headers=other, json={"decision": "continue"}).status_code == 403
    assert {item["id"] for item in client.get(prefix, headers=reviewer).json()["items"]} == {target, rejected}
    assert client.get(route + "/video").status_code == 401
    ticket = client.post(route + "/preview", headers=reviewer).json()["ticket"]
    assert client.get(route + "/video", params={"ticket": ticket}).content == b"original video"
    assert client.get(f"{prefix}/{rejected}/video", params={"ticket": ticket}).status_code == 401

    prepared, delivered = [], []

    def prepare(url, owner, **options):
        prepared.append((url, owner, options))
        return {"title": "审核后制作"}

    monkeypatch.setattr(backend, "_onsite_draft", prepare)
    monkeypatch.setattr(backend, "_render_and_push",
                        lambda job, owner: delivered.append((job["id"], owner, json.loads(job["draft"]))) or True)
    assert client.post(route + "/decision", headers=reviewer, json={"decision": "continue"}).json()["state"] == "queued"
    assert client.post(f"{prefix}/{rejected}/decision", headers=reviewer,
                       json={"decision": "reject"}).json()["state"] == "review_rejected"
    backend.tick(now=now + 3)
    backend.tick(now=now + 4)
    assert len(prepared) == 1 and prepared[0][2] == {
        "human_review": True, "inspection": None, "defer_editor_review": True,
    }
    assert delivered == [(target, producer, {"title": "审核后制作"})]
    assert client.post(route + "/decision", headers=reviewer, json={"decision": "continue"}).json()["state"] == "in_works"
    assert client.post(route + "/decision", headers=reviewer, json={"decision": "reject"}).status_code == 409


@pytest.mark.parametrize("legacy", [False, True])
def test_onsite_work_delivers_to_records_without_a_separate_material_decision(tmp_path, monkeypatch, legacy):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    backend = tiktok_autoworks.AutoWorks(tiktok_monitor.Store(tmp_path))
    producer = "MK-2221234"
    backend.enable_screened_sources(producer, now=100)
    vid = "7714731890929896726"
    handle = tiktok_monitor.ONSITE_SOURCE
    url = f"https://www.tiktok.com/@{handle}/video/{vid}"
    inspection = {"title": "现场视频", "crop_safe": True} if legacy else None
    with backend.monitor.db() as db:
        db.execute("""INSERT INTO items(id,handle,url,description,published,discovered,state,completed)
                      VALUES (?,?,?,?,101,102,'ready',103)""", (vid, handle, url, ""))
        if legacy:
            db.execute("INSERT INTO auto_work_jobs(id,state,owner,inspection) VALUES(?,'awaiting_review',?,?)",
                       (vid, producer, json.dumps(inspection)))
    prepared, delivered = [], []

    def draft(source, owner, **options):
        prepared.append((source, owner, options))
        return {"title": "现场视频"}

    def deliver(job, owner):
        assert not job["reviewed_by"]
        delivered.append(tiktok_autoworks._record_recipient(job["handle"], owner))
        return "in_records"

    monkeypatch.setattr(backend, "_onsite_draft", draft)
    monkeypatch.setattr(backend, "_render_and_push", deliver)
    backend.tick(now=110)
    backend.tick(now=111)
    backend.tick(now=112)
    assert prepared == [(url, producer, {"human_review": False, "inspection": inspection,
                                        "defer_editor_review": True})]
    assert delivered == [mobile_onsite_review.REVIEWER]
    assert backend.status()["jobs"][0]["state"] == "in_records"
