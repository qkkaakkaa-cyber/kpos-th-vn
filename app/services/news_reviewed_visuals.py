"""Use every selected, approved source inside the existing fixed news layout."""

from contextlib import ExitStack
from functools import lru_cache
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile

from loguru import logger
from moviepy import CompositeAudioClip, VideoClip, VideoFileClip
import numpy as np
from PIL import Image, ImageDraw, ImageOps

from app.models.const import NEWS_UPLOAD_MAX_SECONDS
from app.services.news_visuals import ARTICLE_FOOTAGE_SHARE, NewsPhotoTimeline, PHOTO_BOX, _smoothstep
from app.services.news_video_frame import clip_news_graphics, crop_caption_band, crop_news_card, trim_black_borders
from app.utils import file_security, utils

SOURCE_AUDIO_FILENAME = 'news-source-audio.wav'
REVIEWED_VIDEO_FILENAME = 'news-reviewed-materials.mp4'


def _fit_frame(frame, size):
    """Remove embedded bars, then fill the window using a proportional crop."""
    picture = trim_black_borders(frame)
    return np.asarray(ImageOps.fit(picture, size, Image.Resampling.BILINEAR))


def _fit_number_card(picture, size):
    """Fit the entire graphic and extend its background to fill the window."""
    picture = ImageOps.contain(picture, size, Image.Resampling.BILINEAR)
    extra_width = size[0] - picture.width
    extra_height = size[1] - picture.height
    left = extra_width // 2
    top = extra_height // 2
    return np.pad(np.asarray(picture),
                  ((top, extra_height - top), (left, extra_width - left), (0, 0)), mode="edge")


def build_schedule(assets, duration):
    if not math.isfinite(duration) or not 0 < duration <= 91 or not assets:
        raise ValueError("已确认素材或新闻时长无效。")
    videos = [(index, row) for index, row in enumerate(assets) if row["kind"] == "video"]
    photos = [(index, row) for index, row in enumerate(assets) if row["kind"] == "image"]
    natural = sum(row["end"] - row["start"] for _, row in videos)
    if videos and not photos and all(row.get("edit_mode") == "视频剪辑" for _, row in videos):
        # Repeat only the exact reviewed ranges, preserving natural motion
        # instead of silently turning a video-only edit into still pictures.
        schedule, remaining, position = [], duration, 0.0
        while remaining > 0.001:
            for index, row in videos:
                seconds = min(remaining, row["end"] - row["start"])
                if seconds <= 0:
                    raise ValueError("已确认的视频片段时长无效。")
                schedule.append({"index": index, "kind": "video", "seconds": seconds, "at": position})
                position += seconds
                remaining -= seconds
                if remaining <= 0.001:
                    break
        return schedule
    photo_budget = min(duration * 0.25, len(photos) * 4) if photos and videos else (duration if photos else 0)
    video_budget = min(natural, duration - photo_budget)
    schedule = []
    for index, row in videos:
        seconds = (row["end"] - row["start"]) * video_budget / natural
        if seconds > 0:
            schedule.append({"index": index, "kind": "video", "seconds": seconds})
    remaining = duration - video_budget
    if remaining > 0:
        # A still from an approved video is also an approved visual. Fill a
        # shortfall with that still rather than looping arbitrary video ranges.
        chosen = photos or [(videos[-1][0], videos[-1][1])]
        schedule.extend({"index": index, "kind": "image", "seconds": remaining / len(chosen)} for index, _ in chosen)
    position = 0.0
    for entry in schedule:
        entry["at"] = position
        position += entry["seconds"]
    return schedule


def oneclick_timeline(assets, audio_duration, fps):
    if len(assets) != 1 or assets[0]["kind"] != "video":
        raise ValueError("一键剪辑需要一条原视频。")
    start = assets[0]["start"]
    duration = math.floor((assets[0]["end"] - start) * fps + 1e-6) / fps
    if duration <= 0 or audio_duration > duration + 1 / fps:
        raise ValueError("口播超过裁剪后的视频时长，请缩短口播或少裁一点片头。")
    if duration > 240:
        raise ValueError("裁剪后的原视频超过四分钟，请截取较短的视频后重试。")
    return duration, [{"index": 0, "kind": "video", "seconds": duration, "at": 0.0,
                       "source_start": start}]


def _without_opening_titles(assets, minimum_seconds):
    """Keep the original ranges if trimming would leave insufficient video for the narration."""
    trimmed = [
        {**asset, "start": asset["opening_title_end"]}
        if asset.get("start") == 0 and asset.get("opening_title_end") else asset
        for asset in assets
    ]
    available = sum(asset["end"] - asset["start"] for asset in trimmed if asset["kind"] == "video")
    return trimmed if available >= minimum_seconds else assets


def _steady_uploaded_opening(assets, duration):
    if len(assets) != 1 or assets[0]["kind"] != "video":
        return assets
    asset = assets[0]
    start = asset["start"]
    latest = min(6.0, asset["end"] - start - duration)
    if latest < 0.5:
        return assets

    path = file_security.resolve_path_within_directory(utils.storage_dir("local_videos"), asset["file"])
    try:
        result = subprocess.run(
            [utils.get_ffmpeg_binary(), "-nostdin", "-hide_banner", "-threads", "1",
             "-filter_threads", "1", "-ss", str(start), "-t", str(latest + 4.0), "-i", str(path),
             "-vf", "scale=216:-2,select='gt(scene,0.18)',showinfo", "-an", "-sn", "-dn", "-f", "null", "-"],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, check=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return assets

    cuts = [float(seconds) for seconds in re.findall(r"\bpts_time:(\d+(?:\.\d+)?)\s", result.stderr)]
    if sum(cut < 4.0 for cut in cuts) < 3:
        return assets
    for opening in cuts:
        if not 0.5 <= opening <= latest:
            continue
        following = [cut - opening for cut in cuts if opening < cut < opening + 4.0]
        if len(following) <= 1 and (not following or following[0] >= 2.0):
            return [{**asset, "start": start + opening}]
    return assets


def build_uploaded_schedule(assets, duration, source_intro_seconds=0):
    """Start with the uploaded videos and keep photos within 20% of the edit."""
    if not math.isfinite(duration) or not 0 < duration <= NEWS_UPLOAD_MAX_SECONDS + source_intro_seconds + 1 or not assets:
        raise ValueError('上传素材或新闻时长无效。')
    videos = [(index, row) for index, row in enumerate(assets) if row['kind'] == 'video']
    photos = [(index, row) for index, row in enumerate(assets) if row['kind'] == 'image']
    if source_intro_seconds and (assets[0]['kind'] != 'video'
                                 or assets[0]['end'] - assets[0]['start'] < source_intro_seconds):
        raise ValueError("第一段视频不足 5 秒，无法保留片头原声。请更换素材或关闭此设置。")
    natural = sum(row['end'] - row['start'] for _, row in videos)
    if any(not math.isfinite(row['end'] - row['start']) or row['end'] <= row['start'] for _, row in videos):
        raise ValueError('上传的视频时长无效。')
    photo_budget = max(0.0, duration - natural) if photos else 0.0
    if videos and (photo_budget > duration * 0.20 + 0.001 or
                   natural + photo_budget < duration - 0.001):
        raise ValueError('原视频时长不足。请缩短口播或补充视频，成片不会循环画面。')
    available = natural - source_intro_seconds
    factor = min(1.0, (duration - source_intro_seconds) / available) if available else 0
    schedule, position = [], 0.0
    for index, row in videos + photos:
        reserved = source_intro_seconds if index == 0 else 0
        seconds = (reserved + (row['end'] - row['start'] - reserved) * factor if row['kind'] == 'video'
                   else photo_budget / len(photos))
        if seconds > 0:
            schedule.append({'index': index, 'kind': row['kind'], 'seconds': seconds, 'at': position})
            position += seconds
    return schedule


def _write_source_audio(readers, assets, schedule, duration, output, stack):
    pieces = []
    for entry in schedule:
        if entry['kind'] != 'video':
            continue
        identity = entry['index']
        source = readers[identity].audio
        if source is None:
            continue
        start = entry.get('source_start', assets[identity]['start'])
        end = min(start + entry['seconds'], float(source.duration))
        if end > start:
            pieces.append(source.subclipped(start, end).with_start(entry['at']))
    if not pieces:
        return
    clip = CompositeAudioClip(pieces).with_duration(duration)
    stack.callback(clip.close)
    descriptor, temporary = tempfile.mkstemp(prefix='.news-source-', suffix='.wav', dir=output.parent)
    os.close(descriptor)
    try:
        clip.write_audiofile(temporary, fps=44100, codec='pcm_f32le', nbytes=4, logger=None)
        os.replace(temporary, output)
    finally:
        Path(temporary).unlink(missing_ok=True)


def build_deep_schedule(assets, duration):
    """Deep mode: each picture stays on screen while its part of the narration is read."""
    if not math.isfinite(duration) or not 0 < duration <= 240 or not assets:
        raise ValueError("深度模式画面或时长无效。")
    weights = [max(1, float(row.get("weight", 1))) for row in assets]
    total = sum(weights)
    seconds_by_asset = [duration * weight / total for weight in weights]
    if any(row.get("article_original_footage") for row in assets):
        footage = {index: float(row["end"]) - float(row["start"]) for index, row in enumerate(assets)
                   if row.get("kind") == "video" and row.get("verified_footage") is True}
        photo_weight = sum(weight for index, weight in enumerate(weights) if index not in footage)
        available = sum(footage.values())
        if photo_weight and available > 0:
            budget = min(available, duration * ARTICLE_FOOTAGE_SHARE)
            seconds_by_asset = [budget * footage[index] / available if index in footage
                                else (duration - budget) * weight / photo_weight
                                for index, weight in enumerate(weights)]
    position, schedule = 0.0, []
    for index, seconds in enumerate(seconds_by_asset):
        asset = assets[index]
        entry = {"index": index, "kind": asset.get("kind", "image"), "seconds": seconds, "at": position}
        if entry["kind"] == "video":
            entry["source_start"] = float(asset["start"])
            if asset.get("ai_illustration") or asset.get("framed_video") or asset.get("article_original_footage"):
                motion = min(seconds, float(asset["end"]) - entry["source_start"])
                if asset.get("ai_illustration"):
                    motion = min(motion, 10.0)
                if motion < seconds:
                    if motion > 0:
                        schedule.append({**entry, "seconds": motion})
                    entry = {"index": index, "kind": "image", "seconds": seconds - motion, "at": position + motion}
        schedule.append(entry)
        position += seconds
    return schedule


def scheduled_footage(assets, schedule, readers, duration):
    """Extract source intervals that actually play before the end of the narration."""
    for entry in schedule:
        if entry["kind"] != "video" or entry["at"] >= duration:
            continue
        index = entry["index"]
        asset = assets[index]
        if asset.get("verified_footage") is not True or asset.get("ai_illustration"):
            continue
        start = entry["source_start"]
        end = min(asset["end"], readers[index].duration, start + entry["seconds"],
                  start + duration - entry["at"])
        offset = asset.get("footage_offset", 0)
        yield {**asset, "start": start + offset, "end": end + offset}


def restore_deep_motion(folder, materials):
    """Recover expired motion sources from the previous, subtitle-free timeline."""
    assets = [material.get("source_info") or {} for material in materials]
    if not assets or not all(asset.get("deep_asset") for asset in assets):
        return materials
    root = Path(utils.storage_dir("local_videos", create=True))
    missing = {}
    for index, asset in enumerate(assets):
        if asset.get("kind") != "video":
            continue
        try:
            file_security.resolve_path_within_directory(root, asset.get("file") or "")
        except (OSError, ValueError):
            missing[index] = asset
    if not missing:
        return materials

    previous = folder / REVIEWED_VIDEO_FILENAME
    message = "上一版的动画或视频素材已清理，无法保留原画面。请回到原新闻重新生成。"
    if not previous.is_file() or previous.is_symlink():
        raise ValueError(message)
    try:
        with VideoFileClip(str(previous), audio=False) as clip:
            left, top, right, bottom = PHOTO_BOX
            if tuple(clip.size) != (1080, 1920):
                raise ValueError(message)
            schedule = build_deep_schedule(assets, clip.duration)
        restored = list(materials)
        for entry in schedule:
            index = entry["index"]
            if entry["kind"] != "video" or index not in missing:
                continue
            original = missing[index]
            seconds = entry["seconds"]
            if original.get("verified_footage"):
                seconds = min(seconds, float(original["end"]) - float(original["start"]))
            if seconds < 0.1:
                raise ValueError(message)
            destination = root / f"restored-motion-{folder.name}-{index}.mp4"
            with tempfile.TemporaryDirectory(prefix=".restore-motion-", dir=root) as scratch:
                output = Path(scratch) / "clip.mp4"
                subprocess.run(
                    [utils.get_ffmpeg_binary(), "-nostdin", "-v", "error", "-ss", str(entry["at"]),
                     "-i", str(previous), "-t", str(seconds), "-map", "0:v:0", "-an",
                     "-vf", f"crop={right-left}:{bottom-top}:{left}:{top}",
                     "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", str(output)],
                    check=True, capture_output=True, timeout=45,
                )
                with VideoFileClip(str(output), audio=False) as clip:
                    if clip.duration <= 0:
                        raise ValueError(message)
                    end = min(seconds, clip.duration)
                os.replace(output, destination)
            verified_source = {}
            if original.get("verified_footage"):
                verified_source = {
                    "footage_source": original.get("footage_source") or original["file"],
                    "footage_offset": float(original["start"]) + original.get("footage_offset", 0),
                }
            restored[index] = {**materials[index], "source_info": {
                **missing.pop(index), "file": str(destination), "start": 0.0, "end": end,
                "framed_video": True, **verified_source,
            }}
        if not missing:
            return restored
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise ValueError(message) from exc
    raise ValueError(message)


@lru_cache(maxsize=1)
def _illustration_badge():
    from app.services.news_deep_cards import BOLD, _font

    image = Image.new("RGB", (230, 54), "#171927")
    ImageDraw.Draw(image).text((115, 27), "AI 生成示意", fill="white", font=_font(BOLD, 34), anchor="mm")
    return np.asarray(image)


def render_deep_visuals(task_id, materials, audio_duration, threads=4, progress_callback=None,
                        *, require_real_footage=False):
    return _render_sources(task_id, materials, audio_duration, threads, progress_callback, deep=True,
                           require_real_footage=require_real_footage)


def render_reviewed_visuals(task_id, materials, audio_duration, threads=4, progress_callback=None):
    return _render_sources(task_id, materials, audio_duration, threads, progress_callback)


def render_uploaded_visuals(task_id, materials, audio_duration, threads=4,
                            progress_callback=None, keep_source_audio=True, script='', subtitle_path='',
                            preserve_source_duration=False, source_intro_seconds=0):
    return _render_sources(task_id, materials, audio_duration, threads, progress_callback,
                           uploaded=True, keep_source_audio=keep_source_audio,
                           script=script, subtitle_path=subtitle_path,
                           preserve_source_duration=preserve_source_duration, source_intro_seconds=source_intro_seconds)


def validate_source_intro(readers, schedule, start, seconds):
    if not seconds:
        return
    first = schedule[0]
    reader = readers.get(first["index"]) if first["kind"] == "video" else None
    audio = reader.audio if reader is not None else None
    if audio is None or min(first["seconds"], audio.duration - start) + 0.001 < seconds:
        raise ValueError("第一段视频没有足够的片头原声，请更换素材或关闭此设置。")


def _render_sources(task_id, materials, audio_duration, threads, progress_callback,
                    uploaded=False, keep_source_audio=False, script='', subtitle_path='', deep=False,
                    preserve_source_duration=False, source_intro_seconds=0, require_real_footage=False):
    from app.services import video
    from app.services.news_country import SITE_HOST

    card_paths, assets = [], []
    inputs = (materials or []) if uploaded else (materials or [])[:40 if deep else 8]
    for material in inputs:
        info = material.source_info or {}
        marker = 'deep_asset' if deep else ('manual_upload_asset' if uploaded else 'reviewed_script_asset')
        if not info.get(marker):
            raise ValueError("缺少素材确认记录。")
        source = file_security.resolve_path_within_directory(utils.storage_dir("local_videos", create=True), material.url)
        with Image.open(source) as picture:
            if picture.size != (1080, 1920):
                raise ValueError("新闻版式尺寸无效。")
            card_paths.append(source)
        if deep and info.get("kind") == "video":
            try:
                file_security.resolve_path_within_directory(
                    utils.storage_dir("local_videos", create=True), info.get("file") or "",
                )
            except (OSError, ValueError) as exc:
                raise ValueError("动画或视频素材不可用，无法按原画面重剪。") from exc
        assets.append(info)

    @lru_cache(maxsize=4)
    def card(index):
        with Image.open(card_paths[index]) as picture:
            return np.array(picture.convert("RGB"))

    audio_duration += source_intro_seconds
    duration = math.ceil((audio_duration + 0.2) * video.fps) / video.fps
    if uploaded:
        minimum_seconds = math.ceil(audio_duration * video.fps) / video.fps if preserve_source_duration else duration
        trimmed = _without_opening_titles(assets, minimum_seconds)
        if not source_intro_seconds or (trimmed[0]["kind"] == "video"
                                        and trimmed[0]["end"] - trimmed[0]["start"] >= source_intro_seconds):
            assets = trimmed
        if SITE_HOST == "thais.com" and not preserve_source_duration and not source_intro_seconds:
            assets = _steady_uploaded_opening(assets, duration)
    if preserve_source_duration:
        duration, schedule = oneclick_timeline(assets, audio_duration, video.fps)
    elif deep:
        schedule = build_deep_schedule(assets, duration)
    elif uploaded:
        schedule = build_uploaded_schedule(assets, duration, source_intro_seconds)
    else:
        schedule = build_schedule(assets, duration)
    source_audio = Path(utils.task_dir(task_id)) / SOURCE_AUDIO_FILENAME
    if uploaded:
        photos = {row['index'] for row in schedule if row['kind'] == 'image'}
        motion = sum(row['seconds'] for row in schedule if row['kind'] == 'video')
        logger.info(f"上传素材混剪：使用 {len(photos)} 张图片，视频片段共 {motion:.1f} 秒。")
        source_audio.unlink(missing_ok=True)
    left, top, right, bottom = PHOTO_BOX
    size = (right - left, bottom - top)
    with ExitStack() as stack:
        readers = {}
        for index, row in enumerate(assets):
            if row["kind"] == "video":
                path = file_security.resolve_path_within_directory(utils.storage_dir("local_videos", create=True), row["file"])
                readers[index] = stack.enter_context(VideoFileClip(path, audio=uploaded and keep_source_audio))
        if source_intro_seconds:
            first = schedule[0]
            validate_source_intro(readers, schedule, first.get("source_start", assets[first["index"]]["start"]),
                                  source_intro_seconds)
        if require_real_footage:
            from app.services.news_deep import require_verified_footage

            require_verified_footage(
                scheduled_footage(assets, schedule, readers, audio_duration),
                "按实际配音时长剪入成片的实拍共",
            )

        @lru_cache(maxsize=32)
        def band(index, section):
            # A news clip can switch between a full-frame intro and an inset
            # report with black graphics. Keep the crop consistent within each section.
            row = assets[index]
            start = row["start"] + section
            return clip_news_graphics(
                readers[index], start, min(start + 1, row["end"]),
                remove_broadcast_ticker=uploaded and SITE_HOST == "thais.com",
            )

        @lru_cache(maxsize=4)
        def photo(index):
            timeline = NewsPhotoTimeline([card(index)], min(61, max(1, duration)))
            if duration > 61:
                timeline.duration = timeline.segment = timeline.stride = duration
            return timeline

        @lru_cache(maxsize=4)
        def finished_number_card(identity):
            from app.services.news_deep_cards import number_picture, part_to_whole_items

            items = assets[identity]["number_card_items"]
            picture = number_picture(items)
            frame = _fit_number_card(picture, size) if picture is not None else None
            return frame, 2.4 if part_to_whole_items(items) else 1.6

        def scene(entry, local):
            identity = entry["index"]
            if entry["kind"] == "image" and assets[identity].get("still"):
                canvas = card(identity).copy()
                items = assets[identity].get("number_card_items")
                if items:
                    from app.services.news_deep_cards import number_picture

                    final_frame, max_motion = finished_number_card(identity)
                    motion_seconds = min(max_motion, entry["seconds"] * 0.55)
                    frame = final_frame
                    if local < motion_seconds:
                        picture = number_picture(items, max(0.0, local) / motion_seconds)
                        frame = _fit_number_card(picture, size) if picture is not None else None
                    if frame is not None:
                        canvas[top:bottom, left:right] = frame
                return canvas
            if entry["kind"] == "image":
                return photo(identity).frame(local)
            row, reader = assets[identity], readers[identity]
            start = entry.get('source_start', row['start'])
            moment = min(start + (max(0, local) if entry['kind'] == 'video' else 0),
                         row["end"] - 0.02, reader.duration - 0.02)
            canvas = card(0).copy()
            picture = reader.get_frame(moment)
            source_is_framed = row.get("ai_illustration") or row.get("framed_video")
            if not source_is_framed:
                section = max(0, int(moment - row["start"]))
                window, captions = band(identity, section)
                inset = crop_news_card(picture, window)
                if inset is not None:
                    canvas[top:bottom, left:right] = _fit_frame(inset, size)
                    return canvas
            if source_is_framed:
                canvas[top:bottom, left:right] = np.asarray(
                    ImageOps.fit(Image.fromarray(picture), size, Image.Resampling.BILINEAR))
            else:
                picture = crop_caption_band(picture, captions)
                canvas[top:bottom, left:right] = _fit_frame(picture, size)
            return canvas

        last_reported = -1.0

        def frame(current):
            nonlocal last_reported
            current = min(duration - 0.001, max(0, current))
            index = next((i for i, entry in enumerate(schedule) if current < entry["at"] + entry["seconds"]), len(schedule) - 1)
            entry = schedule[index]
            local = current - entry["at"]
            result = scene(entry, local)
            illustration = entry["kind"] == "video" and assets[entry["index"]].get("ai_illustration")
            transition = min(0.4, entry["seconds"] / 4)
            if index > 0 and local < transition:
                previous = schedule[index - 1]
                was_illustration = previous["kind"] == "video" and assets[previous["index"]].get("ai_illustration")
                if not illustration and not was_illustration:
                    old = scene(previous, max(0, previous["seconds"] - 0.03))
                    alpha = _smoothstep(local / transition)
                    # Only the central window transitions; branding stays fixed.
                    result[top:bottom, left:right] = (
                        old[top:bottom, left:right] * (1 - alpha) + result[top:bottom, left:right] * alpha
                    ).astype(np.uint8)
            if illustration:
                badge = _illustration_badge()
                y, x = top + 18, left + 18
                result[y:y + badge.shape[0], x:x + badge.shape[1]] = badge
            if progress_callback and current - last_reported >= 0.5:
                progress_callback(min(1, current / duration))
                last_reported = current
            return result

        clip = VideoClip(frame_function=frame, duration=duration)
        stack.callback(clip.close)
        output = str(Path(utils.task_dir(task_id)) / REVIEWED_VIDEO_FILENAME)
        video._write_videofile_with_codec_fallback(clip, output, codec=video._get_configured_video_codec(),
                                                  atomic_output=True, audio=False, fps=video.fps,
                                                  threads=threads or 4, logger=None)
        if uploaded and keep_source_audio:
            _write_source_audio(readers, assets, schedule, duration, source_audio, stack)
    if progress_callback:
        progress_callback(1)
    return output
