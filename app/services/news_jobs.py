"""Run each news job in its own process group so cancellation stops its encoders."""

from dataclasses import dataclass, field
from datetime import datetime
import json
import os
from pathlib import Path
from queue import Empty, Full, Queue
import signal
import subprocess
import sys
import threading
import time
from contextlib import nullcontext
from uuid import UUID, uuid4

from app.config import config
from app.models import const
from app.controllers.manager.memory_manager import InMemoryTaskManager
from app.services import automation_review, news_author_review, state, webui_task
from app.utils import utils
from app.utils.request_logging import sanitize_payload

EVENT_PREFIX = "NEWS_JOB_EVENT "
# A worker that reports nothing (no log line, no progress) for this long is
# considered stuck and is stopped, so a hung request can't block the queue.
STALL_SECONDS = 15 * 60
_lock = threading.RLock()
_SUPERVISOR_ID = uuid4().hex
_manual_queue = InMemoryTaskManager(max_concurrent_tasks=1, max_queued_tasks=20)
_automatic_queue = InMemoryTaskManager(max_concurrent_tasks=1, max_queued_tasks=4)
_deep_queue = InMemoryTaskManager(max_concurrent_tasks=1, max_queued_tasks=20)


@dataclass
class _Job:
    owner: str
    manual: bool = False
    cancel: threading.Event = field(default_factory=threading.Event)
    finished: bool = False
    started: bool = False
    author_confirmed: bool = False
    wordpress_article: bool = False


_jobs: dict[str, _Job] = {}


def _folder(task_id):
    return Path(utils.task_dir(str(UUID(task_id))))


def _save(task_id, fields):
    snapshot = {"task_id": task_id, **fields, "supervisor_id": _SUPERVISOR_ID}
    target = _folder(task_id) / "news-job-status.json"
    temporary = target.with_name("news-job-status-" + uuid4().hex + ".tmp")
    temporary.write_text(json.dumps(snapshot, ensure_ascii=False, default=str), encoding="utf-8")
    temporary.chmod(0o600)
    temporary.replace(target)
    state.state.update_task(task_id, **{k: v for k, v in snapshot.items() if k != "task_id"})
    from app.services import mobile_generation_points
    try:
        mobile_generation_points.settle(_folder(task_id), snapshot)
    except OSError:
        from loguru import logger
        logger.warning("剪辑积分退回暂未完成，积分账本读取时将重试。")
    return snapshot


def _automatic_author_review_due(folder, snapshot, *, now=None):
    if not isinstance(snapshot, dict) or snapshot.get("state") != const.TASK_STATE_AWAITING_REVIEW:
        return False
    draft = news_author_review.read(folder)
    if draft.get("automatic") is not True or draft.get("confirmed"):
        return False
    started = snapshot.get("automation_review_started_at")
    if started is None:
        try:
            # Older drafts wrote the request when first staged. Taking over only edits the draft.
            started = (folder / "news-job-request.json").stat().st_mtime
        except OSError:
            return False
    return automation_review.expired(started, now=now)


def _expire_author_review(task_id, folder):
    with _lock:
        snapshot = json.loads((folder / "news-job-status.json").read_text(encoding="utf-8"))
        now = time.time()
        if not _automatic_author_review_due(folder, snapshot, now=now):
            return snapshot
        return _save(task_id, {**snapshot, "state": const.TASK_STATE_FAILED, "progress": 0,
                              "cancelled": True, "cancel_requested": False, "author_abandoned": True,
                              "automation_review_expired_at": now,
                              "news_phase": automation_review.EXPIRED_NOTICE, "error": ""})


def expire_pending_author_reviews(tasks_root):
    if os.environ.get("KPOS_WORKSPACE") != "th":
        return
    for status_file in Path(tasks_root).glob("*/news-job-status.json"):
        folder = status_file.parent
        try:
            if folder.is_symlink() or not (folder / news_author_review.DRAFT_FILE).is_file():
                continue
            if str(UUID(folder.name)) != folder.name:
                continue
            snapshot = json.loads(status_file.read_text(encoding="utf-8"))
            if _automatic_author_review_due(folder, snapshot):
                _expire_author_review(folder.name, folder)
        except (ValueError, OSError):
            continue


def get_status(task_id):
    try:
        folder = _folder(task_id)
        snapshot = json.loads((folder / "news-job-status.json").read_text(encoding="utf-8"))
        if os.environ.get("KPOS_WORKSPACE") == "th" and _automatic_author_review_due(folder, snapshot):
            return _expire_author_review(task_id, folder)
        if snapshot.get("state") == const.TASK_STATE_PROCESSING and snapshot.get("supervisor_id") != _SUPERVISOR_ID:
            snapshot = _save(task_id, {**snapshot, "state": const.TASK_STATE_FAILED,
                                      "progress": 0, "error": "服务重启，任务已中断，请重新生成。"})
        return snapshot
    except (ValueError, OSError):
        return None


def task_logs_enabled():
    return os.environ.get("KPOS_WORKSPACE") != "th"


def _log(task_id, message):
    if not task_logs_enabled():
        return
    message = str(sanitize_payload(str(message))).replace("\x1b", "")[:1200].rstrip()
    line = datetime.now().strftime("%H:%M:%S") + "  " + message
    webui_task._append_task_log(task_id, line)
    target = _folder(task_id) / "news-task.log"
    with target.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")
    target.chmod(0o600)


def get_logs(task_id):
    if not task_logs_enabled():
        return []
    records = webui_task.get_task_logs(task_id)
    if records:
        return records
    try:
        with (_folder(task_id) / "news-task.log").open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - 32000))
            return handle.read().decode("utf-8", errors="replace").splitlines()[-100:]
    except (ValueError, OSError):
        return []


def can_cancel(task_id, owner):
    with _lock:
        job = _jobs.get(task_id)
        return bool(job and job.owner == str(owner) and not job.finished and not job.cancel.is_set())


def cancel_generation(task_id, owner):
    with _lock:
        job = _jobs.get(task_id)
        if not job or job.owner != str(owner) or job.finished or job.cancel.is_set():
            return False
        job.cancel.set()
        current = get_status(task_id) or {}
        _save(task_id, {**current, "state": const.TASK_STATE_PROCESSING,
                        "cancel_requested": True, "news_phase": "正在终止任务并释放资源…"})
        _log(task_id, "收到终止请求，正在停止本任务的生成进程。")
        if not job.started:
            _save(task_id, {**current, "state": const.TASK_STATE_FAILED, "progress": 0,
                            "cancelled": True, "cancel_requested": False,
                            "news_phase": "任务已终止", "error": ""})
            _log(task_id, "已从等待队列取消，此任务不会开始生成。")
        return True


def _stop_process(process):
    """Only signal the new process group created for this exact child."""
    if process.poll() is not None:
        return
    if os.name == "posix":
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass
        # Also stop encoders which survived the worker's SIGTERM.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:
        process.kill()
    process.wait(timeout=5)


def _run_news_job(task_id, job):
    process = None
    final = None
    output_stop = threading.Event()
    reader = None
    try:
        with _lock:
            job.started = True
        # Each worker loads its own configuration when it starts. Flush pending
        # settings before spawning it, then release the lock while it runs.
        with (nullcontext() if job.manual else config.runtime_config_lock()):
            if job.cancel.is_set():
                return
            from app.services import news_military

            environment = news_military.worker_environment(job.owner)
            _log(task_id, "开始处理新闻任务。")
            process = subprocess.Popen(
                [sys.executable, "-u", "-m", "app.services.news_worker", task_id,
                 *(["--author-confirmed"] if job.author_confirmed else [])],
                cwd=str(Path(__file__).resolve().parents[2]),
                env=environment,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                start_new_session=os.name == "posix",
            )
        messages = Queue(maxsize=200)

        def enqueue(line):
            while not output_stop.is_set():
                try:
                    messages.put(line, timeout=0.2)
                    return True
                except Full:
                    continue
            return False

        def read_output():
            try:
                for line in process.stdout:
                    if not enqueue(line):
                        return
            finally:
                enqueue(None)

        reader = threading.Thread(target=read_output, daemon=True)
        reader.start()
        last_activity = time.monotonic()
        while True:
            if job.cancel.is_set():
                output_stop.set()
                _stop_process(process)
                break
            try:
                line = messages.get(timeout=0.2)
            except Empty:
                if time.monotonic() - last_activity > STALL_SECONDS:
                    _log(task_id, f"生成进程已经{STALL_SECONDS // 60}分钟没有任何进展，判定为卡住，正在自动终止。")
                    output_stop.set()
                    _stop_process(process)
                    raise RuntimeError(f"生成超过{STALL_SECONDS // 60}分钟没有任何进展，已自动终止（可能卡住了），请重新生成。")
                continue
            last_activity = time.monotonic()
            if line is None:
                break
            if not line.startswith(EVENT_PREFIX):
                continue  # Library stdout is not part of the public task log.
            event = json.loads(line[len(EVENT_PREFIX):])
            if event.get("event") == "log":
                _log(task_id, event["message"])
            elif event.get("event") == "state":
                fields = event["data"]
                fields.pop("task_id", None)
                if fields.get("state") in (const.TASK_STATE_COMPLETE, const.TASK_STATE_FAILED, const.TASK_STATE_AWAITING_REVIEW):
                    final = fields
                else:
                    with _lock:
                        if not job.cancel.is_set():
                            _save(task_id, fields)
        process.wait(timeout=5)
        if not final and not job.cancel.is_set():
            raise RuntimeError("生成进程异常退出，请稍后重试。")
    except Exception as exc:
        if process is not None:
            try:
                _stop_process(process)
            except (OSError, subprocess.TimeoutExpired):
                pass
        final = {"state": const.TASK_STATE_FAILED, "progress": 0,
                 "error": str(sanitize_payload(str(exc)))[:500]}
    finally:
        output_stop.set()
        if reader:
            reader.join(timeout=1)
        if process is not None and process.stdout:
            process.stdout.close()
        with _lock:
            if job.cancel.is_set():
                final = {"state": const.TASK_STATE_FAILED,
                         "cancelled": True, "cancel_requested": False,
                         "news_phase": "任务已终止", "error": ""}
                _log(task_id, "任务已终止，生成进程已停止，可以重新选择文章或制作选项。")
            if final:
                _save(task_id, {**(get_status(task_id) or {}), **final})
            job.finished = True
            _jobs.pop(task_id, None)
        if final and final.get("state") == const.TASK_STATE_COMPLETE:
            folder = _folder(task_id)
            if (folder / 'final-1.mp4').is_file():
                if job.wordpress_article:
                    from app.services import mobile_wordpress_push
                    from loguru import logger

                    try:
                        mobile_wordpress_push.deliver(task_id)
                    except (OSError, ValueError) as exc:
                        logger.warning("WordPress article delivery can be retried ({})", type(exc).__name__)
                if os.environ.get("KPOS_WORKSPACE") == "th":
                    from app.services import mobile_work_similarity

                    mobile_work_similarity.prewarm_push(folder, job.owner)


def wordpress_story_posts(folder):
    try:
        items = json.loads((folder / "wordpress-article-push").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    return tuple(items) if isinstance(items, list) and all(type(post) is int and post > 0 for post in items) else ()


def submit_generation(task_id, params, owner, *, automatic=False, takeover=None, wordpress_article=False,
                      wordpress_posts=()):
    from app.services import news_narration_review

    params = news_narration_review.render_params(params, owner)
    if automatic:
        params = params.model_copy(update={"n_threads": min(params.n_threads or 2, 2)})
    folder = _folder(task_id)
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o700)
    request = folder / "news-job-request.json"
    job = _Job(owner=str(owner), manual=bool(getattr(params, "news_manual_upload", False)),
               wordpress_article=wordpress_article)
    with _lock:
        if task_id in _jobs or request.exists():
            raise ValueError("此任务已经提交。")
        if takeover:
            news_author_review.write(folder, {"automatic": True, "takeover": takeover})
        if wordpress_article:
            (folder / "wordpress-article-push").write_text(json.dumps(wordpress_posts), encoding="utf-8")
        request.write_text(params.model_dump_json(), encoding="utf-8")
        request.chmod(0o600)
        # Who started the job, so the iOS app can list each editor's videos.
        owner_file = folder / "news-owner"
        owner_file.write_text(str(owner), encoding="utf-8")
        owner_file.chmod(0o600)
        _jobs[task_id] = job
        _save(task_id, {"state": const.TASK_STATE_PROCESSING, "progress": 0,
                        "news_phase": "任务已提交，等待开始…",
                        "video_subject": params.video_subject,
                        "news_source_url": params.news_source_url})
        _log(task_id, "任务已提交。")
    try:
        from app.services import mobile_generation_points
        if not params.news_author_review:
            mobile_generation_points.charge(folder, owner, params)
        if automatic:
            manager = _automatic_queue
        elif job.manual:
            manager = _manual_queue
        elif params.news_deep:
            manager = _deep_queue
        else:
            manager = webui_task._task_manager
        manager.add_task(_run_news_job, task_id, job)
    except Exception:
        with _lock:
            _jobs.pop(task_id, None)
        _save(task_id, {"state": const.TASK_STATE_FAILED, "progress": 0,
                        "error": "任务提交失败，请稍后重试。"})
        raise


def take_over_author_review(task_id, owner, name, *, shared=False):
    with _lock:
        folder = _folder(task_id)
        draft = news_author_review.read(folder)
        snapshot = get_status(task_id) or {}
        if snapshot.get("automation_review_expired_at"):
            raise ValueError(automation_review.EXPIRED_NOTICE)
        if not draft.get("automatic") or snapshot.get("state") != const.TASK_STATE_AWAITING_REVIEW:
            raise ValueError("这条稿件当前无法接管。")
        takeover = draft.get("takeover")
        if takeover:
            if takeover["owner"] != owner:
                raise ValueError("这条稿件已由其他编辑接管。")
            return
        if not shared and news_author_review.assigned_owner(folder) != owner:
            raise ValueError("没有接管这条稿件的权限。")
        news_author_review.write(folder, {**draft, "confirmed": False, "takeover": {"owner": owner, "name": name}})


def author_review(task_id, owner, *, title, script):
    with _lock:
        folder = _folder(task_id)
        snapshot = get_status(task_id) or {}
        if news_author_review.task_owner(folder) != str(owner):
            raise ValueError("任务不存在。")
        if snapshot.get("automation_review_expired_at"):
            raise ValueError(automation_review.EXPIRED_NOTICE)
        if snapshot.get("state") != const.TASK_STATE_AWAITING_REVIEW:
            raise ValueError("这条稿件当前不可确认。")
        draft = news_author_review.read(folder)
        if not draft:
            raise ValueError("草稿不存在。")
        if draft.get("automatic") and not draft.get("takeover"):
            raise ValueError("请先人工接管这条稿件。")
        confirmed = news_author_review.confirmed_copy(draft, title, script)
        news_author_review.write(folder, confirmed)
        _save(task_id, {**snapshot, "video_subject": confirmed["title"], "news_phase": "稿件已确认，待生成视频"})


def abandon_author_review(task_id, owner, *, shared=False):
    with _lock:
        folder = _folder(task_id)
        snapshot = get_status(task_id) or {}
        draft = news_author_review.read(folder)
        can_abandon_shared = shared and draft.get("automatic") and not draft.get("takeover")
        if (news_author_review.task_owner(folder) != str(owner) and
                snapshot.get("author_abandoned_by") != owner and not can_abandon_shared):
            raise ValueError("任务不存在。")
        if snapshot.get("author_abandoned"):
            return
        if snapshot.get("state") != const.TASK_STATE_AWAITING_REVIEW:
            raise ValueError("这条稿件已进入下一步，当前无法放弃。")
        _save(task_id, {**snapshot, "state": const.TASK_STATE_FAILED, "progress": 0,
                        "cancelled": True, "author_abandoned": True, "author_abandoned_by": owner,
                        "cancel_requested": False,
                        "news_phase": "已放弃", "error": ""})


def render_author_review(task_id, owner, *, edits=None, subtitles=None):
    from app.models.schema import VideoParams
    from app.services import mobile_generation_points
    from app.services.task_artifacts import _write_json_atomic

    with _lock:
        folder = _folder(task_id)
        if news_author_review.task_owner(folder) != str(owner):
            raise ValueError("任务不存在。")
        snapshot = get_status(task_id) or {}
        if snapshot.get("automation_review_expired_at"):
            raise ValueError(automation_review.EXPIRED_NOTICE)
        draft = news_author_review.read(folder)
        if draft.get("automatic") and not draft.get("takeover"):
            raise ValueError("请先人工接管这条稿件。")
        if edits is not None and not (draft.get("automatic") and draft.get("takeover")):
            raise ValueError("仅已接管的自动稿件可直接生成。")
        if edits is None and not draft.get("confirmed"):
            raise ValueError("请先确认口播稿。")
        if ((task_id in _jobs and _jobs[task_id].author_confirmed) or
                snapshot.get("state") == const.TASK_STATE_COMPLETE):
            return
        if snapshot.get("state") != const.TASK_STATE_AWAITING_REVIEW:
            raise ValueError("这条稿件目前无法开始生成。")
        prepared = draft
        full_editor = edits is not None and "mode" in edits
        if edits is not None:
            mode = ({"source": "original", "verbatim": "narration"}.get(str(edits["mode"]))
                    if full_editor else edits.get("audio_mode"))
            script = edits.get("text") if full_editor else edits.get("script")
            if mode == "original":
                script = ""
            elif mode != "narration":
                raise ValueError("请选择原声或加口播。")
            elif not isinstance(script, str) or not 10 <= len(script.strip()) <= 800:
                raise ValueError("口播需要10至800字。")
            prepared = news_author_review.confirmed_copy(draft, edits.get("title"), script)
            prepared["original_audio"] = mode == "original"
        request_file = folder / "news-job-request.json"
        original_request = json.loads(request_file.read_text(encoding="utf-8"))
        original = VideoParams.model_validate(original_request)
        params = news_author_review.apply_confirmed(folder, original, draft=prepared)
        if full_editor:
            settings = news_author_review.takeover_render_settings(
                folder, original, edits, narration=mode == "narration", subtitles=subtitles)
            params = params.model_copy(update=settings)
        automatic = draft.get("automatic") is True
        job = _Job(owner=str(owner), manual=automatic, author_confirmed=True)
        try:
            if edits is not None:
                news_author_review.write(folder, prepared)
            if automatic:
                # Retries and later edits use the saved title and audio choice.
                _write_json_atomic(request_file, params.model_dump(mode="json"))
            _jobs[task_id] = job
            if not automatic:
                mobile_generation_points.charge(folder, owner, params)
            _save(task_id, {**snapshot, "state": const.TASK_STATE_PROCESSING, "progress": 30,
                            "video_subject": prepared["title"], "news_phase": "开始生成视频…"})
            webui_task._task_manager.add_task(_run_news_job, task_id, job)
        except Exception:
            _jobs.pop(task_id, None)
            if edits is not None:
                news_author_review.write(folder, draft)
                _write_json_atomic(request_file, original_request)
                _save(task_id, snapshot)
                raise
            _save(task_id, {**snapshot, "state": const.TASK_STATE_FAILED, "progress": 0,
                            "error": "任务提交失败，请稍后重试。"})
            raise
