"""Crops in the Thai newsroom frame should follow the visible footage."""

import numpy as np

from app.services import news_video_frame
from app.services.news_layouts import build_schedule, can_brand_full_timeline
from app.services.news_video_frame import (
    clip_caption_band,
    clip_news_graphics,
    crop_caption_band,
    crop_news_card,
    has_centered_inset,
    opening_title_end,
)


class MixedClip:
    duration = 6

    def __init__(self, full, inset):
        self.full = full
        self.inset = inset

    def get_frame(self, time):
        return self.inset if 2 <= time < 4 else self.full


def test_broadcast_ticker_is_removed_only_for_confirmed_sections():
    clean = np.full((360, 640, 3), 70, dtype=np.uint8)
    ticker = clean.copy()
    ticker[317:348, 73:587] = (235, 231, 228)
    ticker[313:347, 468:579] = (229, 105, 28)
    # A separate channel identifier near the top stays visible.
    ticker[25:49, 515:596] = (223, 221, 249)
    clip = MixedClip(clean, ticker)

    _, band = clip_news_graphics(clip, 2, 3, remove_broadcast_ticker=True)
    cropped = crop_caption_band(ticker, band)
    assert cropped.shape == (310, 640, 3)
    assert np.array_equal(cropped, ticker[:310])
    assert crop_caption_band(clean, band) is clean

    _, mixed_band = clip_news_graphics(clip, 1.65, 2.45, remove_broadcast_ticker=True)
    assert crop_caption_band(ticker, mixed_band) is ticker
    _, ordinary_band = clip_news_graphics(clip, 2, 3)
    assert crop_caption_band(ticker, ordinary_band) is ticker


def test_news_subtitle_and_orange_picture_alone_are_preserved():
    frame = np.full((360, 640, 3), 70, dtype=np.uint8)
    frame[317:348, 73:587] = (235, 231, 228)
    frame[280:360, 468:579] = (228, 105, 29)
    _, band = clip_news_graphics(MixedClip(frame, frame), 0, 1,
                                 remove_broadcast_ticker=True)
    assert crop_caption_band(frame, band) is frame


def test_opening_title_is_trimmed_only_if_it_disappears():
    footage = np.full((426, 240, 3), 70, dtype=np.uint8)
    title = footage.copy()
    for y in (161, 190, 219, 248):
        for x in range(50, 190, 9):
            title[y:y + 9, x:x + 5] = 240
    subtitle = footage.copy()
    subtitle[291:302] = title[161:172]

    class Opening:
        duration = 8

        def __init__(self, intro, after):
            self.intro = intro
            self.after = after

        def get_frame(self, second):
            return self.intro if second < 1.8 else self.after

    assert opening_title_end(Opening(title, footage)) == 1.8
    assert opening_title_end(Opening(title, title)) == 0
    assert opening_title_end(Opening(subtitle, footage)) == 0
    assert opening_title_end(Opening(footage, title)) == 0


def test_long_thai_opening_disappears_and_repeated_footage_starts_after_it(monkeypatch):
    clean = np.full((426, 240, 3), 70, dtype=np.uint8)
    opening = clean.copy()
    for y in (161, 190, 219, 248):
        for x in range(50, 190, 9):
            opening[y:y + 9, x:x + 5] = 240

    class Source:
        duration = 24
        title_end = 7.8

        def get_frame(self, second):
            return opening if second < self.title_end else clean

    source = Source()
    monkeypatch.setattr(news_video_frame, "_thai_title_text",
                        lambda frame: "ตำรวจเปิดปฏิบัติการตรวจสอบ" if frame is opening else "")
    start = opening_title_end(source)
    assert start == 7.8
    schedule = build_schedule([{"kind": "video", "start": start, "end": 17.8}], 23)
    assert [item["source_start"] for item in schedule] == [7.8, 7.8, 7.8]
    assert [round(item["seconds"]) for item in schedule] == [10, 10, 3]
    source.title_end = source.duration
    assert opening_title_end(source) == 0


def test_letterboxed_landscape_source_does_not_get_fullscreen_brand():
    from types import SimpleNamespace

    def source(width, height, fit):
        return SimpleNamespace(source_info={
            "layout": "fullscreen", "width": width, "height": height, "fit": fit,
        })

    inset = source(960, 540, "contain")
    vertical = source(1080, 1920, "auto")
    assert not can_brand_full_timeline([inset])
    assert not can_brand_full_timeline([vertical, inset])
    assert can_brand_full_timeline([vertical, source(960, 540, "cover")])


def test_portrait_auto_review_recognizes_blurred_margins_and_requires_enough_frames(monkeypatch):
    import base64
    from io import BytesIO

    from PIL import Image
    from app.services import mobile_works, news_existing_cover
    from app.services.news_layouts import fit_picture

    rng = np.random.default_rng(73)
    landscape = Image.fromarray(rng.integers(112, 240, (108, 192, 3), dtype=np.uint8))
    inset = fit_picture(landscape, "contain")
    vertical = Image.fromarray(rng.integers(50, 220, (384, 216, 3), dtype=np.uint8))
    assert has_centered_inset(inset)
    assert not has_centered_inset(vertical)

    def jpeg(frame):
        stream = BytesIO()
        frame.save(stream, format="JPEG")
        return base64.b64encode(stream.getvalue()).decode()

    monkeypatch.setattr(news_existing_cover, "has_newsroom_footer", lambda _frame: False)
    full, letterboxed = jpeg(vertical), jpeg(inset)
    assert not mobile_works._can_auto_brand_portrait([full, letterboxed, letterboxed])
    assert not mobile_works._can_auto_brand_portrait([full, "invalid"])
    assert mobile_works._can_auto_brand_portrait([letterboxed, full, full])


def test_inset_report_loses_both_black_bands_but_full_frame_shots_survive():
    full = np.full((300, 170, 3), 140, dtype=np.uint8)
    inset = np.zeros_like(full)
    inset[65:235] = 120
    inset[28:35, 14:48] = 225  # source logo in the upper band
    inset[261:265, 16:93] = 160  # source caption in the lower band
    reader = MixedClip(full, inset)

    assert clip_caption_band(reader, 0, reader.duration) == (0, 0)
    crop = clip_caption_band(reader, 2, 4, samples=3)
    assert np.array_equal(crop_caption_band(inset, crop), inset[65:235])
    assert np.array_equal(crop_caption_band(full, crop), full)


def test_gradually_dark_edges_remain_in_picture():
    profile = np.linspace(1, 110, 150, dtype=np.uint8)
    profile = np.r_[profile, profile[::-1]]
    frame = np.broadcast_to(profile[:, None, None], (300, 170, 3))
    reader = MixedClip(frame, frame)
    assert clip_caption_band(reader, 0, 2, samples=3) == (0, 0)


def test_red_caption_is_cut_at_its_top_without_cropping_plain_red_footage():
    full = np.full((360, 640, 3), (45, 105, 120), dtype=np.uint8)
    banner = full.copy()
    banner[304:] = (175, 36, 45)
    no_text = banner.copy()
    for y in (315, 337):
        for x in range(50, 601, 13):
            banner[y:y + 8, x:x + 7] = 220
    window, band = clip_news_graphics(MixedClip(full, banner), 2, 4)
    assert window is None and band[0] == 0.0
    cut = crop_caption_band(banner, band)
    assert 299 <= cut.shape[0] <= 304
    assert np.array_equal(cut, full[:len(cut)])
    assert np.array_equal(crop_caption_band(full, band), full)
    assert clip_news_graphics(MixedClip(no_text, no_text), 0, 2) == (None, (0.0, 0.0))


def test_colored_wrapper_is_removed_without_cropping_an_unwrapped_shot():
    rng = np.random.default_rng(21)
    full = rng.integers(45, 205, (300, 240, 3), dtype=np.uint8)
    inset = full.copy()
    inset[:82] = (39, 5, 11)
    inset[215:] = (170, 8, 46)
    inset[18:33, 45:195] = 242  # headline
    inset[252:279, 98:142] = 227  # broadcaster logo
    reader = MixedClip(full, inset)

    window, bands = clip_news_graphics(reader, 2, 4)
    assert bands == (0.0, 0.0)
    assert window is not None
    assert np.allclose(window, (82 / 300, 215 / 300), atol=.015)
    assert np.array_equal(crop_news_card(inset, window)[10:-10], inset[round((window[0]+.005)*300)+10:round((window[1]-.005)*300)-10])
    assert crop_news_card(full, window) is None
    assert clip_news_graphics(reader, 0, 2)[0] is None

    # A stationary shot can have the same sharp dividing lines and smooth
    # areas above and below its subject without containing any graphics.
    plain_scene = inset.copy()
    plain_scene[18:33] = inset[0]
    plain_scene[252:279] = inset[-1]
    assert clip_news_graphics(MixedClip(plain_scene, plain_scene), 0, 1)[0] is None
    assert crop_news_card(plain_scene, window) is None

    # Keep the whole image when details in one outer area are moving even
    # though the boundaries stay in the same place.
    moving_scene = inset.copy()
    moving_scene[18:33] = inset[0]
    moving_scene[35:50, 30:180] = 242
    assert clip_news_graphics(MixedClip(inset, moving_scene), 1.4, 2.6)[0] is None


def test_portrait_broadcast_panels_are_removed_only_around_matching_footage():
    rng = np.random.default_rng(44)
    full = rng.integers(55, 205, (360, 216, 3), dtype=np.uint8)
    wrapped = full.copy()
    wrapped[:70] = (125, 8, 16)
    wrapped[282:] = (102, 4, 11)
    wrapped[20:35, 60:150] = 235
    wrapped[310:340, 98:120] = 235
    window, captions = clip_news_graphics(MixedClip(full, wrapped), 2, 4)
    assert captions == (0.0, 0.0)
    assert window is not None
    assert np.allclose(window, (70 / 360, 282 / 360), atol=.015)
    clean = crop_news_card(wrapped, window)
    assert clean is not None and clean.shape[1] == full.shape[1]
    assert np.array_equal(clean[10:-10], wrapped[round((window[0] + .005) * 360) + 10:
                                                round((window[1] - .005) * 360) - 10])
    assert crop_news_card(full, window) is None

    plain = wrapped.copy()
    plain[20:35] = (125, 8, 16)
    plain[310:340] = (102, 4, 11)
    assert news_video_frame._colored_news_card_window(plain) is None
    assert crop_news_card(plain, window) is None
