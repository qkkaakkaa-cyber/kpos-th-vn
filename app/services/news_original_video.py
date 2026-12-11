"""Original video files hosted by the Thai newsroom."""

from pathlib import PurePosixPath
import re
import time
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

import requests


MAX_BYTES = 150 * 1024 * 1024
SUFFIXES = {".mp4", ".mov", ".m4v", ".webm"}


def original_url(value, base=""):
    if not isinstance(value, str) or not value or len(value) > 2048:
        return ""
    try:
        parts = urlsplit(urljoin(base, value))
        path = unquote(parts.path)
        if (parts.scheme != "https" or parts.hostname not in {"thais.com", "www.thais.com"}
                or parts.username or parts.password or parts.port not in (None, 443)
                or not re.fullmatch(r"/wp-content/uploads/[\w./%-]+", path)
                or ".." in path.split("/") or PurePosixPath(path).suffix.lower() not in SUFFIXES):
            return ""
        return urlunsplit(("https", parts.hostname, parts.path, "", ""))
    except ValueError:
        return ""


def article_originals(root, page):
    if urlsplit(page).hostname not in {"thais.com", "www.thais.com"}:
        return []
    urls = []
    for node in root.walk():
        if node.tag != "video":
            continue
        for item in node.walk():
            if item.tag not in {"video", "source"}:
                continue
            url = original_url(item.attrs.get("src") or item.attrs.get("data-src"), page)
            if url and url not in urls:
                urls.append(url)
    return urls[:3]


def linked_originals(description):
    links = re.findall(r"https://[^\s<>\"']+", description)
    return list(dict.fromkeys(url for link in links if (url := original_url(link.rstrip(".,);]")))))[:3]


def candidates(article, leads):
    urls = [*article.get("original_video_urls", []),
            *(url for lead in leads for url in lead.get("original_video_urls", []))]
    return list(dict.fromkeys(url for link in urls if (url := original_url(link))))[:3]


def download(url, path, timeout):
    from app.services.news import validate_public_url

    if not original_url(url) or timeout <= 0:
        raise ValueError("没有可用的中文社原始视频。")
    validate_public_url(url)
    deadline = time.monotonic() + timeout
    with requests.get(url, stream=True, timeout=(min(3, timeout), min(6, timeout)),
                      allow_redirects=False) as response:
        mime = response.headers.get("Content-Type", "").split(";", 1)[0].lower()
        length = response.headers.get("Content-Length", "")
        if (response.status_code != 200 or (not mime.startswith("video/") and mime != "application/octet-stream")
                or (length.isdecimal() and int(length) > MAX_BYTES)):
            raise ValueError("原始视频地址未返回可用的影片文件。")
        size = 0
        with path.open("xb") as file:
            for chunk in response.iter_content(256 * 1024):
                size += len(chunk)
                if size > MAX_BYTES or time.monotonic() > deadline:
                    raise ValueError("原始视频超过下载时限或文件大小限制。")
                file.write(chunk)
        if not size:
            raise ValueError("原始视频内容为空。")
