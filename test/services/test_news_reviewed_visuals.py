from pathlib import Path
import subprocess
from unittest.mock import patch

from moviepy import ColorClip, ImageClip, VideoFileClip
import numpy as np
from PIL import Image
import pytest

from app.models.schema import MaterialInfo
from app.services import news_reviewed_visuals as visuals


def test_schedule_includes_all_selected_sources_and_never_exceeds_selected_ranges():
    assets = [{"kind": "video", "start": 12, "end": 32},
              {"kind": "video", "start": 0, "end": 20}, {"kind": "image"}]
    result = visuals.build_schedule(assets, 30)
    assert [row["index"] for row in result] == [0, 1, 2]
    assert sum(row["seconds"] for row in result) == pytest.approx(30)
    assert all(row["seconds"] <= 20 for row in result if row["kind"] == "video")


def test_manual_schedule_reserves_five_seconds_of_first_video():
    assets = [{"kind": "video", "start": 2, "end": 8}, {"kind": "video", "start": 0, "end": 50}]
    original = visuals.build_uploaded_schedule(assets, 20)
    with_intro = visuals.build_uploaded_schedule(assets, 20, source_intro_seconds=5)
    assert original[0]["seconds"] < 5 <= with_intro[0]["seconds"] <= 6
    assert sum(row["seconds"] for row in with_intro) == pytest.approx(20)
    with pytest.raises(ValueError, match="第一段视频不足"):
        visuals.build_uploaded_schedule([{**assets[0], "end": 6}, assets[1]], 20, source_intro_seconds=5)
    with pytest.raises(ValueError, match="没有足够的片头原声"):
        visuals.validate_source_intro({}, with_intro, start=2, seconds=5)


def test_uploaded_opening_skips_fast_montage_when_narration_still_fits(tmp_path):
    source = tmp_path / "opening.mp4"
    subprocess.run(
        [visuals.utils.get_ffmpeg_binary(), "-nostdin", "-v", "error", "-f", "lavfi", "-i",
         "color=black:s=216x120:r=20:d=15,negate=enable='between(t,0.5,0.99)+between(t,1.5,1.99)'",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source)],
        check=True, timeout=15,
    )
    asset = {"kind": "video", "file": str(source), "start": 0, "end": 15}
    with patch.object(visuals.utils, "storage_dir", return_value=str(tmp_path)):
        assert visuals._steady_uploaded_opening([asset], 10) == [{**asset, "start": 2.0}]
        assert visuals._steady_uploaded_opening([asset], 14) == [asset]
        stable = {**asset, "start": 2.5}
        assert visuals._steady_uploaded_opening([stable], 10) == [stable]


def test_short_video_uses_its_approved_still_to_fill_time():
    result = visuals.build_schedule([{"kind": "video", "start": 2, "end": 7}], 45)
    assert [(row["kind"], row["seconds"]) for row in result] == [("video", 5), ("image", 40)]


def test_explicit_video_only_edit_repeats_only_approved_ranges_with_motion():
    result = visuals.build_schedule([{"kind": "video", "start": 2, "end": 7, "edit_mode": "视频剪辑"}], 90)
    assert len(result) == 18
    assert all(row["kind"] == "video" and row["seconds"] == 5 for row in result)
    assert sum(row["seconds"] for row in result) == 90


def test_reviewed_script_schedule_supports_90_seconds():
    result = visuals.build_schedule([{"kind": "video", "start": 0, "end": 70}, {"kind": "image"}], 90.2)
    assert sum(row["seconds"] for row in result) == pytest.approx(90.2)
    assert result[0]["seconds"] == 70


def test_rendered_video_contains_both_approved_clips_and_preserves_the_fixed_layout(tmp_path):
    materials = []
    for index, color in enumerate(((230, 20, 20), (20, 20, 230))):
        video = tmp_path / f"source-{index}.mp4"
        clip = ColorClip((160, 90), color=color, duration=2)
        clip.write_videofile(str(video), fps=4, audio=False, logger=None)
        clip.close()
        card = tmp_path / f"card-{index}.png"
        Image.new("RGB", (1080, 1920), (80, 30, 110)).save(card)
        materials.append(MaterialInfo(provider="local", url=str(card), source_info={
            "reviewed_script_asset": True, "kind": "video", "file": str(video), "start": 0.25, "end": 1.75,
        }))
    with (patch.object(visuals.utils, "storage_dir", return_value=str(tmp_path)),
          patch.object(visuals.utils, "task_dir", return_value=str(tmp_path)),
          patch("app.services.video.fps", 4)):
        output = visuals.render_reviewed_visuals("fixture", materials, 2.8, threads=1)
    assert Path(output).is_file()
    with VideoFileClip(output, audio=False) as result:
        first, second = result.get_frame(0.5), result.get_frame(2.4)
        np.testing.assert_allclose(first[200, 200], (80, 30, 110), atol=6)
        assert first[950, 540, 0] > first[950, 540, 2] + 150
        assert second[950, 540, 2] > second[950, 540, 0] + 150
        assert result.size == [1080, 1920]


def test_unconfirmed_materials_cannot_enter_the_reviewed_renderer():
    with pytest.raises(ValueError, match="确认记录"):
        visuals.render_reviewed_visuals("fixture", [MaterialInfo(provider="local", url="unsafe.mp4")], 10)


def test_portrait_crops_to_fill_without_black_sides(tmp_path):
    source = np.full((360, 216, 3), 140, dtype=np.uint8)
    source[:70], source[282:] = (125, 8, 16), (102, 4, 11)
    source[20:35, 60:150] = 235
    source[310:340, 98:120] = 235
    source[90:105] = (20, 230, 20)
    source[192:207] = (20, 20, 230)
    path = tmp_path / 'portrait.mp4'
    clip = ImageClip(source, duration=2)
    clip.write_videofile(str(path), fps=4, audio=False, logger=None)
    clip.close()
    card = tmp_path / 'portrait-card.png'
    Image.new('RGB', (1080, 1920), (80, 30, 110)).save(card)
    material = MaterialInfo(provider='local', url=str(card), source_info={
        'reviewed_script_asset': True, 'kind': 'video', 'file': str(path), 'start': 0, 'end': 2,
    })
    frames = []

    def inspect(result, _output, **_kwargs):
        frames.append(result.get_frame(.5))

    with (patch.object(visuals.utils, 'storage_dir', return_value=str(tmp_path)),
          patch.object(visuals.utils, 'task_dir', return_value=str(tmp_path)),
          patch('app.services.video._write_videofile_with_codec_fallback', side_effect=inspect)):
        visuals.render_reviewed_visuals('fixture', [material], 1.5)
    left, top, right, bottom = visuals.PHOTO_BOX
    picture = frames[0][top:bottom, left:right].astype(int)
    upper, lower = np.array_split(picture, 2, axis=0)
    assert np.all(picture[:, [0, -1]].max(axis=2).mean(axis=0) > 100)
    assert (upper[:, :, 1] - upper[:, :, 0]).max() > 150
    assert (lower[:, :, 2] - lower[:, :, 0]).max() > 150
    np.testing.assert_array_equal(frames[0][100, 100], (80, 30, 110))


def test_pillarboxed_four_by_three_video_fills_the_window_at_original_proportions():
    from PIL import ImageDraw

    source = Image.new("RGB", (1920, 1080))
    draw = ImageDraw.Draw(source)
    draw.rectangle((240, 0, 1679, 1079), fill=(110, 100, 90))
    draw.rectangle((840, 420, 1079, 659), fill=(240, 20, 30))
    output = visuals._fit_frame(np.asarray(source), (1080, 708))
    assert output.shape == (708, 1080, 3)
    assert (output[:, (0, -1)] == (110, 100, 90)).all()
    y, x = np.where(output[..., 0] >= 200)
    assert np.ptp(x) == np.ptp(y) == 179


def test_90_second_photo_fill_keeps_moving_after_the_first_minute(tmp_path):
    canvas = np.full((1920, 1080, 3), (70, 25, 100), dtype=np.uint8)
    left, top, right, bottom = visuals.PHOTO_BOX
    gradient = np.linspace(0, 255, right - left, dtype=np.uint8)
    canvas[top:bottom, left:right, 0] = gradient
    path = tmp_path / "long-card.png"
    Image.fromarray(canvas).save(path)
    material = MaterialInfo(provider="local", url=str(path), source_info={"reviewed_script_asset": True, "kind": "image"})
    frames = []
    def inspect(clip, _output, **_kwargs):
        frames.extend([clip.get_frame(70), clip.get_frame(77)])
    with (patch.object(visuals.utils, "storage_dir", return_value=str(tmp_path)),
          patch.object(visuals.utils, "task_dir", return_value=str(tmp_path)),
          patch("app.services.video._write_videofile_with_codec_fallback", side_effect=inspect)):
        visuals.render_reviewed_visuals("fixture", [material], 90)
    assert not np.array_equal(frames[0][top:bottom, left:right], frames[1][top:bottom, left:right])
    np.testing.assert_array_equal(frames[0][:top], frames[1][:top])
