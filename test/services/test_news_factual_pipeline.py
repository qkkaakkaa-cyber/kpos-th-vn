from unittest.mock import patch

import pytest

from app.models import const
from app.models.schema import VideoParams
from app.services import news, task


ARTICLE = {
    "url": "https://thais.com/news-234128/",
    "title": "泰政府称不信任辩论增至4天 反对党本周仍坚持5天",
    "published_date": "2026-10-25",
    "text": (
        "埃卡波表示，政府已将不信任辩论时间从3天增至4天，为反对党增加约48小时。"
        "埃卡波称，政府已安排从10月26日下午至10月30日进行辩论并在30日午夜后表决。"
        "不过，不信任动议尚未列入众议院议程，下一步须由三方党鞭商定辩论日期。"
        "反对党本周仍坚持5天；朗西曼称目前框架为4天加1天表决，不排斥11月合适日期。"
    ),
}
CORRECT = (
    "政府与反对党对不信任辩论的日期仍有分歧。埃卡波称，政府将辩论方案从3天增至4天，"
    "并提出10月26日下午至30日辩论、30日午夜后表决的方案。"
    "动议尚未列入议程，具体日期须三方党鞭协商。"
)
WRONG_DURATION = "政府将不信任辩论从3天增至4天，为反对党增加约48小时。"
WRONG_CERTAINTY = (
    "不信任动议尚未列入议程，日期须三方协商。"
    "政府已安排10月26日下午至30日辩论，30日午夜后表决。"
)


@pytest.mark.parametrize("bad", [WRONG_DURATION, WRONG_CERTAINTY])
def test_article_draft_rewrites_each_concrete_factual_error_once(bad):
    with patch.object(news.llm, "generate_script", side_effect=[bad, CORRECT, CORRECT]) as generate:
        result = news.draft_script(ARTICLE, 45, "2026-10-25")
    assert result == CORRECT + "泰国中文社10月25日报道。"
    assert generate.call_count == 3  # factual revision, then the existing delivery polish
    assert ARTICLE["text"] in generate.call_args_list[1].kwargs["video_subject"]
    assert "上一稿存在事实或条件问题" in generate.call_args_list[1].kwargs["video_script_prompt"]
    assert "48小时" not in result and "24小时" not in result


@pytest.mark.parametrize("bad", [WRONG_DURATION, WRONG_CERTAINTY])
def test_repeated_factual_error_is_blocked_instead_of_silently_accepted(bad):
    with patch.object(news.llm, "generate_script", return_value=bad) as generate:
        with pytest.raises(news.NewsImportError, match="事实校验未通过"):
            news.draft_script(ARTICLE, 45, "2026-10-25")
    assert generate.call_count == 2


def test_supported_proposal_and_unresolved_date_need_no_rewrite():
    with patch.object(news.llm, "generate_script", return_value=CORRECT) as generate:
        assert news.draft_script(ARTICLE, 45, "2026-10-25").startswith(CORRECT)
    assert generate.call_count == 2  # no factual rewrite; final delivery polish remains
    assert "精修任务" in generate.call_args_list[1].kwargs["video_script_prompt"]


@pytest.mark.parametrize("script", [WRONG_DURATION, WRONG_CERTAINTY])
def test_final_worker_checks_supplied_text_before_any_paid_narration(script):
    params = VideoParams(
        video_subject=ARTICLE["title"], video_script=script,
        news_source_url=ARTICLE["url"], video_source="local", subtitle_enabled=False,
    )
    with (
        patch.object(task.utils, "check_ffmpeg_ready", return_value=True),
        patch.object(news, "extract_article", return_value=ARTICLE) as extract,
        patch.object(task, "generate_audio") as audio,
        patch.object(task, "save_script_data") as save,
        patch.object(task.sm.state, "update_task"),
    ):
        result = task.start("fixture", params, stop_at="audio")
    assert result["state"] == const.TASK_STATE_FAILED
    assert "事实校验未通过" in result["error"]
    extract.assert_called_once_with(ARTICLE["url"], source_mode=news.news_source_mode(ARTICLE["url"]))
    audio.assert_not_called()
    save.assert_not_called()


def test_supported_final_script_can_reach_narration_after_source_validation():
    params = VideoParams(
        video_subject=ARTICLE["title"], video_script=CORRECT,
        news_source_url=ARTICLE["url"], video_source="local", subtitle_enabled=False,
    )
    with (
        patch.object(task.utils, "check_ffmpeg_ready", return_value=True),
        patch.object(news, "extract_article", return_value=ARTICLE),
        patch.object(task, "generate_audio", return_value=("speech.mp3", 45, None)) as audio,
        patch.object(task, "save_script_data"),
        patch.object(task.sm.state, "update_task"),
    ):
        assert task.start("fixture", params, stop_at="audio")["audio_file"] == "speech.mp3"
    assert audio.call_args.args[2] == CORRECT


@pytest.mark.parametrize(("profile", "manual_upload", "url", "imports_article"), [
    ("military", True, "https://www.tiktok.com/@armymilitaryforce/video/7713267319467740417", False),
    ("", True, "https://www.tiktok.com/@armymilitaryforce/video/7713267319467740417", True),
    ("military", False, "https://www.tiktok.com/@armymilitaryforce/video/7713267319467740417", True),
    ("military", True, ARTICLE["url"], True),
])
def test_only_reviewed_military_caption_jobs_skip_article_parsing(
    monkeypatch, profile, manual_upload, url, imports_article,
):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setenv("KPOS_NEWS_TEMPLATE_PROFILE", profile)
    params = VideoParams(
        video_subject=ARTICLE["title"], video_script=CORRECT, news_source_url=url,
        news_manual_upload=manual_upload, video_source="local", subtitle_enabled=False,
    )
    with (
        patch.object(task.utils, "check_ffmpeg_ready", return_value=True),
        patch.object(news, "extract_article", return_value=ARTICLE) as extract,
        patch.object(task, "generate_audio", return_value=("speech.mp3", 45, None)),
        patch.object(task, "save_script_data"),
        patch.object(task.sm.state, "update_task"),
    ):
        assert task.start("fixture", params, stop_at="audio")["audio_file"] == "speech.mp3"
    assert extract.called == imports_article
