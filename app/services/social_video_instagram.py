"""Server-side fallbacks for public Instagram videos.

Only public permalinks and allowlisted media hosts are requested; no account,
browser session, phone, or desktop relay is involved.
"""
from __future__ import annotations

from datetime import datetime
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import subprocess
import time
from urllib.parse import urlencode, urljoin, urlsplit

import requests

from app.services import social_video as social

PROVIDER = "vxinstagram"
SIPUTZX = "siputzx"
_MAX_HTML = 512 * 1024
_KEY = "instagram-public-embed"
_SIPUTZX_PATH = "/api/d/sssinstagram"


class _Metadata(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.values = {}

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "meta":
            attrs = dict(attrs)
            key = attrs.get("property") or attrs.get("name")
            if key and attrs.get("content"):
                self.values.setdefault(key.lower(), attrs["content"])


def _allowed(url, *, media=False, provider=PROVIDER):
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if (parts.scheme != "https" or parts.netloc.lower() != host
                or re.search(r"[\\\x00-\x20]", url)):
            return False
        if media and any(host.endswith("." + domain) for domain in ("cdninstagram.com", "fbcdn.net")):
            return True
        if provider == SIPUTZX:
            return ((host == "media.sssinstagram.com" and parts.path == "/get") if media
                    else (host == "api.siputzx.my.id" and parts.path == _SIPUTZX_PATH))
        return host == "vxinstagram.com"
    except (TypeError, ValueError):
        return False


def _pace(key=_KEY):
    # Separate from Instagram's own cooldown: an unavailable direct connection
    # must not disable a healthy independent resolver (or vice versa).
    with social._state() as state:
        if float(state.get("cooldown:" + key, 0)) > time.time():
            raise social.SocialVideoError("备用下载通道暂时繁忙，请稍后重试。", "rate_limited")
        wait = max(0.0, float(state.get("last:" + key, 0)) + social.GAP - time.time())
        state["last:" + key] = time.time() + wait
    if wait:
        time.sleep(wait)


def _read(session, url, limit, deadline, *, media=False, output=None, provider=PROVIDER):
    retried_upstream = False
    for attempt in range(4):
        if not _allowed(url, media=media, provider=provider):
            raise social.SocialVideoError("备用通道返回了无效的视频地址。", "failed")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise social.SocialVideoError("备用下载超时，请稍后重试。", "timeout")
        with session.get(url, stream=True, allow_redirects=False, timeout=(5, min(20, remaining))) as response:
            if response.status_code in (301, 302, 303, 307, 308):
                url = urljoin(url, response.headers.get("Location", ""))
                continue
            if response.status_code == 429:
                with social._state() as state:
                    key = "instagram-siputzx" if provider == SIPUTZX else _KEY
                    state["cooldown:" + key] = time.time() + social.COOLDOWN
                raise social.SocialVideoError("备用下载通道暂时繁忙，请稍后重试。", "rate_limited")
            if response.status_code in (404, 410):
                raise social.SocialVideoError("备用通道找不到这条 Instagram 视频。", "gone")
            if (response.status_code in (502, 503, 504) and not retried_upstream
                    and attempt < 3 and deadline - time.monotonic() > 2):
                retried_upstream = True
                time.sleep(1)
                continue
            if response.status_code != 200:
                raise social.SocialVideoError("备用通道暂时无法取得这条公开视频。", "network")
            length = response.headers.get("Content-Length", "")
            expected = int(length) if length.isdecimal() else None
            if expected is not None and expected > limit:
                raise social.SocialVideoError("视频超过下载大小上限。", "too_large")
            if media and any(t in response.headers.get("Content-Type", "").lower()
                             for t in ("text/", "json", "image/")):
                raise social.SocialVideoError("备用通道没有返回有效的视频文件。", "failed")
            body, size = bytearray(), 0
            for block in response.iter_content(65536):
                size += len(block)
                if size > limit:
                    raise social.SocialVideoError("视频超过下载大小上限。", "too_large")
                if time.monotonic() > deadline:
                    raise social.SocialVideoError("备用下载超时，请稍后重试。", "timeout")
                if output is None:
                    body.extend(block)
                else:
                    output.write(block)
            # Compressed HTML has an encoded Content-Length, unlike its decoded body.
            if media and expected is not None and not response.headers.get("Content-Encoding") and size != expected:
                raise social.SocialVideoError("视频下载不完整，请重新下载。", "network")
            return bytes(body)
    raise social.SocialVideoError("备用通道的视频地址跳转异常。", "failed")


def _probe(path):
    from app.utils import utils

    binary = shutil.which("ffprobe") or str(Path(utils.get_ffmpeg_binary()).with_name("ffprobe"))
    try:
        result = subprocess.run([binary, "-v", "error", "-show_entries",
                                 "stream=codec_type,codec_name,width,height:format=duration",
                                 "-of", "json", str(path)], capture_output=True, text=True, timeout=25, check=True)
        data = json.loads(result.stdout)
        video = next(s for s in data["streams"] if s.get("codec_type") == "video")
        duration = float(data["format"]["duration"])
        if duration <= 0 or video.get("width", 0) <= 0 or video.get("height", 0) <= 0:
            raise ValueError("invalid video")
        return video, duration
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, StopIteration) as exc:
        raise social.SocialVideoError("备用通道返回的视频不完整或无法播放，请重新下载。", "failed") from exc


def _siputzx_metadata(session, canonical, code, deadline):
    address = "https://api.siputzx.my.id" + _SIPUTZX_PATH + "?" + urlencode({"url": canonical})
    page = _read(session, address, _MAX_HTML, deadline, provider=SIPUTZX)
    try:
        payload = json.loads(page)
        data = payload.get("data") if isinstance(payload, dict) and payload.get("status") is True else None
        origin = urlsplit(str(data.get("source", ""))) if isinstance(data, dict) else urlsplit("")
    except (ValueError, UnicodeError) as exc:
        raise social.SocialVideoError("备用通道返回了无法识别的结果。", "failed") from exc
    if (origin.scheme != "https" or origin.netloc not in {"instagram.com", "www.instagram.com"}
            or not re.fullmatch(r"/(?:reels?|p)/" + re.escape(code) + r"/?", origin.path)):
        raise social.SocialVideoError("备用通道未能确认这条原帖，请重新下载。", "failed")
    variants = data.get("media")
    videos = [
        item for item in variants
        if isinstance(item, dict) and item.get("type") == "mp4"
        and type(item.get("quality")) is int and item["quality"] > 0
        and _allowed(item.get("url"), media=True, provider=SIPUTZX)
    ] if isinstance(variants, list) else []
    if not videos:
        raise social.SocialVideoError("备用通道没有找到这条帖子的公开视频。", "not_video")
    limit = social.MAX_HEIGHT
    best = min(videos, key=lambda item: (item["quality"] > limit, abs(item["quality"] - limit)))
    title = str(data.get("title") or "")[:32000]
    author = str(data.get("username") or "")[:200]
    try:
        date = datetime.fromisoformat(str(data.get("takenAt") or "").replace("Z", "+00:00")).strftime("%Y%m%d")
    except ValueError:
        date = ""
    return best["url"], title, author, author, date, author


def _embed_metadata(session, code, deadline):
    page = _read(session, "https://vxinstagram.com/reel/" + code + "/", _MAX_HTML, deadline)
    parser = _Metadata()
    parser.feed(page.decode("utf-8", "replace"))
    meta = parser.values
    origin = urlsplit(meta.get("og:url", ""))
    if (origin.hostname not in {"instagram.com", "www.instagram.com"}
            or origin.path.rstrip("/").rsplit("/", 1)[-1] != code):
        raise social.SocialVideoError("备用通道未能确认这条原帖，请重新下载。", "failed")
    media = meta.get("og:video:secure_url") or meta.get("og:video") or ""
    if not media:
        raise social.SocialVideoError("备用通道没有找到这条帖子的公开视频。", "not_video")
    attribution = meta.get("og:title", "")
    author = re.fullmatch(r"(.*?)\s*\(@([\w.]+)\)", attribution)
    return (media, meta.get("og:description", "")[:32000],
            author[1] if author else attribution, author[2] if author else "", "", attribution)


def fetch(url, folder, *, timeout=120, max_bytes=social.MAX_BYTES, report=None, provider=PROVIDER):
    parts = urlsplit(url)
    match = re.fullmatch(r"/(?:reels?|p)/([A-Za-z0-9_-]{5,64})/?", parts.path)
    if (parts.scheme != "https" or parts.netloc not in {"instagram.com", "www.instagram.com"}
            or not match):
        raise social.SocialVideoError("请粘贴一条公开的 Instagram 视频链接。", "unsupported")
    code = match[1]
    canonical = "https://www.instagram.com" + parts.path.rstrip("/") + "/"
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    partial, target = folder / "instagram-embed.mp4.part", folder / "instagram-embed.mp4"
    began = time.monotonic()
    deadline = began + timeout
    completed = False
    try:
        with social._slot(report):
            _pace("instagram-siputzx" if provider == SIPUTZX else _KEY)
            if report:
                report("正在通过备用通道下载 Instagram 视频…")
            with requests.Session() as session:
                session.headers.update({"User-Agent": "Mozilla/5.0", "Accept-Encoding": "identity"})
                if provider == SIPUTZX:
                    metadata = _siputzx_metadata(session, canonical, code, deadline)
                else:
                    metadata = _embed_metadata(session, code, deadline)
                media, description, author, uploader_id, published, default_title = metadata
                with partial.open("wb") as handle:
                    _read(session, media, max_bytes, deadline, media=True, output=handle, provider=provider)
            if partial.stat().st_size < 1000:
                raise social.SocialVideoError("备用通道返回的视频文件不完整。", "failed")
            with partial.open("rb") as handle:
                if b"ftyp" not in handle.read(64):
                    raise social.SocialVideoError("备用通道没有返回有效的 MP4 视频。", "failed")
            _probe(partial)
            partial.replace(target)
            path, original_codec = social._normalize(target, deadline)
            target = path
            video, duration = _probe(path)
            if path.stat().st_size > max_bytes:
                raise social.SocialVideoError("视频超过下载大小上限。", "too_large")
            result = {"file": str(path), "bytes": path.stat().st_size, "platform": "instagram",
                      "platform_name": "Instagram", "url": canonical, "webpage_url": canonical, "id": code,
                      "title": (description.splitlines()[0] if description else default_title)[:200],
                      "description": description, "uploader": author,
                      "uploader_id": uploader_id, "upload_date": published, "tags": [],
                      "duration": duration, "width": video["width"], "height": video["height"],
                      "codec": video["codec_name"], "format": "public-embed", "provider": provider,
                      "quality_selection": social.QUALITY_SELECTION_VERSION,
                      "converted": original_codec not in ("h264", "hevc"), "watermark": None,
                      "seconds": round(time.monotonic() - began, 1)}
            (folder / "source.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
            completed = True
            social._log({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "platform": "instagram", "url": canonical,
                         "outcome": "ok", "provider": provider, "seconds": result["seconds"],
                         "bytes": result["bytes"], "width": result["width"], "height": result["height"]})
            return result
    except social.SocialVideoError as exc:
        social._log({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "platform": "instagram", "url": canonical,
                     "outcome": exc.kind, "provider": provider, "message": str(exc),
                     "seconds": round(time.monotonic() - began, 1)})
        raise
    except requests.RequestException as exc:
        social._log({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "platform": "instagram", "url": canonical,
                     "outcome": "network", "provider": provider,
                     "seconds": round(time.monotonic() - began, 1)})
        raise social.SocialVideoError("备用下载通道连接失败，请稍后重试。", "network") from exc
    finally:
        partial.unlink(missing_ok=True)
        if not completed:
            target.unlink(missing_ok=True)
