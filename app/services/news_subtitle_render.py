"""Burn approved captions into the existing manual layouts without editing the source timeline."""

from bisect import bisect_right
from functools import lru_cache
from pathlib import Path
import shutil
import subprocess
import tempfile
import re
import unicodedata
from math import ceil
from uuid import UUID

from moviepy import VideoClip, VideoFileClip
import numpy as np
from PIL import Image, ImageDraw, ImageFont, features

from app.services import mobile_manual, news, news_author_review, news_layouts, news_left_logo, news_uploaded_media, video
from app.services.news_reviewed_visuals import _fit_frame
from app.services.news_video_frame import has_centered_inset
from app.utils import file_security, utils

CAPTION_FONT = "SourceHanSansSC-Heavy.otf"
THAI_FONT = "NotoSansThai-Variable.ttf"
THAI = re.compile(r'[\u0e00-\u0e7f]+')


def _caption_font():
    folder = Path(utils.font_dir())
    configured = folder / CAPTION_FONT
    return str(configured if configured.is_file() else folder / "SourceHanSansSC-Heavy.otf")


def _caption_runs(text):
    cursor=0
    for match in THAI.finditer(text):
        if match.start()>cursor:yield text[cursor:match.start()],False
        yield match.group(),True
        cursor=match.end()
    if cursor<len(text):yield text[cursor:],False


@lru_cache(maxsize=32)
def _mixed_fonts(primary,thai,size):
    if not features.check_feature('raqm'):
        raise ValueError('泰文字幕需要泰语排版引擎，不能用方框或错位字符出片。')
    try:
        fonts=(ImageFont.truetype(primary,size),ImageFont.truetype(thai,size,layout_engine=ImageFont.Layout.RAQM))
        try:fonts[1].set_variation_by_name('Bold')
        except ValueError:pass
        return fonts
    except OSError as error:raise ValueError('泰文字幕字体不可用，请检查字体后重新出片。') from error


def _mixed_lines(text,fonts,width=850):
    def length(value):return sum(fonts[int(thai)].getlength(run) for run,thai in _caption_runs(value))
    # Keep Thai words and their tone/vowel marks together at a line boundary.
    tokens=[]
    for run,thai in _caption_runs(text):
        if thai and length(run)<=width:tokens.append(run);continue
        clusters=[]
        for char in run:
            if clusters and unicodedata.category(char).startswith('M'):clusters[-1]+=char
            else:clusters.append(char)
        tokens.extend(clusters)
    lines=[];current=''
    for token in tokens:
        if token=='\n':lines.append(current);current='';continue
        if current and length(current+token)>width:lines.append(current.rstrip());current=''
        current+=token
    if current or not lines:lines.append(current.rstrip())
    return lines


def _mixed_caption_mask(text):
    primary = _caption_font()
    thai = str(Path(utils.font_dir()) / THAI_FONT)
    size=46
    while True:
        fonts=_mixed_fonts(primary,thai,size);lines=_mixed_lines(text,fonts)
        if len(lines)<=2 or size<=34:break
        size-=2
    draw=ImageDraw.Draw(Image.new('L',(1,1)));layouts=[]
    for line in lines:
        runs=[];boxes=[];x=0.
        for run,is_thai in _caption_runs(line):
            font=fonts[int(is_thai)];box=draw.textbbox((x,0),run,font=font,anchor='ls',stroke_width=4)
            runs.append((run,font,x));boxes.append(box);x+=font.getlength(run)
        bounds=(min(b[0] for b in boxes),min(b[1] for b in boxes),max(b[2] for b in boxes),max(b[3] for b in boxes)) if boxes else (0,0,0,size)
        layouts.append((runs,bounds))
    width=max(1,ceil(max(b[2]-b[0] for _,b in layouts)))
    height=max(1,ceil(sum(b[3]-b[1] for _,b in layouts)+6*(len(layouts)-1)))
    canvas=Image.new('RGBA',(width,height));draw=ImageDraw.Draw(canvas);y=0
    for runs,bounds in layouts:
        left,top,right,bottom=bounds;offset=(width-(right-left))/2-left
        for run,font,x in runs:
            draw.text((offset+x,y-top),run,font=font,anchor='ls',fill='white',stroke_fill='black',stroke_width=4)
        y+=bottom-top+6
    pixels=np.asarray(canvas)
    return pixels[...,:3],pixels[...,3:4].astype(np.float32)/255


def _caption_mask(text):
    if THAI.search(text):return _mixed_caption_mask(text)
    font_path = _caption_font()
    size = 46
    wrapped, _ = video.wrap_text(text, 850, font=font_path, fontsize=size)
    while wrapped.count("\n") > 1 and size > 34:
        size -= 2
        wrapped, _ = video.wrap_text(text, 850, font=font_path, fontsize=size)
    font = ImageFont.truetype(font_path, size)
    draw = ImageDraw.Draw(Image.new("L", (1, 1)))
    left, top, right, bottom = draw.multiline_textbbox((0, 0), wrapped, font=font, spacing=6, stroke_width=4)
    canvas = Image.new("RGBA", (right - left, bottom - top))
    ImageDraw.Draw(canvas).multiline_text((-left, -top), wrapped, align="center", font=font,
                                          fill="white", stroke_fill="black", stroke_width=4, spacing=6)
    pixels = np.asarray(canvas)
    return pixels[..., :3], pixels[..., 3:4].astype(np.float32) / 255


def _write_clip(source, folder, number, rows, *, fullscreen, background, brand, rings, fit, progress,
                trim_start=None, reframe_left_mark=False, narration=None):
    from app.services.mobile_works import _has_fullscreen_corner_badge

    visual = folder / f"picture-{number}.mp4"
    output = folder / f"part-{number}.mp4"
    width, height = news_layouts.SIZE
    starts = [row["start"] for row in rows]
    left, top, right, bottom = news.NEWS_PHOTO_BOX

    with VideoFileClip(source, audio=False) as reader:
        fps = video.fps
        start = news_uploaded_media.source_clip_start(trim_start, reader.duration, reader.fps)
        duration = max(1, round((reader.duration - start) * fps)) / fps
        crop = news_left_logo.plan(reader, start, reader.duration) if reframe_left_mark else None

        def source_frame(at):
            picture = reader.get_frame(at)
            return crop.apply(picture) if crop else picture

        @lru_cache(maxsize=128)
        def mask(index):
            return _caption_mask(rows[index]["text"])

        last_reported = -1.0
        brand_bucket = -1
        needs_brand = False
        source_width, source_height = reader.size
        fills_frame = fullscreen and news_layouts._asset_fills_frame(
            {"width": source_width, "height": source_height, "fit": fit},
        )

        def frame(at):
            nonlocal last_reported, brand_bucket, needs_brand
            sample = min(start + at, max(0, reader.duration - 1 / reader.fps))
            picture = source_frame(sample)
            if not fullscreen:
                canvas = background.copy()
                canvas[top:bottom, left:right] = _fit_frame(picture, (right - left, bottom - top))
            else:
                scene = news_layouts.fit_picture(Image.fromarray(picture), fit)
                canvas = np.array(scene)
                if fills_frame and int(at * 2) != brand_bucket:
                    brand_bucket = int(at * 2)
                    needs_brand = not has_centered_inset(scene) and not _has_fullscreen_corner_badge(scene)
                if needs_brand:
                    brand.apply(rings.apply(canvas, at))
            index = bisect_right(starts, sample) - 1
            if index >= 0 and sample < rows[index]["end"]:
                rgb, alpha = mask(index)
                h, w = rgb.shape[:2]
                x = (width - w) // 2
                y = int(height * (0.738 if fullscreen else 0.703)) - h // 2
                region = canvas[y:y + h, x:x + w]
                region[:] = (region * (1 - alpha) + rgb * alpha).astype(np.uint8)
            if at - last_reported >= 1:
                progress(at / duration)
                last_reported = at
            return canvas

        with VideoClip(frame_function=frame, duration=duration) as clip:
            video._write_videofile_with_codec_fallback(
                clip, str(visual), codec=video._get_configured_video_codec(), audio=False,
                fps=fps, threads=4, logger=None, atomic_output=True,
            )
        stills = []
        if number == 0:
            for fraction in (0.12, 0.50, 0.80):
                at = min(start + duration * fraction, max(0, reader.duration - 1 / reader.fps))
                still = Image.fromarray(source_frame(at))
                use_cover_brand = fills_frame and not has_centered_inset(news_layouts.fit_picture(still, fit))
                stills.append((still, use_cover_brand))

    audio = subprocess.run([
        "ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe",
        "-select_streams", "a:0", "-show_entries", "stream=index", "-of", "csv=p=0", source,
    ], capture_output=True, text=True, check=True, timeout=20).stdout.strip()
    input_args = ["-protocol_whitelist", "file,pipe", "-ss", str(start), "-i", source] if audio else [
        "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
    ]
    audio_args = ["-map", "1:a:0", "-af", "apad"]
    if narration:
        voice_file, speech_end, voice_volume, source_volume = narration
        input_args.extend(["-i", voice_file])
        duck = f"{source_volume:g}+(1-{source_volume:g})*clip((t-{speech_end:.6f})/0.25,0,1)"
        stereo = "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"
        mix = (f"[1:a]{stereo},apad,volume='{duck}':eval=frame[original];"
               f"[2:a]{stereo},volume={voice_volume:g}[voice];"
               "[original][voice]amix=inputs=2:duration=first:normalize=0,"
               "alimiter=limit=0.95:level=false:latency=true[mix]")
        audio_args = ["-filter_complex", mix, "-map", "[mix]"]
    subprocess.run([
        utils.get_ffmpeg_binary(), "-nostdin", "-v", "error", "-y", "-i", str(visual), *input_args,
        "-map", "0:v:0", *audio_args, "-c:v", "copy", "-c:a", "aac",
        "-b:a", "192k", "-ar", "48000", "-ac", "2", "-t", f"{duration:.9f}", str(output),
    ], capture_output=True, check=True, timeout=180)
    visual.unlink()
    return output, stills


def _save_cover(still, destination, params, brand_path):
    source = destination.with_name("cover-source.jpg")
    still.save(source, quality=93)
    cover = news.cover_or_none(params.video_subject, [str(source)])
    if not cover:
        shutil.copyfile(source, destination)
        return
    try:
        if not news.write_dated_news_cover(cover, params.news_published_date, str(destination)):
            shutil.copyfile(cover, destination)
        if brand_path:
            with Image.open(destination) as picture:
                branded = news_layouts.add_cover_logo(picture.convert("RGB"), brand_path)
            branded.save(destination, quality=94)
    finally:
        Path(cover).unlink(missing_ok=True)


def _source_path(folder, params, index, url):
    try:
        return file_security.resolve_path_within_directory(utils.storage_dir("local_videos"), url)
    except ValueError:
        source = Path(url)
        if (not params.news_author_approved or not source.is_absolute() or source.is_symlink()
                or source.stem != f"automatic-input-{index}" or not news_uploaded_media.is_video(url)):
            raise

        # Takeover stores the original in the job folder. A retry may still
        # reference it through its own editor's saved chain of earlier jobs.
        current = folder
        previous_id = params.news_replaces_job_id
        visited = {folder.name}
        owner = news_author_review.task_owner(folder)
        source_folder = source.parent.resolve()
        while source_folder != current.resolve():
            try:
                previous_id = str(UUID(previous_id))
            except (AttributeError, ValueError):
                break
            if not owner or previous_id in visited:
                break
            previous = folder.parent / previous_id
            if previous.is_symlink() or news_author_review.task_owner(previous) != owner:
                break
            original = mobile_manual.read(previous / "news-job-request.json")
            materials = original.get("video_materials") or []
            if (not original.get("news_author_approved") or not isinstance(materials, list)
                    or index >= len(materials) or not isinstance(materials[index], dict)
                    or materials[index].get("url") != url):
                break
            visited.add(previous_id)
            current = previous
            previous_id = original.get("news_replaces_job_id") or ""
        if source_folder != current.resolve():
            raise
        return file_security.resolve_path_within_directory(str(current), url)


def _narration_and_captions(task_id, params, source, original):
    from app.services import news_duration_policy, news_narration_edit, news_script_styles, task, voice
    from app.services.news_country import SITE_HOST
    from app.utils.subtitle_reader import moviepy_subtitles

    script = news_script_styles.gregorian_years(params.news_manual_text)
    audio, estimate, timing = task.generate_audio(task_id, params, script)
    if not audio:
        raise ValueError("中文社口播暂未生成成功，请重试。")
    trim = params.news_source_trim_start or 0
    with VideoFileClip(source, audio=False) as clip:
        duration = clip.duration - trim
    speech_end = voice.get_audio_duration(audio) or estimate
    if speech_end > duration:
        audio, speech_end, timing = news_narration_edit.fit(task_id, audio, speech_end, timing, duration)
    news_duration_policy.validate_audio_file(params, audio, SITE_HOST)
    subtitle_path = task.generate_subtitle(task_id, params, script, timing, audio)
    cues = [{"start": trim + start, "end": trim + min(end, speech_end), "text": text}
            for (start, end), text in moviepy_subtitles(subtitle_path) if start < speech_end and end > start and text]
    original_start = trim + speech_end
    cues.extend({**row, "start": max(row["start"], original_start)} for row in original
                if row["end"] - max(row["start"], original_start) >= .25)
    voice_volume = 1.0 if params.voice_volume is None else params.voice_volume
    return (audio, speech_end, voice_volume, min(params.news_source_audio_volume, 1.0)), cues


def _save_narrated_captions(destination, cues, trim):
    from app.services.voice import _build_subtitle_formatter
    from app.utils.subtitle_writer import write_subtitle_file

    formatter = _build_subtitle_formatter()
    rendered = [formatter(index, (row["start"] - trim) * 10_000_000,
                          (row["end"] - trim) * 10_000_000, row["text"])
                for index, row in enumerate(cues, 1)]
    if not write_subtitle_file(destination, "\n".join(rendered)):
        raise ValueError("口播和原声字幕未能保存。")


def render(task_id, params, progress):
    folder = Path(utils.task_dir(task_id))
    materials = params.video_materials or []
    paths = [_source_path(folder, params, index, item.url) for index, item in enumerate(materials)]
    if not paths or not all(news_uploaded_media.is_video(path) for path in paths):
        raise ValueError("找不到字幕模式上传的视频，请重传。")
    enabled = params.subtitle_enabled is not False
    has_narration = bool(params.news_manual_text)
    if enabled and not has_narration and not any(row.get("text") for row in params.news_subtitle_cues):
        raise ValueError("找不到已校对的字幕。")
    trim_start = params.news_source_trim_start
    if trim_start is not None and len(paths) != 1:
        raise ValueError("原声裁剪需要单条视频。")
    news_uploaded_media.validate_pending_videos(paths, params.news_upload_pending_checks)
    by_clip = [
        [row for row in params.news_subtitle_cues if enabled and row.get("clip") == index and row.get("text")]
        for index in range(len(paths))
    ]
    narration = None
    if has_narration:
        if len(paths) != 1 or trim_start is None:
            raise ValueError("口播接原声需要单条原视频。")
        progress(1, news_phase="正在生成中文社口播…")
        narration, by_clip[0] = _narration_and_captions(task_id, params, paths[0], by_clip[0])

    fullscreen = params.news_subtitle_layout == news_layouts.FULLSCREEN
    brand_path = news_layouts.brand_path() if fullscreen else None
    if fullscreen and brand_path is None:
        raise ValueError("全屏竖版的品牌层不可用，请改用中文社版式。")
    brand = news_layouts._brand(str(brand_path)) if brand_path else None
    rings = news_layouts._Rings() if brand else None
    background = None
    if not fullscreen:
        asset = Path(news.prepare_cards({"title": params.video_subject}, [None], params.news_published_date)[0]["url"])
        try:
            with Image.open(asset) as image:
                background = np.array(image.convert("RGB"))
        finally:
            asset.unlink(missing_ok=True)

    progress(5, news_phase="正在按原声和镜头顺序制作视频…")
    with tempfile.TemporaryDirectory(prefix=".subtitle-export-", dir=folder) as temporary:
        work = Path(temporary)
        parts = []
        covers = []
        fit = params.news_subtitle_frame_fit
        for index, (source, rows) in enumerate(zip(paths, by_clip)):
            source_info = materials[index].source_info or {}
            part, scenes = _write_clip(
                source, work, index, rows, fullscreen=fullscreen, background=background, brand=brand, rings=rings, fit=fit,
                progress=lambda fraction: progress(5 + int(85 * (index + fraction) / len(paths)),
                                                  news_phase=f"正在制作第 {index + 1} 段视频…"),
                trim_start=trim_start,
                narration=narration,
                reframe_left_mark=(params.news_author_approved and fullscreen
                                   and "fixed_mark_treatment" not in source_info
                                   and news_left_logo.is_thairath_source(source_info)),
            )
            parts.append(part)
            for number, (still, use_cover_brand) in enumerate(scenes, 1):
                candidate = work / f"subtitle-cover-{number}.jpg"
                _save_cover(still, candidate, params, brand_path if use_cover_brand else None)
                covers.append(candidate)
        progress(93, news_phase="正在保存成片和封面…")
        manifest = work / "parts.ffconcat"
        manifest.write_text("".join(f"file '{part.name}'\n" for part in parts), encoding="utf-8")
        temporary_final = work / "final.mp4"
        subprocess.run([
            utils.get_ffmpeg_binary(), "-nostdin", "-v", "error", "-y", "-f", "concat",
            "-safe", "1", "-i", str(manifest), "-map", "0:v:0", "-map", "0:a:0",
            "-c", "copy", "-movflags", "+faststart", str(temporary_final),
        ], capture_output=True, check=True, timeout=180)

        shutil.copyfile(covers[0], work / "cover.jpg")
        for candidate in covers:
            candidate.replace(folder / candidate.name)
        (work / "cover.jpg").replace(folder / "cover.jpg")
        final = temporary_final.replace(folder / "final-1.mp4")
    if narration and by_clip[0]:
        _save_narrated_captions(folder / "subtitle.srt", by_clip[0], trim_start)
    return {"videos": [str(final)], "video_subject": params.video_subject, "news_phase": ""}
