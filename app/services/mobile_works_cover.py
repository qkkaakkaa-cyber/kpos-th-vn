"""作品封面用哪张图：先找同一事件的真实新闻图，限时找不到就用一张原片画面。

优先用搜到的同一事件新闻图；到时限还没有，就用一张原片画面。

搜图和抽帧并行：先到新闻大脑找同一事件的配图，没有合适的图再搜可信媒体，优先用没有水印的外网图。
从启动算最多 SEARCH_SECONDS 秒，到点用原片的帧，晚到的搜图结果不会覆盖封面。
两种结果都交给原来的封面模板去排标题、日期和标签。
"""

from __future__ import annotations

import io
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urljoin, urlsplit

from loguru import logger

from app.services.news_country import IS_VIETNAM, SITE_HOST, VIETNAM_MEDIA

SEARCH_SECONDS = 20.0           # 封面搜图的默认及最长时限
MAX_DOWNLOADS = 3               # 最多看几张候选图
MIN_SIDE = 320                  # 再小就没法用了
MAX_UPSCALE = 2.0               # 按封面上实际展示的大小算，最多放大到 2 倍
SHOWN = (1080, 1300)            # 单图在竖版封面上的展示区（宽 × 高）
MAX_FACE = 0.42                 # 脸高超过画面的这个比例就算「脸铺满」，不用
MIN_RATIO, MAX_RATIO = 0.56, 2.2  # 构图：太扁的横幅、太长的长图都不要
PANELS = (1080, 1300)           # 原封面模板的照片区：模板自己从 715 起往下渐隐进紫色底、盖扫描线
TOP = 480                       # 多图时上面那张全景的高度
SEAM = 72                       # 两张图交界处互相渐变的宽度
MAX_CROP = 0.4                  # 横图为了多占画面最多裁掉这么多宽度
_STOCK = re.compile(r"资料图|示意图|档案照|资料照|设计图|效果图|ภาพประกอบ|แฟ้มภาพ|ภาพจาก ?ai|file ?photo|illustration|stock",
                    re.I)
_NOT_PHOTO = re.compile(r"logo|default|placeholder|avatar|icon|sprite|banner|\.svg|\.gif", re.I)
_BLOCKED_STATES = {"filtered", "facebook_lead", "facebook_post"}
_GENERIC_TERMS = {"泰国", "中国", "警方", "警察", "男子", "女子", "官方", "新闻", "案件", "事件",
                  "ไทย", "ประเทศไทย", "จีน", "ตำรวจ", "ข่าว", "ชาย", "หญิง", "คดี"}


# ---------- 审核那一次调用里顺带给出的检索词 ----------

def search_plan(payload):
    """模型在同一次审核里给的检索词：中文词、泰文词、事件日期。写得不规范的一律丢掉。"""
    if not isinstance(payload, dict):
        return {"terms": [], "thai": [], "event_date": ""}

    def words(key, limit):
        values = payload.get(key)
        found = []
        for value in values if isinstance(values, list) else []:
            word = " ".join(str(value).split()) if isinstance(value, str) else ""
            if 2 <= len(word) <= 30 and word not in found:
                found.append(word)
        return found[:limit]

    match = re.fullmatch(r"(\d{1,2})月(\d{1,2})日", str(payload.get("event_date") or "").strip())
    return {"terms": words("terms", 5), "thai": words("thai", 3), "event_date": match.group(0) if match else ""}


def extra_choices(payload):
    """除了人物帧和现场帧之外，模型另外挑的 0 到 2 帧（动作细节、主体等）。"""
    return [item for item in payload if isinstance(item, dict)][:2] if isinstance(payload, list) else []


def event_day(label, uploaded):
    """「X月X日」落到具体哪一天：取上传日当年，落在未来就算去年。"""
    match = re.fullmatch(r"(\d{1,2})月(\d{1,2})日", str(label or ""))
    if not match:
        return None
    for year in (uploaded.year, uploaded.year - 1):
        try:
            day = date(year, int(match[1]), int(match[2]))
        except ValueError:
            return None
        if day <= uploaded + timedelta(days=1):
            return day
    return None


def _window(day, uploaded):
    """报道应该出现的日期范围：知道事件日就卡在它前后；不知道就只认上传前几天的报道。"""
    if day:
        return day - timedelta(days=1), day + timedelta(days=4)
    return uploaded - timedelta(days=5), uploaded + timedelta(days=1)


def _published(value):
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)).astimezone(timezone(timedelta(hours=7))).date()


# ---------- 新闻大脑：同一事件的报道配图 ----------

def _headline_terms(headlines, terms):
    """Find independent anchors in the visible headline, never body or cluster search text."""
    from app.services.news_brain import search_text

    titles = [" ".join(search_text(title).split()) for title in headlines if title]
    matches = []
    for term in sorted(set(terms), key=lambda term: (-len(term), term)):
        needle = search_text(term)
        if (needle and needle not in _GENERIC_TERMS and any(needle in title for title in titles)
                and not any(needle in search_text(match) for match in matches)):
            matches.append(term)
    return matches


def _specific_headline(matches):
    if len(matches) >= 2:
        return True
    # A Thai query can arrive as one phrase that already combines the action and location.
    return any(len({word for word in term.split()
                    if len(word) >= 3 and word.casefold() not in _GENERIC_TERMS}) >= 2
               for term in matches)


def brain_candidates(db, plan, day, uploaded, *, limit=12):
    """事件搜索只负责召回；事件名和具体配图报道的标题都要对得上。"""
    from app.services import news_brain

    terms = [*plan["terms"], *plan["thai"]]
    hits = {}
    for term in terms:
        try:
            rows = news_brain.events(db, q=term, limit=25)
        except Exception:
            continue
        for row in rows:
            hits.setdefault(row["id"], (row, set()))[1].add(term)
    start, end = _window(day, uploaded)
    found = []
    for event_id, (row, _) in sorted(hits.items(), key=lambda item: -len(item[1][1])):
        event_matches = _headline_terms((row.get("title"), row.get("topic"), row.get("topic_native")), terms)
        if not _specific_headline(event_matches):
            continue
        for source in news_brain.sources(db, event_id, limit=20):
            published = _published(source.get("published_at") or source.get("first_seen"))
            image = str(source.get("image_url") or "")
            headlines = (source.get("title"), source.get("title_zh"))
            title = " ".join(label for label in headlines if label)
            matched = _headline_terms(headlines, terms)
            if (source.get("state") in _BLOCKED_STATES or not published or not start <= published <= end
                    or not _specific_headline(matched) or _STOCK.search(title)
                    or (image and _NOT_PHOTO.search(urlsplit(image).path))):
                continue
            found.append({"image": image, "url": str(source.get("url") or ""), "outlet": str(source.get("outlet") or ""),
                          "published": published.isoformat(), "event_id": event_id,
                          "event_title": str(row.get("title") or ""), "matched": sorted(matched), "via": "brain"})
    # 有配图的排前面；没配图的留着，时间够再去原始报道页里取。
    found.sort(key=lambda item: (not item["image"], -len(item["matched"]), item["published"]), reverse=False)
    return found[:limit]


def _trusted(url):
    from app.services import news_deep

    host = (urlsplit(url).hostname or "").removeprefix("www.")
    sites = (SITE_HOST, *VIETNAM_MEDIA) if IS_VIETNAM else news_deep.LOCAL_MEDIA
    return any(host == site or host.endswith("." + site) for site in sites)


def page_image(url, fetch):
    """原始报道页的题图（og:image）。只读可信媒体的页面。"""
    if not _trusted(url):
        return ""
    page = fetch(url, 600_000).decode("utf-8", errors="replace")
    for pattern in (r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)',
                    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']'):
        if match := re.search(pattern, page, re.I):
            image = urljoin(url, match.group(1).replace("&amp;", "&"))
            return "" if _NOT_PHOTO.search(urlsplit(image).path) else image
    return ""


def web_candidates(plan, day, uploaded, search, *, timeout):
    """大脑里没有这件事时，到可信媒体里补搜原始报道。标题要对得上泰文检索词，日期要在范围内。"""
    from app.services import news_deep

    if len(plan["thai"]) < 1:
        return []
    start, end = _window(day, uploaded)
    found = []
    sites = (SITE_HOST, *VIETNAM_MEDIA) if IS_VIETNAM else news_deep.LOCAL_MEDIA
    for row in search(" ".join(plan["thai"][:2]), limit=6, sites=sites, timeout=timeout):
        published = _published(row.get("date"))
        title = str(row.get("title") or "")
        matched = _headline_terms((title,), plan["thai"])
        if (not published or not start <= published <= end or not _specific_headline(matched)
                or _STOCK.search(title) or not _trusted(row["url"])):
            continue
        found.append({"image": "", "url": row["url"], "outlet": str(row.get("site") or urlsplit(row["url"]).hostname),
                      "published": published.isoformat(), "event_id": None, "event_title": title,
                      "matched": matched, "via": "web"})
    return found


# ---------- 图够不够格 ----------

def upscale(width, height):
    """这张图放到封面上要放大多少倍。宽图整张铺满宽度；竖图铺满展示区。"""
    if width / height > SHOWN[0] / SHOWN[1]:
        return SHOWN[0] / width
    return max(SHOWN[0] / width, SHOWN[1] / height)


def _blockiness(gray):
    """JPEG 压得狠的图，8 像素一格的边界上亮度跳变会明显大于格子里面。"""
    width, height = gray.size
    if width < 64 or height < 16:
        return 1.0
    pixels = gray.load()
    edge = inner = 0.0
    edges = inners = 0
    for y in range(0, height, max(1, height // 48)):
        for x in range(1, width):
            step = abs(pixels[x, y] - pixels[x - 1, y])
            if x % 8 == 0:
                edge, edges = edge + step, edges + 1
            else:
                inner, inners = inner + step, inners + 1
    return (edge / max(1, edges)) / max(0.5, inner / max(1, inners))


def quality(data, *, faces=None):
    """按封面上实际展示的大小判断：清楚、放大后不糊、没有明显压缩痕迹、脸不铺满才用。

    小图也可以：只要适度放大（最多 MAX_UPSCALE 倍）后仍然清楚。返回 (图, 评分)；不合格返回 (None, 原因)。
    """
    from PIL import Image, ImageFilter, ImageOps, ImageStat

    try:
        with Image.open(io.BytesIO(data)) as source:
            image = ImageOps.exif_transpose(source).convert("RGB")
    except Exception:
        return None, "不是图片"
    if min(image.size) < MIN_SIDE:
        return None, "太小"
    if not MIN_RATIO <= image.width / image.height <= MAX_RATIO:
        return None, "比例不合适"
    factor = upscale(*image.size)
    if factor > MAX_UPSCALE:
        return None, "放大太多"
    gray = image.convert("L")
    small = gray.resize((256, max(1, round(256 * image.height / image.width))))
    if ImageStat.Stat(small).stddev[0] < 18:
        return None, "近乎纯色，像图形或占位图"
    # 在原始像素上量细节：放大得越多，要求原图越锐。
    sharp = ImageStat.Stat(gray.filter(ImageFilter.FIND_EDGES)).mean[0]
    # 门槛是拿真实旧封面里的照片量出来的：不放大时清楚的图约 4–13，放大 1.5 倍需要的原图约 8–19，
    # 明显糊的（高斯 2.5）只有 3–4；压得很狠的 JPEG 块状比约 2.1–2.9，正常约 1.0。
    need = 3.5 + 6.0 * max(0.0, factor - 1)
    if sharp < need:
        return None, "放大后会糊"
    if factor > 1.15 and _blockiness(gray) > 1.7:
        return None, "压缩痕迹明显"
    if faces is None:
        from app.services.news_focus import detect_faces as faces
    try:
        tallest = max((bottom - top for _, top, _, bottom, _ in faces(image)), default=0)
    except Exception:
        tallest = 0
    if tallest / image.height > MAX_FACE:
        return None, "脸铺满画面"
    return image, image.width * image.height / max(1.0, factor)       # 都合格时，用大的


_real_quality = quality


def _usable_photos(candidates, fetch, still_time):
    found = []
    for item in candidates[:MAX_DOWNLOADS]:
        if not still_time():
            break
        try:
            image_url = item["image"] or page_image(item["url"], fetch)
            if not image_url or not still_time():
                continue
            picture, score = quality(fetch(image_url))
        except Exception as exc:
            logger.info(f"work cover: candidate unavailable ({type(exc).__name__})")
            continue
        if picture is not None:
            found.append((picture, score, {**item, "image": image_url}))
    return found


def _prefer_clean_web_photo(candidates, timeout):
    from app.services import news_deep

    if not candidates:
        return None
    prompt = (
        "逐张检查是否有后加的水印、媒体台标或平台角标。画面里实物上的字不算。"
        "0=没有水印，1=有小水印，2=水印遮挡主体或大面积覆盖。"
        '按标注的编号只输出JSON，例如 {"watermarks":{"1":0,"2":1,"3":2}}。'
    )
    marks = {}
    if timeout >= 1.0:
        images = [(str(index), candidate[0]) for index, candidate in enumerate(candidates, 1)]
        try:
            result = news_deep._vision_json(prompt, images, max_tokens=400, timeout=timeout, attempts=1)
            if isinstance(result, dict) and isinstance(result.get("watermarks"), dict):
                marks = result["watermarks"]
        except Exception as exc:
            logger.info(f"work cover: watermark check unavailable ({type(exc).__name__})")
    ranked = []
    for index, candidate in enumerate(candidates, 1):
        mark = marks.get(str(index))
        if type(mark) is not int or mark not in (0, 1):
            continue
        ranked.append((mark, -candidate[1], index, candidate))
    return min(ranked)[-1] if ranked else None


def find_event_photo(plan, uploaded, target, *, seconds=SEARCH_SECONDS, read=None, fetch=None, search=None,
                     abandoned=None):
    """限时找一张同一事件的真实新闻图，存到 target。返回来源信息；找不到或超时返回 None。

    每个来源最多检查 MAX_DOWNLOADS 张。大脑里没有合格图时补搜一次外网。
    ``abandoned`` 被置位说明封面已经出了，这里就不再落盘。
    """
    began = time.monotonic()
    left = lambda: seconds - (time.monotonic() - began)
    still_time = lambda: left() > 0.3 and (abandoned is None or not abandoned.is_set())
    if len(plan["terms"]) + len(plan["thai"]) < 2:
        return None
    if read is None:
        from app.services import news_brain

        if news_brain.browsing_workspace():
            read = news_brain.read
    if fetch is None:
        from app.services import news

        def fetch(url, limit=12_000_000):
            return news._fetch(url, limit, timeout=(1.5, max(0.5, min(3.0, left()))))[0]
    day = event_day(plan["event_date"], uploaded)
    candidates = []
    try:
        if read is not None:
            candidates, _ = read(brain_candidates, plan, day, uploaded)
    except Exception as exc:
        logger.info(f"work cover: brain unavailable ({type(exc).__name__})")
    photos = _usable_photos(candidates, fetch, still_time)
    best = max(photos, key=lambda item: item[1], default=None)
    if best is None and search is not None and left() > 0.5 and still_time():
        try:
            external = web_candidates(plan, day, uploaded, search, timeout=min(7.0, max(1.0, left() - 7.0)))
            photos = _usable_photos(external, fetch, still_time)
            best = _prefer_clean_web_photo(photos, min(10.0, left() - 0.5))
        except Exception as exc:
            logger.info(f"work cover: media search unavailable ({type(exc).__name__})")
    if best is None or left() < 0 or (abandoned is not None and abandoned.is_set()):
        return None
    picture, _, credit = best
    picture.thumbnail((2160, 2160))
    picture.save(target, format="JPEG", quality=93)
    return {key: credit[key] for key in ("outlet", "url", "image", "published", "event_id", "event_title", "matched", "via")}


# ---------- 原片里的几帧拼成一张 ----------

def _signature(image):
    return [value for pixel in image.convert("RGB").resize((16, 16)).getdata() for value in pixel]


def distinct(images, threshold=14):
    """画面几乎一样的只留第一张：素材有几张算几张，不为凑数重复。"""
    kept, marks = [], []
    for image in images:
        mark = _signature(image)
        if all(sum(abs(a - b) for a, b in zip(mark, other)) / len(mark) >= threshold for other in marks):
            kept.append(image)
            marks.append(mark)
    return kept


def _ramp(length, start, end, rising):
    """一条 0..1 的渐变：start 之前和 end 之后是平的，中间线性过渡。"""
    import numpy as np

    position = np.arange(length, dtype=np.float32)
    value = np.clip((position - start) / max(1, end - start), 0, 1)
    return value if rising else 1 - value


def blend(images):
    """把 1 到 4 张图融成一张 1080×1300 的照片，交给原封面模板当「那张照片」用。

    图和图之间互相渐变，没有硬缝。往下渐隐进紫色底、盖扫描线、排标题都由原模板做，
    所以出来的位置和观感就是标准封面。
    """
    import numpy as np
    from PIL import Image, ImageFilter, ImageOps

    from app.services import news
    from app.services.news_country import BACKGROUND
    from app.services.news_focus import crop_centering
    from app.utils import utils

    images = images[:4]
    if not images:
        raise ValueError("没有可用的画面")
    width, height = PANELS

    def fit(image, size, fallback=(0.5, 0.4)):
        fitted = ImageOps.fit(image, size, Image.Resampling.LANCZOS,
                              centering=crop_centering(image, size, fallback=fallback))
        return np.asarray(fitted, np.float32)

    colour = np.zeros((height, width, 3), np.float32)
    cover = np.zeros((height, width, 1), np.float32)

    def lay(pixels, left, top, alpha):
        h, w = pixels.shape[:2]
        colour[top:top + h, left:left + w] += pixels * alpha
        cover[top:top + h, left:left + w] += alpha

    if len(images) == 1:
        # 单图保持比例，最多裁掉 MAX_CROP 的宽度。横图的下沿用同一画面的色彩延伸，
        # 紫底只由标准封面模板从 715 淡到 1300，避免叠两次渐变、让画面过早消失。
        ratio = images[0].width / images[0].height
        zone = max(1, min(height, round(width / (ratio * (1 - MAX_CROP)))))
        scene = fit(images[0], (width, zone))
        if zone == height:
            return Image.fromarray(scene.astype(np.uint8))
        sharp_to = round(zone * 0.84)
        strip = Image.fromarray(scene[min(zone - 1, round(zone * 0.76)):].astype(np.uint8))
        tail = np.array(strip.resize((width, height - sharp_to), Image.Resampling.LANCZOS)
                        .filter(ImageFilter.GaussianBlur(width * 0.025)), dtype=np.float32)
        mix_rows = zone - sharp_to
        keep = _ramp(mix_rows, 0, mix_rows, False).reshape(-1, 1, 1)
        tail[:mix_rows] = scene[sharp_to:] * keep + tail[:mix_rows] * (1 - keep)
        return Image.fromarray(np.concatenate((scene[:sharp_to], tail)).clip(0, 255).astype(np.uint8))
    else:
        # 多图：四张是四宫格（上两张、下两张）；三张是上面一张全景、下面两张；两张是上下各一张。
        # 交界处互相渐变，没有硬缝。下面一排大半在模板的渐隐区和标题后面，主体尽量放在上半截。
        half = SEAM // 2
        rows = [images[:2], images[2:]] if len(images) == 4 else [images[:1], images[1:]]
        bands = [(0, TOP + half), (TOP - half, height)]
        for row, (top, bottom) in zip(rows, bands):
            tall = bottom - top
            down = (_ramp(tall, 0, SEAM, True) if top else _ramp(tall, tall - SEAM, tall, False)).reshape(-1, 1, 1)
            cell = round((width + SEAM * (len(row) - 1)) / len(row))
            for index, image in enumerate(row):
                left = min(width - cell, index * (cell - SEAM))
                across = np.ones(cell, np.float32)
                if index > 0:
                    across *= _ramp(cell, 0, SEAM, True)
                if index < len(row) - 1:
                    across *= _ramp(cell, cell - SEAM, cell, False)
                lay(fit(image, (cell, tall), fallback=(0.5, 0.22) if top else (0.5, 0.4)), left, top,
                    down * across.reshape(1, -1, 1))
    photo = colour / np.maximum(cover, 1e-3)
    alpha = np.clip(cover, 0, 1)
    if float(alpha.min()) < 0.999:           # 只有没铺满的地方才需要底图
        background, _ = news._logo_free_background(
            Path(utils.public_dir()) / BACKGROUND, news.NEWS_COVER_SIZE)
        base = np.asarray(background.crop((0, 0, width, height)), np.float32)
        photo = base * (1 - alpha) + photo * alpha
    return Image.fromarray(np.clip(photo, 0, 255).astype(np.uint8))


def grid(images):
    """2 到 4 张不同的画面融成一块；少于两张说明不该走拼图。"""
    if len(images) < 2:
        raise ValueError("拼图至少要两张不同的画面")
    return blend(images)


def is_wide(image):
    """比封面的照片区更扁的图。直接交给模板会只占上面一小条，所以先在这里铺满再渐隐。"""
    return image.width / image.height > PANELS[0] / PANELS[1] + 0.01


def capture_single_frame(folder, movie, picks, capture, *, landscape=False):
    """Try the subject first, then a backup frame if it cannot be extracted."""
    from PIL import Image

    with TemporaryDirectory(dir=folder) as temp:
        scratch = Path(temp)
        frame = scratch / "cover-frame.jpg"
        for pick in picks:
            try:
                frame.unlink(missing_ok=True)
                capture(movie, scratch, pick)
                with Image.open(frame) as image:
                    picture = image.convert("RGB")
                if not landscape and is_wide(picture):
                    blend([picture]).save(frame, format="JPEG", quality=95)
                frame.replace(Path(folder) / "cover-frame.jpg")
                return "scene", 1
            except Exception as exc:
                logger.info(f"work cover: frame unavailable ({type(exc).__name__})")
    return "neutral", 0


# ---------- 两条路并行 ----------

def choose(folder, movie, result, times, *, landscape, uploaded, works, seconds=SEARCH_SECONDS,
           find=find_event_photo, search=None):
    """Return the source and details for one news photo or one original frame."""
    folder = Path(folder)
    began = time.monotonic()
    detail = {"kind": "neutral", "frames": 0, "search": "off", "frames_seconds": 0.0, "total_seconds": 0.0}
    review_state = result["review"]["state"]
    if review_state not in ("pass", "look"):
        return "neutral", detail

    plan = search_plan(result.get("cover_search"))
    photo = folder / f".event-photo-{time.monotonic_ns()}.jpg"
    abandoned = threading.Event()
    hunting = pool = None
    if review_state == "pass" and not landscape and seconds > 0 and len(plan["terms"]) + len(plan["thai"]) >= 2:
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="works-cover-search")
        hunting = pool.submit(find, plan, uploaded, photo, seconds=seconds, search=search, abandoned=abandoned)
        # 晚到的搜图不留东西：封面已经出了之后才写下来的图，线程自己收走。
        hunting.add_done_callback(lambda _: abandoned.is_set() and photo.unlink(missing_ok=True))
        pool.shutdown(wait=False)

    # Keep a single frame ready while searching for an event photo.
    source, frames = "neutral", 0
    candidates = [result.get("cover"), result.get("cover_context"), *extra_choices(result.get("cover_extra"))]
    if review_state == "look":
        # Whole-video review stays open. Only use a frame explicitly cleared for the cover.
        safe = result.get("safe_cover_frames")
        approved = {frame for frame in safe if type(frame) is int} if isinstance(safe, list) else set()
        candidates = [item for item in candidates if isinstance(item, dict)
                      and type(item.get("frame")) is int and item["frame"] in approved]
    try:
        used, picks = set(), []
        for item in candidates:
            pick = works._cover_choice(item, times)
            if pick is not None and pick[0] not in used:
                used.add(pick[0])
                picks.append(pick)
        source, frames = capture_single_frame(folder, movie, picks, works._capture_cover_frame, landscape=landscape)
    except Exception as exc:
        logger.warning(f"work cover frames unavailable ({type(exc).__name__})")
    detail.update(kind="frames" if frames else "neutral", frames=frames,
                  frames_seconds=round(time.monotonic() - began, 2))

    # 唯一的决策点：优先用搜到的新闻图。帧准备好时搜图还没回来，就把它剩下的时限等完
    # （从启动算最多 seconds 秒），到点还没有就用原片的帧，不再等。
    if hunting is not None:
        credit = None
        try:
            credit = hunting.result(timeout=max(0.0, seconds - (time.monotonic() - began)))
            detail["search"] = "hit" if credit else "none"
        except FutureTimeout:
            detail["search"] = "not_ready"
        except Exception as exc:
            detail["search"] = type(exc).__name__
        abandoned.set()                      # 之后搜图线程不再落盘
        if credit and photo.is_file():
            source = "scene"
            try:
                from PIL import Image

                with Image.open(photo) as image:
                    picture = image.convert("RGB")
                if is_wide(picture):                 # 横图先铺满照片区，不然只占上面一小条
                    blend([picture]).save(photo, format="JPEG", quality=95)
            except Exception as exc:
                logger.info(f"work cover: event photo kept as is ({type(exc).__name__})")
            photo.replace(folder / "cover-frame.jpg")
            detail.update(kind="event_photo", frames=1, credit=credit)
        elif hunting.done():
            photo.unlink(missing_ok=True)
    detail["total_seconds"] = round(time.monotonic() - began, 2)
    return source, detail
