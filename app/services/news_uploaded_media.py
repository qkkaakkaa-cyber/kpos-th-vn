"""Stage the editor's local media and build news cards for uploaded videos."""

import io
import math
from pathlib import Path
import shutil
import time
from uuid import uuid4

from moviepy import VideoFileClip
from PIL import Image, ImageOps

from app.services import material_upload, news_military
from app.services.news_video_frame import clean_news_frame, opening_title_end, trim_black_borders
from app.utils import file_security, utils

VIDEO_EXTENSIONS = material_upload.SUPPORTED_VIDEO_EXTENSIONS
IMAGE_EXTENSIONS = ('.jpg', '.jpeg', '.png', '.webp')
UPLOAD_EXTENSIONS = tuple(suffix[1:] for suffix in (*IMAGE_EXTENSIONS, *VIDEO_EXTENSIONS))
MAX_UPLOADED_VIDEOS = 8


class InvalidUploadedMaterial(ValueError):
    def __init__(self, index):
        self.index = index
        super().__init__(f"第 {index} 个素材无法完整播放，请只替换这个素材后重试。")


def is_video(path):
    return Path(path).suffix.lower() in VIDEO_EXTENSIONS


def validate_pending_videos(paths, pending_checks, report_progress=None):
    for index in pending_checks:
        if not 1 <= index <= len(paths) or not is_video(paths[index - 1]):
            continue
        source = file_security.resolve_path_within_directory(
            utils.storage_dir('local_videos', create=True), paths[index - 1],
        )
        if report_progress:
            report_progress(f'正在检查第{index}个上传视频是否完整…')
        try:
            material_upload._validate_video(source)
        except material_upload.MaterialUploadError as exc:
            raise InvalidUploadedMaterial(index) from exc


def stage_uploads(files, *, quick_video_check=False, metadata=None, unrestricted_video_size=False):
    if not files:
        raise ValueError('请至少上传一个视频或图片文件。')
    if sum(is_video(upload.name) for upload in files) > MAX_UPLOADED_VIDEOS:
        raise ValueError(f'视频最多上传 {MAX_UPLOADED_VIDEOS} 段，图片不限张数。')
    folder = Path(utils.storage_dir('news_imports', create=True)) / f'upload-{uuid4()}'
    folder.mkdir()
    staged, videos = [], []
    try:
        for index, upload in enumerate(files, 1):
            suffix = Path(upload.name).suffix.lower()
            if suffix in VIDEO_EXTENSIONS:
                video_options = {"unrestricted_video_size": True} if unrestricted_video_size else {}
                if quick_video_check:
                    name = material_upload.save_material_upload(upload.name, upload, quick_video_check=True, **video_options)
                else:
                    name = material_upload.save_material_upload(upload.name, upload, **video_options)
                target = Path(material_upload.uploaded_material_dir()) / name
                videos.append(target)
                if quick_video_check and metadata is not None:
                    metadata.update(material_upload.mobile_video_metadata(str(target)))
            elif suffix in IMAGE_EXTENSIONS:
                upload.seek(0)
                data = upload.read(15_000_001)
                upload.seek(0)
                if len(data) > 15_000_000:
                    raise ValueError(f'第{index}个文件的图片超过15MB，请压缩后上传。')
                with Image.open(io.BytesIO(data)) as image:
                    if image.width * image.height > 32_000_000:
                        raise ValueError(f'第{index}个文件的图片尺寸过大，请缩小后上传。')
                    target = folder / f'image-{index:02d}.jpg'
                    corrected = ImageOps.exif_transpose(image).convert('RGB')
                    corrected.save(target, quality=95)
                    if metadata is not None:
                        metadata.update(duration=0, width=corrected.width, height=corrected.height)
            else:
                raise ValueError(f'第{index}个文件格式不支持，请使用常见视频或图片格式。')
            staged.append({'provider': 'local', 'url': str(target), 'duration': 0})
        return staged
    except Exception:
        # Only remove the files created by this attempt, never existing media.
        for target in videos:
            target.unlink(missing_ok=True)
        shutil.rmtree(folder, ignore_errors=True)
        raise


def source_clip_start(trim_start, duration, fps):
    if trim_start is None:
        return 0.0
    if not 0 <= trim_start <= duration - 1 / fps:
        raise ValueError("片头裁剪超过原视频范围，请缩短裁剪时间。")
    return trim_start


def prepare_cards(paths, title, script, card_title, report_date, report_progress=None,
                  pending_checks=(), *, tag=None, task_id=None, source_trim_start=None, keep_source_cover=True):
    from app.services import news, news_existing_cover, news_images, stage_timing

    with stage_timing.measure(task_id, "manual_inspect_media"):
        validate_pending_videos(paths, pending_checks, report_progress)
        posters, assets, existing_cover = [], [], None
        local_videos = utils.storage_dir('local_videos', create=True)
        if report_progress:
            report_progress('正在分析上传视频…')
        for index, path in enumerate(paths, 1):
            if is_video(path):
                source = file_security.resolve_path_within_directory(
                    local_videos, path,
                )
                with VideoFileClip(source, audio=False) as clip:
                    duration = float(clip.duration or 0)
                    if not math.isfinite(duration) or duration <= 0:
                        raise ValueError('上传的视频时长无效，请换一个完整的视频文件。')
                    if report_progress:
                        report_progress(f'正在分析第{index}个素材，检查原视频能否播放…')
                    poster = Path(local_videos) / f'news-upload-{uuid4().hex}.jpg'
                    if keep_source_cover and index == 1 and not news_military.in_render():
                        existing_cover = news_existing_cover.from_video(source, clip)
                    start = source_clip_start(source_trim_start, duration, clip.fps)
                    detected_start = opening_title_end(clip) if start == 0 else 0.0
                    poster_start = max(start, detected_start)
                    thumbnail_time = poster_start + min(2.0, (duration - poster_start) / 4)
                    trim_black_borders(clean_news_frame(clip, thumbnail_time)).save(poster, quality=95)
                asset = {'manual_upload_asset': True, 'kind': 'video', 'file': source,
                         'start': start, 'end': duration}
                if detected_start:
                    asset['opening_title_end'] = detected_start
                assets.append(asset)
                posters.append(str(poster))
            else:
                if keep_source_cover and existing_cover is None and not news_military.in_render():
                    existing_cover = news_existing_cover.from_image(path)
                posters.append(path)
                assets.append({'manual_upload_asset': True, 'kind': 'image'})
    if not assets:
        raise ValueError('请至少上传一个新闻视频或图片。')
    if report_progress:
        report_progress('上传视频分析结束。')
        report_progress('沿用上传的封面。' if existing_cover is not None else '正在选择上传素材的封面…')
    cover_started = time.monotonic()
    with stage_timing.measure(task_id, "manual_cover"):
        if existing_cover is not None:
            cover = news_existing_cover.store(existing_cover, local_videos)
            assets[0]["existing_news_cover"] = True
            card_title = card_title or title
        elif card_title is None:
            cover, card_title = news._prepare_cover_and_title(
                title, script, posters, report_progress,
                cover_timeout=news_images.MANUAL_COVER_TIMEOUT_SECONDS,
            )
        else:
            cover = news_images.choose_cover_image(
                title, script, posters, timeout=news_images.MANUAL_COVER_TIMEOUT_SECONDS,
            )
            if report_progress:
                report_progress('封面选择完成。')
    from loguru import logger
    logger.info(f"封面和画面标题准备耗时 {time.monotonic() - cover_started:.2f} 秒")
    if report_progress:
        report_progress('正在准备新闻画面…')
    with stage_timing.measure(task_id, "manual_cards"):
        cards = news.prepare_cards({'title': card_title, 'tag': tag}, posters, report_date)
        for card, asset in zip(cards, assets):
            card['source_info'] = asset
        return cards, cover if existing_cover is not None else news.cover_or_none(card_title, cover, tag=tag)
