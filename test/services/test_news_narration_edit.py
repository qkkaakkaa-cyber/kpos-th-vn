from datetime import date

import pytest

from app.services import mobile_oneclick, news, news_narration_edit, voice


def test_source_budget_keeps_the_original_clip_and_reserves_the_intro_and_tail():
    asset = {"manual_upload_asset": True, "kind": "video", "start": 2.5, "end": 40}
    assert news_narration_edit.source_budget(2.5, 0, [asset], 30) == 34.5
    assert news_narration_edit.source_budget(2.5, 5, [asset], 30) == 29.5
    assert news_narration_edit.source_budget(None, 0, [asset], 30) is None


def test_fitting_uses_real_duration_and_never_cuts_an_overlong_sentence(monkeypatch):
    cues = object()
    monkeypatch.setattr(voice, "get_audio_duration", lambda _: 34.4)
    assert news_narration_edit.fit("job", "audio.mp3", 35, cues, 34.5) == ("audio.mp3", 34.4, cues)
    monkeypatch.setattr(voice, "get_audio_duration", lambda _: 35.4)
    monkeypatch.setattr(news, "limit_narration", lambda *args: args)
    assert news_narration_edit.fit("job", "audio.mp3", 36, cues, 34.5) == ("job", "audio.mp3", cues, 34.5)
    monkeypatch.setattr(voice, "get_audio_duration", lambda _: 45)
    with pytest.raises(ValueError, match="片尾需要留出3秒"):
        news_narration_edit.fit("job", "audio.mp3", 45, cues, 34.5)


def test_improve_accepts_notes_and_keeps_the_current_reporting_date(monkeypatch):
    complete = "泰国国王和王后来到曼谷皇家田广场，参加火葬亭的九层白伞升顶仪式。"
    original = complete + news.report_footer(date(2026, 11, 25))

    def write(prompt, timeout):
        assert "末句必须说完整" in prompt
        assert "先说仪式结果" in prompt
        assert "34.5秒" in prompt
        return {"script": complete}

    monkeypatch.setattr(mobile_oneclick, "_answer", write)
    result = news_narration_edit.improve(
        "白伞升顶仪式", "泰国国王和王后参加白伞仪式", original, "先说仪式结果", 34.5, 5.5, date(2026, 11, 26)
    )
    assert result == complete + news.report_footer(date(2026, 11, 26))


@pytest.mark.parametrize(("response", "reason"), [
    ("国王和王后在曼谷皇家田广场出席仪式，由于", "没有完整落句"),
    ("据泰国媒体报道，国王和王后在曼谷皇家田广场出席仪式。", "出处不明"),
    ("国王和王后在曼谷皇家田广场出席仪式。" * 15, "超出口播预算"),
])
def test_improve_does_not_return_an_unusable_draft(monkeypatch, response, reason):
    draft = "国王和王后在曼谷皇家田广场出席仪式。"
    monkeypatch.setattr(mobile_oneclick, "_answer", lambda *args, **kwargs: {"script": response})
    with pytest.raises(ValueError, match=reason):
        news_narration_edit.improve("白伞升顶仪式", draft, draft, "", 30, 5, date(2026, 11, 26))
