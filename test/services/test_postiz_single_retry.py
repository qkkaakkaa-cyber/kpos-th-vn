from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta
import json
from uuid import uuid4

import httpx
import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.services import mobile_postiz as p

ERROR='平台报告发布异常，请先核对是否已发出，避免重复发布。'

QUOTA_ERRORS = [
    ('youtube', "YouTube's daily upload quota is exhausted for today, please reschedule this post for a later time.", '当天上传额度'),
    ('youtube', 'You have reached your daily upload limit, please try again tomorrow.', '当天上传额度'),
    ('tiktok-business', 'This TikTok creator has made too many posts via OpenAPI in the last 24 hours, so this publishing attempt is blocked to minimize spam. The user can try again later or publish it in the mobile app instead.', '过去24小时'),
]


@pytest.fixture
def retry_env(tmp_path,monkeypatch):
    monkeypatch.setenv('KPOS_WORKSPACE','th')
    monkeypatch.setattr(p.utils,'root_dir',lambda:str(tmp_path))
    ids={name:name+'-1' for name in ('facebook','tiktok-business','youtube')}
    monkeypatch.setattr(p,'_config',lambda:('test-key',ids))
    monkeypatch.setattr(p.mobile_facebook.meta,'own_page',lambda:None)
    async def user(_):return {'role':'admin','workspace':'th','employee_id':'MK-6600001','name':'测试编辑'}
    monkeypatch.setattr(p.api,'_user',user)
    task=str(uuid4());folder=p.api._tasks_root()/task;folder.mkdir(parents=True)
    (folder/'final-1.mp4').write_bytes(b'video')
    (folder/'work.json').write_text(json.dumps({'pushed':True,'review':{'state':'pass'}}))
    remote={};jobs=[];sent=[]
    def upstream(request):
        if request.url.path.endswith('/integrations'):
            return httpx.Response(200,json=[{'id':i,'identifier':name,'name':'测试账号'} for name,i in ids.items()])
        assert request.method=='GET','Only read requests are allowed during retry checks'
        return httpx.Response(200,json={'posts':list(remote.values())})
    monkeypatch.setattr(p,'_client',lambda _:httpx.Client(transport=httpx.MockTransport(upstream)))
    monkeypatch.setattr(p,'_spawn',jobs.append)
    monkeypatch.setattr(p,'_send',lambda record,secret,channel,*args:sent.append(channel['id']))
    def seed(state='unconfirmed',channel='youtube',link=None):
        identity=uuid4().hex;stamp=p._now().isoformat()
        with closing(p._db()) as db,db:
            db.execute('''INSERT INTO publications(id,content_id,channel,state,created_at,updated_at,remote_id,permalink,platform,error,error_code)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)''',(identity,'work:'+task,ids[channel],state,stamp,stamp,'old-'+channel,link,channel,
                ERROR if state=='unconfirmed' else None,'unconfirmed' if state=='unconfirmed' else ''))
        return identity
    def row(identity):
        with closing(p._db()) as db:return dict(db.execute('SELECT * FROM publications WHERE id=?',(identity,)).fetchone())
    def body(identity,**overrides):
        return {'task_id':task,'title':'测试作品','message':'测试作品内容','channels':[row(identity)['channel']],
                'retry_failed':True,'retry_unconfirmed':True,'retry_token':p._retry_token(row(identity)),**overrides}
    client=TestClient(Starlette(routes=p.routes));base=p.api.PREFIX+'/postiz/publications'
    return dict(seed=seed,row=row,body=body,remote=remote,jobs=jobs,sent=sent,client=client,base=base,folder=folder,monkeypatch=monkeypatch)


def test_unknown_requires_explicit_single_platform_confirmation(retry_env):
    e=retry_env;identity=e['seed']();view=p._public(e['row'](identity))
    assert view['can_retry'] is False and view['retry_confirmation_required'] is True and len(view['retry_token'])==64
    missing=e['client'].post(e['base'],json=e['body'](identity,retry_token=None))
    assert missing.status_code==409
    bulk=e['client'].post(e['base'],json=e['body'](identity,channels=['youtube-1','facebook-1']))
    assert bulk.status_code==400
    no_confirmation=e['client'].post(e['base'],json=e['body'](identity,retry_unconfirmed=False))
    assert no_confirmation.status_code==200 and not e['jobs']


@pytest.mark.parametrize('platform,error,detail', QUOTA_ERRORS)
def test_live_quota_receipts_reconcile_without_sending_or_guessing_reset(retry_env,platform,error,detail):
    e=retry_env;identity=e['seed'](channel=platform)
    other=e['seed']('published','facebook','https://facebook.com/known')
    before=e['row'](other)
    e['remote']['old-'+platform]={'id':'old-'+platform,'state':'ERROR','error':error+' private-token-must-not-leak'}
    p._refresh([e['row'](identity),before])
    result=e['row'](identity)
    assert result['state']=='quota_exceeded' and result['error_code']=='platform_quota'
    assert detail in result['error'] and not result['retry_at']
    assert 'private-token' not in json.dumps(p._public(result))
    assert e['row'](other)==before and not e['jobs'] and not e['sent']
    p._refresh([result])
    assert e['row'](identity)==result and not e['jobs']


def test_quota_error_with_public_link_still_requires_verification(retry_env):
    e=retry_env;identity=e['seed']()
    e['remote']['old-youtube']={'id':'old-youtube','state':'ERROR',
        'error':QUOTA_ERRORS[0][1],'releaseURL':'https://youtube.com/watch?v=known'}
    p._refresh([e['row'](identity)])
    result=e['row'](identity)
    assert result['state']=='unconfirmed' and result['permalink']=='https://youtube.com/watch?v=known'
    assert not e['jobs'] and not p._public(result)['can_retry']


def test_confirmed_retry_only_enqueues_youtube_and_preserves_other_successes(retry_env):
    e=retry_env;identity=e['seed']()
    successful=[e['seed']('published',name,'https://'+host+'/post') for name,host in [('facebook','facebook.com'),('tiktok-business','tiktok.com')]]
    before=[e['row'](i) for i in successful]
    e['remote']['old-youtube']={'id':'old-youtube','state':'ERROR','error':'provider unspecified failure'}
    payload=e['body'](identity)
    first=e['client'].post(e['base'],json=payload)
    assert first.status_code==200,first.text
    assert first.json()['items'][0]['state']=='sending'
    assert len(e['jobs'])==1
    e['jobs'][0]()
    assert e['sent']==['youtube-1'] and [e['row'](i) for i in successful]==before
    duplicate=e['client'].post(e['base'],json=payload)
    assert duplicate.status_code==200 and len(e['jobs'])==1
    with closing(p._db()) as db:
        audit=db.execute('SELECT * FROM publication_retries').fetchone()
    assert audit['previous_remote_id']=='old-youtube' and audit['previous_state']=='unconfirmed' and audit['actor_name']=='测试编辑'


@pytest.mark.parametrize('remote_state,link,expected',[('PUBLISHED','https://youtube.com/watch?v=known','published'),('PUBLISHED',None,'submitted'),('QUEUE',None,'submitted'),('DRAFT',None,'draft')])
def test_reconcile_success_or_in_progress_before_retry_never_reposts(retry_env,remote_state,link,expected):
    e=retry_env;identity=e['seed']();payload=e['body'](identity)
    e['remote']['old-youtube']={'id':'old-youtube','state':remote_state,'releaseURL':link}
    response=e['client'].post(e['base'],json=payload)
    assert response.status_code==200 and response.json()['items'][0]['state']==expected
    assert not e['jobs']
    if remote_state=='PUBLISHED' and not link:assert e['row'](identity)['error_code']=='awaiting_public_link'


def test_unchanged_error_keeps_retry_revision_stable(retry_env):
    e=retry_env;identity=e['seed']();before=e['row'](identity)
    e['remote']['old-youtube']={'id':'old-youtube','state':'ERROR','error':'unknown provider error'}
    p._refresh([before]);p._refresh([e['row'](identity)])
    assert e['row'](identity)==before and p._retry_token(e['row'](identity))==p._retry_token(before)


def test_stale_refresh_does_not_overwrite_new_retry_state(retry_env):
    e=retry_env;identity=e['seed']();old=e['row'](identity)
    p._store(identity,'sending')
    e['remote']['old-youtube']={'id':'old-youtube','state':'ERROR','error':'old failure'}
    p._refresh([old])
    assert e['row'](identity)['state']=='sending'


def test_replayed_old_confirmation_cannot_retry_a_new_failure(retry_env):
    e=retry_env;identity=e['seed']();payload=e['body'](identity)
    assert e['client'].post(e['base'],json=payload).status_code==200
    p._store(identity,'unconfirmed',remote_id='new-attempt',error=ERROR,error_code='unconfirmed')
    replay=e['client'].post(e['base'],json=payload)
    assert replay.status_code==409 and len(e['jobs'])==1


def test_concurrent_confirmation_creates_only_one_retry(retry_env):
    e=retry_env;identity=e['seed']();payload=e['body'](identity)
    with ThreadPoolExecutor(max_workers=4) as pool:responses=list(pool.map(lambda _:e['client'].post(e['base'],json=payload),range(4)))
    assert all(r.status_code==200 for r in responses)
    assert len(e['jobs'])==1


def test_unknown_with_public_link_is_not_retryable(retry_env):
    e=retry_env;identity=e['seed'](link='https://youtube.com/watch?v=exists')
    assert not p._public(e['row'](identity))['retry_confirmation_required']
    response=e['client'].post(e['base'],json=e['body'](identity))
    assert response.status_code==200 and not e['jobs']


def test_future_cooldown_and_review_block_are_not_bypassed(retry_env):
    e=retry_env;identity=e['seed']()
    with closing(p._db()) as db,db:db.execute('UPDATE publications SET retry_at=? WHERE id=?',((p._now()+timedelta(hours=1)).isoformat(),identity))
    assert not p._public(e['row'](identity))['retry_confirmation_required']
    assert e['client'].post(e['base'],json=e['body'](identity)).status_code==200 and not e['jobs']
    (e['folder']/'work.json').write_text(json.dumps({'pushed':True,'review':{'state':'block'}}))
    assert e['client'].post(e['base'],json=e['body'](identity,review_confirmed=True)).status_code==409
    assert not e['jobs']
