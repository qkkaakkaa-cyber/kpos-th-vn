from unittest.mock import patch

import numpy as np
import pytest
from moviepy import VideoClip
from PIL import Image, ImageFont

from app.models.schema import MaterialInfo, VideoParams
from app.services import news, news_visuals, task
from app.ui.news import _video_params


BOX = (10, 20, 150, 100)


def _card(color):
    frame = np.full((120, 160, 3), (10, 40, 80), dtype=np.uint8)
    frame[20:100, 10:150] = color
    return frame


def test_dissolve_blends_photos_without_moving_or_fading_the_template():
    first, second = _card((255, 0, 0)), _card((0, 0, 255))
    second[:20] = (240, 240, 240)
    timeline = news_visuals.NewsPhotoTimeline([first, second], 6, photo_box=BOX)
    middle = timeline.frame(timeline.stride + timeline.transition / 2)
    assert np.array_equal(middle[:20], first[:20])
    assert np.array_equal(middle[100:], first[100:])
    assert 125 <= middle[60, 80, 0] <= 129
    assert 125 <= middle[60, 80, 2] <= 129
    # Both images remain visible through the dissolve; the midpoint never fades to black.
    assert middle[60, 80].sum() >= 250
    np.testing.assert_array_equal(timeline.frame(0)[60, 80], (255, 0, 0))
    np.testing.assert_array_equal(timeline.frame(6)[60, 80], (0, 0, 255))


def test_photo_moves_while_window_and_brand_stay_fixed_without_black_edges():
    frame = _card((100, 100, 100))
    y, x = np.indices((80, 140))
    texture = (60 + (x // 4 + y // 4) % 2 * 190).astype(np.uint8)
    frame[20:100, 10:150] = texture[:, :, None]
    timeline = news_visuals.NewsPhotoTimeline([frame], 5, photo_box=BOX)
    first, last = timeline.frame(0), timeline.frame(5)
    assert np.array_equal(first[:20], last[:20])
    assert np.array_equal(first[100:], last[100:])
    assert not np.array_equal(first[20:100, 10:150], last[20:100, 10:150])
    for moment in [0, 1, 2.5, 4, 5]:
        assert timeline.frame(moment)[20:100, 10:150].min() > 0
    assert timeline.transition == 0
    assert timeline.duration == 5


def test_long_held_photo_moves_visibly_and_reverses_without_a_jump_or_black_edges():
    frame = _card((100, 100, 100))
    gradient = np.linspace(60, 220, 140).astype(np.uint8)
    frame[20:100, 10:150] = gradient[None, :, None]
    timeline = news_visuals.NewsPhotoTimeline([frame], 45, photo_box=BOX)
    # A fixed detail traverses a visible fraction of the window in eight seconds,
    # even when this is the only picture for the entire narration.
    assert abs(int(timeline.frame(0)[60, 80, 0]) - int(timeline.frame(8)[60, 80, 0])) >= 10
    assert not np.array_equal(timeline.frame(20), timeline.frame(24))
    turn_before, turn_after = timeline.frame(7.99), timeline.frame(8.01)
    assert np.abs(turn_before.astype(int) - turn_after.astype(int)).max() <= 2
    for moment in (0, 4, 8, 12, 16, 24, 32, 40, 45):
        result = timeline.frame(moment)
        np.testing.assert_array_equal(result[:20], frame[:20])
        np.testing.assert_array_equal(result[100:], frame[100:])
        assert result[20:100, 10:150].min() >= 59


def test_video_fills_same_fixed_height_without_black_margins():
    backdrop = Image.new("RGB", (140, 80), (45, 20, 100))
    footage = VideoClip(
        frame_function=lambda t: np.full(
            (80, 40, 3), (100 + int(t * 10), 150, 200), dtype=np.uint8
        ),
        duration=6,
    )
    try:
        timeline = news_visuals.NewsPhotoTimeline(
            [_card((255, 0, 0))], 5, photo_box=BOX, footage=footage, backdrop=backdrop
        )
        first, later = timeline.frame(0), timeline.frame(1)
        np.testing.assert_array_equal(first[60, 15], (100, 150, 200))
        np.testing.assert_array_equal(first[:20], later[:20])
        assert not np.array_equal(first[60, 80], later[60, 80])
    finally:
        footage.close()


def test_cards_preserve_supplied_background_and_remove_extra_template_labels(tmp_path):
    source = tmp_path / "wide.png"
    Image.new("RGB", (800, 200), (230, 130, 40)).save(source)
    with patch.object(news.utils, "storage_dir", return_value=str(tmp_path)):
        materials = news.prepare_cards(
            {"title": "测试新闻标题"}, [str(source)], "2026-10-22"
        )
    with Image.open(materials[0]["url"]) as image:
        card = np.array(image)
    with Image.open(news.utils.public_dir() + "/thais-news-background.png") as image:
        background = np.array(
            image.convert("RGB").resize((1080, 1920), Image.Resampling.LANCZOS)
        )
    # Former date/byline, former disclaimer, logo and footer.
    for top, bottom in ((575, 650), (1258, 1550), (1750, 1920)):
        np.testing.assert_array_equal(card[top:bottom], background[top:bottom])
    # Even a wide photo fills the exact same 608-pixel high window.
    expected = np.full((608, 1080, 3), (230, 130, 40), dtype=np.uint8)
    np.testing.assert_array_equal(card[650:1258], expected)


def test_title_is_left_aligned_with_wider_margins_and_twenty_pixel_ink_gaps():
    background = (127, 127, 127)
    canvas = Image.new("RGB", (1080, 1920), background)
    news._draw_news_title(
        canvas,
        "泰国财政部将光伏补贴案提交内阁，总预算核定为500亿泰铢",
    )
    mask = (np.array(canvas) != np.array(background)).any(axis=2)
    rows = np.flatnonzero(mask.any(axis=1))
    groups = np.split(rows, np.flatnonzero(np.diff(rows) > 1) + 1)
    assert 2 <= len(groups) <= 3
    for first, second in zip(groups, groups[1:]):
        assert second[0] - first[-1] - 1 == 20
    for group in groups:
        columns = np.flatnonzero(mask[group].any(axis=0))
        assert abs(columns[0] - 120) <= 3
        assert columns[-1] < 960
        # Glyph side bearings and antialiasing may shift visible ink by 1-2px.


def test_headline_breaks_between_complete_clauses_instead_of_inside_disbursement():
    canvas = Image.new("RGB", (1080, 1920), "black")
    lines = news._draw_news_title(
        canvas, "泰国洪灾补偿首批84亿铢拨付 储蓄银行23日起转账",
    )
    assert lines == ["泰国洪灾补偿首批84亿铢拨付", "储蓄银行23日起转账"]


@pytest.mark.parametrize("width", [420, 660, 836])
def test_unpunctuated_headlines_keep_words_and_numeric_units_together(width):
    text = "泰能源部长研究动用节能基金填补燃油基金亏损23日起拨付84亿铢"
    font = ImageFont.truetype(news.utils.font_dir() + "/SourceHanSansSC-Heavy.otf", 50)
    lines = news._wrap(text, font, width)
    assert "".join(lines) == text
    assert all(font.getlength(line) <= width for line in lines)
    for term in ["基金", "拨付", "23日", "84亿铢"]:
        assert any(term in line for line in lines)
    for left, right in zip(lines, lines[1:]):
        assert not (left.endswith("基") and right.startswith("金"))


def test_news_motion_uses_full_narration_instead_of_looping_first_seven_seconds():
    params = VideoParams(
        video_subject="news",
        video_source="local",
        news_source_url="https://thais.com/news-219627/",
        news_visual_effects=True,
    )
    with patch.object(
        news_visuals, "render_news_visuals", return_value="timeline.mp4"
    ) as render, patch("app.services.news_quick_footage.start", return_value=None):
        assert task.get_video_materials("news-effects-test", params, [], 34.67) == [
            "timeline.mp4"
        ]
    assert render.call_args.args[2] == 34.67
    assert params.video_clip_duration >= 34.67 + 0.1


def test_one_click_enables_effects_without_extra_configuration():
    with patch("app.ui.news.voice_rate", return_value=1.05):
        params = _video_params("https://thais.com/news-219627/", 45, "新闻男声 · 云扬", 15)
    assert params.news_visual_effects is True
    assert params.voice_rate == 1.05
    assert params.bgm_volume == 0.15
    assert VideoParams(video_subject="ordinary video").news_visual_effects is False


def test_news_renderer_keeps_local_material_directory_boundary(tmp_path):
    allowed = tmp_path / "local_videos"
    allowed.mkdir()
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"outside allowed folder")
    with patch.object(news_visuals.utils, "storage_dir", return_value=str(allowed)):
        with pytest.raises(ValueError, match="outside the allowed directory"):
            news_visuals.render_news_visuals(
                "test", [MaterialInfo(url=str(outside))], 5
            )
