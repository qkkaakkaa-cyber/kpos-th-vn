"""Optional Postiz publishing for the KPOS share screens.

Set KPOS_POSTIZ_KEY_FILE to a server-only secret file, and configure the
approved Postiz integration IDs with KPOS_POSTIZ_FACEBOOK_CHANNEL,
KPOS_POSTIZ_X_CHANNEL and KPOS_POSTIZ_TIKTOK_BUSINESS_CHANNEL. The optional
KPOS_POSTIZ_TIKTOK_CHANNEL is the creator integration used for drafts.
"""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import json
import hashlib
import os
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
import threading
import time
from urllib.parse import urlencode, urlsplit, urlunsplit
from uuid import UUID, uuid4

import httpx
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, PlainTextResponse, RedirectResponse
from starlette.routing import Route

from app.services import automation_review, douyin_direct, facebook_direct, mobile_api as api, mobile_facebook, mobile_works, weixiang_review
from app.utils import utils

try:
    from app.services import mobile_weixiang
except ImportError:
    if os.environ.get("KPOS_WORKSPACE") != "vn":
        raise
    mobile_weixiang = None


BASE = "https://api.postiz.com/public/v1"
PLATFORMS = {"facebook": "Facebook", "x": "X", "tiktok-business": "TikTok", "tiktok": "TikTok", "youtube": "YouTube"}
KEY = re.compile(r"/(?:article/images|tuwen/files)/([0-9a-f]{24})")


def _spawn(target):
    threading.Thread(target=target, daemon=True).start()


def _now():
    return datetime.now(timezone.utc)


def _config():
    workspace = os.environ.get("KPOS_WORKSPACE")
    if workspace not in {"th", "vn"}:
        return "", {}
    try:
        secret = Path(os.environ["KPOS_POSTIZ_KEY_FILE"]).read_text().strip()
    except (KeyError, OSError):
        if not facebook_direct.enabled():
            return "", {}
        secret = ""
    prefix = "KPOS_VN_POSTIZ" if workspace == "vn" else "KPOS_POSTIZ"
    platforms = ("facebook", "tiktok-business") if workspace == "vn" else PLATFORMS
    ids = {platform: value for platform in platforms
           if (value := os.environ.get(f"{prefix}_{platform.upper().replace('-', '_')}_CHANNEL", "").strip())}
    return secret, ids


def configured():
    secret, ids = _config()
    return bool((secret and ids or facebook_direct.enabled() and ids.get("facebook")) and _enabled())


def _enabled():
    workspace = os.environ.get("KPOS_WORKSPACE")
    if workspace not in {"th", "vn"} or (workspace == "vn" and not _config()[1]):
        return False
    with closing(_db()) as db:
        row = db.execute("SELECT value FROM settings WHERE key='enabled'").fetchone()
    return row is None or row["value"] == "1"


def _set_enabled(enabled):
    with closing(_db()) as db, db:
        db.execute("INSERT INTO settings(key,value) VALUES('enabled',?) "
                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value", ("1" if enabled else "0",))


async def _editor(request):
    user = await api._user(request)
    workspace = os.environ.get("KPOS_WORKSPACE")
    if (workspace not in {"th", "vn"} or (workspace == "vn" and not _config()[1])
            or user.get("workspace") not in (None, "", workspace)
            or not mobile_works.can_share(user, api._tasks_root())):
        raise api.ApiError("没有 Postiz 发布权限。", 403)
    return user


def _call(client, method, path, **kwargs):
    response = client.request(method, BASE + path, **kwargs)
    response.raise_for_status()
    return response.json()


def _client(secret):
    return httpx.Client(headers={"Authorization": secret}, timeout=httpx.Timeout(90, connect=8))


def _channels(client, ids):
    native = []
    if facebook_direct.enabled() and ids.get("facebook"):
        native.append(facebook_direct.channel(ids["facebook"]))
        ids = {key: value for key, value in ids.items() if key != "facebook"}
    if not ids:
        return native
    try:
        rows = {row["identifier"]: row for row in _call(client, "GET", "/integrations")
                if isinstance(row, dict) and not row.get("disabled") and row.get("id")
                and ids.get(row.get("identifier")) == row["id"]}
    except (httpx.HTTPError, ValueError, TypeError, KeyError):
        if native:
            return native
        raise
    if "tiktok-business" in rows:
        rows.pop("tiktok", None)
    return native + [{"id": row["id"], "name": row.get("name") or PLATFORMS[platform],
                      "platform": platform, "draft_only": platform == "tiktok"}
                     for platform, row in rows.items()]


def _db():
    root = Path(utils.storage_dir("postiz", create=True))
    db = sqlite3.connect(root / "publications.sqlite", timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS publications (
        id TEXT PRIMARY KEY, content_id TEXT NOT NULL, channel TEXT NOT NULL,
        state TEXT NOT NULL, created_at TEXT NOT NULL, remote_id TEXT NOT NULL DEFAULT '',
        permalink TEXT, error TEXT, UNIQUE(content_id, channel))""")
    db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    columns = {row[1] for row in db.execute("PRAGMA table_info(publications)")}
    for name in ("platform", "account_name", "actor_name", "title", "updated_at", "error_code", "retry_at"):
        if name not in columns:
            try:
                db.execute(f"ALTER TABLE publications ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")
            except sqlite3.OperationalError:
                if name not in {row[1] for row in db.execute("PRAGMA table_info(publications)")}:
                    raise
    db.execute("""CREATE TABLE IF NOT EXISTS publication_events (
        seq INTEGER PRIMARY KEY AUTOINCREMENT, publication_id TEXT NOT NULL,
        state TEXT NOT NULL, error TEXT, error_code TEXT, created_at TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS publication_retries (
        token TEXT PRIMARY KEY, publication_id TEXT NOT NULL, previous_remote_id TEXT NOT NULL,
        previous_state TEXT NOT NULL, previous_error TEXT, actor_name TEXT NOT NULL, confirmed_at TEXT NOT NULL)""")
    return db


def _retry_token(row):
    values = {key: row[key] for key in ("id", "content_id", "channel", "state", "remote_id", "permalink",
                                       "error", "error_code", "retry_at", "updated_at", "created_at")}
    return hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _public(row):
    result = {name: row[name] for name in ("id", "channel", "state", "permalink", "error")}
    platform = row["platform"] or next((key for key in PLATFORMS if os.environ.get(
        f"KPOS_POSTIZ_{key.upper().replace('-', '_')}_CHANNEL") == row["channel"]), "")
    retry_at = row["retry_at"] or None
    provider = "douyin" if platform == "douyin" else "meta" if facebook_direct.uses_graph(row["remote_id"]) else "postiz"
    result.update(provider=provider,
                  platform=platform, account_name=row["account_name"] or ("抖音" if platform == "douyin" else PLATFORMS.get(platform, "平台账号")),
                  actor_name=row["actor_name"] or "系统", title=row["title"], created_at=row["created_at"],
                  updated_at=row["updated_at"] or row["created_at"], error_code=row["error_code"] or None,
                  retry_at=retry_at, can_retry=row["state"] in ("failed", "quota_exceeded", "rate_limited", "auth_required")
                  and (not retry_at or datetime.fromisoformat(retry_at) <= _now()))
    confirm_retry = (row["state"] == "unconfirmed" and not row["permalink"]
                     and (not retry_at or datetime.fromisoformat(retry_at) <= _now()))
    result.update(retry_confirmation_required=confirm_retry,
                  retry_token=_retry_token(row) if result["can_retry"] or confirm_retry else None)
    return result


def _vietnam_tiktok_automatic(row):
    return (os.environ.get("KPOS_WORKSPACE") == "vn" and row["platform"] == "tiktok-business"
            and row["actor_name"] == "越南作品自动发布")


def confirmed_shares(folder):
    """Local confirmed receipts only: opening a share sheet never marks a work published."""
    if os.environ.get("KPOS_WORKSPACE") not in {"th", "vn"}:
        return []
    with closing(_db()) as db:
        rows = db.execute("SELECT * FROM publications WHERE content_id=? AND state='published' ORDER BY updated_at",
                          ("work:" + Path(folder).name,)).fetchall()
    return [{"by": row["actor_name"] or "系统", "platform": PLATFORMS.get(row["platform"], "平台"),
             "at": row["updated_at"] or row["created_at"], "method": "postiz", "permalink": row["permalink"]}
            for row in rows if (row["permalink"] and urlsplit(row["permalink"]).scheme == "https")
            or (_vietnam_tiktok_automatic(row) and row["error_code"] == "awaiting_public_link"
                and row["remote_id"])]


def _store(record_id, state, *, remote_id="", permalink=None, error=None, error_code="", retry_at="", expected=None):
    with closing(_db()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute("SELECT * FROM publications WHERE id=?", (record_id,)).fetchone()
        if not previous or (expected is not None and _retry_token(previous) != expected):
            return False
        if all(previous[key] == value for key, value in (
                ("state", state), ("remote_id", remote_id), ("permalink", permalink),
                ("error", error), ("error_code", error_code), ("retry_at", retry_at or ""))):
            return True
        stamp = _now().isoformat()
        db.execute("UPDATE publications SET state=?, remote_id=?, permalink=?, error=?,error_code=?,retry_at=?,updated_at=? WHERE id=?",
                   (state, remote_id, permalink, error, error_code, retry_at or "", stamp, record_id))
        if previous and (previous["state"], previous["error"], previous["error_code"]) != (state, error, error_code):
            db.execute("INSERT INTO publication_events(publication_id,state,error,error_code,created_at) VALUES(?,?,?,?,?)",
                       (record_id, state, error, error_code, stamp))
        return True


def _failure(value, platform, *, status=0, retry_after=None):
    """Classify known refusals without exposing upstream bodies or guessing quota balances."""
    raw = (value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str))[:20000].lower()
    label = PLATFORMS.get(platform, "平台")
    retry = ""
    if retry_after:
        try:
            at = (_now() + timedelta(seconds=max(0, int(retry_after)))) if str(retry_after).isdigit() else parsedate_to_datetime(retry_after)
            retry = at.astimezone(timezone.utc).isoformat()
        except (ValueError, TypeError, OverflowError):
            pass
    if platform in ("tiktok", "tiktok-business") and (
            "spam_risk_too_many_posts" in raw or
            ("too many posts via openapi" in raw and "last 24 hours" in raw)):
        return dict(state="quota_exceeded", error="TikTok过去24小时通过接口发布过多，触发发布限制；请稍后再试，或在TikTok客户端手动发布。平台未提供准确恢复时间。", error_code="platform_quota", retry_at=retry)
    if platform == "youtube" and any(code in raw for code in (
            "daily upload quota is exhausted", "reached your daily upload limit", "uploadlimitexceeded")):
        return dict(state="quota_exceeded", error="YouTube当天上传额度已用完，请额度恢复后再单独重试。平台未提供准确恢复时间。", error_code="platform_quota", retry_at=retry)
    if any(code in raw for code in ("spam_risk_too_many_posts", "daily post limit", "daily user limit", "reached_active_user_cap")):
        return dict(state="quota_exceeded", error=f"{label}发布额度已用完，额度恢复后可单独重试。", error_code="platform_quota", retry_at=retry)
    if any(code in raw for code in ("monthly post", "subscription limit", "insufficient credits", "not enough credits", "plan limit")):
        return dict(state="quota_exceeded", error="Postiz套餐发布额度不足，请管理员检查套餐后再重试。", error_code="postiz_quota", retry_at=retry)
    if status == 429 or any(code in raw for code in ("rate_limit_exceeded", "too many requests", "rate limit exceeded")):
        return dict(state="rate_limited", error=f"{label}请求过于频繁，稍后再试。", error_code="rate_limited", retry_at=retry)
    if status == 401 or any(code in raw for code in ("access_token_invalid", "access token has expired", "access token is invalid", "re-authenticate", "auth_removed", "invalid_grant")):
        return dict(state="auth_required", error=f"{label}授权已失效，请重新授权后再重试。", error_code="auth_required")
    if "banned from posting" in raw or "spam_risk_user_banned" in raw:
        return dict(state="failed", error=f"{label}账号当前被限制发布，请先检查账号状态。", error_code="account_restricted")
    return None


def _refresh(rows):
    """Refresh a page of receipts with one upstream request, keeping other platforms independent."""
    pending = []
    direct = []
    for row in rows:
        age = _now() - datetime.fromisoformat(row["created_at"])
        if row["platform"] == "douyin":
            if row["state"] == "sending" and age > timedelta(minutes=30):
                _store(row["id"], "unconfirmed", error="抖音处理结果待核对，请先检查平台作品。",
                       error_code="unconfirmed", expected=_retry_token(row))
            continue
        if (row["state"] == "sending" and age > timedelta(minutes=30)) or (
                row["state"] == "submitted" and age > timedelta(days=7)):
            _store(row["id"], "unconfirmed", remote_id=row["remote_id"], error="处理结果尚未确认，请先到平台核对，避免重复发布。", error_code="unconfirmed", expected=_retry_token(row))
        elif row["remote_id"] and (row["state"] in ("submitted", "draft", "unconfirmed")
                or (_vietnam_tiktok_automatic(row) and row["state"] == "published"
                    and row["error_code"] == "awaiting_public_link" and age <= timedelta(days=7))):
            (direct if facebook_direct.uses_graph(row["remote_id"]) else pending).append(row)
    for row in direct[:6]:
        facebook_direct.refresh(row)
    if not pending:
        return
    secret, _ = _config()
    if not secret:
        return
    try:
        with _client(secret) as client:
            client.timeout = httpx.Timeout(10, connect=5)
            data = _call(client, "GET", "/posts", params={
                "startDate": (min(datetime.fromisoformat(r["created_at"]) for r in pending)-timedelta(days=1)).isoformat(),
                "endDate": (_now()+timedelta(days=1)).isoformat()})["posts"]
        posts = {item["id"]: item for item in data if isinstance(item, dict) and item.get("id")}
    except (httpx.HTTPError, ValueError, TypeError, KeyError):
        return
    for row in pending:
        post = posts.get(row["remote_id"])
        if not post:
            continue
        link = post.get("releaseURL")
        public_link = link if isinstance(link, str) and urlsplit(link).scheme == "https" else None
        profile_receipt = False
        if public_link and _vietnam_tiktok_automatic(row):
            target = urlsplit(public_link)
            tiktok_host = target.hostname in {"tiktok.com", "www.tiktok.com"}
            profile_receipt = tiktok_host and bool(re.fullmatch(r"/@[\w.]+/?", target.path, flags=re.ASCII))
            if not tiktok_host or not re.fullmatch(r"/@[^/]+/video/[0-9]+/?", target.path):
                public_link = None
        if row["state"] == "published" and not (post.get("state") == "PUBLISHED" and public_link):
            continue
        if post.get("state") == "PUBLISHED":
            _store(row["id"], "published" if public_link or profile_receipt else "submitted", remote_id=row["remote_id"],
                   permalink=public_link, error=None if public_link else "平台已返回发布成功状态，正在等待作品链接，请勿重复提交。",
                   error_code="" if public_link else "awaiting_public_link", expected=_retry_token(row))
        elif post.get("state") in ("QUEUE", "DRAFT"):
            _store(row["id"], "draft" if post["state"] == "DRAFT" else "submitted",
                   remote_id=row["remote_id"], expected=_retry_token(row))
        elif post.get("state") == "ERROR":
            failure = _failure(post.get("error") or "", _public(row)["platform"]) if not public_link else None
            _store(row["id"], remote_id=row["remote_id"], permalink=public_link, expected=_retry_token(row), **(failure or dict(
                state="unconfirmed", error="平台报告发布异常，请先核对是否已发出，避免重复发布。", error_code="unconfirmed")))


def _work(task_id, *, review_confirmed=False, skip_review=False):
    folder = api._task_folder(task_id)
    video = folder / "final-1.mp4"
    if folder.is_symlink() or video.is_symlink() or not mobile_works.is_work(folder):
        raise api.ApiError("作品不存在，或已过保留期。", 404)
    record = mobile_works._read(folder / mobile_works.WORK)
    if mobile_works._expires_at(folder, record) <= time.time():
        raise api.ApiError("作品不存在，或已过保留期。", 404)
    if block := mobile_works.publication_block(folder, record):
        raise api.ApiError(block, 409)
    review_state = mobile_works._review_state(record)
    if record.get("not_adopted") or (not skip_review and review_state not in {"pass", "look"}):
        raise api.ApiError("作品需要通过检查后才能一键发布，请先检查作品。", 409)
    if review_state == "look" and not (review_confirmed or skip_review):
        raise api.ApiError("这条作品有待人工确认项，请核对检查结果后确认发布。", 409)
    existing = {entry.get("platform") for entry in record.get("shares", []) if isinstance(entry, dict)}
    if mobile_facebook.meta.own_page():
        with closing(mobile_facebook._db()) as db:
            pending = db.execute(
                "SELECT 1 FROM publications WHERE task_id=? AND state!='failed' LIMIT 1", (video.parent.name,)
            ).fetchone()
        if pending:
            existing.add("Facebook")
    return video, existing


def _confirm_work_review(folder, user, *, include_assistant=False, assistant_revision=""):
    def change(record):
        if mobile_works._automatic_review_due(folder, record):
            raise api.ApiError(automation_review.EXPIRED_NOTICE, 409)
        state = mobile_works._review_state(record)
        if state not in {"pass", "look"}:
            return
        if state == "look":
            digest = automation_review.review_digest(record.get("review"))
            rows = record.setdefault("publication_review_confirmations", [])
            if not any(row.get("by") == user["employee_id"] and row.get("review_hash") == digest for row in rows):
                rows.append({"by": user["employee_id"], "at": _now().isoformat(), "review_hash": digest})
                record["publication_review_confirmations"] = rows[-20:]
        if (include_assistant and user.get("role") in {"admin", "editor"}
                and not mobile_works.is_automation_owner(user["employee_id"])
                and mobile_weixiang._eligible(folder, record, mobile_works)):
            from app.services import weixiang_review

            items = (record.get("review") or {}).get("items") or {}
            checks, revision = weixiang_review.pending(folder, record, mobile_works)
            # Reuse the confirmation for the same visual check shown in the
            # one-click dialog. Separate assistant checks keep their own review.
            if assistant_revision and checks and revision != assistant_revision:
                raise api.ApiError("作品或审核结果已更新，请退出作品重新打开，核对后再发布。", 409)
            same_visual_check = (state == "look" and [key for key, _, _ in checks] == ["graphic"]
                                 and items.get("violence", {}).get("state") == "look")
            if (checks and (revision == assistant_revision or same_visual_check)
                    and not any(item.get("state") == "block" for item in items.values())):
                record["weixiang_review_approval"] = {
                    "revision": revision, "by": user["employee_id"], "at": _now().timestamp(),
                }
    mobile_works._update(folder, change)


def _article_link(value):
    from app.services import news

    raw = str(value or "").strip()
    try:
        link = urlsplit(raw)
        if (not raw or len(raw) > 4096 or link.scheme != "https" or not link.hostname
                or link.username is not None or link.password is not None or link.port not in (None, 443)):
            raise ValueError
        if link.netloc.lower() in ("thais.com", "www.thais.com") and re.fullmatch(r"/news-[0-9]+/?", link.path):
            return "https://thais.com" + link.path.rstrip("/") + "/"
        news.validate_public_url(news.validate_news_source_url(raw))
    except (ValueError, news.NewsImportError) as exc:
        raise api.ApiError("图文来源需要是可访问的公开 HTTPS 新闻链接，请返回原稿重新选择。") from exc
    # This identifies the source for receipts/deduplication; Facebook receives
    # only the editor's confirmed text and selected pictures, without this URL.
    return urlunsplit(("https", link.netloc.lower(), link.path or "/", link.query, ""))


def _upload(client, path, mime):
    path = Path(path)
    with path.open("rb") as file:
        result = _call(client, "POST", "/upload", files={"file": (path.name, file, mime)},
                       data={"adjust": "false"})
    return {"id": result["id"], "path": result["path"]}


def _send(record_id, secret, channel, message, video, pictures, owner, link, *, can_publish=None,
          require_pictures=False, prepared_pictures=(), video_cover=None, require_video_cover=False,
          retry_video_upload=False):
    if channel["platform"] == "facebook" and facebook_direct.enabled():
        return facebook_direct.send(record_id, message, video, pictures, owner, can_publish=can_publish,
                                    require_pictures=require_pictures, prepared_pictures=prepared_pictures)
    remote_id = ""
    creating = False
    if require_pictures and not video and not pictures and not prepared_pictures:
        _store(record_id, "skipped", error="没有新闻图片，未向Postiz提交纯文字稿。")
        return
    try:
        if not _enabled() or (can_publish is not None and not can_publish()):
            _store(record_id, "skipped", error="一键发布已关闭，此任务未提交。")
            return
        with _client(secret) as client, TemporaryDirectory() as temp:
            if video:
                thumbnail = None
                if video_cover and channel["platform"] == "tiktok-business":
                    try:
                        path = _upload(client, video_cover, "image/jpeg")["path"]
                        if urlsplit(path).scheme == "https" and urlsplit(path).netloc:
                            thumbnail = path
                    except (httpx.HTTPError, OSError, TypeError, ValueError, KeyError):
                        pass
                if require_video_cover and not thumbnail:
                    _store(record_id, "failed", error="封面未能上传，等待自动重试。", error_code="cover_upload_failed",
                           retry_at=(_now() + timedelta(minutes=5)).isoformat())
                    return
                try:
                    uploaded = _upload(client, video, "video/mp4")
                    if not uploaded.get("id") or not uploaded.get("path"):
                        raise ValueError("Missing Postiz video upload receipt")
                except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                    if not retry_video_upload:
                        raise
                    if isinstance(exc, httpx.HTTPStatusError):
                        status = exc.response.status_code
                        if status not in (408, 429, 500, 502, 503, 504):
                            raise
                        reason = f"HTTP {status}"
                    else:
                        reason = type(exc).__name__
                    with closing(_db()) as db:
                        attempts = db.execute("""SELECT COUNT(*) FROM publication_events
                            WHERE publication_id=? AND error_code='video_upload_retryable'""", (record_id,)).fetchone()[0]
                    if attempts >= 2:
                        _store(record_id, "failed", error=f"视频素材上传连续失败（{reason}）。", error_code="video_upload_failed")
                    else:
                        _store(record_id, "failed", error=f"视频素材上传未完成（{reason}），等待自动重试。",
                               error_code="video_upload_retryable", retry_at=(_now() + timedelta(minutes=1)).isoformat())
                    return
                media = [uploaded]
                if thumbnail:
                    media[0]["thumbnail"] = thumbnail
            else:
                media = [_upload(client, path, "image/jpeg") for path in prepared_pictures]
                media.extend(_upload(client, mobile_facebook._picture(key, temp, owner), "image/jpeg")
                             for key in pictures)
            if require_pictures and (not media or any(not row.get("id") or not row.get("path") for row in media)):
                raise ValueError("News image upload returned no usable media")
            platform = channel["platform"]
            settings = {"__type": platform}
            if platform == "x":
                settings["who_can_reply_post"] = "everyone"
            if platform == "youtube":
                settings.update(title=message.replace("<", "").replace(">", "")[:100], type="public",
                                selfDeclaredMadeForKids="no")
            if platform in ("tiktok", "tiktok-business"):
                audience = "SELF_ONLY" if channel["draft_only"] else "PUBLIC_TO_EVERYONE"
                settings.update(title=message[:90], privacy_level=audience, duet=False, stitch=False,
                                comment=True, autoAddMusic="no", brand_content_toggle=False,
                                brand_organic_toggle=False, content_posting_method="DIRECT_POST")
            elif link and platform != "facebook":
                # Facebook 图文按编辑确认的正文发布，来源地址只用于内部追踪和防重复。
                message += "\n\n" + link
            payload = {"type": "draft" if channel["draft_only"] else "now", "date": _now().isoformat(),
                       "shortLink": False, "tags": [], "posts": [{
                           "integration": {"id": channel["id"]},
                           "value": [{"content": message, "image": media}], "settings": settings}]}
            if not _enabled() or (can_publish is not None and not can_publish()):
                _store(record_id, "skipped", error="一键发布已关闭，此任务未提交。")
                return
            creating = True
            reply = _call(client, "POST", "/posts", json=payload)
            remote_id = next(row["postId"] for row in reply if row["integration"] == channel["id"])
        _store(record_id, "draft" if channel["draft_only"] else "submitted", remote_id=remote_id)
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        failure = _failure(exc.response.text, channel["platform"], status=code,
                           retry_after=exc.response.headers.get("Retry-After"))
        if failure:
            _store(record_id, **failure)
        elif creating and (code >= 500 or 300 <= code < 400):
            _store(record_id, "unconfirmed", error="请到 Postiz 核对这条稿件。")
        else:
            _store(record_id, "failed", error=f"Postiz 拒绝了请求（HTTP {code}）。")
    except (api.ApiError, OSError, ValueError, TypeError, KeyError, StopIteration, httpx.RequestError,
            mobile_facebook.meta.MetaError):
        _store(record_id, "unconfirmed" if creating else "failed",
               error="请到 Postiz 核对这条稿件。" if creating else "上传素材失败，请检查素材后重试。")


def _assistant_result(job, record):
    publication = mobile_weixiang._xiaohongshu_publication(record)
    stage = job["upload_state"] or job["state"]
    state = "assistant_published" if publication else "assistant_" + stage
    stamp = job["upload_updated_at"] or job["received_at"] or job["created_at"]
    return {"id": "assistant-" + job["id"], "channel": "weixiang", "platform": "weixiang",
            "state": state, "title": job["title"], "error": job["upload_note"] or job["note"] or None,
            "permalink": publication.get("permalink") if publication else None,
            "created_at": datetime.fromtimestamp(job["created_at"], timezone.utc).isoformat(),
            "updated_at": datetime.fromtimestamp(stamp, timezone.utc).isoformat()}


@api._endpoint
async def channels(request):
    await _editor(request)
    secret, ids = _config()
    def run():
        assistant = bool(mobile_weixiang and request.query_params.get("task_id") and _enabled()
                         and mobile_weixiang._receiver(api._tasks_root(), mobile_works))
        if not ids or (not secret and not facebook_direct.enabled()):
            return {"channels": [], "assistant": assistant}
        with _client(secret) as client:
            try:
                return {"channels": _channels(client, ids), "assistant": assistant}
            except httpx.HTTPError:
                if assistant:
                    return {"channels": [], "assistant": True, "notice": "其他发布账号暂时无法读取。"}
                raise
    try:
        return JSONResponse(await run_in_threadpool(run))
    except httpx.HTTPError as exc:
        raise api.ApiError("暂时无法读取 Postiz 账号。", 503) from exc


@api._endpoint
async def publish(request):
    user = await _editor(request)
    body = await api._json(request)
    secret, ids = _config()
    if not await run_in_threadpool(_enabled):
        raise api.ApiError("管理员已关闭一键发布，仍可使用原来的手动分享。", 409)
    message = str(body.get("message") or "").strip()
    title = " ".join(str(body.get("title") or "").split())
    if not 1 <= len(message) <= 5000:
        raise api.ApiError("发布文案需要 1 到 5000 字。")
    requested = body.get("channels")
    if not isinstance(requested, list) or not all(isinstance(value, str) for value in requested):
        raise api.ApiError("请选择要发布的账号。")
    retry_unconfirmed = body.get("retry_unconfirmed") is True
    retry_token = body.get("retry_token")
    retrying = body.get("retry_failed") is True or retry_unconfirmed or retry_token is not None
    if retrying:
        if len(requested) != 1:
            raise api.ApiError("再次尝试只能选择单个平台，不会重新发送其他平台。")
    if retry_unconfirmed and (body.get("retry_failed") is not True or not retry_token):
        raise api.ApiError("请先核对该平台没有发出，再单独重试。", 409)
    if retry_token is not None and (not isinstance(retry_token, str) or not re.fullmatch(r"[0-9a-f]{64}", retry_token)):
        raise api.ApiError("重试记录已变化，请刷新后再试。", 409)

    def run():
        task_id = body.get("task_id")
        receiver = None
        if mobile_weixiang and task_id and not retrying and body.get("include_assistant") is not False:
            receiver = mobile_weixiang._receiver(api._tasks_root(), mobile_works)
        if not requested and not receiver:
            raise api.ApiError("请选择要发布的账号。")
        if requested and (not ids or (not secret and not facebook_direct.enabled())):
            raise api.ApiError("当前工作区尚未配置 Postiz。", 503)
        if not set(requested) <= set(ids.values()):
            raise api.ApiError("有账号尚未连接 Postiz，请刷新重试。", 409)
        results = []
        choices = []
        if requested:
            try:
                with _client(secret) as client:
                    if body.get("retry_failed") is True:
                        client.timeout = httpx.Timeout(10, connect=5)
                    available = ({"facebook": ids["facebook"]}
                                 if facebook_direct.enabled() and requested == [ids.get("facebook")] else ids)
                    choices = _channels(client, available)
            except httpx.HTTPError:
                if not receiver:
                    raise
                results.append({"id": "", "channel": "", "state": "skipped",
                                "error": "其他发布账号暂时无法读取，稍后可再次尝试。"})
        available_ids = {row["id"] for row in choices}
        selected = [row for row in choices if row["id"] in requested]
        if not results:
            selected += [{"id": channel, "platform": platform, "name": PLATFORMS[platform], "unavailable": True}
                         for platform, channel in ids.items() if channel in requested and channel not in available_ids]
        link, pictures, video, existing = None, [], None, set()
        if body.get("task_id"):
            video, existing = _work(body["task_id"], review_confirmed=body.get("review_confirmed") is True)
            if body.get("review_confirmed") is True:
                from app.services import weixiang_review

                work_id = video.parent.name
                revision = weixiang_review.confirmed_revision(
                    work_id, request.cookies.get(weixiang_review.confirmation_cookie(work_id)), api._token(request),
                )
                _confirm_work_review(video.parent, user, include_assistant=bool(receiver), assistant_revision=revision)
            content_id = "work:" + video.parent.name
        else:
            link = _article_link(body.get("source_url"))
            content_id = link
            paths = body.get("pictures")
            if not isinstance(paths, list) or len(paths) > 10 or not all(
                    isinstance(path, str) and KEY.fullmatch(path) for path in paths):
                raise api.ApiError("请选择最多 10 张配图。")
            pictures = list(dict.fromkeys(KEY.fullmatch(path)[1] for path in paths))
        jobs = []
        if body.get("retry_failed") is True:
            with closing(_db()) as db:
                previous = db.execute("SELECT * FROM publications WHERE content_id=? AND channel=?",
                                      (content_id, requested[0])).fetchone()
            if previous:
                _refresh([previous])
        with closing(_db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            enabled = db.execute("SELECT value FROM settings WHERE key='enabled'").fetchone()
            if enabled is not None and enabled["value"] != "1":
                raise api.ApiError("管理员已关闭一键发布，仍可使用原来的手动分享。", 409)
            for channel in selected:
                channel_id, platform = channel["id"], channel["platform"]
                row = db.execute("SELECT * FROM publications WHERE content_id=? AND channel=?",
                                 (content_id, channel_id)).fetchone()
                retryable = {"failed", "skipped"}
                if body.get("retry_failed") is True:
                    retryable |= {"quota_exceeded", "rate_limited", "auth_required"}
                if retry_unconfirmed:
                    if not row:
                        raise api.ApiError("找不到待核对的原发布记录，请刷新。", 409)
                    if row["state"] == "unconfirmed" and not row["permalink"]:
                        retryable.add("unconfirmed")
                if row and (row["state"] not in retryable or (row["retry_at"] and datetime.fromisoformat(row["retry_at"]) > _now())):
                    results.append(_public(row))
                    continue
                if row and retry_token is not None and retry_token != _retry_token(row):
                    raise api.ApiError("这条发布的状态已经更新，请刷新后再尝试。", 409)
                reason = None
                if PLATFORMS[platform] in existing:
                    reason = "已有发布记录。"
                elif platform in ("tiktok", "tiktok-business") and not video:
                    reason = "图文不推送 TikTok，已跳过。"
                elif platform == "youtube" and not video:
                    reason = "YouTube 仅支持视频发布，图文已跳过。"
                if reason:
                    results.append({"id": "", "channel": channel_id, "state": "skipped", "error": reason})
                    continue
                record_id = row["id"] if row else uuid4().hex
                if row and retry_token:
                    db.execute("INSERT INTO publication_retries VALUES(?,?,?,?,?,?,?)",
                               (retry_token, record_id, row["remote_id"], row["state"], row["error"],
                                user.get("name") or "编辑", _now().isoformat()))
                saved = (record_id, content_id, channel_id, "sending", _now().isoformat())
                db.execute("""INSERT INTO publications(id,content_id,channel,state,created_at) VALUES(?,?,?,?,?)
                    ON CONFLICT(content_id,channel) DO UPDATE
                    SET state=excluded.state, created_at=excluded.created_at, error=NULL, remote_id='', permalink=NULL""", saved)
                stamp = _now().isoformat()
                db.execute("UPDATE publications SET platform=?,account_name=?,actor_name=?,title=?,updated_at=?,error_code='',retry_at='' WHERE id=?",
                           (platform, channel["name"], user.get("name") or "编辑", title[:200], stamp, record_id))
                db.execute("INSERT INTO publication_events(publication_id,state,created_at) VALUES(?,?,?)", (record_id, "sending", stamp))
                if channel.get("unavailable"):
                    db.execute("UPDATE publications SET state='auth_required',error=?,error_code='auth_required' WHERE id=?",
                               (f"{PLATFORMS[platform]}账号不可用，请检查账号授权后重试。", record_id))
                    db.execute("INSERT INTO publication_events(publication_id,state,error,error_code,created_at) VALUES(?,?,?,?,?)",
                               (record_id, "auth_required", "请检查账号授权后重试。", "auth_required", stamp))
                results.append(_public(db.execute("SELECT * FROM publications WHERE id=?", (record_id,)).fetchone()))
                if channel.get("unavailable"):
                    continue
                text = (title or message)[:115] if platform == "x" else message
                media = pictures[:4] if platform == "x" else pictures
                jobs.append((record_id, secret, channel, text, video, media, user["employee_id"], link))
        if jobs:
            def send_batch():
                for job in jobs:
                    _send(*job)
            _spawn(send_batch)
        if receiver:
            folder = video.parent
            record = mobile_works._read(folder / mobile_works.WORK)
            if mobile_weixiang._eligible(folder, record, mobile_works):
                try:
                    assistant = mobile_weixiang.enqueue_work(folder, record, mobile_works, receiver, retry=True)
                    if body.get("assistant_receipts") is True:
                        results.append(_assistant_result(assistant, record))
                except (ValueError, OSError, sqlite3.Error, RuntimeError) as exc:
                    from loguru import logger

                    logger.warning("Assistant publication enqueue failed for {} ({})", folder.name, type(exc).__name__)
                    results.append({"id": "", "channel": "weixiang", "state": "skipped",
                                    "error": "交给狗子助手时出错，再点一键发布可重试。"})
            elif assistant := mobile_weixiang.latest_for_work(folder, user["employee_id"], receiver):
                if body.get("assistant_receipts") is True:
                    results.append(_assistant_result(assistant, record))
            elif not requested:
                results.append({"id": "", "channel": "weixiang", "state": "skipped",
                                "error": "作品已有视频号发布记录。"})
        return {"items": results}

    def guarded_run():
        if body.get("task_id"):
            from app.services.mobile_work_drafts import lifecycle
            folder = api._task_folder(body["task_id"])
            if not folder.is_dir() or folder.is_symlink():
                raise api.ApiError("作品不存在，或已过保留期。", 404)
            with lifecycle(folder):
                return run()
        return run()

    try:
        return JSONResponse(await run_in_threadpool(guarded_run))
    except httpx.HTTPError as exc:
        raise api.ApiError("暂时无法读取 Postiz 账号。", 503) from exc


@api._endpoint
async def history(request):
    user = await _editor(request)
    task_id = request.query_params.get("task_id")
    source_url = request.query_params.get("source_url")
    content = None
    if task_id:
        try:
            content = "work:" + str(UUID(task_id))
        except (ValueError, TypeError):
            raise api.ApiError("作品编号不正确。") from None
    elif source_url:
        content = _article_link(source_url)
    def run():
        with closing(_db()) as db:
            rows = db.execute("SELECT * FROM publications" + (" WHERE content_id=?" if content else "")
                              + " ORDER BY created_at DESC,id LIMIT 100", (content,) if content else ()).fetchall()
        _refresh(rows)
        with closing(_db()) as db:
            items = []
            for row in rows:
                current = db.execute("SELECT * FROM publications WHERE id=?", (row["id"],)).fetchone()
                item = _public(current)
                item["events"] = [dict(e) for e in db.execute(
                    "SELECT seq,state,error,error_code,created_at FROM publication_events WHERE publication_id=? ORDER BY seq DESC LIMIT 30",
                    (row["id"],))]
                items.append(item)
        if mobile_weixiang and task_id and request.query_params.get("assistant_receipts") == "1":
            folder = api._task_folder(task_id)
            if mobile_works.is_work(folder):
                receiver = mobile_weixiang._receiver(folder.parent, mobile_works)
                assistant = mobile_weixiang.latest_for_work(folder, user["employee_id"], receiver)
                if assistant:
                    items.insert(0, _assistant_result(assistant, mobile_works._read(folder / mobile_works.WORK)))
        return {"items": items}
    return JSONResponse(await run_in_threadpool(run))


@api._endpoint
async def status(request):
    await _editor(request)
    record_id = request.path_params["id"]
    def run():
        with closing(_db()) as db:
            row = db.execute("SELECT * FROM publications WHERE id=?", (record_id,)).fetchone()
        if not row:
            raise api.ApiError("找不到这条发布记录。", 404)
        _refresh([row])
        with closing(_db()) as db:
            return _public(db.execute("SELECT * FROM publications WHERE id=?", (record_id,)).fetchone())
    return JSONResponse(await run_in_threadpool(run))


async def admin_settings(request):
    from app.services import kpos_admin as admin

    @admin._endpoint
    async def handle(request):
        await run_in_threadpool(admin._session, request)
        if os.environ.get("KPOS_WORKSPACE") != "th":
            raise admin.AdminError(404, "此功能目前仅对泰国工作区开放。")
        secret, ids = _config()
        if request.method == "POST":
            if request.headers.get("origin") != "https://kpos.com":
                raise admin.AdminError(403, "请从 KPOS 正式后台操作发布开关。")
            body = await admin._body(request)
            enabled = body.get("enabled")
            if type(enabled) is not bool:
                raise admin.AdminError(400, "请选择开启或关闭一键发布。")
            if enabled and not (secret and ids):
                raise admin.AdminError(409, "请先完成平台账号配置。")
            await run_in_threadpool(_set_enabled, enabled)
        result = {"configured": bool(secret and ids), "enabled": await run_in_threadpool(_enabled),
                  "keySaved": bool(secret), "channels": []}
        if request.method == "GET" and secret and ids:
            def read():
                with _client(secret) as client:
                    client.timeout = httpx.Timeout(10, connect=5)
                    return _channels(client, ids)
            try:
                result["channels"] = await run_in_threadpool(read)
            except (httpx.HTTPError, ValueError, TypeError, KeyError):
                result["channelError"] = "暂时无法读取平台账号，发布开关仍可操作。"
        return JSONResponse(result)

    return await handle(request)


async def admin_daily_fx(request):
    from app.services.postiz_daily_fx import admin_settings
    return await admin_settings(request)


async def admin_auto_facebook(request):
    from app.services.postiz_auto_facebook import admin_handler
    return await admin_handler(request)


def _douyin_work_state(video):
    record = mobile_works._read(video.parent / mobile_works.WORK)
    checks, sensitive_revision = weixiang_review.assessment(video.parent, record, mobile_works)
    review = record.get("review") or {}
    title = record.get("title") or ""
    stamp = video.stat()
    identity = (title, review, sensitive_revision, stamp.st_size, stamp.st_mtime_ns)
    revision = hashlib.sha256(json.dumps(identity, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    notes = [label for _, label, _ in checks]
    if mobile_works._review_state(record) == "look":
        notes += [value.get("label") or key for key, value in (review.get("items") or {}).items()
                  if isinstance(value, dict) and value.get("state") == "look"]
        if not notes:
            notes.append("作品需人工核对")
    return title, revision, list(dict.fromkeys(notes))


def _douyin_caption(workspace, folder, title):
    record = mobile_works._read(folder / mobile_works.WORK)
    request = mobile_works._request(folder)
    script = mobile_works._read(folder / "script.json")
    params = script.get("params")
    return douyin_direct.suggested_caption(workspace, title, (
        record.get("publication_caption"),
        request.get("news_manual_text"),
        params.get("video_script") if isinstance(params, dict) else None,
        script.get("script"),
    ))


def _douyin_enabled():
    with closing(_db()) as db:
        row = db.execute("SELECT value FROM settings WHERE key='enabled'").fetchone()
    return row is None or row["value"] == "1"


def _submit_douyin_video(record_id, video, account, employee, caption, revision):
    creating = False
    try:
        current, existing = _work(video.parent.name, review_confirmed=True)
        if (not _douyin_enabled() or douyin_direct.binding(account.workspace, employee) != account
                or existing.intersection({"抖音", "全部"})):
            raise api.ApiError("发布设置或账号已更新，请刷新作品。", 409)
        if revision != _douyin_work_state(current)[1]:
            raise api.ApiError("成片或审核状态已更新，请重新核对。", 409)
        with douyin_direct.client() as client:
            video_id = douyin_direct.upload(client, account, current)
            current, existing = _work(video.parent.name, review_confirmed=True)
            if (not _douyin_enabled() or douyin_direct.binding(account.workspace, employee) != account
                    or revision != _douyin_work_state(current)[1] or existing.intersection({"抖音", "全部"})):
                raise api.ApiError("上传后发现作品或账号状态已变化，请重新核对。", 409)
            creating = True
            item_id = douyin_direct.create_video(client, account, video_id, caption)
        _store(record_id, "submitted", remote_id=item_id)
    except douyin_direct.PlatformError as exc:
        _store(record_id, "failed", error=str(exc), error_code=str(exc.code))
    except api.ApiError as exc:
        _store(record_id, "failed", error=str(exc))
    except (httpx.HTTPError, OSError, ValueError, TypeError, AttributeError):
        _store(record_id, "unconfirmed" if creating else "failed",
               error="抖音提交结果待核对，请先查看抖音作品。" if creating else "上传成片失败，可重新提交。",
               error_code="unconfirmed" if creating else "")


async def _douyin_editor(request):
    user = await api._user(request)
    workspace = os.environ.get("KPOS_WORKSPACE")
    if (workspace not in douyin_direct.WORKSPACES or user.get("workspace") not in (None, "", workspace)
            or not mobile_works.can_share(user, api._tasks_root())):
        raise api.ApiError("没有当前工作区的抖音投稿权限。", 403)
    return workspace, user


_DOUYIN_COOKIE = "__Secure-kpos-douyin-binding"
_DOUYIN_APP_COOKIE = "__Secure-kpos-douyin-app"
_DOUYIN_AUTH_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


@api._endpoint
async def douyin_binding(request):
    workspace, user = await _douyin_editor(request)
    employee = user["employee_id"]
    if request.method == "DELETE":
        await run_in_threadpool(douyin_direct.remove_binding, workspace, employee)
    elif request.method == "POST":
        config = douyin_direct.oauth_config(workspace)
        if not config:
            raise api.ApiError("此工作区的抖音扫码授权尚未配置。", 409)
        redirect = urlsplit(config[2])
        origin = f"{redirect.scheme}://{redirect.netloc}"
        if request.headers.get("origin") != origin:
            raise api.ApiError("请从当前工作区的「我的」发起抖音绑定。", 403)
        url, binding_cookie = await run_in_threadpool(douyin_direct.start_binding, workspace, employee, config)
        response = JSONResponse({"url": url}, headers={"Cache-Control": "no-store"})
        response.set_cookie(_DOUYIN_COOKIE, binding_cookie, path=redirect.path, max_age=600,
                            secure=True, httponly=True, samesite="lax")
        return response
    return JSONResponse(await run_in_threadpool(douyin_direct.personal_status, workspace, employee),
                        headers={"Cache-Control": "no-store"})


@api._endpoint
async def douyin_app_binding(request):
    workspace, user = await _douyin_editor(request)
    employee = user["employee_id"]
    config = douyin_direct.oauth_config(workspace)
    available = bool(config and config[3] and config[2].endswith("/douyin/oauth/callback"))
    if request.method == "GET":
        status = await run_in_threadpool(douyin_direct.personal_status, workspace, employee)
        return JSONResponse({**status, "configured": available}, headers=_DOUYIN_AUTH_HEADERS)
    if not available:
        raise api.ApiError("抖音暂未为此工作区开通后台代发授权。", 409)
    ticket = await run_in_threadpool(douyin_direct.issue_app_launch, workspace, employee)
    url = config[2].removesuffix("callback") + "app-start?" + urlencode({"ticket": ticket})
    return JSONResponse({"url": url}, headers=_DOUYIN_AUTH_HEADERS)


@api._endpoint
async def douyin_app_start(request):
    workspace = os.environ.get("KPOS_WORKSPACE")
    config = douyin_direct.oauth_config(workspace)
    if not config or not config[3]:
        return PlainTextResponse("当前工作区的抖音代发授权未配置。", status_code=503, headers=_DOUYIN_AUTH_HEADERS)

    def start():
        employee = douyin_direct.claim_app_launch(workspace, request.query_params.get("ticket"))
        user = api._store().get_user(employee) if employee else None
        if user and mobile_works.can_share(user, api._tasks_root()):
            return douyin_direct.start_binding(workspace, employee, config)
        return None

    flow = await run_in_threadpool(start)
    if flow is None:
        return PlainTextResponse("授权入口已失效，请回到 App 重新绑定。", status_code=403, headers=_DOUYIN_AUTH_HEADERS)
    url, browser = flow
    response = RedirectResponse(url, status_code=303, headers=_DOUYIN_AUTH_HEADERS)
    response.set_cookie(_DOUYIN_APP_COOKIE, browser, path=urlsplit(config[2]).path, max_age=600,
                        secure=True, httponly=True, samesite="lax")
    return response


async def douyin_callback(request):
    workspace = os.environ.get("KPOS_WORKSPACE")
    config = douyin_direct.oauth_config(workspace)
    headers = _DOUYIN_AUTH_HEADERS
    if not config:
        return PlainTextResponse("当前工作区的抖音授权未配置。", status_code=503, headers=headers)
    state, code = request.query_params.get("state"), request.query_params.get("code")
    if not code or len(code) > 512:
        return PlainTextResponse("没有收到有效的抖音授权，请回到「我的」重新授权。", status_code=400, headers=headers)

    def finish():
        app_employee = douyin_direct.claim_binding(workspace, state, request.cookies.get(_DOUYIN_APP_COOKIE))
        employee = app_employee or douyin_direct.claim_binding(workspace, state, request.cookies.get(_DOUYIN_COOKIE))
        user = api._store().get_user(employee) if employee else None
        if not user or not mobile_works.can_share(user, api._tasks_root()):
            return None
        douyin_direct.finish_binding(workspace, employee, state, config, code)
        return bool(app_employee)

    try:
        app_binding = await run_in_threadpool(finish)
        if app_binding is None:
            return PlainTextResponse("授权已过期、浏览器已更换或分享权限已取消。", status_code=403, headers=headers)
    except (douyin_direct.PlatformError, httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
        return PlainTextResponse("抖音没有确认本次授权，请回到「我的」重新绑定。", status_code=409, headers=headers)
    response = RedirectResponse("thaisnews-douyin://binding" if app_binding else "/#/me", status_code=303, headers=headers)
    response.delete_cookie(_DOUYIN_APP_COOKIE if app_binding else _DOUYIN_COOKIE, path=urlsplit(config[2]).path,
                           secure=True, httponly=True, samesite="lax")
    return response


@api._endpoint
async def douyin_publication(request):
    workspace, user = await _douyin_editor(request)
    employee = user["employee_id"]
    body = await api._json(request) if request.method == "POST" else None

    def run():
        account = douyin_direct.binding(workspace, employee)
        if not account and body is not None:
            raise api.ApiError("当前工作区尚未绑定具备直发权限的抖音账号。", 409)
        work_id = request.path_params["work_id"]
        folder = api._task_folder(work_id)
        if not folder.is_dir() or folder.is_symlink():
            raise api.ApiError("作品不存在，或已过保留期。", 404)
        from app.services.mobile_work_drafts import lifecycle

        content_id = "work:" + folder.name
        with lifecycle(folder):
            video, existing = _work(folder.name, review_confirmed=True)
            title, revision, checks = _douyin_work_state(video)
            suggested = _douyin_caption(workspace, folder, title)
            if not account:
                return {"configured": False, "workspace": workspace, "suggested_caption": suggested}
            with closing(_db()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                previous = db.execute("SELECT * FROM publications WHERE content_id=? AND channel=?",
                                      (content_id, account.channel)).fetchone()
                registered = bool(existing.intersection({"抖音", "全部"}))
                status = {"configured": True, "workspace": workspace, "account_name": account.account_name,
                          "channel": account.channel, "revision": revision, "checks": checks,
                          "suggested_caption": suggested,
                          "registered": registered, "can_approve": user.get("role") == "admin",
                          "result": _public(previous) if previous else None}
                if body is None:
                    return status
                if body.get("channel") != account.channel or body.get("revision") != revision or body.get("confirmed") is not True:
                    raise api.ApiError("发布账号或成片已变化，请重新确认。", 409)
                caption = body.get("caption", title)
                if not isinstance(caption, str) or not caption.strip():
                    raise api.ApiError("请填写抖音作品描述。", 400)
                caption = caption.strip()
                if douyin_direct.caption_length(caption) > douyin_direct.CAPTION_LIMIT:
                    raise api.ApiError("抖音作品描述最多 1000 字。", 400)
                checks = list(dict.fromkeys(checks + weixiang_review.publication_text_labels(caption)))
                if checks and not status["can_approve"]:
                    raise api.ApiError("这条作品必须由管理员核对成片后确认投稿。", 409)
                if checks and body.get("review_confirmed") is not True:
                    return {**status, "checks": checks, "needs_review": True}
                enabled = db.execute("SELECT value FROM settings WHERE key='enabled'").fetchone()
                if enabled is not None and enabled["value"] != "1":
                    raise api.ApiError("管理员已关闭一键发布。", 409)
                if registered or previous and previous["state"] != "failed":
                    return status
                if not title.strip():
                    raise api.ApiError("请先填写发布标题。", 409)
                if video.stat().st_size > 300 * 1024 * 1024:
                    raise api.ApiError("这条成片超过抖音普通上传的 300 MB 限制，需要分片上传。", 409)
                stamp = _now().isoformat()
                record_id = previous["id"] if previous else uuid4().hex
                db.execute("""INSERT INTO publications
                    (id,content_id,channel,state,created_at,platform,account_name,actor_name,title,updated_at)
                    VALUES(?,?,?,'sending',?,'douyin',?,?,?,?)
                    ON CONFLICT (content_id,channel) DO UPDATE SET state='sending', created_at=excluded.created_at,
                    actor_name=excluded.actor_name, title=excluded.title, updated_at=excluded.updated_at,
                    remote_id='', error=NULL, error_code='', retry_at=''""",
                           (record_id, content_id, account.channel, stamp, account.account_name,
                            user.get("name") or "编辑", title[:200], stamp))
                db.execute("INSERT INTO publication_events(publication_id,state,created_at) VALUES(?,'sending',?)",
                           (record_id, stamp))
                status["result"] = _public(db.execute("SELECT * FROM publications WHERE id=?", (record_id,)).fetchone())
        _spawn(lambda: _submit_douyin_video(record_id, video, account, employee, caption, revision))
        return status

    return JSONResponse(await run_in_threadpool(run))


routes = [
    Route("/admin-api/publishing/auto-facebook", admin_auto_facebook, methods=["GET", "POST"]),
    Route("/admin-api/publishing/auto-facebook/{panel}", admin_auto_facebook, methods=["GET"]),
    Route("/admin-api/publishing/daily-fx", admin_daily_fx, methods=["GET", "POST"]),
    Route("/admin-api/publishing/daily-fx/{preview}", admin_daily_fx, methods=["GET"]),
    Route("/admin-api/publishing/postiz", admin_settings, methods=["GET", "POST"]),
    Route(f"{api.PREFIX}/postiz/channels", channels, methods=["GET"]),
    Route(f"{api.PREFIX}/postiz/publications", publish, methods=["POST"]),
    Route(f"{api.PREFIX}/postiz/publications", history, methods=["GET"]),
    Route(f"{api.PREFIX}/postiz/publications/{{id}}", status, methods=["GET"]),
    Route(f"{api.PREFIX}/works/{{work_id}}/douyin", douyin_publication, methods=["GET", "POST"]),
    Route(f"{api.PREFIX}/douyin/binding", douyin_binding, methods=["GET", "POST", "DELETE"]),
    Route(f"{api.PREFIX}/douyin/app-binding", douyin_app_binding, methods=["GET", "POST"]),
    Route(f"{api.PREFIX}/douyin/oauth/app-start", douyin_app_start, methods=["GET"]),
    Route(f"{api.PREFIX}/douyin/oauth/callback", douyin_callback, methods=["GET"]),
]
