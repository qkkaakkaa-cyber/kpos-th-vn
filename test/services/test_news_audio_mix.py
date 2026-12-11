import subprocess
from unittest.mock import patch
import wave

from moviepy import AudioClip, VideoFileClip
import numpy as np
import pytest

from app.models.schema import VideoParams
from app.services import news_audio_mix, video
from app.services.news_reviewed_visuals import SOURCE_AUDIO_FILENAME


def decode(path):
    result = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-f", "f32le", "-"],
        check=True, capture_output=True,
    )
    return np.frombuffer(result.stdout, dtype="<f4")


def test_news_mix_limits_over_unity_float_samples_without_changing_duration(tmp_path):
    clip = AudioClip(
        frame_function=lambda t: 1.8 * np.sin(2 * np.pi * 220 * np.asarray(t)),
        duration=0.25, fps=16000,
    )
    try:
        output = news_audio_mix.protect_news_mix(clip, tmp_path, 16000)
    finally:
        clip.close()
    samples = decode(output)
    assert len(samples) == 4000
    assert np.abs(samples).max() <= 0.89001
    assert np.abs(samples).max() >= 0.85


@pytest.mark.parametrize("gain", [2.0, 4.0])
def test_volume_preview_increases_decoded_signal_and_reuses_local_result(tmp_path, gain):
    source = tmp_path / "speech.wav"
    samples = 0.05 * np.sin(2 * np.pi * 220 * np.arange(8000) / 16000)
    with wave.open(str(source), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(16000)
        output.writeframes((samples * 32767).astype("<i2").tobytes())
    louder = news_audio_mix.prepare_preview_volume(source, gain)
    original, adjusted = decode(source), decode(louder)
    ratio = np.sqrt(np.mean(adjusted ** 2)) / np.sqrt(np.mean(original ** 2))
    assert gain * 0.925 < ratio < gain * 1.075
    assert abs(len(adjusted) - len(original)) < 100
    with patch.object(news_audio_mix, "_run_filter") as processing:
        assert news_audio_mix.prepare_preview_volume(source, gain) == louder
        processing.assert_not_called()


def test_news_mp4_contains_the_selected_louder_audio_and_cleans_mix_files(tmp_path):
    footage, speech = tmp_path / "input.mp4", tmp_path / "speech.wav"
    base = ["ffmpeg", "-nostdin", "-v", "error", "-y"]
    subprocess.run([
        *base, "-f", "lavfi", "-i", "color=c=red:s=64x64:r=10:d=0.3",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(footage),
    ], check=True)
    subprocess.run([
        *base, "-f", "lavfi", "-i", "sine=frequency=440:duration=0.3", str(speech),
    ], check=True)
    levels = []
    for gain in (1.0, 1.5, 4.0):
        output = tmp_path / f"final-{gain}.mp4"
        params = VideoParams(
            video_subject="news", news_source_url="https://thais.com/news-1/",
            subtitle_enabled=False, bgm_type="", voice_volume=gain, n_threads=1,
        )
        assert video.generate_video(str(footage), str(speech), "", str(output), params)
        samples = decode(output)
        assert np.abs(samples).max() < 1
        levels.append(float(np.sqrt(np.mean(samples ** 2))))
    assert 1.4 < levels[1] / levels[0] < 1.6
    assert 3.8 < levels[2] / levels[0] < 4.2
    assert not list(tmp_path.glob("news-audio-*"))


def test_manual_source_intro_delays_voice_music_and_subtitles_together(tmp_path):
    footage = tmp_path / "input.mp4"
    source, speech, music = (tmp_path / name for name in (SOURCE_AUDIO_FILENAME, "speech.wav", "music.wav"))
    subtitle, output = (tmp_path / name for name in ("subtitle.srt", "final.mp4"))
    base = ["ffmpeg", "-nostdin", "-v", "error", "-y"]
    subprocess.run([
        *base, "-f", "lavfi", "-i", "color=c=black:s=160x256:r=10:d=7.2",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(footage),
    ], check=True)
    for path, frequency, seconds in ((source, 220, 7.2), (speech, 440, 2), (music, 880, 2)):
        subprocess.run([
            *base, "-f", "lavfi", "-i", f"sine=frequency={frequency}:duration={seconds}", str(path),
        ], check=True)
    subtitle.write_text("1\n00:00:00,000 --> 00:00:01,600\nNEWS\n\n", encoding="utf-8")
    params = VideoParams(
        video_subject="news", news_manual_upload=True, news_source_intro_seconds=5,
        news_source_audio_volume=0, voice_volume=1, bgm_type="custom", bgm_volume=0.3,
        subtitle_enabled=True, font_name="BeVietnamPro-Bold.ttf", font_size=22,
        subtitle_position="center", n_threads=1,
    )
    assert video.generate_video(str(footage), str(speech), str(subtitle), str(output),
                                params, bgm_file_override=str(music))
    decoded = subprocess.run(
        [*base, "-i", str(output), "-ac", "1", "-ar", "8000", "-f", "f32le", "-"],
        capture_output=True, check=True,
    )
    samples = np.frombuffer(decoded.stdout, dtype="<f4")

    def amplitudes(at):
        window = samples[int(at * 8000):int(at * 8000) + 4000]
        times = np.arange(len(window)) / 8000
        return [2 * abs(np.mean(window * np.exp(-2j * np.pi * frequency * times)))
                for frequency in (220, 440, 880)]

    opening, middle = amplitudes(4.25), amplitudes(5.5)
    assert opening[0] > 0.07 and max(opening[1:]) < 0.005
    assert middle[0] < 0.005 and middle[1] > 0.07 and middle[2] > 0.005
    with VideoFileClip(str(output)) as rendered:
        assert rendered.get_frame(4.5).max() < 10
        assert rendered.get_frame(5.7).max() > 230
        assert rendered.duration == pytest.approx(7.2, abs=0.1)
