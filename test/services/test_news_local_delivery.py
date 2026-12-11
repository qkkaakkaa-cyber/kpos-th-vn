import json,hashlib,asyncio,os
from unittest.mock import AsyncMock,patch
import pytest
from starlette.requests import Request
from app.services import mobile_api
from app.services.news_local_delivery import confirm_photos_copy,receipt,DeliveryError,initialize_policy,cleanup_expired,RETENTION_SECONDS


def prepared(tmp_path):
    p=tmp_path/'job';p.mkdir();video=b'verified generated movie'
    (p/'final-1.mp4').write_bytes(video);(p/'combined-1.mp4').write_bytes(video)
    (p/'news-job-status.json').write_text('{"state":1}');(p/'script.json').write_text('{"script":"keep me"}')
    return p,{'video_bytes':len(video),'sha256':hashlib.sha256(video).hexdigest(),'saved_to':'photos'}


def test_verified_photos_ack_keeps_seven_day_server_backup_and_is_idempotent(tmp_path):
    p,body=prepared(tmp_path);(p/'uploaded-original.mp4').write_bytes(b'owned original material')
    assert not confirm_photos_copy(p,body)['server_video_deleted']
    assert (p/'final-1.mp4').exists();assert (p/'combined-1.mp4').exists()
    assert (p/'script.json').is_file();assert (p/'uploaded-original.mp4').is_file()
    assert receipt(p)['sha256']==body['sha256']
    assert confirm_photos_copy(p,body)['ok']


def test_seven_day_retention_has_rollout_grace_and_never_removes_original_upload(tmp_path):
    p,body=prepared(tmp_path);(p/'uploaded-original.mp4').write_bytes(b'original')
    os.utime(p/'final-1.mp4',(1000,1000));initialize_policy(tmp_path,2000)
    assert cleanup_expired(tmp_path,2000+RETENTION_SECONDS-1)['deleted_videos']==0
    assert (p/'final-1.mp4').exists()
    assert cleanup_expired(tmp_path,2000+RETENTION_SECONDS+1)['deleted_videos']==1
    assert not (p/'final-1.mp4').exists()
    assert (p/'uploaded-original.mp4').exists();assert (p/'script.json').exists()


def test_cleanup_does_not_touch_active_generation_even_when_file_is_old(tmp_path):
    p,_=prepared(tmp_path);(p/'news-job-status.json').write_text('{"state":4}')
    os.utime(p/'final-1.mp4',(1000,1000));initialize_policy(tmp_path,2000)
    assert cleanup_expired(tmp_path,2000+RETENTION_SECONDS+1)['deleted_videos']==0
    assert (p/'final-1.mp4').exists()


@pytest.mark.parametrize('update',[{'saved_to':'cache'},{'sha256':'0'*64},{'video_bytes':1}])
def test_unconfirmed_or_mismatched_copy_never_deletes_server_video(tmp_path,update):
    p,body=prepared(tmp_path)
    with pytest.raises(DeliveryError):confirm_photos_copy(p,{**body,**update})
    assert (p/'final-1.mp4').is_file()


def test_ack_preserves_video_while_generation_is_running(tmp_path):
    p,body=prepared(tmp_path);(p/'news-job-status.json').write_text('{"state":4}')
    with pytest.raises(DeliveryError):confirm_photos_copy(p,body)
    assert (p/'final-1.mp4').is_file()


def test_foreign_owner_is_rejected_before_delivery_cleanup(tmp_path):
    req=Request({'type':'http','method':'POST','path':'/jobs/x/saved-to-photos','headers':[], 'path_params':{'task_id':'x'}})
    with patch.object(mobile_api,'_user',AsyncMock(return_value={'employee_id':'other'})),patch.object(mobile_api,'_json',AsyncMock(return_value={})),patch.object(mobile_api,'_owned_folder',side_effect=mobile_api.ApiError('任务不存在。',404)),patch('app.services.news_local_delivery.confirm_photos_copy') as clean:
        response=asyncio.run(mobile_api.confirm_local_video(req))
    assert response.status_code==404;clean.assert_not_called()


def test_expired_video_still_has_completed_task_and_script_record(tmp_path):
    p,body=prepared(tmp_path)
    (p/'news-job-request.json').write_text('{"video_subject":"news","news_source_url":"https://thais.com/news-1/"}')
    os.utime(p/'final-1.mp4',(1000,1000));initialize_policy(tmp_path,2000)
    cleanup_expired(tmp_path,2000+RETENTION_SECONDS+1)
    with patch.object(mobile_api.news_jobs,'get_status',return_value={'state':1,'progress':100}):
        job=mobile_api._job(p)
    assert job['state']=='complete';assert not job['has_video']
    assert job['server_video_deleted'];assert job['script_ready'];assert job['video_bytes']==body['video_bytes']
    assert job['video_expires_at']
