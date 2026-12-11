"""Publish selected Vietnam News Brain articles to the Vietnam Facebook Page."""

from argparse import ArgumentParser
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
from uuid import uuid4
from zoneinfo import ZoneInfo

from loguru import logger
from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError

from app.services import mobile_postiz as postiz, news
from app.services import postiz_auto_rules as policy, postiz_site_sync as site
from app.utils import utils

HOST = "yuenan.com"
ZONE = ZoneInfo("Asia/Ho_Chi_Minh")
DAILY_LIMIT = 10
MAX_PICTURES = 5
CHINA = re.compile(r"中[国國](?:籍|人|公民|游客|遊客|旅客|商人|投资[者人]|投資[者人]|公司|企[业業])|中[资資企]")
VIETNAM = re.compile(r"越南|越共|河内|河內|胡志明市|岘港|峴港|海防|清化|广宁|廣寧|顺化|順化|庆和|慶和|"
                     r"老街|同奈|得乐|得樂|安江|北宁|北寧|义安|義安|Vietnam", re.I)
POLITICS = re.compile(r"(?:国会|國會|政府|中央|政治局|总书记|總書記|国家主席|國家主席|总理|總理|越共)"
                      r".{0,28}(?:选举|選舉|任命|辞职|辭職|罢免|罷免|通过|通過|表决|表決|批准|决议|決議|改组|改組|签署|簽署|国事访问|國事訪問|出席.{0,10}峰会)")
IMPACT = re.compile(r"疏散|撤离|撤離|救援|停课|停課|关闭|關閉|关闭机场|交通中断|交通中斷|伤亡|傷亡|"
                    r"受伤|受傷|死亡|遇难|遇難|受灾|受災|被困|失联|失聯|红色预警|紅色預警|发出警报|發出警報")
DEVELOPMENT = re.compile(r"获救|獲救|疏散|起诉|起訴|判决|判決|宣布取消|恢复运营|恢復運營|"
                         r"(?:\d+|[一二三四五六七八九十百千]+)\s*(?:人|名)(?:死亡|遇难|遇難|受伤|受傷|失联|失聯)")
EMPTY = "没有可用的原稿配图"
FACEBOOK_TAG = "#越南中文社"
FACEBOOK_PARAGRAPH_LENGTH = 120
URL_IN_TEXT = re.compile(r"(?:https?://|\bwww\.)[^\s<>《》【】〈〉「」『』“”‘’。！？；，、（）]+", re.I)
LINK_LABEL = re.compile(r"(?:查看|阅读)?(?:原文|全文|来源|链接|相关报道)\s*[:：]?$")


def topic(title, summary=""):
    lead = title + "\n" + policy._lead(summary)
    if policy.OLD.search(title) or policy.DRILL_OR_PLAN.search(title):
        return ""
    if VIETNAM.search(lead) and policy.breaking_focus(title, summary) and IMPACT.search(lead):
        return "灾难突发"
    if CHINA.search(lead):
        return "涉华"
    if VIETNAM.search(lead) and POLITICS.search(lead):
        return "重大时政"
    return ""


def _candidates(db, moment, since):
    floor = max(moment - timedelta(hours=24), since).astimezone(timezone.utc).isoformat(timespec="seconds")
    rows = db.execute("""SELECT o.id,o.event_id,o.title,o.url,o.published_at,e.summary
        FROM outputs o JOIN events e ON e.id=o.event_id
        WHERE o.published_at>=? AND e.merged_into IS NULL
        ORDER BY o.published_at DESC,o.id DESC""", (floor,)).fetchall()
    candidates = []
    for row in rows:
        entry = dict(row)
        entry["topic"] = topic(entry["title"], entry["summary"])
        entry["url"] = site.canonical(entry["url"], host=HOST)
        if entry["topic"] and entry["url"] and (at := policy.stamp(entry["published_at"])) and since <= at <= moment:
            candidates.append(entry)
    return sorted(candidates, key=lambda row: (row["topic"] == "灾难突发", row["published_at"]), reverse=True)


def _cover(title, photo, destination):
    resource = Path(utils.resource_dir())
    font_path = resource / "fonts" / news.NEWS_TITLE_FONT
    size = (1080, 1350)
    with Image.open(resource / "public" / "yuenan-news-background.png") as template:
        background = template.convert("RGB").resize(size, Image.Resampling.LANCZOS)
    # Overlap the real photo and brand plate rather than putting a rule between them.
    picture = ImageOps.fit(photo.convert("RGB"), (size[0], 1040), Image.Resampling.LANCZOS, centering=(0.5, 0.35))
    mask = Image.new("L", (1, picture.height))
    transition_start = 610
    curve = [min(1.0, max(0.0, (row - transition_start) / (picture.height - transition_start - 1)))
             for row in range(picture.height)]
    mask.putdata([round(255 * (1 - x * x * (3 - 2 * x))) for x in curve])
    background.paste(picture, (0, 0), mask.resize(picture.size))
    with Image.open(resource / "public" / "yuenan-news-overlay.png") as asset:
        logo = asset.convert("RGBA")
        logo = logo.crop(logo.getbbox())
        logo.thumbnail((275, 136), Image.Resampling.LANCZOS)
        background.paste(logo, (36, 30), logo)
    draw = ImageDraw.Draw(background)
    for font_size in range(104, 35, -2):
        font = ImageFont.truetype(str(font_path), font_size)
        lines = news._wrap(title, font, size[0] - 104)
        if lines and len(lines) <= 4 and len(lines) * (font_size + 10) <= 356 and all(
                font.getlength(line) <= size[0] - 104 for line in lines):
            break
    else:
        raise policy.AutoReject("标题过长，无法在封面完整显示")
    top = size[1] - 65 - len(lines) * (font_size + 10)
    for index, line in enumerate(lines):
        draw.text((52, top), line, font=font, fill="#FFFDF5" if index == 0 else "#FFE062",
                  stroke_width=4, stroke_fill="#130B0A", anchor="lt")
        top += font_size + 10
    background.save(destination, quality=93, optimize=True)


def facebook_caption(title, body):
    """Keep the source wording and make each paragraph easy to scan on a phone."""
    headline = URL_IN_TEXT.sub("", title).strip()
    paragraphs = [headline] if headline else []
    for line in body.splitlines():
        had_url = bool(URL_IN_TEXT.search(line))
        text = URL_IN_TEXT.sub("", line).replace(FACEBOOK_TAG, "").strip()
        if had_url:
            text = LINK_LABEL.sub("", text.rstrip(" \t（(【[:：")).strip()
        if (not text or text == headline or LINK_LABEL.fullmatch(text)
                or (had_url and not text.strip("。！？；，、：:()（）[]【】"))):
            continue
        current = ""
        for sentence in re.split(r"(?<=[。！？；])(?=[^。！？；”’」』）])", text):
            if current and len(current) + len(sentence) > FACEBOOK_PARAGRAPH_LENGTH:
                paragraphs.append(current)
                current = ""
            current += sentence.strip()
        if current:
            paragraphs.append(current)
    return "\n\n".join([*paragraphs, FACEBOOK_TAG])


def _newsroom_article(candidate, moment, since, destination):
    post = site._read_post(candidate["url"], host=HOST)
    at = site.published_at(post)
    title = news._plain(post["title"]["rendered"])
    body = news._plain(post["content"]["rendered"])
    if not at or not max(since, moment - timedelta(hours=24)) <= at <= moment or not title or len(body) < 40:
        raise policy.AutoReject("公开原稿的内容或时间不符合发布条件")
    if not topic(title, body):
        raise policy.AutoReject("公开原稿不属于越南自动发布范围")
    pictures = []
    seen = set()
    featured = post.get("_embedded", {}).get("wp:featuredmedia", [])
    photo_urls = [item["source_url"] for item in featured if isinstance(item, dict) and item.get("source_url")]
    photo_urls += news._image_urls(news._HTML(post["content"]["rendered"]).root, candidate["url"])
    for url in list(dict.fromkeys(photo_urls))[:8]:
        try:
            content, _ = news._fetch(url, limit=12_000_000, timeout=(3, 6))
            with Image.open(BytesIO(content)) as source:
                if min(source.size) < 240 or source.width * source.height > 24_000_000:
                    continue
                photo = ImageOps.exif_transpose(source).convert("RGB")
        except (news.NewsImportError, UnidentifiedImageError, Image.DecompressionBombError, OSError):
            continue
        fingerprint = sha256(ImageOps.fit(photo, (48, 48)).tobytes()).digest()
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        if not pictures:
            path = destination / "01-cover.jpg"
            _cover(title, photo, path)
        else:
            path = destination / f"{len(pictures) + 1:02}-original.jpg"
            photo.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
            photo.save(path, quality=91, optimize=True)
        pictures.append(path)
        if len(pictures) >= MAX_PICTURES:
            break
    if not pictures:
        raise policy.AutoReject(EMPTY)
    return title, body, pictures


def _ledger(db):
    db.execute("""CREATE TABLE IF NOT EXISTS vn_brain_facebook (
        event_id INTEGER NOT NULL, url TEXT PRIMARY KEY, lead TEXT NOT NULL,
        day TEXT NOT NULL, publication_id TEXT NOT NULL, sent_at TEXT NOT NULL
    )""")


def _new_development(title, body, previous):
    lead = title + "\n" + policy._lead(body)
    return bool(set(DEVELOPMENT.findall(lead)) - set(DEVELOPMENT.findall(previous)))


def _reserve(candidate, title, body, channel, moment):
    record_id = uuid4().hex
    day = moment.astimezone(ZONE).date().isoformat()
    stamp = moment.astimezone(timezone.utc).isoformat()
    with closing(postiz._db()) as db, db:
        _ledger(db)
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT COUNT(*) FROM vn_brain_facebook WHERE day=?", (day,)).fetchone()[0] >= DAILY_LIMIT:
            return None
        if db.execute("SELECT 1 FROM publications WHERE content_id=? AND channel=?",
                      (candidate["url"], channel["id"])).fetchone():
            return None
        prior = db.execute("SELECT lead,sent_at FROM vn_brain_facebook WHERE event_id=? ORDER BY sent_at DESC LIMIT 1",
                           (candidate["event_id"],)).fetchone()
        if prior and (moment - policy.stamp(prior["sent_at"]) < timedelta(minutes=15)
                      or not _new_development(title, body, prior["lead"])):
            return None
        similar = db.execute("""SELECT title FROM publications WHERE channel=? AND created_at>=?
            AND content_id LIKE ? AND content_id!=?""",
            (channel["id"], (moment - timedelta(hours=24)).astimezone(timezone.utc).isoformat(),
             "https://" + HOST + "/news-%", candidate["url"])).fetchall()
        if not prior and any(policy.similar(row["title"], title) for row in similar):
            return None
        db.execute("""INSERT INTO publications
            (id,content_id,channel,state,created_at,platform,account_name,actor_name,title,updated_at)
            VALUES (?,?,?,'sending',?,'facebook',?,'越南新闻大脑',?,?)""",
            (record_id, candidate["url"], channel["id"], stamp, channel["name"], title, stamp))
        db.execute("INSERT INTO publication_events(publication_id,state,created_at) VALUES (?,'sending',?)",
                   (record_id, stamp))
        db.execute("INSERT INTO vn_brain_facebook VALUES(?,?,?,?,?,?)",
                   (candidate["event_id"], candidate["url"], title + "\n" + policy._lead(body), day, record_id, stamp))
    return record_id


def _refresh_receipts(channel_id):
    with closing(postiz._db()) as db:
        _ledger(db)
        rows = db.execute("""SELECT p.* FROM publications p JOIN vn_brain_facebook a ON a.publication_id=p.id
            WHERE p.channel=? AND p.state IN ('sending','submitted','unconfirmed') LIMIT 50""", (channel_id,)).fetchall()
    postiz._refresh(rows)


def run(moment=None, *, publish=False):
    if os.environ.get("KPOS_WORKSPACE") != "vn":
        raise ValueError("Vietnam workspace required")
    moment = moment or datetime.now(ZONE)
    since = policy.stamp(os.environ.get("KPOS_VN_BRAIN_FB_AFTER"))
    snapshot = Path(os.environ["KPOS_VN_BRAIN_SNAPSHOT"]).resolve().as_uri()
    with closing(sqlite3.connect(snapshot + "?mode=ro&immutable=1", uri=True)) as db:
        db.row_factory = sqlite3.Row
        if dict(db.execute("SELECT key,value FROM snapshot")).get("site") != "https://yuenan.com":
            raise ValueError("Vietnam News Brain snapshot required")
        candidates = _candidates(db, moment, since or moment - timedelta(hours=24))
    if not publish:
        return {"state": "plan", "candidates": [{key: row[key] for key in ("title", "url", "topic")} for row in candidates[:10]]}
    secret, channels = postiz._config()
    if not (since and channels.get("facebook") and (secret or postiz.facebook_direct.enabled()) and postiz._enabled()):
        return {"state": "disabled"}
    channel_id = channels["facebook"]
    with postiz._client(secret) as client:
        channel = next(iter(postiz._channels(client, {"facebook": channel_id})), None)
    if not channel:
        return {"state": "authorization_required"}
    _refresh_receipts(channel_id)
    for candidate in candidates:
        with closing(postiz._db()) as db:
            if db.execute("SELECT 1 FROM publications WHERE content_id=? AND channel=?",
                          (candidate["url"], channel_id)).fetchone():
                continue
        with TemporaryDirectory(prefix="vn-brain-cover-") as scratch:
            try:
                title, body, pictures = _newsroom_article(candidate, moment, since, Path(scratch))
            except (policy.AutoReject, news.NewsImportError) as exc:
                logger.info("Vietnam Facebook candidate {} deferred: {}", candidate["id"], str(exc))
                continue
            record_id = _reserve(candidate, title, body, channel, moment)
            if not record_id:
                continue
            message = facebook_caption(title, body)
            postiz._send(record_id, secret, channel, message, None, [], "", None,
                         require_pictures=True, prepared_pictures=pictures,
                         can_publish=lambda: postiz._config()[1].get("facebook") == channel_id)
            with closing(postiz._db()) as db:
                receipt = db.execute("SELECT * FROM publications WHERE id=?", (record_id,)).fetchone()
            return {"state": receipt["state"], "article": candidate["url"], "receipt": record_id}
    return {"state": "no_eligible_article"}


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    print(json.dumps(run(publish=args.publish), ensure_ascii=False))
