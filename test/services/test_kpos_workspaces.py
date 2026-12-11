from datetime import datetime, timezone

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.services import kpos_workspaces as workspaces
from app.services.news_auth import StaffStore


def test_internal_session_checks_proof_and_mints_only_local_tokens(tmp_path, monkeypatch):
    key = tmp_path / "exchange.key"
    key.write_text("a" * 64)
    monkeypatch.setenv("KPOS_SESSION_KEY_FILE", str(key))
    monkeypatch.setenv("KPOS_WORKSPACE", "vn")
    store = StaffStore(tmp_path / "vn" / "staff.sqlite3")
    store.configure_admin("mika", "test-password")
    user = store.create_staff("mika", employee_id="8412345")
    monkeypatch.setattr(workspaces.news_auth, "StaffStore", lambda: store)
    client = TestClient(Starlette(routes=workspaces.routes), client=("127.0.0.1", 12345))
    endpoint = "/_kpos/internal/session"
    body = {"action": "employee", "ip": "192.0.2.12", "code": user["employee_id"], "seconds": 43200}
    proof = {"X-Kpos-Session-Key": "a" * 64}
    assert client.post(endpoint, json=body).status_code == 404
    assert client.post(endpoint, json=body, headers={"X-Kpos-Session-Key": "wrong"}).status_code == 404
    assert client.post(endpoint, json={**body, "code": "6612345"}, headers=proof).status_code == 401
    staff = client.post(endpoint, json=body, headers=proof).json()
    assert staff["token"].startswith("KPVN_")
    assert store.resume_session(staff["token"])["employee_id"] == user["employee_id"]
    admin = client.post(endpoint, json={**body, "action": "admin", "seconds": 60}, headers=proof).json()
    assert store.resume_session(admin["token"])["role"] == "admin"
    client.post(endpoint, json={"action": "logout", "ip": body["ip"], "token": admin["token"]}, headers=proof)
    assert store.resume_session(admin["token"]) is None


def test_thailand_admin_can_delegate_without_extending_expiry(tmp_path, monkeypatch):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    store = StaffStore(tmp_path / "th" / "staff.sqlite3")
    store.configure_admin("mika", "test-password")
    ip = "192.0.2.12"
    code = store.create_staff("mika")["employee_id"]
    staff = store.create_session(code, ip, 120)
    admin = store.create_session("mika", ip, 120)
    issued = {}
    monkeypatch.setattr(workspaces, "_exchange", lambda country, action, ip, **fields: issued.update(fields))
    with pytest.raises(workspaces.WorkspaceLoginError):
        workspaces.admin_session(store, staff, "vn", ip, 43200)
    with pytest.raises(workspaces.WorkspaceLoginError):
        workspaces.admin_session(store, admin, "th", ip, 43200)
    workspaces.admin_session(store, admin, "vn", ip, 43200)
    expires = datetime.fromisoformat(store.resume_session(admin)["session_expires_at"])
    assert 0 < issued["seconds"] <= 120
    assert (expires - datetime.now(timezone.utc)).total_seconds() - issued["seconds"] < 2
    assert workspaces.employee_country("mk-8411233") == "vn"
    assert workspaces.employee_country("6611233") == "th"
    assert workspaces.employee_country("6011233") == "my"
    assert workspaces.employee_country("7111233") is None


@pytest.mark.parametrize(("country", "prefix", "token_prefix"), [
    ("vn", "84", "KPVN_"),
    ("my", "60", "KPMY_"),
])
def test_central_admin_manages_peer_accounts_without_switching_session(tmp_path, monkeypatch, country, prefix, token_prefix):
    key = tmp_path / "exchange.key"
    key.write_text("a" * 64)
    monkeypatch.setenv("KPOS_SESSION_KEY_FILE", str(key))
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    thailand = StaffStore(tmp_path / "th" / "staff.sqlite3")
    thailand.configure_admin("mika", "test-password")
    editor = thailand.create_staff("mika")["employee_id"]
    ip = "192.0.2.12"
    editor_session = thailand.create_session(editor, ip, 120)
    admin_session = thailand.create_session("mika", ip, 120)
    monkeypatch.setenv("KPOS_WORKSPACE", country)
    peer = StaffStore(tmp_path / country / "staff.sqlite3")
    peer.configure_admin("mika", "test-password")
    monkeypatch.setattr(workspaces.news_auth, "StaffStore", lambda: peer)
    client = TestClient(Starlette(routes=workspaces.routes), client=("127.0.0.1", 12345))

    def exchange(destination, action, ip, **fields):
        assert destination == country
        response = client.post(
            "/_kpos/internal/session",
            headers={"X-Kpos-Session-Key": "a" * 64},
            json=dict(action=action, ip=ip, **fields),
        )
        if response.status_code != 200:
            raise workspaces.WorkspaceLoginError(response.json()["error"])
        return response.json()

    monkeypatch.setattr(workspaces, "_exchange", exchange)
    with pytest.raises(workspaces.WorkspaceLoginError):
        workspaces.manage_staff(thailand, editor_session, country, ip, "list")
    with pytest.raises(workspaces.WorkspaceLoginError, match=prefix):
        workspaces.manage_staff(
            thailand, admin_session, country, ip, "create", name="员工",
            employee_id="6612345", validity_hours=1,
        )
    code = prefix + "12345"
    account = workspaces.manage_staff(
        thailand, admin_session, country, ip, "create", name="员工",
        employee_id=code, validity_hours=1,
    )["account"]
    assert account["employee_id"] == "MK-" + code
    assert thailand.get_user(account["employee_id"]) is None
    session = workspaces.employee_session(country, code, ip, 2592000)
    assert session["token"].startswith(token_prefix)
    assert peer.resume_session(session["token"])["name"] == "员工"
    assert thailand.resume_session(session["token"]) is None
    assert workspaces.manage_staff(thailand, admin_session, country, ip, "list")["staff"] == [account]
    workspaces.manage_staff(thailand, admin_session, country, ip, "delete", employee_id=account["employee_id"])
    assert peer.get_user(account["employee_id"]) is None
    assert thailand.resume_session(admin_session)["role"] == "admin"
