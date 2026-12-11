from types import SimpleNamespace

import pytest
from PIL import Image

from app.services import news_deep, news_original_video, news_reviewed_visuals


def footage(source, start, end, weight=20, **metadata):
    return {"kind": "video", "verified_footage": True, "file": source, "start": start,
            "end": end, "weight": weight, **metadata}


def test_verified_intervals_at_exact_threshold_exclude_duplicates_and_ai():
    clips = [
        footage("source-a", 0, 25, footage_source="same"),
        footage("different-cache-file", 15, 30, footage_source="same"),
        footage("source-b", 0, 10),
        footage("generated", 0, 60, ai_illustration=True),
        {"kind": "image", "weight": 60},
    ]
    assert news_deep.verified_footage_seconds(clips) == 40
    news_deep.require_verified_footage(clips, "实拍共")
    clips[2]["end"] = 9.99
    with pytest.raises(news_deep.DeepResearchError, match="还缺0.01秒"):
        news_deep.require_verified_footage(clips, "实拍共")


def test_final_timeline_counts_only_verified_motion_within_narration():
    assets = [
        footage("a", 0, 30),
        footage("b", 0, 40),
        footage("generated", 0, 10, ai_illustration=True),
        {"kind": "image", "weight": 30},
    ]
    readers = {0: SimpleNamespace(duration=30), 1: SimpleNamespace(duration=24),
               2: SimpleNamespace(duration=10)}
    short = news_reviewed_visuals.build_deep_schedule(assets, 70)
    actual = news_reviewed_visuals.scheduled_footage(assets, short, readers, 70)
    assert news_deep.verified_footage_seconds(actual) == pytest.approx(2 * 70 * 20 / 90)
    long = news_reviewed_visuals.build_deep_schedule(assets, 90)
    actual = news_reviewed_visuals.scheduled_footage(assets, long, readers, 90)
    news_deep.require_verified_footage(actual, "实拍共")


def test_thai_depth_uses_original_download_and_stops_with_zero_footage(monkeypatch, tmp_path):
    order = []
    monkeypatch.setattr(news_deep, "SITE_HOST", "thais.com")
    monkeypatch.setattr(news_deep.utils, "storage_dir", lambda *a, **kw: str(tmp_path))

    def candidates(name):
        order.append(name)
        if name != "editor":
            yield {"url": f"https://example.com/{name}", "title": name, "id": name, "channel": name}

    def skip(url, _destination, _timeout):
        order.append(url.rsplit("/", 1)[1])
        raise ValueError("unavailable")

    monkeypatch.setattr(news_deep, "_reference_video_candidates", lambda record: candidates("editor"))
    monkeypatch.setattr(news_original_video, "download", skip)
    monkeypatch.setattr(news_deep, "_ytdlp", lambda *_: pytest.fail("Only the approved original can be downloaded"))
    record = {"article": {"title": "事件"}, "kind": "deep",
              "production_leads": [{"kind": "video", "url": "https://youtu.be/abcdefghijk",
                                    "original_video_urls": ["https://thais.com/wp-content/uploads/clip.mp4"],
                                    "title": "素材", "source": "新闻台"}]}
    with pytest.raises(news_deep.DeepResearchError, match="共0秒，还缺40秒"):
        news_deep._step_videos(record, lambda _: None)
    assert order == ["editor", "clip.mp4"]
    order.clear()
    result, _ = news_deep._step_videos({**record, "kind": "brief"}, lambda _: None)
    assert result == {"videos": []}
    assert order == ["editor", "clip.mp4"]


def test_deep_mix_targets_eighty_percent_using_only_available_original_motion():
    assets = [footage("a", 0, 58, article_original_footage=True), {"kind": "image", "weight": 40},
              footage("b", 0, 46, article_original_footage=True)]
    for duration, expected in [(120, 96), (150, 104)]:
        schedule = news_reviewed_visuals.build_deep_schedule(assets, duration)
        assert sum(row["seconds"] for row in schedule if row["kind"] == "video") == pytest.approx(expected)
        assert sum(row["seconds"] for row in schedule) == pytest.approx(duration)


def test_photo_only_deep_render_stops_before_writing_video(monkeypatch, tmp_path):
    poster = tmp_path / "still.jpg"
    Image.new("RGB", (1080, 1920)).save(poster)
    monkeypatch.setattr(news_reviewed_visuals.utils, "storage_dir", lambda *a, **kw: str(tmp_path))
    monkeypatch.setattr(news_reviewed_visuals.utils, "task_dir", lambda *a, **kw: str(tmp_path))
    materials = [SimpleNamespace(url=str(poster), source_info={"deep_asset": True, "kind": "image"})]
    with pytest.raises(news_deep.DeepResearchError, match="还缺40秒"):
        news_reviewed_visuals.render_deep_visuals(
            "deep-job", materials, 136, require_real_footage=True,
        )
    assert not list(tmp_path.glob("*.mp4"))


def test_youtube_search_prefers_short_local_headline_keywords(monkeypatch):
    monkeypatch.setattr(news_deep, "SITE_HOST", "thais.com")
    monkeypatch.setattr(news_deep.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(news_deep.llm, "_generate_response", lambda **kw:
                        '{"queries":["คดีตึก สตง. ถล่ม ปลดอัยการดาว","คำสั่ง ถอดอัยการดาว"]}')
    searches = []

    def search(arguments, timeout):
        searches.append(arguments[-1])
        return ""

    monkeypatch.setattr(news_deep, "_ytdlp", search)
    record = {"kind": "deep", "article": {"title": "检察官退出审计署大楼案"},
              "social_queries": ["สุภาภรณ์ นิปวณิชย์ คดีตึก สตง."]}
    assert news_deep._automatic_video_candidates(record, lambda _: None) == []
    assert searches == ["ytsearch10:คดีตึก สตง. ถล่ม ปลดอัยการดาว",
                        "ytsearch10:คำสั่ง ถอดอัยการดาว",
                        "ytsearch10:สุภาภรณ์ นิปวณิชย์ คดีตึก สตง."]


def test_deep_youtube_download_accepts_video_without_audio(monkeypatch, tmp_path):
    target = tmp_path / "source.mp4"
    url = "https://www.youtube.com/watch?v=qARGHCc4kOY"

    def download(arguments, timeout):
        assert arguments[arguments.index("-f") + 1].startswith("bv[")
        assert "--max-filesize" in arguments
        assert arguments[-1] == url
        target.touch()

    monkeypatch.setattr(news_deep, "_ytdlp", download)
    news_deep._download_youtube_footage(url, target, 265)
    assert target.is_file()


@pytest.mark.parametrize("current_event", [False, True])
def test_deep_footage_requires_current_event(monkeypatch, tmp_path, current_event):
    import moviepy
    import numpy as np

    class Clip:
        duration = 46

        def __init__(self, path, audio):
            assert audio is False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def get_frame(self, moment):
            return np.zeros((2, 2, 3), dtype=np.uint8)

    video = tmp_path / "upload.mp4"
    video.touch()
    record = {"article": {"title": "检察官换将"}, "kind": "deep", "context": "trial",
              "reference_file": str(video)}
    monkeypatch.setattr(moviepy, "VideoFileClip", Clip)
    monkeypatch.setattr(news_deep, "SITE_HOST", "thais.com")
    monkeypatch.setattr(news_deep.utils, "storage_dir", lambda *a, **kw: str(tmp_path))
    monkeypatch.setattr(news_deep, "_automatic_video_candidates", lambda *_: [])
    monkeypatch.setattr(news_deep, "_vision_json", lambda *_a, **_kw:
                        {"usable": True, "current_event": current_event, "start": 0, "end": 42})
    if current_event:
        result, _ = news_deep._step_videos(record, lambda _: None)
        assert news_deep.verified_footage_seconds(result["videos"]) == 42
    else:
        with pytest.raises(news_deep.DeepResearchError, match="共0秒"):
            news_deep._step_videos(record, lambda _: None)
