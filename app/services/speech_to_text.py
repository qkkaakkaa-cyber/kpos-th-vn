"""听出视频里说了什么：ElevenLabs Scribe，和配音用同一个 API Key。

只在编辑点了「一键剪辑」时调用；没配 Key 或者识别失败都不抛错，调用方按「没有原声文字」处理。
"""

from pathlib import Path
import subprocess

from loguru import logger

from app.config import config
from app.utils import utils

URL = "https://api.elevenlabs.io/v1/speech-to-text"
MODEL = "scribe_v2"
MAX_SECONDS = 600


def _key():
    from app.services import voice

    return voice.get_elevenlabs_api_key()


def is_enabled():
    return bool(_key())


def extract_audio(video, target, *, start_seconds=0, duration_seconds=MAX_SECONDS, run=subprocess.run):
    """把原声抽成单声道 16k 的 mp3。视频没有声音时返回 False。"""
    command = [utils.get_ffmpeg_binary(), "-nostdin", "-v", "error", "-y", "-protocol_whitelist", "file,pipe"]
    if start_seconds:
        command.extend(["-ss", f"{start_seconds:.6f}"])
    command.extend(["-i", str(video), "-map", "0:a:0", "-vn", "-ac", "1", "-ar", "16000",
                    "-t", str(min(duration_seconds, MAX_SECONDS)), "-c:a", "libmp3lame",
                    "-b:a", "48k", str(target)])
    try:
        run(command, capture_output=True, check=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return False
    target = Path(target)
    return target.is_file() and target.stat().st_size > 2000


def transcribe(audio, *, post=None, timeout=180, word_timestamps=False):
    """返回 {"text": 原声文字, "language": 语言代码}；识别不了时 text 是空的。"""
    key = _key()
    if not key:
        return {"text": "", "language": "", "reason": "没有配置语音识别。"}
    if post is None:
        import requests

        post = requests.post
    model = str(config.elevenlabs.get("stt_model") or MODEL)
    try:
        with open(audio, "rb") as handle:
            response = post(URL, headers={"xi-api-key": key}, timeout=timeout,
                            data={"model_id": model, "tag_audio_events": "false",
                                  "timestamps_granularity": "word" if word_timestamps else "none",
                                  **({"diarize": "true"} if word_timestamps else {})},
                            files={"file": ("audio.mp3", handle, "audio/mpeg")})
        if response.status_code != 200:
            logger.warning("speech to text failed: HTTP {}", response.status_code)
            return {"text": "", "language": "", "reason": "语音识别服务没有返回结果。"}
        body = response.json()
    except Exception as exc:  # 网络、超时、坏 JSON：都当作没听出来
        logger.warning("speech to text failed: {}", type(exc).__name__)
        return {"text": "", "language": "", "reason": "语音识别暂时连不上。"}
    text = " ".join(str(body.get("text") or "").split())
    result = {"text": text, "language": str(body.get("language_code") or "")}
    if word_timestamps:
        result["words"] = body.get("words") or []
    return result
