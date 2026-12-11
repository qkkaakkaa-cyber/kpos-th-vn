from pathlib import Path
from datetime import datetime, timedelta, timezone
import re
import sqlite3
from unittest.mock import patch

import pytest
from streamlit.testing.v1 import AppTest

from app.services.news_auth import LoginError, StaffStore
from app.ui import news_login


@pytest.fixture
def store(tmp_path):
    result = StaffStore(tmp_path / "private" / "staff.sqlite3")
    result.configure_admin("mika", "admin-test-password")
    return result


def test_staff_ids_and_admin_auth_are_separate_and_login_ip_is_persistent(store):
    staff = store.create_staff("mika", "编辑")
    assert re.fullmatch(r"MK-7[0-9]{6}", staff["employee_id"])
    assert "password" not in staff
    assert (
        store.authenticate_staff(staff["employee_id"][3:], "203.0.113.10")["role"]
        == "editor"
    )
    with pytest.raises(LoginError):
        store.authenticate_staff("mika", "203.0.113.10")
    with pytest.raises(LoginError):
        store.authenticate_admin(staff["employee_id"], "", "203.0.113.10")
    assert (
        store.authenticate_admin("mika", "admin-test-password", "203.0.113.11")["role"]
        == "admin"
    )
    records = StaffStore(store.database).login_records("mika")
    assert records[0]["ip"] == "203.0.113.11"
    assert records[-1]["event"] == "登录成功"
    assert b"admin-test-password" not in store.database.read_bytes()


def test_country_prefixes_preserve_legacy_logins_and_isolate_new_accounts(tmp_path, monkeypatch):
    stores = {}
    tokens = {}
    for country, prefix in (("th", "66"), ("vn", "84"), ("my", "60")):
        database = tmp_path / country / "staff.sqlite3"
        monkeypatch.delenv("KPOS_WORKSPACE", raising=False)
        legacy = StaffStore(database)
        legacy.configure_admin("mika", "admin-test-password")
        legacy.create_staff("mika", employee_id="7111111")
        legacy_token = legacy.create_session("MK-7111111", "203.0.113.10", 3600)

        monkeypatch.setenv("KPOS_WORKSPACE", country)
        store = StaffStore(database)
        with pytest.raises(ValueError):
            store.create_staff("mika", employee_id="7222222")
        account = store.create_staff("mika", employee_id=f"{prefix}12345")
        assert store.create_staff("mika")["employee_id"].startswith(f"MK-{prefix}")
        code = account["employee_id"]
        assert store.authenticate_staff(code.lower(), "203.0.113.10")["employee_id"] == code
        assert store.authenticate_staff("7111111", "203.0.113.10")["employee_id"] == "MK-7111111"
        assert store.resume_session(legacy_token)["employee_id"] == "MK-7111111"
        stores[code] = store
        tokens[code] = store.create_session(code, "203.0.113.10", 3600)

    for code, store in stores.items():
        for other in stores.keys() - {code}:
            with pytest.raises(ValueError):
                store.create_staff("mika", employee_id=other)
            with pytest.raises(LoginError):
                store.authenticate_staff(other, "203.0.113.10")
            assert store.resume_session(tokens[other]) is None


def test_only_admin_can_add_delete_or_ban_and_deleted_accounts_stop_working(store):
    staff = store.create_staff("mika", "编辑")
    identity = staff["employee_id"]
    with pytest.raises(PermissionError):
        store.create_staff(identity)
    with pytest.raises(PermissionError):
        store.delete_staff(identity, identity)
    with pytest.raises(PermissionError):
        store.block_ip(identity, "203.0.113.10")
    with pytest.raises(PermissionError):
        store.login_records(identity)
    store.delete_staff("mika", identity)
    assert store.get_user(identity) is None
    with pytest.raises(LoginError):
        store.authenticate_staff(identity, "203.0.113.10")
    assert not store.list_staff("mika")


def test_thai_automation_staff_has_a_reserved_prefix_and_can_log_in(tmp_path, monkeypatch):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    store = StaffStore(tmp_path / "staff.sqlite3")
    store.configure_admin("mika", "admin-test-password")
    staff = store.create_automation_staff("mika")
    code = staff["employee_id"]
    assert re.fullmatch(r"MK-222[0-9]{4}", code)
    assert store.create_automation_staff("mika")["employee_id"] == code
    assert store.authenticate_staff(code[3:], "203.0.113.10")["name"] == "自动化推送"
    with pytest.raises(ValueError):
        store.create_staff("mika", "其他员工", employee_id="2221111")
    with pytest.raises(PermissionError):
        store.create_automation_staff(code)
    monkeypatch.setenv("KPOS_WORKSPACE", "vn")
    other = StaffStore(store.database)
    with pytest.raises(LoginError):
        other.authenticate_staff(code, "203.0.113.10")
    with pytest.raises(ValueError):
        other.create_automation_staff("mika")


@pytest.mark.parametrize("hours", [1, 24])
def test_temporary_codes_expire_for_new_logins_and_existing_sessions(store, hours):
    account = store.create_staff("mika", "临时编辑", validity_hours=hours)
    expiry = datetime.fromisoformat(account["expires_at"])
    created = datetime.fromisoformat(account["created_at"])
    assert expiry - created == timedelta(hours=hours)
    identity = account["employee_id"]
    assert store.authenticate_staff(identity, "203.0.113.10")
    with patch.object(news_login, "StaffStore", return_value=store):
        app = AppTest.from_string(
            "from app.ui.news_login import require_login\nimport streamlit as st\nrequire_login()\nst.success('已登录')"
        )
        app.session_state["news_employee_id"] = identity
        app.session_state["news_login_expires"] = 9999999999
        app.session_state["news_session_token"] = store.create_session(identity, "203.0.113.10", 600)
        app.run()
        assert app.success
        with store._connection() as db:
            db.execute("UPDATE staff SET expires_at=? WHERE employee_id=?", (
                (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(), identity,
            ))
        assert store.get_user(identity) is None
        with pytest.raises(LoginError, match="过期"):
            store.authenticate_staff(identity, "203.0.113.10")
        app.run()
        assert not app.exception
        assert not app.success
    assert store.login_records("mika")[0]["event"] == "工号已过期"


def test_named_permanent_code_is_exact_and_duplicate_never_overwrites(store):
    account = store.create_staff("mika", "固定工号", employee_id="7777777")
    assert account["employee_id"] == "MK-7777777"
    assert account["expires_at"] is None
    assert store.authenticate_staff("7777777", "203.0.113.10")["name"] == "固定工号"
    with pytest.raises(ValueError, match="已存在"):
        store.create_staff("mika", "不应覆盖", employee_id="MK-7777777", validity_hours=24)
    assert store.get_user("MK-7777777")["name"] == "固定工号"
    for invalid in ("1234567", "777777", "77777777"):
        with pytest.raises(ValueError):
            store.create_staff("mika", employee_id=invalid)
    with pytest.raises(ValueError):
        store.create_staff("mika", validity_hours=-1)


def test_expiry_migration_preserves_existing_accounts(tmp_path):
    database = tmp_path / "staff.sqlite3"
    with sqlite3.connect(database) as db:
        db.execute("CREATE TABLE staff(employee_id TEXT PRIMARY KEY,name TEXT,role TEXT,password_hash TEXT,active INTEGER,created_at TEXT)")
        db.execute("INSERT INTO staff VALUES('MK-7111111','已有员工','editor','',1,?)", (datetime.now(timezone.utc).isoformat(),))
    migrated = StaffStore(database)
    assert migrated.get_user("MK-7111111")["expires_at"] is None
    assert migrated.authenticate_staff("7111111", "203.0.113.10")
    assert StaffStore(database).get_user("MK-7111111")


def test_ip_ban_survives_restart_blocks_login_and_can_be_revoked(store):
    identity = store.create_staff("mika")["employee_id"]
    store.block_ip("mika", "203.0.113.10", "测试", current_ip="127.0.0.1")
    reloaded = StaffStore(store.database)
    assert reloaded.is_ip_blocked("203.0.113.10")
    with pytest.raises(LoginError, match="封禁"):
        reloaded.authenticate_staff(identity, "203.0.113.10")
    with pytest.raises(ValueError):
        reloaded.block_ip("mika", "127.0.0.1", current_ip="127.0.0.1")
    reloaded.unblock_ip("mika", "203.0.113.10")
    assert reloaded.authenticate_staff(identity, "203.0.113.10")


def test_password_free_login_gate_blocks_anonymous_and_revokes_deleted_session(store):
    identity = store.create_staff("mika")["employee_id"]
    with (
        patch.object(news_login, "StaffStore", return_value=store),
        patch.object(news_login, "client_ip", return_value="203.0.113.10"),
    ):
        source = "from app.ui.news_login import require_login\nimport streamlit as st\nrequire_login()\nst.success('进入制作')"
        app = AppTest.from_string(source).run()
        assert not app.exception
        assert not app.text_input
        assert not app.success
        with patch.object(news_login, "staff_code_input", return_value=identity[3:]):
            app.run()
        assert not app.exception
        assert app.success[0].value == "进入制作"
        store.delete_staff("mika", identity)
        app.run()
        assert not app.exception
        assert not app.success


def test_wrong_staff_code_returns_feedback_and_allows_retry_without_replaying_attempt(store):
    identity = store.create_staff("mika")["employee_id"]
    invalid = "7000000" if identity != "MK-7000000" else "7000001"
    with (patch.object(news_login, "StaffStore", return_value=store),
          patch.object(news_login, "client_ip", return_value="203.0.113.10")):
        source = "from app.ui.news_login import require_login\nimport streamlit as st\nrequire_login()\nst.success('进入制作')"
        with patch.object(news_login, "staff_code_input", side_effect=[invalid, None]) as control:
            app = AppTest.from_string(source).run()
        assert not app.exception
        assert not app.success
        feedback = control.call_args.kwargs["feedback"]
        assert "工号不存在" in feedback["error"]
        assert feedback["attempt"] == 1
        assert len(store.login_records("mika")) == 1
        with patch.object(news_login, "staff_code_input", return_value=identity[3:]):
            app.run()
        assert not app.exception
        assert app.success[0].value == "进入制作"
        assert "news_staff_login_feedback" not in app.session_state
        assert [row["event"] for row in store.login_records("mika")] == ["登录成功", "登录失败"]


def test_reopening_auth_store_does_not_repeat_schema_writes(store):
    with patch.object(StaffStore, "_initialize", side_effect=AssertionError("schema repeated")):
        reopened = StaffStore(store.database)
        assert reopened.get_user("mika")["role"] == "admin"


def test_database_busy_returns_retry_feedback_without_crashing_login(store):
    with (patch.object(news_login, "StaffStore", return_value=store),
          patch.object(news_login, "client_ip", return_value="203.0.113.10"),
          patch.object(store, "authenticate_staff", side_effect=sqlite3.OperationalError("database is locked")),
          patch.object(news_login, "staff_code_input", side_effect=["7000000", None]) as control):
        app = AppTest.from_string("from app.ui.news_login import require_login\nrequire_login()").run()
    assert not app.exception
    assert control.call_args.kwargs["feedback"]["error"] == "登录服务暂时忙，请稍后重试。"


def test_kick_invalidates_open_legacy_session(store):
    identity = store.create_staff("mika")["employee_id"]
    with patch.object(news_login, "StaffStore", return_value=store):
        app = AppTest.from_string(
            "from app.ui.news_login import require_login\nimport streamlit as st\nrequire_login()\nst.success('已登录')"
        )
        app.session_state["news_employee_id"] = identity
        app.session_state["news_login_expires"] = 9999999999
        app.session_state["news_session_token"] = store.create_session(identity, "203.0.113.10", 600)
        app.run()
        assert app.success
        store.staff_session_action("mika", identity, "kick")
        app.run()
        assert not app.exception and not app.success
        assert store.get_user(identity)


def test_banned_ip_loses_existing_session_and_staff_cannot_enter_admin(store):
    identity = store.create_staff("mika")["employee_id"]
    with (
        patch.object(news_login, "StaffStore", return_value=store),
        patch.object(news_login, "client_ip", return_value="203.0.113.10"),
    ):
        app = AppTest.from_string(
            "from app.ui.news_login import require_login\nimport streamlit as st\nrequire_login(admin=True)\nst.success('后台')"
        )
        app.session_state["news_employee_id"] = identity
        app.session_state["news_login_expires"] = 9999999999
        app.session_state["news_session_token"] = store.create_session(identity, "203.0.113.10", 600)
        app.run()
        assert not app.exception
        assert not app.success
        assert len(app.text_input) == 2
        store.block_ip("mika", "203.0.113.10")
        app.run()
        assert not app.exception
        assert "封禁" in app.error[0].value


def test_actual_home_page_is_branded_and_shows_only_staff_login(store):
    with patch.object(news_login, "StaffStore", return_value=store):
        app = AppTest.from_file(
            str(Path(__file__).parents[2] / "webui" / "Main.py"), default_timeout=30
        ).run()
        assert not app.exception
        assert any("泰国中文社" in item.value for item in app.markdown)
        assert not app.text_input
        assert not app.selectbox
        assert not any("生成" in button.label for button in app.button)


def test_promoted_thai_staff_admin_keeps_existing_code_login_and_session(tmp_path, monkeypatch):
    from app.services.news_auth import LoginError, StaffStore
    monkeypatch.setenv('KPOS_WORKSPACE', 'th')
    store = StaffStore(tmp_path/'thai.sqlite3')
    store.configure_admin('mika', 'admin-test-password')
    identity = store.create_staff('mika', 'publisher', employee_id='6612345')['employee_id']
    token = store.create_session(identity, '127.0.0.1', 600)
    with store._connection() as db:
        db.execute("UPDATE staff SET role='admin' WHERE employee_id=?", (identity,))
    assert store.authenticate_staff(identity, '127.0.0.1')['role'] == 'admin'
    assert store.resume_session(token)['role'] == 'admin'
    assert isinstance(store.list_staff(identity), list)
    with pytest.raises(LoginError):
        store.authenticate_staff('mika', '127.0.0.1')
    assert store.authenticate_admin('mika', 'admin-test-password', '127.0.0.1')['role'] == 'admin'
    with store._connection() as db:
        db.execute("UPDATE staff SET role='editor' WHERE employee_id=?", (identity,))
    assert store.authenticate_staff(identity, '127.0.0.1')['role'] == 'editor'
    assert store.resume_session(token)['role'] == 'editor'
    with pytest.raises(PermissionError):
        store.list_staff(identity)


@pytest.mark.parametrize('workspace,password_hash,active', [('th', 'password-required', 1), ('th', '', 0), ('vn', '', 1), ('my', '', 1)])
def test_pin_admin_exception_keeps_password_active_and_workspace_boundaries(tmp_path, monkeypatch, workspace, password_hash, active):
    from app.services.news_auth import LoginError, StaffStore
    monkeypatch.setenv('KPOS_WORKSPACE', workspace)
    store = StaffStore(tmp_path/'staff.sqlite3')
    store.configure_admin('mika', 'admin-test-password')
    identity = store.create_staff('mika', 'publisher')['employee_id']
    with store._connection() as db:
        db.execute("UPDATE staff SET role='admin',password_hash=?,active=? WHERE employee_id=?", (password_hash,active,identity))
    with pytest.raises(LoginError):
        store.authenticate_staff(identity, '127.0.0.1')
