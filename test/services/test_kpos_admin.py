import json

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.services import kpos_admin, kpos_workspaces, news_auth


ADMIN = "/admin-api"
PASSWORD = "local-test-password"
IP = "192.0.2.10"


@pytest.fixture
def gateway(tmp_path, monkeypatch):
    key = tmp_path / "test.key"
    key.write_text("a" * 64)
    monkeypatch.setenv("KPOS_SESSION_KEY_FILE", str(key))
    stores = {}
    for country in ("vn", "my", "th"):
        monkeypatch.setenv("KPOS_WORKSPACE", country)
        store = news_auth.StaffStore(tmp_path / country / "staff.sqlite3")
        store.configure_admin("mika", PASSWORD)
        stores[country] = store
    entry = stores["th"]
    monkeypatch.setattr(kpos_admin, "_store", lambda: entry)
    monkeypatch.setenv("MPT_HOME", str(tmp_path / "th"))
    peer = TestClient(Starlette(routes=kpos_workspaces.routes), client=("127.0.0.1", 12345))

    def exchange(country, action, ip, **fields):
        with monkeypatch.context() as worker:
            worker.setattr(news_auth, "StaffStore", lambda: stores[country])
            worker.setenv("MPT_HOME", str(tmp_path / country))
            result = peer.post("/_kpos/internal/session", headers={"X-Kpos-Session-Key": "a" * 64},
                               json={"action": action, "ip": ip, **fields})
        if result.status_code != 200:
            raise kpos_workspaces.WorkspaceLoginError(result.json()["error"], result.status_code)
        return result.json()

    monkeypatch.setattr(kpos_workspaces, "_exchange", exchange)
    app = Starlette(routes=kpos_admin.routes)
    client = TestClient(app, base_url="https://kpos.test", client=(IP, 12345))
    return client, stores


def login(client):
    return client.post(ADMIN + "/auth/login", json={"username": "mika", "password": PASSWORD})


def test_vietnam_work_sharing_permission_stays_in_vietnam(gateway):
    client, _ = gateway
    assert login(client).status_code == 200
    vn_root = ADMIN + "/workspaces/vn"
    th_root = ADMIN + "/workspaces/th"
    assert client.post(vn_root + "/accounts", json={"name": "VN editor", "code": "8400001"}).status_code == 200
    assert client.post(th_root + "/accounts", json={"name": "TH editor", "code": "6600001"}).status_code == 200

    def employee(root):
        return client.get(root + "/accounts").json()["items"][0]

    vn = employee(vn_root)
    th = employee(th_root)
    assert vn["canShareWorks"] is False
    assert client.post(vn_root + "/works-sharing", json={"id": th["id"], "enabled": True}).status_code == 404
    assert client.post(vn_root + "/works-sharing", json={"id": vn["id"], "enabled": True}).status_code == 200
    assert employee(vn_root)["canShareWorks"] is True
    assert employee(th_root)["canShareWorks"] is False
    assert client.post(vn_root + "/works-sharing", json={"id": vn["id"], "enabled": False}).status_code == 200
    assert employee(vn_root)["canShareWorks"] is False


def test_admin_auth_rejects_employee_session_and_expires_at_logout(gateway):
    client, stores = gateway
    store = stores["th"]
    code = store.create_staff("mika", employee_id="6612345")["employee_id"]
    staff_token = store.create_session(code, IP, 3600)
    assert client.get(ADMIN + "/me").status_code == 401
    assert client.get(ADMIN + "/me", headers={"Authorization": f"Bearer {staff_token}"}).status_code == 401
    assert client.get(ADMIN + "/workspaces/th/accounts", headers={
        "Cookie": f"{kpos_admin.COOKIE}={staff_token}"
    }).status_code == 403
    assert client.post(ADMIN + "/workspaces/th/staff-code", json={"id": "0" * 64}, headers={
        "Cookie": f"{kpos_admin.COOKIE}={staff_token}"
    }).status_code == 403
    assert client.post(ADMIN + "/workspaces/th/staff-code", json={"id": "0" * 64}).status_code == 401
    wrong = client.post(ADMIN + "/auth/login", json={"username": "mika", "password": "wrong"})
    assert wrong.status_code == 401
    response = login(client)
    assert response.status_code == 200
    assert {w["id"]: w["prefix"] for w in response.json()["workspaces"]} == {"th": "66", "vn": "84", "my": "60"}
    cookie = response.headers["set-cookie"].lower()
    assert all(part in cookie for part in ("httponly", "secure", "samesite=strict", "path=/admin-api"))
    assert response.headers["cache-control"] == "private, no-store"
    session = client.cookies.get(kpos_admin.COOKIE)
    assert client.post(ADMIN + "/auth/logout", content="action=logout").status_code == 415
    assert client.get(ADMIN + "/me").status_code == 200
    assert client.post(ADMIN + "/auth/logout", json={}).status_code == 200
    assert store.resume_session(session) is None
    assert client.get(ADMIN + "/me").status_code == 401


@pytest.mark.parametrize(("country", "prefix"), [("th", "66"), ("my", "60"), ("vn", "84")])
def test_admin_staff_lifecycle_uses_only_owning_country(gateway, country, prefix):
    client, stores = gateway
    assert login(client).status_code == 200
    root = f"{ADMIN}/workspaces/{country}"
    store = stores[country]
    assert client.post(root + "/accounts", json={"name": "编辑", "code": "9900001"}).status_code == 400
    response = client.post(root + "/accounts", json={"name": "编辑", "code": prefix + "00001", "validityHours": 24})
    assert response.status_code == 200, response.text
    code = response.json()["fullCode"]
    assert code == "MK-" + prefix + "00001"
    assert store.get_user(code)
    assert all(not db.get_user(code) for key, db in stores.items() if key != country)
    assert client.post(root + "/accounts", json={"name": "重复", "code": prefix + "00001"}).status_code == 400
    response = client.get(root + "/accounts")
    assert code not in response.text
    handle = response.json()["items"][0]["id"]
    revealed = client.post(root + "/staff-code", json={"id": handle})
    assert revealed.status_code == 200 and revealed.json() == {"fullCode": code}
    assert revealed.headers["cache-control"] == "private, no-store"
    other = "my" if country != "my" else "th"
    assert client.post(f"{ADMIN}/workspaces/{other}/staff-code", json={"id": handle}).status_code == 404
    employee = store.authenticate_staff(code, IP)
    token = store.create_session(employee["employee_id"], IP, 3600)
    assert client.post(root + "/staff-action", json={"action": "kick", "id": handle}).status_code == 200
    assert store.resume_session(token) is None and store.get_user(code)
    token = store.create_session(code, IP, 3600)
    assert client.post(root + "/staff-action", json={"action": "disable", "id": handle}).status_code == 200
    assert store.resume_session(token) is None and store.get_user(code) is None
    assert client.post(root + "/staff-code", json={"id": handle}).json() == {"fullCode": code}
    assert store.get_user(code) is None
    assert client.post(root + "/staff-action", json={"action": "enable", "id": handle}).status_code == 200
    assert store.get_user(code)
    audit = client.get(root + "/audit")
    assert "登录成功" in audit.text and code not in audit.text


def test_admin_blocks_ip_without_self_lockout_and_reads_persisted_jobs(gateway, tmp_path):
    client, stores = gateway
    assert login(client).status_code == 200
    root = ADMIN + "/workspaces/my"
    assert client.post(root + "/ips", json={"action": "block", "address": IP}).status_code == 400
    assert client.post(root + "/ips", json={"action": "block", "address": "192.0.2.99"}).status_code == 200
    assert stores["my"].is_ip_blocked("192.0.2.99")
    assert not stores["th"].is_ip_blocked("192.0.2.99")
    assert client.post(root + "/ips", json={"action": "unblock", "address": "192.0.2.99"}).status_code == 200
    assert not stores["my"].is_ip_blocked("192.0.2.99")
    folder = tmp_path / "my/storage/tasks/00000000-0000-0000-0000-000000000001"
    folder.mkdir(parents=True)
    (folder / "news-job-request.json").write_text(json.dumps({"video_subject": "大马测试剪辑", "news_deep": True}))
    (folder / "news-job-status.json").write_text(json.dumps({"state": 1}))
    assert client.get(root + "/jobs").json()["items"][0]["staffCode"] is None
    (folder / "news-owner").write_text("MK-6012345")
    jobs = client.get(root + "/jobs").json()["items"]
    assert [(job["title"], job["kind"], job["status"]) for job in jobs] == [("大马测试剪辑", "deep", "done")]
    assert jobs[0]["staffCode"] == "MK-60123••"
    assert "MK-6012345" not in json.dumps(jobs)
    assert client.get(ADMIN + "/workspaces/th/jobs").json()["items"] == []
