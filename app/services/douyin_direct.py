"""Personal Douyin account binding and publication."""

from contextlib import closing
from dataclasses import dataclass, field
import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time
from urllib.parse import urlencode, urlsplit

import httpx

from app import paths


WORKSPACES = {"th": "泰国中文社", "vn": "越南中文社"}
SCOPE = "video.create.bind"
ORIGIN = "https://open.douyin.com"
BASE = ORIGIN + "/api/douyin/v1/video"
CAPTION_LIMIT = 1000


def caption_length(text):
    return len(text.encode("utf-16-le")) // 2


def suggested_caption(workspace, title, sources):
    title = title.strip()
    tag = "#" + WORKSPACES[workspace]
    title = title.removesuffix(tag).strip()
    if not title:
        return ""
    if caption_length(title) > CAPTION_LIMIT:
        return title
    description = ""
    for source in sources:
        if not isinstance(source, str):
            continue
        source = source.strip().removesuffix(tag).strip()
        if not source or source == title:
            continue
        lead = source
        if caption_length(lead) > 250:
            sentences = [sentence.strip() for sentence in re.split(r"(?<=[。！？!?])\s*|\n+", source)
                         if sentence.strip()]
            lead = "\n".join(sentences[:2])
            if caption_length(lead) > 250 and sentences:
                lead = sentences[0]
        if lead and caption_length(f"{title}\n\n{lead}\n\n{tag}") <= CAPTION_LIMIT and caption_length(lead) <= 250:
            description = lead
            break
    caption = "\n\n".join(part for part in (title, description, tag) if part)
    return caption if caption_length(caption) <= CAPTION_LIMIT else title


@dataclass(frozen=True)
class Binding:
    workspace: str
    account_name: str
    open_id: str
    access_token: str = field(repr=False)

    @property
    def channel(self):
        identity = hashlib.sha256(self.open_id.encode()).hexdigest()
        return f"douyin:{self.workspace}:{identity}"


class PlatformError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(f"抖音拒绝了请求（{code}）。")


def oauth_config(workspace):
    if workspace not in WORKSPACES:
        return None
    prefix = f"KPOS_{workspace.upper()}_DOUYIN"
    key = os.environ.get(f"{prefix}_CLIENT_KEY", "").strip()
    redirect = os.environ.get(f"{prefix}_REDIRECT_URI", "").strip()
    direct = os.environ.get(f"{prefix}_DIRECT_SCOPE") == "1"
    url = urlsplit(redirect)
    if not key or url.scheme != "https" or not url.hostname or url.username or url.query or url.fragment:
        return None
    try:
        secret = Path(os.environ[f"{prefix}_CLIENT_SECRET_FILE"]).read_text(encoding="utf-8").strip()
    except (OSError, KeyError):
        return None
    return (key, secret, redirect, direct) if secret else None


def _db():
    root = paths.runtime_root() / "private" / "douyin"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    filename = root / "accounts.sqlite3"
    os.close(os.open(filename, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600))
    db = sqlite3.connect(filename, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS authorizations(
        workspace TEXT, employee TEXT, state_hash TEXT UNIQUE, browser_hash TEXT, expires REAL, claimed INTEGER,
        PRIMARY KEY (workspace, employee))""")
    db.execute("""CREATE TABLE IF NOT EXISTS app_launches(
        workspace TEXT, employee TEXT, ticket_hash TEXT UNIQUE, expires REAL,
        PRIMARY KEY (workspace, employee))""")
    db.execute("""CREATE TABLE IF NOT EXISTS accounts(
        workspace TEXT, employee TEXT, client_key TEXT, account_name TEXT, open_id TEXT, scope TEXT,
        access_token TEXT, expires_at REAL, refresh_token TEXT, refresh_expires REAL,
        PRIMARY KEY (workspace, employee))""")
    return db


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def issue_app_launch(workspace, employee):
    ticket = secrets.token_urlsafe(32)
    now = time.time()
    with closing(_db()) as db, db:
        db.execute("DELETE FROM app_launches WHERE expires<=?", (now,))
        db.execute("INSERT OR REPLACE INTO app_launches VALUES(?,?,?,?)",
                   (workspace, employee, _digest(ticket), now + 120))
    return ticket


def claim_app_launch(workspace, ticket):
    if not ticket or len(ticket) > 128:
        return None
    with closing(_db()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT employee FROM app_launches WHERE workspace=? AND ticket_hash=? AND expires>?",
                         (workspace, _digest(ticket), time.time())).fetchone()
        if row is None:
            return None
        db.execute("DELETE FROM app_launches WHERE ticket_hash=?", (_digest(ticket),))
        return row["employee"]


def start_binding(workspace, employee, config):
    key, _, redirect, direct = config
    state, browser = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    now = time.time()
    with closing(_db()) as db, db:
        db.execute("DELETE FROM authorizations WHERE expires<=?", (now,))
        db.execute("INSERT OR REPLACE INTO authorizations VALUES(?,?,?,?,?,0)",
                   (workspace, employee, _digest(state), _digest(browser), now + 600))
    query = {"client_key": key, "response_type": "code", "state": state, "redirect_uri": redirect, "scope": "user_info"}
    if direct:
        query["optionalScope"] = SCOPE + ",1"
    return ORIGIN + "/platform/oauth/connect/?" + urlencode(query), browser


def claim_binding(workspace, state, browser):
    if not state or not browser or len(state) > 128 or len(browser) > 128:
        return None
    with closing(_db()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""SELECT * FROM authorizations WHERE workspace=? AND state_hash=? AND claimed=0 AND expires>?""",
                         (workspace, _digest(state), time.time())).fetchone()
        if not row or not hmac.compare_digest(row["browser_hash"], _digest(browser)):
            return None
        db.execute("UPDATE authorizations SET claimed=1 WHERE state_hash=?", (_digest(state),))
        return row["employee"]


def _oauth_data(response):
    response.raise_for_status()
    result = response.json()["data"]
    if code := result.get("error_code"):
        raise PlatformError(int(code))
    return result


def _tokens(data):
    scopes = " ".join(data["scope"].replace(",", " ").split())
    now = time.time()
    return (scopes, data["access_token"], now + int(data["expires_in"]), data.get("refresh_token") or "",
            now + int(data.get("refresh_expires_in") or 0))


def finish_binding(workspace, employee, state, config, code):
    key, secret, _, _ = config
    with httpx.Client(timeout=10) as client:
        grant = _oauth_data(client.post(ORIGIN + "/oauth/access_token/", data={
            "client_key": key, "client_secret": secret, "code": code, "grant_type": "authorization_code",
        }))
        tokens = _tokens(grant)
        open_id = grant["open_id"]
        if not open_id or not tokens[1]:
            raise ValueError("授权回执缺少账号或凭证。")
        profile = _oauth_data(client.post(ORIGIN + "/oauth/userinfo/", json={
            "open_id": open_id, "access_token": tokens[1],
        }))
        name = profile["nickname"].strip()
        if not name or profile.get("open_id", open_id) != open_id:
            raise ValueError("抖音未确认授权账号身份。")
    with closing(_db()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        consumed = db.execute("""DELETE FROM authorizations
            WHERE workspace=? AND employee=? AND state_hash=? AND claimed=1 AND expires>?""",
                              (workspace, employee, _digest(state), time.time())).rowcount
        if not consumed:
            raise ValueError("授权已过期或被更新，请重新绑定。")
        db.execute("INSERT OR REPLACE INTO accounts VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (workspace, employee, key, name, open_id, *tokens))


def _account(db, workspace, employee, key):
    return db.execute("SELECT * FROM accounts WHERE workspace=? AND employee=? AND client_key=?",
                      (workspace, employee, key)).fetchone()


def personal_status(workspace, employee):
    config = oauth_config(workspace)
    if not config:
        return {"configured": False, "account_name": None, "can_publish": False}
    with closing(_db()) as db:
        row = _account(db, workspace, employee, config[0])
    return {"configured": True, "account_name": row["account_name"] if row else None,
            "can_publish": bool(config[3] and row and SCOPE in row["scope"].split()
                                and max(row["expires_at"], row["refresh_expires"]) > time.time())}


def binding(workspace, employee):
    config = oauth_config(workspace)
    if not config or not config[3]:
        return None
    key = config[0]
    with closing(_db()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = _account(db, workspace, employee, key)
        if not row or SCOPE not in row["scope"].split():
            return None
        access_token = row["access_token"]
        if row["expires_at"] <= time.time():
            if not row["refresh_token"] or row["refresh_expires"] <= time.time():
                return None
            try:
                with httpx.Client(timeout=6) as client:
                    grant = _oauth_data(client.post(ORIGIN + "/oauth/refresh_token/", data={
                        "client_key": key, "refresh_token": row["refresh_token"], "grant_type": "refresh_token",
                    }))
                tokens = _tokens(grant)
                if grant["open_id"] != row["open_id"] or SCOPE not in tokens[0].split() or not tokens[1]:
                    return None
            except (httpx.HTTPError, PlatformError, ValueError, TypeError, KeyError):
                return None
            db.execute("""UPDATE accounts SET scope=?,access_token=?,expires_at=?,refresh_token=?,refresh_expires=?
                WHERE workspace=? AND employee=? AND client_key=?""", (*tokens, workspace, employee, key))
            access_token = tokens[1]
    return Binding(workspace, row["account_name"], row["open_id"], access_token)


def remove_binding(workspace, employee):
    with closing(_db()) as db, db:
        db.execute("DELETE FROM accounts WHERE workspace=? AND employee=?", (workspace, employee))
        db.execute("DELETE FROM authorizations WHERE workspace=? AND employee=?", (workspace, employee))
        db.execute("DELETE FROM app_launches WHERE workspace=? AND employee=?", (workspace, employee))


def _request(client, account, endpoint, **kwargs):
    response = client.post(f"{BASE}/{endpoint}/", params={"open_id": account.open_id},
                           headers={"access-token": account.access_token}, **kwargs)
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data") or {}
    code = data.get("error_code") or (payload.get("extra") or {}).get("error_code")
    if code:
        raise PlatformError(int(code))
    return data


def upload(client, account, video):
    with video.open("rb") as stream:
        result = _request(client, account, "upload_video",
                          files={"video": ("video.mp4", stream, "video/mp4")})
    video_id = ((result.get("video") or {}).get("video_id") or result.get("video_id"))
    if not isinstance(video_id, str) or not video_id:
        raise ValueError("Douyin did not acknowledge the upload")
    return video_id


def create_video(client, account, video_id, caption):
    result = _request(client, account, "create_video", json={
        "video_id": video_id,
        "text": caption,
        "private_status": 0,
    })
    item_id = result.get("item_id")
    if not isinstance(item_id, str) or not item_id:
        raise ValueError("Douyin did not return a post identifier")
    return item_id


def client():
    return httpx.Client(timeout=httpx.Timeout(180, connect=8))
