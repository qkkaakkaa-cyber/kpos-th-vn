"""Private human decisions for Thairath's automatic editing queue."""

import json
from pathlib import Path
import time

from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from app.services import tiktok_autoworks, tiktok_monitor

REVIEWER = "MK-6661986"
FEATURE = "onsite_review"
WAITING = "awaiting_review"
REJECTED = "review_rejected"


def allowed(user, workspace):
    return workspace == "th" and user.get("employee_id") == REVIEWER


def assign_backlog(*, now=None, workflow=None):
    workflow = workflow or tiktok_autoworks.AutoWorks()
    now = time.time() if now is None else now
    with workflow.monitor.db() as db:
        return db.execute("""
            UPDATE auto_work_jobs SET state=?,next_attempt=0
            WHERE owner LIKE 'MK-222%' AND reviewed_by IS NULL AND state='needs_editor'
              AND task_id IS NULL AND id IN (
                SELECT id FROM items WHERE handle=? AND state='ready' AND completed>?
              )
            """, (WAITING, tiktok_monitor.ONSITE_SOURCE, now - tiktok_monitor.KEEP)).rowcount


def _select(db, vid):
    return db.execute("""
        SELECT i.id,i.url,i.description,i.published,i.duration,i.bytes,i.completed,
               i.state AS material_state, j.state,j.inspection,j.error,j.reviewed_by,j.reviewed_at
        FROM auto_work_jobs j JOIN items i USING(id)
        WHERE i.handle=? AND j.owner LIKE 'MK-222%' AND j.id=?
        """, (tiktok_monitor.ONSITE_SOURCE, vid)).fetchone()


def _clip(monitor, row, now):
    if (row is None or row["material_state"] != "ready" or (row["completed"] or 0) + tiktok_monitor.KEEP <= now
            or (row["state"] not in (WAITING, "review_expired") and not row["reviewed_by"])):
        raise FileNotFoundError()
    path = monitor.file(row["id"])
    if not path.is_file() or path.is_symlink() or path.stat().st_size != row["bytes"]:
        raise FileNotFoundError()
    return path


def _entries(monitor):
    with monitor.db() as db:
        rows = db.execute("""
            SELECT i.id,i.url,i.description,i.published,i.duration,j.state,j.inspection,j.error,j.reviewed_at
            FROM auto_work_jobs j JOIN items i USING(id)
            WHERE i.handle=? AND j.owner LIKE 'MK-222%' AND (j.state=? OR j.reviewed_by IS NOT NULL)
            ORDER BY (j.state=?) DESC, i.published DESC LIMIT 150
            """, (tiktok_monitor.ONSITE_SOURCE, WAITING, WAITING)).fetchall()
    entries = []
    for row in rows:
        payload = {key: row[key] for key in ("id", "url", "description", "published", "duration",
                                            "state", "reviewed_at", "error")}
        payload["title"] = (json.loads(row["inspection"] or "{}").get("title")
                            or "Thairath 现场视频")
        if "审核编号 " in payload["error"]:
            payload["error"] = "上一轮口播已转人工，请先核对原片。"
        entries.append(payload)
    return entries


def decide(monitor, vid, actor, decision, *, now=None):
    if actor != REVIEWER:
        raise PermissionError()
    if decision not in ("continue", "reject"):
        raise ValueError("请选择继续制作或退回。")
    now = time.time() if now is None else now
    with monitor.db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = _select(db, vid)
        if row is None:
            raise FileNotFoundError()
        if row["reviewed_by"] == actor:
            if (row["state"] == REJECTED) == (decision == "reject"):
                return row["state"]
            raise ValueError("这条素材已审核，请刷新列表。")
        if row["state"] != WAITING:
            raise ValueError("这条素材当前已无法审核，请刷新列表。")
        _clip(monitor, row, now)
        state = "queued" if decision == "continue" else REJECTED
        db.execute("""
            UPDATE auto_work_jobs SET state=?,attempt=0,next_attempt=0,reviewed_by=?,reviewed_at=?,error=''
            WHERE id=?
            """, (state, actor, now, vid))
        return state


def routes(api):
    prefix = api.PREFIX + "/tools/onsite-reviews"

    async def reviewer(request):
        user = await api._user(request)
        if not allowed(user, api._store().workspace):
            raise api.ApiError("当前账号没有现场素材审核权限。", 403)
        return user

    def monitor():
        return tiktok_autoworks.AutoWorks().monitor

    @api._endpoint
    async def entries(request):
        await reviewer(request)
        return JSONResponse({"items": await run_in_threadpool(lambda: _entries(monitor()))})

    @api._endpoint
    async def decision(request):
        user = await reviewer(request)
        vid = request.path_params["id"]
        value = (await api._json(request)).get("decision")
        try:
            state = await run_in_threadpool(lambda: decide(monitor(), vid, user["employee_id"], value))
        except FileNotFoundError:
            raise api.ApiError("原片已过期或不可用。", 404) from None
        except ValueError as exc:
            raise api.ApiError(str(exc), 409) from None
        return JSONResponse({"state": state})

    def find_clip(vid):
        store = monitor()
        with store.db() as db:
            try:
                return _clip(store, _select(db, vid), time.time())
            except (FileNotFoundError, ValueError):
                raise api.ApiError("原片已过期或不可用。", 404) from None

    @api._endpoint
    async def preview(request):
        user = await reviewer(request)
        vid = request.path_params["id"]
        await run_in_threadpool(find_clip, vid)
        return api._issue_preview("onsite-review:" + vid, user)

    @api._endpoint
    async def video(request):
        vid = request.path_params["id"]
        user = api._preview_user(request, "onsite-review:" + vid)
        if not allowed(user, api._store().workspace):
            raise api.ApiError("当前账号没有现场素材审核权限。", 403)
        return FileResponse(await run_in_threadpool(find_clip, vid), media_type="video/mp4",
                            headers={"Cache-Control": "private, no-store"})

    async def page(_request):
        return FileResponse(Path(__file__).with_name("onsite_review.html"), media_type="text/html",
                            headers={"Cache-Control": "private, no-store"})

    item = prefix + "/{id}"
    return [
        Route(prefix, entries, methods=["GET"]),
        Route(prefix + "/page", page, methods=["GET"]),
        Route(item + "/decision", decision, methods=["POST"]),
        Route(item + "/preview", preview, methods=["POST"]),
        Route(item + "/video", video, methods=["GET", "HEAD"]),
    ]
