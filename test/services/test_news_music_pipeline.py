from unittest.mock import patch

import pytest

from app.models.schema import VideoParams
from app.services import task


@pytest.mark.parametrize("source", [
    {"news_source_url": "https://thais.com/news-1/"},
    {"news_source_url": "https://mp.weixin.qq.com/s/example"},
    {"news_review_id": "reviewed-script"},
])
def test_auto_music_uses_final_narration_and_honors_user_volume(source):
    params = VideoParams(
        video_subject="科技新闻", video_script="未完成的草稿",
        bgm_type="custom", bgm_file="old-fixed.mp3", bgm_volume=0.01, **source,
    )
    selection = {
        "file": "news-tech-flash.mp3",
        "category": "technology", "reason": "科技主题",
    }
    with (
        patch.object(task.news_music, "select_news_music", return_value=selection) as choose,
        patch.object(task.sm.state, "update_task") as state,
    ):
        prepared = task._prepare_news_music("fixture", params, "核实后的最终科技口播")
    choose.assert_called_once_with("科技新闻", "核实后的最终科技口播")
    assert prepared.bgm_file == "news-tech-flash.mp3"
    assert prepared.bgm_volume == 0.01
    assert params.bgm_file == "old-fixed.mp3"
    state.assert_called_once_with(
        "fixture", news_bgm_file="news-tech-flash.mp3", news_bgm_category="technology",
        news_bgm_reason="科技主题", news_bgm_volume=0.01,
    )


@pytest.mark.parametrize("volume", [0.0, -1.0])
def test_muted_news_does_not_choose_or_load_music(volume):
    params = VideoParams(
        video_subject="新闻", news_source_url="https://thais.com/news-1/",
        bgm_type="custom", bgm_volume=volume,
    )
    with patch.object(task.news_music, "select_news_music") as choose:
        prepared = task._prepare_news_music("fixture", params, "口播")
    choose.assert_not_called()
    assert prepared.bgm_volume == 0


def test_manual_music_is_preserved_but_old_excessive_volume_is_capped():
    params = VideoParams(
        video_subject="新闻", news_source_url="https://thais.com/news-1/",
        news_bgm_auto=False, bgm_type="custom", bgm_file="news-thinking-report.mp3", bgm_volume=1.5,
    )
    with patch.object(task.news_music, "select_news_music") as choose:
        prepared = task._prepare_news_music("fixture", params, "口播")
    choose.assert_not_called()
    assert prepared.bgm_file == "news-thinking-report.mp3"
    assert prepared.bgm_volume == 1.0


def test_non_news_jobs_retain_their_existing_music_behavior():
    params = VideoParams(video_subject="Ordinary video", bgm_volume=0.3)
    with patch.object(task.news_music, "select_news_music") as choose:
        assert task._prepare_news_music("fixture", params, "script") is params
    choose.assert_not_called()


def test_pipeline_saves_and_renders_the_same_resolved_soundtrack():
    params = VideoParams(
        video_subject="科技政策", news_source_url="https://thais.com/news-1/",
        video_source="local", bgm_type="custom", bgm_file="", bgm_volume=0.5,
        subtitle_enabled=False,
    )
    selection = {
        "file": "news-tech-flash.mp3",
        "category": "technology", "reason": "科技主题",
    }
    with (
        patch.object(task.utils, "check_ffmpeg_ready", return_value=True),
        patch("app.services.news.extract_article", return_value={"title": "科技政策", "text": "最终科技口播"}),
        patch.object(task, "generate_script", return_value="最终科技口播"),
        patch.object(task.news_music, "select_news_music", return_value=selection),
        patch.object(task, "save_script_data") as save,
        patch.object(task, "generate_audio", return_value=("speech.mp3", 5, None)),
        patch.object(task, "generate_subtitle", return_value=""),
        patch.object(task, "get_video_materials", return_value=["clip.mp4"]),
        patch.object(task, "generate_final_videos", return_value=(["final.mp4"], [], [])) as render,
        patch.object(task.upload_post.upload_post_service, "is_configured", return_value=False),
        patch.object(task.sm.state, "update_task"),
    ):
        result = task.start("fixture", params)
    assert result["videos"] == ["final.mp4"]
    recorded = save.call_args.args[3]
    rendered = render.call_args.args[1]
    assert recorded is rendered
    assert recorded.bgm_file == "news-tech-flash.mp3"
    assert recorded.bgm_volume == 0.5
    assert recorded.news_bgm_auto is True


def test_auto_mode_is_serialized_to_the_background_worker():
    params = VideoParams(video_subject="news", news_bgm_auto=False)
    restored = VideoParams.model_validate_json(params.model_dump_json())
    assert restored.news_bgm_auto is False


def test_military_pipeline_bypasses_even_an_explicit_music_provider(monkeypatch):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setenv("KPOS_NEWS_TEMPLATE_PROFILE", "military")
    params = VideoParams(
        video_subject="军事新闻", video_source="local", news_manual_upload=True,
        news_source_url="https://www.tiktok.com/@armymilitaryforce/video/7713267319467740417",
        bgm_type="sonilo", bgm_file="previous-music.mp3", bgm_volume=0.8,
        news_source_audio_volume=0, voice_volume=4.0, subtitle_enabled=False,
    )
    with (
        patch.object(task.utils, "check_ffmpeg_ready", return_value=True),
        patch.object(task.sonilo, "is_enabled") as music_provider,
        patch.object(task.news_music, "select_news_music") as choose,
        patch.object(task, "generate_script", return_value="核实后的口播"),
        patch.object(task, "save_script_data"),
        patch.object(task, "generate_audio", return_value=("speech.mp3", 5, None)),
        patch.object(task, "generate_subtitle", return_value=""),
        patch.object(task, "get_video_materials", return_value=["clip.mp4"]),
        patch.object(task, "generate_final_videos", return_value=(["final.mp4"], [], [])) as render,
        patch.object(task.upload_post.upload_post_service, "is_configured", return_value=False),
        patch.object(task.sm.state, "update_task"),
    ):
        assert task.start("military-fixture", params)["videos"] == ["final.mp4"]
    music_provider.assert_not_called()
    choose.assert_not_called()
    audio_settings = render.call_args.args[1]
    assert not audio_settings.news_bgm_auto
    assert (audio_settings.bgm_type, audio_settings.bgm_file, audio_settings.bgm_volume) == ("", "", 0)
    assert audio_settings.news_source_audio_volume == 0.25
    assert audio_settings.voice_volume == 1.0
