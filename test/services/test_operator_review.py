from datetime import datetime, timedelta
from itertools import count

import pytest

from app.services import operator_review as svc
from app.services.operator_review import OperatorError

NOW = datetime(2026, 11, 27, 12, 0)


class FakePublisher:
    def __init__(self):
        self.submitted, self.canceled = [], []

    def submit(self, work, platform, caption, schedule_at):
        self.submitted.append((work["id"], platform, schedule_at))

    def cancel(self, work, publish):
        self.canceled.append(publish["id"])


@pytest.fixture
def operator():
    return {"id": "u-op", "roles": ["operator"]}


@pytest.fixture
def editor():
    return {"id": "u-ed", "roles": ["editor"]}


@pytest.fixture
def publisher():
    return FakePublisher()


@pytest.fixture
def new_id():
    ids = count(1)
    return lambda: f"p{next(ids)}"


def make_work(**over):
    work = {"id": "w1", "type": "flash", "seconds": 48, "status": svc.PENDING, "uploader_id": "u-ed", "publishes": []}
    work.update(over)
    return work


def code(excinfo):
    return excinfo.value.code


# ---------- 权限 ----------

def test_editor_cannot_do_any_operator_action(editor, publisher, new_id):
    work = make_work()
    calls = [
        lambda: svc.visible_works(editor, [work]),
        lambda: svc.approve(editor, work, [True] * 5),
        lambda: svc.reject(editor, work, [0], ""),
        lambda: svc.publish(editor, make_work(status=svc.APPROVED), ["facebook"], "", None, now=NOW, publisher=publisher, new_id=new_id),
        lambda: svc.mark_manual_done(editor, work, "p1", "https://a.b", now=NOW),
    ]
    for call in calls:
        with pytest.raises(OperatorError) as e:
            call()
        assert code(e) == "forbidden"
    assert publisher.submitted == []


def test_operator_sees_all_works(operator):
    works = [make_work(id="a"), make_work(id="b", uploader_id="someone-else")]
    assert [w["id"] for w in svc.visible_works(operator, works)] == ["a", "b"]


# ---------- 审核 ----------

def test_approve_needs_every_check(operator):
    with pytest.raises(OperatorError) as e:
        svc.approve(operator, make_work(), [True, True, True, True, False])
    assert code(e) == "checksIncomplete"
    with pytest.raises(OperatorError) as e:
        svc.approve(operator, make_work(), [True] * 4)  # 条数不对
    assert code(e) == "checksIncomplete"


@pytest.mark.parametrize("work_type,n", [("flash", 5), ("explain", 6), ("deep", 8)])
def test_approve_ok(operator, work_type, n):
    work = svc.approve(operator, make_work(type=work_type), [True] * n)
    assert work["status"] == svc.APPROVED and work["reviewed_by"] == "u-op"


def test_only_pending_can_be_reviewed(operator):
    for status in (svc.APPROVED, svc.PUBLISHED, svc.REJECTED):
        with pytest.raises(OperatorError) as e:
            svc.approve(operator, make_work(status=status), [True] * 5)
        assert code(e) == "onlyPendingApprove"
        with pytest.raises(OperatorError) as e:
            svc.reject(operator, make_work(status=status), [0], "")
        assert code(e) == "onlyPendingReject"


def test_cannot_review_own_upload():
    both = {"id": "u-ed", "roles": ["editor", "operator"]}
    with pytest.raises(OperatorError) as e:
        svc.approve(both, make_work(), [True] * 5)
    assert code(e) == "selfReview"


def test_reject_needs_reason_or_note(operator):
    with pytest.raises(OperatorError) as e:
        svc.reject(operator, make_work(), [], "   ")
    assert code(e) == "needReason"
    assert svc.reject(operator, make_work(), [], "第 12 秒字幕错了")["status"] == svc.REJECTED
    work = svc.reject(operator, make_work(), [2, 0, 2], "")
    assert work["reject_reasons"] == [0, 2]


def test_reject_reason_out_of_range(operator):
    with pytest.raises(OperatorError):
        svc.reject(operator, make_work(), [svc.REJECT_REASON_COUNT], "")


# ---------- 发布 ----------

def test_cannot_publish_before_approval(operator, publisher, new_id):
    for status in (svc.PENDING, svc.REJECTED):
        with pytest.raises(OperatorError) as e:
            svc.publish(operator, make_work(status=status), ["facebook"], "", None, now=NOW, publisher=publisher, new_id=new_id)
        assert code(e) == "notApproved"
    assert publisher.submitted == []


def test_publish_auto_and_manual(operator, publisher, new_id):
    work = svc.publish(operator, make_work(status=svc.APPROVED), ["facebook", "xhs"], "文案", None, now=NOW, publisher=publisher, new_id=new_id)
    states = {r["platform"]: r["state"] for r in work["publishes"]}
    assert states == {"facebook": "queued", "xhs": "manual"}
    assert work["status"] == svc.PUBLISHED and work["caption"] == "文案"
    assert publisher.submitted == [("w1", "facebook", None)]  # 人工通道不调发布层


def test_publish_needs_platform(operator, publisher, new_id):
    with pytest.raises(OperatorError) as e:
        svc.publish(operator, make_work(status=svc.APPROVED), [], "", None, now=NOW, publisher=publisher, new_id=new_id)
    assert code(e) == "needPlatform"


def test_too_long_for_platform_changes_nothing(operator, publisher, new_id):
    work = make_work(type="deep", seconds=156, status=svc.APPROVED)
    with pytest.raises(OperatorError) as e:
        svc.publish(operator, work, ["facebook", "x"], "文案", None, now=NOW, publisher=publisher, new_id=new_id)
    assert code(e) == "platTooLong" and e.value.params == {"p": "x", "n": "140"}
    assert work["publishes"] == [] and work["status"] == svc.APPROVED and publisher.submitted == []


def test_unknown_platform(operator, publisher, new_id):
    with pytest.raises(OperatorError):
        svc.publish(operator, make_work(status=svc.APPROVED), ["myspace"], "", None, now=NOW, publisher=publisher, new_id=new_id)


def test_schedule_must_be_future(operator, publisher, new_id):
    with pytest.raises(OperatorError) as e:
        svc.publish(operator, make_work(status=svc.APPROVED), ["facebook"], "", NOW, now=NOW, publisher=publisher, new_id=new_id)
    assert code(e) == "scheduleInPast"
    later = NOW + timedelta(hours=2)
    work = svc.publish(operator, make_work(status=svc.APPROVED), ["facebook"], "", later, now=NOW, publisher=publisher, new_id=new_id)
    assert work["publishes"][0]["state"] == "scheduled" and work["publishes"][0]["at"] == later


def test_republish_replaces_same_platform(operator, publisher, new_id):
    work = make_work(status=svc.APPROVED)
    svc.publish(operator, work, ["facebook", "xhs"], "a", None, now=NOW, publisher=publisher, new_id=new_id)
    svc.publish(operator, work, ["facebook", "facebook"], "b", None, now=NOW, publisher=publisher, new_id=new_id)
    assert sorted(r["platform"] for r in work["publishes"]) == ["facebook", "xhs"]


def test_cancel_only_scheduled(operator, publisher, new_id):
    work = make_work(status=svc.APPROVED)
    svc.publish(operator, work, ["facebook"], "", NOW + timedelta(hours=1), now=NOW, publisher=publisher, new_id=new_id)
    svc.cancel_publish(operator, work, "p1", publisher=publisher)
    assert work["publishes"] == [] and work["status"] == svc.APPROVED and publisher.canceled == ["p1"]

    svc.publish(operator, work, ["facebook"], "", None, now=NOW, publisher=publisher, new_id=new_id)
    with pytest.raises(OperatorError):
        svc.cancel_publish(operator, work, "p2", publisher=publisher)  # 已经在发了，不能取消


def test_result_then_retry(operator, publisher, new_id):
    work = make_work(status=svc.APPROVED)
    svc.publish(operator, work, ["facebook"], "文案", None, now=NOW, publisher=publisher, new_id=new_id)
    with pytest.raises(OperatorError):
        svc.retry_publish(operator, work, "p1", publisher=publisher)  # 没失败不能重发
    svc.record_result(work, "p1", ok=False, now=NOW)
    assert work["publishes"][0]["state"] == "failed"
    svc.retry_publish(operator, work, "p1", publisher=publisher)
    assert work["publishes"][0]["state"] == "queued" and len(publisher.submitted) == 2
    svc.record_result(work, "p1", ok=True, now=NOW, link="https://fb.example/1")
    assert work["publishes"][0]["state"] == "done" and work["publishes"][0]["link"] == "https://fb.example/1"


def test_manual_done_needs_real_link(operator, publisher, new_id):
    work = make_work(status=svc.APPROVED)
    svc.publish(operator, work, ["douyin", "facebook"], "", None, now=NOW, publisher=publisher, new_id=new_id)
    manual = next(r for r in work["publishes"] if r["platform"] == "douyin")
    auto = next(r for r in work["publishes"] if r["platform"] == "facebook")
    for bad in ("", "  ", "已发", "douyin.com/video/1"):
        with pytest.raises(OperatorError) as e:
            svc.mark_manual_done(operator, work, manual["id"], bad, now=NOW)
        assert code(e) == "badLink"
    with pytest.raises(OperatorError):
        svc.mark_manual_done(operator, work, auto["id"], "https://a.b", now=NOW)  # 自动通道不能人工登记
    svc.mark_manual_done(operator, work, manual["id"], " https://www.douyin.com/video/1 ", now=NOW)
    assert manual["state"] == "done" and manual["link"] == "https://www.douyin.com/video/1" and manual["at"] == NOW


# ---------- 语言 ----------

def test_set_language(editor):
    for lang in ("zh", "th", "my"):
        assert svc.set_language(editor, lang)["language"] == lang  # 所有角色都能设
    with pytest.raises(OperatorError):
        svc.set_language(editor, "fr")


# ---------- 和 App 的配置保持一致 ----------

def test_config_matches_app_text_table():
    import json
    import pathlib

    path = pathlib.Path(__file__).resolve().parents[2] / (
        "deployment/news-brain-20261111/ios/ThaisNews/Operator/operator_i18n.json"
    )
    table = json.loads(path.read_text(encoding="utf-8"))
    assert set(table) == set(svc.LANGUAGES)
    for lang in svc.LANGUAGES:
        t = table[lang]
        assert set(t["platforms"]) == set(svc.PLATFORMS)
        assert len(t["rejectReasons"]) == svc.REJECT_REASON_COUNT
        for work_type, (_, _, n) in svc.WORK_TYPES.items():
            assert len(t["types"][work_type]["checks"]) == n
        for err in ("forbidden", "onlyPendingApprove", "onlyPendingReject", "selfReview", "checksIncomplete", "needReason",
                    "notApproved", "needPlatform", "platTooLong", "scheduleInPast", "badLink", "generic"):
            assert err in t["err"], (lang, err)
