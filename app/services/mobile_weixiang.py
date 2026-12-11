"""The Thailand works outbox for the paired Weixiang desktop app."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
import hashlib
import json
import os
import re
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Lock
import time
from urllib.parse import urlsplit
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from loguru import logger
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from app.services import weixiang_review

_VIDEO_EXPORTER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="weixiang-video")
_VIDEO_EXPORT_LOCK = Lock()
_video_export = None
_video_export_retry = {}
_EXPORT_NAME = re.compile(r"weixiang-[0-9a-f]{64}\.mp4")

_LEASE = 15 * 60
_RECEIVER_FRESH = 3 * 60
_NEWS_TIMEZONE = ZoneInfo("Asia/Bangkok")
_UPLOAD_STATES = {"queued", "uploading", "saved", "scheduled", "paused", "review", "failed"}
HISTORY_OWNER = "MK-6661986"
_HISTORY_PAGE_SIZE = 30


def _xiaohongshu_permalink(value):
    if not isinstance(value, str) or len(value) > 2048:
        raise ValueError("请提供已公开的小红书作品链接。")
    parts = urlsplit(value.strip())
    match = re.fullmatch(r"/(?:explore|discovery/item)/([0-9a-fA-F]{24})/?", parts.path)
    if (parts.scheme != "https" or parts.netloc.lower() not in ("xiaohongshu.com", "www.xiaohongshu.com")
            or match is None):
        raise ValueError("请提供已公开的小红书作品链接。")
    return f"https://www.xiaohongshu.com/explore/{match[1].lower()}"


def _xiaohongshu_publication(record):
    return next((item for item in reversed(record.get("shares") or [])
                 if isinstance(item, dict) and item.get("platform") == "小红书"
                 and item.get("method") == "weixiang"), None)


def _stamp(path):
    if not path or not path.is_file() or path.is_symlink():
        return None
    stat = path.stat()
    return [stat.st_size, stat.st_mtime_ns]


def _descriptor(folder, works):
    record = works._read(folder / works.WORK)
    video = folder / "final-1.mp4"
    title = str(record.get("title") or works._request(folder).get("video_subject") or "").strip()
    descriptor = {"title": title, "video": _stamp(video)}
    if _military_work(folder):
        descriptor["category"] = "military"
    return descriptor, video


def _merge_cover(video, cover, destination, source_stamp, cover_stamp):
    global _video_export
    try:
        from app.services import mobile_cover_video

        with TemporaryDirectory(dir=video.parent, prefix=".weixiang-render-") as scratch:
            staged = Path(scratch) / "video.mp4"
            mobile_cover_video.prepare_handoff(video, cover, staged)
            if _stamp(video) != source_stamp or _stamp(cover) != cover_stamp:
                return
            if staged.stat().st_nlink == 1:
                staged.chmod(0o600)
            staged.replace(destination)
    except Exception as exc:
        logger.warning("Weixiang cover merge will retry for {} ({})", video.parent.name, type(exc).__name__)
        with _VIDEO_EXPORT_LOCK:
            _video_export_retry[destination] = time.monotonic() + 120
    finally:
        with _VIDEO_EXPORT_LOCK:
            _video_export = None


def _delivery_video(folder, works, record, video):
    """Return a stable export, or schedule the merge and let other jobs proceed."""
    source_stamp = _stamp(video)
    if not source_stamp or not source_stamp[0]:
        return None
    cover = works._existing_cover(folder, record)
    cover_stamp = _stamp(cover)
    if not cover_stamp or not cover_stamp[0]:
        cover, cover_stamp = None, None
    revision = hashlib.sha256(json.dumps(["cover-only-v1", source_stamp, cover.name if cover else None,
                                         cover_stamp]).encode()).hexdigest()
    destination = folder / f"weixiang-{revision}.mp4"
    if _stamp(destination):
        return destination

    global _video_export
    with _VIDEO_EXPORT_LOCK:
        now = time.monotonic()
        for failed, retry in list(_video_export_retry.items()):
            if retry <= now:
                _video_export_retry.pop(failed)
        if _video_export is None and destination not in _video_export_retry:
            _video_export = destination
            try:
                _VIDEO_EXPORTER.submit(_merge_cover, video, cover, destination, source_stamp, cover_stamp)
            except RuntimeError:
                _video_export = None
                raise
    return None


def _connect(root):
    folder = Path(root).parent / "weixiang"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    conn = sqlite3.connect(folder / "outbox.sqlite3", timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """CREATE TABLE IF NOT EXISTS outbox (
               id TEXT PRIMARY KEY,
               owner TEXT NOT NULL,
               work TEXT NOT NULL,
               revision TEXT NOT NULL,
               descriptor TEXT NOT NULL,
               state TEXT NOT NULL,
               created REAL NOT NULL,
               leased_until REAL NOT NULL DEFAULT 0,
               lease TEXT NOT NULL DEFAULT '',
               note TEXT NOT NULL DEFAULT '',
               UNIQUE(owner, work, revision)
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS upload_reports (
               job TEXT PRIMARY KEY, state TEXT NOT NULL, note TEXT NOT NULL, updated REAL NOT NULL
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS receiver_activity (
               owner TEXT PRIMARY KEY, checked REAL NOT NULL
           )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS receive_receipts (
               job TEXT PRIMARY KEY, received REAL NOT NULL
           )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS video_deliveries (
               job TEXT PRIMARY KEY, filename TEXT NOT NULL, bytes INTEGER NOT NULL
           )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS handoff_history (
               job TEXT NOT NULL, stage TEXT NOT NULL, note TEXT NOT NULL, at REAL NOT NULL
           )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS handoff_history_by_job ON handoff_history(job, at DESC)")
    return conn


def _remember(conn, job, stage, note, at):
    conn.execute("INSERT INTO handoff_history(job,stage,note,at) "
                 "SELECT id,?,?,? FROM outbox WHERE id=? AND owner=?", (stage, note, at, job, HISTORY_OWNER))


def _receiver_activity(conn, owner, now):
    row = conn.execute("SELECT checked FROM receiver_activity WHERE owner=?", (owner,)).fetchone()
    checked = row["checked"] if row else None
    if checked is None:
        state = "unseen"
    else:
        state = "recent" if now - checked <= _RECEIVER_FRESH else "stale"
    return {"state": state, "last_checked_at": checked}


def _clock_label(timestamp):
    return datetime.fromtimestamp(timestamp, _NEWS_TIMEZONE).strftime("%m月%d日 %H:%M:%S") + "（泰国时间）"


def _receive_status(row, receipt, activity, now):
    state, note = row["state"], row["note"]
    claimed = row["leased_until"] - _LEASE if state == "receiving" else None
    if state == "received":
        confirmed = f"狗子助手已于 {_clock_label(receipt['received'])} 确认收到作品。" if receipt else "狗子助手已确认收到作品。"
        return state, " ".join(filter(None, (confirmed, note)))
    if state == "receiving" and row["leased_until"] > now:
        return state, f"狗子助手已于 {_clock_label(claimed)} 领取，等待下载完成回执。"
    if state not in ("waiting", "receiving"):
        return state, note
    if state == "receiving":
        note = "上次领取超时，等待重新查收。"
    if activity["state"] == "unseen":
        detail = "服务器还没收到这个接收账号的查收请求。"
    else:
        checked = _clock_label(activity["last_checked_at"])
        detail = (f"狗子助手最近查收于 {checked}，这条仍在队列。"
                  if activity["state"] == "recent" else f"狗子助手最近查收于 {checked}，之后已有超过3分钟未查收。")
    return "waiting", " ".join(filter(None, (note, detail)))


def _public(row, conn, *, now=None):
    descriptor = json.loads(row["descriptor"])
    report = conn.execute("SELECT state,note,updated FROM upload_reports WHERE job=?", (row["id"],)).fetchone()
    receipt = conn.execute("SELECT received FROM receive_receipts WHERE job=?", (row["id"],)).fetchone()
    delivery = conn.execute("SELECT bytes FROM video_deliveries WHERE job=?", (row["id"],)).fetchone()
    now = time.time() if now is None else now
    activity = _receiver_activity(conn, row["owner"], now)
    state, note = _receive_status(row, receipt, activity, now)
    upload_note = " ".join(filter(None, (note, report["note"]))) if report and report["note"] else ""
    upload_state = report["state"] if report else None
    if state == "review":
        upload_state, upload_note = "paused", note
    category = descriptor.get("category", "news")
    return {"id": row["id"], "work_id": row["work"], "title": descriptor["title"],
            "publication_code": row["id"] if category != "military" else None,
            "category": category, "category_label": "军事" if category == "military" else "新闻",
            "video_bytes": delivery["bytes"] if delivery else descriptor["video"][0], "state": state, "note": note, "receiver": activity,
            "received_at": receipt["received"] if receipt else None,
            "created_at": row["created"], "upload_state": upload_state,
            "upload_note": upload_note, "upload_updated_at": report["updated"] if report else None}


def _work_history(root, works, offset):
    def record_for(folder):
        record = works._read(folder / works.WORK)
        timestamps = []
        for share in record.get("shares", []):
            if not isinstance(share, dict) or share.get("platform") != "视频号":
                continue
            try:
                stamp = datetime.fromisoformat(share["at"])
                timestamps.append((stamp if stamp.tzinfo else stamp.replace(tzinfo=_NEWS_TIMEZONE)).timestamp())
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
        return max(timestamps, default=None)

    now = time.time()
    with closing(_connect(root)) as conn:
        records = conn.execute(
            """SELECT o.*, max(o.created, coalesce(u.updated, 0), coalesce(r.received, 0),
                              coalesce((SELECT max(h.at) FROM handoff_history h WHERE h.job=o.id), 0)) AS last_activity
               FROM outbox o LEFT JOIN upload_reports u ON u.job=o.id
                             LEFT JOIN receive_receipts r ON r.job=o.id
               WHERE o.owner=? ORDER BY last_activity DESC, o.created DESC, o.id DESC LIMIT ? OFFSET ?""",
            (HISTORY_OWNER, _HISTORY_PAGE_SIZE + 1, offset),
        ).fetchall()
        jobs = []
        for row in records[:_HISTORY_PAGE_SIZE]:
            job = _public(row, conn, now=now)
            events = [dict(event) for event in conn.execute(
                "SELECT stage,note,at FROM handoff_history WHERE job=? ORDER BY at DESC, rowid DESC LIMIT 30",
                (row["id"],),
            )]
            events.append({"stage": "handoff_waiting", "at": job["created_at"], "note": ""})
            if job["received_at"] and not any(event["stage"] == "handoff_received" for event in events):
                events.append({"stage": "handoff_received", "at": job["received_at"], "note": ""})
            current_stage = "upload_" + job["upload_state"] if job["upload_state"] else ""
            if current_stage and not any(event["stage"] == current_stage and event["at"] == job["upload_updated_at"] for event in events):
                events.append({"stage": current_stage, "at": job["upload_updated_at"], "note": job["upload_note"]})
            registered = record_for(Path(root) / job["work_id"])
            if registered is not None:
                events.append({"stage": "published_recorded", "at": registered, "note": ""})
            job.update(events=sorted(events, key=lambda event: event["at"], reverse=True),
                       last_activity=max(row["last_activity"], registered or 0),
                       publication_recorded_at=registered)
            jobs.append(job)
    return {"jobs": jobs, "next_offset": offset + _HISTORY_PAGE_SIZE if len(records) > _HISTORY_PAGE_SIZE else None}


def _receiver(root, works):
    if os.environ.get("KPOS_WORKSPACE") != "th":
        return None
    owner = works._read(Path(root).parent / "weixiang" / "automatic.json").get("owner")
    if not isinstance(owner, str) or not owner:
        return None
    from app.services.news_auth import StaffStore

    staff = StaffStore().get_user(owner)
    return owner if staff and works.can_share(staff, root) else None


def _military_work(folder):
    from app.services import news_military

    try:
        return (folder / "news-owner").read_text(encoding="utf-8").strip() == news_military.OWNER
    except OSError:
        return False


def _eligible(folder, record, works):
    return (works.is_work(folder) and works._expires_at(folder, record) > time.time()
            and not record.get("not_adopted")
            and not any(isinstance(item, dict) and item.get("platform") == "视频号"
                        for item in record.get("shares", [])))


def _queue_work(root, folder, owner, descriptor, *, retry=False, review_note=""):
    raw = json.dumps(descriptor, ensure_ascii=False)
    revision = hashlib.sha256(raw.encode()).hexdigest()
    key = (owner, folder.name, revision)
    with closing(_connect(root)) as conn, conn:
        conn.execute(
            """INSERT OR IGNORE INTO outbox(id,owner,work,revision,descriptor,state,created)
               VALUES (?,?,?,?,?,'waiting',?)""",
            (str(uuid4()), *key, raw, time.time()),
        )
        row = conn.execute("SELECT * FROM outbox WHERE owner=? AND work=? AND revision=?", key).fetchone()
        if review_note:
            _hold_for_review(conn, row, review_note)
        elif retry or row["state"] == "review":
            requeued = conn.execute("UPDATE outbox SET state='waiting',note='' "
                                    "WHERE id=? AND (state='review' OR (? AND state='failed'))",
                                    (row["id"], retry)).rowcount
            if requeued:
                _remember(conn, row["id"], "handoff_waiting", "已确认，等待交接。", time.time())
        return _public(conn.execute("SELECT * FROM outbox WHERE id=?", (row["id"],)).fetchone(), conn)


def _hold_for_review(conn, row, note):
    if row["state"] in ("waiting", "receiving", "failed", "review"):
        changed = conn.execute(
            """UPDATE outbox SET state='review',note=?,lease='',leased_until=0
               WHERE id=? AND (state!='review' OR note!=?)""", (note, row["id"], note)).rowcount
        if changed:
            _remember(conn, row["id"], "handoff_review", note, time.time())


def _require_review(folder, record, works):
    checks, _ = weixiang_review.pending(folder, record, works)
    return weixiang_review.notice(checks) if checks else ""


def enqueue_work(folder, record, works, owner, *, retry=False):
    descriptor, source = _descriptor(folder, works)
    if not descriptor["title"] or not descriptor["video"] or not descriptor["video"][0]:
        raise ValueError("作品的标题或视频尚未准备好。")
    queued = _queue_work(folder.parent, folder, owner, descriptor, retry=retry,
                         review_note=_require_review(folder, record, works))
    if queued["state"] == "waiting":
        _delivery_video(folder, works, record, source)
    return queued


def latest_for_work(folder, owner, receiver):
    with closing(_connect(folder.parent)) as conn:
        row = conn.execute("SELECT * FROM outbox WHERE work=? AND owner IN (?,?) ORDER BY created DESC LIMIT 1",
                           (folder.name, owner, receiver or owner)).fetchone()
        return _public(row, conn) if row else None


def _pending(root):
    return Path(root).parent / "weixiang" / "approved"


def note_approval(folder):
    """Write an intent before committing the review, so a restart can still deliver it."""
    if os.environ.get("KPOS_WORKSPACE") != "th":
        return None
    target = folder.parent.parent / "weixiang" / "automatic.json"
    if not target.is_file():
        return None
    pending = _pending(folder.parent)
    pending.mkdir(parents=True, mode=0o700, exist_ok=True)
    marker = pending / folder.name
    marker.touch(mode=0o600)
    return marker


def _dispatch_approved(root, marker, owner, works):
    folder = Path(root) / marker.name
    try:
        record = works._read(folder / works.WORK)
        if works.publication_block(folder, record) or not _eligible(folder, record, works):
            marker.unlink(missing_ok=True)
            return
        state = works._review_state(record)
        if state == "checking":
            return
        if state == "pass":
            descriptor, _ = _descriptor(folder, works)
            if not descriptor["title"] or not descriptor["video"] or not descriptor["video"][0]:
                return
            enqueue_work(folder, record, works, owner)
        marker.unlink(missing_ok=True)
    except (OSError, sqlite3.Error) as exc:
        logger.warning("Weixiang approval dispatch will retry for {} ({})", marker.name, type(exc).__name__)


def dispatch_approval(folder, marker):
    if marker is None:
        return
    from app.services import mobile_works

    if owner := _receiver(folder.parent, mobile_works):
        _dispatch_approved(folder.parent, marker, owner, mobile_works)


def routes(api, works):
    prefix = api.PREFIX

    async def permitted(request, *, include_user=False):
        user = await api._user(request)
        if api._store().workspace != "th":
            raise api.ApiError("狗子助手入口仅用于泰国工作区。", 404)
        if not await run_in_threadpool(works.can_share, user, api._tasks_root()):
            raise api.ApiError("没有作品导出权限。", 403)
        return user if include_user else user["employee_id"]

    def work_folder(work_id):
        folder = api._task_folder(work_id)
        if not works.is_work(folder) or works._expires_at(folder, works._read(folder / works.WORK)) <= time.time():
            raise api.ApiError("作品已撤回或已过保留期。", 404)
        return folder

    def get_record(conn, request, owner):
        try:
            job_id = str(UUID(request.path_params["job_id"]))
        except ValueError as error:
            raise api.ApiError("交接任务不存在。", 404) from error
        row = conn.execute("SELECT * FROM outbox WHERE id = ? AND owner = ?", (job_id, owner)).fetchone()
        if row is None:
            raise api.ApiError("交接任务不存在。", 404)
        return row

    def require_lease(row, lease):
        if not lease or row["lease"] != lease or row["leased_until"] <= time.time() or row["state"] != "receiving":
            raise api.ApiError("狗子助手的领取凭证已失效，请重新领取。", 409)

    @api._endpoint
    async def enqueue(request):
        owner = await permitted(request)
        def run():
            folder = work_folder(request.path_params["work_id"])
            root = api._tasks_root()
            record = works._read(folder / works.WORK)
            if block := works.publication_block(folder, record):
                raise api.ApiError(block, 409)
            if not _eligible(folder, record, works):
                raise api.ApiError("只有仍可采用且未发布到视频号的作品可以交接。", 409)
            state = works._review_state(record)
            if state == "checking":
                raise api.ApiError("作品正在检查，请稍后再交给狗子助手。", 409)
            if state == "block":
                raise api.ApiError("作品审核不建议发布，处理后重新审核再交接。", 409)
            try:
                return enqueue_work(folder, record, works, _receiver(root, works) or owner, retry=state == "look")
            except ValueError as exc:
                raise api.ApiError(str(exc), 409) from exc

        return JSONResponse(await run_in_threadpool(run), status_code=201)

    @api._endpoint
    async def approve(request):
        user = await permitted(request, include_user=True)
        if user.get("role") not in ("admin", "editor") or works.is_automation_owner(user["employee_id"]):
            raise api.ApiError("请由有发布权限的编辑人工审核。", 403)
        body = await api._json(request)
        if body.get("confirmed") is not True or not re.fullmatch(r"[0-9a-f]{64}", str(body.get("revision") or "")):
            raise api.ApiError("请先核对成片，再确认放行。", 409)

        def run():
            from app.services.mobile_work_drafts import lifecycle

            folder = work_folder(request.path_params["work_id"])
            with lifecycle(folder):
                def accept(record):
                    if block := works.publication_block(folder, record):
                        raise api.ApiError(block, 409)
                    if not _eligible(folder, record, works) or works._review_state(record) == "checking":
                        raise api.ApiError("作品不可交接，或检查尚未完成。", 409)
                    items = (record.get("review") or {}).get("items") or {}
                    if works._review_state(record) == "block" and (
                            (items.get("violence") or {}).get("state") != "block"
                            or any(item.get("state") == "block" for key, item in items.items() if key != "violence")):
                        raise api.ApiError("还有其他检查项未通过，请先处理。", 409)
                    checks, revision = weixiang_review.assessment(folder, record, works)
                    if not checks or revision != body["revision"]:
                        raise api.ApiError("作品或审核结果已更新，请刷新后重新核对。", 409)
                    record["weixiang_review_approval"] = {"revision": revision, "by": user["employee_id"], "at": time.time()}
                record = works._update(folder, accept)
                return enqueue_work(folder, record, works, _receiver(folder.parent, works) or user["employee_id"], retry=True)

        return JSONResponse(await run_in_threadpool(run), status_code=201)

    @api._endpoint
    async def listing(request):
        owner = await permitted(request)
        work_id = request.query_params.get("work_id")

        def run():
            root = api._tasks_root()
            receiver = _receiver(root, works) if work_id else None
            public_shares = []
            if work_id:
                folder = work_folder(work_id)
                marker = _pending(root) / folder.name
                if receiver and marker.is_file():
                    _dispatch_approved(root, marker, receiver, works)
                if entry := _xiaohongshu_publication(works._read(folder / works.WORK)):
                    public_shares.append({"by": "狗子助手", "platform": "小红书", "at": entry.get("at"),
                                          "method": "weixiang", "permalink": entry.get("permalink")})
            args = (owner, receiver or owner, work_id) if work_id else (owner, owner)
            suffix = " AND work=?" if work_id else ""
            with closing(_connect(root)) as conn:
                rows = conn.execute(
                    "SELECT * FROM outbox WHERE owner IN (?,?)" + suffix + " ORDER BY created DESC LIMIT 40", args
                ).fetchall()
                now = time.time()
                return {"jobs": [_public(row, conn, now=now) for row in rows],
                        "receiver": _receiver_activity(conn, receiver or owner, now),
                        "publications": public_shares}

        return JSONResponse(await run_in_threadpool(run))

    @api._endpoint
    async def history(request):
        owner = await permitted(request)
        if owner != HISTORY_OWNER:
            raise api.ApiError("这个工号没有狗子助手记录的查看权限。", 403)
        offset = request.query_params.get("offset", "0")
        if not re.fullmatch(r"\d{1,8}", offset):
            raise api.ApiError("记录页码无效。")
        page = await run_in_threadpool(_work_history, api._tasks_root(), works, int(offset))
        return JSONResponse(page, headers={"Cache-Control": "private, no-store"})

    @api._endpoint
    async def claim(request):
        owner = await permitted(request)
        body = await api._json(request)
        categories = body.get("categories")
        supports_military = isinstance(categories, list) and "military" in categories

        def run():
            root = api._tasks_root()
            if _receiver(root, works) == owner:
                for marker in _pending(root).glob("*"):
                    _dispatch_approved(root, marker, owner, works)
            now = time.time()
            with closing(_connect(root)) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    """INSERT INTO receiver_activity(owner,checked) VALUES (?,?)
                       ON CONFLICT(owner) DO UPDATE SET checked=max(receiver_activity.checked,excluded.checked)""",
                    (owner, now),
                )
                conn.execute(
                    """UPDATE outbox SET state='waiting', lease='', leased_until=0
                       WHERE owner=? AND state='receiving' AND leased_until<=?""", (owner, now)
                )
                rows = conn.execute(
                    "SELECT * FROM outbox WHERE owner=? AND state='waiting' ORDER BY created", (owner,)
                )
                for row in rows:
                    original = json.loads(row["descriptor"])
                    folder = root / row["work"]
                    category = original.get("category", "news")
                    if category == "military" and not supports_military:
                        continue
                    descriptor, source = _descriptor(folder, works)
                    record = works._read(folder / works.WORK)
                    block = works.publication_block(folder, record)
                    if block or original != descriptor or not _eligible(folder, record, works):
                        note = block or "原作品已更新或不可交接。"
                        conn.execute("UPDATE outbox SET state='failed',note=? WHERE id=?",
                                     (note, row["id"]))
                        _remember(conn, row["id"], "handoff_failed", note, now)
                        continue
                    if notice := _require_review(folder, record, works):
                        _hold_for_review(conn, row, notice)
                        continue
                    video = _delivery_video(folder, works, record, source)
                    if video is None:
                        continue
                    stamp = _stamp(video)
                    if not stamp or not stamp[0]:
                        continue
                    lease = uuid4().hex
                    conn.execute("UPDATE outbox SET state='receiving', lease=?, leased_until=? WHERE id=?",
                                 (lease, now + _LEASE, row["id"]))
                    conn.execute("INSERT OR REPLACE INTO video_deliveries(job,filename,bytes) VALUES (?,?,?)",
                                 (row["id"], video.name, stamp[0]))
                    _remember(conn, row["id"], "handoff_receiving", "", now)
                    claimed = conn.execute("SELECT * FROM outbox WHERE id=?", (row["id"],)).fetchone()
                    job = {**_public(claimed, conn, now=now), "lease": lease, "video_bytes": stamp[0],
                           "video_path": f"/weixiang/jobs/{row['id']}/video"}
                    return {"job": job}
                return {"job": None}

        return JSONResponse(await run_in_threadpool(run))

    def video_response(path):
        return FileResponse(path, media_type="video/mp4",
                            headers={"Cache-Control": "private, no-store, no-transform",
                                     "Content-Encoding": "identity"})

    @api._endpoint
    async def asset(request):
        owner = await permitted(request)

        def run():
            with closing(_connect(api._tasks_root())) as conn:
                row = get_record(conn, request, owner)
                require_lease(row, request.headers.get("x-weixiang-lease"))
                delivery = conn.execute("SELECT filename,bytes FROM video_deliveries WHERE job=?",
                                        (row["id"],)).fetchone()
            folder = work_folder(row["work"])
            record = works._read(folder / works.WORK)
            if block := works.publication_block(folder, record):
                raise api.ApiError(block, 409)
            if notice := _require_review(folder, record, works):
                raise api.ApiError(notice, 409)
            if not _eligible(folder, record, works):
                raise api.ApiError("作品已撤回、未采纳或已发布到视频号。", 409)
            descriptor, video = _descriptor(folder, works)
            if descriptor != json.loads(row["descriptor"]):
                raise api.ApiError("作品已更新，请从 KPOS 重新交接最新版。", 409)
            if delivery:
                name = delivery["filename"]
                if name != video.name and not _EXPORT_NAME.fullmatch(name):
                    raise api.ApiError("交接视频不可用，请重新领取。", 409)
                video = folder / name
                stamp = _stamp(video)
                if not stamp or stamp[0] != delivery["bytes"]:
                    raise api.ApiError("交接视频不可用，请重新领取。", 409)
            return video_response(video)

        return await run_in_threadpool(run)

    @api._endpoint
    async def direct_video(request):
        await permitted(request)

        def run():
            folder = work_folder(request.path_params["work_id"])
            record = works._read(folder / works.WORK)
            if block := works.publication_block(folder, record):
                raise api.ApiError(block, 409)
            if notice := _require_review(folder, record, works):
                raise api.ApiError(notice, 409)
            video = _delivery_video(folder, works, record, folder / "final-1.mp4")
            if video is None:
                return JSONResponse({"state": "preparing"}, status_code=202,
                                    headers={"Retry-After": "2", "Cache-Control": "private, no-store"})
            return video_response(video)

        return await run_in_threadpool(run)

    @api._endpoint
    async def result(request):
        owner = await permitted(request)
        body = await api._json(request)
        state = body.get("state")
        if state not in ("received", "failed", "waiting"):
            raise api.ApiError("狗子助手返回了无效的交接状态。")
        note = str(body.get("note") or "")[:240]

        def run():
            with closing(_connect(api._tasks_root())) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                row = get_record(conn, request, owner)
                require_lease(row, request.headers.get("x-weixiang-lease"))
                if state == "received":
                    folder = api._tasks_root() / row["work"]
                    if notice := _require_review(folder, works._read(folder / works.WORK), works):
                        raise api.ApiError(notice, 409)
                now = time.time()
                conn.execute("UPDATE outbox SET state=?, note=?, lease='', leased_until=0 WHERE id=?",
                             (state, note, row["id"]))
                if state == "received":
                    conn.execute("INSERT OR IGNORE INTO receive_receipts(job,received) VALUES (?,?)",
                                 (row["id"], now))
                _remember(conn, row["id"], "handoff_" + state, note, now)
                saved = conn.execute("SELECT * FROM outbox WHERE id=?", (row["id"],)).fetchone()
                return _public(saved, conn)

        return JSONResponse(await run_in_threadpool(run))

    @api._endpoint
    async def upload_status(request):
        owner = await permitted(request)
        body = await api._json(request)
        state = body.get("state")
        if not isinstance(state, str) or state not in _UPLOAD_STATES:
            raise api.ApiError("狗子助手返回了无效的上传状态。")
        note = str(body.get("note") or "")[:240]

        def run():
            with closing(_connect(api._tasks_root())) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                row = get_record(conn, request, owner)
                if row["state"] != "received":
                    raise api.ApiError("狗子助手尚未确认收到这条作品。", 409)
                folder = api._tasks_root() / row["work"]
                record = works._read(folder / works.WORK)
                if state != "scheduled" and (block := works.publication_block(folder, record)):
                    raise api.ApiError(block, 409)
                now = time.time()
                changed = conn.execute(
                    """INSERT INTO upload_reports(job,state,note,updated) VALUES (?,?,?,?)
                       ON CONFLICT(job) DO UPDATE SET state=excluded.state,note=excluded.note,updated=excluded.updated
                       WHERE upload_reports.state!='scheduled' AND
                             (upload_reports.state!='saved' OR excluded.state='scheduled') AND
                             (upload_reports.state!=excluded.state OR upload_reports.note!=excluded.note)""",
                    (row["id"], state, note, now),
                )
                if changed.rowcount:
                    _remember(conn, row["id"], "upload_" + state, note, now)
                return _public(row, conn)

        return JSONResponse(await run_in_threadpool(run))

    @api._endpoint
    async def publication_result(request):
        user = await permitted(request, include_user=True)
        owner = user["employee_id"]
        body = await api._json(request) if await request.body() else {}
        if body and (body.get("platform") != "xiaohongshu" or body.get("state") != "published"):
            raise api.ApiError("只接收小红书已发布回执。")
        permalink = _xiaohongshu_permalink(body["permalink"]) if "permalink" in body else None

        def run():
            root = api._tasks_root()
            with closing(_connect(root)) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                row = get_record(conn, request, owner)
                if row["state"] != "received":
                    raise api.ApiError("狗子助手尚未确认收到这条作品。", 409)
                folder = work_folder(row["work"])
                descriptor = json.loads(row["descriptor"])
                if descriptor.get("category") == "military":
                    raise api.ApiError("这个交接编号不用于小红书。", 409)
                record = works._read(folder / works.WORK)
                if block := works.publication_block(folder, record):
                    raise api.ApiError(block, 409)
                if _stamp(folder / "final-1.mp4") != descriptor["video"]:
                    raise api.ApiError("交接的成片版本已变更，请核对发布回执。", 409)
                prior = _xiaohongshu_publication(record)
                if prior and permalink and prior.get("permalink") not in (None, permalink):
                    raise api.ApiError("这条作品已有另一条小红书发布回执。", 409)
                try:
                    saved = works.record_share(folder, user, root, "小红书", confirmed=True,
                                               weixiang=True, weixiang_permalink=permalink)
                except works.WorkError as exc:
                    raise api.ApiError(str(exc), exc.status) from None
                if not prior:
                    _remember(conn, row["id"], "xiaohongshu_published", permalink or row["id"], time.time())
                return _xiaohongshu_publication(saved)

        return JSONResponse(await run_in_threadpool(run))

    return [
        Route(f"{prefix}/works/{{work_id}}/weixiang", enqueue, methods=["POST"]),
        Route(f"{prefix}/works/{{work_id}}/weixiang/approve", approve, methods=["POST"]),
        Route(f"{prefix}/weixiang/jobs", listing, methods=["GET"]),
        Route(f"{prefix}/weixiang/history", history, methods=["GET"]),
        Route(f"{prefix}/weixiang/jobs/claim", claim, methods=["POST"]),
        Route(f"{prefix}/weixiang/jobs/{{job_id}}/video", asset, methods=["GET", "HEAD"]),
        Route(f"{prefix}/works/{{work_id}}/weixiang-video", direct_video, methods=["GET", "HEAD"]),
        Route(f"{prefix}/weixiang/jobs/{{job_id}}/result", result, methods=["POST"]),
        Route(f"{prefix}/weixiang/jobs/{{job_id}}/upload-status", upload_status, methods=["POST"]),
        Route(f"{prefix}/weixiang/jobs/{{job_id}}/publications", publication_result, methods=["POST"]),
    ]
