"""Read the newsroom's published ranking and Chinese community articles."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import re

from app.services import news
from app.services.news_country import IS_MALAYSIA, MIN_ARTICLE_IMAGES, SITE_HOST


HOT_URL = "https://thais.com/hot/"
HUAREN_URL = (
    "https://thais.com/wp-json/wp/v2/posts?categories=379&per_page=12"
    "&orderby=date&order=desc&status=publish&_fields=id,date,link,title"
)
LATEST_URL = (
    "https://thais.com/wp-json/wp/v2/posts?per_page=20"
    "&orderby=date&order=desc&status=publish&_fields=id,date,link,title"
)


def _article_url(value, site_host="thais.com"):
    url = news.validate_news_source_url(value)
    if not re.fullmatch(rf"https://(?:www\.)?{re.escape(site_host)}/news-\d+/", url):
        raise news.NewsImportError("新闻列表包含无法识别的文章链接。")
    return url


def _first(node, predicate):
    return next((child for child in node.walk() if predicate(child)), None)


_RANK_MOVE = re.compile(r"(\d+)")


def _rank_move(node):
    """The ranking's own up/down marker, compared with the previous snapshot."""
    if node is None:
        return "", 0
    classes = node.attrs.get("class", "")
    text = node.text()
    if "--new" in classes or "新" in text:
        return "new", 0
    found = _RANK_MOVE.search(text)
    steps = int(found.group(1)) if found else 0
    for kind in ("up", "down"):
        if f"--{kind}" in classes:
            return (kind, steps) if steps > 0 else ("", 0)
    return "same", 0


def _media_count(text):
    found = re.search(r"(\d+)\s*家", text or "")
    return min(10000, int(found.group(1))) if found else 0


def parse_hot_page(content, *, site_host="thais.com"):
    root = news._HTML(content).root
    snapshot = _first(root, lambda node: "data-hot-page" in node.attrs)
    if snapshot is None:
        raise news.NewsImportError("热榜暂时无法读取，请稍后刷新。")
    result = {"updated_at": snapshot.attrs.get("data-ranking-snapshot", "")}
    for period in ("day", "week"):
        panel = _first(root, lambda node: node.attrs.get("id") == f"hot-{period}")
        if panel is None:
            raise news.NewsImportError("热榜格式已更新，请联系管理员。")
        rows, seen = [], set()
        for node in panel.walk():
            if node.tag != "li" or "tn-hot-item" not in node.attrs.get("class", "").split():
                continue
            heading = _first(node, lambda child: child.tag == "h3")
            link = _first(heading, lambda child: child.tag == "a") if heading else None
            if link is None:
                continue
            try:
                url = _article_url(link.attrs.get("href", ""), site_host)
            except news.NewsImportError:
                continue
            title = link.text().strip()
            if not title or url in seen:
                continue
            seen.add(url)
            media = _first(node, lambda child: "tn-hot-media" in child.attrs.get("class", "").split())
            timestamp = _first(node, lambda child: child.tag == "time")
            change = _first(node, lambda child: "rank-change" in child.attrs.get("class", "").split())
            move, move_by = _rank_move(change)
            media_text = media.text().strip() if media else ""
            rows.append({
                "title": title,
                "url": url,
                "media": media_text,
                "media_count": _media_count(media_text),
                "move": move,
                "move_by": move_by,
                "date": timestamp.attrs.get("datetime", "") if timestamp else "",
            })
        result[period] = rows[:20]
    return result


def parse_huaren_posts(content, limit=12):
    try:
        posts = json.loads(content)
    except (ValueError, TypeError) as exc:
        raise news.NewsImportError("华人板块暂时无法读取，请稍后刷新。") from exc
    if not isinstance(posts, list):
        raise news.NewsImportError("华人板块暂时无法读取，请稍后刷新。")
    rows, seen = [], set()
    for post in posts:
        try:
            url = _article_url(post["link"])
            title = news._HTML(post["title"]["rendered"]).root.text().strip()
            published = str(post["date"])
            datetime.fromisoformat(published)
        except (KeyError, TypeError, ValueError):
            continue
        if title and url not in seen:
            seen.add(url)
            rows.append({"title": title, "url": url, "date": published, "media": ""})
    return rows[:limit]


def parse_latest_posts(content):
    return parse_huaren_posts(content, limit=20)


def _malaysia_feeds():
    """Read the newsroom's rankings, and check which stories can be edited."""
    feeds = {"fetched_at": datetime.now(timezone.utc).isoformat(), "recommended": [], "latest": []}
    url = (f"https://{SITE_HOST}/wp-json/wp/v2/posts?per_page=40&_embed=wp:featuredmedia"
           "&_fields=date,link,title,content,_links,_embedded")

    def fetch_posts():
        content, _ = news._fetch(url, limit=8_000_000, news_source=True, timeout=(4, 8))
        posts = json.loads(content)
        if not isinstance(posts, list):
            raise ValueError("expected published posts")
        return posts[:40]

    def fetch_hot():
        content, _ = news._fetch(f"https://{SITE_HOST}/hot/", news_source=True, timeout=(4, 8))
        return parse_hot_page(content.decode("utf-8"), site_host=SITE_HOST)

    with ThreadPoolExecutor(max_workers=2) as pool:
        recent, ranking = pool.submit(fetch_posts), pool.submit(fetch_hot)
        try:
            posts = recent.result()
        except (news.NewsImportError, ValueError):
            feeds["latest_error"] = "大马中文社新闻暂时无法读取，请稍后刷新。"
            posts = []
        try:
            feeds["hot"] = ranking.result()
        except (news.NewsImportError, ValueError):
            feeds["hot_error"] = "大马中文社热榜暂时无法读取，请稍后刷新。"

    def candidate(post):
        try:
            link = news.validate_news_source_url(post["link"], source_mode="thais")
            title = news._plain(post["title"]["rendered"])
            published = post["date"]
            datetime.fromisoformat(published)
            images = news.wordpress_article_images(post, link)
            if title:
                return ({"title": title, "url": link, "date": published, "media": "",
                         "reason": "已有至少两张不同原图"}, images)
        except (KeyError, TypeError, ValueError):
            pass
        return None

    recent_rows = {row["url"]: (row, images) for row, images in filter(None, map(candidate, posts))}
    hot = feeds.get("hot", {})
    hot_rows = [row for period in ("day", "week") for row in hot.get(period, [])]
    links = dict.fromkeys([*recent_rows, *(row["url"] for row in hot_rows)])

    def eligible(link):
        try:
            if link in recent_rows:
                images = recent_rows[link][1]
            else:
                article = news.extract_article(link, source_mode="thais")
                images = article["image_urls"]
            return news.has_article_images(images, MIN_ARTICLE_IMAGES)
        except news.NewsImportError:
            return False

    with ThreadPoolExecutor(max_workers=5) as pool:
        usable = set(link for link, ok in zip(links, pool.map(eligible, links)) if ok)
    feeds["latest"] = [row for link, (row, _) in recent_rows.items() if link in usable][:20]
    for row in hot_rows:
        row["can_clip"] = row["url"] in usable
        if not row["can_clip"]:
            row["reason"] = "未核实到两张不同的可用原图，暂不可剪辑"
    feeds["recommended"] = feeds["latest"][:12]
    if not feeds["latest"]:
        feeds["recommended_error"] = "暂时没有至少两张可用原图的文章。"
    return feeds


def load_feeds():
    """Failures are isolated so either newsroom list can remain available."""
    if IS_MALAYSIA:
        return _malaysia_feeds()

    def load(url, parser):
        content, _ = news._fetch(url, news_source=True)
        return parser(content.decode("utf-8"))

    result = {}
    with ThreadPoolExecutor(max_workers=3) as executor:
        jobs = {
            "hot": executor.submit(load, HOT_URL, parse_hot_page),
            "huaren": executor.submit(load, HUAREN_URL, parse_huaren_posts),
            "latest": executor.submit(load, LATEST_URL, parse_latest_posts),
        }
        for key, job in jobs.items():
            try:
                result[key] = job.result()
            except (news.NewsImportError, UnicodeError) as exc:
                result[f"{key}_error"] = str(exc)
    fetched_at = datetime.now(timezone.utc)
    result["fetched_at"] = fetched_at.isoformat()
    try:
        from app.services.news_recommendations import recommend_articles

        result["recommended"] = recommend_articles(result, now=fetched_at)
    except (ImportError, OSError, TypeError, ValueError):
        # A recommendation problem must not hide the newsroom's original lists.
        result["recommended"] = []
        result["recommended_error"] = "推荐暂时不可用，您仍可从其他新闻列表选择文章。"
    try:
        from app.services.news_deep_topics import recommend_deep_topics

        result["deep_topics"] = recommend_deep_topics(result, now=fetched_at)
    except (ImportError, OSError, TypeError, ValueError):
        result["deep_topics"] = []
        result["deep_topics_error"] = "深度选题暂时不可用，仍可粘贴文章链接进入深度模式。"
    return result
