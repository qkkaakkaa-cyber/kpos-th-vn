import base64
import json
import time
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
from moviepy import ColorClip, VideoClip, VideoFileClip
from PIL import Image

from app.models.schema import MaterialInfo
from app.services import news, news_deep, news_deep_illustration as illustration
from app.services import news_reviewed_visuals as visuals


@pytest.mark.parametrize("host", ["thais.com", "yuenan.com", "damanews.com"])
def test_news_sites_read_actual_query_from_wrapped_social_links(host):
    target = "https://www.tiktok.com/search?q=Kuala+Lumpur+banjir"
    encoded = base64.urlsafe_b64encode(target.encode()).decode().rstrip("=")
    html = (f'<a href="/?tn_out=link&amp;to={encoded}">TikTok 搜索</a>'
            '<a href="https://www.facebook.com/NewsRoom">关注我们</a>')
    url = f"https://{host}/news-123/"
    with patch.object(news, "_fetch", return_value=(html.encode(), url)):
        assert news_deep._article_social_queries(url) == ["Kuala Lumpur banjir"]


def test_illustrations_replace_only_photo_weights_and_keep_verified_footage(tmp_path):
    segments = [{"text": f"这是已经核对的第 {index} 段"} for index in range(6)]
    shots = [{"kind": kind, "image": str(index), "segment": index, "weight": 60}
             for index, kind in enumerate(["photo", "photo", "video", "related", "card", "photo"])]
    scenes = [{"slot": index, "description": f"图形示意 {index}"} for index in [2, 1, 3, 4]]
    with patch.dict(illustration.config.app, {"news_deep_ai_illustrations": True}), \
         patch.object(illustration.metaso_minimax, "is_enabled", return_value=True), \
         patch.object(illustration.llm, "_generate_response", return_value=json.dumps({"scenes": scenes})) as planner, \
         patch.object(illustration, "_make_clip", return_value={"file": "a.mp4", "start": 0, "end": 10, "length": 10}) as generator:
        edited = illustration.add_illustrations(shots, segments, 5.5, tmp_path, lambda _: None)
        illustration.add_illustrations(shots, segments, 5.5, tmp_path, lambda _: None)
    assert planner.call_count == 1
    assert generator.call_count == 4
    assert all(call.args[1] == 10 for call in generator.call_args_list)
    assert [shot["segment"] for shot in edited if shot["kind"] == "illustration"] == [1, 3]
    assert [shot for shot in edited if shot["kind"] in {"video", "card"}] == [shots[2], shots[4]]
    assert sum(shot["weight"] for shot in edited) == sum(shot["weight"] for shot in shots)


def test_footage_search_uses_social_leads_before_news_sites_and_tv(tmp_path):
    order = []
    with patch.object(news_deep.utils, "storage_dir", return_value=str(tmp_path)), \
         patch.object(news_deep, "_social_video_candidates", side_effect=lambda *_: order.append("social") or []), \
         patch.object(news_deep, "_website_video_candidates", side_effect=lambda *_: order.append("sites") or []), \
         patch.object(news_deep, "_automatic_video_candidates", side_effect=lambda *_: order.append("tv") or []):
        result, _ = news_deep._step_videos({"article": {"url": "https://thais.com/news-123/"}}, lambda _: None)
    assert order == ["social", "sites", "tv"]
    assert not result["videos"]


@pytest.mark.parametrize("confirmed", [True, False])
def test_seedance_retries_only_confirmed_internal_failure(tmp_path, confirmed):
    seedance = illustration.volcengine_seedance
    error_type = (seedance.VolcEngineSeedanceInternalTaskError if confirmed
                  else seedance.VolcEngineSeedanceUnconfirmedTaskError)
    with patch.object(seedance, "generate_videos", side_effect=error_type("provider error", "test-id")) as generate:
        result = illustration._make_clip("示意图", 6, tmp_path, time.monotonic() + 180, "example-key")
    assert result is None
    assert generate.call_count == (2 if confirmed else 1)
    assert bool(list(tmp_path.glob("*.submitted"))) is not confirmed


def test_longer_narration_fills_remainder_with_photo_without_freezing_ai_video():
    materials = [{"kind": "video", "weight": 1, "start": 0, "end": 8, "ai_illustration": True},
                 {"kind": "video", "weight": 1, "start": 2, "end": 20}]
    schedule = visuals.build_deep_schedule(materials, 30)
    assert [(item["kind"], item["at"], item["seconds"]) for item in schedule] == [
        ("video", 0, 8), ("image", 8, 7), ("video", 15, 15),
    ]


def test_render_marks_ai_scene_and_switches_back_to_photo(tmp_path):
    video, card = tmp_path / "clip.mp4", tmp_path / "card.jpg"
    with ColorClip((160, 90), (235, 30, 15), duration=2) as sample:
        sample.write_videofile(str(video), fps=4, audio=False, logger=None)
    Image.new("RGB", (1080, 1920), (30, 40, 220)).save(card)
    asset = MaterialInfo(provider="local", url=str(card), source_info={
        "deep_asset": True, "kind": "video", "file": str(video), "start": 0, "end": 1.5,
        "ai_illustration": True, "weight": 1,
    })
    with patch.object(visuals.utils, "storage_dir", return_value=str(tmp_path)), \
         patch.object(visuals.utils, "task_dir", return_value=str(tmp_path)), \
         patch("app.services.video.fps", 4):
        output = visuals.render_deep_visuals("test-illustration", [asset], 2.8, threads=1)
    with VideoFileClip(output, audio=False) as clip:
        ai_frame, photo_frame = clip.get_frame(1), clip.get_frame(2)
    left, top, right, bottom = visuals.PHOTO_BOX
    badge = ai_frame[top + 18:top + 72, left + 18:left + 248]
    assert np.count_nonzero(np.all(badge > 200, axis=-1)) > 100
    assert ai_frame[(top + bottom) // 2, right - 40, 0] > 200
    assert photo_frame[(top + bottom) // 2, right - 40, 2] > 200


def test_rescript_recovers_missing_illustration_from_finished_visuals(tmp_path, monkeypatch):
    source = tmp_path / "original"
    source.mkdir()
    monkeypatch.setattr(visuals.utils, "storage_dir", lambda *a, **kw: str(tmp_path))
    monkeypatch.setattr(visuals.utils, "task_dir", lambda *a: str(source))
    monkeypatch.setattr("app.services.video.fps", 8)
    clip, poster = tmp_path / "motion.mp4", tmp_path / "poster.jpg"
    with VideoClip(lambda t: np.full((90, 160, 3), (round(50 + 95*t), 45, 15), np.uint8),
                   duration=1.75) as moving:
        moving.write_videofile(str(clip), fps=8, audio=False, logger=None)
    Image.new("RGB", (1080, 1920), (12, 26, 132)).save(poster)
    illustration_source = {"deep_asset": True, "kind": "video", "file": str(clip),
                           "start": 0, "end": 1.5, "ai_illustration": True, "weight": 1}
    number_source = {"deep_asset": True, "kind": "image", "still": True, "weight": 1,
                     "number_card_items": [{"value": "700多名", "label": "捐卵者"}]}
    materials = [MaterialInfo(provider="local", url=str(poster), source_info=info)
                 for info in (illustration_source, number_source)]
    previous = visuals.render_deep_visuals("original", materials, 4, threads=1)
    serialized = [{"provider": "local", "url": item.url, "source_info": item.source_info} for item in materials]
    clip.unlink()
    restored = visuals.restore_deep_motion(source, serialized)
    metadata = restored[0]["source_info"]
    assert metadata["kind"] == "video" and metadata["ai_illustration"] and metadata["framed_video"]
    assert restored[1]["source_info"] == number_source
    with VideoFileClip(metadata["file"], audio=False) as recovered:
        assert tuple(recovered.size) == (1080, 608)
        assert not np.array_equal(recovered.get_frame(0.2)[250, 300], recovered.get_frame(1.1)[250, 300])
    Path(previous).unlink()
    with pytest.raises(ValueError, match="无法保留原画面"):
        visuals.restore_deep_motion(source, serialized)
