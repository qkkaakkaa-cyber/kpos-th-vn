"""Real ledger/queue integration: charging, refunds, concurrency and trial cutoff."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
from zoneinfo import ZoneInfo
import json
import pytest
from app.models import const
from app.models.schema import VideoParams, MaterialInfo
from app.services import mobile_generation_points as generation, mobile_works_pay as pay, news_jobs

OWNER = "MK-6612333"
ZONE = ZoneInfo("Asia/Bangkok")
NOW = datetime(2026, 11, 19, 9, tzinfo=ZONE).timestamp()

@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setenv("KPOS_POINTS_START_AT", "2026-11-19T00:00:00+07:00")
    return tmp_path

def folder(root):
    result = root / str(uuid4()); result.mkdir()
    (result / "news-owner").write_text(OWNER)
    return result

def summary(root, **kwargs):
    return pay.summary(root, OWNER, sync=False, now=NOW, zone=ZONE, **kwargs)

@pytest.mark.parametrize("settings,expected", [({},1), ({"news_deep":True},2),
    ({"news_deep":True,"news_deep_kind":"brief"},1), ({"news_manual_upload":True},0),
    ({"news_subtitle_only":True},0), ({"news_finished_work":True},0),
    ({"news_manual_upload":True,"video_materials":[MaterialInfo(provider="local",source_info={"oneclick":True})]},1)])
def test_cost_and_negative_balance_without_blocking(ledger, settings, expected):
    generation.charge(folder(ledger), OWNER, SimpleNamespace(video_subject="测试",**settings), now=NOW)
    result=summary(ledger)
    assert result["balance"] == -expected and result["spent_total"] == expected
    assert result["today"]["count"] == 0 and result["earned_total"] == 0
    assert sum(row["delta"] for row in result["generation_events"]) == -expected


def test_concurrent_duplicates_charge_and_refund_once(ledger):
    work=folder(ledger); params=VideoParams(video_subject="测试")
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(lambda _:generation.charge(work,OWNER,params,now=NOW),range(12)))
    assert summary(ledger)["balance"] == -1
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(lambda _:generation.settle(work,{"state":const.TASK_STATE_FAILED},now=NOW+1),range(12)))
    result=summary(ledger)
    assert result["balance"] == 0 and result["spent_total"] == 0
    assert sorted(row["delta"] for row in result["generation_events"]) == [-1,1]
    generation.charge(work,OWNER,params,now=NOW+2)
    assert len(summary(ledger)["generation_events"]) == 2


def test_success_does_not_refund_and_cutoff_excludes_prior_generation(ledger):
    old=folder(ledger); current=folder(ledger);params=VideoParams(video_subject="深度",news_deep=True)
    generation.charge(old,OWNER,params,now=NOW-86400)
    generation.charge(current,OWNER,params,now=NOW)
    generation.settle(current,{"state":const.TASK_STATE_COMPLETE},now=NOW+1)
    result=summary(ledger)
    assert result["balance"] == -2 and result["generation_events_total"] == 1
    assert len(json.loads((ledger/pay.LEDGER).read_text())["staff"][OWNER]["generation"]) == 2


def test_failed_task_reconciles_a_missed_refund(ledger):
    work=folder(ledger)
    generation.charge(work,OWNER,VideoParams(video_subject="测试"),now=NOW)
    (work/"news-job-status.json").write_text(json.dumps({"state":const.TASK_STATE_FAILED,"cancelled":True}))
    result=summary(ledger)
    assert result["balance"] == 0
    assert {row["reason"] for row in result["generation_events"]} == {"自动剪辑扣分","取消生成退回"}
    assert len(summary(ledger)["generation_events"]) == 2


def test_refund_day_and_pagination_reconcile(ledger):
    work=folder(ledger)
    generation.charge(work,OWNER,VideoParams(video_subject="测试"),now=NOW)
    generation.settle(work,{"state":const.TASK_STATE_FAILED},now=NOW+86400)
    assert summary(ledger)["today"]["amount"] == -1
    tomorrow=pay.summary(ledger,OWNER,sync=False,now=NOW+86400,zone=ZONE)
    assert tomorrow["today"]["amount"] == 1 and tomorrow["balance"] == 0
    first=summary(ledger,limit=1);second=summary(ledger,limit=1,generation_offset=first["next_generation_offset"])
    assert first["next_generation_offset"] == 1 and second["next_generation_offset"] is None
    assert sum(row["delta"] for row in first["generation_events"]+second["generation_events"]) == 0


def test_other_workspace_and_no_owner_are_free(ledger,monkeypatch):
    work=folder(ledger);params=VideoParams(video_subject="测试")
    generation.charge(work,"",params,now=NOW)
    monkeypatch.setenv("KPOS_WORKSPACE","vn")
    generation.charge(work,OWNER,params,now=NOW)
    assert not (ledger/pay.LEDGER).exists()


@pytest.mark.parametrize("fail_queue",[False,True])
def test_actual_supervisor_submit_and_cancel_or_queue_failure_refund(ledger,monkeypatch,fail_queue):
    monkeypatch.setattr(news_jobs.utils,"task_dir",lambda identity:str(ledger/identity))
    queued=[]
    def add(*args):
        if fail_queue:raise RuntimeError("queue failed")
        queued.append(args)
    monkeypatch.setattr(news_jobs.webui_task,"_task_manager",SimpleNamespace(add_task=add))
    identity=str(uuid4());params=VideoParams(video_subject="测试")
    try:
        if fail_queue:
            with pytest.raises(RuntimeError):news_jobs.submit_generation(identity,params,OWNER)
        else:
            news_jobs.submit_generation(identity,params,OWNER)
            current=pay.summary(ledger,OWNER,sync=False)
            assert current["balance"] == -1
            assert news_jobs.cancel_generation(identity,OWNER)
        current=pay.summary(ledger,OWNER,sync=False)
        assert current["balance"] == 0 and len(current["generation_events"]) == 2
    finally:news_jobs._jobs.pop(identity,None)


def test_work_earnings_less_generation_cost_and_rejection(ledger):
    from test.services.test_mobile_works_pay import make, book, ME
    uploaded=datetime(2026,11,19,9,tzinfo=ZONE)
    work=make(ledger,uploaded=uploaded)
    book(work,uploaded,(uploaded-timedelta(hours=1),'Sanook'))
    generation.charge(folder(ledger),OWNER,VideoParams(video_subject='深度',news_deep=True),now=NOW)
    result=summary(ledger)
    assert (result['earned_total'],result['spent_total'],result['balance']) == (17,2,15)
    assert result['stats']['submitted'] == 1 and len(result['works']) == 1
    from app.services import mobile_works as works
    works._update(work,lambda value:value.update(not_adopted=True))
    pay.record(work,now=NOW,zone=ZONE)
    result=summary(ledger)
    assert result['balance'] == -2 and result['stats']['rejected'] == 1


def test_actual_retry_reuses_attempt_and_has_only_one_net_charge(ledger,monkeypatch):
    from app.services import news_retry
    monkeypatch.setattr(news_jobs.utils,'task_dir',lambda identity:str(ledger/identity))
    monkeypatch.setattr(news_retry.utils,'storage_dir',lambda *args:str(ledger))
    monkeypatch.setattr(news_jobs.webui_task,'_task_manager',SimpleNamespace(add_task=lambda *args:None))
    original=str(uuid4());new=None
    try:
        news_jobs.submit_generation(original,VideoParams(video_subject='测试',news_source_url='https://thais.com/news-1/'),OWNER)
        news_jobs._save(original,{'state':const.TASK_STATE_FAILED})
        key=str(uuid4());new=news_retry.retry_generation(original,OWNER,key)
        assert news_retry.retry_generation(original,OWNER,key) == new
        result=pay.summary(ledger,OWNER,sync=False)
        assert result['balance'] == -1 and result['spent_total'] == 1
        assert len(result['generation_events']) == 3
    finally:
        for identity in (original,new):
            if identity:news_jobs._jobs.pop(identity,None)
