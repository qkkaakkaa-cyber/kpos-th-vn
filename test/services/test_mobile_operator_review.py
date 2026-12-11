import json
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.services import mobile_api as api, mobile_operator_review, mobile_works as works, operator_review
from app.services.news_auth import LoginError, StaffStore


@pytest.fixture
def newsroom(tmp_path, monkeypatch):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setenv("KPOS_OPERATOR_TEST_MODE", "1")
    store = StaffStore(tmp_path / "private" / "staff.sqlite3")
    store.configure_admin("mika", "local-test-password")
    store.create_staff("mika", "编辑", employee_id="6612345")
    store.create_staff("mika", "审核员", employee_id="6612346", operator=True)
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    monkeypatch.setattr(api, "_store", lambda: store)
    monkeypatch.setattr(api, "_tasks_root", lambda: tasks)
    client = TestClient(Starlette(routes=api.routes), base_url="https://app.test")

    def login(employee):
        result = client.post(api.PREFIX + "/login", json={"employee_id": employee})
        assert result.status_code == 200, result.text
        return {"Authorization": "Bearer " + result.json()["token"]}, result.json()["user"]

    def add_work(owner="MK-6612345", **fields):
        folder = tasks / str(uuid4())
        folder.mkdir()
        (folder / "final-1.mp4").write_bytes(b"video-fixture-bytes")
        (folder / "news-owner").write_text(owner)
        (folder / "news-job-request.json").write_text(json.dumps({"news_finished_work": True}))
        works._write(folder / works.WORK, {
            "title": "测试视频", "uploaded_at": time.time(), "seconds": 48, "tag": "THAIS快讯",
            "review": {"state": "pass"}, **fields,
        })
        return folder

    return client, store, login, add_work


def test_role_isolated_from_editor_routes_and_legacy_web_login(newsroom):
    client, store, login, _ = newsroom
    operator, profile = login("6612346")
    editor, editor_profile = login("6612345")
    assert profile["role"] == "operator" and profile["roles"] == ["operator"]
    assert editor_profile["roles"] == ["editor"]
    assert client.get(api.PREFIX + "/me", headers=operator).json()["user"] == profile
    assert client.get(api.PREFIX + "/operator/works", headers=editor).json() == {"code":"forbidden", "params":{}}
    assert client.get(api.PREFIX + "/operator/works").status_code == 401
    for path in ("/jobs", "/works"):
        assert client.get(api.PREFIX + path, headers=operator).status_code == 403
    assert client.post(api.PREFIX + "/uploads", headers=operator).status_code == 403
    assert store.resume_session(operator["Authorization"].split()[1]) is None
    with pytest.raises(LoginError):
        store.authenticate_staff("6612346", "192.0.2.20")


def test_language_roundtrips_through_same_account(newsroom):
    client, store, login, _ = newsroom
    auth, _ = login("6612346")
    for language in ("th", "my", "zh"):
        reply = client.put(api.PREFIX + "/me/settings", headers=auth, json={"language":language})
        assert reply.json() == {"language":language}
        assert store.get_user("MK-6612346")["interface_language"] == language
        assert client.get(api.PREFIX + "/me", headers=auth).json()["user"]["language"] == language
    assert client.put(api.PREFIX + "/me/settings", headers=auth, json={"language":"vi"}).status_code == 400


def test_approve_publish_manual_link_and_private_media(newsroom):
    client, _, login, add_work = newsroom
    auth, _ = login("6612346")
    folder = add_work()
    root = api.PREFIX + "/operator"
    path = root + "/works/" + folder.name
    rows = client.get(root + "/works", headers=auth).json()
    assert len(rows) == 1 and rows[0]["uploader"] == "编辑" and rows[0]["status"] == "pending"
    assert rows[0]["uploaded_at"].endswith("Z")
    assert client.get(path + "/video").status_code == 401
    media = client.get(path + "/video", headers={**auth, "Range": "bytes=0-4"})
    assert media.status_code == 206 and media.content == b"video"
    assert client.post(path + "/approve", headers=auth, json={"checks":[1]*5}).status_code == 400
    assert client.post(path + "/approve", headers=auth, json={"checks":[True]}).json()["code"] == "checksIncomplete"
    assert client.post(path + "/approve", headers=auth, json={"checks":[True]*5}).status_code == 200
    assert all(row["mode"] == "manual" for row in client.get(root + "/platforms", headers=auth).json())
    body = {"caption":"测试文案", "platforms":["facebook"]}
    assert client.post(path + "/publish", headers=auth, json=body).status_code == 400
    assert not works._read(folder / works.WORK)["operator_review"]["publishes"]
    assert client.post(path + "/publish", headers=auth, json={**body, "platforms":["douyin"]}).status_code == 200
    record = client.get(root + "/works", headers=auth).json()[0]["publishes"][0]
    manual = path + "/publishes/" + record["id"] + "/mark-done"
    assert record["state"] == "manual"
    assert client.post(manual, headers=auth, json={"link":"https://"}).json()["code"] == "badLink"
    assert client.post(manual, headers=auth, json={"link":"https://www.douyin.com/video/123"}).status_code == 200
    result = client.get(root + "/works", headers=auth).json()[0]["publishes"][0]
    assert result["state"] == "done" and result["at"].endswith("Z") and result["link"].endswith("/123")
    assert works._read(folder / works.WORK)["review"] == {"state":"pass"}


def test_self_review_and_non_active_work(newsroom):
    client, _, login, add_work = newsroom
    auth, _ = login("6612346")
    root = api.PREFIX + "/operator/works"
    self_upload = add_work(owner="MK-6612346")
    assert client.post(root + "/" + self_upload.name + "/approve", headers=auth,
                       json={"checks":[True]*5}).json()["code"] == "selfReview"
    other = add_work()
    assert client.post(root + "/" + other.name + "/reject", headers=auth,
                       json={"reasons":[1], "note":"需补画面"}).status_code == 200
    assert works._read(other / works.WORK)["operator_review"]["reject_reasons"] == [1]
    hidden = add_work(not_adopted=True)
    assert hidden.name not in [row["id"] for row in client.get(root, headers=auth).json()]
    assert client.get(root + "/" + hidden.name + "/video", headers=auth).status_code == 404


def test_test_mode_can_be_closed_without_granting_editor_access(newsroom, monkeypatch):
    client, store, login, _ = newsroom
    auth, _ = login("6612346")
    monkeypatch.delenv("KPOS_OPERATOR_TEST_MODE")
    assert client.get(api.PREFIX + "/me", headers=auth).status_code == 401
    assert client.get(api.PREFIX + "/operator/works", headers=auth).status_code == 403
    with pytest.raises(ValueError):
        store.create_staff("mika", employee_id="6612347", operator=True)


def test_schedule_cancel_and_retry_reach_injected_test_publisher(newsroom):
    class TestPublisher:
        def __init__(self):
            self.submissions = []
            self.cancellations = []

        def submit(self, work, platform, _caption, schedule_at):
            self.submissions.append((work["id"], platform, schedule_at))

        def cancel(self, _work, publish):
            self.cancellations.append(publish["id"])

    _, _, login, add_work = newsroom
    auth, _ = login("6612346")
    folder = add_work()
    publisher = TestPublisher()
    client = TestClient(Starlette(routes=mobile_operator_review.routes(api, publisher=publisher)))
    root = api.PREFIX + "/operator/works"
    path = root + "/" + folder.name
    assert client.post(path + "/approve", headers=auth, json={"checks": [True] * 5}).status_code == 200

    scheduled = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(minutes=5)
    body = {"platforms": ["facebook"], "caption": "测试文案"}
    assert client.post(path + "/publish", headers=auth,
                       json={**body, "schedule_at": scheduled.isoformat()}).status_code == 200
    state = client.get(root, headers=auth).json()[0]["publishes"][0]
    assert state["state"] == "scheduled"
    assert publisher.submissions == [(folder.name, "facebook", scheduled)]
    assert client.post(path + "/publishes/" + state["id"] + "/cancel",
                       headers=auth, json={}).status_code == 200
    assert publisher.cancellations == [state["id"]]
    assert client.get(root, headers=auth).json()[0]["status"] == "approved"

    assert client.post(path + "/publish", headers=auth, json=body).status_code == 200
    record = works._read(folder / works.WORK)["operator_review"]
    publish_id = record["publishes"][0]["id"]
    operator_review.record_result(record, publish_id, ok=False, now=scheduled)
    record["publishes"][0]["at"] = scheduled.isoformat()
    works._update(folder, lambda saved: saved.update(operator_review=record))
    assert client.post(path + "/publishes/" + publish_id + "/retry", headers=auth, json={}).status_code == 200
    assert publisher.submissions[1:] == [(folder.name, "facebook", None)] * 2
    assert client.get(root, headers=auth).json()[0]["publishes"][0]["state"] == "queued"
