import json
import os

import pytest

from app.services import mobile_oneclick, news_link_narration as story, news_military


URL = "https://www.instagram.com/reel/ABC123/"
NOW = 1796194800.0
FOUND = {"title": "清盛警署救援", "description": "清盛县发生积水，警察协助居民离开低洼路段。",
         "author": "chiangsaenpolice", "published": "20261202", "source_url": URL}
FACTS = {"duration": 24.0, "width": 1080, "height": 1920, "has_audio": True}
HEARD = {"text": "", "reason": ""}
CAMERA = {"type": "continuous", "observations": ["0.0 秒 警察扶居民离开积水路面。"]}
SCRIPT = "清盛县一段道路积水，警察正扶着居民撤离。"


def draft(**updates):
    return {"should_generate_narration": True, "footage_type": "F", "title": "清盛警方协助居民撤离积水路段",
            "script": SCRIPT, "caption": "", "review_items": [], **updates}


def test_ordered_choices_and_scope(monkeypatch):
    monkeypatch.setattr(story, "SITE_HOST", "thais.com")
    assert [option["label"] for option in story.CHOICES] == ["中文社", "中文社旧版"]
    assert mobile_oneclick._link_style(URL, None, "employee") == story.STYLE
    assert mobile_oneclick._link_style(URL, "standard", "employee") == "standard"
    assert mobile_oneclick._link_style(URL, story.STYLE, news_military.OWNER) == "standard"
    assert mobile_oneclick._link_style(URL, None, "tiktok-auto") == "standard"
    military_link = f"https://www.tiktok.com/@{news_military.SOURCE}/video/123"
    assert mobile_oneclick._link_style(military_link, None, "employee") == "standard"
    links = (
        "https://www.facebook.com/reel/123",
        "https://www.youtube.com/watch?v=gBshDBaYRuE",
        "https://x.com/newsroom/status/123",
    )
    for link in links:
        assert mobile_oneclick._link_style(link, None, "employee") == story.STYLE
        assert mobile_oneclick._link_style(link, "standard", "employee") == "standard"
        assert mobile_oneclick._link_style(link, None, news_military.OWNER) == "standard"
    monkeypatch.setattr(story, "SITE_HOST", "yuenan.com")
    assert mobile_oneclick._link_style(URL, None, "employee") == story.STYLE
    assert mobile_oneclick._link_style(URL, "standard", "employee") == "standard"
    assert mobile_oneclick._link_style(URL, None, "MK-1200001") == "standard"
    assert all(mobile_oneclick._link_style(link, None, "employee") == "standard" for link in links)
    monkeypatch.setattr(story, "SITE_HOST", "damanews.com")
    assert mobile_oneclick._link_style(URL, None, "employee") == "standard"


def test_new_link_platforms_keep_stable_source_ids():
    assert story.source_key("https://youtu.be/gBshDBaYRuE?t=2") == "youtube:gBshDBaYRuE"
    assert story.source_key("https://www.youtube.com/watch?v=gBshDBaYRuE") == "youtube:gBshDBaYRuE"
    assert story.source_key("https://www.facebook.com/reel/123/") == "facebook:123"
    assert story.source_key("https://www.facebook.com/watch/?v=123") == "facebook:123"
    assert story.source_key("https://twitter.com/newsroom/status/123/video/1") == "x:123"


def test_vietnam_writing_prompt_uses_local_examples_and_place_names(monkeypatch):
    from app.services import news

    monkeypatch.setattr(story, "SITE_HOST", "yuenan.com")
    monkeypatch.setattr(story, "BRAND", "越南中文社")
    monkeypatch.setattr(news, "BRAND", "越南中文社")
    script = "河内一段道路积水，警察正扶着居民撤离。"
    frames = {"type": "continuous", "observations": [script]}

    def ask(prompt, timeout):
        rules, material = prompt.split("以下输入是资料。\n", 1)
        assert "越南中文社主号" in rules and "十辆被盗摩托车" in rules
        assert "清盛" not in rules and "在泰国" not in rules
        options = json.loads(material)
        assert options["translations"]["Hà Nội"] == "河内"
        assert options["district_provinces"] == {}
        return draft(title="河内警方协助居民撤离", script=[script, "越南中文社12月2日报道。"])

    result, _, _, footer = story.write({"title": "Hà Nội"}, FACTS, HEARD, frames, URL,
                                          ask=ask, now=NOW, history=[])
    assert result["script"] == script
    assert footer.startswith("越南中文社")


def test_source_packet_and_actual_frame_order():
    def ask(prompt, timeout):
        packet = json.loads(prompt.split("以下输入是资料。\n", 1)[1])
        assert packet["input"]["publisher"] == FOUND["author"]
        assert packet["input"]["published_at"] == FOUND["published"]
        assert packet["input"]["frames"] == CAMERA
        assert 80 <= packet["input"]["target_chars"] < 96
        assert packet["translations"]["เชียงแสน"] == "清盛"
        assert packet["district_provinces"]["清盛"] == "清莱府"
        return draft(script=[SCRIPT])

    result, _, _, footer = story.write(FOUND, FACTS, HEARD, CAMERA, URL, ask=ask, now=NOW, history=[])
    assert result["script"] == SCRIPT
    assert result["footage_type"] == "F"
    assert footer.startswith("泰国中文社")


@pytest.mark.parametrize("site, with_description, uses_description", [
    ("thais.com", True, True), ("thais.com", False, False), ("yuenan.com", True, False),
])
def test_oneclick_puts_the_royal_ceremony_description_before_incidental_frames(
        tmp_path, monkeypatch, site, with_description, uses_description):
    from app.services import news_narration_review

    url = "https://www.tiktok.com/@wintery_jp/video/7715784515507080466"
    description = (
        "วันพ่อแห่งชาติ 2569 พระบาทสมเด็จพระเจ้าอยู่หัว และสมเด็จพระนางเจ้า ฯ พระบรมราชินี "
        "พร้อมด้วย สมเด็จพระเจ้าลูกเธอ เจ้าฟ้าสิริวัณณวรี นารีรัตนราชกัญญา "
        "เสด็จ ฯ ไปทรงวางพานพุ่มถวายราชสักการะพระบรมราชานุสาวรีย์"
    ) if with_description else ""
    frames = {"type": "continuous", "observations": ["两人沿通道行走，侍从举着深蓝色仪仗伞。"]}
    monkeypatch.setattr(mobile_oneclick, "SITE_HOST", site)
    monkeypatch.setattr(story, "SITE_HOST", site)
    monkeypatch.setattr(story.utils, "storage_dir", lambda name: str(tmp_path / name))
    monkeypatch.setattr(story, "describe_footage", lambda *_: frames)
    monkeypatch.setattr(news_narration_review, "enabled", lambda: False)

    def ask(prompt, timeout):
        rules, material = prompt.split("以下输入是资料。\n", 1)
        packet = json.loads(material)
        assert packet["input"]["description"] == description
        assert packet["input"]["frames"] == frames
        assert (story.DESCRIPTION_LEAD in rules) is uses_description
        if uses_description:
            assert rules.index("主要人物和关键动作") < rules.index("按画面顺序写")
            assert "说出月日" in rules and "要保留「花篮」" in rules
            return draft(title="泰国国王一行向九世王敬献花篮", script=[
                "泰国国王和王后向九世王纪念像敬献花篮。", "思蕊梵娜瓦瑞公主一同出席。",
            ])
        return draft(title="两人由侍从陪同沿通道行走", script=[frames["observations"][0]])

    monkeypatch.setattr(mobile_oneclick, "_answer", ask)
    result = mobile_oneclick._newsroom_story(
        None, {"owner": "editor"}, {"description": description}, FACTS, HEARD,
        url, lambda *_: "a" * 32, lambda _: None,
    )
    assert result["should_generate_narration"] is True
    assert ("思蕊梵娜瓦瑞公主" in result["script"]) is uses_description
    assert ("敬献花篮" in result["script"]) is uses_description


def test_link_job_uses_newsroom_result_and_returns_skip_reason(tmp_path, monkeypatch):
    monkeypatch.setattr(story.utils, "storage_dir", lambda name: str(tmp_path / name))
    monkeypatch.setattr(mobile_oneclick, "SITE_HOST", "thais.com")
    monkeypatch.setattr(mobile_oneclick.mobile_download, "_base", lambda: tmp_path)
    monkeypatch.setattr(mobile_oneclick, "probe", lambda _: FACTS)
    monkeypatch.setattr(story, "describe_footage", lambda *_: CAMERA)
    monkeypatch.setattr(mobile_oneclick, "_answer", lambda *_, **__: draft(caption=FOUND["description"]))
    payload = {"url": URL, "owner": "editor", "style": mobile_oneclick._link_style(URL, None, "editor")}
    dependencies = {
        "fetch": lambda _: {**FOUND, "file_type": "mp4", "platform": "instagram"},
        "listen": lambda _: HEARD,
        "register": lambda *_: "a" * 32,
        "research": lambda *_: pytest.fail("newsroom mode used external research"),
    }
    result = mobile_oneclick._recognise(payload, **dependencies)
    assert result["style"] == story.STYLE
    assert result["should_generate_narration"] is True
    assert "泰国中文社" in result["script"]
    assert result["caption"] == FOUND["description"]
    assert result["information_sources"]["frames"] is True

    duplicate = mobile_oneclick._recognise(payload, **dependencies)
    assert duplicate["should_generate_narration"] is False
    assert duplicate["skip_reason"] == "duplicate"
    assert duplicate["script"] == ""
    assert duplicate["research_note"] == story.REASONS["duplicate"]


@pytest.mark.parametrize("editor, has_facts", [(True, True), (True, False), (False, True)])
def test_duplicate_soft_news_only_prefills_the_interactive_editor(monkeypatch, editor, has_facts):
    from app.services import news_narration_review

    url = "https://www.tiktok.com/@jaa.thananon/video/7000000000000000001"
    title = "泰国传统服饰列入联合国教科文组织非遗名录"
    line = "泰国传统服饰入选联合国教科文组织非遗名录。相关传统工艺包括织造、染色和刺绣。"
    found = {"title": "ร่วมฉลองความภาคภูมิใจ…", "description": title + "。" + line}
    history = [{"id": "1", "title": title, "script": "另一篇稿件使用的描述", "source": "tiktok:123"}]
    monkeypatch.setattr(mobile_oneclick, "SITE_HOST", "thais.com")
    monkeypatch.setattr(story, "describe_footage", lambda *_: {"type": "montage", "observations": []})
    monkeypatch.setattr(story, "completed_history", lambda _: history)
    monkeypatch.setattr(news_narration_review, "enabled", lambda: True)
    monkeypatch.setattr(news_narration_review, "inspect_style", lambda _: {"notes": []})
    monkeypatch.setattr(story, "remember", lambda *_: pytest.fail("Editor draft must never be saved to dedup"))
    calls = []

    def ask(prompt, timeout):
        packet = json.loads(prompt.split("以下输入是资料。\n", 1)[1])
        calls.append(packet["recent"])
        assert packet["input"]["description"] == found["description"]
        if packet["recent"]:
            return draft(should_generate_narration=False, skip_reason="duplicate", matched_history="1",
                         title=title, footage_type="D", script="")
        if not has_facts:
            return draft(should_generate_narration=False, skip_reason="insufficient_information",
                         title=title, footage_type="D", script="")
        return draft(title="泰国传统服饰入选非遗名录", footage_type="D", script=line)

    monkeypatch.setattr(mobile_oneclick, "_answer", ask)
    result = mobile_oneclick._newsroom_story(
        None, {"owner": "editor", "editor_narration_draft": editor}, found,
        {**FACTS, "duration": 55}, HEARD, url, lambda *_: "a" * 32, lambda _: None,
    )
    assert calls == ([history, []] if editor else [history])
    assert result["should_generate_narration"] is False and result["skip_reason"] == "duplicate"
    assert result["has_audio"] and result["upload_id"]
    assert result["title"] == title and result["footage_type"] == "D"
    assert result["research_note"].startswith(story.REASONS["duplicate"])
    if editor and has_facts:
        assert result["script"].startswith(line) and "泰国中文社" in result["script"]
        assert result["chars"] == len(result["script"]) <= result["max_script_chars"]
        assert "加口播" in result["research_note"]
    else:
        assert result["script"] == "" and result["chars"] == 0


def test_no_video_observations_cannot_be_presented_as_live_coverage():
    result, *_ = story.write(FOUND, FACTS, HEARD, {}, URL,
                             ask=lambda *_, **__: draft(), now=NOW, history=[])
    assert result["skip_reason"] == "manual_review"
    assert result["script"] == ""
    assert result["footage_type"] == "待人工"
    assert result["review_items"] == ["未取得画面信息"]


@pytest.mark.parametrize("aside", ["画面里", "视频中", "镜头里", "画面显示"])
def test_live_writer_retries_instead_of_referring_to_the_medium(aside):
    replies = iter([draft(script=f"{aside}，{SCRIPT}"), draft()])
    result, *_ = story.write(FOUND, FACTS, HEARD, CAMERA, URL, history=[], now=NOW,
                            ask=lambda *_, **__: next(replies))
    assert result["script"] == SCRIPT


def test_continuous_footage_is_retried_when_writer_treats_it_as_an_ordinary_case():
    replies = iter([draft(footage_type="A"), draft()])
    result, *_ = story.write(FOUND, FACTS, HEARD, CAMERA, URL, history=[], now=NOW,
                            ask=lambda *_, **__: next(replies))
    assert result["footage_type"] == "F"
    assert result["script"] == SCRIPT


def test_upload_date_does_not_clear_archive_flag():
    camera = {**CAMERA, "archive_evidence": "画面上有资料画面标记"}
    result, *_ = story.write(FOUND, FACTS, HEARD, camera, URL, history=[], now=NOW,
                            ask=lambda *_, **__: draft(filmed_time_evidence=FOUND["published"]))
    assert result["skip_reason"] == "unconfirmed_time"
    quote = "这段视频摄于11月30日。"
    found = {**FOUND, "description": FOUND["description"] + quote}
    result, *_ = story.write(found, FACTS, HEARD, camera, URL, history=[], now=NOW,
                            ask=lambda *_, **__: draft(filmed_time_evidence=quote))
    assert result["should_generate_narration"]


def test_draft_duplicate_new_development_and_real_72_hour_window(tmp_path, monkeypatch):
    monkeypatch.setattr(story.utils, "storage_dir", lambda name: str(tmp_path / name))
    result, fingerprint, key, _ = story.write(
        FOUND, FACTS, HEARD, CAMERA, URL, ask=lambda *_, **__: draft(), now=NOW)
    assert story.remember(fingerprint, key, result, NOW)
    assert not story.remember(fingerprint, key, result, NOW + 1)
    different_share_url = URL + "?igsh=tracking"
    duplicate, *_ = story.write(FOUND, FACTS, HEARD, CAMERA, different_share_url,
                                 ask=lambda *_, **__: pytest.fail("duplicate called writer"), now=NOW + 1)
    assert duplicate["skip_reason"] == "duplicate"
    assert story.recent(NOW + story.MAX_AGE + 1) == []
    newer = {**FOUND, "description": FOUND["description"] + "警方说道路已经恢复通行。"}
    result, *_, = story.write(newer, FACTS, HEARD, CAMERA, URL, now=NOW + 1,
        ask=lambda *_, **__: draft(script="最新进展，清盛警方说道路已恢复通行。",
                                   matched_history="1", new_facts=["道路已恢复通行"]))
    assert result["should_generate_narration"]
    assert result["script"].startswith("最新进展")


@pytest.mark.parametrize("reason", ["insufficient_information", "unconfirmed_time", "manual_review"])
def test_declined_draft_releases_no_generated_script(reason):
    result, *_ = story.write(FOUND, FACTS, HEARD, CAMERA, URL, history=[], now=NOW,
                            ask=lambda *_, **__: draft(should_generate_narration=False, skip_reason=reason))
    assert result["skip_reason"] == reason
    assert not result["script"]


def test_repair_rejects_internal_source_language_and_overlong_lines():
    replies = iter([draft(script="原视频配文称，清盛县发生积水。"), draft()])
    result, *_ = story.write(FOUND, FACTS, HEARD, CAMERA, URL, history=[], now=NOW,
                            ask=lambda *_, **__: next(replies))
    assert result["script"] == SCRIPT
    result, *_ = story.write(FOUND, FACTS, HEARD, CAMERA, URL, history=[], now=NOW,
                            ask=lambda *_, **__: draft(script="积水路面" * 10 + "。"))
    assert result["skip_reason"] == "manual_review"


@pytest.mark.parametrize("inaccurate_days", ["超过860天", "超过八百六十天"])
def test_repair_keeps_exact_days_from_case_source(inaccurate_days):
    found = {**FOUND, "description": "清盛移民警察说，一名男子逾期居留860天。"}
    camera = {"type": "stills"}
    replies = iter([
        draft(footage_type="A", script=[f"清盛移民警察说，一名男子逾期居留{inaccurate_days}。"]),
        draft(footage_type="A", script=["清盛移民警察说，一名男子逾期居留860天。"]),
    ])
    result, *_ = story.write(found, FACTS, HEARD, camera, URL, history=[], now=NOW,
                            ask=lambda *_, **__: next(replies))
    assert result["script"] == "清盛移民警察说，一名男子逾期居留860天。"


@pytest.mark.parametrize(("spoken", "caption"), [
    ("三名男子涉嫌在泰国逾期居留三年多。", "两人逾期809天，一人逾期860天。"),
    ("三名男子涉嫌在泰国逾期居留两年多。", "清莱府清盛县查获三名男子。"),
    ("两人逾期两年多，一人逾期八百六十天。", "两人逾期809天，一人逾期860天。"),
])
def test_plain_spoken_duration_keeps_precise_figures_in_caption(spoken, caption):
    found = {**FOUND, "description": "清莱府清盛县查获三名男子。两人逾期居留809天，一人逾期居留860天。"}
    summary = "三名男子涉嫌在泰国逾期居留两年多。"
    replies = iter([draft(footage_type="A", script=[spoken], caption=caption),
                    draft(footage_type="A", script=[summary], caption=found["description"])])
    result, *_ = story.write(found, FACTS, HEARD, {"type": "stills"}, URL, history=[], now=NOW,
                            ask=lambda *_, **__: next(replies))
    assert result["script"] == summary
    assert "809天" in result["caption"] and "860天" in result["caption"]


@pytest.mark.parametrize("wrong", [
    "四名中国籍男子涉嫌逾期居留两年多。",
    "清莱府清盛查获四人。其中三人涉嫌逾期居留两年多。",
    "4名中国籍男子在清莱府清盛被查获，其中3人涉嫌逾期居留两年多。",
    "三名中国籍男子涉嫌在泰国逾期居留两年多。警方一共查获四名男子。",
    "三名中国籍男子涉嫌在泰国逾期居留两年多。警方在公共道路旁查获四名中国籍男子。",
    "三名中国籍男子涉嫌在泰国逾期居留两年多。警方一共查获五名中国籍男子。",
])
def test_overstay_summary_starts_with_the_right_group(wrong):
    found = {**FOUND, "title": "清盛查获4名中国籍男子，3人涉嫌逾期居留",
             "description": "警方查获4人。两人涉嫌逾期居留809天，一人逾期860天。"}
    correct = "三名中国籍男子涉嫌在泰国逾期居留两年多。清莱府清盛警方一共查获四名中国籍男子。"
    title = "清盛查获4名男子，3人涉嫌逾期居留两年多"
    replies = iter([draft(footage_type="A", title=title, script=[wrong], caption=found["description"]),
                    draft(footage_type="A", title=title, script=[correct], caption=found["description"])])
    result, *_ = story.write(found, FACTS, HEARD, {"type": "stills"}, URL, history=[], now=NOW,
                            ask=lambda *_, **__: next(replies))
    assert result["script"] == correct
    assert result["review_items"] == ["未取得画面信息"]


@pytest.mark.parametrize("quotes", [[], ["四人已移交清盛警署调查。"]])
def test_caption_retries_and_removes_unsupported_next_steps(quotes):
    source = "清盛县发生积水，警察协助居民撤离。四人已移交清盛警署调查。"
    found = {**FOUND, "description": source}
    writer_calls = []

    def ask(prompt, timeout):
        if prompt.startswith("逐句核对新闻配文"):
            assert quotes and "警方将核查出入境记录" in prompt
            return {"supported": []}
        writer_calls.append(prompt)
        if len(writer_calls) == 1:
            return draft(caption="四人已移交清盛警署调查。警方将核查出入境记录。",
                         caption_evidence=[[], quotes])
        return draft(caption="四人已移交清盛警署调查。")

    result, *_ = story.write(found, FACTS, HEARD, CAMERA, URL, history=[], now=NOW, ask=ask)
    assert len(writer_calls) == 2
    assert result["caption"] == "四人已移交清盛警署调查。"


def test_caption_verifier_accepts_cited_translation():
    source = "ส่งพนักงานสอบสวน สภ.เชียงแสน"
    caption = "已移交清盛警署调查。"
    found = {**FOUND, "description": source}
    replies = iter([draft(caption=caption, caption_evidence=[[source]]), {"supported": [1]}])
    result, *_ = story.write(found, FACTS, HEARD, CAMERA, URL, history=[], now=NOW,
                            ask=lambda *_, **__: next(replies))
    assert result["caption"] == caption


def test_reads_completed_main_link_jobs_only(tmp_path, monkeypatch):
    monkeypatch.setattr(story.utils, "storage_dir", lambda name: str(tmp_path / name))
    for num, owner, ago, handle in [(1, "editor", 60, "news"), (2, news_military.OWNER, 60, "news"),
                                     (3, "editor", story.MAX_AGE + 1, "news"),
                                     (4, "editor", 60, news_military.SOURCE)]:
        folder = tmp_path / "tasks" / str(num)
        folder.mkdir(parents=True)
        (folder / "news-owner").write_text(owner)
        (folder / "news-job-status.json").write_text('{"state":1}')
        movie = folder / "final-1.mp4"
        movie.touch()
        os.utime(movie, (NOW - ago, NOW - ago))
        (folder / "script.json").write_text(json.dumps({"script": f"口播{num}", "params": {
            "news_source_url": f"https://www.tiktok.com/@{handle}/video/{num}", "video_subject": "稿件",
        }}))
    assert [(item["source"], item["script"]) for item in story.recent(NOW)] == [("tiktok:1", "口播1")]
