"""Local volume previews and peak protection for short news videos."""

from hashlib import sha256
import math
from pathlib import Path
import subprocess
from uuid import uuid4

import numpy as np

from app.utils import utils

PEAK_LIMIT_FILTER = "alimiter=limit=0.89:level=0:latency=1"


def duck_source_for_narration(audio_clip, start, end, gain):
    """Play the source at its normal level outside narration, with smooth transitions."""
    if end <= start:
        return audio_clip
    fade = min(0.18, (end - start) / 2)

    def adjust(get_frame, at):
        samples = get_frame(at)
        positions = np.asarray(at)
        envelope = np.clip(np.minimum(positions - start, end - positions) / fade, 0, 1)
        level = 1 - (1 - gain) * envelope
        if np.ndim(samples) > np.ndim(level) and np.ndim(level):
            level = level[..., None]
        return samples * level

    return audio_clip.transform(adjust, keep_duration=True)


def _run_filter(arguments, pcm=None):
    try:
        subprocess.run(
            [utils.get_ffmpeg_binary(), "-nostdin", "-v", "error", "-y", *arguments],
            input=pcm, capture_output=True, check=True, timeout=90,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("音量处理未完成，请稍后重试。") from exc


def normalize_military_narration(source, directory):
    """Match voice loudness across TTS providers before mixing the source track."""
    output = Path(directory) / "military-narration.wav"
    _run_filter([
        "-i", str(source), "-vn", "-af", "loudnorm=I=-18:LRA=7:TP=-2.5,aresample=44100",
        "-c:a", "pcm_f32le", str(output),
    ])
    return str(output)


def prepare_preview_volume(source, volume):
    """Reuse the synthesized sample; volume adjustments never call a TTS API."""
    if not math.isfinite(volume) or not 0 <= volume <= 4:
        raise ValueError("口播音量超出范围。")
    source = Path(source)
    if volume == 1:
        return source
    digest = sha256(source.read_bytes() + f"|news-level-v1|{volume:g}".encode()).hexdigest()
    directory = source.parent / "volume"
    directory.mkdir(exist_ok=True)
    output = directory / f"{digest}.mp3"
    if output.is_file():
        return output
    temporary = directory / f"{digest}-{uuid4().hex}.tmp.mp3"
    try:
        _run_filter([
            "-i", str(source), "-vn", "-af", f"volume={volume:g},{PEAK_LIMIT_FILTER}",
            "-c:a", "libmp3lame", "-b:a", "128k", str(temporary),
        ])
        from app.services.voice import _validate_remote_tts_audio

        _validate_remote_tts_audio(str(temporary))
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    return output


def protect_news_mix(audio_clip, output_directory, sample_rate):
    """Limit floating-point speech/music before any integer conversion can clip."""
    sample_rate = int(sample_rate)
    if not 8000 <= sample_rate <= 192000:
        raise ValueError("新闻混音采样率无效。")
    duration = float(audio_clip.duration)
    if not math.isfinite(duration) or not 0 < duration <= 240:  # deep mode runs up to 3 minutes
        raise ValueError("新闻混音时长无效。")
    # Read small blocks: MoviePy's file reader cannot seek a whole short clip
    # through one large timestamp array, and long news clips need bounded reads.
    chunk_size = max(1, min(1024, int(sample_rate * duration) // 4))
    chunks = [np.asarray(chunk, dtype="<f4") for chunk in audio_clip.iter_chunks(
        chunksize=chunk_size, fps=sample_rate, quantize=False,
    )]
    if not chunks:
        raise ValueError("新闻混音为空。")
    samples = np.concatenate(chunks, axis=0)
    if samples.ndim == 1:
        samples = samples[:, None]
    if samples.ndim != 2 or not 1 <= samples.shape[1] <= 2 or not samples.size:
        raise ValueError("新闻混音声道无效。")
    if not np.isfinite(samples).all():
        raise ValueError("新闻混音包含无效采样。")
    output = Path(output_directory) / "news-mix-limited.wav"
    _run_filter([
        "-f", "f32le", "-ar", str(sample_rate), "-ac", str(samples.shape[1]),
        "-i", "pipe:0", "-af", PEAK_LIMIT_FILTER,
        "-c:a", "pcm_f32le", str(output),
    ], pcm=samples.tobytes())
    return output
