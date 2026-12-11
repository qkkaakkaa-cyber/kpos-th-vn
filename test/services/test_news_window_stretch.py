"""Newsroom footage fills its window while preserving its proportions."""

import numpy as np

from app.services.news_reviewed_visuals import _fit_frame


def test_baked_in_side_bars_are_removed_before_fitting():
    frame = np.zeros((90, 160, 3), dtype=np.uint8)
    frame[:, 10:135] = (170, 95, 45)
    result = _fit_frame(frame, (250, 180))
    assert result.shape == (180, 250, 3)
    assert np.all(result == (170, 95, 45))


def test_wide_source_crops_both_sides_without_changing_subject_proportions():
    frame = np.full((90, 160, 3), 80, dtype=np.uint8)
    frame[:, :25] = (20, 20, 220)
    frame[:, -25:] = (220, 220, 20)
    frame[30:60, 65:95] = (220, 20, 20)
    result = _fit_frame(frame, (200, 180))
    assert result.shape == (180, 200, 3)
    assert np.all(result[:, [0, -1]] == 80)
    y, x = np.nonzero(np.all(result == (220, 20, 20), axis=-1))
    assert (x.min(), x.max()) == (71, 128)
    assert (y.min(), y.max()) == (61, 118)


def test_tall_source_preserves_full_height_with_equal_side_padding():
    frame = np.full((160, 90, 3), 80, dtype=np.uint8)
    frame[:30] = (20, 20, 220)
    frame[-30:] = (220, 220, 20)
    frame[65:95, 30:60] = (220, 20, 20)
    result = _fit_frame(frame, (140, 160))
    assert result.shape == (160, 140, 3)
    assert np.array_equal(result[:, 25:115], frame)
    assert not result[:, :25].any()
    assert not result[:, 115:].any()
