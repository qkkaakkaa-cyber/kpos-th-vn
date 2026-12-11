from contextlib import closing
from datetime import datetime,timedelta,timezone
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import httpx
import pytest
from app.services import postiz_auto_facebook as auto,postiz_auto_rules as rules,mobile_postiz as postiz

NOW=datetime(2026,11,19,8,40,tzinfo=rules.ZONE)
CHANNEL={'id':'facebook-1','name':'泰国中文社','platform':'facebook','draft_only':False}

def source(url='https://www.tmd.go.th/notice',id=1,at=NOW):
    return {'id':id,'url':url,'published_at':at.isoformat(),'body_available':True,'state':'inbox','title':'泰国气象局天气提醒'}

def candidate(n=1,kind='routine',event=None):
    return {'identity':f'brain:{n}','event_id':event or n,'title':f'泰国第{n}府发生火灾' if kind=='breaking' else f'泰国第{n}府公交票制改革','kind':kind,
            'independent_sources':4,'source_url':f'https://thais.com/news-{300000+n}/','published_at':NOW.isoformat(),'sources':[source()]}

def prepared(n=1):
    return {'title':f'泰国第{n}府火灾及公共交通消息','message':f'泰国第{n}府发布消息。','images':['https://thaipbs.or.th/news-photo.jpg'],'image_checks':[{'url':'https://thaipbs.or.th/news-photo.jpg','safe':True}],'policy_version':auto.DRAFT_VERSION}

@pytest.fixture
def setup(tmp_path,monkeypatch):
    monkeypatch.setenv('KPOS_WORKSPACE','th')
    monkeypatch.setattr(postiz.utils,'root_dir',lambda:str(tmp_path))
    monkeypatch.setattr(postiz,'_config',lambda:('test-key',{'facebook':CHANNEL['id']}))
    monkeypatch.setattr(auto,'now',lambda:NOW)
    monkeypatch.setattr(auto,'_site_feed',lambda moment:[])
    monkeypatch.setattr(auto,'_article_images',lambda *a: (['https://thaipbs.or.th/news-photo.jpg'],[{'url':'https://thaipbs.or.th/news-photo.jpg','safe':True}]))
    auto.configure({'enabled':True})
    yield


def test_source_age_and_independence():
    rows=[source(),source('https://thairath.co.th/story',2,NOW-timedelta(hours=3)),
          source('https://matichon.co.th/future',3,NOW+timedelta(seconds=1)),source('https://evil.example/story',4)]
    assert len(rules.fresh_sources(rows,NOW))==1
    assert rules.corroborated([rows[0]])
    assert not rules.corroborated([source('https://sports.matichon.co.th/a'),source('https://matichon.co.th/b',2)])
    assert not rules.corroborated([source('https://thais.com/news-123/'),source('https://matichon.co.th/b',2)])
    assert not rules.corroborated([source('https://thaipbsworld.com/a'),source('https://thaipbs.or.th/b',2)])
    assert rules.corroborated([source('https://thairath.co.th/a'),source('https://matichon.co.th/b',2)])
    assert not rules.trusted('https://tmd.go.th.evil.example/x')


def test_slots_and_notice_dates():
    assert rules.slot(NOW)=='08:30'
    assert rules.slot(NOW+timedelta(minutes=11)) is None
    assert rules.notice_expired('曼谷11月18日计划停电',NOW)
    assert not rules.notice_expired('曼谷11月19至20日计划停电',NOW)
    assert not rules.notice_expired('曼谷11月30日至12月2日展览活动',NOW)
    assert rules.candidate_kind('普吉警方逮捕涉嫌诈骗的中国女子')=='routine'
    assert rules.candidate_kind('曼谷火灾紧急疏散')=='breaking'
    assert rules.candidate_kind('曼谷计划停电通知')=='routine'


def draft_and_material():
    text='泰国气象局提醒南部地区有降雨，居民出行前应留意天气和道路情况，前往海边和山区活动的人士应关注官方后续通知，合理安排出行时间。'
    row={**source(),'text':text}
    draft={'suitable':True,'local_relevance':True,'confidence':96,'category':'weather','event_is_current':True,
           'title':'泰国气象局提醒南部出行留意降雨','facts':[
               {'text':text,'evidence':[{'source_id':1,'quote':text[:35]}]},
               {'text':'民众出行应关注气象部门的后续通知，根据天气与道路情况合理安排行程，海边和山区活动也应提前留意相关信息。','evidence':[{'source_id':1,'quote':text[12:]}]}]}
    return draft,[row]


def test_factual_draft_requires_exact_evidence():
    draft,material=draft_and_material()
    assert rules.validate_draft(draft,material,breaking=True)['category']=='weather'
    bad=deepcopy(draft);bad['facts'][0]['evidence'][0]['quote']='来源没有说过的这一句通知内容'
    with pytest.raises(rules.AutoReject):rules.validate_draft(bad,material,breaking=True)
    bad=deepcopy(draft);bad['facts'][0]['text']+='确认有999人受伤。'
    with pytest.raises(rules.AutoReject):rules.validate_draft(bad,material,breaking=False)
    bad=deepcopy(draft);bad['facts'][0]['evidence'][0]['quote']='！'*15
    with pytest.raises(rules.AutoReject):rules.validate_draft(bad,material,breaking=False)
    bad=deepcopy(draft);bad['suitable']='true'
    with pytest.raises(rules.AutoReject):rules.validate_draft(bad,material,breaking=False)
    with pytest.raises(rules.AutoReject):rules.validate_draft(draft,material,breaking=False,previous='旧稿')


def test_hot_missing_notice_not_blocked_by_crime_and_resolves(setup):
    item={'id':12,'title':'普吉警方逮捕涉嫌诈骗的女子'}
    sources=[source('https://thairath.co.th/a'),source('https://matichon.co.th/b',2),source('https://thaipbs.or.th/c',3)]
    auto.collection_notices([(item,sources,[])],NOW)
    auto.collection_notices([(item,sources,[])],NOW+timedelta(minutes=5))
    notices=auto.status()['collection_notices'];assert len(notices)==1
    assert notices[0]['kind']=='collect' and notices[0]['brain_url']=='/brain/12'
    outputs=[{'url':'https://thais.com/news-400000/','published_at':(NOW+timedelta(minutes=10)).isoformat()}]
    auto.collection_notices([(item,sources,outputs)],NOW+timedelta(minutes=15))
    assert auto.status()['collection_notices']==[]
    fresh=[{**row,'published_at':(NOW+timedelta(hours=2)).isoformat()} for row in sources]
    auto.collection_notices([(item,fresh,outputs)],NOW+timedelta(hours=2))
    assert auto.status()['collection_notices'][0]['kind']=='update'
    auto.collection_notices([],NOW+timedelta(days=2))
    assert auto.status()['collection_notices']==[]


def test_one_outlet_reposts_do_not_create_hot_reminder(setup):
    auto.collection_notices([({'id':2,'title':'热门赛事'},[source('https://matichon.co.th/a'),source('https://sports.matichon.co.th/b',2),source('https://matichon.co.th/c',3)],[])],NOW)
    assert not auto.status()['collection_notices']


def test_reservation_concurrent_exactly_once_and_manual_dedup(setup):
    def reserve(_):return auto._reserve(candidate(),prepared(),CHANNEL,NOW,auto.settings(),'08:40')
    with ThreadPoolExecutor(max_workers=4) as pool:results=list(pool.map(reserve,range(4)))
    assert len([x for x in results if x])==1
    with closing(auto.db()) as db,db:
        db.execute("INSERT INTO publications(id,content_id,channel,state,created_at) VALUES('manual',?,?,'published',?)",(candidate(2)['source_url'],CHANNEL['id'],NOW.isoformat()))
    assert auto._reserve(candidate(2),prepared(2),CHANNEL,NOW+timedelta(hours=1),auto.settings(),'09:40') is None


def test_hard_cap_includes_fx_and_breaking(setup):
    auto._setting('daily_fx_enabled','1')
    config=auto.settings();config['daily_limit']=2
    assert auto._reserve(candidate(),prepared(),CHANNEL,NOW.replace(hour=21),config,'21:00')
    assert auto._reserve({**candidate(2,'breaking'),'published_at':NOW.replace(hour=22).isoformat()},prepared(2),CHANNEL,NOW.replace(hour=22),config,'breaking') is None
    assert auto.status()['today']==1


def test_same_event_gap_and_limit(setup):
    config=auto.settings()
    assert auto._reserve(candidate(1,'breaking',50),prepared(),CHANNEL,NOW,config,'breaking')
    with pytest.raises(rules.AutoReject):auto._previous(candidate(2,'breaking',50),NOW+timedelta(minutes=40))
    assert auto._previous(candidate(2,'breaking',50),NOW+timedelta(hours=1))
    assert auto._reserve(candidate(2,'breaking',50),prepared(2),CHANNEL,NOW+timedelta(hours=1),config,'breaking')
    assert auto._reserve(candidate(3,'breaking',50),prepared(3),CHANNEL,NOW+timedelta(hours=2),config,'breaking') is None


def test_verified_hot_story_can_use_second_slot_after_ten_minutes(setup):
    config=auto.settings()
    base=NOW.replace(hour=9,minute=0)
    first={**candidate(),'title':'清迈医院公布新门诊安排','published_at':base.isoformat()}
    hot={**candidate(2),'title':'曼谷轨道交通共同票制公布','recent_independent_sources':3,
         'independent_sources':3,'published_at':base.isoformat()}
    ordinary={**candidate(3),'title':'泰南渔民就捕捞规定提出意见','independent_sources':0,'published_at':base.isoformat()}
    for t in (base.replace(hour=6,minute=30),base.replace(hour=7),base.replace(hour=8)):
        assert auto._reserve({**hot,'identity':f'other:{t}','published_at':t.isoformat()},
                             {**prepared(2),'title':hot['title']},CHANNEL,t,config,'ignored') is None
    assert auto._reserve(first,{**prepared(),'title':first['title']},CHANNEL,base,config,'ignored')
    assert auto._reserve(hot,{**prepared(2),'title':hot['title']},CHANNEL,base+timedelta(minutes=9),config,'ignored') is None
    with pytest.raises(rules.AutoReject):
        auto._reserve(ordinary,{**prepared(3),'title':ordinary['title']},CHANNEL,base+timedelta(minutes=10),config,'ignored')
    assert auto._reserve(hot,{**prepared(2),'title':hot['title']},CHANNEL,base+timedelta(minutes=10),config,'ignored')
    with closing(auto.db()) as conn:
        assert [r['slot'] for r in conn.execute('SELECT slot FROM auto_fb_attempts ORDER BY created_at')]==['09:00','hot:09:00']


def test_collection_counts_unique_recent_reporting_outlets(setup,monkeypatch):
    from app.services import news_brain as brain,news_feed
    item={'id':7,'title':'曼谷轨道交通共同票制公布','summary':''}
    outlets=[('matichon.co.th',0),('sports.matichon.co.th',1),('thairath.co.th',2),('thaipbs.or.th',3),('sanook.com',9)]
    sources=[source(f'https://{domain}/news/{n}',n,NOW-timedelta(hours=hours))
             for n,(domain,hours) in enumerate(outlets,1)]
    monkeypatch.setattr(brain,'read',lambda fn:(fn(None),{}))
    monkeypatch.setattr(brain,'events_in_range',lambda *_,**kw:[item])
    monkeypatch.setattr(brain,'events',lambda *_,**kw:[item])
    monkeypatch.setattr(brain,'event',lambda *_,**kw:{'outputs':[]})
    monkeypatch.setattr(brain,'sources',lambda *_,**kw:sources)
    monkeypatch.setattr(news_feed,'load_feeds',lambda:{})
    row,=auto.collect(NOW)
    assert (row['independent_sources'],row['recent_independent_sources'])==(4,3)
    assert rules.hot_pickup(row)


def test_shutdown_checks_again_before_post(setup,monkeypatch):
    record=auto._reserve(candidate(),prepared(),CHANNEL,NOW,auto.settings(),'08:40')
    enabled=iter([True,False]);requests=[]
    def fake(req):requests.append(req);return httpx.Response(200,json=[])
    monkeypatch.setattr(postiz,'_client',lambda key:httpx.Client(transport=httpx.MockTransport(fake)))
    postiz._send(record,'test-key',CHANNEL,'正文',None,[],'',None,can_publish=lambda:next(enabled))
    with closing(auto.db()) as db:row=db.execute('SELECT state FROM publications WHERE id=?',(record,)).fetchone()
    assert row['state']=='skipped' and not requests


def test_pause_quota_and_explicit_resume(setup):
    record=auto._reserve(candidate(),prepared(),CHANNEL,NOW,auto.settings(),'08:40')
    postiz._store(record,'quota_exceeded',error='额度不足')
    auto._pause_on_errors();assert auto.status()['pause_reason']=='额度不足'
    with closing(auto.db()) as db,db:db.execute("UPDATE publications SET created_at=? WHERE id=?",((NOW-timedelta(hours=1)).astimezone(timezone.utc).isoformat(),record))
    auto.configure({'enabled':True});auto._pause_on_errors()
    assert not auto.status()['pause_reason']


def test_disabled_keeps_intake_scan_without_publishing(setup,monkeypatch):
    called=[]
    auto.configure({'enabled':False})
    monkeypatch.setattr(auto,'collect',lambda now:called.append('scan') or [candidate()])
    monkeypatch.setattr(postiz,'_client',lambda *_:pytest.fail('must not contact publishing API'))
    assert auto.run()['state']=='disabled'
    assert auto.run(publish=False)['state']=='preview'
    assert called==['scan','scan']


def test_vietnam_untouched_and_settings_strict(setup,monkeypatch):
    with pytest.raises(ValueError):auto.configure({'enabled':'yes'})
    assert auto.configure({'daily_limit':50})['daily_limit']==50
    with pytest.raises(ValueError):auto.configure({'daily_limit':51})
    monkeypatch.setenv('KPOS_WORKSPACE','vn')
    monkeypatch.setattr(auto,'collect',lambda *_:pytest.fail('Vietnam must not scan'))
    assert auto.run()['state']=='disabled'
    with pytest.raises(ValueError):auto.configure({'enabled':True})


def test_admin_panel_requires_admin_and_origin(setup,monkeypatch):
    from app.services import kpos_admin as admin
    from starlette.applications import Starlette
    from starlette.testclient import TestClient
    def session(request):
        if request.headers.get('X-Test-Admin')!='yes':raise admin.AdminError(401,'请先登录。')
    monkeypatch.setattr(admin,'_session',session)
    with TestClient(Starlette(routes=postiz.routes)) as client:
        url='/admin-api/publishing/auto-facebook'
        assert client.get(url).status_code==401
        assert client.get(url+'/panel').status_code==401
        assert client.get(url,headers={'X-Test-Admin':'yes'}).json()['enabled']
        assert '热门稿件' in client.get(url+'/panel',headers={'X-Test-Admin':'yes'}).text
        assert client.post(url,headers={'X-Test-Admin':'yes','Origin':'https://evil.example'},json={'enabled':False}).status_code==403
        assert client.post(url,headers={'X-Test-Admin':'yes','Origin':'https://kpos.com'},json={'enabled':False}).json()['enabled'] is False


def test_missing_brain_still_uses_own_feed_and_reports_scan_error(setup,monkeypatch):
    from app.services import news_brain as brain,news_feed
    def unavailable(*_):raise brain.Unavailable('snapshot unavailable')
    monkeypatch.setattr(brain,'read',unavailable)
    monkeypatch.setattr(news_feed,'load_feeds',lambda:{'latest':[{'url':'https://thais.com/news-345678/','date':NOW.isoformat(),'title':'泰国气象部门发布天气出行提醒'}]})
    rows=auto.collect(NOW)
    assert len(rows)==1 and rows[0]['source_url']=='https://thais.com/news-345678/'
    assert auto.status()['brain_error']


def test_intake_scans_excluded_news_without_auto_publishing(setup,monkeypatch):
    from app.services import news_brain as brain,news_feed
    item={'id':5,'title':'普吉警方逮捕涉嫌诈骗的女子','summary':''}
    sources=[{**row,'body_available':False} for row in [source('https://thairath.co.th/a'),source('https://matichon.co.th/b',2),source('https://thaipbs.or.th/c',3)]]
    monkeypatch.setattr(brain,'read',lambda fn:(fn(None),{}))
    monkeypatch.setattr(brain,'events_in_range',lambda *_,**kw:[item])
    monkeypatch.setattr(brain,'events',lambda *_,**kw:[item])
    monkeypatch.setattr(brain,'event',lambda *_,**kw:{'outputs':[]})
    monkeypatch.setattr(brain,'sources',lambda *_,**kw:sources)
    monkeypatch.setattr(news_feed,'load_feeds',lambda:{})
    assert auto.collect(NOW)==[]
    assert len(auto.status()['collection_notices'])==1


def test_integrations_auth_failure_pauses_without_post(setup,monkeypatch):
    monkeypatch.setattr(auto,'collect',lambda *_:[{**candidate(),'title':'气象厅发布泰国南部暴雨预警'}])
    def reject(request):return httpx.Response(401,json={'error':'expired'})
    monkeypatch.setattr(postiz,'_client',lambda key:httpx.Client(transport=httpx.MockTransport(reject)))
    assert auto.run(moment=NOW)['state']=='paused'
    assert '授权' in auto.status()['pause_reason']


def test_deployed_worker_can_read_thai_brain_snapshot():
    """The worker needs its own snapshot setting; web-process preflight is insufficient."""
    from pathlib import Path
    import shlex
    unit=Path(__file__).resolve().parents[2]/'deployment/auto-facebook-20261119/kpos-auto-facebook.service'
    env={}
    for line in unit.read_text().splitlines():
        if line.startswith('Environment='):
            env.update(value.split('=',1) for value in shlex.split(line.partition('=')[2]))
    assert env['KPOS_WORKSPACE']=='th'
    assert env['KPOS_BRAIN_SNAPSHOT']=='/opt/kpos-tools-pilot/state/brain.sqlite'
    assert 'app.services.postiz_auto_facebook tick' in unit.read_text()
