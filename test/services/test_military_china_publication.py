from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.services import news_military as military, tiktok_autoworks, tiktok_monitor


class MilitaryChinaPublicationTest(unittest.TestCase):
    def test_country_and_material_checks_do_not_apply_to_general_news(self):
        self.assertTrue(military.involves_china("กองทัพอากาศจีน"))
        self.assertTrue(military.involves_china("PLAAF transports on display"))
        self.assertTrue(military.involves_china("神舟二十三号返回舱安全着陆"))
        self.assertTrue(military.involves_china("南海海域举行演习"))
        self.assertFalse(military.involves_china("泰国中文社 日本海上自卫队演习", "อินโดจีน"))
        self.assertEqual("", military.publication_block("editor", {"title": "泰国警方通报中国籍游客案件"}, {}))
        self.assertEqual(military.CHINA_PUBLICATION_BLOCK,
                         military.publication_block("editor", {"tag": "军事", "title": "中国空军"},
                                                    {}))

    def test_check_original_caption_when_the_work_title_omits_the_country(self):
        with patch.object(military, "source_description", return_value="กองทัพอากาศจีน"):
            self.assertEqual(military.CHINA_PUBLICATION_BLOCK,
                             military.publication_block(military.OWNER, {"title": "无人机抵达机场"},
                                                        {"news_source_url": "fixture"}))

    def test_source_gate_stops_scripting_and_rechecks_existing_render(self):
        vid, other = "7000000000000000001", "7000000000000000002"
        with TemporaryDirectory() as tmp, patch.object(military, "require_artwork"):
            workflow = tiktok_autoworks.AutoWorks(tiktok_monitor.Store(Path(tmp)))
            handle = workflow.enable("https://www.tiktok.com/@armymilitaryforce", now=1000, military=True)
            with workflow.monitor.db() as db:
                for index, (identity, caption) in enumerate(((vid, "เฮลิคอปเตอร์จีน"), (other, "ญี่ปุ่น"))):
                    url = f"https://www.tiktok.com/@{handle}/video/{identity}"
                    db.execute("INSERT INTO items(id,handle,url,description,published,discovered,state,completed) "
                               "VALUES (?,?,?,?,?,?,'ready',?)", (identity, handle, url, caption, 1100+index, 1100+index, 1103))
            with patch.object(workflow, "_draft", return_value={"title": "日本直升机", "text": "训练演示"}) as draft:
                workflow.tick(now=1110)
                draft.assert_not_called()
                self.assertEqual("publication_blocked", next(j["state"] for j in workflow.status()["jobs"] if j["id"] == vid))
                workflow.tick(now=1111)
                draft.assert_called_once()
            with workflow.monitor.db() as db:
                db.execute("UPDATE auto_work_jobs SET state='rendering',draft=? WHERE id=?",
                           ('{"title":"中国制造的直升机"}', other))
            with patch.object(workflow, "_render_and_push") as render:
                workflow.tick(now=1112)
                render.assert_not_called()
            self.assertEqual({"publication_blocked"}, {j["state"] for j in workflow.status()["jobs"]})


class MilitaryHandoffTest(unittest.IsolatedAsyncioTestCase):
    async def test_military_policy_blocks_existing_queue_and_manual_handoff(self):
        from contextlib import closing
        from types import SimpleNamespace
        from uuid import uuid4
        import json
        import time

        from app.services import mobile_weixiang as delivery

        class ApiError(Exception):
            def __init__(self, message, status):
                super().__init__(message)
                self.status = status

        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "tasks"
            blocked, regular = root / str(uuid4()), root / str(uuid4())
            for folder in (blocked, regular):
                folder.mkdir(parents=True)
                (folder / "final-1.mp4").write_bytes(b"known media fixture")
                (folder / "news-owner").write_text(military.OWNER if folder == blocked else "editor")
            async def user(_):
                return {"employee_id": "receiver"}
            async def body(request):
                return request.body
            api = SimpleNamespace(PREFIX="/fixture", _tasks_root=lambda: root, _task_folder=lambda id: root / id,
                                  _store=lambda: SimpleNamespace(workspace="th"), _user=user, _json=body,
                                  _endpoint=lambda f: f, ApiError=ApiError)
            works = SimpleNamespace(WORK="work.json", can_share=lambda *_: True, is_work=lambda p: p.is_dir(),
                                    _expires_at=lambda *_: time.time()+100, _read=lambda _: {},
                                    _review_state=lambda _: "pass", _request=lambda _: {"video_subject": "中国相关"},
                                    publication_block=lambda p, _: military.CHINA_PUBLICATION_BLOCK if p==blocked else "")
            endpoints = {route.endpoint.__name__: route.endpoint for route in delivery.routes(api, works)}
            request = SimpleNamespace(path_params={"work_id": blocked.name}, body={"categories": ["military"]})
            with patch.object(delivery, "_receiver", return_value=None):
                for route in ("enqueue", "direct_video"):
                    with self.assertRaisesRegex(ApiError, "涉及中国"):
                        await endpoints[route](request)
                for folder in (blocked, regular):
                    delivery._queue_work(root, folder, "receiver", delivery._descriptor(folder, works)[0])
                with patch.object(delivery, "_delivery_video", side_effect=lambda folder, *_: folder/"final-1.mp4"):
                    reply = await endpoints["claim"](request)
                self.assertEqual(json.loads(reply.body)["job"]["work_id"], regular.name)
                with closing(delivery._connect(root)) as db:
                    stale = db.execute("SELECT state,note FROM outbox WHERE work=?", (blocked.name,)).fetchone()
                self.assertEqual("failed", stale["state"])
                self.assertEqual(military.CHINA_PUBLICATION_BLOCK, stale["note"])


if __name__ == '__main__':
    unittest.main()
