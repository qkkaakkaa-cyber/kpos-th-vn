import json
import time
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from app.services import mobile_weixiang as handoff
from app.services import mobile_works, news_military, weixiang_review


class ApiError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class Api:
    PREFIX = "/mobile/v1"
    ApiError = ApiError
    _endpoint = staticmethod(lambda function: function)

    def __init__(self, root):
        self.root = root

    def _tasks_root(self):
        return self.root

    def _task_folder(self, work):
        return self.root / work

    def _store(self):
        return SimpleNamespace(workspace="th")

    async def _user(self, request):
        if request.owner is None:
            raise ApiError("Login required", 401)
        return {"employee_id": request.owner, "role": "editor"}

    async def _json(self, request):
        return request.payload


class HandoffReceiptTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "tasks"
        def read(path):
            return json.loads(path.read_text()) if path.is_file() else {}
        works = self.works = SimpleNamespace(can_share=lambda *_: True, _read=read,
                                publication_block=lambda *_: "",
                                is_work=lambda p: p.is_dir(), _expires_at=lambda *_: time.time() + 10, WORK="work.json",
                                WorkError=mobile_works.WorkError, record_share=mobile_works.record_share,
                                _request=lambda _: {"video_subject": "测试作品"}, _review_state=mobile_works._review_state,
                                _update=mobile_works._update, is_automation_owner=lambda owner: owner == "bot",
                                _existing_cover=lambda p, _: (p / "cover.jpg") if (p / "cover.jpg").is_file() else None)
        self.endpoints = {route.endpoint.__name__: route.endpoint
                          for route in handoff.routes(Api(self.root), works)}
        self.job = str(uuid4())
        self.work = str(uuid4())
        self.folder = self.root / self.work
        self.folder.mkdir(parents=True)
        (self.folder / "work.json").write_text(json.dumps({
            "review": {"state": "pass", "items": {"violence": {"state": "pass"}}},
        }))
        self.video = self.folder / "final-1.mp4"
        self.video.write_bytes(b"video")
        descriptor, _ = handoff._descriptor(self.folder, works)
        delivered = patch.object(handoff, "_delivery_video", side_effect=lambda folder, *_: folder / "final-1.mp4")
        delivered.start()
        self.addCleanup(delivered.stop)
        with closing(handoff._connect(self.root)) as db, db:
            db.execute(
                """INSERT INTO outbox(id,owner,work,revision,descriptor,state,created)
                   VALUES (?,?,?,?,?,'waiting',?)""",
                (self.job, "receiver", self.work, "original",
                 json.dumps(descriptor), time.time()),
            )

    async def call_endpoint(self, name, *, owner="receiver", state=None, note="", lease=None,
                            work_id=None, categories=None, no_body=False, job_id=None, **fields):
        query = {"work_id": work_id} if name == "listing" and work_id else {}

        async def body():
            return b"" if no_body else b"{}"

        request = SimpleNamespace(owner=owner, query_params=query, path_params={"job_id": job_id or self.job, "work_id": work_id},
                                  body=body, payload={"state": state, "note": note, "categories": categories, **fields},
                                  headers={"x-weixiang-lease": lease})
        response = await self.endpoints[name](request)
        return json.loads(response.body) if hasattr(response, "body") else response

    async def test_history_is_private_and_keeps_distinct_video_channel_updates(self):
        with closing(handoff._connect(self.root)) as db, db:
            db.execute("UPDATE outbox SET owner=?, state='received' WHERE id=?", (handoff.HISTORY_OWNER, self.job))
            db.execute("INSERT INTO receive_receipts VALUES (?,?)", (self.job, time.time() - 60))
            other = str(uuid4())
            db.execute(
                "INSERT INTO outbox(id,owner,work,revision,descriptor,state,created) "
                "SELECT ?, 'another', work, revision, descriptor, state, created FROM outbox WHERE id=?",
                (other, self.job),
            )
        with self.assertRaises(ApiError) as error:
            await self.call_endpoint("history", owner="receiver")
        assert error.exception.status == 403
        for state, note in (("saved", "已保存草稿"), ("scheduled", "明天 10:00"), ("scheduled", "明天 10:00")):
            await self.call_endpoint("upload_status", owner=handoff.HISTORY_OWNER, state=state, note=note)
        page = await self.call_endpoint("history", owner=handoff.HISTORY_OWNER)
        assert [job["id"] for job in page["jobs"]] == [self.job]
        job = page["jobs"][0]
        assert job["upload_state"] == "scheduled"
        assert job["publication_recorded_at"] is None
        assert [event["stage"] for event in job["events"][:2]] == ["upload_scheduled", "upload_saved"]
        assert job["events"][0]["note"] == "明天 10:00"
        folder = self.root / self.work
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "work.json").write_text(json.dumps({"shares": [{
            "platform": "视频号", "at": "2099-01-01T12:00:00+07:00"
        }]}))
        registered = (await self.call_endpoint("history", owner=handoff.HISTORY_OWNER))["jobs"][0]
        assert registered["publication_recorded_at"] is not None
        assert registered["events"][0]["stage"] == "published_recorded"

    async def test_handoff_delivers_one_video_to_its_receiver(self):
        job = (await self.call_endpoint("claim"))["job"]
        assert job["video_path"] == f"/weixiang/jobs/{self.job}/video"
        assert job["video_bytes"] == self.video.stat().st_size
        assert "cover_path" not in job
        with self.assertRaises(ApiError) as wrong_owner:
            await self.call_endpoint("asset", owner="other", lease=job["lease"])
        assert wrong_owner.exception.status == 404
        with self.assertRaises(ApiError) as missing_lease:
            await self.call_endpoint("asset")
        assert missing_lease.exception.status == 409
        response = await self.call_endpoint("asset", lease=job["lease"])
        assert response.path == self.video and response.media_type == "video/mp4"
        self.video.write_bytes(b"updated video")
        with self.assertRaisesRegex(ApiError, "作品已更新"):
            await self.call_endpoint("asset", lease=job["lease"])
        await self.call_endpoint("result", state="received", lease=job["lease"])
        assert (await self.call_endpoint("claim"))["job"] is None
        with self.assertRaises(ApiError):
            await self.call_endpoint("asset")

    async def test_receipt_is_separate_from_upload_and_visible_after_a_reload(self):
        first = await self.call_endpoint("listing")
        assert first["receiver"]["state"] == "unseen"
        assert "服务器还没收到" in first["jobs"][0]["note"]
        assert (await self.call_endpoint("claim", owner="other"))["job"] is None
        assert (await self.call_endpoint("listing"))["receiver"]["state"] == "unseen"
        with self.assertRaises(ApiError):
            await self.call_endpoint("claim", owner=None)

        job = (await self.call_endpoint("claim"))["job"]
        assert "cover_path" not in job
        assert job["state"] == "receiving" and "等待下载完成回执" in job["note"]
        assert (await self.call_endpoint("claim"))["job"] is None
        with self.assertRaises(ApiError):
            await self.call_endpoint("result", state="received", lease="wrong")

        received = await self.call_endpoint("result", state="received", lease=job["lease"])
        assert received["state"] == "received" and received["upload_state"] is None
        assert received["received_at"] >= job["receiver"]["last_checked_at"]
        saved = await self.call_endpoint("upload_status", state="saved", note="草稿已保存")
        assert saved["upload_state"] == "saved" and "确认收到作品" in saved["upload_note"]
        assert "草稿已保存" in saved["upload_note"]
        assert (await self.call_endpoint("listing"))["jobs"][0]["received_at"] == received["received_at"]

    async def test_only_confirmed_xiaohongshu_receipt_marks_the_matching_work_published(self):
        canonical = "https://www.xiaohongshu.com/explore/674fcc875b862e0001177fcb"
        report = {"platform": "xiaohongshu", "state": "published", "permalink": canonical + "?xsec_token=discard"}
        with self.assertRaises(ApiError) as premature:
            await self.call_endpoint("publication_result", **report)
        assert premature.exception.status == 409
        job = (await self.call_endpoint("claim"))["job"]
        await self.call_endpoint("result", state="received", lease=job["lease"])
        await self.call_endpoint("upload_status", state="scheduled")
        assert (await self.call_endpoint("listing", work_id=self.work))["publications"] == []
        with self.assertRaises(ApiError) as other:
            await self.call_endpoint("publication_result", owner="other", **report)
        assert other.exception.status == 404
        with self.assertRaises(ApiError):
            await self.call_endpoint("publication_result", **{**report, "state": "submitted"})
        with self.assertRaises(ValueError):
            await self.call_endpoint("publication_result", **{**report, "permalink": "https://example.test/explore/674fcc875b862e0001177fcb"})
        path = self.folder / "work.json"
        path.write_text(json.dumps({"review": {"state": "pass"}, "shares": [{"platform": "TikTok"}]}))
        with patch.object(mobile_works, "can_share", return_value=True):
            accepted = await self.call_endpoint("publication_result", **report)
            assert await self.call_endpoint("publication_result", **report) == accepted
        published = (await self.call_endpoint("listing", work_id=self.work))["publications"]
        assert len(published) == 1 and published[0]["permalink"] == canonical
        shares = json.loads(path.read_text())["shares"]
        assert [entry["platform"] for entry in shares] == ["TikTok", "小红书"]
        assert (await self.call_endpoint("listing"))["jobs"][0]["upload_state"] == "scheduled"

    async def test_publication_code_alone_records_the_right_work_without_a_link(self):
        claimed = (await self.call_endpoint("claim"))["job"]
        assert claimed["publication_code"] == self.job
        assert claimed["title"] == "测试作品"
        await self.call_endpoint("result", state="received", lease=claimed["lease"])
        (self.folder / "work.json").write_text(json.dumps({"review": {"state": "pass"}}))
        with self.assertRaises(ApiError) as wrong_code:
            await self.call_endpoint("publication_result", no_body=True, job_id=str(uuid4()))
        assert wrong_code.exception.status == 404
        with patch.object(mobile_works, "can_share", return_value=True):
            accepted = await self.call_endpoint("publication_result", no_body=True, job_id=claimed["publication_code"])
            repeated = await self.call_endpoint("publication_result", no_body=True, job_id=claimed["publication_code"])
        assert accepted == repeated and accepted["method"] == "weixiang" and "permalink" not in accepted
        assert (await self.call_endpoint("listing", work_id=self.work))["publications"][0]["platform"] == "小红书"

    async def test_expired_claim_appears_waiting_and_can_be_claimed_again(self):
        first = (await self.call_endpoint("claim"))["job"]
        with closing(handoff._connect(self.root)) as db, db:
            db.execute("UPDATE outbox SET leased_until=?", (time.time() - 1,))
            db.execute("UPDATE receiver_activity SET checked=?", (time.time() - handoff._RECEIVER_FRESH - 1,))

        status = await self.call_endpoint("listing")
        assert status["receiver"]["state"] == "stale"
        assert status["jobs"][0]["state"] == "waiting"
        assert "上次领取超时" in status["jobs"][0]["note"]
        second = (await self.call_endpoint("claim"))["job"]
        assert first["lease"] != second["lease"]
        assert second["receiver"]["state"] == "recent"

    async def test_news_receiver_skips_military_until_it_opts_in(self):
        military_id = str(uuid4())
        folder = self.root / military_id
        folder.mkdir(parents=True)
        (folder / "news-owner").write_text(news_military.OWNER)
        (folder / "work.json").write_bytes((self.folder / "work.json").read_bytes())
        (folder / "final-1.mp4").write_bytes(b"military video")
        queued = await self.call_endpoint("enqueue", work_id=military_id)
        assert queued["category"] == "military"
        claimed = (await self.call_endpoint("claim"))["job"]
        assert claimed["id"] == self.job and claimed["state"] == "receiving"
        assert (await self.call_endpoint("claim"))["job"] is None
        opted_in = (await self.call_endpoint("claim", categories=["military"]))["job"]
        assert opted_in["id"] == queued["id"] and opted_in["state"] == "receiving"

    async def test_sensitive_subtitle_holds_existing_queue_and_requires_human_revision_approval(self):
        subtitles = self.folder / "subtitle.srt"
        subtitles.write_text("中国外交部发言人今天通报。")
        assert (await self.call_endpoint("claim"))["job"] is None
        [held] = (await self.call_endpoint("listing"))["jobs"]
        assert held["state"] == "review" and held["upload_state"] == "paused"
        assert "涉及中国政府或中国官员" in held["upload_note"]
        with self.assertRaisesRegex(ApiError, "待人工审核"):
            await self.call_endpoint("direct_video", work_id=self.work)
        record = self.works._read(self.folder / "work.json")
        _, revision = weixiang_review.pending(self.folder, record, self.works)
        with self.assertRaisesRegex(ApiError, "请由有发布权限的编辑"):
            await self.call_endpoint("approve", owner="bot", work_id=self.work, revision=revision, confirmed=True)
        with self.assertRaisesRegex(ApiError, "请先核对"):
            await self.call_endpoint("approve", work_id=self.work, revision=revision, confirmed=False)
        subtitles.write_text("中国驻泰大使出席活动。")
        with self.assertRaisesRegex(ApiError, "审核结果已更新"):
            await self.call_endpoint("approve", work_id=self.work, revision=revision, confirmed=True)
        _, current = weixiang_review.pending(self.folder, record, self.works)
        approved = await self.call_endpoint("approve", work_id=self.work, revision=current, confirmed=True)
        assert approved["state"] == "waiting"
        job = (await self.call_endpoint("claim"))["job"]
        assert job is not None
        subtitles.write_text("中国政府公布了决定。")
        with self.assertRaisesRegex(ApiError, "待人工审核"):
            await self.call_endpoint("asset", job_id=job["id"], lease=job["lease"])

    async def test_graphic_scene_explains_why_handoff_is_paused(self):
        movie = self.folder / "work.json"
        movie.write_text(json.dumps({"review": {"state": "block", "items": {
            "violence": {"state": "block", "note": "第8秒有明显血迹。"},
        }}}))
        assert (await self.call_endpoint("claim"))["job"] is None
        [held] = (await self.call_endpoint("listing"))["jobs"]
        assert "血腥或暴力画面" in held["upload_note"] and "第8秒" in held["upload_note"]


if __name__ == "__main__":
    unittest.main()
