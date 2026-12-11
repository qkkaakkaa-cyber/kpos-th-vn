import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path
from uuid import uuid4
import pytest
from PIL import Image
from starlette.applications import Starlette
from starlette.testclient import TestClient
from app.services import mobile_cover_selection as covers, mobile_works as works, mobile_api as api

OWNER={'employee_id':'owner','role':'editor'}
STYLED_CHOICES = covers.styled_choices


def picture(path, color):
    image=Image.new('RGB',(108,192),color);image.save(path,'JPEG')


@pytest.fixture
def job(tmp_path,monkeypatch):
    monkeypatch.setattr(covers,'styled_choices',lambda *args:None)
    folder=tmp_path/str(uuid4());folder.mkdir()
    (folder/'news-owner').write_text('owner')
    (folder/'news-job-request.json').write_text(json.dumps({'news_manual_upload':True,'news_subtitle_only':True,'video_subject':'原来的标题'}))
    (folder/'work.json').write_text(json.dumps({'pushed':True,'title':'原来的标题','uploaded_at':__import__('time').time(),'review':{'state':'pass'}}))
    (folder/'final-1.mp4').write_bytes(b'original movie must remain unchanged')
    for number,color in enumerate(('red','green','blue'),1):picture(folder/f'subtitle-cover-{number}.jpg',color)
    (folder/'cover.jpg').write_bytes((folder/'subtitle-cover-1.jpg').read_bytes())
    monkeypatch.setattr(api.utils,'storage_dir',lambda *args,**kwargs:str(tmp_path))
    monkeypatch.setattr(api,'_task_folder',lambda identity:tmp_path/identity)
    def render(folder,data,identity,**kwargs):
        source=folder/covers.video.SOURCE
        if not source.exists():__import__('os').link(folder/'final-1.mp4',source)
        target=folder/'.app-cover-render.mp4';target.write_bytes(b'rendered '+identity.encode());return target
    monkeypatch.setattr(covers.video,'prepare',render)
    return folder


def test_three_choices_save_rebuilds_movie_and_survives_reopen(job):
    movie=(job/'final-1.mp4').read_bytes();record=works._read(job/'work.json')
    first=covers.view(job,can_select=True)
    assert len(first['covers'])==3 and len({c['id'] for c in first['covers']})==3
    second=first['covers'][1]
    assert covers.select(job,second['id'],OWNER)['selected_id']==second['id']
    reopened=covers.view(job,can_select=True)
    assert reopened['selected_id']==second['id'] and reopened['covers']==first['covers']
    assert (job/'cover.jpg').read_bytes()==base64.b64decode(second['image'])
    assert (job/'final-1.mp4').read_bytes()!=movie
    assert (job/covers.video.SOURCE).read_bytes()==movie
    assert covers.video.embedded(job)
    saved=works._read(job/'work.json')
    assert saved['uploaded_at']==record['uploaded_at'] and saved['review']==record['review']
    assert saved['cover_revision']==second['id']


def test_thai_title_edit_updates_the_embedded_cover_and_preserves_publication(job, monkeypatch):
    monkeypatch.setenv('KPOS_WORKSPACE', 'th')
    (job / 'news-job-request.json').write_text(json.dumps({
        'news_finished_work': True, 'news_subtitle_only': True, 'video_subject': '原来的标题',
    }))
    shares = [{'platform': 'Facebook', 'by': 'owner'}]
    works._update(job, lambda row: row.update(pushed=False, shares=shares))
    original = (job / 'final-1.mp4').read_bytes()
    prior_cover = (job / 'cover.jpg').read_bytes()
    from app.services.mobile_work_drafts import lifecycle

    with lifecycle(job):
        covers.refresh_rendered_cover(job, prior_cover)
    monkeypatch.setattr(works, '_work_cover', lambda *a, **kw: Image.new('RGB', (108, 192), 'green'))
    monkeypatch.setattr(works, '_add_work_cover_mark', lambda canvas, row: canvas)
    edited = works.edit(job, OWNER, title='修改后的标题')

    new_cover = (job / 'cover.jpg').read_bytes()
    assert new_cover != prior_cover
    assert edited['title'] == '修改后的标题'
    assert edited['cover_revision'] == hashlib.sha256(new_cover).hexdigest()
    assert edited['shares'] == shares
    assert covers.video.embedded(job)
    assert (job / covers.video.SOURCE).read_bytes() == original

    with lifecycle(job):
        works.render_cover(job, edited)
    assert (job / 'cover.jpg').read_bytes() == new_cover
    assert covers.video.embedded(job)


@pytest.mark.parametrize('identity',['','../cover.jpg','a'*64,None,123])
def test_invalid_or_stale_option_never_changes_cover(job,identity):
    before=(job/'cover.jpg').read_bytes()
    with pytest.raises(works.WorkError):covers.select(job,identity,OWNER)
    assert (job/'cover.jpg').read_bytes()==before


def test_non_owner_cannot_change_app_cover(job):
    with pytest.raises(works.WorkError) as exc:covers.select(job,covers.choices(job)[1]['id'],{'employee_id':'other','role':'editor'})
    assert exc.value.status==403


def test_withdrawn_record_owner_can_edit_cover_without_restoring_work(job):
    works._update(job,lambda row:row.update(withdrawn={'at':1}))
    chosen=covers.choices(job)[1]['id']
    assert covers.select(job,chosen,OWNER)['selected_id']==chosen
    assert works._read(job/'work.json')['withdrawn']=={'at':1}
    assert not works.is_work(job) and not works.pushed(job)
    with pytest.raises(works.WorkError,match='作者'):
        covers.select(job,covers.choices(job)[2]['id'],{'employee_id':'admin','role':'admin'})


def test_ready_subtitle_covers_do_not_extract_or_redraw(job,monkeypatch):
    def forbidden(*args,**kwargs):pytest.fail('Ready covers must not download, probe, render or regenerate')
    monkeypatch.setattr(works,'_capture_cover_frame',forbidden)
    monkeypatch.setattr(works,'_work_cover',forbidden)
    assert len(covers.choices(job))==3


def test_pure_job_cover_selection_does_not_turn_it_into_a_work(job):
    (job/'work.json').unlink()
    chosen=covers.choices(job)[2]
    covers.select(job,chosen['id'],OWNER)
    assert not (job/'work.json').exists()
    assert hashlib.sha256((job/'cover.jpg').read_bytes()).hexdigest()==chosen['id']


def test_routes_read_and_owner_selection_permissions(job,monkeypatch):
    async def user(request):return {'employee_id':request.headers.get('x-owner','owner'),'role':'editor'}
    monkeypatch.setattr(api,'_user',user)
    client=TestClient(Starlette(routes=covers.routes(api)))
    base=f'{api.PREFIX}/works/{job.name}'
    got=client.get(base+'/cover-choices');assert got.status_code==200,got.text
    assert len(got.json()['covers'])==3 and got.json()['can_select']
    peer=client.get(base+'/cover-choices',headers={'x-owner':'other'})
    assert peer.status_code==200 and not peer.json()['can_select']
    identity=got.json()['covers'][1]['id']
    assert client.post(base+'/cover-choice',json={'option_id':identity},headers={'x-owner':'other'}).status_code==403
    assert client.post(base+'/cover-choice',json={'option_id':identity}).status_code==200
    assert client.get(f'{api.PREFIX}/jobs/{job.name}/cover-choices',headers={'x-owner':'other'}).status_code==404


def test_concurrent_selections_leave_consistent_cover_and_revision(job):
    options=covers.choices(job)
    with ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(lambda c:covers.select(job,c['id'],OWNER),options[1:]))
    assert hashlib.sha256((job/'cover.jpg').read_bytes()).hexdigest()==works._read(job/'work.json')['cover_revision']


@pytest.mark.parametrize("available", [0, 1, 2])
def test_use_available_covers_when_three_cannot_be_generated(job, monkeypatch, available):
    from app.services import material_upload

    for number in range(available + 1, 4):
        (job / f'subtitle-cover-{number}.jpg').unlink()
    if available == 0:
        (job / 'cover.jpg').unlink()

    def unavailable(*args):
        raise ValueError('unavailable')

    monkeypatch.setattr(material_upload, 'mobile_video_metadata', unavailable)
    monkeypatch.setenv('KPOS_WORKSPACE', 'vn')
    first = covers.view(job, can_select=True)
    assert len(first['covers']) == available
    assert (job / 'final-1.mp4').is_file()
    if available == 2:
        option = first['covers'][1]
        assert covers.select(job, option['id'], OWNER)['selected_id'] == option['id']


def test_styled_cover_failure_uses_current_cover_without_unreviewed_frames(job, monkeypatch):
    from app.services import mobile_cover_styles

    monkeypatch.setenv('KPOS_WORKSPACE', 'vn')
    monkeypatch.setattr(covers, 'styled_choices', STYLED_CHOICES)
    monkeypatch.setattr(mobile_cover_styles, 'choices', lambda *_: None)

    def forbidden(*args, **kwargs):
        pytest.fail('A failed safety selection must not use unreviewed frames.')

    monkeypatch.setattr(works, '_capture_cover_frame', forbidden)
    current = (job / 'cover.jpg').read_bytes()
    result = covers.choices(job)
    assert len(result) == 1
    assert base64.b64decode(result[0]['image']) == current
    (job / 'cover.jpg').unlink()
    assert covers.choices(job) == []


def test_checking_work_does_not_allow_selection_before_review(job):
    works._update(job,lambda row:row.update(pushed=False,review={'state':'checking'}))
    response=covers.view(job,can_select=True)
    assert response['can_select'] is False and '检查中' in response['note']
    before=(job/'cover.jpg').read_bytes()
    with pytest.raises(works.WorkError,match='检查中'):covers.select(job,response['covers'][1]['id'],OWNER)
    assert (job/'cover.jpg').read_bytes()==before


def test_failed_rebuild_preserves_complete_movie_cover_and_record(job,monkeypatch):
    files=['final-1.mp4','cover.jpg','work.json']
    before={name:(job/name).read_bytes() for name in files}
    def fail(*args):raise RuntimeError('encoder failed')
    monkeypatch.setattr(covers.video,'prepare',fail)
    with pytest.raises(RuntimeError):covers.select(job,covers.choices(job)[1]['id'],OWNER)
    assert before=={name:(job/name).read_bytes() for name in files}


def test_saving_same_completed_cover_does_not_encode_twice(job,monkeypatch):
    identity=covers.choices(job)[1]['id'];covers.select(job,identity,OWNER)
    monkeypatch.setattr(covers.video,'prepare',lambda *args:pytest.fail('duplicate encode'))
    covers.select(job,identity,OWNER)


def test_background_operation_deduplicates_and_reports_failure(job,monkeypatch):
    import threading,time
    entered,release=threading.Event(),threading.Event()
    def slow(*args,**kwargs):entered.set();release.wait(3);raise ValueError('failed')
    monkeypatch.setattr(covers.video,'prepare',slow)
    identity=covers.choices(job)[1]['id']
    first=covers.schedule(job,identity,OWNER);assert first['state']=='processing'
    assert entered.wait(2)
    assert covers.schedule(job,identity,OWNER)['state']=='processing'
    with pytest.raises(works.WorkError,match='上一个'):covers.schedule(job,covers.choices(job)[2]['id'],OWNER)
    release.set()
    for _ in range(100):
        if covers.update_status(job).get('state')=='failed':break
        time.sleep(.01)
    assert covers.update_status(job)['state']=='failed'
    assert covers.update_status(job)['progress']<100
    assert (job/'final-1.mp4').read_bytes()==b'original movie must remain unchanged'


def test_progress_survives_reopen_and_only_reaches_100_after_commit(job,monkeypatch):
    import threading,time
    entered,release=threading.Event(),threading.Event();calls=[]
    original=covers.video.prepare
    def render(*args,on_progress=None):
        calls.append(True);on_progress(.25);entered.set();assert release.wait(3)
        return original(*args)
    monkeypatch.setattr(covers.video,'prepare',render)
    identity=covers.choices(job)[1]['id']
    assert covers.schedule(job,identity,OWNER)['progress']==0
    try:
        assert entered.wait(2)
        status=covers.view(job,can_select=True)['update']
        assert status['progress']==27 and status['stage']=='encoding'
        assert (job/'final-1.mp4').read_bytes()==b'original movie must remain unchanged'
        assert covers.schedule(job,identity,OWNER)['progress']==27 and len(calls)==1
    finally:release.set()
    for _ in range(100):
        status=covers.update_status(job)
        if status.get('state')!='processing':break
        time.sleep(.01)
    assert status['state']=='ready' and status['progress']==100
    assert covers.video.embedded(job) and len(calls)==1


def test_progress_never_regresses_and_stale_workers_cannot_overwrite_new_operation(job):
    works._write(job/covers.STATE,{'state':'processing','operation_id':'new','progress':50})
    covers._operation(job,'new',progress=20,stage='encoding')
    covers._operation(job,'old',state='ready',progress=100)
    assert works._read(job/covers.STATE)['progress']==50
    assert works._read(job/covers.STATE)['state']=='processing'
    covers._operation(job,'new',state='ready',progress=100)
    covers._operation(job,'new',progress=70)
    assert works._read(job/covers.STATE)['progress']==100


def test_commit_failure_rolls_back_movie_cover_record_and_manifest(job,monkeypatch):
    paths=['final-1.mp4','cover.jpg','work.json']
    before={name:(job/name).read_bytes() for name in paths}
    original=works._write
    def write(path,value):
        if path.name==covers.video.MANIFEST:raise OSError('full disk')
        return original(path,value)
    monkeypatch.setattr(works,'_write',write)
    with pytest.raises(OSError):covers.select(job,covers.choices(job)[1]['id'],OWNER)
    assert before=={name:(job/name).read_bytes() for name in paths}
    assert not (job/covers.video.MANIFEST).exists()


PUBLISHER = {'employee_id': 'MK-6622222', 'role': 'editor'}


def test_distribution_editor_can_change_shared_work_cover(job):
    works._write(job.parent / works.SHARERS, {'employees': [PUBLISHER['employee_id']]})
    assert covers.can_change_cover(job, PUBLISHER)
    chosen = covers.choices(job)[1]['id']
    assert covers.select(job, chosen, PUBLISHER)['selected_id'] == chosen
    assert covers.video.embedded(job)
    assert works._owner(job) == OWNER['employee_id']


@pytest.mark.parametrize('draft', ['unsubmitted', 'withdrawn'])
def test_distribution_permission_cannot_change_other_authors_private_draft(job, draft, monkeypatch):
    works._write(job.parent / works.SHARERS, {'employees': [PUBLISHER['employee_id']]})
    if draft == 'withdrawn':
        works._update(job, lambda row: row.update(withdrawn={'at': 1}))
    else:
        works._update(job, lambda row: row.update(pushed=False))
    before = {name: (job/name).read_bytes() for name in ('work.json', 'final-1.mp4', 'cover.jpg')}
    assert not covers.can_change_cover(job, PUBLISHER)
    monkeypatch.setattr(covers.video, 'prepare', lambda *a, **kw: pytest.fail('unauthorized render'))
    chosen = covers.choices(job)[1]['id']
    for action in (covers.select, covers.schedule):
        with pytest.raises(works.WorkError) as exc:
            action(job, chosen, PUBLISHER)
        assert exc.value.status == 403
    assert before == {name: (job/name).read_bytes() for name in before}


def test_distribution_route_read_write_permissions_agree_and_revocation_blocks(job, monkeypatch):
    import time
    works._write(job.parent / works.SHARERS, {'employees': [PUBLISHER['employee_id']]})
    async def user(request): return PUBLISHER
    monkeypatch.setattr(api, '_user', user)
    client = TestClient(Starlette(routes=covers.routes(api)))
    base = f'{api.PREFIX}/works/{job.name}'
    got = client.get(base + '/cover-choices')
    assert got.status_code == 200 and got.json()['can_select'] is True
    assert client.get(f'{api.PREFIX}/jobs/{job.name}/cover-choices').status_code == 404
    chosen = got.json()['covers'][1]['id']
    result = client.post(base + '/cover-choice', json={'option_id': chosen})
    assert result.status_code == 200, result.text
    for _ in range(100):
        if covers.update_status(job).get('state') != 'processing': break
        time.sleep(.01)
    assert covers.update_status(job)['state'] == 'ready'
    assert covers.video.embedded(job)
    works._write(job.parent / works.SHARERS, {'employees': []})
    assert client.get(base + '/cover-choices').json()['can_select'] is False
    assert client.post(base + '/cover-choice', json={'option_id': chosen}).status_code == 403


def test_distribution_permission_does_not_skip_work_review(job):
    works._write(job.parent / works.SHARERS, {'employees': [PUBLISHER['employee_id']]})
    works._update(job, lambda row: row.update(pushed=False, review={'state': 'checking'}))
    (job / 'news-job-request.json').write_text(json.dumps({'news_finished_work': True}))
    assert works.is_work(job) and covers.can_change_cover(job, PUBLISHER)
    assert not covers.view(job, can_select=True)['can_select']
    with pytest.raises(works.WorkError, match='检查'):
        covers.schedule(job, covers.choices(job)[1]['id'], PUBLISHER)
