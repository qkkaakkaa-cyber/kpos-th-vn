"""Brave Images as a supplemental source for Thai newsroom photos."""

import logging
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit

import requests


ENDPOINT = "https://api.search.brave.com/res/v1/images/search"
VIDEO_ENDPOINT = "https://api.search.brave.com/res/v1/videos/search"
KEY_FILE = Path("/etc/kpos-brave-search/image-search.key")
RESULT_LIMIT = 10
THAI = re.compile(r"[\u0e00-\u0e7f]")
CHINESE = re.compile(r"[\u3400-\u9fff]")
logger = logging.getLogger(__name__)


class SearchError(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def _key():
    try:
        return KEY_FILE.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        return os.environ.get("BRAVE_SEARCH_API_KEY", "").strip()
    except (OSError, UnicodeError):
        raise SearchError(503, "暂时无法读取 Brave 图片搜索配置。") from None


def status():
    return {"configured": bool(_key())}


def _request(key, query, count, *, kind="image"):
    language = "th" if THAI.search(query) else "zh-hans" if CHINESE.search(query) else "en"
    endpoint = VIDEO_ENDPOINT if kind == "video" else ENDPOINT
    name = "视频搜索" if kind == "video" else "图片搜索"
    try:
        with requests.get(
            endpoint,
            params={"q": query, "count": count, "country": "ALL", "search_lang": language,
                    "safesearch": "strict", "spellcheck": "false"},
            headers={"Accept": "application/json", "X-Subscription-Token": key},
            timeout=(3, 7), allow_redirects=False,
        ) as response:
            if response.status_code in {400, 401, 403, 422}:
                raise SearchError(422, f"Brave 未接受该请求，请检查 API Key 和{name}权限。")
            if response.status_code == 429:
                raise SearchError(429, f"Brave {name}已达调用限额，请检查配额或稍后重试。")
            if response.status_code != 200:
                raise SearchError(502, f"Brave {name}暂时无法连接。")
            payload = response.json()
            if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
                raise SearchError(502, f"Brave {name}返回的数据无法识别。")
            return payload["results"][:count]
    except (requests.RequestException, ValueError):
        raise SearchError(502, f"Brave {name}暂时无法连接。") from None


def save(value):
    key = value.strip() if isinstance(value, str) else ""
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,256}", key):
        raise SearchError(400, "请输入有效的 Brave Search API Key。")
    _request(key, "กรุงเทพมหานคร", 1)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(prefix=".image-search-", dir=KEY_FILE.parent,
                                         delete=False, mode="w", encoding="ascii") as output:
            temporary = Path(output.name)
            output.write(key + "\n")
            output.flush()
            os.fsync(output.fileno())
        temporary.replace(KEY_FILE)
    except OSError:
        raise SearchError(503, "暂时无法保存 Brave 图片搜索配置。") from None
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)
    return {"configured": True}


def _host(value):
    if not isinstance(value, str) or len(value) > 4096 or any(c.isspace() for c in value):
        return ""
    try:
        parts = urlsplit(value)
        if parts.scheme in {"http", "https"} and not parts.username and not parts.password and parts.port in (None, 80, 443):
            return parts.hostname or ""
    except ValueError:
        pass
    return ""


def candidates(title, keywords=(), *, progress=None):
    """Return (original image URL, source label) for the existing image review."""
    query = next((word for word in keywords if isinstance(word, str) and word.strip()), title)
    query = " ".join(query[:400].split()[:50])
    if not query:
        return []
    try:
        key = _key()
        if not key:
            return []
        if progress:
            progress("用 Brave 搜索同事件配图…")
        rows = _request(key, query, RESULT_LIMIT)
    except SearchError as exc:
        logger.info("Brave Images unavailable (status=%d)", exc.status)
        return []
    results = {}
    for item in rows:
        if not isinstance(item, dict):
            continue
        properties = item.get("properties")
        url = properties.get("url") if isinstance(properties, dict) else None
        host = _host(url)
        if host:
            publisher = (_host(item.get("url")) or host).removeprefix("www.")
            results.setdefault(url, f"Brave · {publisher[:100]}")
    return list(results.items())
