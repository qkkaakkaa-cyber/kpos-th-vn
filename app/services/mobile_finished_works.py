"""Prepare a completed video and its cover for Records."""

from datetime import datetime
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from uuid import UUID

from app.models import const
from app.services import material_upload, news_existing_cover
from app.utils import utils


def import_id(owner, upload_id):
    identifier = hashlib.sha256(f"finished-work|{owner}|{upload_id}".encode()).digest()[:16]
    return UUID(bytes=identifier, version=4)


def upload_digest(source):
    with Path(source).open("rb") as media:
        return hashlib.file_digest(media, "sha256").hexdigest()


def has_duplicate_upload(tasks_root, uploads_root, source_size, digest, now):
    """Match original file bytes against finished uploads still on the board."""
    from app.services import mobile_works

    def matches_file(path):
        try:
            return path.stat().st_size == source_size and upload_digest(path) == digest
        except FileNotFoundError:
            return False  # Retention can remove a candidate while we check it.

    legacy = set()
    for folder in mobile_works._recent_folders(tasks_root, now):
        params = mobile_works._request(folder)
        if (not params.get("news_finished_work") or mobile_works.upload_expired(folder, now=now)
                or mobile_works.is_automatic_work(folder)):
            continue
        previous = params.get("upload_sha256")
        if previous == digest:
            return True
        if not previous:
            if matches_file(folder / "final-1.mp4"):
                return True
            legacy.add(folder.name)

    if not legacy:
        return False
    # Older MOV uploads were remuxed on import. Their retained receipts still
    # point at the original bytes, and the receipt identifies the finished work.
    for receipt in uploads_root.glob("*.json"):
        if not re.fullmatch(r"[0-9a-f]{32}", receipt.stem):
            continue
        record = mobile_works._read(receipt)
        owner = record.get("owner")
        if not owner or str(import_id(owner, receipt.stem)) not in legacy:
            continue
        source = (record.get("material") or {}).get("url")
        if source and matches_file(Path(source)):
            return True
    return False


def _title(proposed, metadata, filename, now: datetime):
    filename = Path(str(filename or "").replace("\\", "/")).stem
    if re.fullmatch(r"(?i)(?:IMG|VID|DSC|RPReplay_Final)[-_ ]?\d+|[\da-f-]{32,36}", filename):
        filename = ""
    for value in (proposed, metadata, filename):
        item = " ".join(str(value or "").split())
        if item and not item.lower().startswith(("https://", "http://")):
            return item[:100]
    return now.strftime("作品 %m月%d日 %H:%M")


def save(folder, *, source, owner, filename, title, now, upload_sha256):
    """Build the record privately before making it visible to the job list."""
    folder.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = [utils.get_ffmpeg_binary(), "-nostdin", "-v", "error", "-y"]
    local_input = news_existing_cover.VIDEO_INPUT_OPTIONS
    try:
        size = material_upload.mobile_video_metadata(str(source))
        duration = size["duration"]
        metadata_title, cover_stream = news_existing_cover.video_tags(source)
        work_title = _title(title, metadata_title, filename, now)
        with tempfile.TemporaryDirectory(prefix=".finished-work-", dir=folder.parent) as temporary:
            staging = Path(temporary) / "record"
            staging.mkdir(mode=0o700)
            movie = staging / "final-1.mp4"
            if Path(source).suffix.lower() == ".mp4":
                shutil.copyfile(source, movie)
            else:
                command = [*ffmpeg, *local_input, "-i", str(source), "-map", "0:V:0", "-map", "0:a?",
                           "-c:v", "copy", "-movflags", "+faststart"]
                result = subprocess.run([*command, "-c:a", "copy", str(movie)], capture_output=True, timeout=90)
                if result.returncode:
                    subprocess.run([*command, "-c:a", "aac", str(movie)], capture_output=True, check=True, timeout=90)
            cover = staging / "cover.jpg"
            candidate = staging / "cover-candidate.jpg"
            portrait = news_existing_cover.has_portrait_shape(size["width"], size["height"])
            moments = [min(1, duration / 4), 0.0]
            if portrait:
                moments.extend(news_existing_cover.opening_samples(duration))
            cover_inputs = [
                (False, ["-ss", str(moment), "-i", str(movie), "-map", "0:V:0"])
                for moment in dict.fromkeys(moments)
            ]
            if cover_stream is not None:
                cover_inputs.insert(0, (True, ["-i", str(source), "-map", f"0:{cover_stream}"]))
            existing_cover = False
            for attached, arguments in cover_inputs:
                candidate.unlink(missing_ok=True)
                result = subprocess.run(
                    [*ffmpeg, *local_input, *arguments,
                     "-frames:v", "1", "-vf", "scale=960:960:force_original_aspect_ratio=decrease",
                     "-q:v", "2", str(candidate)],
                    capture_output=True, timeout=15,
                )
                if result.returncode != 0 or not candidate.is_file() or not candidate.stat().st_size:
                    continue
                existing_cover = attached or news_existing_cover.from_image(candidate) is not None
                if existing_cover or not cover.is_file():
                    candidate.replace(cover)
                if existing_cover or not portrait:
                    break
            candidate.unlink(missing_ok=True)
            if not cover.is_file():
                raise ValueError("无法从视频提取封面，请确认视频可以播放。")

            (staging / "news-owner").write_text(owner, encoding="utf-8")
            (staging / "news-job-request.json").write_text(json.dumps({
                "video_subject": work_title, "news_finished_work": True, "upload_sha256": upload_sha256,
                "news_existing_cover": existing_cover,
            }, ensure_ascii=False), encoding="utf-8")
            (staging / "news-job-status.json").write_text(json.dumps({
                "state": const.TASK_STATE_COMPLETE, "progress": 100,
            }), encoding="utf-8")
            for file in staging.iterdir():
                file.chmod(0o600)
            try:
                os.rename(staging, folder)
            except OSError as exc:
                # A retry may publish the same record while we prepare it.
                if exc.errno not in (errno.EEXIST, errno.ENOTEMPTY) or not folder.is_dir():
                    raise
    except (material_upload.MaterialUploadError, subprocess.SubprocessError) as exc:
        raise ValueError("无法导入这个视频，请使用可以正常播放的 MP4 或 MOV 文件。") from exc
