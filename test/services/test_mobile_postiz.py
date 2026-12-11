import json
from uuid import uuid4

import httpx
import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.services import mobile_postiz as postiz


def test_one_click_includes_assistant_with_the_same_review_and_deduplicates(tmp_path, monkeypatch):
    from contextlib import closing
    from app.services import mobile_weixiang as assistant

    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setattr(postiz.utils, "root_dir", lambda: str(tmp_path))
    monkeypatch.setattr(postiz, "_config", lambda: ("test-key", {"facebook": "facebook-1"}))
    monkeypatch.setattr(postiz, "_channels", lambda *_: [{"id": "facebook-1", "name": "News", "platform": "facebook"}])
    monkeypatch.setattr(postiz.mobile_facebook.meta, "own_page", lambda: None)
    monkeypatch.setattr(postiz.mobile_works, "can_share", lambda *_: True)
    monkeypatch.setattr(assistant, "_receiver", lambda *_: "MK-6661986")
    monkeypatch.setattr(assistant, "_delivery_video", lambda *_: None)
    sent = []
    monkeypatch.setattr(postiz, "_spawn", lambda target: target())
    monkeypatch.setattr(postiz, "_send", lambda record, secret, channel, *args: sent.append(channel["id"]))

    async def editor(_):
        return {"workspace": "th", "employee_id": "MK-6611111", "name": "Editor", "role": "editor"}

    monkeypatch.setattr(postiz.api, "_user", editor)
    root = postiz.api._tasks_root()
    work_id = str(uuid4())
    folder = root / work_id
    folder.mkdir(parents=True)
    (folder / "work.json").write_text(json.dumps({"title": "测试作品", "pushed": True,
        "review": {"state": "look", "items": {"violence": {"state": "look"}}}}))
    (folder / "final-1.mp4").write_bytes(b"fixture")
    url = postiz.api.PREFIX + "/postiz"
    body = {"task_id": work_id, "title": "测试作品", "message": "测试作品", "channels": ["facebook-1"],
            "assistant_receipts": True}
    routes = postiz.routes + postiz.mobile_works.routes(postiz.api)
    with TestClient(Starlette(routes=routes), base_url="https://testserver",
                    headers={"Authorization": "Bearer reviewer-test-session-token"}) as client:
        assert client.get(url + "/channels", params={"task_id": work_id}).json()["assistant"]
        assert client.post(url + "/publications", json=body).status_code == 409
        with closing(assistant._connect(root)) as db:
            assert db.execute("SELECT count(*) FROM outbox").fetchone()[0] == 0
        body["review_confirmed"] = True
        first = client.post(url + "/publications", json=body)
        assert first.status_code == 200, first.text
        receipts = first.json()["items"]
        assert {row["state"] for row in receipts} == {"sending", "assistant_waiting"}
        assert client.post(url + "/publications", json=body).json() == first.json()
        history = client.get(url + "/publications", params={"task_id": work_id, "assistant_receipts": "1"}).json()["items"]
        assert {row["platform"] for row in history} == {"facebook", "weixiang"}
        with closing(assistant._connect(root)) as db, db:
            assert [row["owner"] for row in db.execute("SELECT owner FROM outbox")] == ["MK-6661986"]
            db.execute("UPDATE outbox SET state='review'")
        replay = client.post(url + "/publications", json=body)
        assert {row["state"] for row in replay.json()["items"]} == {"sending", "assistant_waiting"}
        with closing(assistant._connect(root)) as db, db:
            assert db.execute("SELECT count(*) FROM outbox").fetchone()[0] == 1
            db.execute("UPDATE outbox SET state='failed'")
        retry = client.post(url + "/publications", json={**body, "retry_failed": True})
        assert retry.status_code == 200, retry.text
        assert [row["platform"] for row in retry.json()["items"]] == ["facebook"]
        with closing(assistant._connect(root)) as db:
            assert db.execute("SELECT state FROM outbox").fetchone()["state"] == "failed"
        (folder / "subtitle.srt").write_text("中国外交部发言人出席活动。")
        held = client.post(url + "/publications", json=body).json()["items"]
        receipt = next(row for row in held if row["platform"] == "weixiang")
        assert receipt["state"] == "assistant_paused" and "待人工审核" in receipt["error"]
        work_url = postiz.api.PREFIX + f"/works/{work_id}"
        detail = client.get(work_url)
        assert detail.status_code == 200 and detail.json()["weixiang_review"]["revision"]
        assert detail.cookies
        (folder / "subtitle.srt").write_text("中国驻泰大使出席活动。")
        assert client.post(url + "/publications", json=body).status_code == 409
        postiz.mobile_works._update(folder, lambda row: row.update(
            review={"state": "pass", "items": {"violence": {"state": "pass"}}}))
        refreshed = client.get(work_url)
        assert refreshed.json()["review"]["state"] == "look"
        confirmed = client.post(url + "/publications", json=body)
        assert confirmed.status_code == 200
        assert next(row for row in confirmed.json()["items"] if row["platform"] == "weixiang")["state"] == "assistant_waiting"
        assert postiz.mobile_works._read(folder / "work.json")["review"]["state"] == "pass"
    assert sent == ["facebook-1"]


def test_tiktok_only_publishes_the_full_caption_without_enqueuing_assistant(tmp_path, monkeypatch):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setattr(postiz.utils, "root_dir", lambda: str(tmp_path))
    monkeypatch.setattr(postiz.mobile_works, "can_share", lambda *_: True)
    monkeypatch.setattr(postiz, "_config", lambda: ("test-key", {"tiktok-business": "tiktok-1"}))
    monkeypatch.setattr(postiz, "_channels", lambda *_: [
        {"id": "tiktok-1", "name": "泰国中文社", "platform": "tiktok-business"},
    ])
    def fail_if_called(*_):
        pytest.fail("A dedicated TikTok post must not contact the assistant")

    monkeypatch.setattr(postiz.mobile_weixiang, "_receiver", fail_if_called)
    sent = []
    monkeypatch.setattr(postiz, "_spawn", lambda target: target())
    monkeypatch.setattr(postiz, "_send",
                        lambda record, secret, channel, caption, *args: sent.append((channel["id"], caption)))

    async def editor(_):
        return {"workspace": "th", "employee_id": "MK-6611111", "name": "Editor", "role": "editor"}

    monkeypatch.setattr(postiz.api, "_user", editor)
    work_id = str(uuid4())
    folder = postiz.api._tasks_root() / work_id
    folder.mkdir(parents=True)
    (folder / "work.json").write_text(json.dumps({"title": "测试作品", "pushed": True, "review": {"state": "pass"}}))
    (folder / "final-1.mp4").write_bytes(b"fixture")
    caption = "测试作品 #泰国中文社"
    body = {"task_id": work_id, "title": "测试作品", "message": caption, "channels": ["tiktok-1"],
            "assistant_receipts": True, "include_assistant": False}
    with TestClient(Starlette(routes=postiz.routes)) as client:
        endpoint = postiz.api.PREFIX + "/postiz/publications"
        first = client.post(endpoint, json=body)
        assert first.status_code == 200, first.text
        assert [item["platform"] for item in first.json()["items"]] == ["tiktok-business"]
        assert client.post(endpoint, json=body).json() == first.json()
    assert sent == [("tiktok-1", caption)]


@pytest.mark.parametrize("url", [None, "", "http://thestandard.co/news/", "https://user:password@thestandard.co/news/",
    "https://thestandard.co:8443/news/", "https://127.0.0.1/news/", "https://internal.example/news/"])
def test_article_source_rejects_invalid_or_private_urls(monkeypatch, url):
    from app.services import news
    monkeypatch.setattr(news.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("127.0.0.1", 443))])
    with pytest.raises(postiz.api.ApiError):
        postiz._article_link(url)


def test_external_article_identity_preserves_article_query_without_fragment(monkeypatch):
    from app.services import news
    monkeypatch.setattr(news.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 443))])
    assert postiz._article_link("https://example.com/story?id=12#photos") == "https://example.com/story?id=12"
    assert postiz._article_link("https://WWW.THAIS.COM/news-345631/?from=news#photos") == "https://thais.com/news-345631/"


@pytest.mark.parametrize(("is_video", "tiktok_kind"), [
    (False, "tiktok"), (False, "tiktok-business"), (True, "tiktok-business"),
])
@pytest.mark.parametrize("article_url", ["https://www.thais.com/news-345631/?from=news",
    "https://thestandard.co/nikorn-sudawan-wedding-reception-thaksin-paetongtarn/"])
def test_one_click_sends_each_connected_channel_once(tmp_path, monkeypatch, is_video, tiktok_kind, article_url):
    from app.services import news
    monkeypatch.setattr(news.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 443))])
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setenv("KPOS_POSTIZ_FACEBOOK_CHANNEL", "facebook-1")
    monkeypatch.setenv("KPOS_POSTIZ_X_CHANNEL", "x-1")
    monkeypatch.setenv("KPOS_POSTIZ_TIKTOK_CHANNEL", "tiktok-1")
    monkeypatch.setenv("KPOS_POSTIZ_YOUTUBE_CHANNEL", "youtube-1")
    if tiktok_kind == "tiktok-business":
        monkeypatch.setenv("KPOS_POSTIZ_TIKTOK_BUSINESS_CHANNEL", "tiktok-business-1")
    secret_file = tmp_path / "postiz.key"
    secret_file.write_text("test-key")
    monkeypatch.setenv("KPOS_POSTIZ_KEY_FILE", str(secret_file))
    monkeypatch.setattr(postiz.utils, "root_dir", lambda: str(tmp_path))

    async def user(request):
        if request.headers.get("X-Test-Editor") != "yes":
            raise postiz.api.ApiError("请先登录。", 401)
        return {"role": "admin", "workspace": "th", "employee_id": "MK-6611111"}

    monkeypatch.setattr(postiz.api, "_user", user)
    channels = [{"id": f"{kind}-1", "identifier": kind, "name": f"{kind} newsroom"}
                for kind in ("facebook", "x", "tiktok", "tiktok-business", "youtube")]
    wanted = [f"{kind}-1" for kind in ("facebook", "x", tiktok_kind, "youtube")]
    picture = tmp_path / "original.jpg"
    picture.write_bytes(b"photo")
    monkeypatch.setattr(postiz.mobile_facebook, "_picture", lambda *_: picture)
    created = []

    def fake(request):
        assert request.headers["Authorization"] == "test-key"
        if request.url.path.endswith("/integrations"):
            return httpx.Response(200, json=channels + [
                {"id": "another-facebook", "identifier": "facebook", "name": "other page"}])
        if request.url.path.endswith("/upload"):
            assert b'name="file"' in request.read()
            return httpx.Response(200, json={"id": "media", "path": "https://uploads.postiz.com/media.jpg"})
        if request.method == "GET":
            return httpx.Response(200, json={"posts": [
                {"id": "remote-facebook-1", "state": "PUBLISHED", "releaseURL": "https://facebook.com/example"},
                {"id": "remote-x-1", "state": "QUEUE"},
                {"id": f"remote-{tiktok_kind}-1", "state": "DRAFT" if tiktok_kind == "tiktok" else "QUEUE"},
                {"id": "remote-youtube-1", "state": "QUEUE"},
            ]})
        payload = json.loads(request.content)
        created.append(payload)
        integration = payload["posts"][0]["integration"]["id"]
        return httpx.Response(200, json=[{"postId": f"remote-{integration}", "integration": integration}])

    monkeypatch.setattr(postiz, "_client", lambda key: httpx.Client(
        transport=httpx.MockTransport(fake), headers={"Authorization": key}))
    monkeypatch.setattr(postiz, "_spawn", lambda target: target())

    headers = {"X-Test-Editor": "yes"}
    base = postiz.api.PREFIX + "/postiz"
    body = {"channels": wanted, "title": "泰国资讯",
            "message": "与读者分享这条新闻", "source_url": article_url,
            "pictures": ["/tuwen/files/" + "c"*24, "/article/images/" + "a"*24, "/article/images/" + "b"*24]}
    if is_video:
        task_id = str(uuid4())
        folder = postiz.api._tasks_root() / task_id
        folder.mkdir(parents=True)
        (folder / "final-1.mp4").write_bytes(b"video")
        (folder / "work.json").write_text(json.dumps({"pushed": True, "review": {"state": "pass"}}))
        body = {**body, "task_id": task_id, "source_url": None, "pictures": []}
    with TestClient(Starlette(routes=postiz.routes)) as client:
        assert client.get(base + "/channels").status_code == 401
        response = client.get(base + "/channels", headers=headers)
        assert [row["id"] for row in response.json()["channels"]] == wanted
        wrong_channel = {**body, "channels": ["another-facebook"]}
        assert client.post(base + "/publications", headers=headers, json=wrong_channel).status_code == 409
        first = client.post(base + "/publications", headers=headers, json=body)
        assert first.status_code == 200, first.text
        second = client.post(base + "/publications", headers=headers, json={
            **body, "source_url": "https://thais.com/news-345631/" if "thais.com" in article_url else article_url + "#edited"})
        assert [x["id"] for x in first.json()["items"]] == [x["id"] for x in second.json()["items"]]
        states = {x["channel"]: client.get(base + "/publications/" + x["id"], headers=headers).json()
                  for x in second.json()["items"] if x["id"]}

    assert [payload["type"] for payload in created] == (["now", "now", "now", "now"] if is_video else ["now", "now"])
    if not is_video:
        facebook_text = created[0]["posts"][0]["value"][0]["content"]
        assert "与读者分享这条新闻" in facebook_text
        assert "https://" not in facebook_text
        assert len(created[0]["posts"][0]["value"][0]["image"]) == 3
        canonical = "https://thais.com/news-345631/" if "thais.com" in article_url else article_url
        assert created[1]["posts"][0]["value"][0]["content"].endswith(canonical)
    if is_video:
        settings = created[2]["posts"][0]["settings"]
        assert settings["privacy_level"] == "PUBLIC_TO_EVERYONE"
        assert settings["content_posting_method"] == "DIRECT_POST"
        assert settings["comment"] is True
    assert created[1]["posts"][0]["value"][0]["content"].startswith("泰国资讯")
    assert states["facebook-1"]["permalink"] == "https://facebook.com/example"
    assert states["x-1"]["state"] == "submitted"
    if is_video:
        assert states[f"{tiktok_kind}-1"]["state"] == "submitted"
        assert states["youtube-1"]["state"] == "submitted"
        assert created[-1]["posts"][0]["settings"]["type"] == "public"
        assert created[-1]["posts"][0]["settings"]["title"] == body["message"]
    else:
        skipped = next(item for item in second.json()["items"] if item["channel"] == f"{tiktok_kind}-1")
        assert skipped["state"] == "skipped" and "图文不推送 TikTok" in skipped["error"]
        assert second.json()["items"][-1]["state"] == "skipped"
        assert "YouTube" in second.json()["items"][-1]["error"]


def test_admin_switch_is_persistent_private_and_thailand_only(tmp_path, monkeypatch):
    from app.services import kpos_admin, news_auth

    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setenv("MPT_HOME", str(tmp_path))
    monkeypatch.setattr(postiz.utils, "root_dir", lambda: str(tmp_path))
    key = tmp_path / "postiz.key"
    key.write_text("test-secret-do-not-expose")
    monkeypatch.setenv("KPOS_POSTIZ_KEY_FILE", str(key))
    monkeypatch.setenv("KPOS_POSTIZ_FACEBOOK_CHANNEL", "facebook-1")
    store = news_auth.StaffStore(tmp_path / "staff.sqlite3")
    store.configure_admin("mika", "local-test-password")
    monkeypatch.setattr(kpos_admin, "_store", lambda: store)
    monkeypatch.setattr(postiz, "_channels", lambda *_: [])
    endpoint = "/admin-api/publishing/postiz"
    with TestClient(Starlette(routes=kpos_admin.routes + postiz.routes), base_url="https://kpos.com") as client:
        assert client.get(endpoint).status_code == 401
        assert client.post(endpoint, json={"enabled": False}).status_code == 401
        assert client.post("/admin-api/auth/login", json={"username": "mika", "password": "local-test-password"}).status_code == 200
        assert client.post(endpoint, json={"enabled": False}, headers={"Origin": "https://other.example"}).status_code == 403
        off = client.post(endpoint, json={"enabled": False}, headers={"Origin": "https://kpos.com"})
        assert off.status_code == 200
        assert off.json()["enabled"] is False and off.json()["keySaved"] is True
        assert "test-secret" not in off.text
        assert postiz.configured() is False
        assert postiz._enabled() is False
        assert client.get(endpoint).json()["enabled"] is False

        async def user(_):
            return {"employee_id": "mika", "role": "admin", "workspace": "th"}
        monkeypatch.setattr(postiz.api, "_user", user)
        paused = client.post(postiz.api.PREFIX + "/postiz/publications", json={})
        assert paused.status_code == 409 and "关闭" in paused.json()["error"]
        on = client.post(endpoint, json={"enabled": True}, headers={"Origin": "https://kpos.com"})
        assert on.status_code == 200 and postiz.configured() is True
        assert key.read_text() == "test-secret-do-not-expose"
        employee = store.create_staff("mika", employee_id="6612345")["employee_id"]
        token = store.create_session(employee, "test", 120)
        assert client.get(endpoint, headers={"Cookie": f"{kpos_admin.COOKIE}={token}"}).status_code == 403
        monkeypatch.setenv("KPOS_WORKSPACE", "vn")
        assert postiz.configured() is False
        assert client.get(endpoint).status_code == 404


def test_pausing_prevents_queued_job_from_uploading_or_creating_post(tmp_path, monkeypatch):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setattr(postiz.utils, "root_dir", lambda: str(tmp_path))
    with postiz._db() as db:
        db.execute("INSERT INTO publications(id,content_id,channel,state,created_at) VALUES(?,?,?,?,?)",
                   ("queued", "work:test", "facebook-1", "sending", postiz._now().isoformat()))
    postiz._set_enabled(False)
    monkeypatch.setattr(postiz, "_client", lambda *_: pytest.fail("Paused job must not contact Postiz"))
    postiz._send("queued", "test-key", {"id": "facebook-1", "platform": "facebook"},
                 "测试", None, [], "mika", None)
    with postiz._db() as db:
        row = db.execute("SELECT * FROM publications WHERE id='queued'").fetchone()
    assert row["state"] == "skipped" and "关闭" in row["error"]


@pytest.mark.parametrize('payload,status,state,code', [
    ({'error':'spam_risk_too_many_posts'},400,'quota_exceeded','platform_quota'),
    ({'error':'rate_limit_exceeded'},429,'rate_limited','rate_limited'),
    ({'error':'access_token_invalid'},401,'auth_required','auth_required'),
    ({'error':'monthly post limit reached'},400,'quota_exceeded','postiz_quota'),
])
def test_quota_errors_are_specific_and_do_not_leak_provider_bodies(payload,status,state,code):
    raw={**payload,'debug':'private-token-must-not-leak'}
    result=postiz._failure(raw,'tiktok-business',status=status,retry_after='864000')
    assert result['state']==state and result['error_code']==code
    assert 'private-token' not in json.dumps(result)
    if result.get('retry_at'):
        from datetime import datetime,timedelta
        assert datetime.fromisoformat(result['retry_at']) > postiz._now()+timedelta(days=9)


def test_history_keeps_quota_failure_and_only_retries_that_platform(tmp_path,monkeypatch):
    monkeypatch.setenv('KPOS_WORKSPACE','th')
    for env,value in [('FACEBOOK','facebook-1'),('TIKTOK_BUSINESS','tiktok-business-1'),('YOUTUBE','youtube-1')]:
        monkeypatch.setenv('KPOS_POSTIZ_'+env+'_CHANNEL',value)
    key=tmp_path/'key';key.write_text('private-test-token')
    monkeypatch.setenv('KPOS_POSTIZ_KEY_FILE',str(key))
    monkeypatch.setattr(postiz.utils,'root_dir',lambda:str(tmp_path))
    async def user(request):
        return {'role':'admin','workspace':'th','employee_id':'MK-6611111','name':'测试编辑'}
    monkeypatch.setattr(postiz.api,'_user',user)
    channels=[{'id':kind+'-1','identifier':kind,'name':'测试账号'} for kind in ('facebook','tiktok-business','youtube')]
    created=[]
    def fake(request):
        if request.url.path.endswith('/integrations'):return httpx.Response(200,json=channels)
        if request.url.path.endswith('/upload'):return httpx.Response(200,json={'id':'m','path':'https://uploads.postiz.com/m.mp4'})
        if request.method=='GET':
            return httpx.Response(200,json={'posts':[
                {'id':'p-facebook-1','state':'PUBLISHED','releaseURL':'https://facebook.com/test'},
                {'id':'p-tiktok-business-1','state':'ERROR','error':'spam_risk_too_many_posts private-test-token'},
                {'id':'p-youtube-1','state':'PUBLISHED','releaseURL':'https://youtube.com/test'},
            ]})
        channel=json.loads(request.content)['posts'][0]['integration']['id'];created.append(channel)
        return httpx.Response(200,json=[{'postId':'p-'+channel,'integration':channel}])
    monkeypatch.setattr(postiz,'_client',lambda key:httpx.Client(transport=httpx.MockTransport(fake),headers={'Authorization':key}))
    monkeypatch.setattr(postiz,'_spawn',lambda target:target())
    task_id=str(uuid4());folder=postiz.api._tasks_root()/task_id;folder.mkdir(parents=True)
    (folder/'final-1.mp4').write_bytes(b'video')
    (folder/'work.json').write_text(json.dumps({'pushed':True,'review':{'state':'pass'}}))
    body={'task_id':task_id,'channels':[c['id'] for c in channels],'title':'测试稿件','message':'测试内容'}
    base=postiz.api.PREFIX+'/postiz/publications'
    with TestClient(Starlette(routes=postiz.routes)) as client:
        assert client.post(base,json=body).status_code==200
        response=client.get(base,params={'task_id':task_id})
        assert response.status_code==200
        receipts={r['platform']:r for r in response.json()['items']}
        assert receipts['facebook']['state']==receipts['youtube']['state']=='published'
        assert receipts['tiktok-business']['state']=='quota_exceeded'
        assert receipts['tiktok-business']['can_retry']
        assert {r['platform'] for r in postiz.confirmed_shares(folder)}=={'Facebook','YouTube'}
        assert all(r['actor_name']=='测试编辑' and r['title']=='测试稿件' for r in receipts.values())
        assert 'private-test-token' not in response.text and '6611111' not in response.text
        before=list(created)
        client.post(base,json=body)
        assert created==before  # Reopening/clicking again does not silently retry a quota refusal.
        client.post(base,json={**body,'channels':['tiktok-business-1'],'retry_failed':True})
        assert created==before+['tiktok-business-1']
        history=client.get(base,params={'task_id':task_id}).json()['items']
        receipt=next(r for r in history if r['platform']=='tiktok-business')
        assert len(receipt['events'])>=4


def test_uploaded_work_can_be_published_after_explicit_soft_review_confirmation(tmp_path,monkeypatch):
    monkeypatch.setenv('KPOS_WORKSPACE','th')
    monkeypatch.setattr(postiz.utils,'root_dir',lambda:str(tmp_path))
    monkeypatch.setattr(postiz,'_config',lambda:('test-key',{'facebook':'facebook-1'}))
    monkeypatch.setattr(postiz.mobile_facebook.meta,'own_page',lambda:None)
    monkeypatch.setattr(postiz,'_spawn',lambda target:None)
    id=str(uuid4());folder=postiz.api._tasks_root()/id;folder.mkdir(parents=True)
    (folder/'final-1.mp4').write_bytes(b'uploaded-complete-video')
    (folder/'news-job-request.json').write_text(json.dumps({'news_finished_work':True}))
    record={'review':{'state':'look','items':{'faces':{'state':'look','note':'需编辑核对'}}}}
    (folder/'work.json').write_text(json.dumps(record))
    async def user(_):return {'employee_id':'editor','name':'编辑','role':'admin','workspace':'th'}
    monkeypatch.setattr(postiz.api,'_user',user)
    monkeypatch.setattr(postiz.mobile_works,'can_share',lambda *_:True)
    def fake(request):
        assert request.method=='GET' and request.url.path.endswith('/integrations')
        return httpx.Response(200,json=[{'id':'facebook-1','identifier':'facebook','name':'泰国中文社'}])
    monkeypatch.setattr(postiz,'_client',lambda _:httpx.Client(transport=httpx.MockTransport(fake)))
    body={'task_id':id,'title':'上传作品','message':'已经剪辑完成的新闻作品','channels':['facebook-1']}
    with TestClient(Starlette(routes=postiz.routes)) as client:
        url=postiz.api.PREFIX+'/postiz/publications'
        assert client.post(url,json=body).status_code==409
        assert client.post(url,json={**body,'review_confirmed':'yes'}).status_code==409
        first=client.post(url,json={**body,'review_confirmed':True});assert first.status_code==200,first.text
        second=client.post(url,json={**body,'review_confirmed':True});assert second.json()==first.json()
        updated=json.loads((folder/'work.json').read_text())
        assert updated['review']['state']=='look'
        assert len(updated['publication_review_confirmations'])==1
        for state in ('block','checking'):
            (folder/'work.json').write_text(json.dumps({'review':{'state':state}}))
            assert client.post(url,json={**body,'review_confirmed':True}).status_code==409
        (folder/'work.json').write_text(json.dumps({'review':{'state':'look'},'not_adopted':True}))
        assert client.post(url,json={**body,'review_confirmed':True}).status_code==409
