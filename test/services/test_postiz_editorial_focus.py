from copy import deepcopy
from contextlib import closing
import pytest
from app.services import postiz_auto_rules as rules,postiz_auto_facebook as auto,mobile_postiz as postiz
from test.services.test_postiz_auto_facebook import setup,NOW,source,candidate,prepared


def test_curiosity_china_major_and_verified_cases_are_eligible():
    assert rules.candidate_kind('泰国婚礼歌手打趣邀他信上台合唱')=='routine'
    assert rules.candidate_kind('普吉警方抓获中国籍Li姓女子涉嫌诈骗300万泰铢')=='routine'
    assert rules.candidate_kind('清迈巨蜥闯入便利店现场引热议')=='routine'
    assert rules.candidate_kind('曼谷突发枪击警方紧急疏散')=='breaking'
    assert rules.candidate_kind('网传中国游客被绑架未经证实') is None


def test_tourism_introductions_are_excluded_but_tourist_emergencies_are_news():
    for title in ['清迈双龙寺景点介绍','清迈寺庙旅游打卡攻略','普吉海滩旅行指南','古城文化历史探访']:
        assert rules.candidate_kind(title) is None
    assert rules.candidate_kind('普吉中国游客遇山洪紧急获救')=='breaking'
    assert rules.candidate_kind('警方通报海岛中国游客涉嫌诈骗案')=='routine'


def test_priority_promotes_urgent_and_major_chinese_stories_and_varies_regular_topics():
    titles=['泰国婚礼发生意外现场走红','普吉警方破获跨国诈骗团伙涉及多名中国人','曼谷突发火灾紧急疏散']
    rows=[{'title':t,'kind':rules.candidate_kind(t),'published_at':NOW.isoformat()} for t in titles]
    assert [r['title'] for r in sorted(rows,key=rules.priority,reverse=True)]==[titles[2],titles[1],titles[0]]
    small={'title':'中国游客捡到钱包引发热议'}
    assert rules.editorial_topic(small['title'])=='curiosity'
    hot={'title':'曼谷预算方案通过','independent_sources':4}
    assert rules.priority(hot,['curiosity','curiosity'])>rules.priority(rows[0],['curiosity','curiosity'])


def test_hot_news_recognition_uses_independent_sources_not_duplicate_urls():
    assert rules.editorial_topic('泰国经济方案发布',source_count=3)=='hot'
    assert rules.editorial_topic('泰国经济方案发布',source_count=1)=='society'


def test_recent_independent_pickup_qualifies_a_story_without_hype():
    credible={'title':'泰国经济方案公布','kind':'routine','recent_independent_sources':3,'independent_sources':3}
    teaser={'title':'曼谷活动预告引发关注','kind':'routine','independent_sources':1}
    assert rules.worth_publishing(credible)
    assert rules.priority(credible)>rules.priority(teaser)
    assert rules.accepts_priority(credible,6,50)
    assert not rules.accepts_priority(credible,5,50)
    assert not rules.worth_publishing(teaser)
    assert not rules.worth_publishing({'title':'曼谷咖啡馆打卡攻略','kind':'routine','independent_sources':6})
    assert not rules.worth_publishing({'title':'泰国明日天气出行提醒','kind':'routine'})
    assert rules.worth_publishing({'title':'泰国气象厅发布暴雨预警','kind':'routine'})
    assert not rules.worth_publishing({'title':'曼谷Suan Liap立交桥封闭后拟设支撑柱','kind':'routine'})
    assert rules.editorial_topic('清莱监测水污染','泰国计划增加监测点。此前泰国与缅甸和中国举行会议。',4)=='hot'
    assert rules.editorial_topic('清迈警方通报拘捕情况','警方称一名中国籍男子因涉嫌诈骗被捕。')=='china_case'


def test_chinese_cases_without_major_keywords_outrank_routine_weather():
    case={'title':'曼谷耀华力路摄影工作室查获3名无证中国籍化妆师','kind':'routine'}
    weather={'title':'气象厅发布暴雨预警','summary':'南部下周仍有洪水风险','kind':'routine'}
    promo={'title':'腕表品牌推出新款星期日历型腕表','kind':'routine'}
    assert rules.topic_for(case)=='china_case'
    assert rules.key_news(case) and rules.worth_publishing(case)
    assert rules.priority(case)>rules.priority(weather)
    assert not rules.worth_publishing(promo)


def test_no_news_never_reads_or_sends_tourism_filler(setup,monkeypatch):
    monkeypatch.setattr(auto,'collect',lambda _:[])
    monkeypatch.setattr(auto,'_fallback_candidates',lambda *a:pytest.fail('Tourism filler disabled'))
    monkeypatch.setattr(postiz,'_client',lambda *a:pytest.fail('No publishing connection for an empty queue'))
    assert auto.run(moment=NOW)['state']=='waiting'
    assert auto.run(moment=NOW,publish=False)['candidates']==[]
    status=auto.status()
    assert status['tourism_fallback_enabled'] is False
    assert {'breaking','china_major','china_case','china','hot','china_investment'}<=set(status['editorial_focus'])


def test_validated_crime_facts_need_official_or_independent_source_evidence():
    fact='警方通报在普吉抓获一名中国籍Li姓女子，涉嫌利用虚假投资项目实施诈骗，目前案件仍在调查中，涉案身份和具体经过以警方公布的信息为准。'
    rest='警方表示已经将有关嫌疑人带回进一步调查，案件处于调查阶段，报道保留警方通报的限定，不把涉嫌犯罪直接写成法院已经定罪。'
    row={**source('https://matichon.co.th/crime'),'text':fact+rest}
    draft={'suitable':True,'local_relevance':True,'confidence':98,'category':'society','title':'普吉警方抓获中国籍Li姓女子涉嫌诈骗','facts':[{'text':fact,'evidence':[{'source_id':1,'quote':fact}]},{'text':rest,'evidence':[{'source_id':1,'quote':rest}]}]}
    with pytest.raises(rules.AutoReject):rules.validate_draft(draft,[row],breaking=False)
    official={**row,'url':'https://police.go.th/case'}
    assert rules.validate_draft(draft,[official],breaking=False)['category']=='society'


def test_cached_tourism_cannot_bypass_new_policy_even_under_regular_kind(setup):
    old={**candidate(),'title':'清迈双龙寺旅游打卡攻略'}
    assert not auto._checked_for_publish(old,{**prepared(),'category':'tourism'})
    with pytest.raises(rules.AutoReject):auto._reserve(old,{**prepared(),'category':'tourism'}, {'id':'facebook'},NOW,auto.settings(),'08:30')


def test_source_photos_are_attached_only_after_individual_clearance(monkeypatch):
    import io
    from PIL import Image
    from app.services import news,news_deep
    out=io.BytesIO();Image.new('RGB',(480,640),'blue').save(out,'JPEG');data=out.getvalue()
    monkeypatch.setattr(news,'validate_public_url',lambda url:url)
    monkeypatch.setattr(news,'_fetch',lambda *a,**k:(data,None))
    monkeypatch.setattr(news_deep,'_vision_json',lambda *a,**k:{'items':[{'index':0,'ok':True,'safe':True,'related':True},{'index':1,'ok':True,'safe':False,'related':True}]})
    material=[{'id':4,'title':'来源标题','text':'警方公布的来源原文','images':['https://matichon.co.th/a.jpg','https://matichon.co.th/b.jpg']}]
    images,checks=auto._article_images(material,'社会新闻标题')
    assert images==['https://matichon.co.th/a.jpg']
    assert checks[0]['source_id']==4 and checks[0]['safe'] is True
    assert len(checks[0]['sha256'])==64
    monkeypatch.setattr(news_deep,'_vision_json',lambda *a,**k:None)
    assert auto._article_images(material,'社会新闻标题')==([],[])


def test_unchecked_picture_cannot_be_sent_from_a_cached_draft(setup):
    p={**prepared(),'images':['https://matichon.co.th/a.jpg']}
    assert not auto._checked_for_publish(candidate(),p)
    p['image_checks']=[{'url':p['images'][0],'safe':True}]
    assert auto._checked_for_publish(candidate(),p)


def test_minor_chinese_story_is_not_promoted_to_major_only_for_a_small_amount():
    assert rules.editorial_topic('中国游客损失1万泰铢警方调查')=='china'
    assert rules.editorial_topic('中国籍男子涉嫌诈骗300万泰铢')=='china_major'


def test_cafe_and_scenic_opening_promotions_do_not_become_hot_news():
    assert rules.promotional_tourism('那空巴统Little Tree花园咖啡馆竹林新区')
    assert rules.candidate_kind('那空巴统Little Tree花园咖啡馆竹林新区') is None
    assert not rules.promotional_tourism('清迈咖啡馆意外起火消防员救援')
    assert rules.candidate_kind('清迈咖啡馆意外起火消防员救援')=='breaking'


def test_tourism_summary_cannot_bypass_promotional_headline_filter():
    assert rules.promotional_tourism('那空巴统Little Tree花园咖啡馆竹林新区','当地婚礼布景和生活文化介绍，并列举此前新闻话题。')
    assert not rules.promotional_tourism('国家公园游客溺水获救','当地救援人员通报过程')


def test_animal_park_activities_are_not_unusual_social_news():
    assert rules.candidate_kind('清迈动物园水灯节活动') is None
    assert rules.candidate_kind('动物园游客被野象袭击受伤')=='routine'
    assert rules.candidate_kind('巨蜥闯入曼谷咖啡店引发热议')=='routine'



@pytest.mark.parametrize("title,summary,kind,total,recent,expected", [
    ('泰国经济方案公布', '', 'routine', 3, 3, True),
    ('泰国经济方案公布引发关注', '', 'routine', 1, 1, False),
    ('清莱城市道路定期检修', '', 'routine', 0, 0, False),
    ('曼谷仓库起火紧急疏散', '', 'breaking', 0, 0, True),
    ('工厂开展火灾应急演练', '', 'breaking', 0, 0, False),
    ('泰国议员提议紧急审议修法', '', 'breaking', 0, 0, False),
    ('曼谷仓库昨日起火今天恢复运营', '', 'routine', 0, 0, False),
    ('曼谷中国男子遭抢劫，两人被捕', '', 'routine', 0, 0, True),
    ('罗勇新工厂投产', '中资企业在罗勇设立的电子工厂今天正式投产。随后将扩产。', 'routine', 0, 0, True),
    ('罗勇发布道路通行安排', '道路检修明天启动。该区去年曾有中资厂开工。', 'routine', 0, 0, False),
])
def test_facebook_news_scope(title, summary, kind, total, recent, expected):
    assert rules.worth_publishing(dict(title=title, summary=summary, kind=kind,
        independent_sources=total, recent_independent_sources=recent)) is expected
