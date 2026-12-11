"""Extract a local video's original soundtrack for independent playback."""

from hashlib import sha256
import math
from pathlib import Path
import subprocess
from uuid import uuid4

from moviepy import VideoFileClip

from app.services import material_upload
from app.utils import utils


def upload_audio(upload):
    """Return a cached complete soundtrack, or None for a video without audio."""
    filename = material_upload.sanitize_material_filename(upload.name)
    if Path(filename).suffix.lower() not in material_upload.SUPPORTED_VIDEO_EXTENSIONS:
        raise ValueError('请选择视频文件试听原声。')
    digest, size = sha256(), 0
    try:
        upload.seek(0)
        for block in iter(lambda: upload.read(1024 * 1024), b''):
            size += len(block)
            if size > material_upload.MAX_VIDEO_MATERIAL_UPLOAD_BYTES:
                raise ValueError('视频超过200MB，请压缩后上传。')
            digest.update(block)
    finally:
        upload.seek(0)
    if not size:
        raise ValueError('视频文件为空，请重新上传。')
    directory = Path(utils.storage_dir('news_source_audio_previews', create=True))
    identity = digest.hexdigest()
    output = directory / (identity + '.mp3')
    silent = directory / (identity + '.silent')
    if output.is_file() and output.stat().st_size:
        return output
    if silent.is_file():
        return None
    stored = material_upload.save_material_upload(filename, upload)
    source = Path(material_upload.uploaded_material_dir()) / stored
    temporary = directory / (identity + '-' + uuid4().hex + '.tmp.mp3')
    try:
        with VideoFileClip(str(source)) as clip:
            if not math.isfinite(clip.duration) or clip.duration <= 0:
                raise ValueError('视频时长无效，无法提取原声。')
            if clip.audio is None:
                silent.touch()
                return None
        subprocess.run([
            utils.get_ffmpeg_binary(), '-nostdin', '-v', 'error', '-y',
            '-protocol_whitelist', 'file,pipe', '-i', str(source),
            '-map', '0:a:0', '-vn', '-c:a', 'libmp3lame', '-b:a', '128k', str(temporary),
        ], capture_output=True, check=True, timeout=90)
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise ValueError('视频原声提取失败，请换一个完整的视频文件。')
        temporary.replace(output)
        return output
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError('视频原声提取未完成，请稍后重试。') from exc
    finally:
        temporary.unlink(missing_ok=True)
        source.unlink(missing_ok=True)
