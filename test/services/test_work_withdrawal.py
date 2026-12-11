from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
import json
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.services import mobile_work_drafts as drafts, mobile_works as works, mobile_works_pay as pay
from app.services import mobile_postiz as postiz, mobile_facebook as facebook, mobile_api as api

ZONE = ZoneInfo("Asia/Bangkok")
NOW = datetime(2026, 11, 19, 10, 30, tzinfo=ZONE).timestamp()
OWNER = {"employee_id": "MK-6612333", "role": "editor", "workspace": "th"}


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.delenv("KPOS_POINTS_START_AT", raising=False)
    monkeypatch.setenv("KPOS_META_DB", str(tmp_path / "facebook.sqlite"))
    monkeypatch.setattr(postiz.utils, "root_dir", lambda: str(tmp_path))
    root = tmp_path / "tasks"; root.mkdir()
    monkeypatch.setattr(api, "_tasks_root", lambda: root)
    folder = root / str(uuid4()); folder.mkdir()
    (folder / "news-owner").write_text(OWNER["employee_id"])
    (folder / "news-job-request.json").write_text(json.dumps({"news_finished_work": True, "video_subject": "作者原稿"}))
    (folder / "final-1.mp4").write_bytes(b"testvideo")
    works.register(folder, now=NOW - 60)
    works._update(folder, lambda row: row.update(grade={"score": 85, "level": "优"}, review={"state": "pass"}, seconds=42))
    pay.record(folder, now=NOW, zone=ZONE)
    return root, folder


def withdraw(folder, **kwargs):
    return drafts.withdraw(folder, OWNER, local_saved=True, video_bytes=9, now=NOW, **kwargs)


def seed_postiz(folder, state):
    stamp = postiz._now().isoformat()
    with closing(postiz._db()) as db, db:
        db.execute("INSERT INTO publications(id,content_id,channel,state,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                   (uuid4().hex, "work:" + folder.name, "youtube-1", state, stamp, stamp))


def test_withdraw_hides_work_reverses_points_once_and_preserves_media_and_audit(fixture):
    root, folder = fixture
    result = withdraw(folder)
    assert result["points_delta"] == -15 and result["previously_published"] is False
    assert works.listing(root, OWNER, days=7, now=NOW, zone=ZONE)["works"] == []
    assert (folder / "final-1.mp4").read_bytes() == b"testvideo"
    assert pay.record(folder, now=NOW, zone=ZONE) is None
    assert withdraw(folder)["points_delta"] == 0
    summary = pay.summary(root, OWNER["employee_id"], now=NOW, zone=ZONE, sync=False)
    assert summary["balance"] == 0 and summary["stats"]["submitted"] == 0
    assert summary["stats"]["rejected"] == 0
    [entry] = summary["works"]
    assert entry["tier_label"] == "作者撤回" and entry["events"][-1]["delta"] == -15
    assert len(entry["events"]) == 2
    assert summary["today"]["count"] == 1


@pytest.mark.parametrize("actor", [{"employee_id": "MK-6612347", "role": "editor"},
                                   {"employee_id": "MK-6600001", "role": "admin"}])
def test_only_original_owner_even_when_admin(fixture, actor):
    _, folder = fixture
    with pytest.raises(works.WorkError) as exc:
        drafts.withdraw(folder, actor, local_saved=True, video_bytes=9, now=NOW)
    assert exc.value.status == 403 and works.is_work(folder)


@pytest.mark.parametrize("saved,bytes", [(False, 9), ("true", 9), (True, 8), (True, None), (True, True)])
def test_missing_local_save_or_mismatched_media_does_not_withdraw(fixture, saved, bytes):
    _, folder = fixture
    with pytest.raises(works.WorkError):
        drafts.withdraw(folder, OWNER, local_saved=saved, video_bytes=bytes, now=NOW)
    assert works.is_work(folder)


@pytest.mark.parametrize("state", ["sending", "submitted", "draft", "unconfirmed"])
def test_platform_inflight_blocks_withdrawal(fixture, state):
    _, folder = fixture; seed_postiz(folder, state)
    with pytest.raises(works.WorkError, match="核对发布结果"):
        withdraw(folder)
    assert works.is_work(folder)


def test_published_receipts_and_manual_records_block_withdrawal(fixture):
    _, folder = fixture; seed_postiz(folder, "published")
    works._update(folder, lambda row: row.update(shares=[{"by": OWNER["employee_id"], "platform": "抖音", "at": "2026-11-19T10:00:00+07:00"}]))
    with pytest.raises(works.WorkError, match="已发布，无法撤回"):
        withdraw(folder)
    assert works.is_work(folder)
    assert works._read(folder / works.WORK)["shares"][0]["platform"] == "抖音"
    with closing(postiz._db()) as db:
        assert db.execute("SELECT state FROM publications").fetchone()[0] == "published"


def test_simultaneous_withdrawals_reverse_once(fixture):
    _, folder = fixture
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: withdraw(folder), range(2)))
    assert sorted(row["points_delta"] for row in results) == [-15, 0]


def test_late_review_cannot_restore_withdrawn_work_or_rewards(fixture):
    _, folder = fixture; withdraw(folder)
    with pytest.raises(works.WorkError, match="撤回"):
        works._update(folder, lambda row: row.update(grade={"score": 99, "level": "优"}))
    assert pay.record(folder, now=NOW) is None
    assert works.process(folder, probe=lambda _: pytest.fail("withdrawn work must not be processed")) is None
    with pytest.raises(api.ApiError):
        postiz._work(folder.name, review_confirmed=True)


def test_reconciliation_recovers_interrupted_points_reversal(fixture):
    root, folder = fixture
    works._update(folder, lambda row: row.update(withdrawn={"by": OWNER["employee_id"], "at": NOW}))
    summary = pay.summary(root, OWNER["employee_id"], now=NOW, zone=ZONE, sync=False)
    assert summary["balance"] == 0 and summary["works"][0]["events"][-1]["reason"] == "作者撤回作品"


def test_lost_response_can_be_confirmed_after_server_retention(fixture, monkeypatch):
    import shutil
    _, folder = fixture; withdraw(folder); identity = folder.name; shutil.rmtree(folder)
    async def user(_): return OWNER
    monkeypatch.setattr(api, "_user", user)
    with TestClient(Starlette(routes=works.routes(api))) as client:
        response = client.post(api.PREFIX + "/works/" + identity + "/withdraw", json={"local_saved": True, "video_bytes": 9})
        assert response.status_code == 200 and response.json()["points_delta"] == 0


def test_withdrawn_upload_is_not_a_duplicate_of_new_corrected_submission(fixture):
    from app.services.mobile_finished_works import has_duplicate_upload, upload_digest
    root, folder = fixture
    digest = upload_digest(folder / "final-1.mp4")
    assert has_duplicate_upload(root, root, 9, digest, NOW)
    withdraw(folder)
    assert not has_duplicate_upload(root, root, 9, digest, NOW)
    assert pay.today_count(root, OWNER["employee_id"], now=NOW, zone=ZONE) == 1


def test_owner_can_save_draft_without_changing_regular_export_rights(fixture, monkeypatch):
    root, folder = fixture
    async def user(_): return OWNER
    monkeypatch.setattr(api, "_user", user)
    monkeypatch.setattr(works, "can_share", lambda *_: False)
    monkeypatch.setattr(works.time, "time", lambda: NOW)
    with TestClient(Starlette(routes=works.routes(api))) as client:
        assert client.get(api.PREFIX + "/works/" + folder.name + "/video").status_code == 403
        response = client.get(api.PREFIX + "/works/" + folder.name + "/draft-video")
        assert response.status_code == 200 and response.content == b"testvideo"
        reply = client.post(api.PREFIX + "/works/" + folder.name + "/withdraw", json={"local_saved": True, "video_bytes": 9})
        assert reply.status_code == 200 and reply.json()["withdrawn"]
        assert client.get(api.PREFIX + "/works/" + folder.name).status_code == 404


def test_publish_reservation_and_withdrawal_share_lifecycle_lock(fixture):
    import threading
    _, folder = fixture
    held = threading.Event(); proceed = threading.Event()
    def reserve():
        with drafts.lifecycle(folder):
            held.set(); assert proceed.wait(3); seed_postiz(folder, "sending")
    with ThreadPoolExecutor(max_workers=2) as pool:
        reservation = pool.submit(reserve); assert held.wait(2)
        action = pool.submit(withdraw, folder)
        proceed.set(); reservation.result()
        with pytest.raises(works.WorkError, match="核对发布结果"): action.result()
    assert works.is_work(folder)


def test_published_work_explains_why_withdrawal_is_disabled(fixture):
    _, folder = fixture
    seed_postiz(folder, "published")
    row = works.item(folder, OWNER, now=NOW, zone=ZONE)
    assert row["can_withdraw"] is False
    assert row["withdrawal_blocked_reason"] == "该作品已发布，无法撤回。"


@pytest.mark.parametrize("state", ["sending", "submitted", "draft", "unconfirmed"])
def test_pending_publication_disables_withdrawal_with_explicit_reason(fixture, state):
    _, folder = fixture
    seed_postiz(folder, state)
    row = works.item(folder, OWNER, now=NOW, zone=ZONE)
    assert row["can_withdraw"] is False
    assert "正在发布" in row["withdrawal_blocked_reason"]


def test_unpublished_work_is_still_withdrawable(fixture):
    _, folder = fixture
    row = works.item(folder, OWNER, now=NOW, zone=ZONE)
    assert row["can_withdraw"] is True and row["withdrawal_blocked_reason"] is None


def test_withdrawn_generated_work_can_be_repushed_once_with_original_audit_and_points(fixture):
    root, folder = fixture
    works._update(folder, lambda row: row.update(pushed=True))
    original_at = works._read(folder / works.WORK)["uploaded_at"]
    withdraw(folder)
    assert not works.pushed(folder)
    assert works.push(folder, OWNER, "修改后的标题", now=NOW + 60)
    assert works.pushed(folder) and works.is_work(folder)
    restored = works._read(folder / works.WORK)
    assert restored["uploaded_at"] == original_at
    assert len(restored["withdrawal_history"]) == 1 and not restored.get("withdrawn")
    pay.record(folder, now=NOW + 60, zone=ZONE)
    pay.record(folder, now=NOW + 61, zone=ZONE)
    assert not works.push(folder, OWNER, "修改后的标题", now=NOW + 61)
    summary = pay.summary(root, OWNER["employee_id"], now=NOW + 61, zone=ZONE, sync=False)
    assert summary["balance"] == 15 and summary["stats"]["submitted"] == 1
    assert summary["today"]["count"] == 1
    assert [event["delta"] for event in summary["works"][0]["events"]] == [15, -15, 15]


def test_withdrawn_private_draft_cannot_be_repushed_by_another_employee(fixture):
    _, folder = fixture
    withdraw(folder)
    with pytest.raises(works.WorkError, match="自己"):
        works.push(folder, {"employee_id": "MK-6612347", "role": "admin"}, "标题", now=NOW + 60)
    assert not works.is_work(folder)


def test_late_publication_receipt_blocks_draft_repush(fixture):
    _, folder = fixture
    withdraw(folder)
    seed_postiz(folder, "published")
    with pytest.raises(works.WorkError, match="已发布"):
        works.push(folder, OWNER, "标题", now=NOW + 60)
    assert not works.is_work(folder)


def test_withdrawn_uploaded_work_can_return_without_changing_its_origin(fixture):
    _, folder = fixture
    withdraw(folder)
    assert works.push(folder, OWNER, "修改后上传的成品", now=NOW + 60)
    assert works.is_work(folder) and not works.pushed(folder)
    assert works._read(folder / works.WORK)["title"] == "修改后上传的成品"


def test_generated_job_withdraw_edit_cover_repush_route_roundtrip(fixture, monkeypatch):
    import base64
    from io import BytesIO
    from PIL import Image
    from app.services import mobile_cover_selection as covers

    root, folder = fixture
    (folder / "news-job-request.json").write_text(json.dumps({
        "news_subtitle_only": True, "video_subject": "原成片"}))
    works._update(folder, lambda row: row.update(pushed=True))
    choices = []
    for color in ("red", "green", "blue"):
        out = BytesIO(); Image.new("RGB", (108, 192), color).save(out, "JPEG")
        raw = out.getvalue()
        choices.append({"id": __import__("hashlib").sha256(raw).hexdigest(), "image": base64.b64encode(raw).decode()})
    (folder / "cover.jpg").write_bytes(base64.b64decode(choices[0]["image"]))
    monkeypatch.setattr(covers, "styled_choices", lambda *_: choices)
    def render(folder, data, identity, **kwargs):
        path = folder / ".test-render.mp4"; path.write_bytes(b"new movie with selected cover"); return path
    monkeypatch.setattr(covers.video, "prepare", render)
    monkeypatch.setattr(api.news_jobs, "get_status", lambda _: None)
    monkeypatch.setattr(api, "_owned_folder", lambda *_: folder)
    monkeypatch.setattr(works, "enqueue", lambda *_: None)
    monkeypatch.setattr(works.time, "time", lambda: NOW)
    async def user(_): return OWNER
    monkeypatch.setattr(api, "_user", user)
    with TestClient(Starlette(routes=[*api.routes, *works.routes(api), *covers.routes(api)])) as client:
        prefix = api.PREFIX + "/jobs/" + folder.name
        assert client.get(prefix).json()["in_works"] is True
        withdraw(folder)
        job = client.get(prefix).json()
        assert job["in_works"] is False and job["withdrawn_from_works"] is True
        assert client.get(prefix + "/cover-choices").json()["can_select"] is True
        covers.select(folder, choices[1]["id"], OWNER)
        assert not works.is_work(folder)  # Editing alone does not make it public again.
        reply = client.post(prefix + "/push", json={})
        assert reply.status_code == 201, reply.text
        assert reply.json()["in_works"] is True
        job = client.get(prefix).json()
        assert job["in_works"] is True and job["withdrawn_from_works"] is False
        assert client.post(prefix + "/push", json={}).status_code == 201
    assert works.listing(root, OWNER, now=NOW, zone=ZONE)["works"][0]["id"] == folder.name
    assert pay.summary(root, OWNER["employee_id"], now=NOW, zone=ZONE, sync=False)["balance"] == 15
