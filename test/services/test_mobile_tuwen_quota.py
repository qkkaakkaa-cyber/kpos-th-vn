from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
import json
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.services import mobile_tuwen as tuwen, mobile_tuwen_quota as quota

OWNER = {"employee_id": "MK-6612333", "role": "editor"}
NOW = datetime(2026, 11, 21, 23, 59, tzinfo=ZoneInfo("Asia/Bangkok")).timestamp()
URL = "https://thais.com/news-123456/"


class Workers:
    def __init__(self): self.tasks = []
    def submit(self, work): self.tasks.append(work)
    def run(self): self.tasks.pop(0)()


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(tuwen, "_record_root", lambda: tmp_path)
    monkeypatch.setattr(quota, "SITE_HOST", "thais.com")
    monkeypatch.setattr(quota.mobile_works, "can_share", lambda user, _: user.get("allowed", False))
    monkeypatch.setattr(quota.api, "_tasks_root", lambda: tmp_path)
    monkeypatch.setattr(tuwen.news, "validate_news_source_url", lambda url, **_: url)
    monkeypatch.setattr(tuwen.news, "news_source_mode", lambda _: "own")
    monkeypatch.setattr(tuwen.time, "time", lambda: NOW)
    monkeypatch.setattr(tuwen, "_jobs", {})
    workers = Workers()
    monkeypatch.setattr(tuwen, "_workers", workers)
    return workers


def start(record=None, work=None, user=None):
    return tuwen._start("copy", URL, "platform", OWNER["employee_id"],
                        work or (lambda *_: {"title": "稿件", "body": "正文"}),
                        record=record or str(uuid4()), quota_user=user or OWNER)


def test_three_results_then_daily_message_without_queue_polling(setup, monkeypatch):
    async def user(_): return OWNER
    monkeypatch.setattr(tuwen.api, "_user", user)
    for _ in range(3):
        assert start()["state"] == "running"
        setup.run()
    with TestClient(Starlette(routes=tuwen.routes)) as client:
        reply = client.get(tuwen.api.PREFIX + "/tuwen/copy", params={"url": URL, "record_id": str(uuid4())})
    assert reply.status_code == 403 and "已达3篇" in reply.text
    assert not setup.tasks


def test_polling_and_restored_saved_results_do_not_charge_again(setup):
    record = str(uuid4())
    start(record)
    for _ in range(5): assert start(record)["state"] == "running"
    assert len(setup.tasks) == 1
    setup.run()
    tuwen._jobs.clear()  # Process restart: result and allowance survive in SQLite.
    assert start(record)["state"] == "done" and not setup.tasks
    with closing(quota._db()) as db:
        assert db.execute("SELECT COUNT(*) FROM copy_generation_quota").fetchone()[0] == 1
    for _ in range(2): start(); setup.run()
    with pytest.raises(quota.api.ApiError, match="已达3篇"): start()


def test_failed_generation_refunds_and_retry_can_succeed(setup):
    def fail(*_): raise tuwen.news.NewsImportError("source unavailable")
    for _ in range(4): start(work=fail); setup.run()
    for _ in range(3): start(); setup.run()
    with pytest.raises(quota.api.ApiError, match="已达3篇"): start()


def test_reserved_jobs_are_counted_atomically_across_connections(setup):
    # Initialize schema before racing independent SQLite transactions.
    quota._db().close()
    def attempt(index):
        try: return quota.reserve(OWNER, str(uuid4()), str(index), NOW)
        except quota.api.ApiError: return None
    with ThreadPoolExecutor(max_workers=8) as pool:
        tickets = list(pool.map(attempt, range(8)))
    assert sum(t is not None for t in tickets) == 3


def test_reset_at_thailand_midnight_and_permissions_are_checked_each_time(setup):
    for index in range(3): quota.reserve(OWNER, str(uuid4()), str(index), NOW)
    privileged = {**OWNER, "allowed": True}
    for _ in range(7): assert quota.reserve(privileged, str(uuid4()), "privileged", NOW) is None
    with pytest.raises(quota.api.ApiError): quota.reserve(OWNER, str(uuid4()), "ordinary", NOW)
    assert quota.reserve(OWNER, str(uuid4()), "tomorrow", NOW + 61)
    other = {**OWNER, "employee_id": "MK-6612347"}
    assert quota.reserve(other, str(uuid4()), "other", NOW)


def test_already_generated_results_today_are_included(setup):
    for index in range(3):
        signature = json.dumps(["copy", URL + str(index), "platform"])
        tuwen._save_job(OWNER["employee_id"], str(uuid4()), signature,
                        {"state": "done", "elapsed": 10, "result": {}}, NOW - 20)
    with pytest.raises(quota.api.ApiError): quota.reserve(OWNER, str(uuid4()), "new", NOW)


def test_pending_record_can_resume_without_double_reserving(setup):
    record = str(uuid4())
    ticket = quota.reserve(OWNER, record, "original", NOW)
    assert quota.reserve(OWNER, record, "original", NOW) == ticket
    with pytest.raises(quota.api.ApiError, match="不一致"):
        quota.reserve(OWNER, record, "changed", NOW)
    quota.finish(ticket, success=True)
    quota.finish(ticket, success=False)  # A late failed duplicate cannot refund success.
    with closing(quota._db()) as db:
        assert db.execute("SELECT state FROM copy_generation_quota").fetchone()[0] == "done"


def test_worker_launch_failure_does_not_consume_allowance(setup, monkeypatch):
    def failed(_): raise RuntimeError("executor unavailable")
    monkeypatch.setattr(setup, "submit", failed)
    with pytest.raises(RuntimeError): start()
    with closing(quota._db()) as db:
        assert db.execute("SELECT COUNT(*) FROM copy_generation_quota").fetchone()[0] == 0
