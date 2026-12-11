"""Render and deliver breaking-news articles submitted by the newsroom's WordPress."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
import hmac
import json
import os
from pathlib import Path
import sqlite3
import time
from zoneinfo import ZoneInfo
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid4, uuid5

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse
from starlette.routing import Route

from app.models import const
from app.services import mobile_work_drafts, mobile_works, news_author_review, news_jobs, news_military, news_script_styles
from app.utils import utils


CREDENTIAL = Path("/etc/kpos-wordpress-push/kpos.key")
OWNER = "MK-2226263"
WORKFLOW_NAME = "每日快訊工作流"
_LEGACY_WORKFLOW_NAME = "中文社自动工作流"
_WORKFLOW_NAMES = frozenset((WORKFLOW_NAME, _LEGACY_WORKFLOW_NAME))
_LEGACY_OWNER = "MK-2229837"
_NEWSROOMS = {"th": ("thais.com", "泰国中文社"), "vn": ("yuenan.com", "越南中文社")}
_FACEBOOK_PENDING = "wordpress-facebook-pending"
_WORKS_FACEBOOK_AFTER = "works_facebook_autopublish_after"
_WORKS_VIETNAM_AFTER = "works_vn_autopublish_after"
_WORKS_VIETNAM_TIKTOK_AFTER = "works_vn_tiktok_autopublish_after"
_WORKS_FACEBOOK_ACTOR = "KPOS 自动发布"
_facebook_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wordpress-facebook")
MAX_STORY_POSTS = 4
_THAILAND = ZoneInfo("Asia/Bangkok")


def _article_owner():
    workspace = os.environ.get("KPOS_WORKSPACE")
    if workspace == "th":
        return OWNER
    if workspace == "vn":
        owner = os.environ.get("KPOS_VN_WORDPRESS_OWNER", "").strip()
        if owner.startswith("MK-22") and len(owner) == 10 and owner[3:].isascii() and owner[3:].isdigit():
            return owner
    return None


def is_task(folder, owner=None):
    account = _article_owner()
    if not account or not (folder / "wordpress-article-push").is_file():
        return False
    owners = {OWNER, _LEGACY_OWNER} if os.environ.get("KPOS_WORKSPACE") == "th" else {account}
    return (owner or news_author_review.assigned_owner(folder)) in owners


def editor_shares(folder, owner, shares):
    if os.environ.get("KPOS_WORKSPACE") != "th" or not is_task(folder, owner):
        return shares
    return [share for share in shares if share.get("method") != "weixiang"
            and not (share.get("method") == "postiz" and share.get("by") in _WORKFLOW_NAMES
                     and share.get("platform") == "Facebook")]


def _database():
    path = Path(utils.storage_dir("wordpress_push", create=True))
    path.chmod(0o700)
    connection = sqlite3.connect(path / "articles.sqlite3", timeout=8)
    connection.execute("CREATE TABLE IF NOT EXISTS articles (post_id INTEGER PRIMARY KEY, task_id TEXT NOT NULL)")
    connection.execute("CREATE TABLE IF NOT EXISTS automatic_events (event_id INTEGER PRIMARY KEY, task_id TEXT UNIQUE NOT NULL)")
    return connection


def _task_id(db, post_id):
    row = db.execute("SELECT task_id FROM articles WHERE post_id=?", (post_id,)).fetchone()
    return row[0] if row else None


def _status(task_id):
    if task_id is None:
        return {"state": "new"}
    status = news_jobs.get_status(task_id) or {}
    state = status.get("state")
    if status.get("author_abandoned"):
        label = "abandoned"
    elif state == const.TASK_STATE_COMPLETE:
        folder = news_jobs._folder(task_id)
        record = mobile_works._read(folder / mobile_works.WORK)
        if record.get("withdrawn"):
            label = "withdrawn"
        elif not (folder / "final-1.mp4").is_file() or mobile_works._expires_at(folder, record) <= time.time():
            label = "expired"
        else:
            label = "in_works" if mobile_works.pushed(folder) else "complete"
    else:
        label = {const.TASK_STATE_PROCESSING: "processing", const.TASK_STATE_FAILED: "failed"}.get(state, "expired")
    result = {"id": task_id, "state": label}
    if label == "failed" and "图文快讯需要至少3张" in str(status.get("error") or ""):
        result["reason"] = "没有找到同事件视频，且通过核对的图片少于3张。"
    return result


def _article_facebook(task_id):
    from app.services import mobile_postiz

    folder = news_jobs._folder(task_id)
    state = mobile_works._review_state(mobile_works._read(folder / mobile_works.WORK))
    channel = mobile_postiz._config()[1].get("facebook")
    with closing(mobile_postiz._db()) as db:
        receipt = db.execute("SELECT state,permalink,error FROM publications WHERE content_id=? AND channel=?",
                             ("work:" + task_id, channel)).fetchone() if channel else None
    if receipt:
        return dict(receipt)
    if state == "pass":
        state = "queued" if channel else "auth_required"
    return {"state": state, "permalink": None, "error": None}


def deliver(task_id):
    folder = news_jobs._folder(task_id)
    with mobile_work_drafts.lifecycle(folder):
        if _status(task_id)["state"] != "complete":
            return
        owner = news_author_review.assigned_owner(folder)
        if not is_task(folder, owner):
            raise ValueError("不是网站推送的快讯。")
        title = (news_jobs.get_status(task_id) or {}).get("video_subject")
        if not title or title.startswith(("http://", "https://")):
            raise ValueError("成片缺少标题。")
        (folder / _FACEBOOK_PENDING).touch(mode=0o600)
        mobile_works.push(folder, {"employee_id": owner}, title, tag=mobile_works.QUICK_TAG)
    mobile_works.enqueue(folder)


def _works_publish_after(platform):
    from app.services import mobile_postiz

    workspace = os.environ.get("KPOS_WORKSPACE")
    if workspace not in _NEWSROOMS:
        return None
    key = _WORKS_FACEBOOK_AFTER
    if workspace == "vn":
        key = _WORKS_VIETNAM_TIKTOK_AFTER if platform == "tiktok-business" else _WORKS_VIETNAM_AFTER
    with closing(mobile_postiz._db()) as db:
        row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    try:
        cutoff = float(row["value"]) if row else 0
    except (TypeError, ValueError):
        return None
    return cutoff if cutoff > 0 else None


def _new_work_after(folder, record, cutoff):
    return (cutoff is not None and mobile_works._uploaded_at(folder, record) >= cutoff
            and not (folder / "wordpress-article-push").is_file())


def _facebook_review_pass(folder, work):
    # Use the assigned owner so a military work remains excluded after an editor takes over.
    return (mobile_works._review_state(work) == "pass"
            and not news_military.is_work(news_author_review.assigned_owner(folder), work))


def _work_review_allows_publish(folder, work, *, skip_review):
    if skip_review:
        return not news_military.is_work(news_author_review.assigned_owner(folder), work)
    return _facebook_review_pass(folder, work)


def _dispatch_facebook(folder, *, uploaded_work=False):
    return _dispatch_work(folder, "facebook", uploaded_work=uploaded_work)


def _dispatch_work(folder, platform, *, uploaded_work):
    import httpx
    from loguru import logger

    from app.services import mobile_postiz as postiz

    workspace = os.environ.get("KPOS_WORKSPACE")
    if workspace not in _NEWSROOMS or platform not in _work_platforms(workspace, uploaded_work):
        return
    skip_review = workspace == "vn" and uploaded_work and mobile_works.is_uploaded_work(folder)
    marker = folder / _FACEBOOK_PENDING
    if not uploaded_work and (not marker.is_file() or not is_task(folder)):
        return
    try:
        work = mobile_works._read(folder / mobile_works.WORK)
        if uploaded_work and not _new_work_after(folder, work, _works_publish_after(platform)):
            return
        if not mobile_works.is_work(folder):
            return
        if work.get("not_adopted") or mobile_works._expires_at(folder, work) <= time.time():
            marker.unlink(missing_ok=True)
            return
        if not _work_review_allows_publish(folder, work, skip_review=skip_review) or mobile_works.publication_block(folder, work):
            return
        secret, channels = postiz._config()
        channel_id = channels.get(platform)
        if not channel_id or not postiz._enabled() or (
                not secret and not (postiz.facebook_direct.enabled() and platform == "facebook")):
            return
        content_id = "work:" + folder.name
        match = (content_id, channel_id)
        with closing(postiz._db()) as db:
            previous = db.execute("SELECT * FROM publications WHERE content_id=? AND channel=?", match).fetchone()
        if previous:
            state = previous["state"]
            if state == "submitted" or (uploaded_work and state == "unconfirmed" and previous["remote_id"]):
                postiz._refresh([previous])
            elif state == "sending" and postiz._now() - datetime.fromisoformat(previous["created_at"]) > timedelta(minutes=15):
                postiz._store(previous["id"], "unconfirmed", error="请到 Postiz 核对这条稿件。")
            elif state != "sending":
                marker.unlink(missing_ok=True)
            return
        with postiz._client(secret) as client:
            client.timeout = httpx.Timeout(10, connect=5)
            channel = next(iter(postiz._channels(client, {platform: channel_id})), None)
        if (not channel or channel["draft_only"]) and not uploaded_work:
            return
        with mobile_work_drafts.lifecycle(folder):
            video, existing = postiz._work(folder.name, **({"skip_review": True} if skip_review else {}))
            if postiz.PLATFORMS[platform] in existing:
                marker.unlink(missing_ok=True)
                return
            work = mobile_works._read(folder / mobile_works.WORK)
            if not _work_review_allows_publish(folder, work, skip_review=skip_review):
                return
            title = str(work.get("title") or mobile_works._request(folder).get("video_subject") or "").strip()
            if not title:
                return
            owner = mobile_works._owner(folder)
            workflow_name = WORKFLOW_NAME if workspace == "th" else _LEGACY_WORKFLOW_NAME
            actor = _WORKS_FACEBOOK_ACTOR if uploaded_work else workflow_name
            record_id = uuid4().hex
            stamp = postiz._now().isoformat()
            with closing(postiz._db()) as db, db:
                inserted = db.execute("""INSERT OR IGNORE INTO publications
                   (id,content_id,channel,state,created_at,platform,account_name,actor_name,title,updated_at)
                   VALUES (?,?,?,'sending',?,?,?,?,?,?)""",
                   (record_id, *match, stamp, platform, channel["name"] if channel else postiz.PLATFORMS[platform],
                    actor, title[:200], stamp)).rowcount
                if not inserted:
                    return
                db.execute("INSERT INTO publication_events(publication_id,state,created_at) VALUES (?,'sending',?)",
                           (record_id, stamp))
        if not channel or channel["draft_only"]:
            postiz._store(record_id, "auth_required",
                          error=f"{postiz.PLATFORMS[platform]} 账号不可用，请检查授权后重试。",
                          error_code="auth_required")
            return
        def still_publishable():
            current = mobile_works._read(folder / mobile_works.WORK)
            return (mobile_works.is_work(folder) and not current.get("not_adopted")
                    and mobile_works._expires_at(folder, current) > time.time()
                    and (not uploaded_work or _new_work_after(folder, current, _works_publish_after(platform)))
                    and not any(row.get("platform") == postiz.PLATFORMS[platform] for row in current.get("shares", [])
                                if isinstance(row, dict))
                    and _work_review_allows_publish(folder, current, skip_review=skip_review)
                    and not mobile_works.publication_block(folder, current))

        postiz._send(record_id, secret, channel, title + " #" + _NEWSROOMS[workspace][1], video, [], owner, None,
                     can_publish=still_publishable)
    except (OSError, ValueError, sqlite3.Error, httpx.HTTPError, postiz.api.ApiError) as exc:
        logger.warning("Automatic {} delivery will retry for {} ({})", platform, folder.name, type(exc).__name__)


def _work_platforms(workspace, uploaded_work):
    return ("facebook", "tiktok-business") if workspace == "vn" and uploaded_work else ("facebook",)


def notify_uploaded_work(folder):
    """Queue accepted Vietnam uploads without making the upload request wait for Postiz or review."""
    if os.environ.get("KPOS_WORKSPACE") == "vn":
        for platform in _work_platforms("vn", uploaded_work=True):
            _facebook_worker.submit(_dispatch_work, folder, platform=platform, uploaded_work=True)


def notify_work_ready(folder):
    workspace = os.environ.get("KPOS_WORKSPACE")
    if workspace not in _NEWSROOMS:
        return
    work = mobile_works._read(folder / mobile_works.WORK)
    if (folder / _FACEBOOK_PENDING).is_file():
        if _facebook_review_pass(folder, work):
            _facebook_worker.submit(_dispatch_facebook, folder)
        return
    skip_review = workspace == "vn" and mobile_works.is_uploaded_work(folder)
    if not _work_review_allows_publish(folder, work, skip_review=skip_review):
        return
    for platform in _work_platforms(workspace, uploaded_work=True):
        if _new_work_after(folder, work, _works_publish_after(platform)):
            _facebook_worker.submit(_dispatch_work, folder, platform=platform, uploaded_work=True)


def recover_deliveries(tasks_root):
    workspace = os.environ.get("KPOS_WORKSPACE")
    if workspace not in _NEWSROOMS:
        return
    if _article_owner():
        with closing(_database()) as db:
            rows = db.execute("SELECT DISTINCT task_id FROM articles").fetchall()
        for (task_id,) in rows:
            folder = tasks_root / task_id
            if (folder / _FACEBOOK_PENDING).is_file() and _facebook_review_pass(
                    folder, mobile_works._read(folder / mobile_works.WORK)):
                _facebook_worker.submit(_dispatch_facebook, folder)
    from app.services import mobile_postiz

    _, ids = mobile_postiz._config()
    channels = [(platform, ids[platform], cutoff) for platform in _work_platforms(workspace, uploaded_work=True)
                if platform in ids and (cutoff := _works_publish_after(platform)) is not None]
    if not channels:
        return
    with closing(mobile_postiz._db()) as db:
        finished = {tuple(row) for row in db.execute("SELECT content_id,channel FROM publications WHERE "
                    "state NOT IN ('sending','submitted') AND (state!='unconfirmed' OR remote_id='')")}
    for folder in mobile_works._recent_folders(tasks_root, time.time()):
        record = mobile_works._read(folder / mobile_works.WORK)
        skip_review = workspace == "vn" and mobile_works.is_uploaded_work(folder)
        if record.get("not_adopted") or not _work_review_allows_publish(folder, record, skip_review=skip_review):
            continue
        for platform, channel, cutoff in channels:
            if ("work:" + folder.name, channel) not in finished and _new_work_after(folder, record, cutoff):
                _facebook_worker.submit(_dispatch_work, folder, platform=platform, uploaded_work=True)


def _associate(db, posts, task_id):
    db.executemany("INSERT OR IGNORE INTO articles(post_id,task_id) VALUES (?,?)",
                   ((post_id, task_id) for post_id in posts))


def _original_posts(task_id):
    folder = news_jobs._folder(task_id)
    return news_jobs.wordpress_story_posts(folder)


def _rendered_task(db, post):
    task = _task_id(db, post)
    # Older aliases sometimes point to a task that never used the article.
    return task if task and post in _original_posts(task) else None


def _bound_event(db, task):
    row = db.execute("SELECT event_id FROM automatic_events WHERE task_id=?", (task,)).fetchone()
    return row[0] if row else 0


def _automatic_task(db, posts, event_id):
    if event_id:
        row = db.execute("SELECT task_id FROM automatic_events WHERE event_id=?", (event_id,)).fetchone()
        if row:
            return row[0]
    for post in posts:
        if task := _rendered_task(db, post):
            return task
    return None


def _associate_automatic(db, posts, event_id, task):
    if event_id:
        if _bound_event(db, task) not in (0, event_id):
            return
        db.execute("INSERT INTO automatic_events VALUES (?,?) ON CONFLICT(event_id) DO UPDATE SET task_id=excluded.task_id",
                   (event_id, task))
    for post in posts:
        current = _task_id(db, post)
        if current and current != task and post in _original_posts(current):
            continue
        db.execute("INSERT INTO articles VALUES (?,?) ON CONFLICT(post_id) DO UPDATE SET task_id=excluded.task_id",
                   (post, task))


def _quota(now=None):
    today = datetime.fromtimestamp(time.time() if now is None else now, _THAILAND).replace(
        hour=0, minute=0, second=0, microsecond=0)
    start, end = today.timestamp(), (today + timedelta(days=1)).timestamp()
    with closing(_database()) as db:
        tasks = db.execute("SELECT task_id FROM articles UNION SELECT task_id FROM automatic_events").fetchall()
    completed = pending = 0
    for (task,) in tasks:
        folder = news_jobs._folder(task)
        record = mobile_works._read(folder / mobile_works.WORK)
        if record.get("pushed"):
            completed += start <= mobile_works._uploaded_at(folder, record) < end
            continue
        try:
            submitted = (folder / "news-job-request.json").stat().st_mtime
        except OSError:
            continue
        if start <= submitted < end:
            status = news_jobs.get_status(task) or {}
            pending += status.get("state") in {const.TASK_STATE_PROCESSING, const.TASK_STATE_COMPLETE}
    return {"state": "quota", "completed": completed, "pending": pending}


def _submit(api, post_id, retry_of, related_posts=(), *, automatic_event=None):
    posts = (post_id, *related_posts)
    with closing(_database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        automatic = automatic_event is not None
        if automatic:
            if automatic_event:
                posts = (post_id, *(post for post in related_posts
                                    if _bound_event(db, _rendered_task(db, post)) in (0, automatic_event)))
            previous = _automatic_task(db, posts, automatic_event)
            state = _status(previous)
        else:
            tasks = dict.fromkeys(task for article_id in posts if (task := _task_id(db, article_id)))
            states = {task: _status(task) for task in tasks}
            previous = next((task for task, status in states.items()
                             if status["state"] in {"processing", "complete", "in_works"}),
                            next(iter(tasks), None))
            state = states[previous] if previous else {"state": "new"}
        if previous and retry_of == previous and state["state"] == "complete":
            deliver(previous)
            return _status(previous)
        if previous and (retry_of != previous or state["state"] not in {"failed", "expired"}):
            if automatic:
                _associate_automatic(db, posts, automatic_event, previous)
            else:
                _associate(db, posts, previous)
            return state
        if previous:
            folder = news_jobs._folder(previous)
            saved = news_jobs.wordpress_story_posts(folder)
            if not saved:
                row = db.execute("SELECT post_id FROM articles WHERE task_id=? ORDER BY rowid LIMIT 1",
                                 (previous,)).fetchone()
                saved = (row[0],) if row else ()
            posts = tuple(dict.fromkeys((*saved, *posts)))[:MAX_STORY_POSTS]
            post_id = posts[0]
        host = _NEWSROOMS[os.environ["KPOS_WORKSPACE"]][0]
        url = f"https://{host}/news-{post_id}/"
        namespace = f"{url}#kpos:{previous or 'first'}"
        if automatic:
            identity = f"event:{automatic_event}" if automatic_event else f"post:{post_id}"
            namespace = f"kpos-th-wordpress:{identity}:{previous or 'first'}"
        task_id = str(uuid5(NAMESPACE_URL, namespace))
        if automatic:
            while (news_jobs.get_status(task_id) or {}).get("wordpress_queue_full"):
                task_id = str(uuid5(NAMESPACE_URL, task_id + "#capacity"))
        submitted = not news_jobs.get_status(task_id)
        if submitted:
            from app.controllers.manager.base_manager import TaskQueueFullError

            owner = _article_owner()
            account = (api._store().get_user(owner) or {}) if owner else {}
            names = _WORKFLOW_NAMES if os.environ.get("KPOS_WORKSPACE") == "th" else {_LEGACY_WORKFLOW_NAME}
            if account.get("role") != "editor" or account.get("name") not in names:
                raise api.ApiError("KPOS 自动剪辑工号暂不可用。", 503)
            settings = api._settings({"duration": 30}, duration_choices=api.DURATIONS)
            params = api._video_params()(**settings, video_subject=url, video_script="", news_source_url=url,
                                         news_script_style=news_script_styles.normalize(None),
                                         news_title_tag=mobile_works.QUICK_TAG)
            try:
                news_jobs.submit_generation(task_id, params, owner, automatic=True, wordpress_article=True,
                                            wordpress_posts=posts)
            except TaskQueueFullError:
                failed = news_jobs.get_status(task_id)
                if automatic and failed:
                    with news_jobs._lock:
                        news_jobs._save(task_id, {**failed, "wordpress_queue_full": True})
                if automatic or not failed:
                    raise api.ApiError("KPOS 任务队列已满，请稍后重试。", 429) from None
        if previous:
            db.execute("UPDATE articles SET task_id=? WHERE task_id=?", (task_id, previous))
            db.execute("UPDATE automatic_events SET task_id=? WHERE task_id=?", (task_id, previous))
        if automatic:
            _associate_automatic(db, posts, automatic_event, task_id)
        else:
            _associate(db, posts, task_id)
        state = _status(task_id)
        return {**state, "submitted": submitted} if automatic else state


def routes(api):
    def authorize(request):
        if (not _article_owner() or not request.client
                or request.client.host not in {"127.0.0.1", "::1"}):
            raise api.ApiError("接口不存在。", 404)
        try:
            key = CREDENTIAL.read_bytes().strip()
        except OSError:
            raise api.ApiError("KPOS 网站推送暂未配置。", 503) from None
        auth = request.headers.get("authorization", "").encode("latin-1")
        if len(key) != 64 or not hmac.compare_digest(auth, b"Bearer " + key):
            raise api.ApiError("KPOS 网站推送授权无效。", 401)

    def article_id(request):
        identifier = request.path_params["post_id"]
        if not 1 <= identifier <= 2**63 - 1:
            raise api.ApiError("文章编号无效。")
        return identifier

    @api._endpoint
    async def quota(request):
        authorize(request)
        if os.environ.get("KPOS_WORKSPACE") != "th":
            raise api.ApiError("接口不存在。", 404)
        return JSONResponse(await run_in_threadpool(_quota))

    def automatic_event_id(value):
        if (os.environ.get("KPOS_WORKSPACE") != "th" or type(value) is not int
                or not 0 <= value <= 2**63 - 1):
            raise api.ApiError("事件编号无效。")
        return value

    @api._endpoint
    async def status(request):
        authorize(request)
        post_id = article_id(request)
        event_value = request.query_params.get("event_id")
        event = automatic_event_id(int(event_value)) if event_value is not None else None

        def read_status():
            with closing(_database()) as db:
                task = _task_id(db, post_id) if event is None else _automatic_task(db, (post_id,), event)
                result = _status(task)
            if os.environ.get("KPOS_WORKSPACE") == "vn" and result["state"] == "in_works":
                result["facebook"] = _article_facebook(result["id"])
            return result

        return JSONResponse(await run_in_threadpool(read_status))

    @api._endpoint
    async def push(request):
        authorize(request)
        if os.environ.get("KPOS_WORKSPACE") == "vn":
            from app.services import mobile_postiz

            if not mobile_postiz._config()[1].get("facebook") or not await run_in_threadpool(mobile_postiz._enabled):
                raise api.ApiError("越南中文社 Facebook 发布未开通。", 503)
        post_id = article_id(request)
        body = await api._json(request)
        raw_url = body.get("url")
        try:
            parts = urlsplit(raw_url if isinstance(raw_url, str) and len(raw_url) <= 200 else "")
        except ValueError:
            raise api.ApiError("文章链接无效。") from None
        host, newsroom = _NEWSROOMS[os.environ["KPOS_WORKSPACE"]]
        if (parts.scheme != "https" or parts.netloc not in {host, "www." + host} or parts.query
                or parts.fragment or parts.path not in {f"/news-{post_id}", f"/news-{post_id}/"}):
            raise api.ApiError(f"请推送{newsroom}已发布的文章链接。")
        related = body.get("related_post_ids", [])
        if (not isinstance(related, list) or len(related) >= MAX_STORY_POSTS
                or any(type(item) is not int or not 1 <= item <= 2**63 - 1 for item in related)
                or post_id in related or len(related) != len(set(related))):
            raise api.ApiError("关联稿件编号无效。")
        if "event_id" in body:
            event = automatic_event_id(body["event_id"])
            return JSONResponse(await run_in_threadpool(_submit, api, post_id, body.get("retry_of"), tuple(related),
                                                       automatic_event=event))
        return JSONResponse(await run_in_threadpool(_submit, api, post_id, body.get("retry_of"), tuple(related)))

    @api._endpoint
    async def preview(request):
        authorize(request)
        post_id = article_id(request)

        def grant():
            with closing(_database()) as db:
                task_id = _task_id(db, post_id)
            if _status(task_id)["state"] != "in_works":
                raise api.ApiError("成片还未进入作品库。", 409)
            ticket = api._issue_preview(f"work:{task_id}", {"employee_id": _article_owner(), "role": "editor"})
            return JSONResponse({"id": task_id, "ticket": json.loads(ticket.body)["ticket"]})

        return await run_in_threadpool(grant)

    path = api.PREFIX + "/internal/wordpress/articles/{post_id:int}"
    return [Route(api.PREFIX + "/internal/wordpress/quota", quota, methods=["GET"]),
            Route(path, status, methods=["GET"]), Route(path, push, methods=["POST"]),
            Route(path + "/preview", preview, methods=["GET"])]
