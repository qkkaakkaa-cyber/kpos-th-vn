"""Published event sources, photo galleries and social search terms for the three newsrooms."""
from __future__ import annotations

import html
import re
import threading
import time
from urllib.parse import parse_qs, quote, urlsplit
from concurrent.futures import ThreadPoolExecutor

import requests
from loguru import logger

SITES = {"thais.com": "泰国中文社", "damanews.com": "大马中文社", "yuenan.com": "越南中文社"}
USER_AGENT = "Mozilla/5.0 (ThaisNews KPOS)"
TTL = 10 * 60
_cache: dict[tuple[str, str], tuple[float, dict]] = {}
_lock = threading.Lock()


def _host(url):
    try:
        parts = urlsplit(str(url or "").strip())
        host = (parts.hostname or "").removeprefix("www.")
        return host if (host in SITES and parts.scheme == "https" and not parts.username
                        and not parts.password and parts.port in (None, 443)) else ""
    except ValueError:
        return ""


def post_id(url: str, host="") -> str:
    site = _host(url)
    if not site or (host and site != host):
        return ""
    found = re.fullmatch(r"/(?:zh-hant/)?news-(\d+)/?", urlsplit(url).path)
    return found.group(1) if found else ""


def _plain(fragment: str) -> str:
    text = re.sub(r"<svg\b.*?</svg>", "", fragment, flags=re.S)
    text = re.sub(r"<[^>]+>", "", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _section(page: str, marker: str) -> str:
    """从含 marker 的 <section 开始，到对应的 </section> 为止（这几块里面没有嵌套 section）。"""
    at = page.find(marker)
    if at < 0:
        return ""
    start = page.rfind("<section", 0, at)
    end = page.find("</section>", at)
    return page[start if start >= 0 else at:end if end >= 0 else at + 20000]


def search_links(keyword: str) -> dict:
    """一个泰文关键词在各平台的搜索入口（编辑点开自己挑，服务器不去抓这些平台）。"""
    q = quote(keyword)
    return {"keyword": keyword,
            "facebook": f"https://www.facebook.com/search/videos/?q={q}",
            "facebook_posts": f"https://www.facebook.com/search/posts/?q={q}",
            "tiktok": f"https://www.tiktok.com/search/video?q={q}",
            "youtube": f"https://www.youtube.com/results?search_query={q}"}


def parse(page: str, url: str = "") -> dict:
    """把文章页 HTML 拆成事件素材。缺哪块就是空的，不报错。"""
    host = _host(url)
    pid = post_id(url)

    sources = []
    block = _section(page, 'aria-labelledby="reference-title"') or _section(page, 'class="reference-sources"')
    for item in re.findall(r'<li class="reference-item".*?</li>', block, re.S):
        link = re.search(r'<a [^>]*href="([^"]+)"[^>]*>(.*?)</a>', item, re.S)
        if not link or not link.group(1).startswith(("http://", "https://")):
            continue
        publisher = re.search(r'<strong class="reference-publisher">(.*?)</strong>', item, re.S)
        stamp = re.search(r'<time datetime="([^"]+)"', item)
        sources.append({"publisher": _plain(publisher.group(1)) if publisher else "",
                        "title": _plain(link.group(2)), "url": html.unescape(link.group(1)),
                        "time": stamp.group(1) if stamp else ""})

    gallery = []
    for figure in re.findall(r'<figure class="[^"]*source-gallery-image[^"]*".*?</figure>', page, re.S):
        img = re.search(r'<img [^>]*src="([^"]+)"', figure)
        if not img:
            continue
        alt = re.search(r'alt="([^"]*)"', figure)
        caption = re.search(r"<figcaption>(.*?)</figcaption>", figure, re.S)
        src = html.unescape(img.group(1))
        if src not in [g["url"] for g in gallery]:
            gallery.append({"url": src, "caption": _plain(caption.group(1)) if caption else "",
                            "alt": html.unescape(alt.group(1)) if alt else ""})

    keywords = []
    if host == "yuenan.com":
        block = _section(page, 'id="vietnamese-social-search"')
        terms = re.findall(r'<span [^>]*lang="vi"[^>]*>(.*?)</span>', block, re.S)
    elif host == "damanews.com":
        block = _section(page, 'class="reference-sources dama-article-search"')
        terms = re.findall(r'<span [^>]*class="dama-search-term"[^>]*>(.*?)</span>', block, re.S)
    else:
        block = _section(page, 'id="thai-search-keywords"')
        terms = [t for t in re.findall(r'<a [^>]*>(.*?)</a>', block, re.S) if re.search(r"[ก-๙]", _plain(t))]
    for text in terms:
        word = re.sub(r"\s*↗\s*$", "", _plain(text)).strip()[:120]
        if word and word not in keywords:
            keywords.append(word)

    event = {}
    block = _section(page, 'class="event-context')
    if block:
        heading = re.search(r'<h2 id="event-title">(.*?)</h2>', block, re.S)
        summary = re.search(r'<p class="event-summary">(.*?)</p>', block, re.S)
        special = re.search(r'<a class="(?:event-all|event-reading-link)" href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        posts = []
        for entry in re.findall(r'<li class="timeline-entry[^"]*".*?</li>', block, re.S):
            link = re.search(r'<a href="([^"]+)"[^>]*>(.*?)</a>', entry, re.S)
            stamp = re.search(r'<time datetime="([^"]+)"', entry)
            if not link:
                continue
            title = _plain(re.sub(r'<span class="current-article">.*?</span>', "", link.group(2), flags=re.S))
            href = html.unescape(link.group(1))
            posts.append({"post_id": post_id(href, host), "url": href, "title": title,
                          "time": stamp.group(1) if stamp else "", "current": post_id(href, host) == pid})
        event = {"title": re.sub(r"^事件脉络[:：]\s*", "", _plain(heading.group(1))) if heading else "",
                 "summary": _plain(summary.group(1)) if summary else "",
                 "special": html.unescape(special.group(1)) if special else "",
                 "posts": posts}

    return {"post_id": pid, "url": url, "sources": sources[:16], "gallery": gallery[:24],
            "keywords": keywords, "searches": [search_links(k) for k in keywords[:4]], "event": event}


def _public_html(url):
    if not _host(url):
        return ""
    try:
        with requests.get(url, timeout=(3, 7), allow_redirects=False, stream=True,
                          headers={"User-Agent": USER_AGENT}) as response:
            if response.status_code != 200:
                return ""
            content = bytearray()
            for chunk in response.iter_content(65536):
                content.extend(chunk)
                if len(content) > 2_500_000:
                    return ""
        return content.decode("utf-8", errors="replace")
    except requests.RequestException:
        return ""


def load(url: str, expected_host="") -> dict:
    host = _host(url)
    pid = post_id(url, expected_host)
    empty = {"post_id": pid, "url": url, "sources": [], "gallery": [], "keywords": [], "searches": [], "event": {}}
    if not pid:
        return empty
    key = (host, pid)
    with _lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < TTL:
            return hit[1]
    page_url = f"https://{host}/news-{pid}/"
    page = _public_html(page_url)
    if not page:
        return empty
    result = parse(page, page_url)
    with _lock:
        if len(_cache) >= 300:
            _cache.clear()
        _cache[key] = (time.monotonic(), result)
    return result


def source_url(url, site):
    """Read the public source link in the site's outbound notice, without accepting arbitrary same-site paths."""
    if not _host(url):
        return url
    parts = urlsplit(url)
    q = parse_qs(parts.query)
    if (_host(url) != site or parts.path not in ("", "/")
            or not re.fullmatch(r"\d+", q.get("tn_out", [""])[0])
            or not re.fullmatch(r"[a-f0-9]{32}", q.get("ref", [""])[0])):
        return ""
    safe = f"https://{site}/?tn_out={q['tn_out'][0]}&ref={q['ref'][0]}"
    match = re.search(r'<a [^>]*data-outbound-target[^>]*href="([^"]+)"', _public_html(safe))
    return html.unescape(match[1]) if match and match[1].startswith(("http://", "https://")) else ""


def read_sources(material, news, limit=6):
    host = _host(material.get("url", ""))
    def read(row):
        try:
            link = source_url(row["url"], host)
            if not link:
                return None
            article = news.extract_article(link, source_mode=news.news_source_mode(link))
            return {"url": article["url"], "title": article["title"],
                    "date": article.get("published_date") or row["time"][:10],
                    "site": row["publisher"], "text": article["text"][:2500], "authority": "", "own": False,
                    "image_urls": article.get("image_urls", [])}
        except (ValueError, KeyError, OSError):
            return None
    rows = material.get("sources", [])[:limit]
    if not rows:
        return []
    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(filter(None, pool.map(read, rows)))


def _topic_posts(material, host):
    event = material.get("event") or {}
    posts = [row for row in event.get("posts", []) if post_id(row.get("url", ""), host)]
    special = event.get("special") or ""
    if not posts and _host(special) == host and re.fullmatch(r"/special/[a-zA-Z0-9-]+/?", urlsplit(special).path):
        topic = _public_html(f"https://{host}" + urlsplit(special).path)
        block = _section(topic, 'id="event-reports"')
        for raw in dict.fromkeys(re.findall(r'<a href="([^"]+)"', block)):
            url = html.unescape(raw)
            if pid := post_id(url, host):
                posts.append({"url": url, "post_id": pid, "current": pid == material.get("post_id")})
    return posts


def event_reports(material: dict, *, include_current=False, limit=8) -> list[dict]:
    """事件脉络里那几篇中文报道的正文（从网站接口取，按时间排）：来龙去脉的现成材料。"""
    host = _host(material.get("url", ""))
    posts = [p for p in _topic_posts(material, host) if include_current or not p.get("current")][:limit]
    if not posts:
        return []
    try:
        rows = requests.get(f"https://{host}/wp-json/wp/v2/posts", timeout=(3, 8), allow_redirects=False, headers={"User-Agent": USER_AGENT},
                            params={"include": ",".join(p["post_id"] for p in posts), "per_page": len(posts),
                                    "_fields": "id,date,link,title,content"}).json()
    except (requests.RequestException, ValueError) as exc:
        logger.info(f"thais_event: event reports unavailable ({type(exc).__name__})")
        return []
    reports = []
    for row in rows if isinstance(rows, list) else []:
        try:
            pid, when = str(row["id"]), row["date"]
            if pid not in {post["post_id"] for post in posts} or not isinstance(when, str):
                continue
            content = re.sub(r"<figure\b.*?</figure>", "", row["content"]["rendered"], flags=re.S)
            reports.append({"post_id": pid, "date": when[:10], "time": when,
                            "url": f"https://{host}/news-{pid}/", "title": _plain(row["title"]["rendered"]),
                            "text": _plain(content)[:2500]})
        except (KeyError, TypeError):
            continue
    return sorted(reports, key=lambda r: r["time"])
