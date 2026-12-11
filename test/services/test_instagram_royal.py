import json
import sqlite3

import pytest

from app.models import const
from app.services import instagram_royal as royal, mobile_works, news_subtitle_render, tiktok_autoworks


def test_only_profile_reels_are_discovered_and_old_posts_only_seed_once(tmp_path, monkeypatch):
    monkeypatch.setattr(royal, "_root", lambda: tmp_path)
    links = [royal.PROFILE + "reel/DgrD22dN5_l/?tracking=1", royal.PROFILE + "reel/Dgm9LAQT6GV/",
             royal.PROFILE + "p/DgpsupeE9Y1/", "https://www.instagram.com/other/reel/DgmuXEKTzqj/",
             "http://www.instagram.com/siri_918fanclub/reel/DgmuXEKTzqj/", royal.PROFILE + "reel/DgrD22dN5_l/"]
    assert royal.visible_reels(links) == ["DgrD22dN5_l", "Dgm9LAQT6GV"]
    royal._ingest(royal.visible_reels(links), 100)
    royal._ingest(["DgmuXEKTzqj", "DgrD22dN5_l", "Dgm9LAQT6GV"], 200)
    with royal._db() as db:
        assert dict(db.execute("SELECT code,state FROM reels")) == {
            "DgrD22dN5_l": "queued", "Dgm9LAQT6GV": "seen", "DgmuXEKTzqj": "queued",
        }


def test_princess_scan_keeps_existing_royal_queue_and_deduplicates_cross_posts(tmp_path, monkeypatch):
    monkeypatch.setattr(royal, "_root", lambda: tmp_path)
    with sqlite3.connect(tmp_path / "queue.sqlite3") as legacy:
        legacy.executescript("""
            CREATE TABLE scan (id INTEGER PRIMARY KEY, scanned REAL, initialized INTEGER, error TEXT);
            CREATE TABLE reels (code TEXT PRIMARY KEY, discovered REAL, state TEXT, tries INTEGER DEFAULT 0,
                next_attempt REAL DEFAULT 0, task TEXT, draft TEXT, error TEXT);
            INSERT INTO scan VALUES(1, 100, 1, NULL);
            INSERT INTO reels(code,discovered,state,tries) VALUES('DgrD22dN5_l', 100, 'in_works', 1);
        """)
    profile = f"https://www.instagram.com/{royal.PRINCESS_HANDLE}/"
    links = [profile + "reel/Dgr_1234567/", royal.PROFILE + "reel/Dgm9LAQT6GV/",
             profile + "p/DgpeFQjzRoH/", profile + "reel/DgrD22dN5_l/"]
    assert royal.visible_reels(links, royal.PRINCESS_HANDLE) == ["Dgr_1234567", "DgrD22dN5_l"]

    royal._ingest(["Dgr_1234567", "DgrD22dN5_l", "DgpeFQjzRoH"], 200, royal.PRINCESS_HANDLE)
    with royal._db() as db:
        scans = {row["handle"]: row["scanned"] for row in db.execute("SELECT * FROM workflow_scan")}
        rows = {row["code"]: (row["handle"], row["state"]) for row in db.execute("SELECT * FROM reels")}
    assert scans == {royal.HANDLE: 100, royal.PRINCESS_HANDLE: 200}
    assert rows == {"DgrD22dN5_l": (royal.HANDLE, "in_works"),
                    "Dgr_1234567": (royal.PRINCESS_HANDLE, "queued"),
                    "DgpeFQjzRoH": (royal.PRINCESS_HANDLE, "seen")}

    monkeypatch.setattr(royal, "_prepare", lambda url: {"url": url})

    def render(job, owner):
        assert job["url"] == profile + "reel/Dgr_1234567/"
        assert job["handle"] == royal.PRINCESS_HANDLE and owner == royal.OWNER
        return True

    monkeypatch.setattr(tiktok_autoworks.AutoWorks, "_render_and_push", render)
    royal._advance(201)
    with royal._db() as db:
        assert db.execute("SELECT state FROM reels WHERE code='Dgr_1234567'").fetchone()[0] == "in_works"


@pytest.mark.parametrize("dimensions,expected", [((1920, 1080), "newsroom"), ((1080, 1920), "fullscreen")])
@pytest.mark.parametrize("has_audio", [True, False])
def test_preparation_uses_checked_newsroom_narration_and_keeps_original_cues(
    tmp_path, monkeypatch, dimensions, expected, has_audio,
):
    from app.services import mobile_download, mobile_oneclick, news_narration_review, news_tiktok_visual_screen

    monkeypatch.setattr(mobile_download, "_base", lambda: tmp_path)

    def fetch(payload):
        folder = tmp_path / payload["job_id"]
        folder.mkdir()
        (folder / "media.mp4").write_bytes(b"video")
        return {"platform": "Instagram", "file_type": "mp4", "description": "有依据的王室活动配文"}

    monkeypatch.setattr(mobile_download, "_fetch", fetch)
    width, height = dimensions
    monkeypatch.setattr(mobile_oneclick, "probe", lambda _: {
        "width": width, "height": height, "has_audio": has_audio, "duration": 24,
    })

    def screen(path, facts, owner, *, description, platform):
        assert path.is_file() and owner == royal.OWNER and platform == "Instagram"
        assert description == "有依据的王室活动配文"
        return {"upload_ids": ["material"], "title": "画面标题", "mode": "source",
                "layout": mobile_oneclick.pick_layout(facts["width"], facts["height"]),
                "caption_title": "王室活动中文标题", "review_narration": "来自原帖内容的中文口播",
                "caption": description}

    monkeypatch.setattr(news_tiktok_visual_screen, "prepare", screen)

    def audit(packet, **_):
        assert packet["original_thai"] == "有依据的王室活动配文"
        assert bool(packet["spoken_thai"]) == has_audio
        assert packet["target_seconds"] == (14 if has_audio else 20)
        assert "title" not in packet and "script" not in packet
        return {"verified": True, "title": "王室活动中文标题", "script": "来自原帖内容的中文口播"}

    cues = [{"clip": 0, "start": 1, "end": 3, "text": "开头原话"},
            {"clip": 0, "start": 21, "end": 23.8, "text": "最后一句原话", "original": "ท้ายคลิป"}]

    def transcribe(path, duration):
        assert has_audio and path.is_file() and duration == 24
        return cues

    monkeypatch.setattr(news_narration_review, "answer", audit)
    monkeypatch.setattr(royal, "_source_cues", transcribe)
    draft = royal._prepare(royal.PROFILE + "reel/DgrD22dN5_l/")
    assert draft["layout"] == expected and draft["title"] == "王室活动中文标题"
    assert draft["mode"] == "verbatim" and draft["text"] == "来自原帖内容的中文口播"
    assert draft["needs_audio"]
    assert not list(tmp_path.iterdir())
    if has_audio:
        assert draft["subtitle_cues"] == cues and draft["original_duration"] == 24
        monkeypatch.setattr(news_narration_review, "answer", lambda *_args, **_kwargs: {"verified": False})
        fallback = royal._prepare(royal.PROFILE + "reel/DgrD22dN5_l/")
        assert fallback["mode"] == "source" and fallback["subtitle_cues"] == cues and fallback["title"] == "画面标题"


def test_royal_narration_uses_enough_verified_detail_without_filling_the_original_audio(monkeypatch):
    from app.services import news_narration_review

    script = "泰国王室举行仪式。" * 19

    def audit(packet, **_):
        assert packet["target_seconds"] == 33
        assert 150 <= packet["suggested_chars"] <= packet["limit"] <= 200
        return {"verified": True, "title": "王室仪式", "script": script}

    monkeypatch.setattr(news_narration_review, "answer", audit)
    copy = royal._check_copy({"title": "仪式", "subtitle_cues": [{"original": "พระราชพิธี"}]}, 54.65)
    assert copy["text"] == script


@pytest.mark.parametrize("field", ["title", "script"])
def test_royal_narration_rejects_turning_a_performance_into_watching_the_final(monkeypatch, field):
    from app.services import news_narration_review

    draft = {
        "title": "民乐表演",
        "caption": "ทรงทอดพระเนตรการแสดงวงดนตรีพื้นบ้านโปงลาง และให้กำลังใจเด็กๆ ที่เข้ารอบชิงชนะเลิศ",
    }
    copy = {"verified": True, "title": "公主观看蓬朗民乐表演", "script": "公主观看蓬朗民乐表演，并为选手打气。"}
    copy[field] = "公主观看了首届蓬朗民间乐队比赛决赛。"

    def audit(packet, **_):
        assert packet["confirmed_performance_only"] is True
        return copy

    monkeypatch.setattr(news_narration_review, "answer", audit)
    checked = royal._check_copy(draft, 105)
    if field == "script":
        assert checked is None
    else:
        assert checked["title"] == "公主观看表演。"


def test_royal_narration_drops_verification_notes_but_keeps_reported_facts(monkeypatch):
    from app.services import news_narration_review

    monkeypatch.setattr(news_narration_review, "answer", lambda *_args, **_kw: {
        "verified": True,
        "title": "公主观看民乐表演",
        "script": "公主离场前观看了民乐表演。 据资料，比赛结果如下：孔敬大学获公开组冠军。以上为可核实的赛事与观演信息。",
    })
    checked = royal._check_copy({"title": "民乐表演", "caption": "ทรงทอดพระเนตรการแสดง"}, 105)
    assert checked["text"] == "公主离场前观看了民乐表演。孔敬大学获公开组冠军。"


def test_narration_then_original_subtitles_switch_at_real_audio_end(monkeypatch, tmp_path):
    from app.models.schema import VideoParams
    from app.services import task, voice
    from contextlib import nullcontext
    from types import SimpleNamespace

    subtitles = tmp_path / "subtitle.srt"
    subtitles.write_text("1\n00:00:00,100 --> 00:00:06,630\n中文社口播\n", encoding="utf-8")
    monkeypatch.setattr(task, "generate_audio", lambda *_args: ("narration.mp3", 7, None))
    monkeypatch.setattr(task, "generate_subtitle", lambda *_args: subtitles)
    monkeypatch.setattr(voice, "get_audio_duration", lambda _: 6.63)
    monkeypatch.setattr(news_subtitle_render, "VideoFileClip", lambda *_args, **_kw: nullcontext(
        SimpleNamespace(duration=26),
    ))
    params = VideoParams(video_subject="王室", news_manual_text="口播", news_source_trim_start=2)
    original = [{"start": 0, "end": 7, "text": "口播期间的原话"},
                {"start": 8, "end": 10, "text": "原话接上"},
                {"start": 20, "end": 25.8, "text": "片尾原话"}]
    mix, cues = news_subtitle_render._narration_and_captions("royal", params, "source.mp4", original)
    assert mix[0:2] == ("narration.mp3", 6.63)
    assert [row["text"] for row in cues] == ["中文社口播", "原话接上", "片尾原话"]
    assert cues[0]["end"] == cues[1]["start"] == pytest.approx(8.63)
    assert cues[-1]["end"] == 25.8
    news_subtitle_render._save_narrated_captions(subtitles, cues, 2)
    assert "00:00:00,100 --> 00:00:06,630" in subtitles.read_text(encoding="utf-8")
    assert "00:00:06,630 --> 00:00:08,000" in subtitles.read_text(encoding="utf-8")


def test_source_cues_keep_the_whole_timeline_through_multiple_recognition_parts(monkeypatch, tmp_path):
    from app.services import mobile_subtitles, speech_to_text

    source = tmp_path / "reel.mp4"
    reads = []

    def extract(path, track, *, start_seconds, duration_seconds):
        assert path == source
        reads.append((start_seconds, duration_seconds))
        track.write_bytes(b"sample")
        return True

    def recognize(track, *, word_timestamps, timeout):
        assert track.exists() and word_timestamps and timeout == 90
        if len(reads) == 1:
            return {"words": [{"type": "word", "start": .2, "end": 1.5, "text": "开头"}]}
        return {"words": [{"type": "word", "start": .05, "end": .25, "text": "上段重复"},
                          {"type": "word", "start": 59.7, "end": 60.1, "text": "最后一句"}]}

    def translate(cues, *, guidance):
        assert "金册匣" in guidance
        assert [cue["original"] for cue in cues] == ["开头", "最后一句"]
        assert cues[0]["start"] == .2 and cues[-1]["end"] == pytest.approx(119.75)
        cues[0]["text"] = "佛历2569年"
        cues[-1]["text"] = "最后一句"

    monkeypatch.setattr(speech_to_text, "extract_audio", extract)
    monkeypatch.setattr(speech_to_text, "transcribe", recognize)
    monkeypatch.setattr(mobile_subtitles, "_translated", translate)
    assert [cue["text"] for cue in royal._source_cues(source, 120)] == ["2026年", "最后一句"]
    assert len(reads) == 2


def test_successful_recognition_with_no_dialogue_keeps_audio_without_fake_cues(monkeypatch, tmp_path):
    from app.services import speech_to_text

    monkeypatch.setattr(speech_to_text, "extract_audio", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(speech_to_text, "transcribe", lambda *_args, **_kwargs: {"text": "", "words": []})
    assert royal._source_cues(tmp_path / "reel.mp4", 24) == []


def test_source_cues_retry_incomplete_recognition_or_translation(monkeypatch, tmp_path):
    from app.services import mobile_editor_tools, mobile_subtitles, speech_to_text

    source = tmp_path / "reel.mp4"
    monkeypatch.setattr(speech_to_text, "extract_audio", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(speech_to_text, "transcribe", lambda *_args, **_kwargs: {"reason": "识别暂时失败"})
    with pytest.raises(mobile_editor_tools.ToolError, match="识别"):
        royal._source_cues(source, 24)

    words = [{"type": "word", "start": .2, "end": 2, "text": "有原话"}]
    monkeypatch.setattr(speech_to_text, "transcribe", lambda *_args, **_kwargs: {"words": words})
    monkeypatch.setattr(mobile_subtitles, "_translated", lambda *_args, **_kwargs: None)
    with pytest.raises(mobile_editor_tools.ToolError, match="翻译"):
        royal._source_cues(source, 24)


def test_instagram_job_sends_captions_with_the_verified_narration(monkeypatch, tmp_path):
    from app.models.schema import VideoParams
    from app.services import mobile_api, news_jobs

    cues = [{"clip": 0, "start": 18, "end": 24, "text": "片尾原话"}]
    draft = {"title": "王室活动", "text": "已经核实的中文社口播。", "mode": "verbatim",
             "layout": "fullscreen", "frame_fit": "contain", "original_duration": 24, "subtitle_cues": cues}
    monkeypatch.setattr(mobile_api, "_task_folder", lambda _: tmp_path)
    monkeypatch.setattr(mobile_api, "_manual_params", lambda body, *_args, **_kw: VideoParams(
        video_subject=body["title"], news_manual_upload=True, news_manual_text=body["text"], news_source_trim_start=0,
    ))
    queued = []
    monkeypatch.setattr(news_jobs, "submit_generation", lambda *args, **kwargs: queued.append((args, kwargs)))
    job = {"handle": royal.HANDLE, "task_id": tmp_path.name, "url": royal.PROFILE + "reel/DgrD22dN5_l/",
           "platform": "instagram", "draft": json.dumps(draft)}
    assert tiktok_autoworks.AutoWorks._render_and_push(job, royal.OWNER) is False
    [(args, kwargs)] = queued
    params = args[1]
    assert kwargs["automatic"] and params.news_subtitle_only and params.subtitle_enabled
    assert params.news_manual_text == draft["text"] and params.news_subtitle_cues == cues
    assert params.news_subtitle_layout == "fullscreen" and params.news_subtitle_frame_fit == "contain"


@pytest.mark.parametrize("handle,tag", [(royal.HANDLE, royal.TAG), (royal.PRINCESS_HANDLE, "公主工作流")])
def test_completed_instagram_reel_only_pushes_after_successful_check(tmp_path, monkeypatch, handle, tag):
    from app.services import material_upload, mobile_api, news_jobs

    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    (tmp_path / "news-job-request.json").write_text("{}")
    (tmp_path / "news-owner").write_text(royal.OWNER)
    (tmp_path / "final-1.mp4").write_bytes(b"finished video")
    monkeypatch.setattr(mobile_api, "_task_folder", lambda _: tmp_path)
    monkeypatch.setattr(news_jobs, "get_status", lambda _: {"state": const.TASK_STATE_COMPLETE})
    monkeypatch.setattr(material_upload, "mobile_video_metadata",
                        lambda _: {"width": 1080, "height": 1920, "duration": 24})
    monkeypatch.setattr(mobile_works, "enqueue", lambda _: pytest.fail("Pending Instagram review must stay manual"))
    url = f"https://www.instagram.com/{handle}/reel/DgrD22dN5_l/"
    job = {"handle": handle, "task_id": tmp_path.name, "url": url, "platform": "instagram",
           "draft": json.dumps({"title": "王室活动标题", "mode": "source", "layout": "newsroom"})}

    def fail(*_):
        raise ValueError("bad render")

    monkeypatch.setattr(royal, "check_render", fail)
    with pytest.raises(ValueError, match="bad render"):
        tiktok_autoworks.AutoWorks._render_and_push(job, royal.OWNER)
    assert not mobile_works.pushed(tmp_path)

    monkeypatch.setattr(royal, "check_render", lambda *_: None)
    assert tiktok_autoworks.AutoWorks._render_and_push(job, royal.OWNER) is True
    record = mobile_works._read(tmp_path / mobile_works.WORK)
    assert record["review"]["state"] == "look" and record["source_url"] == url
    assert record["tag"] == tag and record["pushed"] and not record.get("shares")
    assert mobile_works.is_work(tmp_path)
