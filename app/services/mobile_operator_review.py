"""Authenticated mobile routes for reviewer accounts in the Thai workspace."""

from datetime import datetime, timezone
import time
from urllib.parse import urlsplit
from uuid import uuid4

from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from app.services import mobile_work_drafts, mobile_works as works, operator_review as review
from app.services.news_auth import operator_review_enabled


class UnavailablePublisher:
    """Manual publishing records need no external publishing credentials."""

    def submit(self, work, platform, caption, schedule_at):
        raise review.OperatorError("generic")

    def cancel(self, work, publish):
        raise review.OperatorError("generic")


def _date(value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise review.OperatorError("generic")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise review.OperatorError("generic") from None
    if parsed.tzinfo is None:
        raise review.OperatorError("generic")
    return parsed


def _iso(value):
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z") if value else None


def _public_work(folder, record, store):
    params = works._request(folder)
    saved = record.get("operator_review") or {}
    tag = record.get("tag") or params.get("news_title_tag") or ""
    kind = {"THAIS快讯": "flash", "1分钟看懂": "explain", "深度解析": "deep"}.get(tag)
    kind = kind or ("deep" if params.get("news_mode") == "deep" or params.get("news_deep") else "flash")
    owner = works._owner(folder)
    uploader = store.get_user(owner) if owner else None
    return {
        "id": folder.name, "uploader_id": owner,
        "title": str(record.get("title") or params.get("video_subject") or ""),
        "type": kind, "labeled": bool(tag),
        "uploader": (uploader or {}).get("name") or works.mask(owner),
        "uploaded_at": _iso(datetime.fromtimestamp(works._uploaded_at(folder, record), timezone.utc)),
        "seconds": round(float(record.get("seconds") or 0)),
        "status": saved.get("status", review.PENDING),
        "caption": saved.get("caption", ""),
        "reject_reasons": saved.get("reject_reasons", []),
        "reject_note": saved.get("reject_note", ""),
        "reviewed_by": saved.get("reviewed_by"),
        "publishes": [{**row, "at": _date(row.get("at"))} for row in saved.get("publishes", [])],
    }


def _with_dates(work):
    return {**work, "publishes": [{**row, "at": _iso(row.get("at"))} for row in work["publishes"]]}


def _list_of(body, key, kind, length):
    value = body.get(key)
    if not isinstance(value, list) or len(value) > length or any(type(item) is not kind for item in value):
        raise review.OperatorError("generic")
    return value


def _text(body, key, length, *, default=""):
    value = body.get(key, default)
    if not isinstance(value, str) or len(value) > length:
        raise review.OperatorError("generic")
    return value


def _is_available(folder, record, now):
    return (not folder.is_symlink() and works.is_work(folder)
            and record.get("not_adopted") is not True and works._expires_at(folder, record) > now)


def routes(api, *, publisher=None):
    publish_driver = publisher or UnavailablePublisher()
    platforms = {key: cfg for key, cfg in review.PLATFORMS.items() if publisher or cfg["mode"] == "manual"}

    def endpoint(handler):
        @api._endpoint
        async def wrapped(request):
            try:
                store = api._store()
                if not operator_review_enabled(store.workspace):
                    raise review.OperatorError("forbidden")
                actor = await api._account_user(request)
                user = {**actor, "id": actor["employee_id"], "roles": [actor["role"]]}
                review.require_operator(user)
                return await handler(request, user, store)
            except review.OperatorError as exc:
                status = 403 if exc.code in {"forbidden", "selfReview"} else 400
                return JSONResponse(exc.to_dict(), status_code=status)
            except works.WorkError as exc:
                return JSONResponse(review.OperatorError("generic").to_dict(), status_code=exc.status)
        return wrapped

    @endpoint
    async def settings(request, user, store):
        language = (await api._json(request)).get("language")
        review.set_language(user, language)
        await run_in_threadpool(store.set_interface_language, user["id"], language)
        return JSONResponse({"language": language})

    @endpoint
    async def list_works(_request, user, store):
        def read():
            now = time.time()
            items = []
            for folder in works._recent_folders(api._tasks_root(), now):
                record = works._read(folder / works.WORK)
                try:
                    if _is_available(folder, record, now):
                        items.append(_with_dates(_public_work(folder, record, store)))
                except FileNotFoundError:
                    continue
            items.sort(key=lambda work: (work["uploaded_at"], work["id"]), reverse=True)
            return review.visible_works(user, items)
        return JSONResponse(await run_in_threadpool(read))

    @endpoint
    async def list_platforms(_request, _user, _store):
        return JSONResponse([{"id": key, **cfg} for key, cfg in platforms.items()])

    def get_work(request):
        folder = api._task_folder(request.path_params["id"])
        if not _is_available(folder, works._read(folder / works.WORK), time.time()):
            raise works.WorkError("作品不存在。", 404)
        return folder

    @endpoint
    async def get_video(request, _user, _store):
        folder = await run_in_threadpool(get_work, request)
        return FileResponse(folder / "final-1.mp4", media_type="video/mp4")

    def action(operation):
        @endpoint
        async def perform(request, user, store):
            body = await api._json(request)

            def update():
                folder = get_work(request)
                now = datetime.now(timezone.utc)
                with mobile_work_drafts.lifecycle(folder):
                    def change(record):
                        if not _is_available(folder, record, now.timestamp()):
                            raise works.WorkError("作品不存在。", 404)
                        work = _public_work(folder, record, store)
                        operation(user, work, record, body, now, request.path_params.get("pid"))
                        result = _with_dates(work)
                        record["operator_review"] = {key: result[key] for key in
                            ("status", "caption", "reject_reasons", "reject_note", "reviewed_by", "publishes")}
                    works._update(folder, change)
            await run_in_threadpool(update)
            return JSONResponse({"ok": True})
        return perform

    def approve(user, work, record, body, _now, _pid):
        if works._review_state(record) in {"checking", "block"}:
            raise review.OperatorError("generic")
        review.approve(user, work, _list_of(body, "checks", bool, 8))

    def reject(user, work, _record, body, _now, _pid):
        review.reject(user, work, _list_of(body, "reasons", int, review.REJECT_REASON_COUNT),
                      _text(body, "note", 1000))

    def publish(user, work, record, body, now, _pid):
        chosen = _list_of(body, "platforms", str, len(review.PLATFORMS))
        if any(key not in platforms for key in chosen) or works._review_state(record) in {"checking", "block"}:
            raise review.OperatorError("generic")
        review.publish(user, work, chosen, _text(body, "caption", 4000), _date(body.get("schedule_at")),
                       now=now, publisher=publish_driver, new_id=lambda: uuid4().hex)

    def cancel(user, work, _record, _body, _now, pid):
        review.cancel_publish(user, work, pid, publisher=publish_driver)

    def retry(user, work, record, _body, _now, pid):
        if works._review_state(record) in {"checking", "block"}:
            raise review.OperatorError("generic")
        review.retry_publish(user, work, pid, publisher=publish_driver)

    def mark_done(user, work, _record, body, now, pid):
        link = _text(body, "link", 2048).strip()
        try:
            parts = urlsplit(link)
            valid = parts.scheme in {"http", "https"} and parts.hostname and not parts.username and not parts.password
        except ValueError:
            valid = False
        if not valid or any(char.isspace() for char in link):
            raise review.OperatorError("badLink")
        review.mark_manual_done(user, work, pid, link, now=now)

    prefix = api.PREFIX + "/operator"
    work = prefix + "/works/{id}"
    return [
        Route(api.PREFIX + "/me/settings", settings, methods=["PUT"]),
        Route(prefix + "/works", list_works, methods=["GET"]),
        Route(prefix + "/platforms", list_platforms, methods=["GET"]),
        Route(work + "/video", get_video, methods=["GET", "HEAD"]),
        Route(work + "/approve", action(approve), methods=["POST"]),
        Route(work + "/reject", action(reject), methods=["POST"]),
        Route(work + "/publish", action(publish), methods=["POST"]),
        Route(work + "/publishes/{pid}/cancel", action(cancel), methods=["POST"]),
        Route(work + "/publishes/{pid}/retry", action(retry), methods=["POST"]),
        Route(work + "/publishes/{pid}/mark-done", action(mark_done), methods=["POST"]),
    ]
