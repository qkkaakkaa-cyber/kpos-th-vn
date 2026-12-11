"""Bounded public TikTok account polling and durable KPOS material downloads.

No model calls, browser cookies or signed URLs are stored. The public creator
embed is a best-effort recent window, not an exhaustive account history API.
Run with ``python -m app.services.tiktok_monitor`` from the Thai workspace.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import time
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

from app import paths
from app.services.news_military import SOURCE as MILITARY_SOURCE

PROFILE = re.compile(r"/@([A-Za-z0-9_][A-Za-z0-9_.]{0,23})/?")
VIDEO_ID = re.compile(r"[0-9]{15,23}")
INTERVAL = 300
MILITARY_INTERVAL = 30 * 60
ONSITE_SOURCE = "thairath_news"
SCREENED_SOURCE = "pugydgf_366"
ONSITE_INTERVAL = 120
KEEP = 3 * 86400
MAX_BYTES = 150 * 1024 * 1024
QUOTA = 3 * 1024 * 1024 * 1024


def account(value):
    try:
        p = urlsplit(value)
        match = PROFILE.fullmatch(p.path)
        if (p.scheme != "https" or p.netloc.lower() not in {"www.tiktok.com", "tiktok.com"}
                or not match or re.search(r"[\\\x00-\x20]", value)):
            raise ValueError()
        return match[1].lower()
    except (TypeError, ValueError):
        raise ValueError("请填写 TikTok 账号主页链接。") from None


def profile_url(handle):
    return "https://www.tiktok.com/@" + handle


class MonitorError(ValueError):
    pass


class _State(HTMLParser):
    def __init__(self):
        super().__init__()
        self.reading = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.reading = dict(attrs).get("id") == "__FRONTITY_CONNECT_STATE__"

    def handle_data(self, data):
        if self.reading:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == "script":
            self.reading = False


def parse_profile(html, handle):
    parser = _State()
    parser.feed(html)
    try:
        state = json.loads("".join(parser.parts))
        pages = state["source"]["data"]
        page = pages.get("/embed/@" + handle) or pages.get("/embed/@" + handle + "/")
        info = page["userInfo"]
        if (not page.get("isReady") or info.get("code") != 200
                or info.get("uniqueId", "").lower() != handle or info.get("privateAccount")):
            raise ValueError()
        videos = page["videoList"]
        if not isinstance(videos, list):
            raise ValueError()
        result = {}
        for video in videos:
            vid = str(video.get("id", ""))
            if (not VIDEO_ID.fullmatch(vid) or video.get("privateItem")
                    or video.get("authorUniqueId", "").lower() != handle):
                continue
            # TikTok IDs carry a creation timestamp. Sort by this, not pinned order.
            published = int(vid) >> 32
            if not 1451606400 <= published <= time.time() + 86400:
                continue
            result[vid] = {"id": vid, "handle": handle, "published": published,
                           "url": profile_url(handle) + "/video/" + vid,
                           "description": str(video.get("desc") or "")[:32000],
                           "play_url": video.get("playAddr") or "",
                           "width": video.get("width"), "height": video.get("height")}
        if videos and not result:
            raise ValueError()
        return sorted(result.values(), key=lambda v: int(v["id"]), reverse=True)
    except (KeyError, TypeError, ValueError, AttributeError):
        raise MonitorError("TikTok 暂未返回可核实的视频列表，已保留上次记录。") from None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _allowed(url, media=False):
    try:
        p = urlsplit(url)
        host = (p.hostname or "").lower()
        return (p.scheme == "https" and p.netloc.lower() == host
                and not re.search(r"[\\\x00-\x20]", url)
                and (host == "www.tiktok.com" if not media else
                     (host == "vx-bdp.tiktokv.com" and p.path.startswith("/video/tos/")
                      or any(host.endswith("." + domain) for domain in
                             ("tiktokcdn.com", "tiktokcdn-us.com", "tiktokcdn-eu.com", "byteoversea.com")))))
    except (TypeError, ValueError):
        return False


def _read(url, limit, *, target=None, media=False, timeout=30):
    from urllib.error import HTTPError, URLError
    deadline = time.monotonic() + timeout
    opener = build_opener(_NoRedirect)
    for _ in range(4):
        if not _allowed(url, media):
            raise MonitorError("TikTok 返回的视频地址无效。")
        try:
            response = opener.open(Request(url, headers={"User-Agent": "Mozilla/5.0",
                                    "Accept-Encoding": "identity"}), timeout=min(20, timeout))
        except HTTPError as exc:
            if exc.code in {301, 302, 303, 307, 308}:
                url = urljoin(url, exc.headers.get("Location", ""))
                continue
            raise MonitorError("TikTok 暂时限制访问，稍后会有限重试。") from None
        except (URLError, OSError):
            raise MonitorError("TikTok 连接暂时失败，稍后会有限重试。") from None
        with response:
            if response.status != 200:
                raise MonitorError("TikTok 未返回完整内容。")
            mime = response.headers.get("Content-Type", "").lower()
            if media and any(x in mime for x in ("text/", "json", "image/")):
                raise MonitorError("TikTok 未返回有效的视频文件。")
            expected = response.headers.get("Content-Length", "")
            expected = int(expected) if expected.isdecimal() else None
            if expected is not None and expected > limit:
                raise MonitorError("视频超过下载大小上限。")
            size, body = 0, bytearray()
            while True:
                block = response.read(65536)
                if not block:
                    break
                size += len(block)
                if size > limit or time.monotonic() > deadline:
                    raise MonitorError("下载超时或文件过大，已停止本次下载。")
                if target is None:
                    body.extend(block)
                else:
                    target.write(block)
            if expected is not None and size != expected:
                raise MonitorError("视频下载不完整，已保留失败记录。")
            return bytes(body)
    raise MonitorError("TikTok 地址跳转异常。")


def discover(handle):
    html = _read("https://www.tiktok.com/embed/@" + handle, 4 * 1024 * 1024)
    return parse_profile(html.decode("utf-8", "replace"), handle)


def download(video, folder):
    """The media URL comes only from the matching author's fresh public embed."""
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    partial, target = folder / "media.mp4.part", folder / "media.mp4"
    try:
        with partial.open("wb") as output:
            _read(video["play_url"], MAX_BYTES, target=output, media=True, timeout=120)
        with partial.open("rb") as data:
            if partial.stat().st_size < 1000 or b"ftyp" not in data.read(64):
                raise MonitorError("返回内容不是有效的 MP4 视频。")
        from app.utils import utils
        ffmpeg = utils.get_ffmpeg_binary()
        probe = shutil.which("ffprobe") or str(Path(ffmpeg).with_name("ffprobe"))
        r = subprocess.run([probe, "-v", "error", "-show_entries",
                            "stream=codec_type,width,height:format=duration", "-of", "json", str(partial)],
                           capture_output=True, text=True, check=True, timeout=30)
        metadata = json.loads(r.stdout)
        stream = next(s for s in metadata["streams"] if s.get("codec_type") == "video")
        duration = float(metadata["format"]["duration"])
        if not 0 < duration <= 3600 or min(stream["width"], stream["height"]) <= 0:
            raise MonitorError("视频时长或画面信息无效。")
        # A valid container can still contain truncated tracks. Decode all frames/audio.
        subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-xerror", "-i", str(partial),
                        "-map", "0:v:0", "-map", "0:a:0?", "-f", "null", "-"],
                       capture_output=True, check=True, timeout=180)
        partial.replace(target)
        target.chmod(0o600)
        return {"bytes": target.stat().st_size, "duration": duration,
                "has_audio": any(s.get("codec_type") == "audio" for s in metadata["streams"])}
    except MonitorError:
        raise
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, StopIteration):
        raise MonitorError("视频未通过完整播放检查，已保留失败记录。") from None
    finally:
        partial.unlink(missing_ok=True)


class Store:
    def __init__(self, root=None):
        self.root = Path(root or paths.runtime_root() / "storage" / "tiktok-monitor")
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.database = self.root / "monitor.sqlite3"
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sources (
                    handle TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 1,
                    started REAL NOT NULL DEFAULT 0,
                    initialized INTEGER NOT NULL DEFAULT 0, next_poll REAL NOT NULL DEFAULT 0,
                    last_checked REAL, last_success REAL, error TEXT NOT NULL DEFAULT '',
                    warning TEXT NOT NULL DEFAULT '', failures INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS items (
                    id TEXT PRIMARY KEY, handle TEXT NOT NULL, url TEXT NOT NULL,
                    description TEXT NOT NULL, published REAL NOT NULL, discovered REAL NOT NULL,
                    state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                    next_attempt REAL NOT NULL DEFAULT 0, completed REAL,
                    bytes INTEGER, duration REAL, has_audio INTEGER, error TEXT NOT NULL DEFAULT '');
            """)
        self.database.chmod(0o600)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.database, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def register(self, url):
        handle = account(url)
        with self.db() as db:
            if db.execute("SELECT COUNT(*) FROM sources").fetchone()[0] >= 10 and not db.execute(
                    "SELECT 1 FROM sources WHERE handle=?", (handle,)).fetchone():
                raise ValueError("最多监测 10 个账号。")
            db.execute("INSERT OR IGNORE INTO sources(handle,started) VALUES (?,?)", (handle, time.time()))
        return handle

    def file(self, vid):
        if not isinstance(vid, str) or not VIDEO_ID.fullmatch(vid):
            raise ValueError("素材不存在。")
        return self.root / "files" / vid / "media.mp4"

    def status(self):
        with self.db() as db:
            sources = [dict(r) for r in db.execute("SELECT * FROM sources ORDER BY handle")]
            items = [dict(r) for r in db.execute("SELECT * FROM items WHERE state!='baseline' ORDER BY published DESC LIMIT 100")]
        for item in items:
            item["description"] = item["description"][:500]
            item["available"] = (item["state"] == "ready" and (item["completed"] or 0) + KEEP > time.time()
                                 and self.file(item["id"]).is_file())
        return {"sources": sources, "items": items, "interval_seconds": INTERVAL, "keep_days": 3}

    def cleanup(self, now):
        with self.db() as db:
            expired = list(db.execute("SELECT id FROM items WHERE (state='ready' AND completed<?) OR (state IN ('queued','failed') AND discovered<?)", (now - KEEP, now - KEEP)))
            for row in expired:
                shutil.rmtree(self.file(row["id"]).parent, ignore_errors=True)
                db.execute("UPDATE items SET state='expired' WHERE id=?", (row["id"],))
            db.execute("UPDATE items SET state='expired' WHERE state IN ('queued','failed') AND discovered<?", (now - KEEP,))
        return sum(p.stat().st_size for p in (self.root / "files").glob("*/media.mp4"))

    def poll(self, *, fetch=discover, save=download, now=None):
        now = time.time() if now is None else now
        with (self.root / "worker.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return {"busy": True}
            usage = self.cleanup(now)
            with self.db() as db:
                # A crash may leave a claim, but a completed atomic media file is reused.
                db.execute("UPDATE items SET state='queued' WHERE state='running'")
                sources = [dict(r) for r in db.execute("SELECT * FROM sources WHERE enabled=1 AND next_poll<=? ORDER BY handle", (now,))]
            completed, found, attempted = [], 0, 0
            deadline = time.monotonic() + 240
            for source in sources:
                handle = source["handle"]
                try:
                    videos = fetch(handle)
                    with self.db() as db:
                        known = {r[0] for r in db.execute("SELECT id FROM items WHERE handle=?", (handle,))}
                        warning = ("本次近期列表与上次没有重叠，期间可能有遗漏，请核对原账号。"
                                   if source["initialized"] and known and videos and not known.intersection(v["id"] for v in videos) else "")
                        for i, v in enumerate(videos):
                            # Establish a baseline for pinned/history items; bootstrap latest only.
                            if handle in (ONSITE_SOURCE, SCREENED_SOURCE):
                                state = "queued" if v["published"] >= source["started"] else "baseline"
                            else:
                                fresh = source["initialized"] and v["published"] >= source["started"] - INTERVAL
                                bootstrap = not source["initialized"] and i == 0 and v["published"] > now - 86400
                                state = "queued" if fresh or bootstrap else "baseline"
                            width, height = v.get("width"), v.get("height")
                            if (handle == ONSITE_SOURCE and state == "queued" and type(width) is int
                                    and type(height) is int and width >= height > 0):
                                state = "baseline"
                            if handle == SCREENED_SOURCE and not v["play_url"] and width == height == 0:
                                state = "baseline"
                            cur = db.execute("INSERT OR IGNORE INTO items(id,handle,url,description,published,discovered,state) VALUES (?,?,?,?,?,?,?)",
                                             (v["id"], handle, v["url"], v["description"], v["published"], now, state))
                            found += cur.rowcount if state == "queued" else 0
                        interval = {MILITARY_SOURCE: MILITARY_INTERVAL, ONSITE_SOURCE: ONSITE_INTERVAL}.get(handle, INTERVAL)
                        db.execute("UPDATE sources SET initialized=1,last_checked=?,last_success=?,next_poll=?,failures=0,error='',warning=? WHERE handle=?",
                                   (now, now, now + interval, warning, handle))
                        pending = {r["id"]: dict(r) for r in db.execute("SELECT * FROM items WHERE handle=? AND state IN ('queued','failed') AND attempts<3 AND next_attempt<=? ORDER BY published DESC LIMIT 3", (handle, now))}
                    by_id = {v["id"]: v for v in videos}
                    for vid, item in pending.items():
                        if attempted >= 3 or time.monotonic() > deadline:
                            break
                        if vid not in by_id:
                            with self.db() as db:
                                db.execute("UPDATE items SET state='failed',attempts=3,error=? WHERE id=?", ("视频已不在近期列表中，需要人工核对原帖。", vid))
                            continue
                        if usage + MAX_BYTES > QUOTA:
                            with self.db() as db:
                                db.execute("UPDATE sources SET warning=? WHERE handle=?", ("素材缓存已满，清理到期文件后继续下载。", handle))
                            break
                        with self.db() as db:
                            db.execute("UPDATE items SET state='running',attempts=attempts+1 WHERE id=?", (vid,))
                        attempted += 1
                        try:
                            folder = self.file(vid).parent
                            # Recover only a fully verified completion receipt, never a partial file.
                            receipt = folder / "complete.json"
                            if receipt.is_file() and self.file(vid).is_file():
                                result = json.loads(receipt.read_text())
                                if self.file(vid).stat().st_size != result["bytes"]:
                                    raise MonitorError("缓存文件大小不符，需要核对。")
                            else:
                                result = save(by_id[vid], folder)
                                receipt.write_text(json.dumps(result))
                            with self.db() as db:
                                db.execute("UPDATE items SET state='ready',completed=?,bytes=?,duration=?,has_audio=?,error='' WHERE id=?",
                                           (now, result["bytes"], result["duration"], result["has_audio"], vid))
                            usage += result["bytes"]
                            completed.append(vid)
                        except Exception:
                            with self.db() as db:
                                db.execute("UPDATE items SET state='failed',error=?,next_attempt=? WHERE id=?",
                                           ("下载未完成，将有限重试；原始链接已保留。", now + INTERVAL * (2 ** item["attempts"]), vid))
                except Exception:
                    with self.db() as db:
                        db.execute("UPDATE sources SET last_checked=?,next_poll=?,failures=failures+1,error=? WHERE handle=?",
                                   (now, now + min(3600, INTERVAL * 2 ** min(source["failures"], 3)),
                                    "暂时无法获取账号更新，已保留原记录并延后重试。", handle))
            return {"new_links": found, "downloaded": completed, "checked_accounts": len(sources)}


def reuse(url, folder):
    """Reuse a monitor download in the existing KPOS download/one-click flow."""
    p = urlsplit(url)
    match = re.fullmatch(r"/@([A-Za-z0-9_.]+)/video/([0-9]{15,23})/?", p.path)
    if p.scheme != "https" or p.netloc != "www.tiktok.com" or not match:
        return None
    store = Store()
    with store.db() as db:
        row = db.execute("SELECT * FROM items WHERE id=? AND handle=? AND state='ready' AND completed>?",
                         (match[2], match[1].lower(), time.time() - KEEP)).fetchone()
    if not row or not store.file(match[2]).is_file() or store.file(match[2]).stat().st_size != row["bytes"]:
        return None
    target = Path(folder) / "monitor-reused.mp4"
    shutil.copyfile(store.file(match[2]), target)
    return {"file": str(target), "platform": "tiktok", "url": url, "id": match[2],
            "title": row["description"][:200], "description": row["description"],
            "uploader": row["handle"], "duration": row["duration"], "bytes": row["bytes"],
            "upload_date": datetime.fromtimestamp(row["published"], timezone.utc).strftime("%Y%m%d"),
            "cached": True}


if __name__ == "__main__":
    if os.environ.get("KPOS_WORKSPACE") != "th":
        raise SystemExit("TikTok monitoring is enabled only in the Thai workspace.")
    print(json.dumps(Store().poll()))
