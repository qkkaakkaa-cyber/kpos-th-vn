from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import time

import pytest

from app.services import mobile_works as works, mobile_postiz as postiz
from test.services.test_mobile_works import make, run, ADMIN, ME, NOW, ZONE


def test_military_updates_require_permission_and_real_publication(tmp_path, monkeypatch):
    from app.services import mobile_api as api, news_military
    from starlette.applications import Starlette
    from starlette.testclient import TestClient

    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setattr(api, "_tasks_root", lambda: tmp_path)
    monkeypatch.setattr(postiz, "confirmed_shares", lambda _: [])
    owner = {"employee_id": news_military.OWNER}
    now = time.time()
    stamp = "2026-12-02T08:00:00+07:00"
    automatic = {"by": news_military.OWNER, "platform": "其他", "at": stamp, "method": "military_default"}
    published = {"by": ADMIN["employee_id"], "platform": "抖音", "at": stamp}
    real = make(tmp_path, owner, now=now)
    internal = make(tmp_path, owner, now=now)
    regular = make(tmp_path, ME, now=now)
    works._update(real, lambda row: row.update(shares=[automatic, published]))
    works._update(internal, lambda row: row.update(shares=[automatic]))
    works._update(regular, lambda row: row.update(shares=[published]))
    client = TestClient(Starlette(routes=works.routes(api)))
    url = f"{api.PREFIX}/works?days=7&show=military_published"
    monkeypatch.setattr(api, "_authenticate", lambda _: ME)
    assert client.get(url).status_code == 403
    monkeypatch.setattr(api, "_authenticate", lambda _: ADMIN)
    response = client.get(url)
    assert response.status_code == 200
    [row] = response.json()["works"]
    assert row["id"] == real.name
    assert [entry["platform"] for entry in row["shares"]] == ["抖音"]


def test_one_action_registers_all_and_repeated_taps_do_not_add_rows(tmp_path,monkeypatch):
    folder=make(tmp_path);run(folder)
    monkeypatch.setattr(postiz,'confirmed_shares',lambda _:[])
    def confirm(_):return works.record_share(folder,ADMIN,tmp_path,'全部',confirmed=True,now=NOW)
    with ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(confirm,range(4)))
    record=works._read(folder/works.WORK)
    assert {entry['platform'] for entry in record['shares']}==set(works.PUBLISH_PLATFORMS)
    assert len(record['shares'])==len(works.PUBLISH_PLATFORMS)
    assert len({entry['at'] for entry in record['shares']})==1
    assert works.listing(tmp_path,ADMIN,now=NOW,zone=ZONE,show='unpublished')['works']==[]
    assert len(works.listing(tmp_path,ADMIN,now=NOW,zone=ZONE,show='published')['works'])==1


def test_existing_people_dates_and_platform_receipts_are_not_overwritten(tmp_path,monkeypatch):
    folder=make(tmp_path);run(folder)
    existing={'by':ME['employee_id'],'platform':'抖音','at':'2026-11-19T16:50:00+07:00'}
    works._update(folder,lambda record:record.update(shares=[existing]))
    receipt={'by':'jon','platform':'Facebook','at':'2026-11-19T16:49:00+07:00','method':'postiz','permalink':'https://facebook.com/123'}
    monkeypatch.setattr(postiz,'confirmed_shares',lambda _:[deepcopy(receipt)])
    monkeypatch.setattr(postiz,'_store',lambda *a,**k:pytest.fail('Manual registration must not change API delivery states'))
    record=works.record_share(folder,ADMIN,tmp_path,'全部',confirmed=True,now=NOW)
    assert existing in record['shares'] and not any(entry['platform']=='Facebook' for entry in record['shares'])
    item=works.item(folder,ADMIN,now=NOW,zone=ZONE)
    assert receipt in item['shares'] and {entry['platform'] for entry in item['shares']}==set(works.PUBLISH_PLATFORMS)
    assert len(item['shares'])==len(works.PUBLISH_PLATFORMS)
    assert all(entry['method']=='manual' for entry in item['shares'] if entry['platform']!='Facebook')


def test_bulk_requires_explicit_confirmation_and_existing_permissions(tmp_path,monkeypatch):
    folder=make(tmp_path);run(folder)
    monkeypatch.setattr(postiz,'confirmed_shares',lambda _:[])
    with pytest.raises(works.WorkError):works.record_share(folder,ME,tmp_path,'全部',confirmed=True)
    with pytest.raises(works.WorkError,match='确认'):works.record_share(folder,ADMIN,tmp_path,'全部')
    assert not works._read(folder/works.WORK).get('shares')
    works._update(folder,lambda record:record.update(review={'state':'checking'}))
    with pytest.raises(works.WorkError,match='检查'):works.record_share(folder,ADMIN,tmp_path,'全部',confirmed=True)
    works._update(folder,lambda record:record.update(review={'state':'pass'},not_adopted=True))
    with pytest.raises(works.WorkError,match='未采纳'):works.record_share(folder,ADMIN,tmp_path,'全部',confirmed=True)


def test_correction_can_be_refilled_without_duplicating_other_platforms(tmp_path,monkeypatch):
    folder=make(tmp_path);run(folder)
    monkeypatch.setattr(postiz,'confirmed_shares',lambda _:[])
    works.record_share(folder,ADMIN,tmp_path,'全部',confirmed=True,now=NOW)
    before=works._read(folder/works.WORK)['shares']
    works.remove_publication(folder,ADMIN,tmp_path,'小红书')
    record=works.record_share(folder,ADMIN,tmp_path,'全部',confirmed=True,now=NOW+60)
    assert len(record['shares'])==len(works.PUBLISH_PLATFORMS)
    assert all(entry in record['shares'] for entry in before if entry['platform']!='小红书')
    assert next(entry for entry in record['shares'] if entry['platform']=='小红书')['at']!=next(entry for entry in before if entry['platform']=='小红书')['at']


def test_bulk_route_returns_single_complete_work_and_is_retry_safe(tmp_path,monkeypatch):
    from app.services import mobile_api as api
    from PIL import Image
    from starlette.applications import Starlette
    from starlette.testclient import TestClient
    monkeypatch.setattr(api,'_authenticate',lambda _:ADMIN)
    monkeypatch.setattr(api,'_tasks_root',lambda:tmp_path)
    monkeypatch.setattr(postiz,'confirmed_shares',lambda _:[])
    folder=make(tmp_path,now=time.time());run(folder)
    Image.new('RGB',(32,32)).save(folder/'cover.jpg')
    client=TestClient(Starlette(routes=api.routes))
    url=f'{api.PREFIX}/works/{folder.name}/shares'
    assert client.post(url,json={'platform':'全部'}).status_code==409
    first=client.post(url,json={'platform':'全部','confirmed':True,'active_platforms_only':True})
    second=client.post(url,json={'platform':'全部','confirmed':True,'active_platforms_only':True})
    assert first.status_code==second.status_code==201
    assert first.json()['shares']==second.json()['shares']
    assert len(first.json()['shares'])==len(works.PUBLISH_PLATFORMS)
    # Old builds still display WeChat and must be able to complete their bulk action.
    legacy=client.post(url,json={'platform':'全部','confirmed':True})
    assert legacy.status_code==201
    assert {row['platform'] for row in legacy.json()['shares']}==set(works.PLATFORMS)
    assert client.post(url,json={'platform':'全部','confirmed':True}).json()['shares']==legacy.json()['shares']


def test_youtube_supports_manual_handoff_bulk_registration_and_correction(tmp_path,monkeypatch):
    folder=make(tmp_path);run(folder)
    monkeypatch.setattr(postiz,'confirmed_shares',lambda _:[])
    works.record_share_handoff(folder,ADMIN,tmp_path,'YouTube')
    assert works._read(folder/works.WORK)['share_handoffs'][0]['platform']=='YouTube'
    record=works.record_share(folder,ADMIN,tmp_path,'全部',confirmed=True,now=NOW)
    assert len([row for row in record['shares'] if row['platform']=='YouTube'])==1
    corrected=works.remove_publication(folder,ADMIN,tmp_path,'YouTube')
    assert not any(row['platform']=='YouTube' for row in corrected['shares'])
    registered=works.record_share(folder,ADMIN,tmp_path,'YouTube',confirmed=True,now=NOW)
    assert len([row for row in registered['shares'] if row['platform']=='YouTube'])==1


def test_removing_wechat_entry_preserves_history_and_excludes_new_bulk_registration(tmp_path,monkeypatch):
    folder=make(tmp_path);run(folder)
    monkeypatch.setattr(postiz,'confirmed_shares',lambda _:[])
    fresh=works.record_share(folder,ADMIN,tmp_path,'全部',confirmed=True,now=NOW)
    assert '微信' not in {row['platform'] for row in fresh['shares']}
    assert '微信' not in works.listing(tmp_path,ADMIN,now=NOW,zone=ZONE)['platforms']
    assert '视频号' in works.PUBLISH_PLATFORMS and 'YouTube' in works.PUBLISH_PLATFORMS
    legacy={'by':ME['employee_id'],'platform':'微信','at':'2026-11-19T16:50:00+07:00'}
    works._update(folder,lambda record:record['shares'].append(legacy))
    repeated=works.record_share(folder,ADMIN,tmp_path,'全部',confirmed=True,now=NOW+60)
    assert repeated['shares']==fresh['shares']+[legacy]
    corrected=works.remove_publication(folder,ADMIN,tmp_path,'微信')
    assert corrected['shares']==fresh['shares']
