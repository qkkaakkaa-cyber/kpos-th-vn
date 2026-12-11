"""作品积分：评分定积分、早上加分、下午不加、疑似旧闻转人工、不采纳不算、每天 20 个、累计；提现试行期关闭。"""
from concurrent.futures import ThreadPoolExecutor
import json
import shutil
from datetime import datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from app.services import mobile_works as works
from app.services import mobile_works_pay as pay

ZONE = ZoneInfo("Asia/Bangkok")
ME = {"employee_id": "MK-6612333", "role": "editor"}
OTHER = {"employee_id": "MK-6612347", "role": "editor"}
ADMIN = {"employee_id": "MK-6600001", "role": "admin"}
PLAN = {"terms": ["普吉岛", "暴雨积水"], "thai": [], "event_date": ""}


def at(hour, minute=0, day=15):
    return datetime(2026, 11, day, hour, minute, tzinfo=ZONE)


def make(root, owner=ME, *, uploaded=None, score=85, level=None, seconds=58, pushed=False):
    uploaded = uploaded or at(9)
    folder = root / str(uuid4())
    folder.mkdir()
    (folder / "news-owner").write_text(owner["employee_id"])
    (folder / "news-job-request.json").write_text(json.dumps({"video_subject": "标题", "news_finished_work": True}))
    (folder / "final-1.mp4").write_bytes(b"0" * 10)
    works.register(folder, now=uploaded.timestamp())
    grade = {"level": level or ""} if score is None else {"level": works.level_for(score), "score": score}
    works._update(folder, lambda r: r.update(seconds=seconds, grade=grade, **({"pushed": True} if pushed else {})))
    return folder


def reader(*reports):
    return lambda fn, plan: ({"event_id": 1, "event_title": "普吉岛暴雨积水", "reports": list(reports)}, None)


def book(folder, uploaded, *reports, plan=PLAN):
    return pay.record(folder, plan=plan, now=uploaded.timestamp() + 600, zone=ZONE, read=reader(*reports))


@pytest.mark.parametrize("score,seconds,price,key", [(92, 58, 15, "good"), (80, 58, 15, "good"), (79, 58, 10, "fair"),
                                                     (60, 58, 10, "fair"), (59, 58, 5, "plain"), (85, 120, 18, "deep"),
                                                     (85, 119.9, 15, "good"), (70, 200, 10, "fair")])
def test_price_follows_score_and_two_minutes(tmp_path, score, seconds, price, key):
    entry = pay.record(make(tmp_path, score=score, seconds=seconds), now=at(9, 10).timestamp(), zone=ZONE)
    assert (entry["amount"], entry["tier"], entry["base"]) == (price, key, price)


def test_no_grade_yet_is_not_booked_and_old_work_without_score_uses_level(tmp_path):
    waiting = make(tmp_path, score=None, level="")
    works._update(waiting, lambda r: r.update(grade={}))
    assert pay.record(waiting, now=at(9, 10).timestamp(), zone=ZONE) is None
    assert pay.record(make(tmp_path, score=None, level="优"), now=at(9, 10).timestamp(), zone=ZONE)["amount"] == 15


def test_morning_same_day_news_adds_two(tmp_path):
    entry = book(make(tmp_path, uploaded=at(9)), at(9), (at(7, 30), "Sanook"))
    assert (entry["amount"], entry["fresh"]["kind"], entry["fresh"]["bonus"], entry["fresh"]["outlet"]) == (17, "morning", 2, "Sanook")


def test_morning_but_yesterdays_news_adds_nothing(tmp_path):
    entry = book(make(tmp_path, uploaded=at(9)), at(9), (at(20, day=14), "Thairath"))
    assert (entry["amount"], entry["fresh"]["kind"]) == (15, "normal")


def test_afternoon_adds_nothing_even_within_two_hours(tmp_path):
    fast = book(make(tmp_path, uploaded=at(15)), at(15), (at(13, 30), "Khaosod"))
    slow = book(make(tmp_path, uploaded=at(15)), at(15), (at(12, 30), "Khaosod"))
    assert (fast["amount"], fast["fresh"]["kind"]) == (15, "normal")
    assert (slow["amount"], slow["fresh"]["kind"]) == (15, "normal")
    future = book(make(tmp_path, uploaded=at(15)), at(15), (at(15, 30), "Khaosod"))
    assert (future["amount"], future["fresh"]["kind"]) == (15, "normal")


def test_evening_adds_nothing_even_when_fast(tmp_path):
    entry = book(make(tmp_path, uploaded=at(19)), at(19), (at(18, 30), "Matichon"))
    assert (entry["amount"], entry["fresh"]["kind"]) == (15, "normal")


def test_first_report_of_the_day_is_the_clock_for_two_hours(tmp_path):
    entry = book(make(tmp_path, uploaded=at(15)), at(15), (at(10), "A"), (at(14, 30), "B"))
    assert entry["fresh"]["kind"] == "normal" and entry["fresh"]["outlet"] == "A"


def test_suspected_old_news_waits_for_a_person_instead_of_becoming_zero(tmp_path):
    folder = make(tmp_path, uploaded=at(9))
    entry = book(folder, at(9), (at(8, day=12), "Sanook"))
    assert (entry["amount"], entry["tier"], entry["fresh"]["kind"], entry["base"]) == (0, "review", "old", 15)
    mine = pay.summary(tmp_path, ME["employee_id"], now=at(20).timestamp(), zone=ZONE)
    assert [r["id"] for r in mine["review"]] == [folder.name] and mine["earned_total"] == 0
    waiting = pay.overview(tmp_path)["review"]
    assert [(r["id"], r["outlet"], r["base"]) for r in waiting] == [(folder.name, "Sanook", 15)]
    assert pay.set_fresh(tmp_path, ADMIN, folder.name, "normal")["amount"] == 15          # 人工看了：成立
    assert pay.overview(tmp_path)["review"] == []


def test_old_event_with_a_new_report_today_is_not_old(tmp_path):
    entry = book(make(tmp_path, uploaded=at(9)), at(9), (at(8, day=10), "Sanook"), (at(8), "Sanook"))
    assert (entry["amount"], entry["fresh"]["kind"]) == (17, "morning")


def test_brain_no_match_or_too_few_terms_pays_base_only(tmp_path):
    folder = make(tmp_path, uploaded=at(9))
    none = pay.record(folder, plan=PLAN, now=at(9, 10).timestamp(), zone=ZONE, read=lambda fn, plan: (None, None))
    assert (none["amount"], none["fresh"]["kind"]) == (15, "unknown")
    few = pay.record(make(tmp_path, uploaded=at(9)), plan={"terms": ["普吉岛"]}, now=at(9, 10).timestamp(), zone=ZONE,
                     read=reader((at(8), "x")))
    assert few["fresh"]["kind"] == "unknown"
    broken = pay.record(make(tmp_path, uploaded=at(9)), plan=PLAN, now=at(9, 10).timestamp(), zone=ZONE,
                        read=lambda fn, plan: (_ for _ in ()).throw(RuntimeError("down")))
    assert (broken["amount"], broken["fresh"]["kind"]) == (15, "unknown")


def test_not_adopted_is_zero_and_comes_back(tmp_path):
    folder = make(tmp_path, uploaded=at(9))
    book(folder, at(9), (at(8), "Sanook"))
    works._update(folder, lambda r: r.update(not_adopted=True))
    gone = pay.record(folder, now=at(10).timestamp(), zone=ZONE)
    assert (gone["amount"], gone["tier"]) == (0, "not_adopted")
    works._update(folder, lambda r: r.update(not_adopted=False))
    back = pay.record(folder, now=at(11).timestamp(), zone=ZONE)
    assert (back["amount"], back["tier"], back["fresh"]["kind"]) == (17, "good", "morning")       # 新旧沿用上次核对的


def test_admin_level_edit_beats_score(tmp_path):
    folder = make(tmp_path, score=85, seconds=120)
    works._update(folder, lambda r: r["grade"].update(level="一般", by="MK-6600001"))
    assert pay.record(folder, now=at(10).timestamp(), zone=ZONE)["amount"] == 5
    works._update(folder, lambda r: r["grade"].update(level="优"))
    assert pay.record(folder, now=at(10).timestamp(), zone=ZONE)["amount"] == 15


def test_admin_can_correct_freshness_and_it_sticks(tmp_path):
    folder = make(tmp_path, uploaded=at(9))
    book(folder, at(9), (at(8, day=12), "Sanook"))                            # 系统判成旧闻
    fixed = pay.set_fresh(tmp_path, ADMIN, folder.name, "normal")
    assert (fixed["amount"], fixed["tier"]) == (15, "good")
    again = book(folder, at(9), (at(8, day=12), "Sanook"))                    # 重新审核也不覆盖管理员的判断
    assert (again["amount"], again["fresh"]["kind"]) == (15, "normal")
    confirmed = pay.set_fresh(tmp_path, ADMIN, folder.name, "old")
    assert (confirmed["amount"], confirmed["tier"]) == (0, "old")                 # 人确认是旧闻才是 0
    with pytest.raises(pay.PayError):
        pay.set_fresh(tmp_path, ADMIN, "missing", "normal")


def test_summary_accumulates_and_survives_deleted_works(tmp_path):
    first, second = make(tmp_path, uploaded=at(9)), make(tmp_path, uploaded=at(15), score=70)
    make(tmp_path, OTHER, uploaded=at(9))
    book(first, at(9), (at(8), "Sanook"))
    book(second, at(15), (at(14), "Sanook"))
    out = pay.summary(tmp_path, ME["employee_id"], now=at(20).timestamp(), zone=ZONE)
    assert (out["available"], out["earned_total"], out["today"]["count"], out["today"]["amount"]) == (27, 27, 2, 27)
    assert out["month"]["bonus"] == 2 and out["today"]["left"] == 18
    assert {t["tier"]: t["count"] for t in out["month"]["tiers"]}["good"] == 1
    assert [w["amount"] for w in out["works"]] == [10, 17]
    shutil.rmtree(first)
    later = pay.summary(tmp_path, ME["employee_id"], now=at(20).timestamp(), zone=ZONE)
    assert later["earned_total"] == 27                                          # 作品过期删了，钱还在
    assert "MK-6612333" not in json.dumps(later, ensure_ascii=False)
    other = pay.summary(tmp_path, OTHER["employee_id"], now=at(20).timestamp(), zone=ZONE)
    assert other["earned_total"] == 15 and len(other["works"]) == 1             # 打开时补入账


def test_withdrawal_is_closed_during_the_trial(tmp_path):
    book(make(tmp_path, uploaded=at(9)), at(9), (at(8), "Sanook"))
    with pytest.raises(pay.PayError) as error:
        pay.withdraw(tmp_path, ME["employee_id"], 10)
    assert error.value.status == 409 and pay.WITHDRAW_OPEN is False
    out = pay.summary(tmp_path, ME["employee_id"], now=at(20).timestamp(), zone=ZONE)
    assert (out["unit"], out["withdraw_open"], out["earned_total"]) == ("积分", False, 17)


def test_withdraw_request_paid_and_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(pay, "WITHDRAW_OPEN", True)
    book(make(tmp_path, uploaded=at(9)), at(9), (at(8), "Sanook"))             # 17 元
    me = ME["employee_id"]
    with pytest.raises(pay.PayError):
        pay.withdraw(tmp_path, me, 18)
    for bad in (0, -5, 1.5, "10", True, None):
        with pytest.raises(pay.PayError):
            pay.withdraw(tmp_path, me, bad)
    ask = pay.withdraw(tmp_path, me, 10)
    assert pay.summary(tmp_path, me, now=at(20).timestamp(), zone=ZONE)["available"] == 7
    with pytest.raises(pay.PayError):
        pay.withdraw(tmp_path, me, 5)                                          # 上一笔没处理完
    assert pay.settle(tmp_path, ADMIN, ask["id"], "reject")["state"] == "rejected"
    assert pay.summary(tmp_path, me, now=at(20).timestamp(), zone=ZONE)["available"] == 17
    again = pay.withdraw(tmp_path, me, 17)
    assert pay.settle(tmp_path, ADMIN, again["id"], "paid")["state"] == "paid"
    done = pay.summary(tmp_path, me, now=at(20).timestamp(), zone=ZONE)
    assert (done["available"], done["paid_total"], done["earned_total"]) == (0, 17, 17)
    with pytest.raises(pay.PayError):
        pay.settle(tmp_path, ADMIN, again["id"], "paid")                       # 不能处理两次
    with pytest.raises(pay.PayError):
        pay.settle(tmp_path, ADMIN, "nope", "paid")


def test_admin_overview_shows_names_not_codes(tmp_path, monkeypatch):
    monkeypatch.setattr(pay, "WITHDRAW_OPEN", True)
    book(make(tmp_path, uploaded=at(9)), at(9), (at(8), "Sanook"))
    pay.record(make(tmp_path, OTHER, uploaded=at(9)), now=at(10).timestamp(), zone=ZONE)
    pay.withdraw(tmp_path, ME["employee_id"], 10)
    out = pay.overview(tmp_path, lambda code: {"MK-6612333": "小陈"}.get(code, ""))
    assert [(p["name"], p["balance"], len(p["pending"])) for p in out["staff"]] == [("小陈", 7, 1), ("MK-66***47", 15, 0)]
    assert out["pending_total"] == 10 and "6612333" not in json.dumps(out, ensure_ascii=False)


def test_twenty_a_day(tmp_path):
    for index in range(20):
        make(tmp_path, uploaded=at(9, index))
    make(tmp_path, uploaded=at(9, day=14))                                      # 昨天的不算
    make(tmp_path, OTHER, uploaded=at(9))
    assert pay.today_count(tmp_path, ME["employee_id"], now=at(12).timestamp(), zone=ZONE) == 20
    with pytest.raises(pay.PayError) as error:
        pay.check_daily_limit(tmp_path, ME["employee_id"], now=at(12).timestamp(), zone=ZONE)
    assert error.value.status == 429
    pay.check_daily_limit(tmp_path, OTHER["employee_id"], now=at(12).timestamp(), zone=ZONE)
    pay.check_daily_limit(tmp_path, ME["employee_id"], now=at(1, day=16).timestamp(), zone=ZONE)   # 第二天又可以交


def test_parallel_submissions_share_quota_and_retry_does_not_consume_slot(tmp_path):
    now = at(12).timestamp()
    owner = ME["employee_id"]
    for minute in range(19):
        make(tmp_path, uploaded=at(9, minute))

    def submit(folder, *, pushed):
        try:
            with pay.submission(folder, owner, now=now, zone=ZONE):
                if not folder.exists():
                    folder.mkdir()
                    (folder / "news-owner").write_text(owner)
                    (folder / "final-1.mp4").write_bytes(b"video")
                    if pushed:
                        works.push(folder, ME, "内部推送", now=now)
                    else:
                        (folder / "news-job-request.json").write_text('{"news_finished_work": true}')
                        works.register(folder, now=now)
            return 201
        except pay.PayError as exc:
            return exc.status

    first, second = (tmp_path / str(uuid4()) for _ in range(2))
    with ThreadPoolExecutor(max_workers=2) as pool:
        upload = pool.submit(submit, first, pushed=False)
        push = pool.submit(submit, second, pushed=True)
        assert sorted([upload.result(), push.result()]) == [201, 429]
    completed = first if first.exists() else second
    assert submit(completed, pushed=completed == second) == 201
    shutil.rmtree(completed)
    assert submit(tmp_path / str(uuid4()), pushed=False) == 429
    assert pay.today_count(tmp_path, owner, now=now, zone=ZONE) == 20
    assert pay.today_count(tmp_path, owner, now=at(1, day=16).timestamp(), zone=ZONE) == 0


def test_points_routes_hide_staff_codes_and_require_admin_for_review(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from starlette.applications import Starlette
    from starlette.testclient import TestClient
    from app.services import mobile_api as api

    uploaded = datetime.now(ZONE)
    folder = make(tmp_path, uploaded=uploaded)
    book(folder, uploaded, (uploaded - timedelta(days=3), "Sanook"))
    users = {"editor": ME, "other": OTHER, "admin": ADMIN}

    async def authenticate(request):
        user = users.get(request.headers.get("x-test-actor"))
        if not user:
            raise api.ApiError("请登录。", 401)
        return user

    monkeypatch.setattr(api, "_user", authenticate)
    monkeypatch.setattr(api, "_tasks_root", lambda: tmp_path)
    monkeypatch.setattr(api, "_store", lambda: SimpleNamespace(get_user=lambda _: None))
    path = api.PREFIX + "/works/pay"
    decision = f"{path}/works/{folder.name}/fresh"
    editor = {"x-test-actor": "editor"}
    admin = {"x-test-actor": "admin"}
    with TestClient(Starlette(routes=api.routes)) as client:
        assert client.get(path).status_code == 401
        assert client.get(path + "/admin", headers=editor).status_code == 403
        assert client.put(decision, headers=editor, json={"kind": "old"}).status_code == 403
        mine = client.get(path, headers=editor).json()
        assert mine["today"]["count"] == 1
        assert mine["review"][0]["tier"] == "review"
        assert client.get(path, headers={"x-test-actor": "other"}).json()["works"] == []
        overview = client.get(path + "/admin", headers=admin).json()
        assert overview["review"][0]["outlet"] == "Sanook"
        assert ME["employee_id"] not in json.dumps(overview)
        assert client.post(path + "/withdrawals", headers=editor, json={"amount": 5}).status_code == 409
        assert client.put(path + "/withdrawals/test", headers=admin, json={"action": "paid"}).status_code == 409
        response = client.put(decision, headers=admin, json={"kind": "normal"})
        assert response.status_code == 200 and response.json()["amount"] == 15
        assert ADMIN["employee_id"] not in response.text
        detail = client.get(api.PREFIX + "/works/" + folder.name, headers=editor).json()
        assert (detail["grade"]["score"], detail["points"]["amount"]) == (85, 15)
        assert client.get(path, headers=editor).json()["review"] == []


def test_processing_books_the_work_and_long_videos_keep_length_points(tmp_path):
    folder = make(tmp_path, uploaded=at(9), score=None, level="")
    works._update(folder, lambda r: r.update(grade={}))
    checks = {key: {"state": "pass", "note": ""} for key, _ in works.RULES}
    works.process(folder, probe=lambda _: {"width": 1080, "height": 1920, "duration": 150.0},
                  frames=lambda *_: (["x"], [1.0]), speech=lambda *_: "口播",
                  judge=lambda *_: {"title": "普吉岛暴雨多路积水道路封闭", "grade": "中", "checks": checks,
                                    "scores": {"scene": 22, "quality": 20, "logic": 18}},
                  cover=lambda f, r: None, settings={})
    ledger = works._read(tmp_path / pay.LEDGER)
    entry = ledger["staff"]["MK-6612333"]["works"][folder.name]
    assert (entry["score"], entry["tier"], entry["base"]) == (85, "deep", 18)   # 150 秒时长拿满 25 分


def test_trial_starts_at_bangkok_midnight_and_preserves_old_ledger(tmp_path, monkeypatch):
    old = make(tmp_path, uploaded=at(23, 59, day=18))
    book(old, at(23, 59, day=18))
    monkeypatch.setenv('KPOS_WORKSPACE', 'th')
    monkeypatch.setenv('KPOS_POINTS_START_AT', '2026-11-19T00:00:00+07:00')
    midnight = make(tmp_path, uploaded=at(0, day=19), score=90, seconds=121)
    book(midnight, at(0, day=19), (at(0, day=19), '原有新闻大脑'))
    assert pay.record(old, now=at(1, day=19).timestamp(), zone=ZONE) is None
    summary = pay.summary(tmp_path, ME['employee_id'], now=at(1, day=19).timestamp(), zone=ZONE)
    assert summary['earned_total'] == 20
    assert [row['id'] for row in summary['works']] == [midnight.name]
    assert summary['stats']['submitted'] == 1
    assert summary['period_start'] == '2026-11-19T00:00:00+07:00'
    assert old.name in works._read(tmp_path / pay.LEDGER)['staff'][ME['employee_id']]['works']
    # Sharing to multiple platforms changes publication count, never points.
    works._update(midnight, lambda r: r.update(shares=[{'platform': 'Facebook'}, {'platform': 'TikTok'}]))
    again = pay.summary(tmp_path, ME['employee_id'], now=at(1, day=19).timestamp(), zone=ZONE)
    assert again['earned_total'] == 20 and again['stats']['published'] == 1
    assert len(again['works'][0]['events']) == 1


def test_point_changes_have_deltas_and_rejection_rate_excludes_automatic_block(tmp_path):
    a = make(tmp_path, uploaded=at(9), score=85)
    b = make(tmp_path, uploaded=at(10), score=65)
    c = make(tmp_path, uploaded=at(11), score=None)
    works._update(c, lambda r: r.update(review={'state': 'checking'}, grade={}))
    book(a, at(9), (at(8), '来源'))
    book(b, at(10), (at(8), '来源'))
    works._update(a, lambda r: r.update(not_adopted=True))
    works._update(b, lambda r: r.update(review={'state': 'block'}))
    out = pay.summary(tmp_path, ME['employee_id'], now=at(12).timestamp(), zone=ZONE)
    assert out['stats'] == {'submitted': 3, 'published': 0, 'score_total': 150,
        'score_avg': 75.0, 'scored': 2, 'rejected': 1, 'rejection_rate': 33.3, 'pending': 1, 'blocked': 1}
    row = next(row for row in out['works'] if row['id'] == a.name)
    assert [event['delta'] for event in row['events']] == [17, -17]
    assert row['amount'] == 0 and row['booked_at'] < row['updated_at']
    pay.summary(tmp_path, ME['employee_id'], now=at(13).timestamp(), zone=ZONE)
    assert len(pay.details(a)['events']) == 2


def test_all_ledger_pages_reconcile_with_points_total_and_survive_expiry(tmp_path):
    for hour in (9, 10, 11):
        book(make(tmp_path, uploaded=at(hour)), at(hour))
    first = pay.summary(tmp_path, ME['employee_id'], now=at(12).timestamp(), zone=ZONE, limit=2)
    second = pay.summary(tmp_path, ME['employee_id'], now=at(12).timestamp(), zone=ZONE, offset=first['next_offset'], limit=2)
    assert first['works_total'] == 3 and second['next_offset'] is None
    rows = first['works'] + second['works']
    assert len({row['id'] for row in rows}) == 3
    assert sum(row['amount'] for row in rows) == first['earned_total'] == 45
    for folder in list(works._recent_folders(tmp_path, at(12).timestamp())):
        shutil.rmtree(folder)
    later = pay.summary(tmp_path, ME['employee_id'], now=at(12).timestamp(), zone=ZONE)
    assert later['earned_total'] == 45 and later['stats']['submitted'] == 3


@pytest.mark.parametrize('hour,minute,expected', [(11,59,17),(12,0,15),(17,59,15),(18,0,15)])
def test_noon_bonus_boundary(tmp_path, hour, minute, expected):
    uploaded = at(hour,minute)
    entry = book(make(tmp_path, uploaded=uploaded),uploaded,(at(8),'Sanook'))
    assert entry['amount'] == expected


def test_manual_decision_cannot_add_afternoon_bonus(tmp_path):
    folder = make(tmp_path,uploaded=at(15))
    book(folder,at(15),(at(14),'Sanook'))
    for kind in ('fast','morning'):
        with pytest.raises(pay.PayError):pay.set_fresh(tmp_path,ADMIN,folder.name,kind)
    assert pay.details(folder)['amount'] == 15


def test_cached_afternoon_bonus_is_removed_with_audit(tmp_path):
    folder = make(tmp_path,uploaded=at(15))
    book(folder,at(15),(at(14),'Sanook'))
    def old_rule(ledger):
        entry=ledger['staff'][ME['employee_id']]['works'][folder.name]
        entry['fresh'].update(kind='fast',bonus=1)
        entry['amount']=16
    pay._change(tmp_path,old_rule)
    entry=pay.record(folder,now=at(16).timestamp(),zone=ZONE)
    assert entry['amount'] == 15 and entry['fresh']['bonus'] == 0
    assert entry['events'][-1]['delta'] == -1
