"""手动上传的成片版式。

- newsroom「中文社版式」：现有模板，大标题在上方、素材在中间（不经过这里，原样不动）。
- fullscreen「全屏竖版」：画面从头到尾铺满 9:16，没有固定标题区和中间素材框；
  本工作区的透明品牌层（左上竖签和圆标）整片叠加，标题只用于封面，
  字幕白字黑边、在画面 72%–76% 高度（字幕由原有渲染器按 custom_position 画）。

已经剪好的竖版素材按编辑上传的顺序从头播放、保留构图，不再按口播重剪；
横屏或非标准画幅按编辑在上传页选的处理方式：完整保留（上下或左右模糊补边）或裁满。
品牌层只用本工作区自己的文件（resource/public/news-fullscreen-brand.png）；没有就不开放全屏竖版。
"""
from __future__ import annotations

from contextlib import ExitStack
from functools import lru_cache
import math
import os
import re
import subprocess
from pathlib import Path
import tempfile
from uuid import uuid4

from loguru import logger
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from app.services import news_military
from app.utils import file_security, utils

NEWSROOM, FULLSCREEN = "newsroom", "fullscreen"
LAYOUTS = {NEWSROOM: "中文社版式", FULLSCREEN: "全屏竖版"}
FITS = {"auto": "竖屏铺满，其他完整保留", "contain": "完整保留（模糊补边）", "cover": "裁满画面"}
BRAND_FILE = "news-fullscreen-brand.png"
SIZE = (1080, 1920)
TITLE_TOP = 0.605            # 大标题从画面 60.5% 高度开始，两行大约到 69%（样片位置）
TITLE_LEFT = 104
TITLE_FONT = "SourceHanSansSC-Heavy.otf"
PHOTO_SECONDS = 3.5          # 和视频混在一起时，每张图片停留的时间
VERTICAL = (0.50, 0.62)      # 宽高比在这个范围内算竖屏（9:16 = 0.5625）
# 字幕交给原有渲染器：custom_position 75 时，一到两行字幕的中线约在 73%–75% 高度
SUBTITLE_SETTINGS = {"subtitle_position": "custom", "custom_position": 75.0, "text_fore_color": "#FFFFFF",
                     "stroke_color": "#000000", "stroke_width": 3, "text_background_color": False,
                     "rounded_subtitle_background": False}


# 品牌条周围向外扩散的圆环（按用户给的 16 秒绿幕样片逐帧量出来的）：
# 圆心在竖签中轴；每 0.8 秒发出一圈，每圈走 2.4 秒，所以同时看到 3 圈；
# 半径 60 → 192（最外圈刚好碰到画面左边），先快后慢；开头淡入、末尾淡出并变细；画在品牌条下面。
RING_CENTER = (192, 248)
RING_PERIOD = 0.8
RING_COUNT = 3
RING_RADIUS = (60.0, 192.0)
RING_EASE = 2.2
RING_WIDTH = (8.0, 2.0)         # 刚发出时粗 8 像素，扩到最外圈时细到 2 像素（和品牌图里那几圈静态圆环的粗细一致）
RING_BAR = (150, 232)            # 竖签占的列；品牌图里画死的圆环都在这两列之外
RING_COLOR = (70, 45, 135)        # 取自品牌图里圆环的颜色
RING_OPACITY = 0.9


class _Rings:
    def __init__(self):
        reach = int(RING_RADIUS[1] + RING_WIDTH[0])
        cx, cy = RING_CENTER
        self.box = (max(0, cy - reach), min(SIZE[1], cy + reach), max(0, cx - reach), min(SIZE[0], cx + reach))
        top, bottom, left, right = self.box
        ys, xs = np.mgrid[top:bottom, left:right]
        self.distance = np.hypot(xs - cx, ys - cy).astype(np.float32)
        self.rgb = np.array(RING_COLOR, dtype=np.float32)

    def alpha(self, seconds: float) -> np.ndarray:
        alpha = np.zeros_like(self.distance)
        for ring in range(RING_COUNT):
            life = ((seconds / RING_PERIOD + ring) % RING_COUNT) / RING_COUNT
            radius = RING_RADIUS[0] + (RING_RADIUS[1] - RING_RADIUS[0]) * (1 - (1 - life) ** RING_EASE)
            strength = min(1.0, life / 0.07) * min(1.0, (1 - life) / 0.12) * RING_OPACITY
            width = RING_WIDTH[0] + (RING_WIDTH[1] - RING_WIDTH[0]) * (radius - RING_RADIUS[0]) / (RING_RADIUS[1] - RING_RADIUS[0])
            alpha = np.maximum(alpha, np.clip(width / 2 + 0.5 - np.abs(self.distance - radius), 0, 1) * strength)
        return alpha

    def apply(self, frame: np.ndarray, seconds: float) -> np.ndarray:
        top, bottom, left, right = self.box
        region = frame[top:bottom, left:right].astype(np.float32)
        alpha = self.alpha(seconds)[..., None]
        frame[top:bottom, left:right] = (region * (1 - alpha) + self.rgb * alpha).astype(np.uint8)
        return frame


# ---------------------------------------------------------------- 选项和请求

def brand_path() -> Path | None:
    filename = news_military.FULLSCREEN_OVERLAY if news_military.in_render() else BRAND_FILE
    path = Path(utils.public_dir()) / filename
    try:
        with Image.open(path) as image:
            if image.size == SIZE and image.mode == "RGBA":
                return path
    except (OSError, ValueError):
        pass
    return None


def options() -> list[dict]:
    ready = brand_path() is not None
    return [
        {"id": NEWSROOM, "name": LAYOUTS[NEWSROOM], "available": True, "default": True,
         "description": "大标题在上方、素材在中间的固定模板"},
        {"id": FULLSCREEN, "name": LAYOUTS[FULLSCREEN], "available": ready, "default": False,
         "description": "画面铺满 9:16，左上叠本工作区品牌，开头大标题，字幕白字黑边",
         "reason": "" if ready else "本工作区还没有全屏竖版的品牌层，暂不能选"},
    ]


def request_settings(body: dict) -> dict:
    """/jobs/upload 的版式参数。默认（不传或 newsroom）返回空，和原来完全一样。"""
    layout = str(body.get("layout") or NEWSROOM)
    if layout not in LAYOUTS:
        raise ValueError("成片版式无效，请重新选择。")
    if layout == NEWSROOM:
        return {}
    if brand_path() is None:
        raise ValueError("本工作区还没有全屏竖版的品牌层，请先用中文社版式。")
    fit = str(body.get("frame_fit") or "auto")
    if fit not in FITS:
        raise ValueError("横屏素材的处理方式无效，请重新选择。")
    return {"news_layout": FULLSCREEN, "news_frame_fit": fit}


# ---------------------------------------------------------------- 画面

def is_vertical(width, height) -> bool:
    return height > 0 and VERTICAL[0] <= width / height <= VERTICAL[1]


def _crops_to_fill(width, height, fit):
    return fit == "cover" or (fit == "auto" and is_vertical(width, height))


def _asset_fills_frame(asset):
    width, height = asset.get("width"), asset.get("height")
    if not width or not height:
        return False
    return (_crops_to_fill(width, height, asset.get("fit"))
            or width * SIZE[1] == height * SIZE[0])


def can_brand_full_timeline(materials):
    return bool(materials) and all(
        (info := (material.source_info or {})).get("layout") == FULLSCREEN and _asset_fills_frame(info)
        for material in materials
    )


def fit_picture(picture: Image.Image, fit: str) -> Image.Image:
    """一张素材画面 → 1080×1920。竖屏或选了裁满：铺满（居中裁）；否则完整保留，背景用同一画面模糊补满。"""
    picture = picture.convert("RGB")
    if _crops_to_fill(*picture.size, fit):
        return ImageOps.fit(picture, SIZE, Image.Resampling.BILINEAR)
    small = ImageOps.fit(picture, (SIZE[0] // 6, SIZE[1] // 6), Image.Resampling.BILINEAR)
    background = small.filter(ImageFilter.GaussianBlur(6)).resize(SIZE, Image.Resampling.BILINEAR)
    background = Image.eval(background, lambda value: int(value * 0.72))
    foreground = ImageOps.contain(picture, SIZE, Image.Resampling.BILINEAR)
    background.paste(foreground, ((SIZE[0] - foreground.width) // 2, (SIZE[1] - foreground.height) // 2))
    return background


class _Overlay:
    """预先算好的半透明叠加层，只在不透明的那一块做混合。"""

    def __init__(self, image: Image.Image):
        rgba = np.asarray(image.convert("RGBA"), dtype=np.float32)
        alpha = rgba[..., 3]
        rows, cols = np.flatnonzero(alpha.max(axis=1) > 0), np.flatnonzero(alpha.max(axis=0) > 0)
        if not rows.size:
            self.box = None
            return
        self.box = (int(rows[0]), int(rows[-1]) + 1, int(cols[0]), int(cols[-1]) + 1)
        top, bottom, left, right = self.box
        self.rgb = rgba[top:bottom, left:right, :3]
        self.alpha = (alpha[top:bottom, left:right] / 255.0)[..., None]

    def apply(self, frame: np.ndarray, strength: float = 1.0) -> np.ndarray:
        if self.box is None or strength <= 0:
            return frame
        top, bottom, left, right = self.box
        alpha = self.alpha * strength
        region = frame[top:bottom, left:right].astype(np.float32)
        frame[top:bottom, left:right] = (region * (1 - alpha) + self.rgb * alpha).astype(np.uint8)
        return frame


@lru_cache(maxsize=2)
def _brand(path: str) -> _Overlay:
    with Image.open(path) as image:
        return _Overlay(_without_static_rings(image))


def _without_static_rings(image: Image.Image) -> Image.Image:
    """品牌图里有几圈画死的圆环。成片里圆环改成动的，所以把图里竖签两侧的静态圆环擦掉，只留竖签和圆标。"""
    rgba = np.array(image.convert("RGBA"))
    if rgba.shape[:2] != (SIZE[1], SIZE[0]):
        return image
    ys, xs = np.mgrid[0:SIZE[1], 0:SIZE[0]]
    near = np.hypot(xs - RING_CENTER[0], ys - RING_CENTER[1]) <= RING_RADIUS[1] + 6
    rgba[near & ((xs < RING_BAR[0]) | (xs > RING_BAR[1])), 3] = 0
    return Image.fromarray(rgba, "RGBA")


def _missing_badge_spans(samples, timestamps):
    """Find transitions at the midpoint between adjacent source frames."""
    from app.services.mobile_works import _has_fullscreen_corner_badge

    sample = Image.new("RGB", (160, 284))
    missing, start, previous = [], None, None
    for timestamp in timestamps:
        pixels = samples.read(32 * 74 * 3)
        if len(pixels) != 32 * 74 * 3:
            raise ValueError("Missing frame at source timestamp")
        sample.paste(Image.frombytes("RGB", (32, 74), pixels), (12, 0))
        present = _has_fullscreen_corner_badge(sample)
        boundary = (previous + timestamp) / 2 if previous is not None else timestamp - .001
        if not present and start is None:
            start = boundary
        elif present and start is not None:
            missing.append((start, boundary))
            start = None
        previous = timestamp
    if previous is None or samples.read(1):
        raise ValueError("Cannot match corner samples to source timestamps")
    if start is not None:
        missing.append((start, None))
    return missing


def _frame_times(frame_log):
    for line in frame_log:
        match = re.search(r"\bn:\s*\d+\s+pts:.*?\bpts_time:\s*([-+\d.eE]+)", line)
        if match:
            yield float(match[1])


def _write_brand_loop(brand, output, command):
    """One cycle of the existing fullscreen animation, with transparent pixels."""
    width, height = 400, 614
    with Image.open(brand) as image:
        clean = _without_static_rings(image).crop((0, 0, width, height))
    rings = _Rings()
    pixels = np.empty((height, width, 4), dtype=np.uint8)
    pixels[..., :3] = RING_COLOR
    frame_rate = 30
    for index in range(round(RING_PERIOD * RING_COUNT * frame_rate)):
        pixels[..., 3] = 0
        top, bottom, left, right = rings.box
        strength = rings.alpha(index / frame_rate)
        pixels[top:bottom, left:right, 3] = np.rint(strength * 255).astype(np.uint8)
        frame = Image.fromarray(pixels)
        frame.alpha_composite(clean)
        frame.save(output.parent / f"mark-{index:03d}.png")
    subprocess.run([*command, "-framerate", str(frame_rate), "-i", str(output.parent / "mark-%03d.png"),
                    "-c:v", "qtrle", str(output)], check=True, capture_output=True, timeout=40)


def apply_missing_brand(movie, metadata, *, brand=None):
    """Add the animated mark at source frame boundaries and preserve audio."""
    from app.services.news_country import SITE_HOST

    if SITE_HOST != "thais.com" or metadata["width"] >= metadata["height"]:
        return False
    brand = brand or brand_path()
    if brand is None:
        return False
    width, height = metadata["width"], metadata["height"]
    scale = min(width / SIZE[0], height / SIZE[1])
    reference_width, reference_height = round(SIZE[0] * scale), round(SIZE[1] * scale)
    movie = Path(movie)
    ffmpeg = [utils.get_ffmpeg_binary(), "-nostdin", "-v", "error", "-y"]
    with tempfile.TemporaryDirectory(prefix=".portrait-brand-", dir=movie.parent) as work:
        folder = Path(work)
        samples = folder / "corners.rgb"
        timestamps = folder / "frames.log"
        with timestamps.open("w") as frame_log:
            subprocess.run([*ffmpeg, "-v", "info", "-nostats", "-protocol_whitelist", "file,pipe",
                            "-i", str(movie), "-map", "0:V:0",
                            "-vf", f"crop={reference_width}:{reference_height}:0:0:exact=1,"
                                   "scale=160:284,crop=32:74:12:0,showinfo=checksum=0",
                            "-fps_mode", "passthrough", "-pix_fmt", "rgb24", "-threads", "1",
                            "-f", "rawvideo", str(samples)], check=True, stderr=frame_log, timeout=120)
        with samples.open("rb") as frames, timestamps.open() as frame_log:
            spans = _missing_badge_spans(frames, _frame_times(frame_log))
        if not spans:
            return False
        animation = folder / "mark.mov"
        _write_brand_loop(brand, animation, ffmpeg)
        mark_width = max(2, round(400 * scale / 2) * 2)
        mark_height = max(2, round(614 * scale / 2) * 2)
        enabled = "+".join(f"gte(t,{start:.6f})" + (f"*lt(t,{end:.6f})" if end is not None else "")
                           for start, end in spans)
        graph = (f"[1:v]scale={mark_width}:{mark_height}[mark];"
                 f"[0:V:0][mark]overlay=0:0:shortest=1:enable='{enabled}'[video]")
        rendered = folder / "video.mp4"
        subprocess.run([*ffmpeg, "-protocol_whitelist", "file,pipe", "-i", str(movie),
                        "-stream_loop", "-1", "-i", str(animation), "-filter_complex_threads", "2",
                        "-filter_complex", graph, "-map", "[video]", "-map", "0:a?",
                        "-c:v", "libx264", "-threads", "3", "-preset", "veryfast", "-crf", "19",
                        "-fps_mode", "passthrough", "-c:a", "copy", "-movflags", "+faststart",
                        str(rendered)], check=True, capture_output=True, timeout=max(120, metadata["duration"] * 5))
        rendered.chmod(movie.stat().st_mode & 0o777)
        os.replace(rendered, movie)
    return True


def add_cover_logo(picture: Image.Image, brand: Path) -> Image.Image:
    """Place the round newsroom mark after the photograph and title are composed."""
    with Image.open(brand) as image:
        logo = image.crop((146, 521, 236, 614))
    logo = logo.resize((round(picture.width / 12), round(picture.width * 93 / 1080)),
                       Image.Resampling.LANCZOS)
    margin = round(picture.width * 0.045)
    picture.paste(logo, (margin, margin), logo)
    return picture


def prepare_generated_brand(movie, cover, branded_cover, aspect):
    """Brand the combined portrait before the regular subtitle and cover export."""
    from app.services.news_country import SITE_HOST
    from app.services.material_upload import MaterialUploadError, mobile_video_metadata

    if news_military.in_render():
        # The military animation is composed in render_visuals.
        return cover
    if SITE_HOST != "thais.com" or aspect != "9:16":
        return cover
    brand = brand_path()
    if brand is None:
        return cover
    try:
        apply_missing_brand(movie, mobile_video_metadata(movie), brand=brand)
    except (MaterialUploadError, OSError, ValueError, subprocess.SubprocessError) as exc:
        logger.warning(f"portrait branding unavailable ({type(exc).__name__}): {Path(movie).name}")
    if not cover:
        return cover
    try:
        with Image.open(cover) as image:
            add_cover_logo(image.convert("RGB"), brand).save(branded_cover, quality=94)
        return branded_cover
    except (OSError, ValueError) as exc:
        logger.warning(f"portrait cover mark unavailable ({type(exc).__name__})")
        return cover


def _cover_frame(picture: Image.Image, has_badge) -> Image.Image:
    """Trim the source overlays while keeping recognizable faces and headroom."""
    if not has_badge(picture):
        return picture
    from app.services.news_focus import detect_faces

    width, height = picture.size
    top, bottom = round(height * .325), round(height * .72)
    min_face = min(width, height) * .045
    for left, face_top, right, face_bottom, _ in detect_faces(picture):
        face_height = face_bottom - face_top
        if min(right - left, face_height) >= min_face and face_bottom <= bottom:
            top = min(top, max(0, math.floor(face_top - face_height * .45)))
    return picture.crop((0, top, width, bottom))


def _cover_candidates(folder, batch, materials, first_frames):
    from app.services.mobile_works import _has_fullscreen_corner_badge

    frames = []
    # Give each source a chance before taking additional samples from long clips.
    for fraction in (None, .50, .75, .25):
        for material, first in zip(materials, first_frames):
            asset = material["source_info"]
            if fraction is not None and asset["kind"] != "video":
                continue
            if fraction is None:
                with Image.open(first) as image:
                    picture = image.convert("RGB")
            else:
                timestamp = asset["start"] + (asset["end"] - asset["start"]) * fraction
                picture = fit_picture(_first_frame(asset["file"], "video", timestamp), asset["fit"])
            candidate = folder / f"news-fullscreen-{batch}-poster-{len(frames):02d}.jpg"
            _cover_frame(picture, _has_fullscreen_corner_badge).save(candidate, quality=94)
            frames.append(str(candidate))
            if len(frames) == 8:
                return frames
    return frames


def _title_lines(title: str, font, width: int) -> list[str]:
    title = " ".join(str(title or "").split())[:60]
    parts = title.split(" ")
    if len(parts) == 2 and all(font.getlength(part) <= width for part in parts):
        return parts
    lines, line = [], ""
    for char in title.replace(" ", ""):
        if font.getlength(line + char) > width and line:
            lines.append(line)
            line = char
        else:
            line += char
    if line:
        lines.append(line)
    return lines


def title_image(title: str) -> Image.Image:
    """竖屏备用封面的标题：白字、深色描边、左对齐。"""
    canvas = Image.new("RGBA", SIZE, (0, 0, 0, 0))
    if not str(title or "").strip():
        return canvas
    draw = ImageDraw.Draw(canvas)
    path = str(Path(utils.font_dir()) / TITLE_FONT)
    width = SIZE[0] - 2 * TITLE_LEFT
    for size in range(72, 39, -2):
        font = ImageFont.truetype(path, size)
        lines = _title_lines(title, font, width)
        if len(lines) <= 2 or size == 40:
            break
    lines = lines[:3]
    top = int(SIZE[1] * TITLE_TOP)
    for line in lines:
        box = draw.textbbox((0, 0), line, font=font, stroke_width=6)
        draw.text((TITLE_LEFT - box[0], top - box[1]), line, font=font, fill="white",
                  stroke_width=6, stroke_fill="#1B1230")
        top += box[3] - box[1] + int(size * 0.28)
    return canvas


# ---------------------------------------------------------------- 准备（news.prepare_manual_params 调用）

def _probe(path: str) -> tuple[str, float, tuple[int, int]]:
    from app.services import news_uploaded_media

    if news_uploaded_media.is_video(path):
        from moviepy import VideoFileClip

        with VideoFileClip(path, audio=False) as clip:
            duration = float(clip.duration or 0)
            if not math.isfinite(duration) or duration <= 0:
                raise ValueError("上传的视频时长无效，请换一个完整的视频文件。")
            return "video", duration, tuple(clip.size)
    with Image.open(path) as image:
        return "image", 0.0, image.size


def _first_frame(path: str, kind: str, start=None) -> Image.Image:
    if kind == "video":
        from moviepy import VideoFileClip

        with VideoFileClip(path, audio=False) as clip:
            return Image.fromarray(clip.get_frame(start if start is not None else min(0.1, clip.duration / 2)))
    with Image.open(path) as image:
        return ImageOps.exif_transpose(image).convert("RGB")


def prepare(paths: list[str], title: str, fit: str = "auto", *, cover_title=None, script="", source_trim_start=None):
    """全屏竖版的素材记录和封面。返回 (materials, cover)。素材按上传顺序，不按口播重剪。"""
    from moviepy import VideoFileClip
    from app.services import news_existing_cover, news_uploaded_media
    from app.services.news_video_frame import opening_title_end

    brand = brand_path()
    if brand is None:
        raise ValueError("本工作区还没有全屏竖版的品牌层，请改用中文社版式。")
    folder = Path(utils.storage_dir("local_videos", create=True))
    batch = uuid4().hex
    materials, cover_sources, existing_cover = [], [], None
    for index, raw in enumerate(paths):
        path = file_security.resolve_path_within_directory(str(folder), raw)
        kind, duration, size = _probe(path)
        start = 0.0
        if source_trim_start is not None and (kind != "video" or len(paths) != 1):
            raise ValueError("一键剪辑需要一条原视频。")
        if kind == "video":
            with VideoFileClip(path, audio=False) as clip:
                start = news_uploaded_media.source_clip_start(source_trim_start, duration, clip.fps)
                opening_end = opening_title_end(clip) if start == 0 else 0.0
                if index == 0 and not opening_end and not news_military.in_render():
                    existing_cover = news_existing_cover.from_video(path, clip)
                start = max(start, opening_end)
                frame = Image.fromarray(clip.get_frame(start if start else min(0.1, duration / 2)))
        else:
            frame = _first_frame(path, kind)
        info = {"manual_upload_asset": True, "layout": FULLSCREEN, "fit": fit, "kind": kind,
                "file": path, "start": start, "end": duration, "width": size[0], "height": size[1],
                "opening_checked": kind == "video"}
        if index == 0:
            info["title"] = str(title or "")[:60]      # 保留短标题，供发布封面使用
        if kind == "image" and existing_cover is None and not news_military.in_render():
            existing_cover = news_existing_cover.from_image(path)
        frame = fit_picture(frame, fit)
        still = folder / f"news-fullscreen-{batch}-{index:02d}.png"
        frame.save(still)
        cover_sources.append(str(still))
        materials.append({"provider": "local", "url": str(still), "duration": 0, "source_info": info})
    if not materials:
        raise ValueError("请至少上传一个新闻视频或图片。")
    if existing_cover is not None:
        cover = news_existing_cover.store(existing_cover, folder)
        materials[0]["source_info"].update(existing_news_cover=True, selected_cover=cover)
        return materials, cover
    cover = None
    try:
        from app.services import news_images
        from app.services import news

        selected = folder / f"news-fullscreen-{batch}-scene.jpg"
        with tempfile.TemporaryDirectory(prefix=".fullscreen-picks-", dir=folder) as temporary:
            candidates = _cover_candidates(Path(temporary), batch, materials, cover_sources)
            includes_video = any(item["source_info"]["kind"] == "video" for item in materials)
            chosen = news_images.choose_cover_image(
                cover_title or title, script, candidates, scene_path=selected if includes_video else None,
            )
            if not selected.is_file() and chosen:
                with Image.open(chosen[0]) as picture:
                    picture.convert("RGB").save(selected, quality=95)
        if selected.is_file():
            materials[0]["source_info"]["selected_cover"] = str(selected)
            if not news_military.in_render():
                cover = news.cover_or_none(title, [str(selected)])
        if cover and all(_asset_fills_frame(item["source_info"]) for item in materials):
            with Image.open(cover) as image:
                canvas = add_cover_logo(image.convert("RGB"), brand)
            canvas.save(cover, quality=94)
    except Exception as exc:  # 封面失败不影响成片
        logger.warning(f"fullscreen cover unavailable ({type(exc).__name__}): {exc}")
    return materials, cover


# ---------------------------------------------------------------- 渲染（news_reviewed_visuals.render_uploaded_visuals 转过来）

def is_fullscreen(materials) -> bool:
    return any(((getattr(m, "source_info", None) if not isinstance(m, dict) else m.get("source_info")) or {})
               .get("layout") == FULLSCREEN for m in materials or [])


def build_schedule(assets: list[dict], duration: float) -> list[dict]:
    """按上传顺序排：视频从头播完整段，图片各停一会儿；不够长就从头再来一遍视频，够了就在结尾截断。"""
    if not math.isfinite(duration) or duration <= 0 or not assets:
        raise ValueError("上传素材或新闻时长无效。")
    videos = [i for i, row in enumerate(assets) if row["kind"] == "video"]
    photos = [i for i, row in enumerate(assets) if row["kind"] == "image"]
    hold = duration / len(photos) if photos and not videos else PHOTO_SECONDS
    schedule, position = [], 0.0

    def add(index, seconds, start=0.0):
        nonlocal position
        seconds = min(seconds, duration - position)
        if seconds > 0.001:
            schedule.append({"index": index, "kind": assets[index]["kind"], "at": position,
                             "seconds": seconds, "source_start": start})
            position += seconds

    for index, row in enumerate(assets):
        if row["kind"] == "video":
            add(index, row["end"] - row["start"], row["start"])
        else:
            add(index, hold)
    while position < duration - 0.001:
        before = position
        for index in videos or photos:
            row = assets[index]
            if videos:
                add(index, row["end"] - row["start"], row["start"])
            else:
                add(index, hold)
        if position <= before:
            break
    return schedule


def _write_source_audio(readers, schedule, duration, output, stack):
    from moviepy import CompositeAudioClip

    pieces = []
    for entry in schedule:
        reader = readers.get(entry["index"]) if entry["kind"] == "video" else None
        if reader is None or reader.audio is None:
            continue
        start = entry["source_start"]
        end = min(start + entry["seconds"], float(reader.audio.duration))
        if end > start:
            pieces.append(reader.audio.subclipped(start, end).with_start(entry["at"]))
    if not pieces:
        return
    clip = CompositeAudioClip(pieces).with_duration(duration)
    stack.callback(clip.close)
    descriptor, temporary = tempfile.mkstemp(prefix=".news-source-", suffix=".wav", dir=output.parent)
    os.close(descriptor)
    try:
        clip.write_audiofile(temporary, fps=44100, codec="pcm_f32le", nbytes=4, logger=None)
        os.replace(temporary, output)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _write_publish_cover(task_id, asset, title, brand):
    """Keep the selected scene for publication and for subsequent renders."""
    from app.services import news, news_existing_cover
    from app.services.mobile_works import _has_fullscreen_corner_badge

    task_folder = Path(utils.task_dir(task_id))
    target = task_folder / "news-fullscreen-cover.jpg"
    try:
        with tempfile.TemporaryDirectory(prefix=".fullscreen-cover-", dir=task_folder) as work:
            temporary = Path(work) / "cover.jpg"
            selected = asset.get("selected_cover") if brand is not None else None
            if selected and news_military.in_render() and Path(selected).name.startswith(("news-cover-", "news-existing-cover-")):
                selected = None
            still = Path(file_security.resolve_path_within_directory(
                utils.storage_dir("local_videos"), selected, require_file=False)) if selected else None
            if still is None or not still.is_file():
                still = Path(work) / "source.jpg"
                scene = _first_frame(asset["file"], asset["kind"], asset["start"] or None)
                _cover_frame(fit_picture(scene, asset["fit"]), _has_fullscreen_corner_badge).save(still, quality=96)
            if (not news_military.in_render() and asset.get("existing_news_cover")
                    and still.name.startswith("news-existing-cover-")):
                temporary.write_bytes(still.read_bytes())
                os.replace(temporary, target)
                return
            if not news_military.in_render() and (
                still.name.startswith("news-cover-") or news_existing_cover.from_image(still) is not None
            ):
                with Image.open(still) as image:
                    image.convert("RGB").save(temporary, quality=94)
                os.replace(temporary, target)
                return
            result = news.cover_or_none(title, [str(still)])
            if not result:
                return
            try:
                if brand is None:
                    temporary.write_bytes(Path(result).read_bytes())
                else:
                    with Image.open(result) as image:
                        add_cover_logo(image.convert("RGB"), brand).save(temporary, quality=94)
            finally:
                Path(result).unlink(missing_ok=True)
            os.replace(temporary, target)
    except Exception as exc:
        logger.warning(f"fullscreen publication cover unavailable ({type(exc).__name__}): {exc}")


def render_visuals(task_id, materials, audio_duration, threads=4, progress_callback=None,
                   keep_source_audio=True, script="", subtitle_path="", title="", preserve_source_duration=False,
                   source_intro_seconds=0):
    from moviepy import VideoClip, VideoFileClip

    from app.services import video
    from app.services.mobile_works import _has_fullscreen_corner_badge
    from app.services.news_reviewed_visuals import SOURCE_AUDIO_FILENAME, oneclick_timeline, validate_source_intro
    from app.services.news_video_frame import opening_title_end

    brand = brand_path()
    if brand is None:
        raise ValueError("本工作区还没有全屏竖版的品牌层，请改用中文社版式。")
    folder = utils.storage_dir("local_videos", create=True)
    assets = []
    for material in materials or []:
        info = dict(getattr(material, "source_info", None) or {})
        if not info.get("manual_upload_asset") or info.get("layout") != FULLSCREEN:
            raise ValueError("缺少素材确认记录。")
        info["file"] = file_security.resolve_path_within_directory(folder, info["file"])
        assets.append(info)
    channel_brand = news_military.in_render()
    overlay = None if channel_brand else _brand(str(brand))
    title = title or assets[0].get("title", "")
    rings = None if channel_brand else _Rings()

    with ExitStack() as stack:
        motion = stack.enter_context(news_military.open_motion(brand.parent)) if channel_brand else None
        readers = {}
        for index, row in enumerate(assets):
            if row["kind"] == "video":
                readers[index] = stack.enter_context(VideoFileClip(
                    row["file"], audio=bool(keep_source_audio or source_intro_seconds)))
                if row["start"] == 0 and not row.get("opening_checked"):
                    row["start"] = opening_title_end(readers[index])
                    if row["start"]:
                        row.pop("selected_cover", None)
                        row.pop("existing_news_cover", None)
        audio_duration += source_intro_seconds
        if preserve_source_duration:
            duration, schedule = oneclick_timeline(assets, audio_duration, video.fps)
        else:
            duration = math.ceil((audio_duration + 0.2) * video.fps) / video.fps
            schedule = build_schedule(assets, duration)
        source_audio = Path(utils.task_dir(task_id)) / SOURCE_AUDIO_FILENAME
        source_audio.unlink(missing_ok=True)
        logger.info(f"全屏竖版：{len(assets)} 个素材按上传顺序，共 {len(schedule)} 段，{duration:.1f} 秒。")
        full_frame = [_asset_fills_frame(row) for row in assets]
        _write_publish_cover(task_id, assets[0], assets[0].get("title") or title,
                             brand if all(full_frame) else None)
        if source_intro_seconds:
            validate_source_intro(readers, schedule, schedule[0]["source_start"], source_intro_seconds)

        @lru_cache(maxsize=8)
        def still(index):
            with Image.open(assets[index]["file"]) as image:
                return np.asarray(fit_picture(ImageOps.exif_transpose(image), assets[index]["fit"]))

        def scene(entry, local):
            index = entry["index"]
            if entry["kind"] == "image":
                return still(index).copy()
            reader = readers[index]
            moment = min(entry["source_start"] + max(0.0, local), reader.duration - 0.04)
            return np.asarray(fit_picture(Image.fromarray(reader.get_frame(moment)), assets[index]["fit"])).copy()

        last = -1.0

        def frame(current):
            nonlocal last
            current = min(duration - 0.001, max(0.0, current))
            entry = next((row for row in schedule if current < row["at"] + row["seconds"]), schedule[-1])
            result = scene(entry, current - entry["at"])
            if full_frame[entry["index"]]:
                if motion is not None:
                    result = news_military.apply_motion(result, motion, current)
                elif not _has_fullscreen_corner_badge(Image.fromarray(result)):
                    result = overlay.apply(rings.apply(result, current))
            if progress_callback and current - last >= 0.5:
                progress_callback(min(1, current / duration))
                last = current
            return result

        clip = VideoClip(frame_function=frame, duration=duration)
        stack.callback(clip.close)
        output = str(Path(utils.task_dir(task_id)) / "news-reviewed-materials.mp4")
        video._write_videofile_with_codec_fallback(clip, output, codec=video._get_configured_video_codec(),
                                                  atomic_output=True, audio=False, fps=video.fps,
                                                  threads=threads or 4, logger=None)
        if keep_source_audio or source_intro_seconds:
            _write_source_audio(readers, schedule, duration, source_audio, stack)
    if progress_callback:
        progress_callback(1)
    return output


# ---------------------------------------------------------------- 接口：品牌层图片（上传页预览用）

def routes():
    from starlette.responses import FileResponse
    from starlette.routing import Route

    from app.services import mobile_api as api

    @api._endpoint
    async def brand_image(request):
        await api._user(request)
        path = brand_path()
        if path is None:
            raise api.ApiError("本工作区没有全屏竖版品牌层。", 404)
        return FileResponse(path, media_type="image/png")

    return [Route(f"{api.PREFIX}/layouts/brand.png", brand_image, methods=["GET"])]
