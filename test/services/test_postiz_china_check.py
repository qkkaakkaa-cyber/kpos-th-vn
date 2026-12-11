from contextlib import closing
from copy import deepcopy
import json
import pytest
from app.services import postiz_auto_facebook as auto,postiz_auto_rules as rules,mobile_postiz as postiz
from test.services.test_postiz_auto_facebook import setup,NOW,CHANNEL,candidate,prepared,draft_and_material


def verdict(draft,material):
    return {'safe':True,'confidence':98,'checks':{'identity':True,'company_background':True,'attribution':True},
            'claims':[{'text':'中国游客','source_id':1,'quote':material[0]['text'][:40]}]}


def china_draft():
    draft,material=draft_and_material()
    draft['title']='泰国天气提醒中国游客留意降雨'
    material[0]['text']='泰国气象局提醒中国游客出行前留意天气、道路和官方通知。'+material[0]['text']
    return draft,material


def test_detects_chinese_traditional_english_and_thai_but_not_newsroom_footer():
    for text in ('中国游客天气提醒','中资企业参加社区活动','華裔居民','Chinese visitors','China-owned company','ประชาชนชาวจีน'):
        assert rules.china_related(text)
    assert not rules.china_related('泰国中文社11月19日报道','曼谷地铁调整运营','中暑天气提醒')


def test_requires_strict_verdict_and_verbatim_identity_evidence():
    draft,material=china_draft();clean={'title':draft['title'],'body':'\n'.join(x['text'] for x in draft['facts'])}
    result=verdict(draft,material)
    assert rules.validate_china_check(result,clean,material)['safe']
    for field,value in [('safe','true'),('confidence',94),('confidence',True),('claims',[])]:
        bad=deepcopy(result);bad[field]=value
        with pytest.raises(rules.AutoReject):rules.validate_china_check(bad,clean,material)
    bad=deepcopy(result);bad['checks']['identity']='true'
    with pytest.raises(rules.AutoReject):rules.validate_china_check(bad,clean,material)
    bad=deepcopy(result);bad['claims'][0]['quote']='来源正文不存在的国籍身份证明'
    with pytest.raises(rules.AutoReject):rules.validate_china_check(bad,clean,material)
    bad=deepcopy(result);bad['claims'][0]['text']='中国籍李某'
    with pytest.raises(rules.AutoReject):rules.validate_china_check(bad,clean,material)


def test_china_draft_gets_extra_automated_check_without_human_step(setup,monkeypatch):
    from app.services import mobile_tuwen_editorial as editorial
    draft,material=china_draft();answers=iter([draft,{'safe':True},verdict(draft,material)]);calls=[]
    monkeypatch.setattr(auto,'_material',lambda _:material)
    monkeypatch.setattr(editorial,'_ask',lambda prompt,**kw:(calls.append(prompt) or next(answers)))
    c=candidate();c['title']='泰国天气提醒中国游客'
    result=auto.prepare(c)
    assert len(calls)==3 and '国籍' in calls[-1]
    assert result['china_related'] and auto._checked_for_publish(c,result)
    assert auto._reserve(c,result,CHANNEL,NOW,auto.settings(),'08:40')
    # A source or draft change invalidates the existing automated check.
    for field,value in [('message',result['message']+'另有新情况。'),('images',['https://thais.com/changed.jpg'])]:
        changed=deepcopy(result);changed[field]=value
        assert not auto._checked_for_publish(c,changed)
    changed=deepcopy(result);changed['china_check']['claims']=[]
    assert not auto._checked_for_publish(c,changed)


def test_source_only_signal_cannot_be_omitted_to_bypass_check(setup,monkeypatch):
    from app.services import mobile_tuwen_editorial as editorial
    draft,material=draft_and_material();material[0]['text']+=' 本通知也适用于中国游客。'
    answers=iter([draft,{'safe':True},{'safe':True,'confidence':98,'checks':{'identity':True,'company_background':True,'attribution':True},'claims':[]}])
    monkeypatch.setattr(auto,'_material',lambda _:material)
    monkeypatch.setattr(editorial,'_ask',lambda *a,**kw:next(answers))
    result=auto.prepare(candidate())
    assert result['china_related'] and result['source_checks'][0]['china_related']
    assert auto._checked_for_publish(candidate(),result)
    changed=deepcopy(result);changed.pop('china_check');changed['china_related']=False
    assert not auto._checked_for_publish(candidate(),changed)


def test_regular_news_keeps_two_checks_and_old_cached_drafts_cannot_send(setup,monkeypatch):
    from app.services import mobile_tuwen_editorial as editorial
    draft,material=draft_and_material();answers=iter([draft,{'safe':True}]);calls=[]
    monkeypatch.setattr(auto,'_material',lambda _:material)
    monkeypatch.setattr(editorial,'_ask',lambda prompt,**kw:(calls.append(prompt) or next(answers)))
    result=auto.prepare(candidate())
    assert len(calls)==2 and not result['china_related']
    old=deepcopy(result);old.pop('policy_version')
    with pytest.raises(rules.AutoReject):auto._reserve(candidate(),old,CHANNEL,NOW,auto.settings(),'08:40')
    with closing(auto.db()) as db:assert db.execute('SELECT COUNT(*) FROM publications').fetchone()[0]==0


def test_failed_china_check_is_not_reserved_and_reminds_once(setup,monkeypatch):
    from app.services import mobile_tuwen_editorial as editorial
    draft,material=china_draft();answers=iter([draft,{'safe':True},{'safe':False,'confidence':30}])
    monkeypatch.setattr(auto,'_material',lambda _:material)
    monkeypatch.setattr(editorial,'_ask',lambda *a,**kw:next(answers))
    c=candidate();c['title']='中国游客天气出行提醒'
    with pytest.raises(rules.AutoReject) as exc:auto.prepare(c)
    auto._remember(c,'skipped',str(exc.value),NOW)
    auto._remember(c,'skipped',str(exc.value),NOW)
    data=auto.status();assert data['unread_alerts']==1
    alert=data['alerts'][0];assert alert['kind']=='china_check' and '身份' in alert['reason']
    auto.acknowledge_alert(alert['id']);assert auto.status()['unread_alerts']==0
    auto._remember(c,'skipped',str(exc.value),NOW);assert auto.status()['unread_alerts']==0
    auto._remember(c,'ready','自动核对通过',NOW,prepared());assert not auto.status()['alerts']
    with closing(auto.db()) as db:assert db.execute('SELECT COUNT(*) FROM publications').fetchone()[0]==0


def test_platform_failure_reminder_is_persisted_and_ack_is_not_resume(setup):
    record=auto._reserve(candidate(),prepared(),CHANNEL,NOW,auto.settings(),'08:40')
    postiz._store(record,'quota_exceeded',error='Facebook额度不足')
    auto._pause_on_errors();data=auto.status()
    assert data['unread_alerts']==2 and data['pause_reason']=='Facebook额度不足'
    for alert in data['alerts']:auto.acknowledge_alert(alert['id'])
    assert auto.status()['unread_alerts']==0
    assert auto.status()['pause_reason']=='Facebook额度不足'
    assert auto.settings()['enabled']


def test_notification_ack_requires_admin_and_trusted_origin(setup,monkeypatch):
    from app.services import kpos_admin as admin
    from starlette.applications import Starlette
    from starlette.testclient import TestClient
    def session(request):
        if request.headers.get('X-Test-Admin')!='yes':raise admin.AdminError(401,'请先登录。')
    monkeypatch.setattr(admin,'_session',session)
    auto._alert('example','system','提醒','待查看')
    alert=auto.status()['alerts'][0]
    with TestClient(Starlette(routes=postiz.routes)) as client:
        url='/admin-api/publishing/auto-facebook';body={'action':'acknowledge_alert','id':alert['id']}
        assert client.post(url,json=body).status_code==401
        assert client.post(url,headers={'X-Test-Admin':'yes','Origin':'https://evil.example'},json=body).status_code==403
        response=client.post(url,headers={'X-Test-Admin':'yes','Origin':'https://kpos.com'},json=body)
        assert response.status_code==200 and response.json()['unread_alerts']==0
        assert response.json()['enabled']


def test_china_article_is_published_automatically_after_checks_without_review_api(setup,monkeypatch):
    from contextlib import nullcontext
    from app.services import mobile_tuwen_editorial as editorial
    draft,material=china_draft();answers=iter([draft,{'safe':True},verdict(draft,material)])
    c=candidate();c['title']='泰国南部暴雨预警提醒中国游客注意出行'
    monkeypatch.setattr(auto,'collect',lambda _:[c])
    monkeypatch.setattr(auto,'_material',lambda _:material)
    monkeypatch.setattr(editorial,'_ask',lambda *a,**kw:next(answers))
    monkeypatch.setattr(postiz,'_client',lambda _:nullcontext(None))
    monkeypatch.setattr(postiz,'_channels',lambda *a:[CHANNEL])
    monkeypatch.setattr(postiz,'_refresh',lambda *_:None)
    sent=[]
    monkeypatch.setattr(auto,'_send',lambda c,p,ch,record,key:sent.append(record))
    result=auto.run(moment=NOW)
    assert result['state']=='submitted' and len(sent)==1
    with closing(auto.db()) as db:assert db.execute('SELECT COUNT(*) FROM auto_fb_attempts').fetchone()[0]==1


def test_unavailable_china_check_never_posts_and_leaves_an_unread_reminder(setup,monkeypatch):
    from contextlib import nullcontext
    from app.services import mobile_tuwen_editorial as editorial
    draft,material=china_draft();answers=iter([draft,{'safe':True}])
    def ask(*a,**kw):
        try:return next(answers)
        except StopIteration:raise TimeoutError('test-only checker timeout')
    c=candidate();c['title']='泰国南部暴雨预警提醒中国游客注意出行'
    monkeypatch.setattr(auto,'collect',lambda _:[c])
    monkeypatch.setattr(auto,'_material',lambda _:material)
    monkeypatch.setattr(editorial,'_ask',ask)
    monkeypatch.setattr(postiz,'_client',lambda _:nullcontext(None))
    monkeypatch.setattr(postiz,'_channels',lambda *a:[CHANNEL])
    monkeypatch.setattr(postiz,'_refresh',lambda *_:None)
    monkeypatch.setattr(auto,'_send',lambda *a:pytest.fail('Unverified article must never be sent'))
    assert auto.run(moment=NOW)['state']=='waiting'
    data=auto.status();assert data['unread_alerts']==1 and '暂不可用' in data['alerts'][0]['reason']
    with closing(auto.db()) as db:assert db.execute('SELECT COUNT(*) FROM publications').fetchone()[0]==0
