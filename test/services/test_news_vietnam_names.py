import pytest

from app.services import voice
from app.services.news_vietnam_names import normalize_masked_names
from app.utils.utils import split_string_by_punctuations


@pytest.mark.parametrize(("draft", "expected"), [
    (
        "警方通报，两名嫌疑人李文山（L.V.S.）和阮文雄（N.T.G.）已被立案侦查。",
        "警方通报，两名嫌疑人已被立案侦查。",
    ),
    (
        "警方称，黎文山（L. V. S.）负责网站运营。黎文山随后雇用了六人。",
        "警方称，（L·V·S）负责网站运营。L·V·S随后雇用了六人。",
    ),
    ("警方调查了L.V.S.。阮文雄（Nguyễn Văn Hùng）接受采访。",
     "警方调查了L·V·S。阮文雄（Nguyễn Văn Hùng）接受采访。"),
    ("影库收录逾3.5万部电影，网站为ophim17.cc。设备标有SIM BOX。",
     "影库收录逾3.5万部电影，网站为ophim17.cc。设备标有SIM BOX。"),
])
def test_vietnam_masked_names_are_not_expanded_or_split(draft, expected):
    assert normalize_masked_names(draft) == expected
    assert normalize_masked_names(expected) == expected
    caption_segments = split_string_by_punctuations(expected)
    assert not any(segment.startswith((")", "）")) for segment in caption_segments)
    if "L·V·S" in expected:
        assert any("L·V·S" in segment for segment in caption_segments)


def test_vietnam_tts_skips_notes_after_name_normalization(monkeypatch):
    monkeypatch.setattr(voice, "IS_VIETNAM", True)
    monkeypatch.setattr(voice, "_single_tts", lambda **kwargs: kwargs["text"])
    source = "嫌疑人黎文山（L.V.S.）负责运营（资料编号（仅内部）123），警方已立案(原文附注)。"
    script = normalize_masked_names(source)
    assert "（L·V·S）" in script
    assert voice.tts(script, "doubao:test", 1, "unused.mp3") == "嫌疑人负责运营，警方已立案。"
    assert voice.tts("（只有附注）", "doubao:test", 1, "unused.mp3") is None


def test_narration_keeps_pause_commands_and_surrounding_text(monkeypatch):
    monkeypatch.setattr(voice, "IS_VIETNAM", True)
    assert voice.prepare_narration_text("前句(pause: 1)后句（附注）") == "前句(pause: 1)后句"
    assert voice.prepare_narration_text("甲（后半句") == "甲后半句"
    assert voice.prepare_narration_text("）下一句") == "下一句"
