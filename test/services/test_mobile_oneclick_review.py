import pytest

from app.services import mobile_api, mobile_oneclick


@pytest.mark.parametrize("duration", [10, 20])
@pytest.mark.parametrize("has_audio", [False, True])
def test_short_oneclick_uses_original_audio_without_writing_narration(tmp_path, monkeypatch, duration, has_audio):
    from app.services import llm

    monkeypatch.setattr(mobile_oneclick.mobile_download, "_base", lambda: tmp_path)
    monkeypatch.setattr(mobile_oneclick, "probe", lambda _: {
        "duration": duration, "width": 720, "height": 1280, "has_audio": has_audio,
    })
    monkeypatch.setattr(llm, "_generate_response", lambda *_args, **_kwargs: '{"title":"向公主殿下致敬"}')

    def unexpected(*_):
        pytest.fail("Short original-sound clips should not trigger narration or prior transcription")

    result = mobile_oneclick._recognise(
        {"url": "https://www.tiktok.com/@test/video/7000000000000000001", "owner": "test",
         "style": "newsroom_story", "allow_short_source": True},
        fetch=lambda _: {"file_type": "mp4", "title": "กราบพระบาททูลกระหม่อม"},
        listen=unexpected, write=unexpected, research=unexpected, review=unexpected,
        register=lambda *_: "a" * 32,
    )
    assert result["duration"] == duration and result["has_audio"] is has_audio
    assert result["upload_id"] and result["layout"] == "fullscreen"
    assert result["title"] == "向公主殿下致敬" and result["script"] == ""
    assert result["should_generate_narration"] is False


def test_long_oneclick_keeps_writing_narration_when_eligible(tmp_path, monkeypatch):
    monkeypatch.setattr(mobile_oneclick.mobile_download, "_base", lambda: tmp_path)
    monkeypatch.setattr(mobile_oneclick, "probe", lambda _: {
        "duration": 20.1, "width": 720, "height": 1280, "has_audio": True,
    })
    script = "主办方介绍，三支乐团在曼谷音乐厅演奏传统乐器，部分作品由本地作曲家创作，整场活动向公众开放。"
    result = mobile_oneclick._recognise(
        {"url": "https://www.instagram.com/reel/example/", "owner": "test", "style": "standard",
         "allow_short_source": True},
        fetch=lambda _: {"file_type": "mp4", "title": "曼谷举行演出", "description": script},
        listen=lambda _: {"text": script},
        write=lambda _: {"title": "曼谷举行演出", "script": script, "chars": len(script), "seconds": 12, "check": []},
        research=lambda *_: [], review=lambda draft, *_: draft, register=lambda *_: "a" * 32,
    )
    assert result["script"] == script


def test_story_without_enough_facts_still_translates_the_title(monkeypatch):
    from app.services import llm, news_link_narration

    monkeypatch.setattr(mobile_oneclick, "SITE_HOST", "thais.com")
    monkeypatch.setattr(news_link_narration, "describe_footage", lambda *_: {})
    monkeypatch.setattr(news_link_narration, "write", lambda *_args, **_kwargs: (
        news_link_narration.declined("insufficient_facts"), "", "", "",
    ))
    monkeypatch.setattr(llm, "_generate_response", lambda *_args, **_kwargs: '{"title":"向公主殿下致敬"}')
    result = mobile_oneclick._newsroom_story(
        None, {"owner": "test"}, {"title": "กราบพระบาททูลกระหม่อม"},
        {"duration": 93, "width": 720, "height": 1280, "has_audio": True}, {"text": ""},
        "https://www.tiktok.com/@test/video/7000000000000000001", lambda *_: "a" * 32, lambda _: None,
    )
    assert result["title"] == "向公主殿下致敬" and result["has_audio"]
    assert result["script"] == "" and result["should_generate_narration"] is False


def test_source_export_retries_a_raw_thai_title_and_preserves_an_edited_title(monkeypatch):
    from app.services import llm

    calls = []

    def translate(prompt, **kwargs):
        calls.append((prompt, kwargs["request_timeout"]))
        return '{"title":"向思蕊梵公主致敬"}'

    monkeypatch.setattr(llm, "_generate_response", translate)
    assert mobile_oneclick.source_export_title("กราบพระบาททูลกระหม่อม") == "向思蕊梵公主致敬"
    assert mobile_oneclick.source_export_title("歌曲《ความรัก》") == "歌曲《ความรัก》"
    assert len(calls) == 1 and calls[0][1] == 9


@pytest.mark.parametrize("candidate, expected", [
    ("泰国传统服饰列入联合国教科文组织非遗名录", "泰国传统服饰列入联合国教科文组织非遗名录"),
    ("共同庆祝……列入名录之际", ""),
])
def test_duplicate_keeps_original_sound_and_uses_full_caption_for_title(monkeypatch, candidate, expected):
    import json
    from app.services import llm, news_link_narration

    monkeypatch.setattr(mobile_oneclick, "SITE_HOST", "thais.com")
    monkeypatch.setattr(news_link_narration, "describe_footage", lambda *_: {})
    monkeypatch.setattr(news_link_narration, "write", lambda *_args, **_kwargs: (
        news_link_narration.declined("duplicate"), "", "", "",
    ))

    def translate(prompt, **kwargs):
        assert "ชุดไทย" in prompt and "完整配文" in prompt
        return json.dumps({"title": candidate}, ensure_ascii=False)

    monkeypatch.setattr(llm, "_generate_response", translate)
    result = mobile_oneclick._newsroom_story(
        None, {"owner": "test"}, {"title": "ร่วมฉลองความภาคภูมิใจ…",
        "description": "UNESCO ขึ้นทะเบียนชุดไทยเป็นมรดกวัฒนธรรมที่จับต้องไม่ได้"},
        {"duration": 55, "width": 720, "height": 1280, "has_audio": True}, {"text": ""},
        "https://www.tiktok.com/@test/video/7000000000000000001", lambda *_: "a" * 32, lambda _: None,
    )
    assert result["title"] == expected and result["skip_reason"] == "duplicate"
    assert result["upload_id"] and result["script"] == ""
    assert ("请核对视频后填写" in result["research_note"]) is (not expected)


@pytest.mark.parametrize("thin", [False, True])
def test_oneclick_only_looks_up_supplemental_sources_when_needed(tmp_path, monkeypatch, thin):
    title = "泰国音乐活动"
    detail = "曼谷的演出活动于2492年首办，主办方表示今年重新举办，乐团将在市区的音乐厅演奏多首作品。"
    source = {"url": "https://thais.com/news-1/", "site": "泰国中文社",
              "title": "曼谷演出活动再度举办", "date": "2026-11-15", "text": detail}
    searches, drafts, reviews = [], [], []
    monkeypatch.setattr(mobile_oneclick.mobile_download, "_base", lambda: tmp_path)
    monkeypatch.setattr(mobile_oneclick, "probe",
                        lambda _: {"duration": 24, "width": 1080, "height": 1920, "has_audio": True})

    def draft(payload):
        drafts.append(payload["text"])
        return {"title": title, "script": detail * 2, "chars": len(detail) * 2, "seconds": 20, "check": []}

    def research(*args):
        searches.append(args)
        return [source]

    def review(current, material, sources):
        reviews.append((material, sources))
        return {**current, "script": current["script"].replace("2492年", "1949年")}

    result = mobile_oneclick._recognise(
        {"url": "https://www.tiktok.com/example", "owner": "test", "style": "standard"},
        fetch=lambda _: {"file_type": "mp4", "title": title},
        listen=lambda _: {"text": "最新消息" if thin else detail, "language": "zh"},
        write=draft, register=lambda *_: "a" * 32, research=research, review=review)
    assert len(drafts) == len(reviews) == 1
    assert len(searches) == int(thin)
    assert ("补充报道" in drafts[0]) is thin
    assert result["sources"] == ([{"url": source["url"], "title": source["title"]}] if thin else [])
    assert "1949年" in result["script"]


def test_oneclick_uses_gregorian_years_and_keeps_explicit_voice_speed(monkeypatch):
    monkeypatch.setattr(mobile_api, "IS_MALAYSIA", False)
    monkeypatch.setattr(mobile_api, "_uploaded_materials", lambda *_: [
        {"provider": "local", "url": "fixture.mp4", "source_info": {"oneclick": True}}])
    monkeypatch.setattr(mobile_api, "_settings", lambda body, **_: {
        "voice_name": "en-US-GuyNeural", "voice_rate": body["voice_rate"],
    })
    body = {"mode": "verbatim", "title": "活动于2492年首演", "text": "这一场活动于佛历2492年11月15日首演。"}
    params = mobile_api._manual_params(body, "test-a", "")
    assert params.voice_rate == 1.05
    assert params.video_subject == "活动于1949年首演"
    assert "1949年11月15日" in params.news_manual_text
    assert mobile_api._manual_params({**body, "voice_rate": 1.14}, "test-a", "").voice_rate == 1.14


def test_short_first_draft_is_extended_by_the_review_and_is_not_written_twice(tmp_path, monkeypatch):
    detail = "曼谷音乐厅举行了一场演出，主办方介绍，这场演出使用了多件传统乐器，演出由三支乐团联合完成。"
    source = {"url": "https://thais.com/news-1/", "site": "泰国中文社", "title": "演出报道",
              "date": "2026-11-15", "text": detail}
    writes = []
    monkeypatch.setattr(mobile_oneclick.mobile_download, "_base", lambda: tmp_path)
    monkeypatch.setattr(mobile_oneclick, "probe",
                        lambda _: {"duration": 60, "width": 1080, "height": 1920, "has_audio": False})

    def write(payload):
        writes.append(payload["text"])
        return {"title": "曼谷演出", "script": "曼谷音乐厅举行了一场演出。", "chars": 13, "seconds": 3, "check": []}

    def review(draft, material, sources):
        assert sources == [source]
        return {**draft, "script": detail, "chars": len(detail)}

    result = mobile_oneclick._recognise(
        {"url": "https://www.tiktok.com/example", "owner": "test", "style": "standard"},
        fetch=lambda _: {"file_type": "mp4", "title": "曼谷演出", "description": detail},
        write=write, register=lambda *_: "a" * 32, research=lambda *_: [source], review=review)
    assert len(writes) == 1 and "补充报道" not in writes[0]
    assert result["script"] == detail


def test_oneclick_retries_writing_without_fetching_or_transcribing(tmp_path, monkeypatch):
    monkeypatch.setattr(mobile_oneclick.mobile_download, "_base", lambda: tmp_path)
    monkeypatch.setattr(mobile_oneclick, "probe", lambda _: {
        "duration": 24, "width": 1080, "height": 1920, "has_audio": True,
    })
    calls = []
    script = "曼谷音乐厅举行传统乐器演出，来自当地的三支乐团参与了演出。主办方表示，音乐会持续近两个小时。"

    def fetch(payload):
        calls.append("download")
        folder = tmp_path / payload["job_id"]
        folder.mkdir()
        (folder / "media.mp4").write_bytes(b"video")
        return {"file_type": "mp4", "title": "曼谷音乐厅举行演出"}

    def listen(path):
        calls.append("transcribe")
        return {"text": script, "language": "zh"}

    def write_failure(_):
        raise mobile_oneclick.tools.ToolError("写口播暂时没有响应")

    def write(_):
        return {"title": "曼谷传统乐器演出", "script": script, "chars": len(script), "seconds": 15, "check": []}

    payload = {"url": "https://www.tiktok.com/example", "owner": "employee-a", "style": "standard"}
    dependencies = {"fetch": fetch, "listen": listen, "research": lambda *_: [],
                    "review": lambda draft, *_: draft, "register": lambda *_: "a" * 32}
    with pytest.raises(mobile_oneclick.tools.ToolError, match="写口播暂时没有响应"):
        mobile_oneclick._recognise(payload, write=write_failure, **dependencies)
    result = mobile_oneclick._recognise(payload, write=write, **dependencies)
    assert result["script"] == script
    assert calls == ["download", "transcribe"]
    assert not any(path.is_dir() for path in tmp_path.iterdir())


@pytest.mark.parametrize("caption_only", [False, True])
def test_oneclick_repairs_vague_instagram_attribution(tmp_path, monkeypatch, caption_only):
    title = "诗丽吉王太后火葬亭举行九层白伞升顶仪式"
    caption = "11月25日，泰国国王和王后来到曼谷皇家田广场，出席诗丽吉王太后火葬亭的九层白伞升顶仪式。"
    bogus = "据泰国媒体报道，泰国国王和王后出席诗丽吉王太后火葬亭的九层白伞升顶仪式。"
    calls = []
    monkeypatch.setattr(mobile_oneclick.mobile_download, "_base", lambda: tmp_path)
    monkeypatch.setattr(mobile_oneclick, "probe", lambda _: {
        "duration": 37.5, "width": 1080, "height": 1920, "has_audio": False,
    })

    def fix(prompt, timeout):
        assert caption in prompt and bogus in prompt
        calls.append(timeout)
        return {"title": title, "script": caption}

    monkeypatch.setattr(mobile_oneclick, "_answer", fix)
    result = mobile_oneclick._recognise(
        {"url": "https://www.instagram.com/reel/example/", "owner": "test", "style": "standard",
         "caption_only": caption_only},
        fetch=lambda _: {"file_type": "mp4", "title": title, "description": caption},
        write=lambda _: {"title": title, "script": bogus, "chars": len(bogus), "seconds": 8, "check": []},
        review=lambda draft, *_: draft, register=lambda *_: "a" * 32, research=lambda *_: [],
    )
    assert len(calls) == 1
    assert result["script"] == caption
    assert result["duration"] == 37.5


@pytest.mark.parametrize("script", [
    "据泰国国家经济和社会发展委员会消息，仪式于11月25日举行。",
    "据泰国媒体《曼谷邮报》报道，仪式于11月25日举行。",
    "他认为泰国媒体报道不实。",
    "厦门举行非遗保护会议。主办方表示，后续安排仍在确认。",
])
def test_oneclick_keeps_existing_clear_attribution_without_calling_model(monkeypatch, script):
    def unexpected_call(*args, **kwargs):
        pytest.fail("A clear or unrelated source should not trigger another model call")

    monkeypatch.setattr(mobile_oneclick, "_answer", unexpected_call)
    draft = {"title": "白伞升顶仪式", "script": script}
    assert mobile_oneclick._fix_vague_attribution(draft, "", []) is draft


@pytest.mark.parametrize("caption_only", [False, True])
def test_thai_oneclick_rewrites_caption_jargon_and_preserves_real_attribution(tmp_path, monkeypatch, caption_only):
    title = "泰国公主在厦门出席非遗保护会议"
    facts = "泰国公主在厦门出席非遗保护会议。主办方表示，后续议程仍在确认。"
    draft = "原视频配文称，泰国公主在厦门出席非遗保护会议。据原视频配文，主办方表示，后续议程仍在确认。"
    monkeypatch.setattr(mobile_oneclick, "SITE_HOST", "thais.com")
    monkeypatch.setattr(mobile_oneclick.mobile_download, "_base", lambda: tmp_path)
    monkeypatch.setattr(mobile_oneclick, "probe", lambda _: {
        "duration": 24, "width": 1080, "height": 1920, "has_audio": False,
    })

    def rewrite(prompt, timeout):
        assert facts in prompt and draft in prompt
        assert "未经核实的说法不能改成确定事实" in prompt
        return {"title": title, "script": facts}

    monkeypatch.setattr(mobile_oneclick, "_answer", rewrite)
    result = mobile_oneclick._recognise(
        {"url": "https://www.instagram.com/reel/example/", "owner": "test", "style": "standard",
         "caption_only": caption_only},
        fetch=lambda _: {"file_type": "mp4", "title": title, "description": facts + "会议在厦门举行。"},
        write=lambda _: {"title": title, "script": draft, "chars": len(draft), "seconds": 14, "check": []},
        review=lambda candidate, *_: candidate, register=lambda *_: "a" * 32, research=lambda *_: [],
    )
    assert result["script"] == facts
    assert result["chars"] == len(facts)


def test_thai_oneclick_rejects_caption_jargon_when_rewrite_leaves_it_in(monkeypatch):
    monkeypatch.setattr(mobile_oneclick, "SITE_HOST", "thais.com")
    draft = {"title": "厦门非遗保护会议", "script": "据原视频配文，泰国公主在厦门出席非遗保护会议。"}
    monkeypatch.setattr(mobile_oneclick, "_answer", lambda *_args, **_kwargs: draft)
    with pytest.raises(mobile_oneclick.tools.ToolError, match="素材说明"):
        mobile_oneclick._fix_vague_attribution(draft, "泰国公主在厦门出席非遗保护会议。", [])


def test_oneclick_returns_an_actionable_error_if_vague_attribution_remains(monkeypatch):
    draft = {"title": "白伞升顶仪式", "script": "据泰国媒体报道，白伞升顶仪式在曼谷皇家田广场举行。"}
    monkeypatch.setattr(mobile_oneclick, "_answer", lambda *_args, **_kwargs: draft)
    with pytest.raises(mobile_oneclick.tools.ToolError, match="补充具体出处"):
        mobile_oneclick._fix_vague_attribution(draft, "白伞升顶仪式在曼谷皇家田广场举行。", [])
