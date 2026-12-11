"""Publish through the workspace's Facebook Page token and keep KPOS receipts."""

from contextlib import closing
import hashlib
import os
from pathlib import Path
import re
from time import monotonic
import sqlite3
from tempfile import TemporaryDirectory
from urllib.parse import urljoin, urlsplit

from PIL import Image, ImageOps

from app.services import meta_graph

SENDING = "graph:sending"
RECEIPT = re.compile(r"graph:(post|video|reel):([0-9]+(?:_[0-9]+)?)\Z")
_verified = {}


def enabled():
    workspace = os.environ.get("KPOS_WORKSPACE")
    return workspace in {"th", "vn"} and os.environ.get(f"KPOS_{workspace.upper()}_FACEBOOK_TRANSPORT") == "meta"


def channel(identity):
    default_name = "越南中文社" if os.environ.get("KPOS_WORKSPACE") == "vn" else "泰国中文社"
    name = os.environ.get("KPOS_META_PAGE_NAME", "").strip() or default_name
    return {"id": identity, "platform": "facebook", "name": name, "draft_only": False}


def uses_graph(remote_id):
    return str(remote_id or "").startswith("graph:")


def _permalink(value):
    if not isinstance(value, str) or not value:
        return None
    if value.startswith("/") and not value.startswith("//"):
        value = urljoin("https://www.facebook.com", value)
    target = urlsplit(value)
    host = target.hostname or ""
    return value if target.scheme == "https" and (host == "facebook.com" or host.endswith(".facebook.com") or host == "fb.watch") else None


def _confirm(graph, remote_id):
    match = RECEIPT.fullmatch(remote_id)
    if not match:
        return None
    kind, object_id = match.groups()
    if kind in ("reel", "video"):
        state, _ = graph.reel_state(object_id)
        if state == "error":
            return {"state": "failed", "error": "Facebook 视频处理失败。", "error_code": "facebook_video_failed"}
        if state != "published":
            return None
        link = _permalink(graph.permalink(object_id))
    else:
        post = graph.get(object_id, fields="id,is_published,permalink_url")
        if str(post.get("id")) != object_id or post.get("is_published") is not True:
            return None
        link = _permalink(post.get("permalink_url"))
    return {"state": "published", "permalink": link} if link else None


def refresh(row):
    from app.services import mobile_postiz as ledger

    if row["state"] not in {"submitted", "unconfirmed"} or not RECEIPT.fullmatch(row["remote_id"]):
        return
    if not meta_graph.publish_config():
        return
    try:
        result = _confirm(meta_graph.publisher(), row["remote_id"])
    except meta_graph.MetaError:
        return
    if result:
        ledger._store(row["id"], remote_id=row["remote_id"], expected=ledger._retry_token(row), **result)


def _claim(ledger, record_id):
    with closing(ledger._db()) as db:
        row = db.execute("SELECT * FROM publications WHERE id=?", (record_id,)).fetchone()
    if not row or row["state"] != "sending" or row["remote_id"]:
        return None
    if not ledger._store(record_id, "sending", remote_id=SENDING, expected=ledger._retry_token(row)):
        return None
    return row


def _old_video_receipt(task_id, page_id):
    from app.services import mobile_facebook

    with closing(mobile_facebook._db()) as db:
        return db.execute("""SELECT state,format,object_id,permalink FROM publications
            WHERE task_id=? AND page_id=? AND state IN ('queued','publishing','processing','published','unconfirmed')
            ORDER BY updated_at DESC LIMIT 1""", (task_id, page_id)).fetchone()


def send(record_id, message, video, pictures, owner, *, can_publish=None, require_pictures=False, prepared_pictures=()):
    from app.services import mobile_facebook, mobile_postiz as ledger

    row = _claim(ledger, record_id)
    if row is None:
        return
    def allowed():
        return ledger._enabled() and (can_publish is None or can_publish())
    def save(state, **kwargs):
        ledger._store(record_id, state, **kwargs)

    if not allowed():
        save("skipped", error="一键发布已关闭，当前任务未提交。")
        return
    config = meta_graph.publish_config()
    if not config:
        save("auth_required", error="当前工作区的 Facebook 自有接口授权不可用。", error_code="auth_required")
        return
    page = config["page_id"]
    remote = SENDING
    try:
        if video and row["content_id"].startswith("work:"):
            old = _old_video_receipt(row["content_id"][5:], page)
            if old:
                kind = "reel" if old["format"] == "reel" else "video"
                previous = f'graph:{kind}:{old["object_id"]}'
                if old["state"] == "published" and RECEIPT.fullmatch(previous) and _permalink(old["permalink"]):
                    save("published", remote_id=previous, permalink=_permalink(old["permalink"]))
                else:
                    save("unconfirmed", remote_id=previous if RECEIPT.fullmatch(previous) else SENDING,
                         error="已有 Facebook 直发记录，请刷新并核对平台状态。", error_code="unconfirmed")
                return
        graph = meta_graph.publisher()
        app = meta_graph.app_id()
        token = meta_graph._token("KPOS_META_PAGE_TOKEN_FILE")
        binding = (app, page, hashlib.sha256(token.encode()).digest())
        if _verified.get("binding") != binding or _verified.get("until", 0) <= monotonic():
            verified_app = graph.get("app", fields="id").get("id")
            verified_page, _ = graph.page_identity("me")
            if not app or str(verified_app) != app or verified_page != page:
                raise meta_graph.MetaError("发帖授权与当前工作区的 Facebook 主页或应用不一致。", kind="permission")
            _verified.update(binding=binding, until=monotonic()+300)
        graph.before_submit = allowed
        if video:
            as_reel = mobile_facebook._as_reel(video)
            kind = "reel" if as_reel else "video"
            object_id = (graph.reel(page, video, message) if as_reel
                         else graph.video(page, video, message.splitlines()[0], message))
        else:
            kind = "post"
            with TemporaryDirectory(prefix="facebook-photos-") as temp:
                photos = []
                for path in prepared_pictures:
                    jpeg = Path(temp)/f"prepared-{len(photos)}.jpg"
                    with Image.open(path) as image:
                        picture = ImageOps.exif_transpose(image).convert("RGB")
                        picture.thumbnail((2048, 2048))
                        picture.save(jpeg, quality=90)
                    photos.append(jpeg)
                photos.extend(mobile_facebook._picture(key, temp, owner) for key in pictures)
                if require_pictures and not photos:
                    save("skipped", error="没有可用配图，当前图文未提交。")
                    return
                object_id = graph.post_with_photos(page, message, photos)
        remote = f"graph:{kind}:{object_id}"
        if not RECEIPT.fullmatch(remote):
            raise meta_graph.MetaError("Facebook 回执编号无效，请先核对主页。", kind="unconfirmed")
        save("submitted", remote_id=remote)
        try:
            result = _confirm(graph, remote)
        except meta_graph.MetaError:
            return
        if result:
            save(remote_id=remote, **result)
    except meta_graph.MetaError as exc:
        state = {"cancelled": "skipped", "unconfirmed": "unconfirmed", "rate": "rate_limited",
                 "token": "auth_required", "permission": "auth_required"}.get(exc.kind, "failed")
        save(state, remote_id=remote if state == "unconfirmed" else "", error=str(exc), error_code=state)
    except (OSError, ValueError, TypeError, sqlite3.Error, ledger.api.ApiError):
        save("unconfirmed", remote_id=remote, error="Facebook 结果待核对，请先检查主页。", error_code="unconfirmed")

