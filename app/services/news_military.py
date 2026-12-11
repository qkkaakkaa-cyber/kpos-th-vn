"""Isolated artwork and publishing identity for the Thai military workflow."""

import os
from pathlib import Path
import re
import sqlite3
from contextlib import closing
from unicodedata import normalize

from PIL import Image

OWNER = "MK-1100001"
SOURCE = "armymilitaryforce"
NEWSROOM_BACKGROUND = "thais-military-news-background.png"
FULLSCREEN_OVERLAY = "thais-military-fullscreen-brand.png"
FULLSCREEN_MOTION = "thais-military-fullscreen-brand.mp4"
MOTION_SIZE = (408, 624)
NARRATION_SOURCE_GAIN = 0.25
NARRATION_VOICE_RATE = 0.95
_PROFILE = "KPOS_NEWS_TEMPLATE_PROFILE"
_SIZE = (1080, 1920)


def in_render():
    return os.environ.get("KPOS_WORKSPACE") == "th" and os.environ.get(_PROFILE) == "military"


def is_caption_video(url):
    """Identify the collector's own TikTok source, whose caption is reviewed before rendering."""
    return in_render() and re.fullmatch(rf"https://www\.tiktok\.com/@{SOURCE}/video/[0-9]{{15,23}}/?", url) is not None


CHINA_PUBLICATION_BLOCK = "军事频道涉及中国的内容不发布。"
_MILITARY_SOURCE_PATH = re.compile(rf"/@{SOURCE}/video/([0-9]{{15,23}})/?")
_CHINA_SCOPE = re.compile(
    r"中[国國]|中共|解放[军軍]|对华|對華|涉[华華]|[台臺]海|南海|香港|澳[门門]|神舟[一二三四五六七八九十0-9]|歼[-－]?[0-9]|殲[-－]?[0-9]|"
    r"(?<!อินโด)(?<!อินโด-)จีน|ฮ่องกง|มาเก๊า|ช่องแคบไต้หวัน|"
    r"\b(?:china|chinese|prc|pla(?:af|n|gf)?|cnsa|beijing|hong[ -]?kong|macau|macao|"
    r"taiwan strait|shenzhou|norinco|wing[ -]+loong|caig|"
    r"(?:j|z)[ -]?(?:20|35)[a-z]?|gj[ -]?2|df[ -]?(?:17|21|26|31|41)[a-z]?)\b",
    re.IGNORECASE,
)


def involves_china(*texts):
    return any(_CHINA_SCOPE.search(normalize("NFKC", value)) for value in texts if isinstance(value, str))


def source_description(url):
    from urllib.parse import urlsplit
    from app import paths

    try:
        page = urlsplit(url or "")
        match = _MILITARY_SOURCE_PATH.fullmatch(page.path)
        if page.hostname != "www.tiktok.com" or not match:
            return ""
        database = paths.runtime_root() / "storage" / "tiktok-monitor" / "monitor.sqlite3"
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=2)) as conn:
            row = conn.execute("SELECT description FROM items WHERE handle=? AND id=?",
                               (SOURCE, match[1])).fetchone()
        return row[0] if row else ""
    except (ValueError, sqlite3.Error):
        return ""


def is_work(owner, record):
    return owner == OWNER or record.get("tag") in ("军事", "軍事")


def publication_block(owner, record, request):
    if not is_work(owner, record):
        return ""
    texts = (record.get("title"), request.get("video_subject"), request.get("news_manual_text"),
             request.get("video_script"))
    if involves_china(*texts) or involves_china(source_description(request.get("news_source_url"))):
        return CHINA_PUBLICATION_BLOCK
    return ""


def require_artwork():
    from app.utils import utils

    root = Path(utils.public_dir())
    for name, modes in ((NEWSROOM_BACKGROUND, {"RGB", "RGBA"}), (FULLSCREEN_OVERLAY, {"RGBA"})):
        try:
            with Image.open(root / name) as image:
                if image.size != _SIZE or image.mode not in modes:
                    raise ValueError("图片尺寸或图层格式不符")
                if name == FULLSCREEN_OVERLAY and image.getchannel("A").getextrema() != (0, 255):
                    raise ValueError("全屏版需要透明画面区和不透明品牌区")
                image.load()
        except (OSError, ValueError) as exc:
            raise ValueError(f"军事频道模板未就绪：{name}（{exc}）") from None
    motion = root / FULLSCREEN_MOTION
    if not motion.is_file() or motion.stat().st_size == 0:
        raise ValueError(f"军事频道模板未就绪：{FULLSCREEN_MOTION}")


def open_motion(folder):
    from moviepy import VideoFileClip

    width, height = MOTION_SIZE
    motion = VideoFileClip(str(folder / FULLSCREEN_MOTION), audio=False)
    if tuple(motion.size) != (2 * width, height) or not motion.duration:
        motion.close()
        raise ValueError("军事频道动态竖条的尺寸或透明图层不符。")
    return motion


def apply_motion(frame, motion, seconds):
    width, height = MOTION_SIZE
    # H.264 stores the color and grayscale alpha side by side so older workers
    # can decode both with one ordinary video reader.
    packed = motion.get_frame(seconds % motion.duration)
    pixels = packed[:, :width]
    alpha = packed[:, width:, :1].astype("float32") / 255.0
    alpha[alpha < 2 / 255] = 0
    alpha[alpha > 253 / 255] = 1
    region = frame[:height, :width]
    region[:] = (region * (1 - alpha) + pixels * alpha).round()
    return frame


def worker_environment(owner):
    if os.environ.get("KPOS_WORKSPACE") != "th" or owner != OWNER:
        return None
    require_artwork()
    return {**os.environ, _PROFILE: "military"}
