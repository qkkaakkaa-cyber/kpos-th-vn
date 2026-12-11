"""Visible photo movement and dissolves inside the fixed news template."""

import math
from bisect import bisect_right
from contextlib import ExitStack
from functools import lru_cache
import os
import shutil
import tempfile
from pathlib import Path

from loguru import logger
from moviepy import VideoClip, VideoFileClip
import numpy as np
from PIL import Image, ImageOps

from app.utils import file_security, utils
from app.services.news import NEWS_PHOTO_BOX
from app.models.const import NEWS_ARTICLE_MAX_SECONDS, NEWS_UPLOAD_MAX_SECONDS

PHOTO_BOX = NEWS_PHOTO_BOX
TRANSITION_SECONDS = 0.55
PHOTO_MIN_ZOOM = 1.08
PHOTO_MAX_ZOOM = 1.20
PHOTO_MOTION_LEG_SECONDS = 8.0
ARTICLE_FOOTAGE_SHARE = 0.8


def reuse_prepared_news_video(task_id, params, paths, destination, audio_duration):
    """A complete news timeline already has its framing, motion and transitions."""
    if (not (params.news_source_url or params.news_manual_upload)
            or not params.news_visual_effects or len(paths) != 1
            or float(params.video_clip_speed or 1) != 1
            or getattr(params.video_transition_mode, "value", params.video_transition_mode)
            not in (None, "none", "")):
        return False
    folder = Path(utils.task_dir(task_id)).resolve()
    source = Path(paths[0]).resolve()
    prepared = {folder / "news-photo-effects.mp4"}
    full_source = getattr(params, "news_source_trim_start", None) is not None
    source_intro = getattr(params, "news_source_intro_seconds", 0)
    audio_duration += source_intro
    if (full_source or source_intro) and params.news_manual_upload:
        prepared = {folder / "news-reviewed-materials.mp4"}
    if (params.news_manual_upload and params.video_aspect == "9:16"
            and len(params.video_materials or []) == 1):
        upload = params.video_materials[0].source_info or {}
        if upload.get("manual_upload_asset") and upload.get("layout") == "fullscreen":
            prepared.add(folder / "news-reviewed-materials.mp4")
    if params.news_deep and params.video_materials and all(
            (item.source_info or {}).get("deep_asset") for item in params.video_materials):
        prepared.add(folder / "news-reviewed-materials.mp4")
    if source not in prepared or Path(destination).resolve().parent != folder:
        return False
    try:
        with VideoFileClip(str(source), audio=False) as clip:
            if (tuple(clip.size) != (1080, 1920) or abs(clip.fps - 30) > 0.01
                    or (full_source and clip.duration + 1 / clip.fps + 0.005 < audio_duration)
                    or (not full_source and (clip.duration + 0.001 < audio_duration + 0.1
                                            or params.video_clip_duration < audio_duration + 0.1))):
                return False
        fd, temporary = tempfile.mkstemp(prefix=".prepared-news-", suffix=".mp4", dir=folder)
        os.close(fd)
        try:
            shutil.copyfile(source, temporary)
            os.replace(temporary, destination)
        finally:
            Path(temporary).unlink(missing_ok=True)
        logger.info("Reused complete news timeline without another video encode")
        return True
    except (OSError, ValueError):
        return False


def _smoothstep(value):
    value = min(1.0, max(0.0, value))
    return value * value * (3 - 2 * value)


class _DiskPhotos:
    """Decode only the photo being rendered and its neighbours."""

    def __init__(self, paths, box):
        self.paths = paths
        self.box = box
        self._read = lru_cache(maxsize=4)(self._read)

    def __len__(self):
        return len(self.paths)

    def _read(self, index):
        with Image.open(self.paths[index]) as image:
            return image.crop(self.box).convert("RGB")

    def __getitem__(self, index):
        return self._read(index)


class NewsPhotoTimeline:
    def __init__(
        self, cards, duration, photo_box=PHOTO_BOX, footage=None, backdrop=None, *,
        photo_paths=None, fps=None, max_footage_slots=3, verified_footage=(), preserve_photo_edges=False,
        prefer_full_footage=False,
    ):
        limit = NEWS_UPLOAD_MAX_SECONDS if photo_paths else NEWS_ARTICLE_MAX_SECONDS
        if not math.isfinite(duration) or not 0 < duration <= limit + 1:
            raise ValueError(f"新闻画面超出 {limit // 60} 分钟时长限制。")
        if not cards:
            raise ValueError("没有可用的新闻图片。")
        self.duration = duration
        self.base = np.array(cards[0], dtype=np.uint8, copy=True)
        self.box = photo_box
        left, top, right, bottom = photo_box
        if not (
            0 <= left < right <= self.base.shape[1]
            and 0 <= top < bottom <= self.base.shape[0]
        ):
            raise ValueError("新闻图片区域超出画面。")
        if any(np.asarray(card).shape != self.base.shape for card in cards):
            raise ValueError("新闻图片版式尺寸不一致。")
        if photo_paths:
            self.photos = _DiskPhotos(photo_paths, self.box)
        else:
            self.photos = [
                Image.fromarray(np.asarray(card)[top:bottom, left:right]) for card in cards
            ]
        self.backdrop = (
            backdrop.copy()
            if backdrop is not None
            else Image.fromarray(self.base[top:bottom, left:right])
        )
        if self.backdrop.size != (right - left, bottom - top):
            raise ValueError("新闻画面背景尺寸不一致。")
        self.footage = footage
        self.verified_footage = tuple(verified_footage)
        self.preserve_photo_edges = preserve_photo_edges
        self.prefer_full_footage = prefer_full_footage
        self.scenes = [("photo", index) for index in range(len(self.photos))]
        if footage:
            for index in range(min(max_footage_slots, len(self.photos))):
                self.scenes.insert(index * 2, ("video", index))
        # Uploaded photos can use shorter slots when the editor supplies many.
        # If there are more photos than frames, sample evenly across the batch.
        available = max(1, int(duration * fps)) if photo_paths and fps else max(1, int(duration / 2))
        count = min(len(self.scenes), available)
        if photo_paths and 1 < count < len(self.scenes):
            self.scenes = [self.scenes[round(i * (len(self.scenes) - 1) / (count - 1))]
                           for i in range(count)]
        else:
            self.scenes = self.scenes[:count]
        self.transition = (
            min(TRANSITION_SECONDS, duration / (4 * count)) if count > 1 else 0
        )
        self.segment = (duration + (count - 1) * self.transition) / count
        self.stride = self.segment - self.transition
        self.scene_durations = [self.segment] * count
        if footage:
            # Do not freeze the last video frame to fill a long photo slot.
            # Only the approved continuous range is played; photos take up
            # the remaining narration time.
            for index, (kind, _) in enumerate(self.scenes):
                if kind == "video":
                    self.scene_durations[index] = min(self.segment, max(0.1, footage.duration - 0.05))
            photos = [i for i, (kind, _) in enumerate(self.scenes) if kind == "photo"]
            extra = self.segment * count - sum(self.scene_durations)
            for index in photos:
                self.scene_durations[index] += extra / len(photos)
        if self.verified_footage:
            self._plan_verified_mix()
        self.scene_starts = [0.0]
        for seconds in self.scene_durations[:-1]:
            self.scene_starts.append(self.scene_starts[-1] + seconds - self.transition)

    def _plan_verified_mix(self):
        remaining = self.duration if self.prefer_full_footage else self.duration * ARTICLE_FOOTAGE_SHARE
        scenes, lengths = [], []
        for index, clip in enumerate(self.verified_footage):
            if not math.isfinite(clip.duration):
                continue
            seconds = min(remaining, clip.duration - 0.05)
            if seconds >= 0.1:
                scenes.append(("video", index))
                lengths.append(seconds)
                remaining -= seconds
                if self.prefer_full_footage and remaining <= 0:
                    self.scenes, self.scene_durations = scenes, lengths
                    self.transition = 0.0
                    return
        if not scenes:
            return
        photo_count = min(2, len(self.photos))
        scenes.extend(("photo", index) for index in range(photo_count))
        self.transition = min(TRANSITION_SECONDS, self.duration / (4 * len(scenes)), min(lengths) / 2)
        photo_seconds = (self.duration - sum(lengths) + (len(scenes) - 1) * self.transition) / photo_count
        self.scenes = scenes
        self.scene_durations = [*lengths, *([photo_seconds] * photo_count)]
        self.segment = photo_seconds

    def video_clip(self, scene_index):
        return self.verified_footage[self.scenes[scene_index][1]] if self.verified_footage else self.footage

    def video_start(self, scene_index):
        if self.verified_footage:
            return 0.0
        identity = self.scenes[scene_index][1]
        return max(0.0, self.footage.duration - self.scene_durations[scene_index] - 0.05) * identity / 2

    def _photo(self, index, local_time):
        kind, identity = self.scenes[index]
        if kind == "video":
            start = self.video_start(index)
            clip = self.video_clip(index)
            frame = clip.get_frame(min(start + max(0, local_time), clip.duration - 0.05))
            size = (self.box[2] - self.box[0], self.box[3] - self.box[1])
            frame_image = Image.fromarray(frame)
            if self.preserve_photo_edges:
                picture = ImageOps.contain(frame_image, size, Image.Resampling.BILINEAR)
            else:
                picture = ImageOps.fit(frame_image, size, Image.Resampling.BILINEAR)
            canvas = self.backdrop.copy()
            canvas.paste(
                picture,
                ((size[0] - picture.width) // 2, (size[1] - picture.height) // 2),
            )
            return canvas
        # Overscan keeps every edge filled throughout the more visible move.
        # Only the photo changes; the brand, title and window remain fixed.
        picture = self.photos[identity]
        if self.preserve_photo_edges:
            return picture
        # Long-held photos complete a move in eight seconds, then ease back.
        # This keeps single-photo stories moving without jumping at a loop edge.
        phase = (max(0.0, min(local_time, self.segment)) /
                 min(self.segment, PHOTO_MOTION_LEG_SECONDS)) % 2
        progress = _smoothstep(phase if phase <= 1 else 2 - phase)
        zoom = PHOTO_MIN_ZOOM + (PHOTO_MAX_ZOOM - PHOTO_MIN_ZOOM) * (
            progress if identity % 2 == 0 else 1 - progress
        )
        width, height = picture.size
        direction = 1 if identity % 2 == 0 else -1
        left = (width * zoom - width) * (0.5 + direction * (progress - 0.5) * 0.8)
        top = (height * zoom - height) / 2
        # One fractional affine sample per output pixel, without integer-sized
        # resize/crop steps that can shake otherwise smooth camera movement.
        return picture.transform(
            (width, height), Image.Transform.AFFINE,
            (1 / zoom, 0, left / zoom, 0, 1 / zoom, top / zoom),
            resample=Image.Resampling.BILINEAR,
        )

    def frame(self, current_time):
        current_time = min(self.duration, max(0.0, current_time))
        index = min(bisect_right(self.scene_starts, current_time) - 1, len(self.scenes) - 1)
        local_time = current_time - self.scene_starts[index]
        picture = self._photo(index, local_time)
        if index > 0 and local_time < self.transition:
            previous = self._photo(index - 1, current_time - self.scene_starts[index - 1])
            picture = Image.blend(
                previous, picture, _smoothstep(local_time / self.transition)
            )
        frame = self.base.copy()
        left, top, right, bottom = self.box
        frame[top:bottom, left:right] = np.asarray(picture)
        return frame


def render_news_visuals(
    task_id,
    materials,
    audio_duration,
    threads=4,
    progress_callback=None,
    footage_files=None,
    manual_upload=False,
):
    from app.services import video

    cards, paths = [], []
    inputs = (materials or []) if manual_upload else (materials or [])[:8]
    for material in inputs:
        source = file_security.resolve_path_within_directory(
            utils.storage_dir("local_videos", create=True), material.url
        )
        with Image.open(source) as image:
            if image.size != (1080, 1920):
                raise ValueError("新闻动效需要1080×1920的新闻版式图片。")
            paths.append(source)
            if not manual_upload or not cards:
                cards.append(np.array(image.convert("RGB")))
    # Cover the combiner's safety margin, then let the existing pipeline trim to narration.
    readers = ExitStack()
    footage = clip = None
    try:
        from app.services.news_country import BACKGROUND, SITE_HOST

        with Image.open(Path(utils.public_dir()) / BACKGROUND) as background:
            backdrop = (
                background.convert("RGB")
                .resize((1080, 1920), Image.Resampling.LANCZOS)
                .crop(PHOTO_BOX)
            )
        source_info = (inputs[0].source_info or {}) if inputs else {}
        quick_verified = bool(source_info.get("quick_verified_footage"))
        verified_footage = []
        if footage_files and quick_verified and SITE_HOST == "thais.com":
            root = utils.storage_dir("local_videos", create=True)
            for file in footage_files[:2]:
                try:
                    path = file_security.resolve_path_within_directory(root, file)
                    verified_footage.append(readers.enter_context(VideoFileClip(path, audio=False)))
                except (OSError, ValueError):
                    logger.warning("Approved news footage is unavailable; continuing with the remaining visuals.")
        elif footage_files:
            footage_path = file_security.resolve_path_within_directory(
                utils.storage_dir("local_videos", create=True), footage_files[0]
            )
            footage = readers.enter_context(VideoFileClip(footage_path, audio=False))
        # Round up to a complete frame, covering the combiner's safety margin.
        duration = math.ceil((audio_duration + 0.2) * video.fps) / video.fps
        timeline = NewsPhotoTimeline(
            cards, duration, footage=footage, backdrop=backdrop,
            photo_paths=paths if manual_upload else None, fps=video.fps,
            max_footage_slots=1 if quick_verified else 3, verified_footage=verified_footage,
            preserve_photo_edges=bool(source_info.get("preserve_photo_edges")),
            prefer_full_footage=bool(source_info.get("prefer_full_footage")),
        )
        output = str(Path(utils.task_dir(task_id)) / "news-photo-effects.mp4")
        reported = -1.0

        def frame(current_time):
            nonlocal reported
            if progress_callback and current_time - reported >= 0.5:
                progress_callback(min(1.0, current_time / timeline.duration))
                reported = current_time
            return timeline.frame(current_time)

        logger.info(
            f"rendering news photo movement ({PHOTO_MIN_ZOOM:g}–{PHOTO_MAX_ZOOM:g}x) and {TRANSITION_SECONDS}s dissolves: {len(timeline.photos)} images"
        )
        # Large batches use the streaming renderer instead of opening every
        # photo as a separate FFmpeg input at the same time.
        if len(timeline.scenes) <= 24:
            try:
                from app.services.news_fast_render import render_photo_timeline

                render_photo_timeline(timeline, output, threads, progress_callback)
                logger.info("Native news timeline encoding completed")
                return output
            except Exception as exc:
                logger.warning(f"Native timeline encoding unavailable, using existing renderer: {type(exc).__name__}")
        clip = VideoClip(frame_function=frame, duration=timeline.duration)
        video._write_videofile_with_codec_fallback(
            clip,
            output,
            codec=video._get_configured_video_codec(),
            atomic_output=True,
            audio=False,
            fps=video.fps,
            threads=threads or 4,
            logger=None,
        )
    finally:
        if clip:
            clip.close()
        readers.close()
    if progress_callback:
        progress_callback(1.0)
    return output
