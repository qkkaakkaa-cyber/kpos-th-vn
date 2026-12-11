from contextlib import closing, nullcontext
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import hashlib
import json
import sqlite3

import pytest

from app.services import postiz_morning as morning, postiz_auto_facebook as auto
from app.services import postiz_auto_rules as rules, news_brain as brain, mobile_postiz as postiz
from test.services.test_postiz_auto_facebook import setup, CHANNEL, candidate, prepared, NOW

DAY=date(2026,11,20)


def at(hour,minute=0):
    return datetime(2026,11,20,hour,minute,tzinfo=rules.ZONE)


def items(count=10):
    return [{'event_ids':[i], 'headline':f'泰国天气与出行消息第{i}条',
             'brief':'气象部门提醒民众留意降雨，前往山区和海边活动时应关注后续通知。',
             'rank':i, 'category':'weather', 'evidence':[]} for i in range(1,count+1)]


def sealed(language='zh'):
    cover=morning.root()/f'test-{language}.png';cover.write_bytes(b'cover')
    title,message=morning.caption(DAY,items(),language)
    p={'day':DAY.isoformat(),'language':language,'version':morning.VERSION,'policy_version':auto.DRAFT_VERSION,
       'title':title,'message':message,'body':'已核对的天气简报','items':items(),'source_time':at(0).isoformat(),
       'source_checks':[{'published_at':(at(0)-timedelta(hours=1)).isoformat()}],
       'cover_file':str(cover),'cover_sha256':hashlib.sha256(cover.read_bytes()).hexdigest(),
       'media':{'id':'cover-id','path':'https://media.example/cover.png'},'media_channel':CHANNEL['id']}
    p['source_time']=p['source_checks'][0]['published_at']
    p['digest_check']={'safe':True,'fingerprint':morning.fingerprint(p)}
    return p


def save(p):
    with closing(morning.db()) as conn,conn:
        conn.execute('INSERT INTO morning_briefs_v2(day,language,prepared,prepared_at) VALUES(?,?,?,?)',
                     (p['day'],p['language'],json.dumps(p),at(5).isoformat()))


def test_window_is_previous_thai_calendar_day():
    start,end=morning.window(DAY)
    assert start.isoformat()=='2026-11-19T00:00:00+07:00'
    assert end.isoformat()=='2026-11-20T00:00:00+07:00'
    assert start.astimezone(timezone.utc).hour==17


def test_rank_merges_event_aliases_and_deduplicates_urls_in_half_open_window(monkeypatch):
    db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row;db.executescript(brain.SCHEMA)
    for identity,merged in ((1,None),(2,1),(3,None),(4,4)):
        db.execute("INSERT INTO events(id,title,summary,category,website_state,merged_into,search_text) VALUES(?,?,'','society','missing',?,'')",(identity,f'事件{identity}',merged))
    rows=[(1,1,'https://www.tmd.go.th/a','a',at(0)-timedelta(days=1),'inbox'),
          (2,2,'https://www.tmd.go.th/a','a',at(0)-timedelta(hours=1),'inbox'),
          (3,2,'https://matichon.co.th/b','b',at(0)-timedelta(hours=2),'inbox'),
          (4,3,'https://www.tmd.go.th/too-new','new',at(0),'inbox'),
          (5,3,'https://www.tmd.go.th/too-old','old',at(0)-timedelta(days=1,seconds=1),'inbox'),
          (6,3,'https://www.tmd.go.th/filtered','filtered',at(0)-timedelta(hours=1),'filtered'),
          (7,4,'https://www.tmd.go.th/cycle','cycle',at(0)-timedelta(hours=1),'inbox')]
    for identity,event,url,key,stamp,state in rows:
        db.execute("INSERT INTO sources(id,event_id,state,title,title_zh,outlet,media_key,lang,url,url_key,image_url,published_at,body_available,search_text) VALUES(?,?,?,'通知','','','media','th',?,?,'',?,1,'')",(identity,event,state,url,key,stamp.isoformat()))
    result=morning.rank(db,DAY)
    assert len(result)==1 and result[0]['event_id']==1 and result[0]['reports']==2
    assert result[0]['rank']==1


@pytest.mark.parametrize('language,hour,minute',[('th',6,30),('zh',7,0)])
def test_language_windows_with_timezone_and_no_late_catchup(language,hour,minute):
    when=at(hour,minute)
    assert morning.in_publish_window(language,when)
    assert morning.in_publish_window(language,when.astimezone(timezone.utc))
    assert morning.in_publish_window(language,when+timedelta(minutes=9))
    assert not morning.in_publish_window(language,when-timedelta(seconds=1))
    assert not morning.in_publish_window(language,when+timedelta(minutes=10))
    assert not morning.in_publish_window(language,at(15))


@pytest.mark.parametrize('count',[10,15])
def test_full_caption_has_each_headline_and_description_without_external_link(count):
    title,message=morning.caption(DAY,items(count),'zh')
    assert title=='泰国一分钟早读｜11月20日'
    assert '星期五' in message and '回看11月19日' in message
    for n,item in enumerate(items(count),1):assert f'{n}. '+item['headline']+'\n'+item['brief'] in message
    assert 'http' not in message


def test_thai_caption_has_local_weekday_buddhist_year_and_all_details():
    title,message=morning.caption(DAY,[{'headline':'ฝนตกในภาคใต้','brief':'กรมอุตุนิยมวิทยาเตือนให้ประชาชนระวังฝนตกหนัก'}]*10,'th')
    assert '2569' in title and 'พฤศจิกายน' in title
    assert 'วันศุกร์' in message and 'เมื่อวาน' in message
    assert '10. ฝนตกในภาคใต้\nกรมอุตุนิยมวิทยา' in message
    assert '农历' not in message and 'http' not in message


def test_cover_shows_six_teasers_while_caption_retains_ten(setup,monkeypatch):
    from app.services import morning_brief_image as image
    from PIL import ImageDraw, Image
    resources=Path(__file__).resolve().parents[2]/'resource'
    monkeypatch.setattr(image.utils,'resource_dir',lambda name:str(resources/name))
    original=ImageDraw.ImageDraw.text;drawn=[]
    def record(self,xy,value,*args,**kwargs):
        drawn.append(value);return original(self,xy,value,*args,**kwargs)
    monkeypatch.setattr(ImageDraw.ImageDraw,'text',record)
    cover=image.render(DAY,items(),morning.root()/'cover-test.png')
    assert Image.open(cover).size==(1080,1350)
    assert all(i['headline'] in drawn for i in items()[:6])
    assert all(i['headline'] not in drawn for i in items()[6:])
    assert any('完整10条' in text for text in drawn)


def test_cover_and_full_text_tampering_invalidates_preparation(setup):
    p=sealed();c=morning.candidate(p)
    assert auto._checked_for_publish(c,p)
    changed=deepcopy(p);changed['items'][0]['brief']='未经核实的新描述'
    assert not auto._checked_for_publish(c,changed)
    Path(p['cover_file']).write_bytes(b'wrong image')
    assert not auto._checked_for_publish(c,p)


def test_source_outside_yesterday_or_duplicate_event_is_rejected_even_when_resealed(setup):
    p=sealed()
    for change in ('date','duplicate'):
        bad=deepcopy(p)
        if change=='date':bad['source_checks'][0]['published_at']=at(0).isoformat()
        else:bad['items'][1]['event_ids']=bad['items'][0]['event_ids']
        bad['digest_check']['fingerprint']=morning.fingerprint(bad)
        assert not morning.checked(morning.candidate(bad),bad)


def test_two_editions_each_reserve_once_and_next_days_similar_title_is_allowed(setup):
    for language,hour,minute in [('th',6,30),('zh',7,0)]:
        p=sealed(language);c=morning.candidate(p)
        assert auto._reserve(c,p,CHANNEL,at(hour,minute),auto.settings(),'wrong')
        assert auto._reserve(c,p,CHANNEL,at(hour,minute+5),auto.settings(),'wrong') is None
    p=sealed();p['day']='2026-11-21';p['source_time']=at(23).isoformat();p['source_checks'][0]['published_at']=at(23).isoformat()
    p['title']='泰国一分钟早读｜11月21日';p['digest_check']['fingerprint']=morning.fingerprint(p)
    assert auto._reserve(morning.candidate(p),p,CHANNEL,at(7)+timedelta(days=1),auto.settings(),'07:00')
    with closing(auto.db()) as conn:
        assert [row[0] for row in conn.execute('SELECT slot FROM auto_fb_attempts ORDER BY created_at')]==['06:30','07:00','07:00']


def test_six_am_is_regular_but_language_slots_are_reserved(setup):
    assert rules.slot(at(8)) is None  # Daily FX retains its own fixed slot.
    for hour,minute in [(6,30),(7,0)]:
        c={**candidate(),'published_at':at(hour,minute).isoformat()}
        assert auto._reserve(c,prepared(),CHANNEL,at(hour,minute),auto.settings(),'any') is None
    assert auto._reserve({**candidate(),'published_at':at(6).isoformat()},prepared(),CHANNEL,at(6),auto.settings(),'06:00')


def test_daily_budget_preserves_two_morning_slots_and_fx(setup):
    auto._setting('daily_fx_enabled','1')
    config={**auto.settings(),'daily_limit':4}
    c={**candidate(),'published_at':at(1).isoformat(),'kind':'breaking'}
    assert auto._reserve(c,prepared(),CHANNEL,at(1),config,'breaking')
    c2={**candidate(2),'published_at':at(2).isoformat(),'kind':'breaking'}
    assert auto._reserve(c2,prepared(2),CHANNEL,at(2),config,'breaking') is None
    for lang,hour,minute in [('th',6,30),('zh',7,0)]:
        p=sealed(lang)
        assert auto._reserve(morning.candidate(p),p,CHANNEL,at(hour,minute),config,'wrong')


def test_no_afternoon_submission_and_master_switch_stops_morning(setup,monkeypatch):
    monkeypatch.setattr(postiz,'_client',lambda *_:pytest.fail('No remote publishing'))
    with pytest.raises(ValueError,match='不在'):morning.publish(at(15))
    auto.configure({'enabled':False})
    assert morning.publish(at(7))=={'state':'disabled'}


def test_morning_can_be_disabled_and_count_is_strict(setup):
    assert auto.configure({'morning':False,'morning_count':15})['morning_count']==15
    assert morning.publish(at(7))=={'state':'disabled'}
    for value in (6,11,True,'15'):
        with pytest.raises(ValueError):auto.configure({'morning_count':value})


def test_preview_does_not_upload_or_publish_and_keeps_live_cover(setup,monkeypatch):
    p=sealed();save(p);before=Path(p['cover_file']).read_bytes()
    monkeypatch.setattr(morning,'_bundle',lambda *a,**k:{'items':items(),'sources':[]})
    calls=[]
    def edition(day,base,lang,moment,upload,secret,ids):
        calls.append((lang,upload));out=morning.root()/f'preview-{lang}'/'cover.png';out.parent.mkdir();out.write_bytes(b'preview')
        return {'cover_file':str(out),'message':'preview','items':items()}
    monkeypatch.setattr(morning,'_edition',edition)
    monkeypatch.setattr(postiz,'_client',lambda *_:pytest.fail('No upload or publish in preview'))
    assert morning.prepare(at(15),upload=False)['state']=='preview'
    assert calls==[('zh',False),('th',False)] and Path(p['cover_file']).read_bytes()==before
    with closing(morning.db()) as conn:assert conn.execute('SELECT COUNT(*) FROM morning_briefs_v2').fetchone()[0]==1


def test_thai_failure_keeps_chinese_edition_and_preview_has_no_production_alert(setup,monkeypatch):
    monkeypatch.setattr(morning,'_bundle',lambda *a,**k:{'items':items(),'sources':[]})
    def edition(day,base,lang,*a):
        if lang=='th':raise ValueError('泰语核对未通过')
        return sealed()
    monkeypatch.setattr(morning,'_edition',edition)
    monkeypatch.setattr(auto,'_alert',lambda *a:pytest.fail('Preview does not alert production'))
    result=morning.prepare(at(15),upload=False)
    assert result['state']=='partial' and result['editions']['zh']['state']=='preview' and result['editions']['th']['state']=='failed'


def test_ambiguous_publish_response_is_retained_not_retried(setup,monkeypatch):
    p=sealed();save(p);calls=[]
    monkeypatch.setattr(postiz,'_client',lambda _:nullcontext(None))
    def timeout(*a,**k):calls.append(1);raise TimeoutError()
    monkeypatch.setattr(postiz,'_call',timeout)
    assert morning.publish(at(7))['state']=='unconfirmed'
    assert morning.publish(at(7,5))['state']=='unconfirmed'
    assert len(calls)==1


def test_successful_submission_uses_full_caption_and_preuploaded_cover(setup,monkeypatch):
    p=sealed();save(p);requests=[]
    monkeypatch.setattr(postiz,'_client',lambda _:nullcontext(None))
    monkeypatch.setattr(postiz,'_upload',lambda *a:pytest.fail('Do not re-upload at release time'))
    def sent(client,method,path,**kw):requests.append(kw['json']);return [{'integration':CHANNEL['id'],'postId':'remote-1'}]
    monkeypatch.setattr(postiz,'_call',sent)
    assert morning.publish(at(7))['state']=='submitted'
    value=requests[0]['posts'][0]['value'][0]
    assert value['content']==p['message'] and value['image']==[p['media']]


def test_scheduler_units_are_thailand_only_and_do_not_replay_missed_release():
    folder=Path(__file__).resolve().parents[2]/'deployment/facebook-morning-20261119'
    for lang,hour in [('th','06:30'),('zh','07:00')]:
        service=(folder/f'kpos-morning-publish-{lang}.service').read_text()
        timer=(folder/f'kpos-morning-publish-{lang}.timer').read_text()
        assert 'KPOS_WORKSPACE=th' in service and f'postiz_morning publish-{lang}' in service
        assert f'{hour}:00 Asia/Bangkok' in timer and 'Persistent=false' in timer
    assert not (folder/'kpos-morning-publish.timer').exists()


def test_each_bullet_needs_grounded_independent_evidence_and_no_invented_numbers():
    quote='กรมอุตุนิยมวิทยาเตือนประชาชนให้ระวังฝนตกหนักและติดตามข้อมูลการเดินทาง'
    source={'id':'1:a','url':'https://matichon.co.th/a','text':quote,'published_at':'2026-11-19T10:00:00+07:00'}
    events=[{'event_id':1,'rank':1,'material':[source]}]
    item={**items(1)[0],'headline':'泰国气象局提醒留意降雨','evidence':[{'source_id':'1:a','quote':quote}]}
    assert not morning._validated_items({'items':[item]},events)
    events[0]['material'].append({**source,'id':'1:b','url':'https://thairath.co.th/b'})
    item['evidence'].append({'source_id':'1:b','quote':quote})
    assert len(morning._validated_items({'items':[item]},events))==1
    for change in ('number','quote','relative'):
        bad=deepcopy(item)
        if change=='number':bad['brief']+='伤者999人。'
        elif change=='quote':bad['evidence'][0]['quote']='这句话在原文没有出现过不能用作引用'
        else:bad['headline']='今天泰国气象部门发布通知'
        assert not morning._validated_items({'items':[bad]},events)


def test_shared_event_ids_cannot_produce_two_different_headlines():
    quote='กรมอุตุนิยมวิทยาเตือนประชาชนให้ระวังฝนตกหนักและติดตามข้อมูลการเดินทาง'
    events=[{'event_id':1,'rank':1,'material':[{'id':'1:a','url':'https://tmd.go.th/a','text':quote}]}]
    item={**items(1)[0],'headline':'泰国气象局提醒留意降雨','evidence':[{'source_id':'1:a','quote':quote}]}
    assert len(morning._validated_items({'items':[item,{**item,'headline':'气象局提醒关注海边天气变化'}]},events))==1


@pytest.mark.parametrize('bad_kind',['tone-mark','changed-id','chinese','facts-fail'])
def test_thai_translation_rejects_broken_lines_changed_groups_and_failed_fact_check(monkeypatch,bad_kind):
    from app.services import mobile_tuwen_editorial as editorial
    base=items(1);title='กรมอุตุนิยมวิทยาเตือนฝนตกหนัก'
    row={'event_ids':[1],'headline':title,'cover_lines':[title],
         'brief':'กรมอุตุนิยมวิทยาเตือนให้ประชาชนระวังฝนตกหนักและติดตามข้อมูลการเดินทาง'}
    if bad_kind=='tone-mark':row['headline']='่'+title;row['cover_lines']=[row['headline']]
    elif bad_kind=='changed-id':row['event_ids']=[99]
    elif bad_kind=='chinese':row['brief']+='错误中文'
    replies=iter([{'items':[row]},{'safe':True,'confidence':98,'natural_thai':True,'facts_match':False}])
    monkeypatch.setattr(editorial,'_ask',lambda *a,**k:next(replies))
    with pytest.raises(ValueError):morning.thai_items(base,[])


def test_private_full_preview_is_admin_only_and_escapes_caption(setup,monkeypatch):
    from app.services import kpos_admin as admin
    from starlette.applications import Starlette
    from starlette.testclient import TestClient
    def session(request):
        if request.headers.get('X-Test-Admin')!='yes':raise admin.AdminError(401,'请先登录。')
    monkeypatch.setattr(admin,'_session',session)
    monkeypatch.setattr(morning,'preview',lambda language:{'title':'早报','message':'<script>bad()</script>\n10. 完整条目'})
    with TestClient(Starlette(routes=postiz.routes)) as client:
        url='/admin-api/publishing/auto-facebook/morning-preview?language=zh'
        assert client.get(url).status_code==401
        response=client.get(url,headers={'X-Test-Admin':'yes'})
        assert response.status_code==200 and '&lt;script&gt;' in response.text and '<script>bad()' not in response.text
        assert '10. 完整条目' in response.text
        assert client.get(url.replace('language=zh','language=other'),headers={'X-Test-Admin':'yes'}).status_code==400


def test_source_payload_does_not_repeat_snapshot_search_body(monkeypatch):
    source={'id':1,'url':'https://tmd.go.th/a','title':'天气通知','text':'原文'*2000,
            'published_at':'2026-11-19T10:00:00+07:00','search_text':'重复索引正文'*10000}
    monkeypatch.setattr(auto,'_material',lambda _: [source])
    rows=morning.materials([{'event_id':1,'rank':1}])
    assert set(rows[0]['material'][0])=={'id','url','title','own','published_at','text'}
    assert len(rows[0]['material'][0]['text'])==2200 and rows[0]['material'][0]['id']=='1:1'
    assert len(source['text'])==4000 and 'search_text' not in rows[0]['material'][0]
