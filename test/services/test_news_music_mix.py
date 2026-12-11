"""Verify the news ceiling in encoded audio, including direct render callers."""

import subprocess
from unittest.mock import patch

import numpy as np
import pytest

from app.models.schema import VideoParams
from app.services import video
from app.utils import utils


def _ffmpeg(*arguments):
    return subprocess.run(
        [utils.get_ffmpeg_binary(), "-nostdin", "-v", "error", "-y", *arguments],
        capture_output=True,
        check=True,
        timeout=30,
    )


@pytest.fixture
def audio_sources(tmp_path):
    footage = tmp_path / "footage.mp4"
    narration = tmp_path / "silent-narration.wav"
    music = tmp_path / "music.wav"
    _ffmpeg(
        "-f", "lavfi", "-i", "color=c=black:s=64x64:r=10:d=0.4",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(footage),
    )
    _ffmpeg(
        "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
        "-t", "0.4", str(narration),
    )
    _ffmpeg(
        "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=44100:duration=1",
        str(music),
    )
    return footage, narration, music


def _render_audio(tmp_path, sources, level, *, news_fields, override=False):
    footage, narration, music = sources
    output = tmp_path / f"result-{level}.mp4"
    params = VideoParams(
        video_subject="新闻",
        subtitle_enabled=False,
        bgm_type="custom",
        bgm_file="music.wav",
        bgm_volume=level,
        news_bgm_auto=False,
        n_threads=1,
        **news_fields,
    )
    with patch.object(video, "get_bgm_file", return_value=str(music)) as resolve:
        assert video.generate_video(
            str(footage), str(narration), "", str(output), params,
            bgm_file_override=str(music) if override else None,
        )
    assert resolve.call_count == (0 if override else 1)
    samples = np.frombuffer(
        _ffmpeg("-i", str(output), "-f", "f32le", "-").stdout,
        dtype="<f4",
    )
    assert samples.size > 0
    return samples


@pytest.mark.parametrize(
    "news_fields",
    [
        {"news_source_url": "https://thais.com/news-1/"},
        {"news_review_id": "reviewed-script-news"},
    ],
    ids=["article-news", "reviewed-script-news"],
)
@pytest.mark.parametrize("override", [False, True], ids=["manual-file", "override-file"])
def test_encoded_news_music_honors_full_volume_and_caps_overrange(
    tmp_path, audio_sources, news_fields, override,
):
    default = _render_audio(
        tmp_path, audio_sources, 0.25, news_fields=news_fields, override=override,
    )
    allowed = _render_audio(
        tmp_path, audio_sources, 1.0, news_fields=news_fields, override=override,
    )
    excessive = _render_audio(
        tmp_path, audio_sources, 1.5, news_fields=news_fields, override=override,
    )
    # Both signals contain audible source music, so equality cannot pass by
    # accidentally omitting the soundtrack altogether.
    rms_default = np.sqrt(np.mean(default ** 2))
    assert rms_default > 0.00001
    assert 3.8 < np.sqrt(np.mean(allowed ** 2)) / rms_default < 4.2
    np.testing.assert_allclose(excessive, allowed, rtol=0, atol=0.00001)
    assert not list(tmp_path.glob("news-audio-*"))


@pytest.mark.parametrize("override", [False, True])
def test_zero_news_music_volume_never_opens_a_soundtrack(
    tmp_path, audio_sources, override,
):
    footage, narration, _ = audio_sources
    output = tmp_path / "muted.mp4"
    params = VideoParams(
        video_subject="新闻", news_source_url="https://thais.com/news-1/",
        subtitle_enabled=False, bgm_type="custom", bgm_file="missing.wav",
        bgm_volume=0, news_bgm_auto=False, n_threads=1,
    )
    with patch.object(video, "get_bgm_file", side_effect=AssertionError("must skip music")) as resolve:
        assert video.generate_video(
            str(footage), str(narration), "", str(output), params,
            bgm_file_override="also-missing.wav" if override else None,
        )
    resolve.assert_not_called()
    decoded = np.frombuffer(
        _ffmpeg("-i", str(output), "-f", "f32le", "-").stdout, dtype="<f4",
    )
    assert decoded.size > 0
    assert np.max(np.abs(decoded)) < 0.00001


def test_non_news_rendering_keeps_its_explicit_music_level(tmp_path, audio_sources):
    low = _render_audio(tmp_path, audio_sources, 0.05, news_fields={})
    high = _render_audio(tmp_path, audio_sources, 0.5, news_fields={})
    ratio = np.sqrt(np.mean(high ** 2)) / np.sqrt(np.mean(low ** 2))
    assert 9.5 < ratio < 10.5


@pytest.mark.parametrize("voice_gain", [1.0, 0.0, 4.0])
def test_military_render_ducks_original_only_during_narration(tmp_path, monkeypatch, voice_gain):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setenv("KPOS_NEWS_TEMPLATE_PROFILE", "military")
    footage = tmp_path / "footage.mp4"
    source = tmp_path / "news-source-audio.wav"
    narration = tmp_path / "narration.wav"
    music = tmp_path / "music.wav"
    output = tmp_path / "military.mp4"
    _ffmpeg("-f", "lavfi", "-i", "color=s=64x64:r=10:d=8", "-c:v", "libx264", str(footage))
    _ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:duration=8", str(source))
    _ffmpeg("-f", "lavfi", "-i", "sine=frequency=660:duration=1.2", str(narration))
    _ffmpeg("-f", "lavfi", "-i", "sine=frequency=880:duration=3", str(music))
    params = VideoParams(
        video_subject="军事新闻",
        news_manual_upload=True, news_source_trim_start=0, news_source_intro_seconds=5,
        news_source_audio_volume=0, voice_volume=voice_gain, subtitle_enabled=False,
        bgm_type="custom", bgm_file=str(music), bgm_volume=1, n_threads=1,
    )
    with patch.object(video, "get_bgm_file") as resolve:
        assert video.generate_video(str(footage), str(narration), "", str(output), params,
                                    bgm_file_override=str(music))
    resolve.assert_not_called()
    samples = np.frombuffer(
        _ffmpeg("-i", str(output), "-ac", "1", "-ar", "44100", "-f", "f32le", "-").stdout,
        dtype="<f4",
    )

    def tone(frequency, start):
        window = samples[int(start * 44100):int((start + 0.15) * 44100)]
        phase = np.arange(window.size) * (2 * np.pi * frequency / 44100)
        return 2 * abs(np.mean(window * np.exp(1j * phase)))

    original = tone(440, 0.15)
    assert original > 0.05
    assert tone(440, 7.30) / original == pytest.approx(1, abs=0.05)
    assert tone(440, 5.40) / original == pytest.approx(0.25 if voice_gain else 1, abs=0.05)
    narration_tone = tone(660, 5.40)
    if voice_gain:
        assert 0.08 < narration_tone < 0.28
    else:
        assert narration_tone < 0.005
    assert tone(880, 5.40) < 0.005
