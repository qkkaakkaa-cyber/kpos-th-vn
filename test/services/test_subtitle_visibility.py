import pytest
from app.services import mobile_subtitles as subtitles, mobile_subtitle_revision as revision

ROW={'id':'1','clip':0,'start':0,'end':1,'text':'保留原有校对文字','original':'original'}


def test_off_preserves_text_and_does_not_require_recognition():
    assert subtitles.approve({'state':'failed'}, {}, enabled=False)==[]
    assert subtitles.approve({'state':'processing'}, {}, enabled=False)==[]
    assert subtitles.approve({'state':'ready','cues':[ROW]}, {}, enabled=False)==[ROW]
    assert subtitles.approve({'state':'ready','cues':[ROW]}, {'1':''}, enabled=False)==[{**ROW,'text':''}]
    with pytest.raises(ValueError):subtitles.approve({'state':'ready','cues':[ROW]}, {'1':''})


@pytest.mark.parametrize('enabled',['false',0,None,[]])
def test_visibility_requires_real_boolean(enabled):
    with pytest.raises(ValueError):subtitles.approve({'state':'ready','cues':[ROW]}, {'1':'text'}, enabled=enabled)


def test_reopen_and_toggle_without_recognition(tmp_path,monkeypatch):
    from app.services import material_upload
    source=tmp_path/'raw.mp4';source.write_bytes(b'original')
    monkeypatch.setattr(material_upload,'mobile_video_metadata',lambda p:{'duration':1,'width':720,'height':1280})
    params={'news_subtitle_only':True,'video_materials':[{'url':str(source)}],
            'news_subtitle_cues':[ROW],'subtitle_enabled':False}
    assert revision.review(params)['subtitle_enabled'] is False
    assert revision.review(params)['cues'][0]['text']==ROW['text']
    settings={'title':'输入标题','layout':'newsroom','frame_fit':'contain','subtitles':{'1':ROW['text']}}
    assert revision.overrides(params,{**settings,'subtitle_enabled':True})['subtitle_enabled'] is True
    params['news_subtitle_cues']=[]
    assert revision.review(params)['cues']==[]
    assert revision.overrides(params,{**settings,'subtitle_enabled':False,'subtitles':{}})['news_subtitle_cues']==[]
