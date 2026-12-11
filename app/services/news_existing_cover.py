"""Reuse attached covers and recognize the current newsroom's portrait template."""

from functools import lru_cache
import io
import json
from pathlib import Path
import subprocess
from uuid import uuid4

import numpy as np
from PIL import Image, ImageOps

from app.services.news_country import BACKGROUND
from app.utils import utils

_SAMPLE_SIZE = (216, 384)
VIDEO_INPUT_OPTIONS = ("-protocol_whitelist", "file,pipe", "-format_whitelist", "mov,avi,flv,matroska")


def video_tags(path):
    result = subprocess.run([
        "ffprobe", "-v", "error", *VIDEO_INPUT_OPTIONS, "-show_entries",
        "format_tags=title,com.apple.quicktime.title:stream=index:stream_disposition=attached_pic",
        "-of", "json", str(path),
    ], capture_output=True, check=True, timeout=12)
    metadata = json.loads(result.stdout)
    tags = metadata.get("format", {}).get("tags", {})
    attached = next((stream["index"] for stream in metadata.get("streams", [])
                     if stream.get("disposition", {}).get("attached_pic")), None)
    return tags.get("title") or tags.get("com.apple.quicktime.title") or "", attached


def opening_samples(duration):
    return (second for second in (0.0, 0.16, 0.5, 1.0) if second < duration)


def has_portrait_shape(width, height):
    return width >= 100 and height > 0 and abs(width / height - 9 / 16) <= 0.025


def _sample(image):
    return np.asarray(image.convert("RGB").resize(_SAMPLE_SIZE, Image.Resampling.BILINEAR), dtype=np.int16)


def _margins(sample):
    return np.concatenate((sample[290:380, 5:18].reshape(-1, 3),
                           sample[290:380, 198:211].reshape(-1, 3)))


@lru_cache(maxsize=4)
def _template(path):
    with Image.open(path) as source:
        sample = _sample(source)
    # The cover renderer removes the large footer logo from this background.
    # Its presence in the original position identifies a normal video frame.
    footer = sample[295:360, 26:190]
    return _margins(sample), footer, footer.max(axis=2) > 150


def _footer_matches(sample, footer, logo):
    return bool(logo.any() and (
        np.abs(sample[295:360, 26:190] - footer).max(axis=2)[logo] < 42
    ).mean() > 0.55)


@lru_cache(maxsize=2)
def _footer_logos(path):
    """The existing logo appears at different heights/sizes in employee exports."""
    with Image.open(path) as logo:
        grayscale = logo.convert("L")
    patterns = []
    for width in range(75, 124, 6):
        height = round(width * grayscale.height / grayscale.width)
        pattern = np.asarray(grayscale.resize((width, height), Image.Resampling.BILINEAR), dtype=np.float32)
        pattern -= pattern.mean()
        norm = np.linalg.norm(pattern)
        if norm > 0:
            patterns.append((pattern / norm, (height, width)))
    return tuple(patterns)


def _contains_footer_logo(image):
    try:
        logos = _footer_logos(Path(utils.public_dir()) / "thais-news-logo.png")
    except OSError:
        return False
    pixels = np.asarray(image.convert("L").resize(_SAMPLE_SIZE, Image.Resampling.BILINEAR), dtype=np.float32)
    region = pixels[239:363, 18:198]
    shape = region.shape
    spectrum = np.fft.rfft2(region)
    sums = np.pad(region.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    squared_sums = np.pad((region ** 2).cumsum(0).cumsum(1), ((1, 0), (1, 0)))

    def window_total(table, height, width):
        return table[height:, width:] + table[:-height, :-width] - table[:-height, width:] - table[height:, :-width]

    for logo, (height, width) in logos:
        totals = window_total(sums, height, width)
        variance = window_total(squared_sums, height, width) - totals ** 2 / (height * width)
        cross = np.fft.irfft2(spectrum * np.conj(np.fft.rfft2(logo, s=shape)), s=shape)
        similarities = cross[:variance.shape[0], :variance.shape[1]] / np.sqrt(np.maximum(variance, 1))
        if np.any(similarities >= 0.74):
            return True
    return False


def has_newsroom_footer(image):
    """Recognize the existing bottom mark inside the workspace's video template."""
    if not has_portrait_shape(*image.size):
        return False
    try:
        margins, footer, logo = _template(Path(utils.public_dir()) / BACKGROUND)
        sample = _sample(image)
        if _footer_matches(sample, footer, logo):
            distance = np.abs(_margins(sample) - margins).max(axis=1)
            if np.quantile(distance, 0.8) <= 18:
                return True
    except OSError:
        pass
    return _contains_footer_logo(image)


def matches(image):
    if not has_portrait_shape(*image.size):
        return False
    try:
        margins, footer, logo = _template(Path(utils.public_dir()) / BACKGROUND)
    except OSError:
        return False
    sample = _sample(image)
    distance = np.abs(_margins(sample) - margins).max(axis=1)
    if np.quantile(distance, 0.8) > 10:
        return False
    if _footer_matches(sample, footer, logo):
        return False
    red, green, blue = sample[210:294, 20:197].transpose(2, 0, 1)
    headline = ((red > 135) & (green > 125) & (blue < green * .7)
                | (red > 135) & (green < red * .72) & (blue < red * .72)
                | (red > 190) & (green > 190) & (blue > 190))
    return float(headline.mean()) >= .025


def from_image(path):
    try:
        with Image.open(path) as source:
            picture = ImageOps.exif_transpose(source).convert("RGB")
            return picture if matches(picture) else None
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def from_opening(clip):
    if not has_portrait_shape(clip.w, clip.h):
        return None
    for second in opening_samples(clip.duration):
        try:
            picture = Image.fromarray(clip.get_frame(second))
            if matches(picture):
                return picture
        except (OSError, ValueError, IndexError):
            continue
    return None


def from_video(path, clip):
    try:
        _, index = video_tags(path)
        if index is not None:
            result = subprocess.run([
                utils.get_ffmpeg_binary(), "-nostdin", "-v", "error", *VIDEO_INPUT_OPTIONS,
                "-i", str(path), "-map", f"0:{index}", "-frames:v", "1",
                "-vf", "scale=1920:1920:force_original_aspect_ratio=decrease",
                "-c:v", "png", "-f", "image2pipe", "pipe:1",
            ], capture_output=True, check=True, timeout=12)
            with Image.open(io.BytesIO(result.stdout)) as picture:
                return picture.convert("RGB")
    except (OSError, ValueError, subprocess.SubprocessError, Image.DecompressionBombError):
        pass
    return from_opening(clip)


def store(picture, folder):
    cover = Path(folder) / f"news-existing-cover-{uuid4().hex}.jpg"
    picture.save(cover, "JPEG", quality=96)
    return str(cover)
