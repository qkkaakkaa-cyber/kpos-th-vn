from pathlib import Path
import pytest
from app.services import mobile_subtitle_revision as revision


@pytest.fixture
def params(tmp_path):
    source=tmp_path/'original.mp4';source.write_bytes(b'original-video')
    return {'news_subtitle_only':True,'video_materials':[{'url':str(source)}],
            'news_subtitle_cues':[{'id':'1','clip':0,'start':0.25,'end':2.5,'original':'Thai original','text':'旧字幕'},
                                  {'id':'2','clip':0,'start':3.0,'end':5.0,'original':'Thai second','text':'第二条'}]}


def settings(**changes):
    return {'title':'输入标题','layout':'newsroom','frame_fit':'contain','subtitles':{'1':'修改字幕','2':''},**changes}


def test_only_text_title_and_layout_can_change(params):
    result=revision.overrides(params,settings(clip=99,start=100,materials=['evil']))
    assert set(result)=={'video_subject','news_subtitle_cues','news_subtitle_layout','news_subtitle_frame_fit','subtitle_enabled'}
    assert result['video_subject']=='输入标题'
    assert result['news_subtitle_cues']==[{**params['news_subtitle_cues'][0],'text':'修改字幕'},
                                         {**params['news_subtitle_cues'][1],'text':''}]
    assert params['news_subtitle_cues'][0]['text']=='旧字幕'


@pytest.mark.parametrize('changes',[{'title':'x'*101},{'title':123},{'subtitles':{'1':'x'}},
    {'subtitles':{'1':'x','2':'','3':'invented'}},{'subtitles':{'1':'','2':'  '}},
    {'subtitles':{'1':'x'*101,'2':''}},{'layout':'invalid'}])
def test_invalid_edits_rejected(params,changes):
    with pytest.raises(ValueError):revision.overrides(params,settings(**changes))


def test_missing_original_has_actionable_error(params):
    Path(params['video_materials'][0]['url']).unlink()
    with pytest.raises(ValueError,match='原视频已清理'):revision.overrides(params,settings())


def test_non_subtitle_job_cannot_be_regenerated(params):
    params['news_subtitle_only']=False
    with pytest.raises(ValueError,match='不是字幕成片'):revision.overrides(params,settings())


def test_review_and_material_routes_enforce_owner_and_index(params,tmp_path,monkeypatch):
    import json
    from uuid import uuid4
    from starlette.applications import Starlette
    from starlette.testclient import TestClient
    from app.services import mobile_api as api,material_upload
    task_id=str(uuid4());folder=tmp_path/'tasks'/task_id;folder.mkdir(parents=True)
    (folder/'news-owner').write_text('owner')
    (folder/'news-job-request.json').write_text(json.dumps(params))
    async def user(request):return {'employee_id':request.headers.get('x-test-owner','owner')}
    monkeypatch.setattr(api,'_user',user)
    monkeypatch.setattr(api.utils,'storage_dir',lambda name='',**kw:str(tmp_path/name))
    monkeypatch.setattr(api.utils,'task_dir',lambda job_id:str(tmp_path/'tasks'/job_id))
    monkeypatch.setattr(material_upload,'mobile_video_metadata',lambda path:{'duration':6.0,'width':100,'height':100})
    client=TestClient(Starlette(routes=api.routes));route=f'{api.PREFIX}/jobs/{task_id}'
    for suffix in ('/subtitle-review','/subtitle-materials/0'):
        assert client.get(route+suffix,headers={'x-test-owner':'someone_else'}).status_code==404
    assert client.post(route+'/retry',headers={'x-test-owner':'someone_else'},json={
        'idempotency_key':str(uuid4()),'subtitle_settings':settings()}).status_code==404
    response=client.get(route+'/subtitle-review');assert response.status_code==200,response.text
    assert response.json()['cues'][0]['start']==0.25
    assert str(tmp_path) not in response.text
    assert client.get(route+'/subtitle-materials/0').content==b'original-video'
    assert client.get(route+'/subtitle-materials/99').status_code==404


def test_expired_source_does_not_block_opening_subtitle_editor(params):
    Path(params['video_materials'][0]['url']).unlink()
    response=revision.review(params)
    assert response['cues'][0]['text']=='旧字幕'
    assert response['materials'][0]['source_available'] is False
    assert response['materials'][0]['bytes']==0
    assert response['materials'][0]['duration']==5.0
    with pytest.raises(ValueError,match='原视频已清理'):revision.overrides(params,settings())
