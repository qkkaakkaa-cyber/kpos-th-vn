"""Read-only editorial helpers for the mobile photo story tools."""
from __future__ import annotations

import html
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests
from loguru import logger

from app.services import llm
from app.paths import resource_directory
from app.services.news_country import BRAND, IS_MALAYSIA, NEWS_TIMEZONE, SITE_HOST, STYLE_GUIDE

USER_AGENT = "Mozilla/5.0 (ThaisNews mobile)"


SOURCES = {
    "khaosod": ("https://www.khaosod.co.th/feed", "鲜报"),
    "matichon": ("https://www.matichon.co.th/feed", "民意报"),
    "thairath": ("https://www.thairath.co.th/rss/news", "泰叻报"),
    "prachachat": ("https://www.prachachat.net/feed", "经济民族报"),
    "thaipost": ("https://www.thaipost.net/feed/", "泰邮报"),
    "thestandard": ("https://www.thestandard.co/feed/", "The Standard"),
    "matichonweekly": ("https://www.matichonweekly.com/feed", "民意周刊"),
}


MEDIA_NAMES = (
    "鲜报", "民意报", "泰叻报", "经济民族报", "泰邮报", "民意周刊", "每日新闻", "民族报", "曼谷邮报", "曼谷商业报",
    "泰国公共电视台", "星暹日报", "世界日报", "中华日报", "京华中原", "新中原报", "泰国网", "泰国头条",
    "The Standard", "Thai PBS", "Bangkok Post", "Khaosod", "Matichon", "Thairath", "Prachachat", "Thai Post",
    "Daily News", "Nation", "Amarin", "PPTV", "Channel 3", "Channel 7", "TNN", "Sanook", "Kapook",
)
if IS_MALAYSIA:
    MEDIA_NAMES = ("马新社", "星洲日报", "东方日报", "中国报", "南洋商报", "光明日报", "Bernama", "Malay Mail", "Astro Awani")


BANNED_PHRASES = (
    "目前相关人员的具体身份仍有待进一步公布", "案件的更多细节仍有待警方调查", "相关情况尚待进一步核实",
    "此事引发社会广泛关注", "引发社会广泛关注", "我们将持续关注", "值得关注", "引发热议", "令人震惊", "震惊全网",
)


def style_guide():
    """The current newsroom's editorial guide."""
    try:
        return (resource_directory() / STYLE_GUIDE).read_text(encoding="utf-8")[:15000]
    except OSError:
        return ""


def _json_from(text):
    from app.services.news_deep import _json_from as parse

    return parse(text)


def _ask(prompt, *, effort="low", timeout=180):
    return _json_from(llm._generate_response(prompt=prompt, request_timeout=timeout, max_retries=1,
                                             reasoning_effort=effort, raise_on_error=True)) or {}


def collect(hours=None):
    """Latest headlines from every Thai feed: [{source, media, title, url, at}]."""
    hours = float(hours or 96)
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    rows = []
    for key, (feed, media) in SOURCES.items():
        try:
            text = requests.get(feed, timeout=20, headers={"User-Agent": USER_AGENT}).text
        except requests.RequestException as exc:
            logger.warning(f"tuwen feed {key} failed: {type(exc).__name__}")
            continue
        for item in re.findall(r"<item\b.*?</item>", text, re.S):
            title = re.search(r"<title>(.*?)</title>", item, re.S)
            link = re.search(r"<link>(.*?)</link>", item, re.S)
            stamp = re.search(r"<pubDate>(.*?)</pubDate>", item, re.S)
            if not title or not link:
                continue
            clean = lambda value: html.unescape(re.sub(r"<!\[CDATA\[|\]\]>|<[^>]+>", "", value)).strip()
            try:
                at = parsedate_to_datetime(clean(stamp[1])) if stamp else None
            except (TypeError, ValueError):
                at = None
            if at and at.tzinfo and at < since:
                continue
            categories = [clean(c) for c in re.findall(r"<category>(.*?)</category>", item, re.S)][:3]
            rows.append({"source": key, "media": media, "title": clean(title[1]), "url": clean(link[1]),
                         "at": at.isoformat() if at else "", "tags": categories})
    return rows


def read_sources(event):
    from app.services import news

    articles = []
    for item in event["items"]:
        try:
            article = news.extract_article(item["url"], source_mode="external")
        except Exception as exc:
            logger.info(f"  tuwen: cannot read {item['url']}: {type(exc).__name__}")
            continue
        article.update(media=item["media"], url=item["url"])
        articles.append(article)
    return articles


def earlier_reports(event, days=45):
    """泰国中文社's own earlier stories on the same event: the background of the event chain."""
    picked = _ask("从下面新闻概括里提取2个用来在中文新闻网站搜索同一事件旧报道的关键词，每个2到6个字（地名或人名+核心名词）。"
                  '只输出JSON：{"keywords":["…","…"]}\n' + event["headline"])
    site = f"https://{SITE_HOST}"
    after = (datetime.now(NEWS_TIMEZONE) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    found = {}
    for keyword in [str(k) for k in picked.get("keywords") or []][:2]:
        try:
            rows = requests.get(f"{site}/wp-json/wp/v2/posts", timeout=20, headers={"User-Agent": USER_AGENT},
                                params={"search": keyword, "after": after, "per_page": 4,
                                        "_fields": "id,date,title,content"}).json()
        except (requests.RequestException, ValueError):
            continue
        for row in rows if isinstance(rows, list) else []:
            found[row["id"]] = {"date": row["date"][:10],
                                "title": html.unescape(re.sub(r"<[^>]+>", "", row["title"]["rendered"])),
                                "text": html.unescape(re.sub(r"<[^>]+>", "", row["content"]["rendered"]))[:900]}
    return sorted(found.values(), key=lambda r: r["date"])[-4:]


_CJK = r"[\u3400-\u9fff\u3000-\u303f\uff00-\uffef“”]"


def tidy(text):
    """Full-width punctuation next to Chinese characters; no stray spaces."""
    text = re.sub(rf"(?<={_CJK})\s*,\s*", "，", text)
    text = re.sub(rf"\s*,\s*(?={_CJK})", "，", text)
    text = re.sub(rf"(?<={_CJK})\s*:\s*", "：", text)
    text = re.sub(rf"(?<={_CJK});", "；", text)
    text = re.sub(rf"(?<={_CJK})\.(?!\d)", "。", text)
    text = re.sub(rf"\((?=[^()]*{_CJK})([^()]*)\)", r"（\1）", text)
    text = re.sub(r'"([^"]*)"', r"“\1”", text)
    return re.sub(r"[ \t]+", " ", text).strip()


_REPORTED = re.compile(r"(?:据|根据)(?:泰国)?[^，。；]{0,24}?(?:报道|报导|披露|消息)(?:称|指出)?[，,：:]?")


_BRACKET_SOURCE = re.compile(r"[（(][^（）()]{0,30}(?:报道|报导)[^（）()]{0,10}[）)]")


def enforce_house_rules(article):
    """Last guard for the hard rules: no other outlets' names, no "据…报道", no filler, no own sign-off."""
    notes = []
    fixed = []
    for paragraph in article["paragraphs"]:
        before = paragraph
        paragraph = _BRACKET_SOURCE.sub("", paragraph)
        paragraph = _REPORTED.sub("", paragraph)
        sentences = re.findall(r"[^。！？]+[。！？]?", paragraph)
        kept = [x for x in sentences if not any(b in x for b in BANNED_PHRASES)
                and not re.search(rf"{BRAND}\d{{1,2}}月\d{{1,2}}日报道", x)]
        paragraph = "".join(kept).strip()
        if paragraph != before:
            notes.append(f"按编辑规范删改：{before[:40]}…")
        if paragraph:
            fixed.append(paragraph)
    article["paragraphs"] = fixed
    leftover = [n for n in MEDIA_NAMES if n in article["title"] + "".join(fixed)]
    if leftover:
        # A media name inside a sentence: rewrite those sentences with first-hand attribution.
        result = _ask("下面新闻稿里出现了其他新闻媒体的名称：" + "、".join(leftover)
                      + f"。按{BRAND}规范，正文不能出现媒体名称。把含这些名称的句子改成一手归因（警方、政府部门、当事人等）"
                      "或直接去掉媒体名，其余文字不动。"
                      '只输出JSON：{"title":"…","paragraphs":["…"]}\n' + article["title"] + "\n" + "\n".join(fixed))
        if result.get("paragraphs"):
            article["title"] = tidy(str(result.get("title") or article["title"]))
            article["paragraphs"] = [tidy(str(p)) for p in result["paragraphs"] if str(p).strip()]
            notes.append("去掉正文里的媒体名称：" + "、".join(leftover))
    return notes


SUSPECT_WORDS = ("嫌疑", "被捕", "逮捕", "拘留", "扣押", "通缉", "缉拿", "落网", "被控", "起诉")


def mask_eyes(path):
    """Pixelate the eye band of every face (house rule for suspects in crime stories)."""
    from PIL import Image

    from app.services.news_focus import detect_faces

    with Image.open(path) as original:
        picture = original.convert("RGB")
    faces = detect_faces(picture)
    for left, top, right, bottom, _ in faces:
        height = bottom - top
        box = (int(left - 0.05 * (right - left)), int(top + 0.22 * height),
               int(right + 0.05 * (right - left)), int(top + 0.52 * height))
        box = (max(0, box[0]), max(0, box[1]), min(picture.width, box[2]), min(picture.height, box[3]))
        if box[2] - box[0] < 4 or box[3] - box[1] < 4:
            continue
        region = picture.crop(box)
        small = region.resize((max(1, region.width // 12), max(1, region.height // 6)), Image.Resampling.BILINEAR)
        picture.paste(small.resize(region.size, Image.Resampling.NEAREST), box)
    if faces:
        masked = str(Path(path).with_name(Path(path).stem + "-masked.jpg"))
        picture.save(masked, quality=92)
        return masked, len(faces)
    return path, 0


def signoff(day=None):
    day = day or datetime.now(NEWS_TIMEZONE).date()
    return f"{BRAND}{day.month}月{day.day}日报道"
