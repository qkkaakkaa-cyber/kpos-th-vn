"""Reframe Thai news clips when a supported fixed left-side mark is visible."""

from dataclasses import dataclass
import math
from urllib.parse import urlsplit

from loguru import logger
import numpy as np
from PIL import Image

from app.services import news_focus

_SAMPLE_WIDTH = 300
_MAX_CROP_LEFT = 0.20
# High-contrast interior of the black T on a white disc, in 21-by-21 coordinates.
# Sampling the interior also works when the disc is against a bright surface.
_T_DARK = ((6, 5), (9, 5), (12, 5), (15, 5), (16, 6), (11, 7), (13, 7),
           (15, 8), (9, 9), (8, 10), (9, 11), (8, 12), (8, 14), (7, 15))
_T_LIGHT = ((9, 2), (13, 3), (4, 6), (6, 8), (17, 9), (13, 10), (5, 11),
            (12, 12), (15, 13), (4, 13), (5, 14), (11, 16), (15, 16), (10, 18))


@dataclass(frozen=True)
class Crop:
    left: int
    top: int
    width: int
    height: int

    def apply(self, frame):
        return frame[self.top:self.top + self.height, self.left:self.left + self.width]


def is_thairath_source(source_info):
    from app.services.tiktok_monitor import ONSITE_SOURCE

    try:
        parts = urlsplit((source_info or {}).get("source_url") or "")
    except ValueError:
        return False
    channel = parts.path.split("/", 2)[1:2]
    return (parts.hostname in {"tiktok.com", "www.tiktok.com", "m.tiktok.com"}
            and channel == [f"@{ONSITE_SOURCE}"])


def _offset(point, size):
    return tuple(round(axis * (size - 1) / 20) for axis in point)


def _candidate(gray):
    search_height = int(gray.shape[0] * 0.55)
    cutoff = int(_SAMPLE_WIDTH * _MAX_CROP_LEFT)
    best_score, found = 1.0, None
    for size in range(16, 49, 2):
        nx = cutoff - size + 1
        ny = search_height - size + 1
        dark = np.zeros((ny, nx), dtype=np.uint8)
        light = np.zeros_like(dark)
        for point in _T_DARK:
            x, y = _offset(point, size)
            dark += gray[y:y + ny, x:x + nx] < 105
        for point in _T_LIGHT:
            x, y = _offset(point, size)
            light += gray[y:y + ny, x:x + nx] > 178
        scores = dark / len(_T_DARK) + light / len(_T_LIGHT)
        scores[(dark < 12) | (light < 12)] = 0.0
        y, x = np.unravel_index(scores.argmax(), scores.shape)
        if scores[y, x] > best_score:
            best_score, found = float(scores[y, x]), (int(x), int(y), size)
    return found


def _matches(gray, x, y, size):
    patch = gray[y:y + size, x:x + size]
    if patch.shape != (size, size):
        return False

    def score(points, predicate):
        return sum(bool(predicate(patch[py, px])) for px, py in (_offset(point, size) for point in points))

    return score(_T_DARK, lambda pixel: pixel < 105) >= 11 and score(_T_LIGHT, lambda pixel: pixel > 178) >= 11


def _confirmed(gray_frames):
    # Check a fixed position against the whole sample. A brief title,
    # moving object or logo introduced on a single shot cannot activate it.
    candidates = {_candidate(frame) for frame in gray_frames[::2]} - {None}
    for x, y, size in sorted(candidates, key=lambda match: match[0] + match[2], reverse=True):
        matched = sum(any(_matches(frame, x + dx, y + dy, size)
                          for dx in (-1, 0, 1) for dy in (-1, 0, 1)) for frame in gray_frames)
        if matched >= math.ceil(len(gray_frames) * 0.8):
            return x + size
    return None


def _crop_box(frames, logo_right):
    width, height = frames[0].size
    required_left = math.ceil((logo_right + 2) * width / _SAMPLE_WIDTH)
    # Even coordinates are stable for 4:2:0 output and keep the original ratio.
    crop_w = (width - required_left) // 2 * 2
    crop_h = round(height * crop_w / width / 2) * 2
    if crop_w < width * (1 - _MAX_CROP_LEFT) or crop_h < 2:
        return None
    left = width - crop_w
    top_min, top_max = 0, height - crop_h
    for frame in frames:
        faces = [face for face in news_focus.detect_faces(frame)
                 if (face[2] - face[0]) >= width * 0.08]
        if not faces:
            continue
        # Only a large face must control the shot, not people on the far edge
        # or on background posters. Keep the dominant face of each sample.
        x0, y0, x1, y1, _ = max(faces, key=lambda face: (face[2] - face[0]) * (face[3] - face[1]))
        if x0 < left and (x0 + x1) / 2 < left + width * 0.07:
            return None
        top_max = min(top_max, max(0, math.floor(y0 - 0.03 * height)))
        top_min = max(top_min, min(height - crop_h, math.ceil(y1 - crop_h)))
    if top_min > top_max:
        return None
    top = min(top_max, max(top_min, round((height - crop_h) * 0.18)))
    return Crop(left, top, crop_w, crop_h)


def plan_frames(frames, source_size):
    from app.services.news_country import SITE_HOST

    width, height = source_size
    if SITE_HOST != "thais.com" or width < 360 or height / width < 1.35 or len(frames) < 3:
        return None
    scale = (_SAMPLE_WIDTH, round(height * _SAMPLE_WIDTH / width))
    gray = [np.array(frame.resize(scale, Image.Resampling.BILINEAR).convert("L")) for frame in frames]
    logo_right = _confirmed(gray)
    if logo_right is None:
        return None
    originals = [frame.resize(source_size, Image.Resampling.BILINEAR) if frame.size != source_size else frame
                 for frame in frames]
    return _crop_box(originals, logo_right)


def plan(reader, start, end):
    """Return one crop for the selected source interval, or leave it intact."""
    end = min(end, reader.duration)
    if end - start < 3:
        return None
    try:
        sample_end = max(start, end - 1 / reader.fps)
        times = np.linspace(start, sample_end, 11)
        frames = [Image.fromarray(reader.get_frame(float(at))).convert("RGB") for at in times]
        return plan_frames(frames, reader.size)
    except (IndexError, OSError, RuntimeError, ValueError) as error:
        logger.warning("Skipping Thai video logo framing: {}", type(error).__name__)
        return None
