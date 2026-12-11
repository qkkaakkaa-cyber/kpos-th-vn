"""One-tap publishing of a finished video or an article to the newsroom's own Facebook Page.

The editor sees the Page and the text, confirms, and the upload runs in the background.
Every attempt is a stored record with a state the App can poll. The same thing is never
posted twice: a second request for the same video or the same article returns the first record.
"""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import threading
import time
import uuid

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse
from starlette.routing import Route

from app.services import meta_graph as meta, mobile_api as api
from app.utils import utils


DAILY_LIMIT = 25                 # Meta allows 30 API posts per Page per day; keep a margin
STALE = timedelta(minutes=30)    # a "publishing" record this old has lost its worker
CONFIRM_TRIES, CONFIRM_WAIT = 24, 5     # how long the worker waits for Facebook to say a Reel is public

_lock = threading.Lock()
_transport = None                # tests put a fake Graph transport here
_spawn = lambda work: threading.Thread(target=work, daemon=True).start()   # noqa: E731
_sleep = time.sleep


def _now():
    return datetime.now(timezone.utc)


def _db():
    path = os.environ.get("KPOS_META_DB") or str(Path(utils.storage_dir("meta", create=True)) / "publications.sqlite")
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS publications(
        id TEXT PRIMARY KEY, owner TEXT NOT NULL, kind TEXT NOT NULL, task_id TEXT NOT NULL, identity TEXT NOT NULL UNIQUE,
        page_id TEXT NOT NULL, page_name TEXT NOT NULL, message TEXT NOT NULL, extra TEXT NOT NULL,
        state TEXT NOT NULL, format TEXT NOT NULL, object_id TEXT NOT NULL, permalink TEXT NOT NULL,
        error TEXT NOT NULL, attempts INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    return db


def _public(row):
    state = row["state"]
    if state == "publishing" and _now() - datetime.fromisoformat(row["updated_at"]) > STALE:
        state = "unconfirmed"            # the worker is gone; only the Page can tell whether it went out
    return {"id": row["id"], "kind": row["kind"], "task_id": row["task_id"] or None, "state": state,
            "page_name": row["page_name"], "message": row["message"], "format": row["format"] or None,
            "permalink": row["permalink"] or None, "attempts": row["attempts"],
            "error": row["error"] or ("发布过程中断，无法确认是否已发出。请先到主页核对。" if state == "unconfirmed" else None),
            "can_retry": state in ("failed", "unconfirmed"),   # "processing": Facebook has it, not public yet
            "created_at": row["created_at"], "updated_at": row["updated_at"]}


def workspace_enabled():
    workspace = os.environ.get("KPOS_WORKSPACE", "")
    if workspace == "th":
        return True
    page = os.environ.get("KPOS_VN_META_PAGE_ID", "").strip()
    return (workspace == "vn" and os.environ.get("KPOS_VN_FACEBOOK_PUBLISHING") == "1"
            and bool(page) and page == os.environ.get("KPOS_META_PAGE_ID", "").strip()
            and bool(os.environ.get("KPOS_META_PUBLISHERS", "").strip()))


async def _editor(request):
    user = await api._user(request)
    workspace = os.environ.get("KPOS_WORKSPACE", "")
    if not workspace_enabled() or user.get("workspace") not in {None, "", workspace}:
        raise api.ApiError("当前工作区没有开通 Facebook 发布。", 404)
    allowed = {item.strip() for item in os.environ.get("KPOS_META_PUBLISHERS", "").split(",") if item.strip()}
    if allowed and user["employee_id"] not in allowed:
        raise api.ApiError("你的工号没有 Facebook 发布权限。", 403)
    return user


def _remaining(db, page):
    since = (_now() - timedelta(hours=24)).isoformat()
    used = db.execute("SELECT COUNT(*) FROM publications WHERE page_id=? AND state IN ('published','publishing','processing','unconfirmed') "
                      "AND updated_at>=?", (page, since)).fetchone()[0]
    return max(0, DAILY_LIMIT - used)


@api._endpoint
async def status(request):
    await _editor(request)
    config = meta.publish_config()
    if not config:
        return JSONResponse({"enabled": False, "reason": "Facebook 发布还没有开通。"})

    def remaining():
        with closing(_db()) as db:
            return _remaining(db, config["page_id"])

    return JSONResponse({"enabled": True, **config, "remaining_today": await run_in_threadpool(remaining)})


def _video_facts(path):
    """(seconds, width, height) from ffprobe; zeros when it cannot be read."""
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                              "stream=width,height:format=duration", "-of", "json", str(path)],
                             capture_output=True, text=True, timeout=30, check=True).stdout
        data = json.loads(out)
        stream = (data.get("streams") or [{}])[0]
        return float(data["format"]["duration"]), int(stream["width"]), int(stream["height"])
    except Exception:
        return 0.0, 0, 0


def _as_reel(path):
    seconds, width, height = _video_facts(path)
    low, high = meta.REEL_SECONDS
    return low <= seconds <= high and height > 0 and abs(width / height - 9 / 16) < 0.02


def _picture(key, folder, owner):
    """An article picture the editor chose, fetched again and saved as JPEG."""
    from PIL import Image, ImageOps

    from app.services import news

    with api._article_lock:
        url = api._article_images.get(key)
    if not url:
        from app.services.mobile_tuwen import picture_path

        try:
            return picture_path(key, owner)
        except api.ApiError as exc:
            raise meta.MetaError("有图片已过期，请回到文章重新选图。") from exc
    data, _ = news._fetch(url, limit=15_000_000)
    target = Path(folder) / f"{key}.jpg"
    with Image.open(io.BytesIO(data)) as image:
        picture = ImageOps.exif_transpose(image).convert("RGB")
        picture.thumbnail((2048, 2048))
        picture.save(target, format="JPEG", quality=88)
    return target


class _StillProcessing(Exception):
    pass


def _recheck(row):
    """A Reel that Facebook was still processing: ask again, and store the answer."""
    try:
        graph = meta.publisher(_transport)
        state, detail = graph.reel_state(row["object_id"])
    except meta.MetaError:
        return
    if state == "processing":
        return
    with closing(_db()) as db, db:
        if state == "published":
            db.execute("UPDATE publications SET state='published', permalink=?, updated_at=? WHERE id=? AND state='processing'",
                       (graph.permalink(row["object_id"]), _now().isoformat(), row["id"]))
        else:
            db.execute("UPDATE publications SET state='failed', error=?, updated_at=? WHERE id=? AND state='processing'",
                       ("Facebook 处理这条视频时出错，没有发布。" + (f"（{detail}）" if detail else ""), _now().isoformat(), row["id"]))


def _work(record_id):
    with _lock:                                           # one upload at a time
        with closing(_db()) as db, db:
            row = db.execute("SELECT * FROM publications WHERE id=? AND state='queued'", (record_id,)).fetchone()
            if row is None:
                return
            db.execute("UPDATE publications SET state='publishing', attempts=attempts+1, error='', updated_at=? WHERE id=?",
                       (_now().isoformat(), record_id))
        extra = json.loads(row["extra"])
        outcome = {"state": "failed", "format": "", "object_id": "", "permalink": "", "error": ""}
        try:
            config = meta.publish_config()
            if not workspace_enabled() or not config or config["page_id"] != row["page_id"]:
                raise meta.MetaError("Facebook 发布已关闭或主页已更换，这条没有发出。")
            graph = meta.publisher(_transport)
            if os.environ.get("KPOS_WORKSPACE") == "vn" and graph.page_identity("me")[0] != row["page_id"]:
                raise meta.MetaError("发布授权与越南主页不一致，这条没有发出。")
            if row["kind"] == "video":
                from app.services import mobile_works

                folder = api._tasks_root() / row["task_id"]
                record = mobile_works._read(folder / mobile_works.WORK)
                if block := mobile_works.publication_block(folder, record):
                    raise meta.MetaError(block)
                video = folder / "final-1.mp4"
                if not video.is_file():
                    raise meta.MetaError("服务器上的成片已清理，不能直接发布。请用手机里的视频手动发。")
                if _as_reel(video):
                    outcome.update(format="reel", object_id=graph.reel(row["page_id"], video, row["message"]))
                    # Facebook accepted the Reel. It counts as published only when its status says so.
                    state, detail = "processing", ""
                    for attempt in range(CONFIRM_TRIES):
                        state, detail = graph.reel_state(outcome["object_id"])
                        if state != "processing":
                            break
                        _sleep(CONFIRM_WAIT)
                    if state == "error":
                        raise meta.MetaError("Facebook 处理这条视频时出错，没有发布。" + (f"（{detail}）" if detail else ""))
                    if state == "processing":
                        outcome.update(state="processing")
                        raise _StillProcessing
                else:
                    title = row["message"].splitlines()[0]
                    outcome.update(format="video", object_id=graph.video(row["page_id"], video, title, row["message"]))
            else:
                with tempfile.TemporaryDirectory() as folder:
                    photos = [_picture(key, folder, row["owner"]) for key in extra.get("pictures", [])]
                    outcome.update(format="photos" if photos else "post",
                                   object_id=graph.post_with_photos(row["page_id"], row["message"], photos, extra.get("link", "")))
            outcome.update(state="published", permalink=graph.permalink(outcome["object_id"]))
        except _StillProcessing:
            pass
        except meta.MetaError as exc:
            outcome.update(state="unconfirmed" if exc.kind == "unconfirmed" else "failed", error=str(exc))
        except Exception:
            from loguru import logger

            logger.exception("facebook publish failed")
            outcome.update(state="unconfirmed", error="发布过程出错，无法确认是否已发出。请先到主页核对。")
        with closing(_db()) as db, db:
            db.execute("UPDATE publications SET state=?, format=?, object_id=?, permalink=?, error=?, updated_at=? WHERE id=?",
                       (outcome["state"], outcome["format"], outcome["object_id"], outcome["permalink"], outcome["error"],
                        _now().isoformat(), record_id))


@api._endpoint
async def publish(request):
    user = await _editor(request)
    config = meta.publish_config()
    if not config:
        raise api.ApiError("Facebook 发布还没有开通。", 503)
    body = await api._json(request)
    message = str(body.get("message") or "").strip()
    kind = body.get("kind")
    if kind not in ("video", "article") or not 1 <= len(message) <= 5000:
        raise api.ApiError("请填写 1 到 5000 字的发布文案。")
    if body.get("confirm") is not True or str(body.get("page_id") or "") != config["page_id"]:
        raise api.ApiError("请先核对主页和文案，再点确认发布。")
    task_id, extra = "", {}
    if kind == "video":
        task_id = str(body.get("task_id") or "")
        folder = api._owned_folder(task_id, user)           # 404 unless this editor made the video
        if api._options().get("works_board"):
            from app.services import mobile_works

            if not mobile_works.can_share(user, api._tasks_root()):
                raise api.ApiError("没有作品分享权限。", 403)
        from app.services import mobile_works

        record = mobile_works._read(folder / mobile_works.WORK)
        if block := mobile_works.publication_block(folder, record):
            raise api.ApiError(block, 409)
        task_id = folder.name
        if not (folder / "final-1.mp4").is_file():
            raise api.ApiError("服务器上没有这条成片，不能直接发布。", 410)
        identity = f"video:{task_id}"
    else:
        pictures = body.get("pictures") or []
        link = str(body.get("link") or "").strip()
        if (not isinstance(pictures, list) or len(pictures) > 10
                or any(not isinstance(key, str) or len(key) != 24 or not key.isalnum() for key in pictures)):
            raise api.ApiError("图片最多 10 张，请重新选择。")
        if link and not link.startswith("https://"):
            raise api.ApiError("链接需要是 https 地址。")
        extra = {"pictures": pictures, "link": link}
        digest = hashlib.sha256(json.dumps([message, pictures, link], ensure_ascii=False).encode()).hexdigest()[:32]
        identity = f"article:{user['employee_id']}:{digest}"
    retry_checked = body.get("checked_page") is True

    def create():
        now = _now().isoformat()
        with closing(_db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM publications WHERE identity=?", (f"{config['page_id']}:{identity}",)).fetchone()
            if row is not None:
                shown = _public(row)
                if row["owner"] != user["employee_id"]:
                    raise api.ApiError("这条内容已由其他同事发布到主页。", 409)
                if shown["state"] in ("queued", "publishing", "processing", "published"):
                    return shown, False                     # already out, or on its way: never a second post
                if shown["state"] == "unconfirmed" and not retry_checked:
                    raise api.ApiError("上次发布没有得到确认。请先到 Facebook 主页核对；确实没发出再重发。", 409)
            if _remaining(db, config["page_id"]) <= 0:
                raise api.ApiError("今天通过 KPOS 发到主页的数量已到上限，请明天再发。", 429)
            if row is not None:
                db.execute("UPDATE publications SET state='queued', message=?, extra=?, error='', updated_at=? WHERE id=?",
                           (message, json.dumps(extra), now, row["id"]))
                record = row["id"]
            else:
                record = uuid.uuid4().hex
                db.execute("INSERT INTO publications VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (record, user["employee_id"], kind, task_id, f"{config['page_id']}:{identity}", config["page_id"],
                            config["page_name"], message, json.dumps(extra), "queued", "", "", "", "", 0, now, now))
            return _public(db.execute("SELECT * FROM publications WHERE id=?", (record,)).fetchone()), True

    def guarded_create():
        if kind == "video":
            from app.services import mobile_work_drafts, mobile_works
            with mobile_work_drafts.lifecycle(folder):
                if mobile_works._read(folder / mobile_works.WORK).get("withdrawn"):
                    raise api.ApiError("作品已由上传者撤回，不能继续发布。", 409)
                from app.services import facebook_direct, mobile_postiz

                if facebook_direct.enabled():
                    channel = mobile_postiz._config()[1].get("facebook")
                    with closing(mobile_postiz._db()) as db:
                        previous = db.execute("""SELECT state FROM publications WHERE content_id=? AND channel=?
                            AND state NOT IN ('failed','skipped','auth_required','rate_limited','quota_exceeded')""",
                                              ("work:" + task_id, channel)).fetchone()
                    if previous:
                        raise api.ApiError("这条作品已有 Facebook 发布记录，请在「作品」里查看状态。", 409)
                return create()
        return create()

    record, started = await run_in_threadpool(guarded_create)
    if started:
        _spawn(lambda: _work(record["id"]))
    return JSONResponse({"publication": record, "created": started}, status_code=202 if started else 200)


@api._endpoint
async def publications(request):
    user = await _editor(request)
    task_id = request.query_params.get("task_id", "").strip()

    def read():
        with closing(_db()) as db:
            rows = db.execute("SELECT * FROM publications WHERE owner=? AND (?='' OR task_id=?) "
                              "ORDER BY created_at DESC LIMIT 50", (user["employee_id"], task_id, task_id)).fetchall()
            return [_public(row) for row in rows]

    return JSONResponse({"items": await run_in_threadpool(read)})


@api._endpoint
async def publication(request):
    user = await _editor(request)

    def read():
        with closing(_db()) as db:
            return db.execute("SELECT * FROM publications WHERE id=? AND owner=?",
                              (request.path_params["id"], user["employee_id"])).fetchone()

    row = await run_in_threadpool(read)
    if row is None:
        raise api.ApiError("发布记录不存在。", 404)
    if row["state"] == "processing" and meta.publish_config():
        await run_in_threadpool(_recheck, row)
        row = await run_in_threadpool(read)
    return JSONResponse({"publication": _public(row)})


@api._endpoint
async def collection(request):
    """Is Facebook collection for the News Brain working? Shown to staff; the fix is described to admins only."""
    user = await _editor(request)
    path = os.environ.get("KPOS_FACEBOOK_STATE", "").strip()
    if not path:
        return JSONResponse({"configured": False})
    from app.services import news_brain_facebook as feed

    health = await run_in_threadpool(feed.health, path)
    notice = {"login_required": "Facebook 采集已暂停：登录已失效，新帖子暂时进不来。",
              "rate_limited": "Facebook 暂时限制了采集，稍后会自动恢复。",
              "stalled": "Facebook 采集有一段时间没有运行了。",
              "never": "Facebook 采集还没有运行过。"}.get(health["state"])
    fix = None
    if user.get("role") == "admin" and health["state"] in ("login_required", "stalled", "never"):
        fix = ("请在服务器上更换 Facebook 登录文件，下一轮会自动恢复。" if health["state"] == "login_required"
               else "请检查服务器上的 Facebook 采集定时任务。")
    return JSONResponse({"configured": True, **health, "notice": notice, "fix": fix})


prefix = f"{api.PREFIX}/facebook"
routes = [
    Route(prefix, status, methods=["GET"]),
    Route(f"{prefix}/collection", collection, methods=["GET"]),
    Route(f"{prefix}/publications", publish, methods=["POST"]),
    Route(f"{prefix}/publications", publications, methods=["GET"]),
    Route(f"{prefix}/publications/{{id}}", publication, methods=["GET"]),
]
