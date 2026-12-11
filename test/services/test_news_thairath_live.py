import numpy as np
import pytest

from app.services import mobile_oneclick, news_left_logo, news_thairath_live as onsite


def test_caption_detection_and_portrait_scope(tmp_path):
    assert onsite.meaningful_caption('🎥 #ข่าว @thairath_news https://example.com') == ''
    assert onsite.meaningful_caption('ไฟไหม้ #ข่าว') == 'ไฟไหม้'
    with pytest.raises(onsite.OutsideScope, match='横屏'):
        onsite.prepare(tmp_path / 'wide.mp4', {}, {'width': 1920, 'height': 1080}, 'editor')
    assert onsite._crop_window(576, 1024) == (460, 818, 116, 102)


def test_fixed_mark_fallback_only_edits_the_logo_area(tmp_path, monkeypatch):
    mask = np.zeros((40, 40), dtype=bool)
    monkeypatch.setattr(onsite, '_logo_crop', lambda picture: picture)
    commands = []
    monkeypatch.setattr(onsite.subprocess, 'run', lambda args, **kwargs: commands.append(args))
    source = tmp_path / 'source.mp4'
    facts = {'width': 576, 'height': 1024, 'duration': 20}
    pictures = [('0', mask), ('10', mask.copy())]

    output, treatment = onsite._edit_fixed_mark(source, facts, pictures, False)
    assert output != source and treatment == 'masked'
    args, = commands
    assert args[args.index('-vf') + 1] == 'delogo=x=39:y=155:w=72:h=74'
    assert args[args.index('-c:a') + 1] == 'copy'

    assert onsite._edit_fixed_mark(source, facts, [('0', mask), ('10', None)], False) == (source, '')
    assert len(commands) == 1


def test_adaptive_crop_can_use_a_fixed_mark_when_one_sample_is_unreadable(tmp_path, monkeypatch):
    import PIL.Image

    pictures = [(str(i), PIL.Image.new("RGB", (576, 1024))) for i in range(5)]
    candidates = iter([(25, 85, 28), (25, 85, 28), (25, 85, 28)])
    monkeypatch.setattr(news_left_logo, "_candidate", lambda frame: next(candidates))
    matches = iter([True, True, False, False, False, False, False, False, False, False, False, True, True])
    monkeypatch.setattr(news_left_logo, "_matches", lambda *args: next(matches))
    monkeypatch.setattr(news_left_logo.news_focus, "detect_faces", lambda frame: [(180, 140, 450, 650, 0.99)])
    monkeypatch.setattr(onsite, "_logo_crop", lambda _picture: None)
    commands = []
    monkeypatch.setattr(onsite.subprocess, "run", lambda args, **kwargs: commands.append(args))
    source = tmp_path / "source.mp4"
    facts = {"width": 576, "height": 1024, "duration": 20}
    assert onsite._edit_fixed_mark(source, facts, pictures, True)[1] == "crop"
    args, = commands
    assert args[args.index("-vf") + 1].startswith("crop=470:836:106:")
    assert args[args.index("-c:a") + 1] == "copy"


def test_render_framing_is_scoped_to_the_thairath_video_source():
    def source(url):
        return news_left_logo.is_thairath_source({"source_url": url})

    assert source("https://www.tiktok.com/@thairath_news/video/123")
    assert not source("https://www.tiktok.com/@thairath_news_extra/video/123")
    assert not source("https://example.com/@thairath_news/video/123")


def test_no_caption_keeps_original_sound_and_timed_subtitles(tmp_path, monkeypatch):
    movie = tmp_path / 'clip.mp4'
    cues = [{'start': 1.2, 'end': 3.5, 'text': '现场有一场表演'}]
    words = [{'start': 1.2, 'end': 3.5, 'text': 'มีการแสดง'}]
    monkeypatch.setattr(onsite, '_sample', lambda *_: [])
    monkeypatch.setattr(onsite, '_listen', lambda *_: ('มีการแสดง', words))
    monkeypatch.setattr(onsite, '_judge', lambda *_: ('现场表演', False))
    monkeypatch.setattr(onsite, '_cues', lambda tokens, duration: cues if tokens == words and duration == 15 else [])
    draft = onsite.prepare(movie, {'description': '#ข่าว'}, {'width': 576, 'height': 1024, 'duration': 15},
                           'editor', register=lambda path, owner: 'original' if path == movie else 'cropped')
    assert draft['mode'] == 'source'
    assert draft['source_volume'] == 100
    assert draft['subtitle_cues'] == cues
    assert draft['upload_ids'] == ['original']
    assert draft['layout'] == 'fullscreen'


def test_editor_review_gets_an_onsite_clip_even_when_narration_needs_work(tmp_path, monkeypatch):
    movie = tmp_path / "clip.mp4"
    facts = {"width": 576, "height": 1024, "duration": 15}
    inspection = {"title": "现场表演", "crop_safe": False, "transcript": "", "words": []}
    monkeypatch.setattr(onsite, "_sample", lambda *_: [])
    monkeypatch.setattr(onsite, "_edit_fixed_mark", lambda *args: (movie, ""))
    monkeypatch.setattr(onsite, "_cues", lambda *args: [{"text": "现场原声"}])

    def narration(*args, **kwargs):
        raise onsite.tools.ToolError("口播需要编辑确认。")

    monkeypatch.setattr(onsite, "_narration", narration)
    draft = onsite.prepare(movie, {}, facts, "editor", inspection=inspection,
                           defer_editor_review=True, register=lambda *args: "original")
    assert draft["mode"] == "source" and draft["title"] == "现场表演"
    assert draft["subtitle_cues"] == [{"text": "现场原声"}]
    with pytest.raises(onsite.tools.ToolError, match="口播需要编辑确认"):
        onsite.prepare(movie, {}, facts, "editor", inspection=inspection)


def test_caption_uses_shared_story_rules_and_actual_opening(tmp_path, monkeypatch):
    from app.services import news_link_narration as story

    scene = "0.0 秒：无人机拼出两个人的肖像。"
    responses = []
    def observe(path, seconds):
        assert path == tmp_path / "clip.mp4"
        assert seconds == 12
        return {"type": "continuous", "observations": [scene]}

    def write(found, facts, heard, frames, url, *, ask, now):
        assert facts["duration"] == 22
        assert frames["observations"] == [scene]
        assert url.endswith("/video/7714731890929896725")
        assert found["description"] == "มีการแสดง"
        with pytest.raises(story.InvalidDraft):
            ask("先定开头", 15)
        result = {"skip_reason": "", "footage_type": "F", "should_generate_narration": True,
                  "title": "湖畔无人机灯光秀", "script": "无人机拼出两个人的肖像。"}
        return result, "fp", "key", "泰国中文社12月3日报道。"

    def bad_response(prompt, timeout):
        responses.append(prompt)
        raise ValueError("malformed output")

    monkeypatch.setattr(story, 'describe_footage', observe)
    monkeypatch.setattr(story, 'write', write)
    monkeypatch.setattr(mobile_oneclick, '_answer', bad_response)
    found = {"description": "มีการแสดง #ข่าว", "url": "https://www.tiktok.com/@thairath_news/video/7714731890929896725"}
    title, script, evidence = onsite._narration(tmp_path / "clip.mp4", found, {"duration": 107.7}, "")
    assert (title, script) == ("湖畔无人机灯光秀", "无人机拼出两个人的肖像。泰国中文社12月3日报道。")
    assert evidence["opening"] == [scene]
    assert "第一句按第一条观察开口" in responses[0]


def test_rendered_subtitles_must_pass_format_and_independent_review(tmp_path, monkeypatch):
    srt = tmp_path / "subtitle.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:04,300\n无人机拼出两个人的肖像。\n")
    calls = []

    def review(prompt, timeout):
        calls.append(prompt)
        return {"approved": False, "issues": ["首句和观察不一致"]}

    monkeypatch.setattr(mobile_oneclick, '_answer', review)
    with pytest.raises(onsite.tools.ToolError, match="格式检查"):
        onsite.check_subtitles(srt, {})
    assert not calls
    srt.write_text(srt.read_text() + "\n2\n00:00:04,300 --> 00:00:06,400\n泰国中文社12月3日报道。\n")
    with pytest.raises(onsite.tools.ToolError, match="未通过独立审核"):
        onsite.check_subtitles(srt, {"opening": ["0.0秒：夜空灯点"]})
    assert "00:00:04,300" in calls[0]
    monkeypatch.setattr(mobile_oneclick, '_answer', lambda *_args, **_kwargs: {"approved": True, "issues": []})
    onsite.check_subtitles(srt, {"opening": ["0.0秒：双人肖像"]})
