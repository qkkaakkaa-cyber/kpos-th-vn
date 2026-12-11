"""Detect removable borders and broadcast graphics around source footage."""

from difflib import SequenceMatcher
from io import BytesIO
import re
import subprocess

import numpy as np
from PIL import Image, ImageFilter


def _opening_text_mask(frame):
    picture = Image.fromarray(frame[..., :3])
    picture.thumbnail((240, 426), Image.Resampling.BILINEAR)
    width, height = picture.size
    # Ignore the edges, where source logos and running subtitles usually sit.
    picture = picture.crop((width // 10, round(height * .34), width * 9 // 10,
                            round(height * .66)))
    grey = picture.convert("L")
    light = np.asarray(grey, dtype=np.int16)
    background = np.asarray(grey.filter(ImageFilter.GaussianBlur(3)), dtype=np.int16)
    return (light > 169) & (light - background > 32) & (np.ptp(np.asarray(picture), axis=2) < 52)


def _short_opening_title_end(reader, first):
    limit = min(3.5, float(reader.duration) - 1.0)
    if limit < .8:
        return 0.0
    try:
        rows = np.flatnonzero(first.mean(axis=1) >= .13)
        lines = np.split(rows, np.flatnonzero(np.diff(rows) >= 6) + 1)
        if first.mean() < .05 or sum(len(line) >= 4 for line in lines) < 3:
            return 0.0
        count = int(first.sum())
        for second in (.15, .35):
            if np.count_nonzero(first & _opening_text_mask(reader.get_frame(second))) < count * .75:
                return 0.0
        for step in range(3, int(limit * 5) + 1):
            second = step / 5
            sample = _opening_text_mask(reader.get_frame(second))
            if np.count_nonzero(first & sample) > count * .2 or sample.sum() > count * .55:
                continue
            following = _opening_text_mask(reader.get_frame(second + .35))
            if np.count_nonzero(first & following) <= count * .2 and following.sum() <= count * .55:
                return second
            return 0.0
    except (OSError, ValueError, IndexError):
        # A sparse or unreadable sample is not enough evidence to cut footage.
        return 0.0
    return 0.0


def _thai_title_text(frame):
    picture = Image.fromarray(frame[..., :3])
    width, height = picture.size
    picture = picture.crop((round(width * .08), round(height * .36),
                            round(width * .92), round(height * .64)))
    picture.thumbnail((850, 500))
    buffer = BytesIO()
    picture.save(buffer, format="PNG")
    try:
        result = subprocess.run(["tesseract", "stdin", "stdout", "-l", "tha+eng", "--psm", "6"],
                                input=buffer.getvalue(), capture_output=True, timeout=4, check=True)
    except (OSError, subprocess.SubprocessError):
        return ""
    return "".join(re.findall(r"[ก-ฮ]", result.stdout.decode("utf-8", errors="replace")))


def _thai_opening_title_end(reader, frame, first):
    limit = min(18, float(reader.duration) - 2)
    if limit < 2 or first.mean() < .035:
        return 0.0
    count = int(first.sum())

    def matching(sample):
        return np.count_nonzero(first & _opening_text_mask(sample)) / count

    held = reader.get_frame(.5)
    if matching(held) < .65:
        return 0.0
    text = _thai_title_text(frame)
    if len(text) < 14 or SequenceMatcher(None, text, _thai_title_text(held)).ratio() < .55:
        return 0.0

    for second in range(1, int(limit) + 1):
        sample = reader.get_frame(second)
        if matching(sample) > .22:
            continue
        following = reader.get_frame(second + .5)
        if matching(following) > .22:
            continue
        if any(SequenceMatcher(None, text, _thai_title_text(item)).ratio() > .28
               for item in (sample, following)):
            continue
        for step in range(second * 5 - 4, second * 5):
            moment = step / 5
            refined = reader.get_frame(moment)
            if (matching(refined) <= .22 and matching(reader.get_frame(moment + .35)) <= .22
                    and SequenceMatcher(None, text, _thai_title_text(refined)).ratio() <= .28):
                return moment
        return float(second)
    return 0.0


def opening_title_end(reader):
    """Return the first clean frame after a stable opening title."""
    try:
        frame = reader.get_frame(0)
        first = _opening_text_mask(frame)
        return _short_opening_title_end(reader, first) or _thai_opening_title_end(reader, frame, first)
    except (OSError, ValueError, IndexError):
        return 0.0


def trim_black_borders(frame, *, vertical=True):
    picture = Image.fromarray(np.asarray(frame, dtype=np.uint8))
    # Detect substantial letterboxing at modest resolution, then refine the
    # affected edge at original resolution so no scaled-up black strip remains.
    sample = picture.copy()
    sample.thumbnail((240, 240), Image.Resampling.NEAREST)
    values = np.asarray(sample)[..., :3].max(axis=2)
    rows = np.flatnonzero((values > 20).mean(axis=1) > .005)
    columns = np.flatnonzero((values > 20).mean(axis=0) > .005)
    if not rows.size or not columns.size:
        return picture
    width, height = sample.size
    top, bottom = max(0, int(rows[0]) - 1), min(height, int(rows[-1]) + 2)
    left, right = max(0, int(columns[0]) - 1), min(width, int(columns[-1]) + 2)
    # Require substantial bars on BOTH edges and enough surviving picture.
    # Ordinary dark corners, fades and a logo on black do not justify a crop.
    if not vertical or not (top >= height * .03 and height - bottom >= height * .03
            and bottom - top >= height * .25):
        top, bottom = 0, height
    if not (left >= width * .03 and width - right >= width * .03
            and right - left >= width * .25):
        left, right = 0, width
    pixels = np.asarray(picture)
    x0, y0, x1, y1 = 0, 0, picture.width, picture.height
    if top > 0:
        values = pixels[:, ::max(1, picture.width // 240), :3].max(axis=2)
        active = np.flatnonzero((values > 20).mean(axis=1) > .005)
        if active.size:
            y0, y1 = int(active[0]), int(active[-1]) + 1
    if left > 0:
        values = pixels[::max(1, picture.height // 240), :, :3].max(axis=2)
        active = np.flatnonzero((values > 20).mean(axis=0) > .005)
        if active.size:
            x0, x1 = int(active[0]), int(active[-1]) + 1
    return picture.crop((x0, y0, x1, y1))


def caption_band(frames, dark=28, least=0.035, most=0.45):
    """A burned-in caption band: rows at the top or bottom edge whose background is black in every sampled frame.

    Returns (top, bottom) as fractions of the height to cut; (0, 0) when there is none. A band must touch the
    edge, take between `least` and `most` of the height, be mostly black with fully black gaps between its lines
    of text, and have ordinary picture right next to it. The same rows must qualify in every frame, so a night
    scene, a fade or a dark floor is not mistaken for a caption band.
    """
    samples = [np.asarray(frame) for frame in frames if frame is not None]
    if len(samples) < 3 or len({item.shape for item in samples}) != 1:
        return 0.0, 0.0
    height, width = samples[0].shape[:2]
    pictures = np.stack([frame[:, ::max(1, width // 240), :3].max(axis=2) for frame in samples])
    # per row: the smallest share of dark pixels over all frames (bold text can cover over half of a row)
    share = (pictures < dark).mean(axis=2).min(axis=0)

    def band(values, pictures):
        """values run from the edge inwards."""
        count = 0
        for value in values:
            if value < 0.35:
                break
            count += 1
        if not least * height <= count <= most * height:
            return 0.0
        inside, beyond = values[:count], values[count:count + max(4, int(height * 0.06))]
        if float(inside.mean()) < 0.6 or float((inside >= 0.9).mean()) < 0.15:
            return 0.0
        if beyond.size and float(beyond.mean()) > 0.2:
            return 0.0                                  # no clear edge: a dark scene, not a band
        # A fade to black can cross the dark-pixel threshold without a
        # physical edge. Require a visible step in brightness at the cut.
        edge = max(3, round(height * .02))
        before = np.quantile(pictures[:, max(0, count - edge):count, :], .7, axis=(1, 2))
        after = np.quantile(pictures[:, count:min(height, count + edge), :], .7, axis=(1, 2))
        if float(np.median(after - before)) < 12:
            return 0.0
        return count / height

    top, bottom = band(share, pictures), band(share[::-1], pictures[:, ::-1])
    return (top, bottom) if top + bottom <= .75 else (0.0, 0.0)


def _clip_samples(reader, start, end, samples):
    last = min(float(end), float(reader.duration)) - 0.05
    first = max(0.0, float(start))
    if last <= first:
        return []
    try:
        return [reader.get_frame(first + (last - first) * (index + 0.5) / samples) for index in range(samples)]
    except Exception:                                   # an unreadable frame must not stop the render
        return []


def clip_caption_band(reader, start, end, samples=7):
    """Measure the caption band across frames spread over the selected range."""
    return caption_band(_clip_samples(reader, start, end, samples))


def _red_pixels(pixels):
    red, green, blue = np.moveaxis(pixels.astype(np.int16), -1, 0)
    return (red >= 96) & (red - green >= 36) & (red - blue >= 29)


def _red_caption_top(frame):
    """Locate a wide red lower third with light lettering at the bottom edge."""
    height, width = frame.shape[:2]
    step = max(1, height // 180)
    origin = round(height * .72)
    sample = frame[origin::step, ::max(1, width // 180), :3]
    rows = _red_pixels(sample).mean(axis=1)
    solid = np.flatnonzero(rows >= .43)
    if not solid.size or (len(rows) - 1 - solid[-1]) * step > height * .035:
        return None
    gaps = np.flatnonzero(np.diff(solid) > 2)
    first = int(solid[gaps[-1] + 1] if gaps.size else solid[0])
    end = int(solid[-1]) + 1
    if first < 2 or (end - first) * step < height * .045:
        return None
    if rows[max(0, first - 5):first].mean() > .30 or rows[first:end].mean() < .57:
        return None
    letters = (sample[first:end].min(axis=2) >= 136).mean(axis=1)
    if (letters >= .025).mean() < .15 or (letters < .02).mean() < .15:
        return None
    return origin + first * step


def _red_caption_band(frames):
    if len(frames) < 3 or len({frame.shape for frame in frames}) != 1:
        return 0.0
    edges = [_red_caption_top(frame) for frame in frames]
    height = frames[0].shape[0]
    if any(edge is None for edge in edges) or max(edges) - min(edges) > height * .015:
        return 0.0
    # The extra margin removes the compression halo just above the red edge.
    return (height - min(edges) + max(2, round(height * .006))) / height


def has_centered_inset(image):
    """Detect a sharp landscape panel between much softer portrait margins."""
    if image.height <= image.width:
        return False
    height = 384
    sample = np.asarray(image.convert("RGB").resize((216, height), Image.Resampling.BILINEAR),
                        dtype=np.int16)
    edges = np.quantile(np.abs(sample[2:] - sample[:-2]).max(axis=2), .40, axis=1)
    texture = np.minimum(np.abs(np.diff(sample, axis=1)).max(axis=2), 35).mean(axis=1)
    for top in np.flatnonzero(edges >= 14) + 1:
        if not .20 * height <= top <= .39 * height:
            continue
        bottom = height - top
        if max(edges[bottom - 5:bottom + 4], default=0) < 14:
            continue
        above = np.median(texture[top - 30:top - 8])
        below = np.median(texture[bottom + 8:bottom + 30])
        middle = np.median(texture[top + 8:bottom - 8])
        if max(above, below) <= 4 and middle >= max(above, below) * 2 + .5:
            return True
    return False


def _news_card_edges(frame):
    height, width = frame.shape[:2]
    if width / height > 1.02 or min(width, height) < 100:
        return None
    picture = Image.fromarray(frame[..., :3])
    picture.thumbnail((192, 256), Image.Resampling.BILINEAR)
    rgb = np.asarray(picture, dtype=np.int16)
    # A graphic-to-picture transition changes most pixels across a row.
    changes = np.abs(rgb[2:] - rgb[:-2]).max(axis=2)
    edges = np.pad(np.quantile(changes, 0.34, axis=1), (1, 1))
    textured = (np.abs(np.diff(rgb, axis=1)).max(axis=2) > 10).mean(axis=1)
    return edges, textured, rgb


def _news_card_window(frame):
    evidence = _news_card_edges(frame)
    if evidence is None:
        return None
    edges, textured, rgb = evidence
    width = rgb.shape[1]
    height = len(edges)
    tops = range(round(height * 0.09), round(height * 0.45))
    bottoms = range(round(height * 0.55), round(height * 0.91))
    candidates = []
    for top in sorted(tops, key=lambda row: edges[row], reverse=True)[:6]:
        for bottom in sorted(bottoms, key=lambda row: edges[row], reverse=True)[:6]:
            if not 1.28 <= width / (bottom - top) <= 2.35 or min(edges[top], edges[bottom]) < 16:
                continue
            middle = np.median(textured[top + 2:bottom - 2])
            if (middle < 0.10 or np.median(textured[:top - 2]) >= 0.52 * middle
                    or np.median(textured[bottom + 2:]) >= 0.52 * middle):
                continue
            if not (_has_band_graphic(rgb[2:top - 3]) and _has_band_graphic(rgb[bottom + 3:-2])):
                continue
            candidates.append((min(edges[top], edges[bottom]), top, bottom))
    if not candidates:
        return None
    _score, top, bottom = max(candidates)
    return top / height, bottom / height


def _has_band_graphic(band, max_coverage=.20):
    """Look for localized, high-contrast markings on a mostly smooth panel."""
    if len(band) < 6:
        return False
    background = np.median(band, axis=1, keepdims=True)
    foreground = (np.abs(band - background).max(axis=2) >= 42)
    coverage = foreground.mean(axis=1)
    marks = (coverage >= .055) & (coverage <= .60)
    return np.count_nonzero(marks) >= max(4, round(len(band) * .08)) and np.median(coverage) < max_coverage


def _colored_news_card_window(frame):
    """Find footage between matching coloured panels containing broadcast graphics."""
    evidence = _news_card_edges(frame)
    if evidence is None:
        return None
    edges, _textured, rgb = evidence
    height, width = rgb.shape[:2]
    edge_rows = max(4, round(height * .05))
    backdrop = np.median(np.concatenate((rgb[:edge_rows], rgb[-edge_rows:])), axis=(0, 1))
    chroma = backdrop - backdrop.min()
    if chroma.max() < 55:
        return None
    hue = chroma / chroma.max()
    colors = rgb - rgb.min(axis=2, keepdims=True)
    saturation = colors.max(axis=2)
    matching = ((np.abs(colors / np.maximum(saturation[..., None], 1) - hue).max(axis=2) < .28)
                & (saturation > 45)).mean(axis=1)
    span = max(6, round(height * .06))
    tops = sorted(range(round(height * .09), round(height * .45)), key=lambda row: edges[row], reverse=True)[:8]
    bottoms = sorted(range(round(height * .55), round(height * .91)), key=lambda row: edges[row], reverse=True)[:8]
    candidates = []
    for top in tops:
        if (matching[:top - 2].mean() < .60
                or matching[max(0, top - span):top - 2].mean() < .65
                or matching[top + 2:top + span].mean() > .60):
            continue
        for bottom in bottoms:
            if (not .70 <= width / (bottom - top) <= 2.35
                    or min(edges[top], edges[bottom]) < 16
                    or matching[bottom + 2:].mean() < .60
                    or matching[bottom + 2:bottom + span].mean() < .65
                    or matching[bottom - span:bottom - 2].mean() > .60):
                continue
            if not (_has_band_graphic(rgb[2:top - 3], .35) and _has_band_graphic(rgb[bottom + 3:-2], .35)):
                continue
            candidates.append((min(edges[top], edges[bottom]), top, bottom))
    if not candidates:
        return None
    _score, top, bottom = max(candidates)
    return top / height, bottom / height


def _stable_news_bands(frames, top, bottom):
    """Require the discarded areas to stay still while checking several frames."""
    panels = np.stack([np.asarray(Image.fromarray(frame[..., :3]).resize(
        (96, 128), Image.Resampling.BILINEAR), dtype=np.int16) for frame in frames])
    change = np.ptp(panels, axis=0).max(axis=2)
    return all(np.mean(panel > 18) <= .035 for panel in (
        change[:round(top * 128) - 3], change[round(bottom * 128) + 3:]))


_BROADCAST_SMS_TICKER = object()
_BROADCAST_SMS_CUT = 0.86


def _broadcast_sms_panel(frame):
    """Recognize the wide white ticker and orange SMS card used by Thai TV."""
    height, width = frame.shape[:2]
    if height < 180 or not 1.67 <= width / height <= 1.90:
        return None
    # The left text scrolls, while the right SMS card occupies a fixed band.
    y = round(height * .80)
    rgb = frame[y:, ::max(1, width // 240), :3].astype(np.int16)
    red, green, blue = np.moveaxis(rgb, -1, 0)
    orange = (red >= 170) & (red - green >= 37) & (green - blue >= 22)
    white = (blue >= 186) & (green >= 192) & (red >= 195) & (np.maximum(red, green) - blue < 35)

    def region(mask, top, bottom, left, right):
        return mask[round(height * top) - y:round(height * bottom) - y,
                    round(mask.shape[1] * left):round(mask.shape[1] * right)]

    panel = region(orange, .875, .950, .76, .88)
    if (panel.mean() >= .58 and region(white, .887, .913, .17, .71).mean() >= .82
            and region(white, .933, .964, .17, .71).mean() >= .62
            and region(orange, .800, .850, .76, .88).mean() <= .30
            and region(orange, .975, .995, .76, .88).mean() <= .30):
        return panel
    return None


def clip_news_graphics(reader, start, end, *, remove_broadcast_ticker=False):
    """Find a coloured or dark broadcast card and the fallback black caption bands."""
    frames = _clip_samples(reader, start, end, 3)
    if remove_broadcast_ticker and len(frames) == 3:
        panels = [_broadcast_sms_panel(frame) for frame in frames]
        if panels[0] is not None and all(
                panel is not None and np.mean(panels[0] != panel) <= .12 for panel in panels[1:]):
            return None, _BROADCAST_SMS_TICKER
    windows = [window for frame in frames if (window := _colored_news_card_window(frame) or _news_card_window(frame))]
    if len(windows) == 3:
        boundaries = np.asarray(windows)
        if np.ptp(boundaries, axis=0).max() <= 0.018:
            top, bottom = np.median(boundaries, axis=0)
            if _stable_news_bands(frames, top, bottom):
                return (top, bottom), (0.0, 0.0)
    red_band = _red_caption_band(frames)
    if red_band:
        return None, (0.0, red_band)
    return None, caption_band(frames)


def crop_news_card(frame, window):
    """Keep only the inset scene, with a guard against cuts back to full-screen footage."""
    if window is None:
        return None
    top, bottom = window
    height, width = frame.shape[:2]
    if width / ((bottom - top) * height) < 1.28:
        # Portrait sources can have more elaborate graphic panels than a
        # landscape inset. Recheck both boundaries against the current shot.
        observed = _colored_news_card_window(frame)
        if observed is None or not np.allclose(observed, window, atol=.018):
            return None
        return frame[round((top + .005) * height):round((bottom - .005) * height)]
    margin = max(2, round(height * 0.012))
    stride = max(2, height // 160)
    top_row, bottom_row = round(top * height), round(bottom * height)
    columns = max(1, width // 120)
    for boundary, side in ((top, -1), (bottom, 1)):
        row = round(boundary * height)
        strip = frame[row - margin - stride:row + margin + stride + 1,
                      ::columns, :3].astype(np.int16)
        changes = np.abs(strip[2*stride:] - strip[:-2*stride]).max(axis=2)
        if np.quantile(changes, 0.34, axis=1).max(initial=0) < 12:
            return None
        exterior = row + side * np.arange(2*margin, 5*margin, stride)
        outside = frame[exterior, ::columns, :3].astype(np.int16)
        if (np.abs(np.diff(outside, axis=1)).max(axis=2) > 13).mean() > 0.14:
            return None
    sample_columns = max(1, width // 64)
    if not (_has_band_graphic(frame[margin:top_row - margin:stride, ::sample_columns, :3])
            and _has_band_graphic(frame[bottom_row + margin:-margin:stride, ::sample_columns, :3])):
        return None
    return frame[round((top + 0.005) * height):round((bottom - 0.005) * height)]


def crop_caption_band(frame, band):
    """Reject a sampled crop if the current shot has visible picture in the band."""
    height, width = frame.shape[:2]
    if band is _BROADCAST_SMS_TICKER:
        if _broadcast_sms_panel(frame) is not None:
            return frame[:round(height * _BROADCAST_SMS_CUT)]
        return frame
    top, bottom = (round(height * fraction) for fraction in band)
    if not (top or bottom):
        return frame

    def still_dark(strip):
        # Check the inner edge, where a full-frame shot would otherwise lose content.
        # A small logo elsewhere in the matte is fine.
        intensity = strip[:, ::max(1, width // 180), :3].max(axis=2)
        return float((intensity < 28).mean()) >= .60

    edge = max(3, round(height * .05))
    if top and not still_dark(frame[max(0, top - edge):top]):
        top = 0
    if bottom:
        boundary = height - bottom
        strip = frame[boundary:min(height, boundary + edge)]
        red_start = boundary + max(2, round(height * .015))
        swatch = frame[red_start:min(height, red_start + edge // 2), ::max(1, width // 180), :3]
        still_red = swatch.size and _red_pixels(swatch).mean() >= .50
        if not still_red and not still_dark(strip):
            bottom = 0
    return frame[top:height - bottom]


def clean_news_frame(reader, moment):
    """Use the same source framing for posters and the newsroom video window."""
    start = max(0.0, moment - .45)
    window, captions = clip_news_graphics(reader, start, min(start + 1, reader.duration))
    frame = reader.get_frame(moment)
    cropped = crop_news_card(frame, window)
    return cropped if cropped is not None else crop_caption_band(frame, captions)
