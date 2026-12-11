"""Owner withdrawal: the client durably saves media before removing a work."""
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
import fcntl
import time

from app.services import mobile_works as works


@contextmanager
def lifecycle(folder):
    """Same lock for withdrawal and accepting a new platform publication."""
    with (Path(folder) / ".work-lifecycle.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _publication_state(folder):
    from app.services import mobile_postiz, mobile_facebook

    published = bool(works._read(folder / works.WORK).get("shares"))
    # Read local receipts only. Withdrawal never sends/deletes an external post.
    with closing(mobile_postiz._db()) as db:
        rows = db.execute("SELECT state FROM publications WHERE content_id=?", ("work:" + folder.name,)).fetchall()
    if any(row["state"] in {"sending", "submitted", "draft", "unconfirmed"} for row in rows):
        raise works.WorkError("这条作品仍在发布或等待平台确认，请核对发布结果后再撤回。", 409)
    published |= any(row["state"] == "published" for row in rows)
    with closing(mobile_facebook._db()) as db:
        rows = db.execute("SELECT state FROM publications WHERE task_id=?", (folder.name,)).fetchall()
    if any(row["state"] in {"queued", "publishing", "processing", "unconfirmed"} for row in rows):
        raise works.WorkError("这条作品仍在发布或等待平台确认，请核对发布结果后再撤回。", 409)
    return published or any(row["state"] == "published" for row in rows)


def reverse_points(folder, *, now=None):
    from app.services import mobile_works_pay as pay

    owner = works._owner(folder)
    now = float(now if now is not None else time.time())
    record = works._read(folder / works.WORK)
    def change(ledger):
        person = pay._person(ledger, owner)
        entry = person["works"].get(folder.name)
        snapshot = person.setdefault("submissions", {}).setdefault(folder.name, {
            "day": datetime.fromtimestamp(works._uploaded_at(folder, record), pay._zone(None)).date().isoformat(),
            "score": None, "rejected": False, "published": False, "review": "withdrawn"})
        snapshot["withdrawn"] = True
        if not entry or entry.get("withdrawn"):
            return 0
        delta = -int(entry.get("amount") or 0)
        entry.update(withdrawn=True, tier="withdrawn", amount=0, base=0, updated=now)
        entry.setdefault("events", []).append({"at": now, "delta": delta, "amount": 0, "base": 0,
                                                "bonus": 0, "reason": "作者撤回作品", "score": entry.get("score")})
        return delta
    return pay._change(folder.parent, change)


def reconcile_points(tasks_root, employee):
    """Finish an interrupted reversal; ledger history survives file retention."""
    from app.services import mobile_works_pay as pay

    person = (works._read(Path(tasks_root) / pay.LEDGER).get("staff") or {}).get(employee) or {}
    ids = set(person.get("works", {})) | set(person.get("submissions", {}))
    for work_id in ids:
        folder = Path(tasks_root) / work_id
        if folder.parent == Path(tasks_root) and works._read(folder / works.WORK).get("withdrawn"):
            reverse_points(folder)


def withdrawal_availability(folder, *, mine, shares):
    if not mine:
        return {"can_withdraw": False, "withdrawal_blocked_reason": None}
    if shares:
        return {"can_withdraw": False, "withdrawal_blocked_reason": "该作品已发布，无法撤回。"}
    try:
        published = _publication_state(folder)
    except works.WorkError:
        return {"can_withdraw": False, "withdrawal_blocked_reason": "作品正在发布，等待平台确认后才能撤回。"}
    return {"can_withdraw": not published,
            "withdrawal_blocked_reason": "该作品已发布，无法撤回。" if published else None}


def withdraw(folder, user, *, local_saved=False, video_bytes=None, now=None):
    from app.services import mobile_works_pay as pay
    folder = Path(folder)
    if works._owner(folder) != user.get("employee_id"):
        raise works.WorkError("只有上传者本人可以撤回这条作品。", 403)
    if local_saved is not True:
        raise works.WorkError("请先将完整视频保存到本地草稿，再撤回作品。", 409)
    now = float(now if now is not None else time.time())
    with lifecycle(folder):
        current = works._read(folder / works.WORK)
        if not current.get("withdrawn"):
            movie = folder / "final-1.mp4"
            if not works.is_work(folder) or works._expires_at(folder, current) <= now:
                raise works.WorkError("作品不存在，或已过保留期。", 404)
            if type(video_bytes) is not int or movie.stat().st_size != video_bytes:
                raise works.WorkError("视频版本已变化，请重新完整保存到草稿后再撤回。", 409)
            published = _publication_state(folder)
            if published:
                raise works.WorkError("该作品已发布，无法撤回。", 409)
            # Keep the original submission in today's quota even for legacy uploads.
            path = pay._submission_path(folder.parent, user["employee_id"])
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.with_suffix(".lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                day, ids = pay._daily_submissions(folder.parent, user["employee_id"], path, now, pay._zone(None))
                if day == datetime.fromtimestamp(works._uploaded_at(folder, current), pay._zone(None)).date().isoformat():
                    ids.add(folder.name)
                works._write(path, {"day": day, "works": sorted(ids)})
            def mark(row):
                if row.get("shares"):
                    raise works.WorkError("该作品已发布，无法撤回。", 409)
                row["withdrawn"] = {"by": user["employee_id"], "at": now, "previously_published": False}
            works._update(folder, mark)
        else:
            published = bool(current["withdrawn"].get("previously_published"))
        delta = reverse_points(folder, now=now)
    return {"work_id": folder.name, "withdrawn": True, "previously_published": bool(published), "points_delta": delta}


def routes(api):
    from starlette.concurrency import run_in_threadpool
    from starlette.responses import JSONResponse, FileResponse
    from starlette.routing import Route

    @api._endpoint
    async def withdraw_work(request):
        user = await api._user(request)
        body = await api._json(request)
        def run():
            folder = api._task_folder(request.path_params["work_id"])
            if body.get("local_saved") is not True:
                raise api.ApiError("请先保存完整本地草稿，再确认撤回。", 409)
            if not folder.exists():
                from app.services import mobile_works_pay as pay
                person = (works._read(api._tasks_root() / pay.LEDGER).get("staff") or {}).get(user["employee_id"]) or {}
                receipt = (person.get("submissions") or {}).get(folder.name) or {}
                if receipt.get("withdrawn"):
                    return {"work_id": folder.name, "withdrawn": True, "previously_published": False, "points_delta": 0}
            if not folder.is_dir() or folder.is_symlink():
                raise api.ApiError("作品不存在，或已过保留期。", 404)
            try:
                return withdraw(folder, user, local_saved=body.get("local_saved"), video_bytes=body.get("video_bytes"))
            except works.WorkError as exc:
                raise api.ApiError(str(exc), exc.status) from exc
        return JSONResponse(await run_in_threadpool(run))

    @api._endpoint
    async def draft_video(request):
        user = await api._user(request)
        def run():
            folder = api._task_folder(request.path_params["work_id"])
            if not folder.is_dir() or folder.is_symlink() or works._owner(folder) != user.get("employee_id"):
                raise api.ApiError("只能保存自己尚未发布的作品草稿。", 403)
            record = works._read(folder / works.WORK)
            if not works.is_work(folder) or works._expires_at(folder, record) <= time.time():
                raise api.ApiError("作品不存在，或已过保留期。", 404)
            try:
                if _publication_state(folder):
                    raise works.WorkError("该作品已发布，无法撤回。", 409)
            except works.WorkError as exc:
                raise api.ApiError(str(exc), exc.status) from exc
            response = FileResponse(folder / "final-1.mp4", media_type="video/mp4")
            response.headers["Cache-Control"] = "private, no-store"
            return response
        return await run_in_threadpool(run)
    return [Route(f"{api.PREFIX}/works/{{work_id}}/withdraw", withdraw_work, methods=["POST"]),
            Route(f"{api.PREFIX}/works/{{work_id}}/draft-video", draft_video, methods=["GET", "HEAD"])]
