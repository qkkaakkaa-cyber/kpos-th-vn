"""Meta Graph API for one authorised Facebook Page: publish to it, and read Pages' public posts.

Nothing here runs unless configuration turns it on. Tokens are read from files on the
server and never returned, logged or put in an error message.

    KPOS_META_PUBLISH=1                publishing switch (off unless exactly "1")
    KPOS_META_PAGE_ID=…                the 泰国中文社 Page; the only Page this code will post to
    KPOS_META_PAGE_NAME=泰国中文社       shown to the editor before confirming
    KPOS_META_PAGE_TOKEN_FILE=…        file holding that Page's access token (mode 600)
    KPOS_META_READ=1                   reading switch for the News Brain collector
    KPOS_META_READ_TOKEN_FILE=…        token allowed to read the monitored Pages
    KPOS_META_PAGE_URL=…               our Page's link, for the collector's self-test
    KPOS_META_APP_ID=…                 the Meta app (not secret). Never the same number as the Page id
    KPOS_META_GRAPH_VERSION=v27.0
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re


GRAPH = "https://graph.facebook.com"
UPLOAD = "https://rupload.facebook.com"
REEL_SECONDS = (3, 90)                    # Reels Publishing API limits
RATE_CODES = {4, 17, 32, 613, 80001}      # app, user, Page and custom rate limits
TOKEN_CODES = {102, 190}


class MetaError(Exception):
    """A Graph API failure, safe to store and show: no token, no raw response."""

    def __init__(self, message, *, code=0, retry=False, kind="error"):
        super().__init__(message)
        self.code, self.retry, self.kind = code, retry, kind


def reel_uses_ai_disclosure(video):
    """Only a verified original-audio export of the exact file has cleared disclosure."""
    path = Path(video)
    if os.environ.get("KPOS_WORKSPACE") != "th" or path.name != "final-1.mp4" or path.is_symlink():
        return True
    try:
        marker = path.with_name("work.json")
        if marker.is_symlink():
            return True
        record = json.loads(marker.read_text(encoding="utf-8"))
        verified = record.get("verified_original_reel_sha256") if isinstance(record, dict) else None
        if not isinstance(verified, str) or not re.fullmatch(r"[a-f0-9]{64}", verified):
            return True
        with path.open("rb") as handle:
            return hashlib.file_digest(handle, "sha256").hexdigest() != verified
    except (OSError, ValueError):
        return True


def version():
    value = os.environ.get("KPOS_META_GRAPH_VERSION", "v27.0").strip()
    return value if re.fullmatch(r"v\d{1,3}\.\d", value) else "v27.0"


def app_id():
    value = os.environ.get("KPOS_META_APP_ID", "").strip()
    return value if value.isdigit() else ""


def own_page():
    value = os.environ.get("KPOS_META_PAGE_ID", "").strip()
    return value if value.isdigit() and value != app_id() else ""


def _token(variable):
    path = os.environ.get(variable, "").strip()
    try:
        value = Path(path).read_text(encoding="utf-8").strip() if path else ""
    except OSError:
        return ""
    return value if re.fullmatch(r"[A-Za-z0-9_\-|.]{20,600}", value) else ""


def publish_config():
    """{"page_id", "page_name"} when publishing is switched on and fully configured, else None."""
    page = os.environ.get("KPOS_META_PAGE_ID", "").strip()
    if os.environ.get("KPOS_META_PUBLISH") != "1" or not page.isdigit() or not _token("KPOS_META_PAGE_TOKEN_FILE"):
        return None
    if page == app_id():
        return None                                   # an App ID was entered where the Page ID belongs
    return {"page_id": page, "page_name": os.environ.get("KPOS_META_PAGE_NAME", "").strip() or "Facebook 主页"}


def read_enabled():
    return os.environ.get("KPOS_META_READ") == "1" and bool(_token("KPOS_META_READ_TOKEN_FILE"))


def _scrub(text, *secrets):
    text = str(text or "")
    for secret in secrets:
        if secret:
            text = text.replace(secret, "…")
    return re.sub(r"(access_token=|OAuth )[^&\s\"']+", r"\1…", text)[:300]


def _requests(method, url, *, params=None, data=None, headers=None, files=None, body=None, timeout=60):
    import requests

    response = requests.request(method, url, params=params, data=body if body is not None else data,
                                headers=headers, files=files, timeout=timeout)
    try:
        return response.status_code, response.json()
    except ValueError:
        return response.status_code, {}


class Graph:
    """One token, one transport. `transport` is replaced by a fake in tests."""

    def __init__(self, token, transport=None):
        self._token, self._send = token, transport or _requests
        self.before_submit = None

    def call(self, method, url, **options):
        try:
            status, payload = self._send(method, url, **options)
        except MetaError:
            raise
        except Exception as exc:                       # network trouble: nothing was confirmed
            del exc                                     # may quote the request, token included
            raise MetaError("连不上 Facebook，请稍后再试。", retry=True, kind="network") from None
        error = payload.get("error") if isinstance(payload, dict) else None
        if error or status >= 400:
            error = error if isinstance(error, dict) else {}
            code = int(error.get("code") or 0)
            if code in TOKEN_CODES:
                raise MetaError("Facebook 授权已失效，需要管理员重新授权主页。", code=code, kind="token")
            if code in RATE_CODES:
                raise MetaError("Facebook 暂时限制了请求频率，请过一会儿再试。", code=code, retry=True, kind="rate")
            if 2069032 in (code, int(error.get("error_subcode") or 0)):
                # Seen when a user token reads /{page}/posts: that edge wants the Page's own token.
                raise MetaError("读取主页帖子需要该主页的 Page token。", code=2069032, kind="permission")
            if code in {10, 200, 283} or status == 403:
                raise MetaError("这个 Facebook 应用还没有所需权限。", code=code, kind="permission")
            detail = _scrub(error.get("error_user_msg") or error.get("message") or f"HTTP {status}", self._token)
            raise MetaError(f"Facebook 没有接受这次请求：{detail}", code=code, retry=status >= 500)
        return payload if isinstance(payload, dict) else {}

    def get(self, path, **params):
        return self.call("GET", f"{GRAPH}/{version()}/{path}", params={**params, "access_token": self._token})

    def post(self, path, files=None, **data):
        return self.call("POST", f"{GRAPH}/{version()}/{path}", data={**data, "access_token": self._token}, files=files)

    # ------------------------------------------------------------ publishing

    def _final(self, path, files=None, **data):
        """The request that makes a post public. If the line drops here, the post may or may not exist."""
        if self.before_submit is not None and not self.before_submit():
            raise MetaError("发布条件已变化，此任务尚未提交。", kind="cancelled")
        try:
            return self.post(path, files=files, **data)
        except MetaError as exc:
            if exc.kind == "network" or (exc.retry and exc.kind == "error"):
                raise MetaError("Facebook 没有确认发布。请先到主页核对，再决定是否重发。", kind="unconfirmed") from None
            raise

    def reel(self, page, video, description, *, ai_generated=None):
        """Upload and publish a Reel. Returns the video id."""
        if ai_generated is None:
            ai_generated = reel_uses_ai_disclosure(video)
        started = self.post(f"{page}/video_reels", upload_phase="start")
        video_id = str(started.get("video_id") or "")
        if not video_id.isdigit():
            raise MetaError("Facebook 没有返回上传编号。", retry=True)
        # Upload to the address Facebook returned, as long as it is Facebook's upload host.
        target = str(started.get("upload_url") or "")
        if not target.startswith(UPLOAD + "/"):
            target = f"{UPLOAD}/video-upload/{version()}/{video_id}"
        size = os.path.getsize(video)
        with open(video, "rb") as stream:
            done = self.call("POST", target, body=stream, timeout=900,
                             headers={"Authorization": f"OAuth {self._token}", "offset": "0", "file_size": str(size),
                                      "Content-Type": "application/octet-stream"})
        if not done.get("success"):
            raise MetaError("视频没有传完，请重试。", retry=True)
        finished = self._final(f"{page}/video_reels", upload_phase="finish", video_id=video_id, video_state="PUBLISHED",
                               description=description, is_ai_generated="true" if ai_generated else "false")
        if not finished.get("success"):
            raise MetaError("Facebook 没有确认发布。请先到主页核对，再决定是否重发。", kind="unconfirmed")
        return video_id

    def reel_state(self, video_id):
        """("published" | "processing" | "error", detail) from the video's status. Finishing is not yet published."""
        status = self.get(video_id, fields="status").get("status")
        status = status if isinstance(status, dict) else {}
        publishing = status.get("publishing_phase") if isinstance(status.get("publishing_phase"), dict) else {}
        processing = status.get("processing_phase") if isinstance(status.get("processing_phase"), dict) else {}
        if publishing.get("publish_status") == "published" or (
                publishing.get("status") == "complete" and status.get("video_status") == "ready"):
            return "published", ""
        problems = [phase.get("error") or phase.get("errors") for phase in (publishing, processing,
                    status.get("uploading_phase") or {}) if isinstance(phase, dict)]
        if (status.get("video_status") in ("error", "upload_failed", "expired") or publishing.get("publish_status") == "error"
                or publishing.get("status") == "error" or processing.get("status") == "error"):
            detail = next((item for item in problems if item), "")
            if isinstance(detail, (dict, list)):
                detail = json.dumps(detail, ensure_ascii=False)
            return "error", _scrub(detail, self._token)
        return "processing", ""

    def managed_page(self, page):
        """What the token may do on the Page, from GET /me/accounts: {"name", "tasks"} or None if it is not listed."""
        after = ""
        for _ in range(10):
            params = {"fields": "id,name,tasks", "limit": "100", **({"after": after} if after else {})}
            data = self.get("me/accounts", **params)
            for item in data.get("data") or []:
                if isinstance(item, dict) and str(item.get("id")) == str(page):
                    return {"name": str(item.get("name") or ""), "tasks": [str(task) for task in item.get("tasks") or []]}
            after = ((data.get("paging") or {}).get("cursors") or {}).get("after") or ""
            if not after:
                break
        return None

    def video(self, page, video, title, description):
        """Publish an ordinary Page video (longer than a Reel allows). Returns the video id."""
        with open(video, "rb") as stream:
            done = self._final(f"{page}/videos", files={"source": ("video.mp4", stream, "video/mp4")},
                               title=title[:250], description=description)
        if not str(done.get("id") or "").isdigit():
            raise MetaError("Facebook 没有确认发布。请先到主页核对，再决定是否重发。", kind="unconfirmed")
        return str(done["id"])

    def post_with_photos(self, page, message, photos=(), link=""):
        """A Page post with text and, when given, pictures (uploaded unpublished, then attached). Returns the post id."""
        attached = []
        for index, photo in enumerate(photos[:10]):
            with open(photo, "rb") as stream:
                made = self.post(f"{page}/photos", files={"source": (f"photo-{index}.jpg", stream, "image/jpeg")},
                                 published="false")
            if not made.get("id"):
                raise MetaError("有一张图片没有传上去，请重试。", retry=True)
            attached.append(str(made["id"]))
        fields = {"message": message}
        if link and not attached:
            fields["link"] = link
        for index, photo_id in enumerate(attached):
            fields[f"attached_media[{index}]"] = json.dumps({"media_fbid": photo_id})
        done = self._final(f"{page}/feed", **fields)
        if not done.get("id"):
            raise MetaError("Facebook 没有确认发布。请先到主页核对，再决定是否重发。", kind="unconfirmed")
        return str(done["id"])

    def permalink(self, object_id):
        try:
            return str(self.get(object_id, fields="permalink_url").get("permalink_url") or "")
        except MetaError:
            return ""

    # ------------------------------------------------------------ reading

    def page_identity(self, name):
        found = self.get(name, fields="id,name")
        return (str(found.get("id") or ""), str(found.get("name") or ""))

    def page_posts(self, page, since=None, limit=25):
        """Recent published posts of one Page, newest first, as the API returns them."""
        params = {"fields": "id,message,created_time,permalink_url,is_published,"
                            "attachments{type,title,url,unshimmed_url}", "limit": str(limit)}
        if since:
            params["since"] = str(int(since))
        rows = self.get(f"{page}/posts", **params).get("data")
        return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def publisher(transport=None):
    return Graph(_token("KPOS_META_PAGE_TOKEN_FILE"), transport)


def reader(transport=None):
    return Graph(_token("KPOS_META_READ_TOKEN_FILE"), transport)


def check():
    """Verify the publishing setup against Meta without posting. Prints no token."""
    config = publish_config()
    if not config:
        mixed = app_id() and os.environ.get("KPOS_META_PAGE_ID", "").strip() == app_id()
        return {"ok": False, "reason": "KPOS_META_PAGE_ID 填的是 App ID，不是主页 ID。" if mixed else
                "发布未开通：需要 KPOS_META_PUBLISH=1、KPOS_META_PAGE_ID 和 Page token 文件。"}
    graph = publisher()
    try:
        if app_id():                                      # the token must come from our own Meta app
            issued = str(graph.get("app", fields="id").get("id") or "")
            if issued != app_id():
                return {"ok": False, "reason": "这个 token 不是由配置的 Meta 应用签发的。"}
        page = graph.managed_page(config["page_id"])
        listed = page is not None
        if page is None:
            # /me/accounts can come back empty (seen with this app). Then ask the Page itself: a Page token
            # answers GET /me as that Page, and no other token does.
            found, name = graph.page_identity("me")
            page = {"name": name, "tasks": []} if found == config["page_id"] else None
    except MetaError as exc:
        return {"ok": False, "reason": str(exc)}
    if page is None:
        return {"ok": False, "reason": "这个 token 不属于配置的主页。"}
    can_post = "CREATE_CONTENT" in page["tasks"] or not listed
    reason = "" if can_post else "这个授权没有发布内容（CREATE_CONTENT）的权限。"
    if not listed:
        reason = "token 属于这个主页，但 /me/accounts 没有列出它，发布权限无法在这里核实；以第一次真实发布的结果为准。"
    return {"ok": can_post, "page_id": config["page_id"], "page_name": page["name"], "tasks": page["tasks"],
            "tasks_verified": listed, "graph_version": version(), "reason": reason}


if __name__ == "__main__":
    print(json.dumps(check(), ensure_ascii=False, indent=1))
