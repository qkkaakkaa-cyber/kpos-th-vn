"""Retry an editor's failed job through the ordinary generation queue."""
import fcntl
import json
import os
from pathlib import Path
from uuid import UUID, uuid4

from app.services import news_author_review, news_jobs
from app.utils import utils


class RetryError(ValueError):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


def _read(path):
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def retry_generation(task_id, owner, idempotency_key=None, *, replacement=None, overrides=None):
    task_id = str(UUID(str(task_id)))
    if idempotency_key is not None:
        idempotency_key = str(idempotency_key)
        try:
            idempotency_key = str(UUID(idempotency_key))
        except ValueError:
            # Older web builds send the job ID followed by Date.now().
            prefix, _, timestamp = idempotency_key.rpartition('-')
            if prefix != task_id or len(timestamp) != 13 or not timestamp.isascii() or not timestamp.isdecimal():
                raise RetryError('重试请求无效，请返回任务详情后重试。', 400) from None
    folder = Path(utils.storage_dir('tasks')) / task_id
    if news_author_review.task_owner(folder) != str(owner):
        raise RetryError('任务不存在。', 404)
    lock_path = folder / 'retry.lock'
    if lock_path.is_symlink():
        raise RetryError('任务记录无效。')
    with lock_path.open('a') as lock:
        os.chmod(lock_path, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = news_jobs.get_status(task_id) or _read(folder / 'recovery-status.json')
        if state.get('author_abandoned'):
            raise RetryError('这条稿件已放弃。')
        completed = bool(overrides) and (state.get('state') == 1
                                         or (not state and (folder / 'final-1.mp4').is_file()))
        if state.get('state') != -1 and not completed:
            raise RetryError('只有失败或已终止的任务可以再次生成。')
        record_path = folder / 'retry.json'
        old = _read(record_path)
        if idempotency_key and idempotency_key in old.get('requests', {}):
            return old['requests'][idempotency_key]
        previous = old.get('latest')
        if previous and (news_jobs.get_status(previous) or {}).get('state') == 4:
            if overrides:
                raise RetryError('这条记录已有一次生成在运行，请等它完成后再试。')
            return previous
        original = _read(folder / 'news-job-request.json')
        prepared = _read(folder / 'script.json').get('params') or {}
        if not original:
            raise RetryError('原来的生成设置已丢失，请回到新闻页重新选择。')
        # A preparation failure has no script.json. Once prepared, the existing
        # checked script/materials can be used without another article import.
        values = prepared if prepared.get('video_script') and prepared.get('video_materials') else original
        if (values is original and state.get('state') == -1 and original.get('news_quick_video_file')
                and (overrides or {}).get('news_duration_seconds', original.get('news_duration_seconds'))
                == original.get('news_duration_seconds')):
            from app.services.task_artifacts import NARRATION_DRAFT_FILE

            saved = _read(folder / NARRATION_DRAFT_FILE).get('script')
            if isinstance(saved, str) and saved.strip():
                values = {**original, 'video_script': saved}
        if replacement is not None:
            index, material, needs_check = replacement
            materials = list(original.get('video_materials') or [])
            if (not original.get('news_manual_upload') or index != state.get('failed_material_index')
                    or not 1 <= index <= len(materials)):
                raise RetryError('这条任务没有可在该位置替换的素材。')
            materials[index - 1] = material
            pending = set(original.get('news_upload_pending_checks') or [])
            if needs_check:
                pending.add(index)
            else:
                pending.discard(index)
            values = {**original, 'video_materials': materials, 'news_upload_pending_checks': sorted(pending)}
        elif state.get('failed_material_index'):
            raise RetryError(f"请先替换第 {state['failed_material_index']} 个素材。")
        if original.get('news_manual_upload'):
            duration_changed = ('news_duration_seconds' in (overrides or {})
                                and overrides['news_duration_seconds'] != original.get('news_duration_seconds'))
            duration_failed = any(message in str(state.get('error') or '') for message in (
                '原视频时长不足', '当前口播明显超过所选时长', '口播只有', '口播信息过短',
            ))
            if (duration_changed or duration_failed) and original.get('news_manual_rewrite') and original.get('news_manual_text'):
                if replacement is None and not original.get('video_script'):
                    values = original
                values = {**values, 'video_script': '', 'news_upload_preparation_id': '',
                          'news_duration_seconds': original.get('news_duration_seconds')}
            values = {**values, 'news_replaces_job_id': task_id}
        materials = values.get('video_materials') or []
        if values.get('news_deep') and any((item.get('source_info') or {}).get('deep_asset') for item in materials):
            from app.services.news_reviewed_visuals import restore_deep_motion

            if not all(Path(item.get('url') or '').is_file() for item in materials):
                raise RetryError('原来的审定画面已清理，无法保留原画面。请回到原新闻重新生成。')
            try:
                values = {**values, 'video_materials': restore_deep_motion(folder, materials)}
            except ValueError as exc:
                raise RetryError(str(exc)) from exc
        from app.models.schema import VideoParams
        params = VideoParams(**{**values, **(overrides or {})})
        if not params.news_source_url and not params.news_manual_upload and not params.news_review_id:
            raise RetryError('这条任务缺少新闻链接或上传素材，请重新选择。')
        for item in params.video_materials or []:
            if not Path(item.url).is_file():
                if params.news_source_url and not params.news_manual_upload and not params.news_review_id:
                    params = VideoParams(**{**original, **(overrides or {})})
                    break
                raise RetryError('原来的上传素材已清理，请重新上传。')
        new_id = str(uuid4())
        takeover = news_author_review.read(folder).get('takeover')
        if takeover:
            news_jobs.submit_generation(new_id, params, str(owner), takeover=takeover)
        else:
            news_jobs.submit_generation(new_id, params, str(owner))
        requests = dict(list((old.get('requests') or {}).items())[-19:])
        if idempotency_key:
            requests[idempotency_key] = new_id
        temporary = record_path.with_name('retry-' + uuid4().hex + '.tmp')
        temporary.write_text(json.dumps({'latest': new_id, 'requests': requests}), encoding='utf-8')
        temporary.chmod(0o600)
        os.replace(temporary, record_path)
        return new_id
