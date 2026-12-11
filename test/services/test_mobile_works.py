"""作品（员工上传的成片）：列表、权限、检查结果、封面横竖、分享记录。"""
import json
import time
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from app.services import mobile_works as works

ZONE = ZoneInfo("Asia/Bangkok")
NOW = datetime(2026, 11, 15, 17, 0, tzinfo=ZONE).timestamp()
ME = {"employee_id": "MK-6612333", "role": "editor"}
OTHER = {"employee_id": "MK-6612347", "role": "editor"}
ADMIN = {"employee_id": "MK-6600001", "role": "admin"}


def make(root, owner=ME, *, title="文件名", minutes_ago=8, finished=True, movie=True, now=NOW):
    folder = root / str(uuid4())
    folder.mkdir()
    (folder / "news-owner").write_text(owner["employee_id"])
    (folder / "news-job-request.json").write_text(json.dumps({"video_subject": title, "news_finished_work": finished}))
    if movie:
        (folder / "final-1.mp4").write_bytes(b"0" * 10)
    works.register(folder, now=now - minutes_ago * 60)
    return folder


GOOD = {"title": "曼谷素坤逸路车祸两人受伤", "type": "breaking", "grade": "优", "grade_reason": "开头有现场画面",
        "checks": {key: {"state": "pass", "note": ""} for key, _ in works.RULES}}


def run(folder, answer=GOOD, *, size=(1080, 1920), covers=None, fail=False):
    def judge(*_):
        if fail:
            raise RuntimeError("down")
        return answer
    return works.process(folder, probe=lambda _: {"width": size[0], "height": size[1], "duration": 42.0},
                         frames=lambda *_: (["x"], [1.0]), speech=lambda *_: "口播", judge=judge,
                         cover=lambda f, r: (covers if covers is not None else []).append(dict(r)), settings={})


def test_mask_keeps_two_digits_each_side():
    assert works.mask("MK-6612333") == "MK-66***33"
    assert works.mask("mk-6612333") == "MK-66***33"
    assert "6612333" not in works.mask("MK-6612333")
    assert works.mask("") == ""


def test_list_shows_everyone_with_masked_uploader_and_minutes(tmp_path):
    make(tmp_path, ME, minutes_ago=8)
    make(tmp_path, OTHER, minutes_ago=25)
    out = works.listing(tmp_path, ME, now=NOW, zone=ZONE)
    assert [w["minutes_ago"] for w in out["works"]] == [8, 25]          # 新的在前
    assert [w["uploader"] for w in out["works"]] == ["MK-66***33", "MK-66***47"]
    assert [w["mine"] for w in out["works"]] == [True, False]
    assert out["works"][0]["days_left"] == 3
    assert "MK-6612347" not in json.dumps(out)                          # 完整工号不出现在别人的列表里


def test_only_finished_works_with_a_movie_are_listed(tmp_path):
    make(tmp_path, finished=False)          # 普通生成任务
    make(tmp_path, movie=False)             # 成片已清
    assert works.listing(tmp_path, ME, now=NOW, zone=ZONE)["works"] == []


def test_date_ranges_today_three_days_seven_days(tmp_path):
    make(tmp_path, minutes_ago=60)                    # 今天
    make(tmp_path, minutes_ago=60 * 30)               # 昨天
    make(tmp_path, minutes_ago=60 * 24 * 5)           # 5 天前，上传作品已过期
    make(tmp_path, minutes_ago=60 * 24 * 8)           # 过了 7 天
    count = lambda days: len(works.listing(tmp_path, ME, days=days, now=NOW, zone=ZONE)["works"])
    assert (count(1), count(3), count(7)) == (1, 2, 2)
    assert count(99) == 1                             # 不认识的范围按「今天」


def test_my_counts_for_today_and_week(tmp_path):
    a = make(tmp_path, ME, minutes_ago=5)
    make(tmp_path, ME, minutes_ago=90)
    make(tmp_path, ME, minutes_ago=60 * 24 * 2)
    make(tmp_path, OTHER, minutes_ago=5)
    works.set_sharers(tmp_path, [ME["employee_id"]])
    run(a)
    works.record_share(a, ME, tmp_path, "抖音", now=NOW)
    mine = works.listing(tmp_path, ME, now=NOW, zone=ZONE)["mine"]
    assert mine == {"today": 2, "today_published": 1, "today_flagged": 0, "week": 3}


def test_filters_mine_pending_published(tmp_path):
    a = make(tmp_path, ME)
    make(tmp_path, OTHER)
    run(a)
    works.record_share(a, ADMIN, tmp_path, "抖音", now=NOW)
    size = lambda show: len(works.listing(tmp_path, ME, show=show, now=NOW, zone=ZONE)["works"])
    assert (size("all"), size("mine"), size("pending"), size("published")) == (2, 1, 1, 1)


def test_platform_receipts_are_visible_without_publishing_ordinary_works_in_the_list(tmp_path, monkeypatch):
    from app.services import mobile_postiz

    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setattr(works.time, "time", lambda: NOW)
    ordinary = make(tmp_path)
    automatic = make(tmp_path, {"employee_id": works.TIKTOK_AUTO_OWNER})
    manual = make(tmp_path)
    postiz_share = {"by": "系统", "platform": "Facebook", "at": "", "method": "postiz"}
    monkeypatch.setattr(mobile_postiz, "confirmed_shares", lambda folder: [postiz_share] if folder == ordinary else [])
    for folder in (ordinary, automatic, manual):
        run(folder)
    works.record_share(manual, ADMIN, tmp_path, "小红书", now=NOW)
    for folder in (ordinary, automatic, manual):
        works.record_share(folder, ADMIN, tmp_path, "小红书", confirmed=True, now=NOW, weixiang=True)

    detail = works.item(ordinary, ME, now=NOW, zone=ZONE)
    assert [(entry["platform"], entry["method"]) for entry in detail["shares"]] == [
        ("小红书", "weixiang"), ("Facebook", "postiz")]
    assert detail["publication_registered"] is False
    assert not detail["can_withdraw"]

    def listed(show):
        return {row["id"]: row for row in works.listing(tmp_path, ME, show=show, now=NOW, zone=ZONE)["works"]}

    assert listed("unpublished")[ordinary.name]["shares"] == []
    assert set(listed("published")) == {automatic.name, manual.name}
    works.set_not_adopted(ordinary, ADMIN, tmp_path, True, reason="duplicate_content")
    assert ordinary.name in listed("not_adopted")
    assert ordinary.name not in listed("unpublished")
    works.record_share(ordinary, ADMIN, tmp_path, "小红书", confirmed=True, now=NOW, weixiang=True)
    assert len(works.item(ordinary, ME, now=NOW, zone=ZONE)["shares"]) == 2
    with pytest.raises(works.WorkError, match="先恢复"):
        works.record_share(ordinary, ADMIN, tmp_path, "全部", confirmed=True, now=NOW)
    works.set_not_adopted(ordinary, ADMIN, tmp_path, False)
    works.record_share(ordinary, ADMIN, tmp_path, "全部", confirmed=True, now=NOW)
    assert set(listed("published")) == {ordinary.name, automatic.name, manual.name}
    for folder in (ordinary, automatic, manual):
        with pytest.raises(works.WorkError, match="已发布"):
            works.set_not_adopted(folder, ADMIN, tmp_path, True)


def test_manual_registration_works_when_all_platforms_already_reported(tmp_path, monkeypatch):
    from app.services import mobile_postiz

    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    folder = make(tmp_path)
    run(folder)
    receipts = [{"by": "系统", "platform": platform, "at": "", "method": "postiz"}
                for platform in works.PUBLISH_PLATFORMS]
    monkeypatch.setattr(mobile_postiz, "confirmed_shares", lambda _: receipts)
    assert works.listing(tmp_path, ME, show="published", now=NOW, zone=ZONE)["works"] == []
    works.record_share(folder, ADMIN, tmp_path, "全部", confirmed=True, now=NOW)
    [listed] = works.listing(tmp_path, ME, show="published", now=NOW, zone=ZONE)["works"]
    assert [entry["platform"] for entry in listed["shares"]] == ["全部"]
    assert works.item(folder, ME, now=NOW, zone=ZONE)["shares"] == receipts
    with pytest.raises(works.WorkError, match="已发布"):
        works.set_not_adopted(folder, ADMIN, tmp_path, True)


def test_thai_military_push_defaults_to_published_and_can_still_go_to_weixiang(tmp_path, monkeypatch):
    from app.services import mobile_weixiang, news_military

    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setattr(mobile_weixiang.time, "time", lambda: NOW)
    channel = {"employee_id": news_military.OWNER, "role": "editor"}
    military = make(tmp_path, channel, finished=False)
    ordinary = make(tmp_path, ME, finished=False)
    blocked = make(tmp_path, channel, title="中国空军", finished=False)
    old = make(tmp_path, channel, finished=False)
    works._update(old, lambda record: record.update(pushed=True, tag="军事"))

    assert works.push(military, channel, "军事频道试片", tag="军事", now=NOW)
    assert not works.push(military, channel, "军事频道试片", tag="军事", now=NOW + 5)
    assert works.push(ordinary, ME, "其他新闻", tag="军事", now=NOW)
    assert works.push(blocked, channel, "训练画面", tag="军事", now=NOW)

    published, = works.listing(tmp_path, ADMIN, show="published", now=NOW, zone=ZONE)["works"]
    assert published["id"] == military.name
    assert [entry["method"] for entry in published["shares"]] == ["military_default"]
    record = works._read(military / works.WORK)
    assert mobile_weixiang._eligible(military, record, works)
    unpublished = works.listing(tmp_path, ADMIN, show="unpublished", now=NOW, zone=ZONE)["works"]
    assert {row["id"] for row in unpublished} == {ordinary.name, blocked.name, old.name}
    assert all(not works._read(folder / works.WORK).get("shares") for folder in (ordinary, blocked, old))


def test_not_adopted_is_reversible_and_excluded_from_unpublished(tmp_path, monkeypatch):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    from app.services.mobile_works_profile import profile

    folder = make(tmp_path, ME)
    kept = make(tmp_path, ME)
    run(folder)
    with pytest.raises(works.WorkError) as denied:
        works.set_not_adopted(folder, ME, tmp_path, True)
    assert denied.value.status == 403

    with pytest.raises(works.WorkError):
        works.set_not_adopted(folder, ADMIN, tmp_path, True, reason="invalid")
    works.set_not_adopted(folder, ADMIN, tmp_path, True, reason="old_news")
    works.set_not_adopted(folder, ADMIN, tmp_path, True)
    listing = works.listing(tmp_path, ME, now=NOW, zone=ZONE)
    assert listing["mine"]["today"] == listing["mine"]["week"] == 1
    assert {row["id"]: row["not_adopted"] for row in listing["works"]} == {
        folder.name: True, kept.name: False,
    }
    pending = works.listing(tmp_path, ME, show="pending", now=NOW, zone=ZONE)
    unpublished = works.listing(tmp_path, ME, show="unpublished", now=NOW, zone=ZONE)
    rejected = works.listing(tmp_path, ME, show="not_adopted", now=NOW, zone=ZONE)
    assert [row["id"] for row in pending["works"]] == [kept.name]
    assert [row["id"] for row in unpublished["works"]] == [kept.name]
    assert [row["id"] for row in rejected["works"]] == [folder.name]
    assert rejected["works"][0]["not_adopted_reason"] == "old_news"

    stats = profile(tmp_path, ME, ME["employee_id"], now=NOW, zone=ZONE)
    assert stats["today"] == stats["week"] == stats["days"][-1]["count"] == 2
    assert len(stats["works"]) == 2
    assert sum(grade["count"] for grade in stats["grades"]) == 0
    with pytest.raises(works.WorkError) as rejected_share:
        works.record_share(folder, ADMIN, tmp_path, "抖音", now=NOW)
    assert rejected_share.value.status == 409

    works.set_not_adopted(folder, ADMIN, tmp_path, False)
    assert works.item(folder, ME, now=NOW, zone=ZONE)["not_adopted_reason"] is None
    assert profile(tmp_path, ME, ME["employee_id"], now=NOW, zone=ZONE)["today"] == 2
    works.record_share(folder, ADMIN, tmp_path, "抖音", now=NOW)
    with pytest.raises(works.WorkError) as already_published:
        works.set_not_adopted(folder, ADMIN, tmp_path, True)
    assert already_published.value.status == 409


def test_share_needs_permission_and_is_logged_with_who_and_where(tmp_path):
    folder = make(tmp_path, OTHER)
    with pytest.raises(works.WorkError) as error:
        works.record_share(folder, ME, tmp_path, "抖音")
    assert error.value.status == 403
    works.set_sharers(tmp_path, ["mk-6612333"])
    assert works.can_share(ME, tmp_path) and works.can_share(ADMIN, tmp_path) and not works.can_share(OTHER, tmp_path)
    run(folder)
    works.record_share(folder, ME, tmp_path, "抖音", now=NOW)
    row = works.listing(tmp_path, OTHER, now=NOW, zone=ZONE)["works"][0]
    assert row["shares"][0]["by"] == "MK-66***33" and row["shares"][0]["platform"] == "抖音"
    with pytest.raises(works.WorkError):
        works.record_share(folder, ME, tmp_path, "不存在的平台")


def test_sharers_reject_bad_codes(tmp_path):
    with pytest.raises(ValueError):
        works.set_sharers(tmp_path, ["张三"])


def test_vietnam_staff_default_to_share_with_admin_overrides(tmp_path, monkeypatch):
    first = {"employee_id": "MK-8412345", "role": "editor"}
    second = {"employee_id": "MK-8412346", "role": "editor"}
    codes = [first["employee_id"], second["employee_id"]]
    monkeypatch.setenv("KPOS_WORKSPACE", "vn")
    monkeypatch.setenv("KPOS_VN_WORKS_SHARE_ALL", "1")

    assert works.sharers(tmp_path, codes) == codes
    assert works.can_share(first, tmp_path)
    assert not works.can_share({"role": "editor"}, tmp_path)
    works.update_sharer(tmp_path, first["employee_id"], False)
    assert not works.can_share(first, tmp_path)
    assert works.sharers(tmp_path, codes) == codes[1:]

    works.set_sharers(tmp_path, codes[:1], staff_codes=codes)
    assert works.can_share(first, tmp_path)
    assert not works.can_share(second, tmp_path)
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    assert not works.can_share(OTHER, tmp_path)


def test_processing_sets_title_grade_and_review_without_adding_a_tag(tmp_path):
    folder = make(tmp_path)
    covers = []
    run(folder, covers=covers)
    row = works.listing(tmp_path, ME, now=NOW, zone=ZONE)["works"][0]
    assert row["title"] == "曼谷素坤逸路车祸两人受伤"
    assert row["tag"] == "" and row["grade"]["level"] == "优"
    assert row["review"]["state"] == "pass" and row["seconds"] == 42 and row["landscape"] is False
    assert covers and covers[0]["tag"] == ""


def test_weixiang_automatic_handoff_uses_final_review_and_is_idempotent(tmp_path, monkeypatch):
    from contextlib import closing

    from app.services import mobile_weixiang

    root = tmp_path / "tasks"
    root.mkdir()
    config = tmp_path / "weixiang" / "automatic.json"
    config.parent.mkdir()
    config.write_text(json.dumps({"owner": ME["employee_id"]}))
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setattr(mobile_weixiang, "_receiver", lambda *_: ME["employee_id"])
    passed, manual, blocked = [make(root, now=time.time()) for _ in range(3)]
    run(passed)
    for folder, state in [(manual, "look"), (blocked, "block")]:
        run(folder, {**GOOD, "checks": {**GOOD["checks"], "faces": {"state": state}}})

    marker = mobile_weixiang.note_approval(passed)
    mobile_weixiang.dispatch_approval(passed, marker)
    assert not marker.exists()
    with closing(mobile_weixiang._connect(root)) as db:
        rows = db.execute("SELECT owner,work,state FROM outbox").fetchall()
    assert [tuple(row) for row in rows] == [(ME["employee_id"], passed.name, "waiting")]


def test_weixiang_recovers_pending_approval_and_honors_withdrawals(tmp_path, monkeypatch):
    from contextlib import closing

    from app.services import mobile_weixiang

    root = tmp_path / "tasks"
    root.mkdir()
    cfg = tmp_path / "weixiang" / "automatic.json"
    cfg.parent.mkdir()
    cfg.touch()
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setattr(mobile_weixiang, "_receiver", lambda *_: ME["employee_id"])
    folder = make(root, now=time.time())
    marker = mobile_weixiang.note_approval(folder)
    mobile_weixiang.dispatch_approval(folder, marker)
    assert marker.exists()
    works._update(folder, lambda row: row.update(review={"state": "pass"}, withdrawn=True))
    mobile_weixiang.dispatch_approval(folder, marker)
    assert not marker.exists()
    with closing(mobile_weixiang._connect(root)) as db:
        assert db.execute("SELECT count(*) FROM outbox").fetchone()[0] == 0


def test_soft_content_gets_no_tag_and_landscape_is_detected(tmp_path):
    folder = make(tmp_path)
    run(folder, {**GOOD, "type": "other", "title": "泰国大学生兼职帮助家人"}, size=(1920, 1080))
    row = works.listing(tmp_path, ME, now=NOW, zone=ZONE)["works"][0]
    assert row["tag"] == "" and row["landscape"] is True


def test_violence_blocks_and_says_which_seconds(tmp_path):
    folder = make(tmp_path)
    answer = {**GOOD, "grade": "一般", "checks": {**GOOD["checks"],
              "violence": {"state": "block", "note": "第 8 到 14 秒有打斗和明显血迹的近景"}}}
    run(folder, answer)
    row = works.listing(tmp_path, ME, now=NOW, zone=ZONE)["works"][0]
    assert row["review"]["state"] == "block"
    assert row["review"]["items"][0] == {"key": "violence", "label": "暴力、血腥画面", "state": "block",
                                         "note": "第 8 到 14 秒有打斗和明显血迹的近景"}
    assert works.listing(tmp_path, ME, now=NOW, zone=ZONE)["mine"]["today_flagged"] == 1


def test_blocked_work_needs_a_second_confirmation_to_share(tmp_path):
    folder = make(tmp_path)
    run(folder, {**GOOD, "checks": {**GOOD["checks"], "violence": {"state": "block", "note": "血迹"}}})
    with pytest.raises(works.WorkError) as error:
        works.record_share(folder, ADMIN, tmp_path, "抖音")
    assert error.value.status == 409
    works.record_share(folder, ADMIN, tmp_path, "抖音", confirmed=True)     # 不强行拦，管理员确认后可以发


def test_incomplete_model_answer_is_never_a_pass():
    out = works.verdict({"title": "标题！？", "checks": {"violence": {"state": "pass"}, "faces": {"state": "maybe"}}})
    assert out["review"]["items"]["faces"]["state"] == "look"
    assert out["review"]["items"]["words"]["state"] == "look"
    assert out["review"]["state"] == "look" and out["grade"]["level"] == "" and out["title"] == "标题"


def test_review_failure_retries_once_then_asks_a_person(tmp_path):
    folder = make(tmp_path, title="原来的标题")
    assert run(folder, fail=True) is None
    assert works.listing(tmp_path, ME, now=NOW, zone=ZONE)["works"][0]["review"]["state"] == "checking"
    run(folder, fail=True)
    row = works.listing(tmp_path, ME, now=NOW, zone=ZONE)["works"][0]
    assert row["review"]["state"] == "look" and "人工" in row["review"]["note"]
    assert row["title"] == "原来的标题" and row["grade"]["level"] == ""       # 不编标题、不编评分


def test_manual_title_is_not_overwritten(tmp_path):
    folder = make(tmp_path, title="员工自己写的标题")
    works.register(folder, manual_title=True)
    run(folder)
    assert works.listing(tmp_path, ME, now=NOW, zone=ZONE)["works"][0]["title"] == "员工自己写的标题"


def test_thai_work_judge_sends_the_assistant_checks_prompt(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    import openai
    from app.utils import request_logging

    def complete(_provider, _endpoint, _send, **kwargs):
        prompt = kwargs["messages"][0]["content"]
        assert "weixiang_government" in prompt
        assert "cover_search" in prompt
        return SimpleNamespace(choices=[SimpleNamespace(
            finish_reason="stop", message=SimpleNamespace(content=json.dumps(GOOD)),
        )])

    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setattr(openai, "OpenAI", lambda **_kwargs: nullcontext(
        SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=None)))))
    monkeypatch.setattr(request_logging, "trace_sdk_call", complete)
    settings = {"llm_provider": "moonshot", "moonshot_api_key": "test-key"}
    assert works._judge("清迈现场", ["frame"], [0.0], 42, settings)["title"] == GOOD["title"]


def test_owner_edits_title_and_keeps_an_existing_tag(tmp_path):
    folder = make(tmp_path, ME)
    works._update(folder, lambda record: record.update(tag="THAIS快讯"))
    run(folder)
    covers = []
    with pytest.raises(works.WorkError):
        works.edit(folder, OTHER, title="别人改")
    works.edit(folder, ME, title="  新标题  ", tag=False, cover=lambda f, r: covers.append(dict(r)))
    row = works.listing(tmp_path, ME, now=NOW, zone=ZONE)["works"][0]
    assert row["title"] == "新标题" and row["tag"] == "THAIS快讯" and covers[0]["tag"] == "THAIS快讯"
    run(folder)                                   # 再检查一次也不把人改的改回去
    row = works.listing(tmp_path, ME, now=NOW, zone=ZONE)["works"][0]
    assert row["title"] == "新标题" and row["tag"] == "THAIS快讯"
    with pytest.raises(works.WorkError):
        works.edit(folder, ME, title="")


def test_work_reviewer_can_rename_another_employees_unpublished_upload(tmp_path, monkeypatch):
    from contextlib import closing

    from starlette.applications import Starlette
    from starlette.testclient import TestClient

    from app.services import mobile_api, mobile_postiz

    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setenv("KPOS_META_DB", str(tmp_path / "meta.sqlite"))
    monkeypatch.setattr(works.utils, "storage_dir", lambda *_args, **_kwargs: str(tmp_path))
    monkeypatch.setattr(mobile_api, "_authenticate", lambda _: OTHER)
    monkeypatch.setattr(mobile_api, "_tasks_root", lambda: tmp_path)
    folder = make(tmp_path, title="copy_8728B983", now=time.time())
    run(folder, fail=True)
    run(folder, fail=True)
    assert works.render_cover(folder, works._read(folder / works.WORK))
    original_cover = (folder / "cover.jpg").read_bytes()
    client = TestClient(Starlette(routes=mobile_api.routes))
    path = f"{mobile_api.PREFIX}/works/{folder.name}"

    assert client.get(path).json()["can_edit"] is False
    assert client.put(path, json={"title": "无权修改"}).status_code == 403
    works.update_sharer(tmp_path, OTHER["employee_id"], True)
    assert client.get(path).json()["can_edit"] is True
    saved = client.put(path, json={"title": "  清迈一处建筑起火  "})
    assert saved.status_code == 200
    assert saved.json()["title"] == "清迈一处建筑起火"
    assert saved.json()["review"]["state"] == "look"
    assert not saved.json()["shares"]
    assert (folder / "cover.jpg").read_bytes() != original_cover
    assert (folder / "final-1.mp4").read_bytes() == b"0" * 10
    run(folder)
    assert client.get(path).json()["title"] == "清迈一处建筑起火"

    with closing(mobile_postiz._db()) as db, db:
        db.execute("INSERT INTO publications (id, content_id, channel, state, created_at) VALUES (?, ?, ?, ?, ?)",
                   ("post", "work:" + folder.name, "facebook", "submitted", ""))
    assert client.get(path).json()["can_edit"] is False
    assert client.put(path, json={"title": "发布中不能改"}).status_code == 409
    with closing(mobile_postiz._db()) as db, db:
        db.execute("UPDATE publications SET state='published' WHERE id='post'")
    assert client.get(path).json()["can_edit"] is False
    assert client.put(path, json={"title": "已发布不能改"}).status_code == 409


def test_editor_renames_automation_work_and_reopens_original_for_manual_edit(tmp_path, monkeypatch):
    from starlette.applications import Starlette
    from starlette.testclient import TestClient

    from app.services import mobile_api

    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    actor = {"user": ME}
    monkeypatch.setattr(mobile_api, "_authenticate", lambda _: actor["user"])
    monkeypatch.setattr(mobile_api, "_tasks_root", lambda: tmp_path)
    monkeypatch.setattr(works, "can_share", lambda user, _: user == ME)
    media = tmp_path / "local_videos"
    media.mkdir()
    monkeypatch.setattr(works.utils, "storage_dir", lambda *_args, **_kw: str(media))
    raw = media / "source.mp4"
    raw.write_bytes(b"original recording")
    automation = {"employee_id": "MK-2221234", "role": "editor"}
    folder = make(tmp_path, automation, finished=False, now=time.time())
    works._update(folder, lambda record: record.update(pushed=True, title="原标题", tag="自动现场"))
    request = folder / "news-job-request.json"
    original = {"video_subject": "原标题", "news_subtitle_only": True,
                "video_materials": [{"url": str(raw)}], "news_subtitle_layout": "fullscreen"}
    request.write_text(json.dumps(original))
    client = TestClient(Starlette(routes=mobile_api.routes))
    path = f"{mobile_api.PREFIX}/works/{folder.name}"

    assert client.get(path).json()["can_open_manual_edit"] is True
    assert client.put(path, json={"title": " 新标题 "}).json()["title"] == "新标题"
    assert json.loads(request.read_text()) == original
    assert (folder / "final-1.mp4").read_bytes() == b"0" * 10
    assert works._read(folder / works.WORK)["tag"] == "自动现场"
    draft = client.get(path + "/manual-edit").json()
    assert draft["title"] == "新标题" and draft["original_audio"] and draft["layout"] == "fullscreen"
    assert str(raw) not in json.dumps(draft)
    assert client.get(path + "/manual-edit/0").content == raw.read_bytes()
    assert client.get(path + "/manual-edit/1").status_code == 404

    actor["user"] = OTHER
    assert client.get(path).json()["can_edit"] is False
    assert client.get(path + "/manual-edit/0").status_code == 403
    assert client.put(path, json={"title": "无权修改"}).status_code == 403


def test_only_admin_changes_grade_and_it_survives_recheck(tmp_path):
    folder = make(tmp_path)
    run(folder)
    with pytest.raises(works.WorkError):
        works.set_grade(folder, ME, "一般")
    works.set_grade(folder, ADMIN, "一般")
    run(folder)
    grade = works.listing(tmp_path, ME, now=NOW, zone=ZONE)["works"][0]["grade"]
    assert grade["level"] == "一般" and grade["edited"] is True
    with pytest.raises(works.WorkError):
        works.set_grade(folder, ADMIN, "差")


def test_recut_request_shows_on_the_work(tmp_path):
    folder = make(tmp_path, OTHER)
    with pytest.raises(works.WorkError):
        works.ask_recut(folder, ME, tmp_path, "剪掉血迹")
    works.ask_recut(folder, ADMIN, tmp_path, "剪掉 8 到 14 秒")
    row = works.listing(tmp_path, OTHER, now=NOW, zone=ZONE)["works"][0]
    assert row["recut"] == {"asked": True, "note": "剪掉 8 到 14 秒"}


def test_list_reports_unchecked_works_for_requeue(tmp_path):
    folder = make(tmp_path)
    seen = []
    works.listing(tmp_path, ME, now=NOW, zone=ZONE, unchecked=seen.append)
    assert seen == [folder]
    run(folder)
    seen.clear()
    works.listing(tmp_path, ME, now=NOW, zone=ZONE, unchecked=seen.append)
    assert seen == []


@pytest.mark.parametrize("size,landscape", [((1080, 1920), False), ((1920, 1080), True)])
def test_cover_fills_the_preview_for_both_orientations(tmp_path, size, landscape):
    from PIL import Image

    folder = make(tmp_path, title="曼谷素坤逸路车祸 两人受伤")
    Image.new("RGB", size, "#3A4A63").save(folder / works.FRAME)
    assert works.render_cover(folder, {"landscape": landscape, "cover_source": "scene"}) is True
    with Image.open(folder / "cover.jpg") as cover:
        assert cover.size == ((1920, 1080) if landscape else (1080, 1920))
        assert all(abs(channel - expected) < 13 for channel, expected in zip(cover.getpixel((cover.width // 2, cover.height // 4)), (58, 74, 99)))
        assert len(cover.convert("RGB").getcolors(1 << 24)) > 50          # 画上了字，不是一张纯色图
    assert works.render_cover(folder, {"landscape": landscape, "tag": ""}) is True      # 不带标签也能出


def test_http_routes_list_edit_share_and_serve_files(tmp_path, monkeypatch):
    from PIL import Image
    from starlette.applications import Starlette
    from starlette.testclient import TestClient

    from app.services import mobile_api

    who = {"user": ME}
    monkeypatch.setattr(mobile_api, "_authenticate", lambda request: who["user"])
    monkeypatch.setattr(mobile_api, "_tasks_root", lambda: tmp_path)
    monkeypatch.setattr(works, "enqueue", lambda folder: False)
    folder = make(tmp_path, ME, minutes_ago=0, now=time.time())
    Image.new("RGB", (32, 32)).save(folder / "cover.jpg")
    client = TestClient(Starlette(routes=mobile_api.routes))
    base = mobile_api.PREFIX + "/works"

    listed = client.get(base, params={"days": 7}).json()
    assert [w["id"] for w in listed["works"]] == [folder.name] and listed["can_share"] is False
    detail = client.get(f"{base}/{folder.name}").json()
    assert detail["can_edit"] is False
    assert all(rule["criterion"] for rule in detail["review"]["items"])
    assert client.put(f"{base}/{folder.name}", json={"title": "新标题", "tag": True}).status_code == 403
    assert client.post(f"{base}/{folder.name}/shares", json={"platform": "抖音"}).status_code == 403
    handoffs = f"{base}/{folder.name}/share-handoffs"
    assert client.post(handoffs, json={"platform": "Facebook"}).status_code == 403
    assert client.put(f"{base}/sharers", json={"employees": ["MK-6612333"]}).status_code == 403
    assert client.get(f"{base}/{folder.name}/video").status_code == 403
    preview = f"{base}/{folder.name}/preview"
    who["user"] = OTHER
    token = client.post(preview).json()["ticket"]
    clip = client.get(preview, params={"ticket": token}, headers={"Range": "bytes=0-1"})
    assert clip.status_code == 206
    assert clip.content == (folder / "final-1.mp4").read_bytes()[:2]
    assert client.get(preview).status_code == 401
    assert client.get(f"{base}/{folder.name}/video").status_code == 403
    assert client.post(f"{base}/{folder.name}/shares", json={"platform": "抖音"}).status_code == 403
    assert client.get(f"{base}/{folder.name}/share-covers").status_code == 403
    cover_response = client.get(f"{base}/{folder.name}/cover")
    assert cover_response.status_code == 200
    assert cover_response.content.startswith(b"\xff\xd8")
    assert client.get(f"{base}/{uuid4()}").status_code == 404

    who["user"] = ADMIN
    sharers = {"employees": [OTHER["employee_id"]]}
    assert client.put(f"{base}/sharers", json=sharers).json() == sharers
    assert client.put(f"{base}/{folder.name}", json={"title": "新标题", "tag": True}).json()["title"] == "新标题"
    assert client.put(f"{base}/{folder.name}/grade", json={"level": "优"}).json()["grade"]["level"] == "优"
    assert client.get(f"{base}/{folder.name}/share-covers").status_code == 409
    run(folder)
    who["user"] = OTHER
    assert client.get(f"{base}/{folder.name}/video").content == b"0" * 10
    preview = f"{base}/{folder.name}/preview"
    ticket = client.post(preview).json()["ticket"]
    assert client.get(preview).status_code == 401
    partial = client.get(preview, params={"ticket": ticket}, headers={"Range": "bytes=2-4"})
    assert partial.status_code == 206 and partial.content == b"000"
    import base64

    def capture(movie, destination, pick, *, timeout):
        Image.new("RGB", (720, 1280), "navy" if pick[0] < 17 else "orange").save(destination / works.FRAME)

    monkeypatch.setattr(works, "_capture_cover_frame", capture)
    original = (folder / "cover.jpg").read_bytes()
    response = client.get(f"{base}/{folder.name}/share-covers")
    assert response.status_code == 200
    covers = [base64.b64decode(image) for image in response.json()["covers"]]
    assert len(set(covers)) == 3 and covers[0] == original
    assert (folder / "cover.jpg").read_bytes() == original
    monkeypatch.setattr(works, "share_cover_choices", lambda *_: pytest.fail("opened an uncached cover set"))
    assert client.get(f"{base}/{folder.name}/share-covers").json() == response.json()
    assert client.post(handoffs, json={"platform": "相册"}).status_code == 400
    for _ in range(2):
        handed_off = client.post(handoffs, json={"platform": "Facebook"})
        assert handed_off.status_code == 201
        assert handed_off.json()["shares"] == []
    [handoff] = handed_off.json()["share_handoffs"]
    assert handoff["by"] == "MK-66***47" and handoff["platform"] == "Facebook" and handoff["mine"]
    assert client.get(base, params={"show": "published"}).json()["works"] == []
    assert [row["id"] for row in client.get(base, params={"show": "unpublished"}).json()["works"]] == [folder.name]
    publication = f"{base}/{folder.name}/shares"
    shared = client.post(publication, json={"platform": "抖音"})
    assert shared.status_code == 201 and shared.json()["shares"][0]["by"] == "MK-66***47"
    assert shared.json()["can_correct_publication"] is True
    assert client.post(publication, json={"platform": "Facebook"}).status_code == 201
    assert client.get(base, params={"show": "unpublished"}).json()["works"] == []
    assert client.delete(publication + "/invalid").status_code == 400
    corrected = client.delete(publication + "/Facebook")
    assert corrected.status_code == 200
    assert [entry["platform"] for entry in corrected.json()["shares"]] == ["抖音"]
    assert corrected.json()["share_handoffs"] == [handoff]
    assert client.get(base, params={"show": "published"}).json()["works"][0]["id"] == folder.name
    works.update_sharer(tmp_path, OTHER["employee_id"], False)
    assert client.delete(publication + "/抖音").status_code == 403
    assert client.get(preview, params={"ticket": ticket}).status_code == 200
    assert client.get(f"{base}/{folder.name}/video").status_code == 403
    assert client.post(preview).status_code == 200
    who["user"] = ME
    detail = client.get(f"{base}/{folder.name}").json()
    assert detail["can_correct_publication"] is False
    assert detail["shares"][0]["platform"] == "抖音"
    assert detail["share_handoffs"] == [{**handoff, "mine": False}]
    who["user"] = ADMIN
    for _ in range(2):
        corrected = client.delete(publication + "/抖音")
        assert corrected.status_code == 200 and corrected.json()["shares"] == []
    assert client.get(base, params={"show": "published"}).json()["works"] == []
    assert [row["id"] for row in client.get(base, params={"show": "unpublished"}).json()["works"]] == [folder.name]


def test_pushed_work_only_reuses_an_existing_cover(tmp_path, monkeypatch):
    import base64

    folder = make(tmp_path, finished=False)
    works.push(folder, ME, "原成片标题", now=NOW)
    record = works._update(folder, lambda value: value.update(seconds=25, review={"state": "pass"}))
    cover = folder / "cover.jpg"
    cover.write_bytes(b"original cover")
    fallback = folder / "news-fullscreen-cover.jpg"
    fallback.write_bytes(b"original fullscreen cover")
    cache = folder / "share-covers.json"
    works._write(cache, {"covers": ["previous generated cover"]})
    monkeypatch.setattr(works, "_capture_cover_frame", lambda *a, **kw: pytest.fail("regenerated a pushed cover"))
    monkeypatch.setattr(works, "_work_cover", lambda *a, **kw: pytest.fail("rendered a pushed cover"))

    assert [base64.b64decode(data) for data in works._cached_share_covers(folder, record)] == [cover.read_bytes()]
    cover.unlink()
    assert [base64.b64decode(data) for data in works._cached_share_covers(folder, record)] == [fallback.read_bytes()]
    fallback.unlink()
    assert works._cached_share_covers(folder, record) == []


def test_work_prepares_share_cover_choices_only_when_requested(tmp_path, monkeypatch):
    folder = make(tmp_path)

    def prepare(path, record):
        assert works._review_state(record) == "pass"
        assert (path / "cover.jpg").is_file()
        return ["generated cover choices"]

    monkeypatch.setattr(works, "share_cover_choices", prepare)
    result = works.process(folder, probe=lambda _: {"width": 720, "height": 1280, "duration": 20},
                           frames=lambda *_: (["sample"], [1.0]), speech=lambda *_: "口播",
                           judge=lambda *_: GOOD, settings={})
    assert works._review_state(result) == "pass"
    assert not (folder / "share-covers.json").is_file()
    assert works._cached_share_covers(folder, result) == ["generated cover choices"]


def test_edit_badges_match_only_completed_source_and_event_links(tmp_path):
    import sqlite3
    from app.models import const
    from app.services import news_edit_status

    for owner, url, state in [
        (ME, "https://www.thais.com/news-12/", const.TASK_STATE_COMPLETE),
        (OTHER, "https://thais.com/news-99/", const.TASK_STATE_PROCESSING),
    ]:
        folder = make(tmp_path, owner, finished=False)
        (folder / "news-job-request.json").write_text(json.dumps({"news_source_url": url}))
        (folder / "news-job-status.json").write_text(json.dumps({"state": state}))
    index = news_edit_status.recent(tmp_path)
    assert news_edit_status.link_tails(index, "https://thais.com/news-12/") == ["33"]
    assert news_edit_status.link_tails(index, "https://thais.com/news-99/") == []
    with sqlite3.connect(":memory:") as db:
        db.executescript("""
            CREATE TABLE sources(event_id INTEGER, url_key TEXT);
            CREATE TABLE outputs(event_id INTEGER, url_key TEXT);
            INSERT INTO outputs VALUES (22, 'thais.com/news-12');
            INSERT INTO sources VALUES (23, 'thais.com/news-99');
        """)
        events = [{"id": 22, "source_count": 2}, {"id": 23, "source_count": 1}]
        news_edit_status.attach_events(db, events, index)
    assert events[0]["edited_by_tails"] == ["33"]
    assert "edited_by_tails" not in events[1]


def test_selected_person_frame_uses_exact_sample_and_excludes_old_title(monkeypatch, tmp_path):
    captures = []
    movie = tmp_path / "final-1.mp4"
    monkeypatch.setattr(works, "_capture_cover_frame", lambda *args: captures.append(args))
    region = [120, 340, 900, 740]
    result = works.verdict({**GOOD, "cover": {"frame": 2, "crop": region}})
    assert works._select_cover_frame(tmp_path, movie, result, [0, 10.5, 19]) == "scene"
    assert captures == [(movie, tmp_path, (10.5, region))]
    captures.clear()
    result["cover"]["frame"] = 0
    assert works._select_cover_frame(tmp_path, movie, result, [0, 10.5, 19]) == "neutral"
    assert not captures


def test_poster_displays_only_the_date_and_prefers_report_date(tmp_path):
    folder = make(tmp_path)
    record = works._read(folder / works.WORK)
    assert works._cover_date(folder, record) == "11月15日"
    path = folder / "news-job-request.json"
    works._write(path, {**works._read(path), "news_published_date": "2026-11-14"})
    assert works._cover_date(folder, record) == "11月14日"


def test_baked_news_layout_does_not_leak_masthead_into_cover():
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (540, 960), "#9DB664")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 539, 276), fill="#50148E")
    draw.rectangle((0, 690, 539, 959), fill="#0B0E18")
    assert works._template_scene_box(image, [0, 222, 1000, 768]) == [0, 293, 1000, 710]
    assert works._template_scene_box(Image.new("RGB", (540, 960), "#7931AA"), [0, 0, 1000, 1000]) == [0, 0, 1000, 1000]


def test_captioned_tall_header_uses_only_the_middle_scene():
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (540, 960), "#9DB664")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 539, 328), fill="#50148E")
    draw.rectangle((36, 216, 498, 281), fill="#E4E766")  # old headline covers first detector's rows
    draw.rectangle((0, 632, 539, 704), fill="#241475")
    draw.rectangle((0, 805, 539, 959), fill="#0B0E18")
    assert works._template_scene_box(image, [0, 0, 1000, 1000]) == [0, 350, 1000, 650]


def test_captioned_medium_header_stays_out_of_all_cover_crops():
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (540, 960), "#AB863F")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 539, 299), fill="#50148E")
    draw.rectangle((38, 236, 501, 264), fill="#E4E766")
    draw.rectangle((0, 702, 539, 810), fill="#241475")
    draw.rectangle((0, 811, 539, 959), fill="#0B0E18")
    assert works._template_scene_box(image, [0, 0, 1000, 1000]) == [0, 330, 1000, 680]
    assert works._template_scene_box(image, [0, 100, 1000, 440]) == [0, 330, 1000, 680]


def test_fullscreen_thais_ribbon_round_badge_and_subtitles_stay_out_of_cover():
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (160, 284), "#71A9CE")
    draw = ImageDraw.Draw(image)
    draw.ellipse((1, 10, 57, 66), outline="#644A9E")
    for y in range(76):
        draw.line((22, y, 34, y), fill=(150 - y * 3 // 2, 65 - y // 2, 240 - y * 2))
    draw.line((28, 10, 28, 62), fill="#EEEEEE", width=2)
    draw.ellipse((22, 77, 34, 91), fill="#43115C", outline="#EEEEEE")
    draw.rectangle((20, 206, 140, 216), fill="#EEEEEE")

    assert works._template_scene_box(image, [0, 0, 1000, 1000]) == [0, 335, 1000, 715]
    assert works._template_scene_box(image, [40, 390, 960, 630]) == [40, 390, 960, 630]
    assert works._template_scene_box(Image.new("RGB", image.size, "#71A9CE"),
                                     [0, 0, 1000, 1000]) == [0, 0, 1000, 1000]


def test_two_distinct_cover_frames_survive_rendering(tmp_path, monkeypatch):
    from PIL import Image

    folder = make(tmp_path)
    def capture(_movie, output, pick):
        colour = (100, 180, 140) if pick[0] == 2 else (185, 108, 80)
        Image.new("RGB", (960, 640), colour).save(output / works.FRAME)

    monkeypatch.setattr(works, "_capture_cover_frame", capture)
    result = works.verdict({
        **GOOD,
        "cover": {"frame": 2, "crop": [0, 0, 1000, 1000]},
        "cover_context": {"frame": 1, "crop": [0, 0, 1000, 1000]},
    })
    source = works._select_cover_frame(folder, folder / "final-1.mp4", result, [2, 9])
    assert source == "scene_pair"
    assert works.render_cover(folder, {"cover_source": source, "landscape": False})
    with Image.open(folder / "cover.jpg") as image:
        upper = image.getpixel((540, 320))
        lower = image.getpixel((540, 820))
        assert upper[1] > upper[0] and lower[0] > lower[1]


def test_process_persists_reviewed_person_and_scene_choices_for_cover_variants(tmp_path):
    folder=make(tmp_path)
    answer={**GOOD,'cover':{'frame':1,'crop':[0,0,1000,1000]},'cover_context':None,'safe_cover_frames':[1]}
    run(folder,answer)
    plan=works._read(folder/works.WORK)['cover_photo_plan']
    assert plan['person']==answer['cover'] and plan['safe_frames']==[1]
    assert plan['times']==[1.0] and plan['state']=='pass'


def test_review_recovery_only_enqueues_unfinished_nonexpired_works(tmp_path, monkeypatch):
    records = {
        "checking": {},
        "approved": {"review": {"state": "pass"}},
        "expired": {},
        "excluded": {"not_adopted": True},
    }
    monkeypatch.setattr(works, "_recent_folders", lambda root, now, **kwargs: [root / name for name in records])
    monkeypatch.setattr(works, "_read", lambda path: records[path.parent.name])
    monkeypatch.setattr(works, "_expires_at", lambda folder, record: float("-inf") if folder.name == "expired" else float("inf"))
    recovered = []
    monkeypatch.setattr(works, "enqueue", lambda folder: recovered.append(folder.name))
    works._resume_pending_reviews(tmp_path)
    assert recovered == ["checking"]


def test_automatic_review_deadline_hides_only_pending_and_blocks_late_publication(tmp_path, monkeypatch):
    from app.services import automation_review, mobile_postiz, mobile_work_drafts

    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    now = time.time()
    monkeypatch.setattr(works.time, "time", lambda: now)
    monkeypatch.setattr(mobile_postiz, "confirmed_shares", lambda folder: [])
    automatic = {"employee_id": "MK-2226089"}
    expired = make(tmp_path, automatic, minutes_ago=180, now=now)
    fresh = make(tmp_path, automatic, minutes_ago=179, now=now)
    checked = make(tmp_path, automatic, minutes_ago=180, now=now)
    confirmed = make(tmp_path, automatic, minutes_ago=179, now=now)
    published = make(tmp_path, automatic, minutes_ago=180, now=now)
    manual = make(tmp_path, minutes_ago=180, now=now)
    for folder in (expired, fresh, confirmed, published, manual):
        works._update(folder, lambda record: record.update(review={"state": "look"}))
    works._update(checked, lambda record: record.update(review={"state": "pass"}))
    monkeypatch.setattr(mobile_work_drafts, "_publication_state", lambda folder: folder == published)
    mobile_postiz._confirm_work_review(confirmed, ADMIN)
    works._update(confirmed, lambda record: record.update(uploaded_at=now - automation_review.WINDOW_SECONDS))

    def listed(show):
        return {row["id"] for row in works.listing(tmp_path, ADMIN, days=7, show=show, now=now)["works"]}

    assert listed("automatic") == {folder.name for folder in (fresh, checked, confirmed, published)}
    assert manual.name in listed("all")
    assert not works.is_work(expired)
    assert works.publication_block(expired, works._read(expired / works.WORK)) == automation_review.EXPIRED_NOTICE
    with pytest.raises(works.WorkError, match=automation_review.EXPIRED_NOTICE):
        works.record_share(expired, ADMIN, tmp_path, "Facebook", confirmed=True)
    with pytest.raises(mobile_postiz.api.ApiError, match=automation_review.EXPIRED_NOTICE):
        mobile_postiz._confirm_work_review(expired, ADMIN)
    works._resume_pending_reviews(tmp_path)
    assert works._read(expired / works.WORK)["automation_review_expired_at"] == now
    assert (expired / "final-1.mp4").is_file()


def test_automatic_work_cannot_pass_if_background_review_finishes_after_deadline(tmp_path, monkeypatch):
    from app.services import mobile_work_drafts, mobile_weixiang

    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    now = time.time()
    monkeypatch.setattr(works.time, "time", lambda: now)
    monkeypatch.setattr(mobile_work_drafts, "_publication_state", lambda folder: False)
    auto = make(tmp_path, {"employee_id": works.TIKTOK_AUTO_OWNER}, minutes_ago=179, now=now)
    monkeypatch.setattr(mobile_weixiang, "note_approval", lambda folder: pytest.fail("Review already expired"))

    def judge(*args):
        nonlocal now
        now += 60
        return GOOD

    result = works.process(auto, probe=lambda _: {"width": 1080, "height": 1920, "duration": 42.0},
                           frames=lambda *_: (["x"], [1.0]), speech=lambda *_: "口播", judge=judge,
                           cover=lambda *_: None, settings={"works_cover_search_seconds": 0})
    assert result["automation_review_expired_at"] == now
    assert works._review_state(result) == "checking"
    assert not works.is_work(auto)
