from unittest.mock import patch

from PIL import Image

from app.services import news_focus

WINDOW = (1080, 608)


def test_portrait_crop_keeps_a_high_face_in_frame():
    image = Image.new("RGB", (900, 1600))
    with patch.object(news_focus, "detect_faces", return_value=[(380, 120, 520, 300, .95)]):
        _, top = news_focus.crop_centering(image, WINDOW)
    crop_height = 900 / (1080 / 608)
    crop_top = top * (1600 - crop_height)
    assert crop_top <= 120 and crop_top + crop_height >= 300


def test_without_faces_tall_photos_keep_their_upper_part():
    image = Image.new("RGB", (900, 1600))
    with patch.object(news_focus, "detect_faces", return_value=[]):
        assert news_focus.crop_centering(image, WINDOW) == (0.5, 0.25)


def test_wide_photo_follows_the_face_sideways():
    image = Image.new("RGB", (3000, 1000))
    with patch.object(news_focus, "detect_faces", return_value=[(2500, 300, 2700, 520, .9)]):
        left, _ = news_focus.crop_centering(image, WINDOW)
    crop_width = 1000 * 1080 / 608
    crop_left = left * (3000 - crop_width)
    assert crop_left <= 2500 and crop_left + crop_width >= 2700


def test_matching_shape_is_untouched():
    with patch.object(news_focus, "detect_faces") as detect:
        assert news_focus.crop_centering(Image.new("RGB", WINDOW), WINDOW) == (0.5, 0.5)
    detect.assert_not_called()
