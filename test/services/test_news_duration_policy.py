from types import SimpleNamespace
import pytest
from app.services import news_duration_policy as policy


@pytest.mark.parametrize('available,expected', [(36,36),(35.8,35),(45,45),(60,45)])
def test_planning_stays_within_usable_footage_and_editor_limit(available, expected):
    assert policy.target({'text':'警方抓获诈骗嫌疑人'}, 45, available=available) == expected


def test_minimum_and_fraud_details_do_not_invent_names():
    assert policy.target({'text':'警方抓获诈骗嫌疑人'}, 30) == 45
    assert policy.target({'text':'交通管制通知'}, 15) == 20
    assert policy.target({'text':'交通管制通知'}, 45, available=24.8) == 24
    assert policy.target({'text':'诈骗案'}, 60, available=36) == 36
    with pytest.raises(ValueError, match='补充'):
        policy.target({}, 45, available=17)
    assert '只有姓氏' in policy.instruction({'text':'诈骗'}, 45)


def test_short_thai_translation_is_rejected_before_render():
    with pytest.raises(ValueError, match='口播信息过短'):
        policy.validate('警方抓获涉嫌诈骗的中国女子。'*4, {'text':'หลอกลวง'}, 36)
    policy.validate('警方说明案件的详细经过。'*16, {'text':'หลอกลวง'}, 36)


def test_actual_audio_has_a_second_gate_and_subtitle_mode_is_untouched():
    params=SimpleNamespace(news_manual_upload=True,news_manual_rewrite=True,news_subtitle_only=False,
                           news_duration_seconds=36,news_manual_text='诈骗案',video_subject='警方通报')
    with pytest.raises(ValueError, match='17.00秒'):
        policy.validate_audio(params, 17, 'thais.com')
    policy.validate_audio(params, 33, 'thais.com')
    policy.validate_audio(params, 17, 'vietnam.vn')
    params.news_subtitle_only=True
    with pytest.raises(ValueError, match='至少需要20秒'):
        policy.validate_audio(params, 17, 'thais.com')
    params.news_manual_text=''
    policy.validate_audio(params, 17, 'thais.com')


@pytest.mark.parametrize('spelling',['Li','li','LI'])
def test_surname_is_spoken_in_chinese_but_subtitles_keep_source_spelling(spelling):
    from app.services import voice,news_script_styles
    script=f'警方抓获一名中国籍李（{spelling}）姓女子。'
    assert voice.speech_name_text(script)=='警方抓获一名中国籍李姓女子。'
    assert voice.subtitle_display_text(script)==f'警方抓获一名中国籍{spelling}姓女子。'
    assert '内部稿写中国籍李（Li）姓女子' in news_script_styles.CHINESE_SUSPECT_NAMES_RULE


def test_underlength_fallback_expands_once_or_stops():
    calls=[]
    def revise(script,instructions):
        calls.append(instructions)
        return '警方依据线索调查并抓获涉案人员。'*15
    result=policy.complete('警方抓获一名女子。',{'text':'诈骗案完整资料'},36,1.05,revise)
    assert len(calls)==1 and len(result)>100
    with pytest.raises(ValueError,match='口播信息过短'):
        policy.complete('短稿',{},36,1.05,lambda *_:'还是短稿')


def test_manual_pipeline_plans_narration_from_36_second_source(monkeypatch):
    from app.services import news
    from app.models.schema import VideoParams,MaterialInfo
    monkeypatch.setattr(news,'SITE_HOST','thais.com')
    seen=[]
    def prepare(params,*args,**kwargs):
        seen.append(params.news_duration_seconds)
        return '警方根据来源说明完整经过。'*20,'新闻标题'
    monkeypatch.setattr(news,'prepare_manual_text',prepare)
    params=VideoParams(video_subject='',news_manual_upload=True,news_manual_rewrite=True,news_manual_text='诈骗案原始材料',
        news_duration_seconds=45,news_replaces_job_id='prior-work',video_materials=[MaterialInfo(provider='local',url='/tmp/fixture.png',
        source_info={'manual_upload_asset':True,'kind':'video','file':'/tmp/fixture.mp4','start':0,'end':36})])
    result=news.prepare_manual_params(params)
    assert seen==[35]  # Reserves the renderer's fraction of a second; never plans a 17-second summary.
    assert result.news_duration_seconds==35


@pytest.mark.parametrize('requested,expected',[(30,30),(45,45),(60,60),(90,90),(120,120)])
def test_long_uploaded_video_does_not_override_editor_limit(requested,expected):
    assert policy.target({'title':'芭提雅盗窃案'},requested,available=188)==expected


@pytest.mark.parametrize('actual',[95,97,99,119])
def test_natural_complete_narration_below_120_second_ceiling_passes(actual):
    params=SimpleNamespace(news_manual_upload=True,news_manual_rewrite=True,news_subtitle_only=False,
                           news_duration_seconds=120,news_manual_text='警方通报盗窃经过',video_subject='芭提雅盗窃案')
    policy.validate_audio(params,actual,'thais.com')


def test_narration_floor_accepts_twenty_and_keeps_source_grounded_draft_check():
    params=SimpleNamespace(news_manual_upload=True,news_manual_rewrite=True,news_subtitle_only=False,
                           news_duration_seconds=120,news_manual_text='诈骗案完整经过',video_subject='警方通报')
    with pytest.raises(ValueError,match='至少需要20秒'):policy.validate_audio(params,19.99,'thais.com')
    policy.validate_audio(params,20,'thais.com')
    with pytest.raises(ValueError,match='口播信息过短'):policy.validate('警方抓获一名女子。',{},120)
    for actual in (float('nan'),0,-1):
        with pytest.raises(ValueError,match='无效'):policy.validate_audio(params,actual,'thais.com')


@pytest.mark.parametrize('flags', [{'news_source_url': 'https://thais.com/news-1/'},
    {'news_manual_upload': True}, {'news_deep': True, 'news_deep_kind': 'brief'},
    {'news_subtitle_only': True, 'news_manual_text': '现场加口播'}])
def test_thai_narration_uses_the_file_duration_without_rounding_up(flags, monkeypatch):
    from app.services import voice

    params=SimpleNamespace(**flags)
    monkeypatch.setattr(voice, 'get_audio_duration', lambda _: 19.99)
    with pytest.raises(ValueError, match='19.99秒'):
        policy.validate_audio_file(params, 'narration.mp3', 'thais.com')
    monkeypatch.setattr(voice, 'get_audio_duration', lambda _: 20.01)
    policy.validate_audio_file(params, 'narration.mp3', 'thais.com')


def test_other_workspaces_and_silent_news_do_not_probe_narration(monkeypatch):
    from app.services import voice

    monkeypatch.setattr(voice, 'get_audio_duration', lambda _: pytest.fail('must not read audio'))
    policy.validate_audio_file(SimpleNamespace(news_manual_upload=True), 'raw.mp3', 'yuenan.com')
    policy.validate_audio_file(SimpleNamespace(news_subtitle_only=True), 'raw.mp3', 'thais.com')
    policy.validate_audio_file(SimpleNamespace(news_manual_upload=True, voice_volume=0), 'raw.mp3', 'thais.com')


def test_thai_deep_checks_actual_audio_without_affecting_briefs_or_vietnam():
    params = SimpleNamespace(news_deep=True, news_deep_kind="deep",
                             news_manual_upload=False, news_manual_rewrite=False)
    with pytest.raises(ValueError, match="少于约2分钟"):
        policy.validate_audio(params, 90, "thais.com")
    policy.validate_audio(params, 133.104, "thais.com")
    policy.validate_audio(params, 90, "yuenan.com")
    params.news_deep_kind = "brief"
    policy.validate_audio(params, 59, "thais.com")
