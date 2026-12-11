"""Confirm verified Photos copies and retain generated server movies for seven days."""
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import time
from datetime import datetime, timezone
from uuid import uuid4

RECEIPT = 'photos-delivery.json'


class DeliveryError(ValueError):
    def __init__(self,message,status=400):
        super().__init__(message);self.status=status


def receipt(folder):
    try:
        value=json.loads((Path(folder)/RECEIPT).read_text())
        if value.get('saved_to')=='photos' and value.get('confirmed') is True:
            return value
    except (OSError,ValueError,AttributeError):pass
    return {}


def _write(folder,value):
    target=folder/RECEIPT
    if target.is_symlink():raise DeliveryError('保存确认记录无效。',409)
    temp=folder/(RECEIPT+'.'+uuid4().hex+'.tmp')
    temp.write_text(json.dumps(value,ensure_ascii=False));temp.chmod(0o600);os.replace(temp,target)


def confirm_photos_copy(folder,body):
    folder=Path(folder)
    size=body.get('video_bytes');digest=body.get('sha256')
    if (body.get('saved_to')!='photos' or type(size) is not int or size<=0
            or not isinstance(digest,str) or not re.fullmatch(r'[0-9a-f]{64}',digest)):
        raise DeliveryError('请先完整保存到手机相册，再提交保存确认。')
    lock=folder/'photos-delivery.lock'
    if lock.is_symlink():raise DeliveryError('任务目录无效。',409)
    with lock.open('a') as handle:
        os.chmod(lock,0o600);fcntl.flock(handle,fcntl.LOCK_EX)
        old=receipt(folder);movie=folder/'final-1.mp4'
        same=old.get('video_bytes')==size and hmac.compare_digest(str(old.get('sha256') or ''),digest)
        if movie.is_symlink():raise DeliveryError('成片文件无效。',409)
        if movie.is_file():
            try:
                status=json.loads((folder/'news-job-status.json').read_text())
            except (OSError,ValueError):status={}
            if status.get('state')!=1:raise DeliveryError('生成尚未完成，暂不能确认保存。',409)
            if movie.stat().st_size!=size:raise DeliveryError('视频大小不一致，服务器副本已保留。',409)
            checksum=hashlib.sha256()
            with movie.open('rb') as source:
                for chunk in iter(lambda:source.read(1024*1024),b''):checksum.update(chunk)
            if not hmac.compare_digest(checksum.hexdigest(),digest):
                raise DeliveryError('视频校验不一致，服务器副本已保留。',409)
        elif not same:
            raise DeliveryError('没有可确认的服务器成片。',404)
        confirmation={**old,'confirmed':True,'saved_to':'photos','video_bytes':size,'sha256':digest,
                      'confirmed_at':old.get('confirmed_at') or datetime.now(timezone.utc).isoformat()}
        # Confirmation never shortens the seven-day server retention period.
        confirmation['server_video_deleted'] = not movie.exists()
        _write(folder,confirmation)
        return {'ok':True,'server_video_deleted':confirmation['server_video_deleted'],'video_expires_at':retention_info(folder).get('expires_at')}


RETENTION_SECONDS = 7*24*60*60
RETENTION_FILE = 'video-retention.json'


def initialize_policy(tasks_root,now=None):
    """Existing videos receive the same seven-day grace period at rollout."""
    root=Path(tasks_root);target=root/'video-retention-policy.json'
    try:
        with target.open('x') as handle:
            json.dump({'version':1,'activated_at':time.time() if now is None else now,'days':7},handle)
        target.chmod(0o600)
    except FileExistsError:pass
    return json.loads(target.read_text())


def retention_info(folder):
    folder=Path(folder);movie=folder/'final-1.mp4'
    try:
        old=json.loads((folder/RETENTION_FILE).read_text())
        if not movie.exists():return old
    except (OSError,ValueError):pass
    if not movie.is_file() or movie.is_symlink():return {}
    try:activation=float(json.loads((folder.parent/'video-retention-policy.json').read_text()).get('activated_at',0))
    except (OSError,ValueError,TypeError):activation=0
    expires=max(movie.stat().st_mtime,activation)+RETENTION_SECONDS
    return {'expires_at':datetime.fromtimestamp(expires,timezone.utc).isoformat(),
            'video_bytes':movie.stat().st_size,'server_video_deleted':False}


def cleanup_expired(tasks_root,now=None):
    root=Path(tasks_root);now=time.time() if now is None else now
    policy=initialize_policy(root,now);activation=float(policy['activated_at']);deleted=[]
    for folder in root.iterdir():
        if not folder.is_dir() or folder.is_symlink():continue
        try:
            status=json.loads((folder/'news-job-status.json').read_text())
        except (OSError,ValueError):status={}
        if status.get('state')==4:continue
        lock=folder/'photos-delivery.lock'
        if lock.is_symlink():continue
        with lock.open('a') as handle:
            fcntl.flock(handle,fcntl.LOCK_EX)
            for movie in folder.glob('final-*.mp4'):
                if movie.is_symlink() or not movie.is_file():continue
                if max(movie.stat().st_mtime,activation)+RETENTION_SECONDS>now:continue
                if movie.name=='final-1.mp4':
                    meta=retention_info(folder)
                    meta.update(server_video_deleted=True,deleted_at=datetime.fromtimestamp(now,timezone.utc).isoformat())
                    target=folder/RETENTION_FILE;temp=folder/(RETENTION_FILE+'.tmp')
                    if target.is_symlink() or temp.is_symlink():continue
                    temp.write_text(json.dumps(meta));temp.chmod(0o600);os.replace(temp,target)
                movie.unlink();deleted.append(str(movie.relative_to(root)))
                combined=folder/movie.name.replace('final-','combined-',1)
                if combined.is_file() and not combined.is_symlink():combined.unlink()
            if not list(folder.glob('final-*.mp4')):
                for name in ['news-photo-effects.mp4','news-deep-visuals.mp4','news-reviewed-visuals.mp4','news-uploaded-visuals.mp4']:
                    p=folder/name
                    if p.is_file() and not p.is_symlink() and max(p.stat().st_mtime,activation)+RETENTION_SECONDS<=now:p.unlink()
    return {'deleted_videos':len(deleted),'files':deleted,'retention_days':7}


if __name__=='__main__':
    from app.services import finished_works_retention
    from app.utils import utils

    tasks_root = utils.storage_dir('tasks')
    uploads_root = utils.storage_dir('mobile_uploads')
    works = finished_works_retention.cleanup_expired(
        tasks_root, uploads_root, utils.storage_dir('local_videos'), apply=True)
    if Path(uploads_root).is_dir():
        finished_works_retention.cleanup_parts(Path(uploads_root))
    generated = cleanup_expired(tasks_root)
    from app.services import mobile_work_similarity
    mobile_work_similarity.maintenance(tasks_root)
    print(json.dumps({**generated, 'finished_works': works}, ensure_ascii=False))
