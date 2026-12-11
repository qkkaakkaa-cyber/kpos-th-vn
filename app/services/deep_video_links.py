"""Normalize specific public video links from the editor."""
import re
from urllib.parse import parse_qs, urlsplit

MAX_LINKS = 3


def normalize(value, *, social=False):
    if not isinstance(value, str):
        raise ValueError
    value = value.strip()
    if not value or len(value) > 2048 or re.search(r"[\s\\]", value):
        raise ValueError
    url = urlsplit(value)
    if url.scheme != "https" or url.username or url.password or url.port not in (None, 443):
        raise ValueError
    host, path = url.hostname, url.path.rstrip("/")
    if host in {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}:
        video = ""
        if host == "youtu.be" and path.count("/") == 1:
            video = path[1:]
        elif path == "/watch":
            video = parse_qs(url.query).get("v", [""])[0]
        elif re.fullmatch(r"/(?:shorts|live|embed)/[^/]+", path):
            video = path.rsplit("/", 1)[1]
        if re.fullmatch(r"[A-Za-z0-9_-]{11}", video):
            return f"https://www.youtube.com/watch?v={video}"
    if social and host in {"www.tiktok.com", "tiktok.com", "m.tiktok.com", "vt.tiktok.com", "vm.tiktok.com"}:
        if re.fullmatch(r"/@[A-Za-z0-9._-]+/video/\d+", path):
            return "https://www.tiktok.com" + path
        if host in {"vt.tiktok.com", "vm.tiktok.com"} and re.fullmatch(r"/[A-Za-z0-9]+", path):
            return f"https://{host}{path}/"
    if social and host in {"facebook.com", "www.facebook.com", "m.facebook.com", "fb.watch"}:
        if host == "fb.watch" and re.fullmatch(r"/[A-Za-z0-9_-]+", path):
            return "https://fb.watch" + path + "/"
        if host != "fb.watch":
            if path == "/watch":
                video = parse_qs(url.query).get("v", [""])[0]
                if re.fullmatch(r"\d+", video):
                    return "https://www.facebook.com/watch/?v=" + video
            if re.fullmatch(r"/(?:(?:[\w.-]+/)?videos/\d+|reel/\d+|share/[rv]/[A-Za-z0-9_-]+)", path, re.ASCII):
                return "https://www.facebook.com" + path + "/"
    raise ValueError
