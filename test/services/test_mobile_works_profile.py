"""作品 · 个人主页：只算这个人的、按天数、不漏完整工号。"""
import json
from datetime import datetime
import time
from types import SimpleNamespace
from uuid import uuid4
from zoneinfo import ZoneInfo

from app.services import mobile_works as works
from app.services import mobile_works_profile as page

ZONE = ZoneInfo("Asia/Bangkok")
NOW = datetime(2026, 11, 15, 17, 0, tzinfo=ZONE).timestamp()      # 周日
ME = {"employee_id": "MK-6612333", "role": "editor"}
OTHER = {"employee_id": "MK-6612347", "role": "editor"}


def test_profile_routes_respect_session_and_keep_download_restricted(tmp_path, monkeypatch):
    from starlette.applications import Starlette
    from starlette.testclient import TestClient
    from app.services import mobile_api

    folder = make(tmp_path, OTHER, now=time.time())
    monkeypatch.setattr(mobile_api, "_tasks_root", lambda: tmp_path)
    monkeypatch.setattr(mobile_api, "_store", lambda: SimpleNamespace(
        is_ip_blocked=lambda _: False,
        get_user=lambda code: {"name": "同事"} if code == OTHER["employee_id"] else None))
    url = f"{mobile_api.PREFIX}/works/{folder.name}"
    with TestClient(Starlette(routes=mobile_api.routes)) as client:
        assert client.get(url + "/uploader").status_code == 401
        monkeypatch.setattr(mobile_api, "_authenticate", lambda _: ME)
        mine = client.get(f"{mobile_api.PREFIX}/works/profile")
        assert mine.status_code == 200 and mine.json()["mine"] is True
        response = client.get(url + "/uploader")
        assert response.status_code == 200
        assert response.json()["uploader"] == "同事"
        assert response.json()["works"][0]["id"] == folder.name
        assert OTHER["employee_id"] not in response.text
        assert client.get(url + "/video").status_code == 403


def make(root, owner=ME, *, minutes_ago=8, pushed=False, now=NOW):
    folder = root / str(uuid4())
    folder.mkdir()
    (folder / "news-owner").write_text(owner["employee_id"])
    (folder / "news-job-request.json").write_text(
        json.dumps({"video_subject": "标题", "news_finished_work": not pushed}))
    (folder / "final-1.mp4").write_bytes(b"0" * 10)
    if pushed:
        works.push(folder, owner, "标题", now=now - minutes_ago * 60)
    else:
        works.register(folder, now=now - minutes_ago * 60)
    return folder


def test_counts_only_this_person_today_and_week(tmp_path):
    make(tmp_path, minutes_ago=10)
    make(tmp_path, minutes_ago=120)
    make(tmp_path, minutes_ago=60 * 30)                 # 昨天
    make(tmp_path, OTHER, minutes_ago=5)
    out = page.profile(tmp_path, ME, ME["employee_id"], now=NOW, zone=ZONE)
    assert (out["today"], out["week"], out["mine"]) == (2, 3, True)
    assert out["uploader"] == "MK-66***33"
    assert out["last_minutes_ago"] == 10
    assert [w["minutes_ago"] for w in out["works"]] == [10, 120, 1800]
    assert all(w["mine"] for w in out["works"])


def test_seven_days_oldest_first_ending_today(tmp_path):
    make(tmp_path, minutes_ago=10)
    make(tmp_path, minutes_ago=60 * 30)
    out = page.profile(tmp_path, ME, ME["employee_id"], now=NOW, zone=ZONE)
    assert [d["label"] for d in out["days"]] == ["周一", "周二", "周三", "周四", "周五", "周六", "今天"]
    assert [d["count"] for d in out["days"]] == [0, 0, 0, 0, 0, 1, 1]
    assert out["days"][-1]["day"] == "2026-11-15"
    assert sum(d["count"] for d in out["days"]) == out["week"]


def test_someone_else_is_masked_and_not_mine(tmp_path):
    make(tmp_path, OTHER, minutes_ago=5)
    make(tmp_path, ME, minutes_ago=5)
    out = page.profile(tmp_path, ME, OTHER["employee_id"], now=NOW, zone=ZONE)
    assert (out["uploader"], out["mine"], out["week"]) == ("MK-66***47", False, 1)
    assert "MK-6612347" not in json.dumps(out)


def test_expired_uploads_drop_out_pushed_stay_for_the_week(tmp_path):
    make(tmp_path, minutes_ago=60 * 24 * 5)                    # 手工上传只留 3 天
    make(tmp_path, minutes_ago=60 * 24 * 5, pushed=True)       # 内部推送留 7 天
    out = page.profile(tmp_path, ME, ME["employee_id"], now=NOW, zone=ZONE)
    assert out["week"] == 1 and out["works"][0]["pushed"] is True
    assert (out["keep_days"], out["upload_keep_days"]) == (7, 3)


def test_grades_and_shared_counts(tmp_path):
    first, second = make(tmp_path, minutes_ago=5), make(tmp_path, minutes_ago=6)
    make(tmp_path, minutes_ago=7)
    works._update(first, lambda r: r.update(grade={"level": "优"}, shares=[{"by": "MK-6600001", "platform": "抖音"}]))
    works._update(second, lambda r: r.update(grade={"level": "一般"}))
    out = page.profile(tmp_path, ME, ME["employee_id"], now=NOW, zone=ZONE)
    assert {g["level"]: g["count"] for g in out["grades"]} == {"优": 1, "中": 0, "一般": 1}
    assert out["shared"] == 1


def test_upload_counts_include_unadopted_but_exclude_returned_and_withdrawn(tmp_path, monkeypatch):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    regular = make(tmp_path, minutes_ago=1)
    unadopted = make(tmp_path, minutes_ago=2, pushed=True)
    returned = make(tmp_path, minutes_ago=3)
    withdrawn = make(tmp_path, minutes_ago=4)
    yesterday = make(tmp_path, minutes_ago=30 * 60)
    works._update(unadopted, lambda row: row.update(not_adopted=True, grade={"level": "优"}))
    works.ask_recut(returned, {"employee_id": "MK-6600001", "role": "admin"}, tmp_path, "请重剪")
    works._update(returned, lambda row: row.update(grade={"level": "中"}))
    works._update(withdrawn, lambda row: row.update(withdrawn={"by": ME["employee_id"], "at": NOW}))

    result = page.profile(tmp_path, ME, ME["employee_id"], now=NOW, zone=ZONE)
    assert result["today"] == 2 and result["week"] == 3
    assert [day["count"] for day in result["days"]][-2:] == [1, 2]
    rows = {work["id"]: work for work in result["works"]}
    assert rows[regular.name]["counted_upload"] is True
    assert rows[yesterday.name]["counted_upload"] is True
    assert rows[unadopted.name]["counted_upload"] is True and rows[unadopted.name]["not_adopted"] is True
    assert rows[returned.name]["counted_upload"] is False and rows[returned.name]["recut"]["asked"] is True
    assert withdrawn.name not in rows
    assert sum(grade["count"] for grade in result["grades"]) == 0


def test_nobody_yet_is_all_zero(tmp_path):
    out = page.profile(tmp_path, ME, ME["employee_id"], now=NOW, zone=ZONE)
    assert (out["today"], out["week"], out["shared"], out["works"], out["last_minutes_ago"]) == (0, 0, 0, [], None)
    assert len(out["days"]) == 7


NAMES = {"MK-6612333": "小陈", "MK-6600001": "老王"}.get


def test_names_replace_codes_everywhere_and_fall_back_to_mask(tmp_path):
    mine, other = make(tmp_path, minutes_ago=5), make(tmp_path, OTHER, minutes_ago=6)
    works._update(mine, lambda r: r.update(shares=[{"by": "MK-6600001", "platform": "抖音"}]))
    names = lambda code: NAMES(code, "")
    out = page.profile(tmp_path, OTHER, ME["employee_id"], now=NOW, zone=ZONE, names=names)
    assert out["uploader"] == "小陈"
    assert out["works"][0]["uploader"] == "小陈" and out["works"][0]["shares"][0]["by"] == "老王"
    assert "6612333" not in json.dumps(out, ensure_ascii=False)
    listed = works.listing(tmp_path, ME, now=NOW, zone=ZONE, names=names)["works"]
    assert [w["uploader"] for w in listed] == ["小陈", "MK-66***47"]          # 没起名字的还是打码工号
    assert page.profile(tmp_path, ME, OTHER["employee_id"], now=NOW, zone=ZONE, names=names)["uploader"] == "MK-66***47"
