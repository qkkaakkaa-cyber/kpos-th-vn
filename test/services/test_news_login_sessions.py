from datetime import datetime, timedelta, timezone
import sqlite3

import pytest

from app.services.news_auth import StaffStore


@pytest.fixture
def store(tmp_path):
    result = StaffStore(tmp_path / "private" / "staff.sqlite3")
    result.configure_admin("mika", "admin-test-password")
    return result


def test_browser_session_survives_a_new_store_and_stores_only_a_hash(store):
    staff = store.create_staff("mika", "编辑")
    token = store.create_session(staff["employee_id"], "203.0.113.10", 3600)
    resumed = StaffStore(store.database).resume_session(token)
    assert resumed["employee_id"] == staff["employee_id"]
    assert resumed["role"] == "editor"
    assert resumed["session_expires_at"]
    assert token.encode() not in store.database.read_bytes()
    assert store.resume_session(token + "x") is None
    assert store.resume_session("bad token!") is None
    assert store.resume_session(None) is None


def test_logout_deleted_account_and_expiry_end_the_browser_session(store):
    staff = store.create_staff("mika", "编辑")
    token = store.create_session(staff["employee_id"], "203.0.113.10", 3600)
    store.end_session(token)
    assert store.resume_session(token) is None

    token = store.create_session(staff["employee_id"], "203.0.113.10", 3600)
    store.delete_staff("mika", staff["employee_id"])
    assert store.resume_session(token) is None

    other = store.create_staff("mika", "编辑2")
    token = store.create_session(other["employee_id"], "203.0.113.10", 3600)
    past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    with sqlite3.connect(store.database) as db:
        db.execute("UPDATE login_sessions SET expires_at=?", (past,))
    assert store.resume_session(token) is None


def test_temporary_code_expiry_also_ends_its_browser_session(store):
    staff = store.create_staff("mika", "临时", validity_hours=1)
    token = store.create_session(staff["employee_id"], "203.0.113.10", 3600)
    assert store.resume_session(token)
    past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    with sqlite3.connect(store.database) as db:
        db.execute("UPDATE staff SET expires_at=? WHERE employee_id=?", (past, staff["employee_id"]))
    assert store.resume_session(token) is None


def test_existing_database_gains_session_table(tmp_path):
    path = tmp_path / "private" / "staff.sqlite3"
    path.parent.mkdir(parents=True)
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE staff (employee_id TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL, "
                   "password_hash TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL)")
    store = StaffStore(path)
    store.configure_admin("mika", "admin-test-password")
    token = store.create_session("mika", "127.0.0.1", 60)
    assert store.resume_session(token)["role"] == "admin"
