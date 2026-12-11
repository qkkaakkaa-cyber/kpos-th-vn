"""The upload and article work for one editor's manual video submission."""

from concurrent.futures import ThreadPoolExecutor
import fcntl
from contextlib import contextmanager
import json
from pathlib import Path
import time
from threading import BoundedSemaphore
from uuid import uuid4

from loguru import logger

from app.utils import utils

REQUEST = "mobile-manual-request.json"
RESULT = "mobile-manual-text.json"
TEXT_PROGRESS = "mobile-manual-text-progress.json"
TIMING = "mobile-manual-timing.json"
CANCELLED = "mobile-manual-cancelled.json"
_writers = ThreadPoolExecutor(max_workers=2, thread_name_prefix="manual-text")
_slots = BoundedSemaphore(6)


def read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write(path, values):
    temporary = path.with_name(f".{uuid4().hex}.json")
    try:
        with temporary.open("x", encoding="utf-8") as handle:
            temporary.chmod(0o600)
            json.dump(values, handle, ensure_ascii=False)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def start_text(folder, params):
    if not _slots.acquire(blocking=False):
        return

    def run():
        try:
            with (folder / "mobile-manual-text.lock").open("a") as handle:
                fcntl.flock(handle, fcntl.LOCK_EX)
                if _current_text(read(folder / RESULT), params) or (folder / CANCELLED).exists():
                    return
                try:
                    _write_text(folder, params, lambda message: write(folder / TEXT_PROGRESS, {"message": message}))
                except Exception:
                    logger.exception(f"manual text preparation failed: {folder.name}")
                    write(folder / RESULT, {"failed": True})
        finally:
            _slots.release()
    try:
        _writers.submit(run)
    except Exception:
        _slots.release()
        raise


@contextmanager
def locked(folder):
    with (folder / "mobile-manual.lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def editor_card_title(params):
    from app.services import news_military
    from app.services.news_country import SITE_HOST

    explicit = getattr(params, "news_manual_card_title", None)
    if explicit:
        return explicit.strip()
    if SITE_HOST == "thais.com" and not news_military.in_render():
        return (params.video_subject or "").strip()
    return ""


def _write_text(folder, params, report_progress=None, *, save_draft=None):
    from app.services import news, news_narration_review

    started = time.monotonic()
    given_title = (params.video_subject or "").strip()
    explicit_title = editor_card_title(params)
    if given_title and params.news_manual_rewrite and not explicit_title:
        # The supplied headline already grounds the short cover title.
        with ThreadPoolExecutor(max_workers=1) as short_titles:
            headline_started = time.monotonic()

            def short_title():
                headline = news._card_title(given_title, params.news_manual_text or "")
                return headline, round(time.monotonic() - headline_started, 2)

            title_job = short_titles.submit(short_title)
            script, title = news.draft_manual_text(params, report_progress, save_draft=save_draft)
            script_finished = time.monotonic()
            card_title, title_seconds = title_job.result()
    else:
        script, title = news.draft_manual_text(params, report_progress, save_draft=save_draft)
        script_finished = time.monotonic()
        if explicit_title:
            if not (news_narration_review.article_enabled() and params.news_manual_rewrite):
                title = explicit_title
            card_title = title
            title_seconds = 0
        else:
            if report_progress:
                report_progress("正在生成短标题…")
            card_title = news._card_title(title, script)
            title_seconds = round(time.monotonic() - script_finished, 2)
    from app.services import news_spoken_review
    result = {
        "editorial_version": news_narration_review.article_version(news_spoken_review.VERSION) if params.news_manual_rewrite else 0,
        "script": script, "title": title, "card_title": card_title,
        "narration_seconds": round(script_finished - started, 2),
        "title_seconds": title_seconds,
    }
    if not (folder / CANCELLED).exists():
        write(folder / RESULT, result)
    return result


def _matching_folder(params):
    key = params.news_upload_preparation_id
    if not key:
        return None
    folder = Path(utils.storage_dir("tasks")) / key
    request = read(folder / REQUEST)
    if not request or any(getattr(params, k) != request.get(k) for k in (
        "news_manual_text", "news_manual_rewrite", "news_manual_signoff",
        "news_published_date", "news_script_style", "video_subject",
        "news_duration_seconds", "voice_rate",
    )):
        return None
    return folder


def _has_text(result):
    return bool(result.get("script") and result.get("title"))


def _current_text(result, params):
    if not _has_text(result):
        return False
    from app.services.news_country import SITE_HOST
    if SITE_HOST == "thais.com" and params.news_manual_rewrite:
        from app.services import news, news_narration_review, news_spoken_review
        version = news_narration_review.article_version(news_spoken_review.VERSION)
        if news_narration_review.article_enabled():
            day = news.narration_report_date(params.news_published_date or "")
            if not result["script"].endswith(news.report_footer(day)):
                return False
        return result.get("editorial_version") == version
    return True


def reuse_or_write_text(params, report_progress=None, *, save_draft=None):
    folder = _matching_folder(params)
    if folder is None:
        return None
    last_message = ""
    with (folder / "mobile-manual-text.lock").open("a") as handle:
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                message = read(folder / TEXT_PROGRESS).get("message") or "正在完成新闻口播和标题…"
                if report_progress and message != last_message:
                    report_progress(message)
                    last_message = message
                time.sleep(0.2)
        # The background writer publishes before releasing the lock. If its
        # process stopped or its attempt failed, the renderer can take over.
        result = read(folder / RESULT)
        if not _current_text(result, params):
            return _write_text(folder, params, report_progress, save_draft=save_draft)
        return result


def prepared_card_title(params):
    folder = _matching_folder(params)
    if folder is not None:
        return read(folder / RESULT).get("card_title")
    return None
