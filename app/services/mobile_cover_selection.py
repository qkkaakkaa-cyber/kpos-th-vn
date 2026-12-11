"""Editorial cover choices with confirmed cover-to-movie regeneration."""
import base64
import fcntl
import hashlib
import io
import os
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Lock
import time
from uuid import uuid4

from PIL import Image
from app.services import mobile_works as works

from app.services import mobile_cover_video as video
EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix='cover-video')
COVER_PREPARATION = ThreadPoolExecutor(max_workers=2, thread_name_prefix='cover-preview')
_preparing = {}
_preparing_lock = Lock()
STATE = 'app-cover-update.json'

CACHE = 'app-cover-choices.json'

def styled_choices(folder,record,params):
    from app.services import mobile_cover_styles
    try:
        result = mobile_cover_styles.choices(folder, record, params)
    except FileNotFoundError:
        result = None
    if result:
        return result
    current = works._existing_cover(folder, record)
    if not current:
        return []
    try:
        data = current.read_bytes()
        with Image.open(io.BytesIO(data)) as picture:
            picture.verify()
    except (OSError, ValueError):
        return []
    return [{'id': hashlib.sha256(data).hexdigest(), 'image': base64.b64encode(data).decode('ascii')}]



def _encode(picture):
    out = io.BytesIO()
    picture.convert('RGB').save(out, 'JPEG', quality=93)
    return out.getvalue()


def _stamp(path):
    if not path.is_file() or path.is_symlink():
        return None
    stat = path.stat()
    return [stat.st_size, stat.st_mtime_ns]


def _inputs(folder):
    folder = Path(folder)
    record = works._read(folder / works.WORK)
    params = works._request(folder)
    prepared = works._read(folder / 'script.json').get('params') or {}
    params = {**params, 'video_subject': prepared.get('video_subject') or params.get('video_subject')}
    current = works._existing_cover(folder, record)
    if current:
        try:
            with Image.open(current) as picture:
                record['landscape'] = picture.width > picture.height
        except (OSError, ValueError):
            pass
    record['tag'] = record.get('tag') or params.get('news_title_tag') or ''
    return record, params


def choices(folder):
    folder = Path(folder)
    record, params = _inputs(folder)
    ready = [folder / f'subtitle-cover-{number}.jpg' for number in (1, 2, 3)]
    title = str(record.get('title') or params.get('video_subject') or '现场视频')
    landscape = bool(record.get('landscape'))
    revision = [1, title, record.get('tag'), landscape, _stamp(video.source(folder)), [_stamp(p) for p in ready]]
    with (folder / '.app-cover-choices.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        styled = styled_choices(folder,record,params)
        if styled is not None:
            return styled
        cached = works._read(folder / CACHE)
        if cached.get('revision') == revision and len(cached.get('covers') or []) == 3:
            return cached['covers']
        values = []
        def add(data):
            try:
                with Image.open(io.BytesIO(data)) as image:
                    image.verify()
            except (OSError, ValueError):
                return
            identity = hashlib.sha256(data).hexdigest()
            if identity not in {v['id'] for v in values}:
                values.append({'id': identity, 'image': base64.b64encode(data).decode('ascii')})
        current = works._existing_cover(folder, record)
        if current:
            add(current.read_bytes())
        for path in ready:
            if len(values) == 3:
                break
            if _stamp(path):
                add(path.read_bytes())
        # Preserve the original cover. Alternatives use existing safe frame logic.
        if len(values) < 3 and not record.get('pushed') and not params.get('news_existing_cover'):
            for encoded in works._cached_share_covers(folder, record):
                if len(values) == 3:
                    break
                add(base64.b64decode(encoded))
        deadline = time.monotonic() + 6
        if len(values) < 3 and (folder / 'final-1.mp4').is_file():
            from app.services import material_upload, news_existing_cover, news_layouts
            try:
                seconds = float(record.get('seconds') or material_upload.mobile_video_metadata(str(folder / 'final-1.mp4'))['duration'])
            except (OSError, ValueError):
                seconds = 0
            with TemporaryDirectory(dir=folder, prefix='.app-cover-frame-') as temp:
                for fraction in (.23, .63, .83):
                    if len(values) == 3 or time.monotonic() >= deadline or seconds <= 0:
                        break
                    try:
                        works._capture_cover_frame(folder / 'final-1.mp4', Path(temp),
                            (seconds * fraction, [0, 0, 1000, 1000]), timeout=min(2, max(.1, deadline-time.monotonic())))
                        # _capture_cover_frame writes FRAME in the given directory.
                        frame = Path(temp) / works.FRAME
                        with Image.open(frame) as source:
                            picture = news_layouts._cover_frame(source.convert('RGB'), lambda im:
                                works._has_fullscreen_corner_badge(im) or news_existing_cover.has_newsroom_footer(im))
                            picture.save(frame, 'JPEG', quality=94)
                        add(_encode(works._work_cover(title, frame, landscape, record.get('tag') or '', works._cover_date(folder, record))))
                    except (OSError, ValueError, subprocess.SubprocessError):
                        continue
        if len(values) == 3:
            works._write(folder / CACHE, {'revision': revision, 'covers': values})
        return values


def prewarm(folder):
    folder = Path(folder)
    with _preparing_lock:
        if folder in _preparing:
            return _preparing[folder]
        if len(_preparing) >= 6:
            return None
        try:
            task = COVER_PREPARATION.submit(choices, folder)
        except RuntimeError:
            return None
        _preparing[folder] = task

    def release(_):
        with _preparing_lock:
            if _preparing.get(folder) is task:
                del _preparing[folder]

    task.add_done_callback(release)
    return task


def _preview_choices(folder):
    if os.environ.get('KPOS_WORKSPACE') != 'th':
        return choices(folder)
    from app.services import mobile_cover_styles

    record, params = _inputs(folder)
    try:
        cached = mobile_cover_styles.choices(folder, record, params, cached_only=True)
    except FileNotFoundError:
        cached = None
    if cached:
        return cached
    task = prewarm(folder)
    if task is not None:
        try:
            return task.result(timeout=1.5)
        except FutureTimeout:
            pass
    raise works.WorkError('封面正在后台准备，稍后可重新读取。', 503)


def view(folder, *, can_select):
    current = works._existing_cover(Path(folder), works._read(Path(folder) / works.WORK))
    selected = hashlib.sha256(current.read_bytes()).hexdigest() if current else ''
    record = works._read(Path(folder) / works.WORK)
    checking = bool(record) and not record.get('withdrawn') and not record.get('pushed') and works._review_state(record) == 'checking'
    return {'covers': _preview_choices(Path(folder)), 'selected_id': selected, 'can_select': can_select and not checking,
            'note': '作品检查中，完成后可选择封面。' if checking else None,
            'video_cover_embedded': video.embedded(folder), 'update': update_status(folder)}


def can_change_cover(folder, user):
    """Editors with distribution permission may prepare a shared work's cover.

    Unpublished generation jobs and withdrawn drafts stay with their author.
    This does not grant title editing, withdrawal, or platform posting rights.
    """
    folder = Path(folder)
    record = works._read(folder / works.WORK)
    owner = works._owner(folder) == user.get('employee_id')
    if record.get('withdrawn'):
        return owner
    if owner or user.get('role') == 'admin':
        return True
    return works.is_work(folder) and works.can_share(user, folder.parent)


def select(folder, option_id, user, *, progress=None):
    from app.services.mobile_work_drafts import lifecycle
    folder = Path(folder)
    if not can_change_cover(folder, user):
        raise works.WorkError('只有作者、管理员或有分享权限的同事可以更换作品封面。', 403)
    if not isinstance(option_id, str) or len(option_id) != 64:
        raise works.WorkError('请选择有效的封面。', 400)
    with lifecycle(folder):
        chosen = next((c for c in choices(folder) if c['id'] == option_id), None)
        if chosen is None:
            raise works.WorkError('封面候选已更新，请重新载入后选择。', 409)
        record = works._read(folder / works.WORK)
        if record.get('withdrawn') and works._owner(folder) != user.get('employee_id'):
            raise works.WorkError('只有作者可以修改已撤回的草稿。', 403)
        if record and not record.get('withdrawn') and not record.get('pushed') and works._review_state(record) == 'checking':
            raise works.WorkError('作品检查中，完成后可选择封面。', 409)
        data = base64.b64decode(chosen['image'])
        _replace_cover(folder, record, data, option_id, progress=progress)
    return {'ok': True, 'selected_id': option_id}


def refresh_rendered_cover(folder, data):
    """Keep the poster and the embedded cover in sync under the caller's lifecycle lock."""
    option_id = hashlib.sha256(data).hexdigest()
    _replace_cover(folder, works._read(folder / works.WORK), data, option_id)


def _replace_cover(folder, record, data, option_id, *, progress=None):
    outro = video.outro_version(works._request(folder))
    previous = video.read(folder)
    if (video.embedded(folder) and previous.get('cover_id') == option_id
            and previous.get('outro') == outro):
        return
    if progress:
        progress(3, 'preparing', '正在准备视频…')
        rendered = video.prepare(folder, data, option_id, on_progress=lambda fraction:
                                 progress(5 + 88 * fraction, 'encoding', '正在合成视频…'))
        progress(97, 'saving', '正在检查并保存视频…')
    else:
        rendered = video.prepare(folder, data, option_id)

    def apply(row):
        if row.get('title') != record.get('title') or row.get('tag') != record.get('tag'):
            raise works.WorkError('标题或封面已更新，请重新载入后选择。', 409)
        temporary = folder / '.selected-cover.jpg'
        try:
            temporary.write_bytes(data)
            temporary.chmod(0o600)
            rendered.replace(folder / 'final-1.mp4')
            temporary.replace(folder / 'cover.jpg')
            works._write(folder / video.MANIFEST, {'cover_id': option_id,
                'movie_stamp': video.stamp(folder / 'final-1.mp4'), 'outro': outro})
        finally:
            temporary.unlink(missing_ok=True)
        row['cover_revision'] = option_id
    targets = [folder/'final-1.mp4', folder/'cover.jpg', folder/video.MANIFEST, folder/works.WORK]
    with TemporaryDirectory(prefix='.cover-commit-',dir=folder) as backup:
        existing = set()
        for path in targets:
            if path.is_file():
                os.link(path,Path(backup)/path.name)
                existing.add(path.name)
        try:
            if (folder / works.WORK).is_file():
                works._update(folder, apply, allow_withdrawn=bool(record.get('withdrawn')))
            else:
                apply(record)
        except BaseException:
            for path in targets:
                if path.name in existing:(Path(backup)/path.name).replace(path)
                else:path.unlink(missing_ok=True)
            raise
        finally:
            rendered.unlink(missing_ok=True)

def update_status(folder):
    state = works._read(Path(folder) / STATE)
    try:
        os.kill(int(state.get('pid') or 0),0)
        alive = bool(state.get('pid'))
    except (OSError, ValueError, TypeError):
        alive = False
    if state.get('state') == 'processing' and (not alive or time.time()-state.get('at',0)>900):
        return {'state':'failed','error':'封面合成已中断，请重新选择封面重试。'}
    return {k:v for k,v in state.items() if k in {'state','selected_id','error','progress','stage','label'}}


def _operation(folder,identity,**fields):
    with (folder/'.app-cover-update.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        state=works._read(folder/STATE)
        if state.get('operation_id')!=identity or state.get('state')!='processing':return
        if 'progress' in fields:fields['progress']=max(state.get('progress',0),min(100,int(fields['progress'])))
        if all(state.get(k)==v for k,v in fields.items()):return
        works._write(folder/STATE,{**state,**fields})


def schedule(folder, option_id, user):
    folder = Path(folder)
    if not can_change_cover(folder, user):
        raise works.WorkError('只有作者、管理员或有分享权限的同事可以更换作品封面。',403)
    if option_id not in {c['id'] for c in choices(folder)}:
        raise works.WorkError('请选择有效的封面。',400)
    record = works._read(folder / works.WORK)
    if record.get('withdrawn') and works._owner(folder) != user.get('employee_id'):
        raise works.WorkError('只有作者可以修改已撤回的草稿。',403)
    if record and not record.get('withdrawn') and not record.get('pushed') and works._review_state(record)=='checking':
        raise works.WorkError('作品正在检查，暂时无法更换封面。',409)
    with (folder/'.app-cover-update.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        state=update_status(folder)
        if state.get('state')=='processing':
            if state.get('selected_id')!=option_id:raise works.WorkError('正在合成上一个封面，请完成后再选。',409)
            return {'ok':True,**state}
        identity=uuid4().hex
        works._write(folder/STATE,{'state':'processing','selected_id':option_id,'pid':os.getpid(),'at':time.time(),
                                  'operation_id':identity,'progress':0,'stage':'queued','label':'等待合成…'})
        def run():
            try:
                select(folder,option_id,user,progress=lambda value,stage,label:
                       _operation(folder,identity,progress=value,stage=stage,label=label))
                result={'state':'ready','progress':100,'stage':'ready','label':'合成完成'}
            except Exception:
                result={'state':'failed','stage':'failed','label':'合成失败',
                        'error':'封面没有合成成功，原视频已保留，请重新选择重试。'}
            _operation(folder,identity,**result)
        EXECUTOR.submit(run)
        return {'ok':True,'state':'processing','selected_id':option_id,'progress':0,'stage':'queued','label':'等待合成…'}


def routes(api):
    from starlette.concurrency import run_in_threadpool
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    def folder_for(request, user):
        if 'work_id' in request.path_params:
            folder = api._task_folder(request.path_params['work_id'])
            if folder.is_symlink() or not works.is_work(folder) or works._expires_at(folder, works._read(folder / works.WORK)) <= time.time():
                raise api.ApiError('作品不存在，或已过保留期。', 404)
        else:
            folder = api._owned_folder(request.path_params['task_id'], user)
            if folder.is_symlink() or not (folder / 'final-1.mp4').is_file():
                raise api.ApiError('成片尚未准备好。', 409)
        return folder

    @api._endpoint
    async def get_choices(request):
        user = await api._user(request)
        def run():
            folder = folder_for(request, user)
            can_select = can_change_cover(folder, user)
            try:
                return view(folder, can_select=can_select)
            except works.WorkError as exc:
                raise api.ApiError(str(exc), exc.status) from exc
        return JSONResponse(await run_in_threadpool(run))

    @api._endpoint
    async def save_choice(request):
        user, body = await api._user(request), await api._json(request)
        def run():
            folder = folder_for(request, user)
            try:
                return schedule(folder, body.get('option_id'), user)
            except works.WorkError as exc:
                raise api.ApiError(str(exc), exc.status) from exc
        return JSONResponse(await run_in_threadpool(run))

    @api._endpoint
    async def get_status(request):
        user = await api._user(request)
        folder = folder_for(request,user)
        return JSONResponse(update_status(folder))

    return [Route(f'{api.PREFIX}/{kind}/{{{identifier}}}/cover-choice-status', get_status, methods=['GET'])
            for kind, identifier in [('jobs', 'task_id'), ('works', 'work_id')]] + [Route(f'{api.PREFIX}/{kind}/{{{identifier}}}/cover-choices', get_choices, methods=['GET'])
            for kind, identifier in [('jobs', 'task_id'), ('works', 'work_id')]] + [
            Route(f'{api.PREFIX}/{kind}/{{{identifier}}}/cover-choice', save_choice, methods=['POST'])
            for kind, identifier in [('jobs', 'task_id'), ('works', 'work_id')]]
