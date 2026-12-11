from contextlib import closing,nullcontext
from datetime import timedelta
from copy import deepcopy
import json
import pytest
from app.services import postiz_auto_facebook as auto,postiz_auto_rules as rules,mobile_postiz as postiz
from test.services.test_postiz_auto_facebook import setup,NOW,CHANNEL,candidate,prepared


def archive_row(n=1,days=7,title='双龙寺的清迈山城文化'):
    return {'title':title,'url':f'https://thais.com/news-{500000+n}/','date':(NOW-timedelta(days=days)).isoformat()}


def fallback():
    r=archive_row()
    return {'identity':'article:'+r['url'],'event_id':None,'kind':'evergreen','title':r['title'],'summary':'',
            'source_url':r['url'],'published_at':r['date'],'sources':[],'own':r}


def evergreen_draft():
    text='双龙寺位于清迈素贴山，寺院与山城的历史文化紧密相连。寺院建筑中有金色佛塔和传统装饰，周边山林构成其自然环境。'
    rest='景点介绍可从当地建筑、信仰与城市历史认识清迈文化；本文整理寺院的地理位置与建筑特色，不提供行程安排。'
    source={'id':'own','title':'双龙寺的清迈山城文化','text':text+rest,'url':archive_row()['url'],
            'published_at':archive_row()['date'],'own':True,'images':[]}
    draft={'suitable':True,'local_relevance':True,'confidence':98,'category':'tourism','evergreen':True,'place':'双龙寺',
           'title':'双龙寺与清迈山城文化','facts':[{'text':text,'evidence':[{'source_id':'own','quote':text}]},
                      {'text':rest,'evidence':[{'source_id':'own','quote':rest}]}]}
    return draft,[source]


def test_slots_are_half_hour_and_old_35_minute_gap_is_gone(setup):
    auto.configure({'daily_limit':20})
    base=NOW.replace(hour=8,minute=30)
    assert rules.slot(base)=='08:30'
    assert rules.slot(base.replace(hour=9,minute=0))=='09:00'
    assert rules.slot(base.replace(hour=8,minute=20)) is None
    assert rules.slot(base.replace(hour=22,minute=0))=='22:00'
    assert rules.slot(base.replace(hour=22,minute=20)) is None
    c={**candidate(),'published_at':base.isoformat()}
    assert auto._reserve(c,prepared(),CHANNEL,base,auto.settings(),'08:30')
    second={**candidate(2),'published_at':base.isoformat()}
    assert auto._reserve(second,prepared(2),CHANNEL,base+timedelta(minutes=29),auto.settings(),'spoofed') is None
    assert auto._reserve(second,prepared(2),CHANNEL,base+timedelta(minutes=30),auto.settings(),'spoofed')
    with closing(auto.db()) as db:
        assert [row[0] for row in db.execute('SELECT slot FROM auto_fb_attempts ORDER BY created_at')]==['08:30','09:00']


def test_expanded_queue_uses_quarter_hour_slots_and_protects_key_news(setup):
    auto.configure({'daily_limit':50})
    auto._setting('daily_fx_enabled','1')
    base=NOW.replace(hour=17,minute=0)
    with closing(auto.db()) as db,db:
        db.executemany("INSERT INTO auto_fb_attempts VALUES(?,?,?,?,?,?,?,?,?,?,?)",[
            (str(i),base.date().isoformat(),'09:00',f'test:{i}',None,'routine','','','',f'test:{i}',base.replace(hour=9).isoformat())
            for i in range(44)
        ])
    ordinary={**candidate(),'published_at':base.isoformat()}
    assert auto._reserve(ordinary,prepared(),CHANNEL,base,auto.settings(),'17:00') is None
    key={**ordinary,'kind':'breaking','title':'曼谷仓库突发火灾紧急疏散'}
    main={**prepared(),'title':key['title']}
    assert auto._reserve(key,main,CHANNEL,base,auto.settings(),'breaking')
    later={**candidate(2,'breaking'),'published_at':base.isoformat(),'title':'路面积水交通中断'}
    next_post={**prepared(2),'title':later['title']}
    assert auto._reserve(later,next_post,CHANNEL,base+timedelta(minutes=14),auto.settings(),'breaking') is None
    assert auto._reserve(later,next_post,CHANNEL,base+timedelta(minutes=15),auto.settings(),'breaking')
    assert rules.slot(base+timedelta(minutes=15), rules.interval_minutes(50))=='17:15'


def test_weather_quota_does_not_block_an_active_disaster(setup):
    cases=[
        '气象厅发布南部暴雨预警',
        '北部下周将有新一轮冷空气',
        '东北部气温下降出行提醒',
        '暴雨致素叻他尼多户被淹，消防救援'
    ]
    for n,title in enumerate(cases,1):
        stamp=NOW.replace(minute=30)+timedelta(minutes=(n-1)*15)
        draft={**prepared(n),'title':title}
        row={**candidate(n,'breaking' if n==4 else 'routine'),'title':title,'published_at':stamp.isoformat()}
        record=auto._reserve(row,draft,CHANNEL,stamp,auto.settings(),'ignored')
        assert bool(record)==(n!=3)
    assert auto.status()['weather_today']==2


def test_current_local_life_added_but_sensitive_and_old_news_still_blocked():
    assert rules.candidate_kind('曼谷志愿者开展社区环保服务')=='routine'
    assert rules.candidate_kind('清迈新增便民公共设施')=='routine'
    assert rules.candidate_kind('中国游客涉嫌诈骗被捕')=='routine'
    assert rules.candidate_kind('回顾去年公园庆典') is None
    assert rules.evergreen_candidate('双龙寺的清迈山城文化')
    assert not rules.evergreen_candidate('陆军指古寺模型暗含政治意图')
    assert not rules.evergreen_candidate('前高僧寺庙回扣案终审无罪')
    for title in ('博物馆门票最新优惠','夜市今天开放','海岛洪水紧急疏散','回顾古城往年活动','游客在爱侣湾瀑布被巨蜥咬伤','国家公园游客遗体运回','总理夜市走访','三处景点获绿色目的地奖','水上飞机项目连接海岛'):
        assert not rules.evergreen_candidate(title)


def test_archive_pool_reads_only_own_site_metadata_and_reuses_cache(setup,monkeypatch):
    from app.services import news
    calls=[]
    def fetch(url,**kwargs):
        calls.append(url)
        return json.dumps([{'id':500001,'title':{'rendered':'双龙寺的清迈山城文化'},'link':archive_row()['url'],
                            'date':archive_row()['date']}]).encode(),None
    monkeypatch.setattr(news,'_fetch',fetch)
    rows=auto._fallback_pool(NOW)
    assert len(rows)==1 and len(calls)==10
    assert all(url.startswith('https://thais.com/wp-json/wp/v2/posts?') for url in calls)
    assert auto._fallback_pool(NOW+timedelta(minutes=30))==rows and len(calls)==10


def test_archive_age_and_expired_notices_do_not_become_fresh_news(setup,monkeypatch):
    rows=[archive_row(),archive_row(2,181),archive_row(3,-1),archive_row(4,3,'清迈夜市门票促销活动')]
    monkeypatch.setattr(auto,'_fallback_pool',lambda _:rows)
    result=list(auto._fallback_candidates(NOW))
    assert len(result)==1 and result[0]['kind']=='evergreen'
    assert rules.stamp(result[0]['published_at'])==NOW-timedelta(days=7)
    assert not list(auto._fallback_candidates(NOW,[rows[0]['url']]))


def test_evergreen_drafts_reject_volatile_prices_dates_and_invented_places():
    draft,material=evergreen_draft()
    with pytest.raises(rules.AutoReject,match='停用'):rules.validate_draft(draft,material,breaking=False,evergreen=True)
    for text in ('目前正常开放。','门票50泰铢。','11月20日举办活动。'):
        bad=deepcopy(draft);bad['facts'][0]['text']+=text
        with pytest.raises(rules.AutoReject):rules.validate_draft(bad,material,breaking=False,evergreen=True)
    bad=deepcopy(draft);bad['place']='来源没有的虚构景点'
    with pytest.raises(rules.AutoReject):rules.validate_draft(bad,material,breaking=False,evergreen=True)
    bad=deepcopy(draft);bad['evergreen']='true'
    with pytest.raises(rules.AutoReject):rules.validate_draft(bad,material,breaking=False,evergreen=True)


def test_legacy_fallback_cannot_be_prepared_even_with_valid_sources(setup,monkeypatch):
    monkeypatch.setattr(auto,'_material',lambda _:pytest.fail('Disabled filler must not fetch sources'))
    with pytest.raises(rules.AutoReject,match='停用'):auto.prepare(fallback())


def test_no_news_uses_verified_fallback_and_news_always_wins(setup,monkeypatch):
    monkeypatch.setattr(auto,'collect',lambda _:[])
    monkeypatch.setattr(auto,'_fallback_candidates',lambda *a:[fallback()])
    monkeypatch.setattr(auto,'prepare',lambda c,*a:{**prepared(1 if c['kind']=='evergreen' else 2),'fallback_topic':'双龙寺'})
    monkeypatch.setattr(postiz,'_client',lambda _:nullcontext(None))
    monkeypatch.setattr(postiz,'_channels',lambda *a:[CHANNEL])
    monkeypatch.setattr(postiz,'_refresh',lambda *_:None)
    sent=[];monkeypatch.setattr(auto,'_send',lambda c,*a:sent.append(c['kind']))
    assert auto.run(moment=NOW)['state']=='waiting' and sent==[]
    # A later slot with fresh news must not even fetch the archive.
    later=NOW+timedelta(hours=1)
    monkeypatch.setattr(auto,'collect',lambda _:[{**candidate(2),'title':'泰国南部暴雨预警','published_at':later.isoformat()}])
    monkeypatch.setattr(auto,'_fallback_candidates',lambda *a:pytest.fail('Fresh news must win before archive access'))
    assert auto.run(moment=later)['state']=='submitted' and sent[-1]=='routine'


def test_legacy_ready_fallback_cannot_bypass_current_policy(setup):
    c=fallback();p={**prepared(),'fallback_topic':'双龙寺'}
    auto._remember(c,'ready','此前已核对',NOW,p)
    with pytest.raises(rules.AutoReject):auto._reserve(c,p,CHANNEL,NOW,auto.settings(),'08:30')
    assert auto.status()['today']==0


def test_breaking_news_can_publish_overnight_without_tourism_filler(setup,monkeypatch):
    overnight=NOW.replace(hour=1,minute=5)
    c={**candidate(9,'breaking'),'published_at':overnight.isoformat()}
    assert rules.slot(overnight) is None
    monkeypatch.setattr(auto,'collect',lambda _:[c])
    monkeypatch.setattr(auto,'_fallback_candidates',lambda *a:pytest.fail('Nighttime must not load filler'))
    monkeypatch.setattr(auto,'prepare',lambda *a:prepared(9))
    monkeypatch.setattr(postiz,'_client',lambda _:nullcontext(None))
    monkeypatch.setattr(postiz,'_channels',lambda *a:[CHANNEL])
    monkeypatch.setattr(postiz,'_refresh',lambda *_:None)
    sent=[];monkeypatch.setattr(auto,'_send',lambda c,*a:sent.append(c['kind']))
    assert auto.run(moment=overnight)['state']=='submitted' and sent==['breaking']


def test_no_news_at_night_does_not_publish_archive_or_bypass_source_age(setup,monkeypatch):
    overnight=NOW.replace(hour=1,minute=5)
    monkeypatch.setattr(auto,'collect',lambda _:[])
    monkeypatch.setattr(auto,'_fallback_pool',lambda *a:pytest.fail('No nighttime filler'))
    monkeypatch.setattr(postiz,'_client',lambda *a:pytest.fail('No nighttime routine publication'))
    assert auto.run(moment=overnight)['state']=='waiting'
    old={**candidate(9,'breaking'),'published_at':(overnight-timedelta(hours=3)).isoformat()}
    with pytest.raises(rules.AutoReject,match='时限'):
        auto._reserve(old,prepared(9),CHANNEL,overnight,auto.settings(),'breaking')
