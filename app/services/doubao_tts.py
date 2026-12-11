"""Doubao speech synthesis (Volcengine), HTTP chunked one-way streaming, API v3.

    POST https://openspeech.bytedance.com/api/v3/tts/unidirectional
    headers: X-Api-Key (new console) or X-Api-App-Id + X-Api-Access-Key (old console), X-Api-Resource-Id
    body:    {"user": {"uid"}, "req_params": {"text", "speaker", "audio_params": {...}, "additions": "<json>"}}
    reply:   a stream of JSON objects; audio chunks carry base64 `data`, the last one has code 20000000

The speech key is issued by the Doubao speech console. It is not the Ark key used for video generation;
configure it separately:  [app] doubao_tts_api_key  or env DOUBAO_TTS_API_KEY
(old console: doubao_tts_app_id + doubao_tts_access_token, or DOUBAO_TTS_APP_ID + DOUBAO_TTS_ACCESS_TOKEN).

    python -m app.services.doubao_tts check      # one short paid request; prints whether the key works, never the key
"""

from __future__ import annotations

import base64
import json
import math
import os
import re
import tempfile
import uuid

import requests
from loguru import logger

from app.config import config
from app.services import doubao_news_voices as catalog

URL = "https://openspeech.bytedance.com/api/v3/tts/unidirectional"
DONE = 20000000
MAX_AUDIO_BYTES = 40 * 1024 * 1024
# How each delivery is asked for. The instruction is not billed and is not read aloud.
DELIVERY_INSTRUCTIONS = {
    "steady": "",
    "energetic": "请用短视频新闻解说的语气来读：有激情、有力度，节奏稍快，吐字清楚。",
}


def _setting(name, env):
    return str(config.app.get(name, "") or os.environ.get(env, "") or "").strip()


def credentials():
    """Headers that authenticate the request, or {} when nothing is configured."""
    key = _setting("doubao_tts_api_key", "DOUBAO_TTS_API_KEY")
    if key:
        return {"X-Api-Key": key}
    app_id = _setting("doubao_tts_app_id", "DOUBAO_TTS_APP_ID")
    token = _setting("doubao_tts_access_token", "DOUBAO_TTS_ACCESS_TOKEN")
    return {"X-Api-App-Id": app_id, "X-Api-Access-Key": token} if app_id and token else {}


def is_enabled():
    return bool(credentials())


def _clone_voices():
    voices = []
    for code, name, language, variable in catalog.CLONE_VOICES:
        speaker = _setting(variable.lower(), variable)
        if re.fullmatch(r"S_[A-Za-z0-9]+", speaker):
            voices.append(dict(code=code, name=name, language=language, voice_id=speaker))
    return voices


def news_voices():
    workspace = os.environ.get("KPOS_WORKSPACE", "").strip().lower()
    clones = _clone_voices() if workspace in {"th", "vn"} else []
    if workspace == "th":
        clones = [item for item in clones if item["language"] == "zh-cn"]
    return (*clones, *catalog.DOUBAO_NEWS_VOICES)


def clone_language(speaker):
    return next((item["language"] for item in _clone_voices() if item["voice_id"] == speaker), "")


def is_vietnamese_clone(speaker):
    return clone_language(speaker) == "vi"


def _redact(text):
    text = str(text)
    for value in credentials().values():
        if value:
            text = text.replace(value, "***")
    return text[:300]


def speech_rate(voice_rate):
    """1.0 → 0, 2.0 → 100, 0.5 → -50 (the API's scale)."""
    try:
        rate = float(voice_rate if voice_rate is not None else 1.0)
    except (TypeError, ValueError, OverflowError):
        rate = 1.0
    if not math.isfinite(rate):
        rate = 1.0
    return max(-50, min(100, round((rate - 1.0) * 100)))


def build_request(text, speaker, voice_rate=1.0, delivery="steady"):
    additions = {"disable_markdown_filter": True}
    language = clone_language(speaker)
    instruction = "" if language else DELIVERY_INSTRUCTIONS.get(delivery, "")
    if instruction:
        additions["context_texts"] = [instruction]
    if language:
        additions["explicit_language"] = language
    params = {
        "text": text, "speaker": speaker,
        "audio_params": {"format": "mp3", "sample_rate": 24000, "speech_rate": speech_rate(voice_rate)},
        "additions": json.dumps(additions, ensure_ascii=False),
    }
    if language:
        params["model"] = "seed-tts-2.0-standard"
    return {"user": {"uid": "kpos-news"}, "req_params": params}


def read_stream(chunks):
    """Audio bytes from the reply stream. Raises ValueError with the provider's message on an error code."""
    decoder, buffer, audio, finished = json.JSONDecoder(), "", bytearray(), False
    pending = b""
    for chunk in chunks:
        if not chunk:
            continue
        pending += chunk
        try:
            buffer += pending.decode("utf-8")
            pending = b""
        except UnicodeDecodeError:
            continue                                   # a multi-byte character split across chunks
        while True:
            buffer = buffer.lstrip()
            if not buffer:
                break
            try:
                item, end = decoder.raw_decode(buffer)
            except ValueError:
                break                                  # an incomplete object; wait for more
            buffer = buffer[end:]
            code = item.get("code", 0) if isinstance(item, dict) else None
            if code == DONE:
                finished = True
                continue
            if code != 0:
                raise ValueError(f"{code}: {(item or {}).get('message', '') if isinstance(item, dict) else item}")
            data = item.get("data")
            if data:
                audio.extend(base64.b64decode(data))
                if len(audio) > MAX_AUDIO_BYTES:
                    raise ValueError("audio exceeds the size limit")
    if not finished or not audio:
        raise ValueError("the stream ended before the audio was complete")
    return bytes(audio)


def synthesize(text, speaker, voice_rate=1.0, delivery="steady", post=requests.post):
    """One billed request. Returns mp3 bytes, or None; logs the reason without the key."""
    headers = credentials()
    if not headers:
        logger.error("Doubao TTS key is not set")
        return None
    resource = catalog.CLONE_RESOURCE_ID if clone_language(speaker) else (
        _setting("doubao_tts_resource_id", "DOUBAO_TTS_RESOURCE_ID") or catalog.RESOURCE_ID
    )
    headers = {**headers, "X-Api-Resource-Id": resource,
               "X-Api-Request-Id": str(uuid.uuid4()), "Content-Type": "application/json"}
    response = None
    try:
        response = post(URL, headers=headers, json=build_request(text, speaker, voice_rate, delivery),
                        stream=True, timeout=(10, 120), allow_redirects=False)
        log_id = response.headers.get("X-Tt-Logid", "")
        if response.status_code != 200:
            body = b"".join(list(response.iter_content(chunk_size=2048))[:2])
            logger.error(f"Doubao TTS failed: HTTP {response.status_code} logid={log_id} "
                         f"{_redact(body.decode('utf-8', errors='replace'))}")
            return None
        return read_stream(response.iter_content(chunk_size=64 * 1024))
    except requests.RequestException as exc:
        # The request may already have been billed; the caller must not resend it blindly.
        logger.error(f"Doubao TTS transport error: {type(exc).__name__}")
        return None
    except ValueError as exc:
        logger.error(f"Doubao TTS failed: {_redact(exc)}")
        return None
    finally:
        if response is not None:
            response.close()


def tts(text, speaker, voice_rate, voice_file, delivery="steady"):
    """Narration for the news pipeline: same speech rules and subtitle alignment as the other providers."""
    from edge_tts import SubMaker

    from app.services import voice

    text, speaker = (text or "").strip(), (speaker or "").strip()
    if not text or not speaker:
        logger.error("Doubao TTS requires text and a speaker")
        return None
    speech = text if is_vietnamese_clone(speaker) else voice._speakable_numbers(
        voice._fluent_news_signoff(voice.speech_name_text(text))
    )
    logger.info(f"start doubao tts, speaker: {speaker}, delivery: {delivery}")
    audio = synthesize(speech, speaker, voice_rate, delivery)
    if not audio:
        return None
    voice.ensure_file_path_exists(voice_file)
    descriptor, temp_path = tempfile.mkstemp(prefix=".doubao-tts-", suffix=".mp3",
                                             dir=os.path.dirname(os.path.abspath(voice_file)))
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(audio)
        voice._validate_remote_tts_audio(temp_path)
        duration = float(voice.get_audio_duration(temp_path))
        if not math.isfinite(duration) or duration <= 0:
            logger.error("Doubao TTS returned audio with invalid duration")
            return None
        os.replace(temp_path, voice_file)
        temp_path = None
    except Exception as exc:
        logger.error(f"Doubao TTS audio could not be saved: {type(exc).__name__}: {_redact(exc)}")
        return None
    finally:
        if temp_path:
            try:
                os.remove(temp_path)
            except OSError:
                pass
    display = voice.subtitle_display_text(text)
    sub_maker = voice.populate_legacy_submaker_with_full_text(
        sub_maker=voice.ensure_legacy_submaker_fields(SubMaker()), text=display, audio_duration_seconds=duration)
    logger.success(f"doubao tts succeeded: {voice_file}")
    return voice._align_subtitles_to_pauses(sub_maker, voice_file, duration, display)


def main():
    import sys

    if sys.argv[1:] != ["check"]:
        raise SystemExit("usage: python -m app.services.doubao_tts check")
    if not is_enabled():
        raise SystemExit("没有配置豆包语音的密钥（doubao_tts_api_key 或 DOUBAO_TTS_API_KEY）。")
    audio = synthesize("测试。", catalog.DOUBAO_NEWS_VOICES[0]["voice_id"])
    print(json.dumps({"ok": bool(audio), "bytes": len(audio or b""),
                      "auth": "api_key" if "X-Api-Key" in credentials() else "app_id+access_token"}, ensure_ascii=False))
    raise SystemExit(0 if audio else 1)


if __name__ == "__main__":
    main()
