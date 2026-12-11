"""Information cards for deep-mode videos: timeline, key numbers, places, statements.

Cards are drawn at the size of the news photo window (1080x608) in the brand's
colours, so they drop into the existing news layout exactly like a photo.
Cards stay within the photo window. Number cards animate when they appear.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from functools import lru_cache

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from app.utils import utils

SIZE = (1080, 608)
NAVY = (13, 16, 40)
STRIPE = (20, 26, 56)
YELLOW = (238, 205, 24)
WHITE = (255, 255, 255)
MUTED = (178, 186, 210)
HEAVY = "SourceHanSansSC-Heavy.otf"
BOLD = "SourceHanSansSC-Heavy.otf"
LABELS = {"timeline": "时间线", "number": "关键数字", "map": "事发地点", "quote": "各方说法"}


def _font(name, size):
    return ImageFont.truetype(str(Path(utils.font_dir()) / name), size)


@lru_cache(maxsize=1)
def _backdrop():
    """The card's background: navy stripes with a soft purple and blue glow, like the frame around it."""
    image = Image.new("RGB", SIZE, NAVY)
    draw = ImageDraw.Draw(image)
    for y in range(0, SIZE[1], 14):
        draw.rectangle([0, y, SIZE[0], y + 4], fill=STRIPE)
    glow = Image.new("RGBA", SIZE, (0, 0, 0, 0))
    light = ImageDraw.Draw(glow)
    light.ellipse([680, -260, 1320, 260], fill=(124, 58, 237, 110))
    light.ellipse([-300, 380, 340, 900], fill=(37, 99, 235, 80))
    glow = glow.filter(ImageFilter.GaussianBlur(110))
    return Image.alpha_composite(image.convert("RGBA"), glow).convert("RGB")


def _canvas(label):
    image = _backdrop().copy()
    draw = ImageDraw.Draw(image)
    # Label tab in the top-left corner.
    font = _font(HEAVY, 34)
    width = draw.textlength(label, font=font)
    draw.rounded_rectangle([48, 34, 48 + width + 44, 34 + 58], radius=12, fill=YELLOW)
    draw.text((70, 40), label, font=font, fill=NAVY)
    return image, draw


def _wrap(draw, text, font, width, max_lines):
    lines, current = [], ""
    for char in str(text):
        if draw.textlength(current + char, font=font) > width and current:
            lines.append(current)
            current = char
            if len(lines) == max_lines:
                break
        else:
            current += char
    if len(lines) < max_lines and current:
        lines.append(current)
    if len(lines) == max_lines and "".join(lines) != str(text):
        lines[-1] = lines[-1][:-1] + "…"
    return lines


def _balance(draw, lines, font, width):
    """Avoid a lone one- or two-character last line by moving characters down."""
    if len(lines) < 2 or len(lines[-1]) > 2:
        return lines
    text = "".join(lines[-2:])
    for cut in range(len(text) // 2, len(text)):
        first, second = text[:cut], text[cut:]
        if draw.textlength(first, font=font) <= width and draw.textlength(second, font=font) <= width:
            return lines[:-2] + [first, second]
    return lines


def _fit_lines(draw, text, name, sizes, width, max_lines):
    """Prefer fewer lines, then the largest font size that fits."""
    for lines_allowed in range(1, max_lines + 1):
        for size in sizes:
            font = _font(name, size)
            lines = _wrap(draw, text, font, width, lines_allowed + 1)
            if len(lines) <= lines_allowed:
                return font, _balance(draw, lines, font, width)
    font = _font(name, sizes[-1])
    return font, _balance(draw, _wrap(draw, text, font, width, max_lines), font, width)


def timeline_card(items, output):
    image, draw = _canvas(LABELS["timeline"])
    items = [i for i in items if str(i.get("event", "")).strip()][:4]
    top, bottom = 128, SIZE[1] - 36
    step = (bottom - top) / max(1, len(items))
    x_dot = 92
    if len(items) > 1:
        draw.line([x_dot, top + 22, x_dot, top + step * (len(items) - 1) + 22], fill=YELLOW, width=5)
    date_font = _font(HEAVY, 34)
    for index, item in enumerate(items):
        y = top + index * step
        draw.ellipse([x_dot - 14, y + 8, x_dot + 14, y + 36], fill=YELLOW)
        date = str(item.get("date", "")).strip()[:12]
        draw.text((132, y), date, font=date_font, fill=YELLOW)
        date_width = max(200, draw.textlength(date, font=date_font) + 28)
        event_font, lines = _fit_lines(draw, item.get("event", ""), BOLD, (36, 32, 28),
                                       SIZE[0] - 132 - date_width - 48, 2 if step > 100 else 1)
        for line_index, line in enumerate(lines):
            draw.text((132 + date_width, y + 2 + line_index * (event_font.size + 8)), line,
                      font=event_font, fill=WHITE)
    image.save(output, quality=95)
    return output


SKY = (96, 208, 255)
PINK = (255, 107, 158)
MINT = (94, 234, 170)
SERIES = (YELLOW, SKY, PINK)       # 第一、二、三个数量各用一种颜色
TRACK = (38, 42, 86)


def _lighter(colour, share=0.45):
    return tuple(round(c + (255 - c) * share) for c in colour)


def _gradient(image, box, colour, radius, vertical=False):
    """A rounded bar filled from a lighter tint to `colour` (left to right, or top to bottom)."""
    left, top, right, bottom = (round(v) for v in box)
    width, height = right - left, bottom - top
    if width <= 0 or height <= 0:
        return
    ramp = Image.linear_gradient("L").resize((width, height)) if vertical else \
        Image.linear_gradient("L").rotate(90, expand=True).resize((width, height))
    fill = Image.composite(Image.new("RGB", (width, height), colour),
                           Image.new("RGB", (width, height), _lighter(colour)), ramp)
    mask = Image.new("L", (width, height), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, width - 1, height - 1], radius=max(0, min(radius, width // 2, height // 2)), fill=255)
    image.paste(fill, (left, top), mask)
_SCALES = {"亿": 1e8, "万": 1e4, "千": 1e3}
_AMOUNT = re.compile(r"(约|近|超|逾)?([0-9][0-9,]*(?:\.[0-9]+)?)([亿万千]?)(.*)")


def _amount(value):
    """Split “8.15亿泰铢” into (815000000.0, "泰铢"); None when the value is not a plain quantity (第8阶段, 3到5人)."""
    match = _AMOUNT.fullmatch(str(value or "").strip().replace(" ", ""))
    if not match:
        return None
    _, digits, scale, unit = match.groups()
    if re.search(r"[0-9到至—–~-]", unit) or len(unit) > 4:
        return None
    return float(digits.replace(",", "")) * _SCALES.get(scale, 1), unit


def comparison(items):
    """The amounts of 2–3 items that can honestly share one scale (same unit, all above zero); otherwise None."""
    items = [i for i in items if str(i.get("value", "")).strip()][:3]
    amounts = [_amount(i.get("value")) for i in items]
    if not 2 <= len(items) <= 3 or any(a is None or a[0] <= 0 for a in amounts) or len({a[1] for a in amounts}) != 1:
        return None
    return [amount for amount, _ in amounts]


def _counting(value, share):
    """The value as it reads part-way through the animation: same wording, the number scaled by `share`."""
    if share >= 1:
        return str(value)
    match = _AMOUNT.fullmatch(str(value).strip().replace(" ", ""))
    prefix, digits, scale, unit = match.groups()
    decimals = len(digits.split(".")[1]) if "." in digits else 0
    return f"{prefix or ''}{float(digits.replace(',', '')) * share:.{decimals}f}{scale}{unit}"


def _bars(items, amounts, progress=1.0):
    """Bars whose lengths are in true proportion to the amounts. `progress` 0–1 grows them (for the animation)."""
    image, draw = _canvas("对比")
    rows = len(items)
    step, bar, value_size = (210, 68, 64) if rows == 2 else (150, 50, 52)
    span, left, top = 620, 60, 132 if rows == 2 else 122
    label_font, value_font = _font(BOLD, 34), _font(HEAVY, value_size)
    for index, (item, amount) in enumerate(zip(items, amounts)):
        y = top + index * step
        colour = SERIES[index]
        # Each row starts a little after the one above, then eases out.
        share = min(1.0, max(0.0, (progress * (1 + 0.25 * (rows - 1)) - 0.25 * index)))
        share = 1 - (1 - share) ** 3
        draw.ellipse([left, y + 12, left + 18, y + 30], fill=colour)
        draw.text((left + 30, y), str(item.get("label", ""))[:14], font=label_font, fill=WHITE)
        full = round(span * amount / max(amounts))
        draw.rounded_rectangle([left, y + 52, left + full, y + 52 + bar], radius=12, fill=TRACK)   # 这条最终有多长
        width = round(full * share)
        if share > 0:
            width = max(width, 6)       # the smallest amount stays visible
            _gradient(image, [left, y + 52, left + width, y + 52 + bar], colour, 12)
            draw.text((left + max(width, full) + 24, y + 52 + bar / 2), _counting(item.get("value", ""), share),
                      font=value_font, fill=colour, anchor="lm")
    return image


_COUNTED = "人名位辆家起个件处台艘架户只头"
_BEFORE = re.compile(r"此前|之前|原来|原先|以前|去年|上月|上次|(?<!目)(?<!当)前")
_AFTER = re.compile(r"之后|现在|目前|当前|如今|今年|本月|这次|后")
DIM = (52, 48, 96)


def _mix(colour, share):
    """`colour` faded in over the card's background."""
    share = min(1.0, max(0.0, share))
    return tuple(round(NAVY[i] + (colour[i] - NAVY[i]) * share) for i in range(3))


def _ease(share):
    return 1 - (1 - min(1.0, max(0.0, share))) ** 3


def number_style(items):
    """Which picture fits these numbers: ring, shift, bars, columns, dots — or None for the plain written card.

    Comparable values share a chart. A single percentage gets a ring with the other figures beside it;
    a small head-count can be drawn as that many figures.
    """
    items = [i for i in items if str(i.get("value", "")).strip()][:3]
    amounts = [_amount(i.get("value")) for i in items]
    if comparison(items) is not None:
        labels = [str(i.get("label", "")) for i in items]
        if len(items) == 2 and _BEFORE.search(labels[0]) and _AFTER.search(labels[1]) and not _BEFORE.search(labels[1]):
            return "shift"
        return "bars" if len(items) == 2 else "columns"
    if sum(_percentage(amount) for amount in amounts) == 1:
        return "ring"
    first = amounts[0] if amounts else None
    if first and first[1][:1] in _COUNTED and first[0] == int(first[0]) and 2 <= first[0] <= 100:
        return "dots"
    return None


def _percentage(amount):
    return bool(amount and amount[1] in {"%", "％"} and 0 <= amount[0] <= 100)


def part_to_whole_items(items):
    """Identify a total, a subset and a percentage consistent with their ratio."""
    if len(items) != 3:
        return None
    amounts = [_amount(item.get("value")) for item in items]
    if any(amount is None for amount in amounts):
        return None
    percentages = [index for index, amount in enumerate(amounts) if _percentage(amount)]
    if len(percentages) != 1:
        return None
    ratio, = percentages
    total, subset = sorted((index for index in range(3) if index != ratio),
                           key=lambda index: amounts[index][0], reverse=True)
    whole, whole_unit = amounts[total]
    count, count_unit = amounts[subset]
    if whole <= 0 or whole_unit != count_unit:
        return None
    digits = _AMOUNT.fullmatch(str(items[ratio]["value"]).strip().replace(" ", ""))[2]
    places = len(digits.partition(".")[2])
    if abs(count / whole * 100 - amounts[ratio][0]) > 0.5 * 10 ** -places + 1e-9:
        return None
    return [items[total], items[subset], items[ratio]]


def _ring(items, progress=1.0):
    image, draw = _canvas("占比")
    index = next(index for index, item in enumerate(items) if _percentage(_amount(item.get("value"))))
    item = items[index]
    ordered = part_to_whole_items(items)
    others = ordered[:2] if ordered else items[:index] + items[index + 1:]
    ratio_progress = (progress - 0.60) / 0.40 if ordered else progress
    eased = _ease(ratio_progress)
    share = _amount(item.get("value"))[0] / 100 * eased
    box = [130, 150, 490, 510]
    draw.ellipse([box[0] - 14, box[1] - 14, box[2] + 14, box[3] + 14], outline=(84, 78, 150), width=3)
    draw.ellipse(box, fill=DIM)
    if share > 0:
        draw.pieslice(box, -90, -90 + 360 * share, fill=YELLOW)
    draw.ellipse([box[0] + 76, box[1] + 76, box[2] - 76, box[3] - 76], fill=NAVY)
    draw.ellipse([box[0] + 76, box[1] + 76, box[2] - 76, box[3] - 76], outline=PINK, width=4)
    value = _counting(item.get("value", ""), eased) if ratio_progress > 0 or not ordered else ""
    value_font, value_lines = _fit_lines(draw, value, HEAVY, (76, 64, 52, 42), 195, 1)
    draw.text((310, 330), value_lines[0] if value_lines else "", font=value_font, fill=YELLOW, anchor="mm")
    font, lines = _fit_lines(draw, item.get("label", ""), BOLD, (46, 40, 34), 440, 3)
    center = 495 if ordered else (215 if others else 330)
    label_progress = eased if ordered else min(1, progress * 3)
    top = center - (len(lines) * (font.size + 12) - 12) / 2
    draw.rounded_rectangle([540, top + 4, 548, top + len(lines) * (font.size + 12) - 8], radius=4, fill=_mix(PINK, label_progress))
    for index, line in enumerate(lines):
        draw.text((570, top + index * (font.size + 12)), line, font=font, fill=_mix(WHITE, label_progress))
    for index, supporting in enumerate(others):
        y = (164 + index * 145) if ordered else (298 + index * 116)
        stage = (progress - index * 0.30) / 0.30 if ordered else progress
        if ordered and stage < 0:
            continue
        final_value = str(supporting.get("value", ""))
        value = _counting(final_value, _ease(stage)) if _amount(final_value) is not None else final_value
        value_font, value_lines = _fit_lines(draw, value, HEAVY, (64, 54, 42), 440, 1)
        if value_lines:
            draw.text((570, y), value_lines[0], font=value_font, fill=SKY)
        label_font, label_lines = _fit_lines(draw, supporting.get("label", ""), BOLD, (29, 24), 440, 1)
        if label_lines:
            draw.text((570, y + 68), label_lines[0], font=label_font, fill=WHITE)
    return image


def _shift(items, progress=1.0):
    image, draw = _canvas("前后对比")
    for index, item in enumerate(items[:2]):
        seen = 1.0 if index == 0 else _ease((progress - 0.35) / 0.65)
        colour = _mix(MUTED if index == 0 else YELLOW, seen)
        left = 60 + index * 520
        tint = _mix((34, 38, 80) if index == 0 else (74, 64, 22), seen)
        draw.rounded_rectangle([left, 140, left + 440, 520], radius=22, fill=tint, outline=colour, width=5)
        draw.rounded_rectangle([left + 30, 480, left + 150, 490], radius=5, fill=_mix(SKY if index == 0 else PINK, seen))
        label_font, lines = _fit_lines(draw, item.get("label", ""), BOLD, (36, 32, 28), 380, 2)
        for line_index, line in enumerate(lines):
            draw.text((left + 30, 172 + line_index * (label_font.size + 8)), line, font=label_font, fill=colour)
        value_font, value_lines = _fit_lines(draw, item.get("value", ""), HEAVY, (104, 92, 80, 68, 56), 380, 1)
        draw.text((left + 30, 370), value_lines[0] if value_lines else "", font=value_font,
                  fill=_mix(WHITE if index == 0 else YELLOW, seen), anchor="lm")
    arrow = _ease((progress - 0.2) / 0.3)
    draw.ellipse([504, 294, 576, 366], fill=_mix(YELLOW, arrow))
    draw.polygon([(530, 312), (556, 330), (530, 348)], fill=NAVY)
    return image


def _columns(items, amounts, progress=1.0):
    image, draw = _canvas("对比")
    base, tallest, width = 470, 270, 170
    label_font = _font(BOLD, 30)
    for index, (item, amount) in enumerate(zip(items, amounts)):
        centre = 200 + index * 340
        colour = SERIES[index]
        share = _ease(progress * 1.5 - 0.25 * index)
        height = round(tallest * amount / max(amounts) * share)
        if share > 0:
            height = max(height, 6)
            _gradient(image, [centre - width / 2, base - height, centre + width / 2, base], colour, 12, vertical=True)
            draw.text((centre, base - height - 14), _counting(item.get("value", ""), share),
                      font=_font(HEAVY, 52), fill=colour, anchor="ms")
        _, lines = _fit_lines(draw, item.get("label", ""), BOLD, (30, 26), 300, 2)
        for line_index, line in enumerate(lines):
            draw.text((centre, base + 22 + line_index * 38), line, font=label_font, fill=WHITE, anchor="ma")
    draw.line([60, base + 2, 1020, base + 2], fill=MUTED, width=3)
    return image


def _dots(items, progress=1.0):
    image, draw = _canvas(LABELS["number"])
    item, others = items[0], items[1:3]
    count = int(_amount(item.get("value"))[0])
    per_row = 10 if count > 20 else (5 if count <= 10 else 8)
    rows = -(-count // per_row)
    pitch = min(56, 400 // rows, 560 // per_row)
    shown = round(count * _ease(progress * 1.2))
    left, top = 64, 150 + (400 - rows * pitch) // 2
    for index in range(count):
        x, y = left + index % per_row * pitch, top + index // per_row * pitch
        colour = (YELLOW if index // per_row % 2 == 0 else _lighter(YELLOW, 0.25)) if index < shown else DIM
        size = pitch - 18               # 一个小人：头和肩
        draw.ellipse([x + size * 0.3, y, x + size * 0.7, y + size * 0.4], fill=colour)
        draw.rounded_rectangle([x + size * 0.1, y + size * 0.46, x + size * 0.9, y + size], radius=size * 0.28, fill=colour)
    column = left + per_row * pitch + 50
    room = SIZE[0] - column - 40
    y = 190 if others else 250
    value_font, value_lines = _fit_lines(draw, _counting(item.get("value", ""), _ease(progress * 1.2)), HEAVY,
                                         (104, 92, 80, 68), room, 1)
    draw.text((column, y), value_lines[0] if value_lines else "", font=value_font, fill=YELLOW, anchor="lm")
    label_font, lines = _fit_lines(draw, item.get("label", ""), BOLD, (34, 30, 26), room, 2)
    for line_index, line in enumerate(lines):
        draw.text((column, y + 62 + line_index * (label_font.size + 8)), line, font=label_font, fill=WHITE)
    for index, other in enumerate(others):
        y = 380 + index * 110
        seen = _ease((progress - 0.5) / 0.5)
        font, value = _fit_lines(draw, other.get("value", ""), HEAVY, (64, 56, 48, 40), room, 1)
        draw.text((column, y), value[0] if value else "", font=font, fill=_mix(SERIES[index + 1], seen), anchor="lm")
        small, lines = _fit_lines(draw, other.get("label", ""), BOLD, (28, 24), room, 1)
        draw.text((column, y + 40), lines[0] if lines else "", font=small, fill=_mix(WHITE, seen))
    return image


def _written_numbers(items, progress):
    image, draw = _canvas(LABELS["number"])
    width = (SIZE[0] - 96) / len(items)
    for index, item in enumerate(items):
        left = 48 + index * width
        center = left + width / 2
        final_value = str(item.get("value", ""))
        value_font, _ = _fit_lines(draw, final_value, HEAVY,
                                   (112, 96, 84, 72, 60, 52), width - 36, 1)
        value = _counting(final_value, _ease(progress)) if _amount(final_value) is not None else final_value
        _, value_lines = _fit_lines(draw, value, HEAVY, (value_font.size,), width - 36, 1)
        value = value_lines[0] if value_lines else ""
        draw.text((center, 285), value, font=value_font, fill=YELLOW, anchor="mm")
        label_font, lines = _fit_lines(draw, item.get("label", ""), BOLD, (34, 30, 26), width - 40, 3)
        for line_index, line in enumerate(lines):
            draw.text((center, 380 + line_index * (label_font.size + 10)), line,
                      font=label_font, fill=WHITE, anchor="ma")
        if index:
            draw.line([left, 200, left, 520], fill=STRIPE, width=3)
    return image


def number_picture(items, progress=1.0):
    """Draw the card for these numbers at `progress` (0–1) of its animation."""
    items = [i for i in items if str(i.get("value", "")).strip()][:3]
    style = number_style(items)
    if style == "ring":
        return _ring(items, progress)
    if style == "shift":
        return _shift(items, progress)
    if style == "bars":
        return _bars(items, comparison(items), progress)
    if style == "columns":
        return _columns(items, comparison(items), progress)
    if style == "dots":
        return _dots(items, progress)
    return _written_numbers(items, progress) if items else None


def animate_number_card(items, output, seconds=3.0, fps=30):
    """A short clip of the comparison bars growing to their true lengths, ending on the still card.

    Works for the chart styles and the numeric text layout. Returns the clip's path when FFmpeg succeeds.
    The last frame equals `number_card`'s picture.
    """
    items = [i for i in items if str(i.get("value", "")).strip()][:3]
    ffmpeg = shutil.which("ffmpeg")
    if not items or not ffmpeg:
        return None
    motion = 2.4 if part_to_whole_items(items) else 1.6
    grow = max(1, round(min(motion, seconds * 0.55) * fps))
    frames = max(grow, round(seconds * fps))
    command = [ffmpeg, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{SIZE[0]}x{SIZE[1]}",
               "-r", str(fps), "-i", "-", "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", str(output)]
    try:
        process = subprocess.Popen(command, stdin=subprocess.PIPE)
        still = None
        for frame in range(frames):
            if frame >= grow and still is None:
                still = number_picture(items, 1.0).tobytes()
            process.stdin.write(still or number_picture(items, frame / grow).tobytes())
        process.stdin.close()
        return str(output) if process.wait(timeout=120) == 0 and Path(output).stat().st_size > 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def number_card(items, output):
    items = [i for i in items if str(i.get("value", "")).strip()][:3]
    picture = number_picture(items)
    if picture is None:
        picture, _ = _canvas(LABELS["number"])
    picture.save(output, quality=95)
    return output


def map_card(places, output):
    image, draw = _canvas(LABELS["map"])
    places = [str(p).strip() for p in places if str(p).strip()][:4]
    font, _ = _fit_lines(draw, "  ·  ".join(places[:2]), HEAVY, (64, 56, 48, 42), SIZE[0] - 220, 1)
    rows = places if len(places) <= 2 else [places[i:i + 2] for i in range(0, len(places), 2)]
    rows = [r if isinstance(r, list) else [r] for r in rows]
    top = 330 - (len(rows) - 1) * 60
    for row_index, row in enumerate(rows):
        text = "  ·  ".join(row)
        width = draw.textlength(text, font=font)
        x = (SIZE[0] - width) / 2 + 30
        y = top + row_index * 120
        # A simple location pin before each row.
        draw.ellipse([x - 78, y - 30, x - 30, y + 18], fill=YELLOW)
        draw.polygon([(x - 74, y - 2), (x - 34, y - 2), (x - 54, y + 40)], fill=YELLOW)
        draw.ellipse([x - 63, y - 15, x - 45, y + 3], fill=NAVY)
        draw.text((x, y - 6), text, font=font, fill=WHITE, anchor="lm")
    draw.text((SIZE[0] - 48, SIZE[1] - 30), "泰国", font=_font(BOLD, 26), fill=MUTED, anchor="rd")
    image.save(output, quality=95)
    return output


def quote_card(items, output):
    image, draw = _canvas(LABELS["quote"])
    items = [i for i in items if str(i.get("says", "")).strip()][:2]
    top = 128
    height = (SIZE[1] - top - 30) / max(1, len(items))
    for index, item in enumerate(items):
        y = top + index * height
        who = str(item.get("who", "")).strip()[:14]
        # A yellow bar marks each statement, like a pull quote.
        draw.rounded_rectangle([84, y + 18, 94, y + height - 34], radius=5, fill=YELLOW)
        draw.text((130, y + 14), who + "：", font=_font(HEAVY, 36), fill=YELLOW)
        font, lines = _fit_lines(draw, item.get("says", ""), BOLD, (40, 36, 32, 28), SIZE[0] - 190,
                                 2 if len(items) > 1 else 4)
        for line_index, line in enumerate(lines):
            draw.text((130, y + 70 + line_index * (font.size + 12)), line, font=font, fill=WHITE)
    image.save(output, quality=95)
    return output


def render_card(visual: dict, output: str) -> str | None:
    """Draw the card for a segment's visual suggestion; None when it has no data."""
    kind = visual.get("type")
    try:
        if kind == "timeline" and visual.get("items"):
            return timeline_card(visual["items"], output)
        if kind == "number" and visual.get("items"):
            return number_card(visual["items"], output)
        if kind == "map" and visual.get("places"):
            return map_card(visual["places"], output)
        if kind == "quote" and visual.get("items"):
            return quote_card(visual["items"], output)
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    return None
