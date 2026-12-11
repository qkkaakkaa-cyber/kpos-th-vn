from contextlib import nullcontext
import json
from time import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.services import mobile_postiz as postiz


@pytest.mark.parametrize("workspace,other", [("th", "vn"), ("vn", "th")])
@pytest.mark.parametrize("edited_caption", [None, "编辑修改后的文案：需核对中国政府的声明。"])
def test_douyin_requires_its_own_account_and_review(tmp_path, monkeypatch, workspace, other, edited_caption):
    monkeypatch.setenv("KPOS_WORKSPACE", workspace)
    monkeypatch.setattr(postiz.utils, "root_dir", lambda: str(tmp_path))
    monkeypatch.setattr(postiz, "_config", lambda: ("unrelated", {"facebook": "facebook-1"}))
    monkeypatch.setattr(postiz.mobile_works, "can_share", lambda *_: True)
    monkeypatch.setattr(postiz, "_spawn", lambda job: job())
    user = {"workspace": workspace, "role": "editor", "employee_id": "MK-6600000"}

    async def editor(_):
        return user

    monkeypatch.setattr(postiz.api, "_user", editor)
    work_id = str(uuid4())
    video = tmp_path / work_id / "final-1.mp4"
    video.parent.mkdir()
    video.write_bytes(b"video fixture")
    monkeypatch.setattr(postiz.api, "_task_folder", lambda _: video.parent)
    monkeypatch.setattr(postiz, "_work", lambda *_args, **_kw: (video, set()))
    title, revision, checks = "有待核内容", "version-1", ["涉及中国政府或中国官员"]
    monkeypatch.setattr(postiz, "_douyin_work_state", lambda _: (title, revision, checks))
    monkeypatch.setattr(postiz.douyin_direct.paths, "runtime_root", lambda: tmp_path)
    config = ("test-key", "test-secret", "https://kpos.test/api/mobile/v1/douyin/oauth/callback", True)
    monkeypatch.setattr(postiz.douyin_direct, "oauth_config", lambda _: config)

    def bind(scope, *, owner, employee=None):
        with postiz.douyin_direct._db() as db:
            db.execute("INSERT OR REPLACE INTO accounts VALUES(?,?,?,?,?,?,?,?,?,?)", (
                owner, employee or user["employee_id"], config[0], owner + " confirmed", owner + "-account",
                scope, "test-token", time() + 60, "", 0,
            ))
        db.close()

    seen = []
    monkeypatch.setattr(postiz.douyin_direct, "client", nullcontext)
    monkeypatch.setattr(postiz.douyin_direct, "upload", lambda client, account, path: "video-file")

    def create(client, account, video_id, message):
        seen.append((account.workspace, account.open_id, video_id, message))
        return "douyin-post-id"

    monkeypatch.setattr(postiz.douyin_direct, "create_video", create)
    client = TestClient(Starlette(routes=postiz.routes))
    url = f"{postiz.api.PREFIX}/works/{work_id}/douyin"

    bind("video.create.bind", owner=other)
    assert client.get(url).json()["configured"] is False
    assert client.post(url, json={}).status_code == 409
    bind("video.create.bind", owner=workspace, employee="other-employee")
    assert client.get(url).json()["configured"] is False
    bind("aweme.share", owner=workspace)
    assert client.get(url).json()["configured"] is False
    bind("video.create.bind", owner=workspace)
    status = client.get(url).json()
    assert status["account_name"] == workspace + " confirmed"
    assert status["suggested_caption"] == title + "\n\n#" + postiz.douyin_direct.WORKSPACES[workspace]
    body = {"channel": status["channel"], "revision": revision, "confirmed": True, "review_confirmed": True}
    assert client.post(url, json=body).status_code == 409
    if edited_caption is not None:
        checks.clear()
        body["caption"] = edited_caption
        assert client.post(url, json=body).status_code == 409
    user["role"] = "admin"
    assert client.post(url, json={**body, "revision": "old"}).status_code == 409
    assert client.post(url, json={**body, "channel": "other-account"}).status_code == 409
    for invalid_caption in (" ", "字" * 1001, ["段落"]):
        assert client.post(url, json={**body, "caption": invalid_caption}).status_code == 400
    review = client.post(url, json={**body, "review_confirmed": False}).json()
    assert review["needs_review"] is True
    assert review["checks"] == ["涉及中国政府或中国官员"]
    assert not seen
    assert client.post(url, json=body).status_code == 200
    assert client.post(url, json=body).json()["result"]["state"] == "submitted"
    assert seen == [(workspace, workspace + "-account", "video-file", edited_caption or title)]
    assert postiz.confirmed_shares(video.parent) == []


def test_douyin_default_description_prefers_authored_copy_and_uses_complete_sentences():
    suggestion = postiz.douyin_direct.suggested_caption
    assert suggestion("th", "周末市集 #泰国中文社", (
        "市集周六开放。手工艺摊位集中在入口附近。\n\n#泰国中文社", "备用旁白",
    )) == "周末市集\n\n市集周六开放。手工艺摊位集中在入口附近。\n\n#泰国中文社"
    assert suggestion("th", "周末市集", ("", None, "当天有手工艺展示。" + "长" * 300 + "。")) == (
        "周末市集\n\n当天有手工艺展示。\n\n#泰国中文社"
    )
    assert suggestion("th", "周末市集", (None, " ")) == "周末市集\n\n#泰国中文社"


def test_personal_oauth_callback_is_single_use_and_preserves_actual_scope(tmp_path, monkeypatch):
    service = postiz.douyin_direct
    monkeypatch.setattr(service.paths, "runtime_root", lambda: tmp_path)
    config = ("mobile-client", "test-secret", "https://kpos.test/api/mobile/v1/douyin/oauth/callback", True)
    monkeypatch.setattr(service, "oauth_config", lambda _: config)
    url, browser = service.start_binding("th", "editor-a", config)
    query = parse_qs(urlsplit(url).query)
    state = query["state"][0]
    assert query["scope"] == ["user_info"]
    assert query["optionalScope"] == ["video.create.bind,1"]
    assert service.claim_binding("vn", state, browser) is None
    assert service.claim_binding("th", state, "different-browser") is None
    assert service.claim_binding("th", state, browser) == "editor-a"
    assert service.claim_binding("th", state, browser) is None
    real_client = httpx.Client

    def callback(request):
        if request.url.path == "/oauth/access_token/":
            assert parse_qs(request.content.decode())["code"] == ["platform-code"]
            return httpx.Response(200, json={"data": {"scope": "user_info", "access_token": "test-token",
                                                     "expires_in": 600, "open_id": "authorized-account"}})
        payload = json.loads(request.content)
        assert payload["open_id"] == "authorized-account"
        return httpx.Response(200, json={"data": {"nickname": "泰国编辑的抖音号"}})

    monkeypatch.setattr(service.httpx, "Client", lambda **kwargs: real_client(
        transport=httpx.MockTransport(callback), **kwargs))
    service.finish_binding("th", "editor-a", state, config, "platform-code")
    assert service.personal_status("th", "editor-a") == {
        "configured": True, "account_name": "泰国编辑的抖音号", "can_publish": False,
    }
    assert service.binding("th", "editor-a") is None
    assert service.personal_status("th", "editor-b")["account_name"] is None
    assert service.personal_status("vn", "editor-a")["account_name"] is None
    service.remove_binding("th", "editor-a")
    assert service.personal_status("th", "editor-a")["account_name"] is None


def test_native_douyin_binding_consumes_ticket_and_returns_to_app(tmp_path, monkeypatch):
    service = postiz.douyin_direct
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setattr(service.paths, "runtime_root", lambda: tmp_path)
    user = {"workspace": "th", "role": "editor", "employee_id": "editor-a"}
    config = ("test-key", "test-secret", "https://kpos.test/api/mobile/v1/douyin/oauth/callback", True)
    monkeypatch.setattr(service, "oauth_config", lambda _: config)
    monkeypatch.setattr(postiz.mobile_works, "can_share", lambda *_: True)
    monkeypatch.setattr(postiz.api, "_store", lambda: SimpleNamespace(
        get_user=lambda employee: user if employee == user["employee_id"] else None))

    async def editor(_):
        return user

    monkeypatch.setattr(postiz.api, "_user", editor)
    received = []
    monkeypatch.setattr(service, "finish_binding", lambda *args: received.append(args))
    browser = TestClient(Starlette(routes=postiz.routes), base_url="https://kpos.test")
    binding_path = f"{postiz.api.PREFIX}/douyin/app-binding"
    assert browser.get(binding_path).json() == {"configured": True, "account_name": None, "can_publish": False}
    launch = browser.post(binding_path).json()["url"]
    assert urlsplit(launch).hostname == "kpos.test"
    assert service.claim_app_launch("vn", parse_qs(urlsplit(launch).query)["ticket"][0]) is None
    start = browser.get(launch, follow_redirects=False)
    assert start.status_code == 303
    assert browser.get(launch, follow_redirects=False).status_code == 403
    oauth = urlsplit(start.headers["location"])
    assert oauth.hostname == "open.douyin.com"
    state = parse_qs(oauth.query)["state"][0]
    callback = config[2]
    params = {"code": "return-code", "state": state}
    stranger = TestClient(browser.app, base_url="https://kpos.test")
    assert stranger.get(callback, params=params, follow_redirects=False).status_code == 403
    result = browser.get(callback, params=params, follow_redirects=False)
    assert result.status_code == 303
    assert result.headers["location"] == "thaisnews-douyin://binding"
    assert received == [("th", "editor-a", state, config, "return-code")]
    assert browser.get(callback, params=params, follow_redirects=False).status_code == 403
    monkeypatch.setattr(service, "oauth_config", lambda _: (*config[:3], False))
    assert browser.get(binding_path).json()["configured"] is False
    assert browser.post(binding_path).status_code == 409
