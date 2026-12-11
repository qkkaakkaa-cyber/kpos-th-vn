from unittest.mock import patch
from datetime import datetime, timedelta, timezone
import tempfile
from pathlib import Path

import edge_tts
from moviepy.video.tools.subtitles import file_to_subtitles

from app.models import const
from app.models.schema import VideoParams
from app.services import llm, news, state, voice, webui_task


def test_one_click_publication_headline_preserves_the_complete_song_title():
    first_sentence = "泰国王家仪仗队在诗丽吉王太后葬礼第二次彩排中演奏普密蓬先王的御制乐曲《落日》"
    script = first_sentence + "。彩排在曼谷举行。"
    with patch.object(llm, "_generate_response", return_value="标题：" + first_sentence):
        assert news.publication_headline(script) == first_sentence
    with patch.object(llm, "_generate_response", return_value=first_sentence[:-1]):
        assert news.publication_headline(script) == first_sentence


def test_minimax_subtitles_follow_duration_limit_without_extending_final_video():
    text = "泰国财政部暂缓征收出境税。泰国中文社10月22日报道。"
    original = voice.populate_legacy_submaker_with_full_text(edge_tts.SubMaker(), text, 47.16)
    original_offsets = list(original.offset)
    with (
        tempfile.TemporaryDirectory() as directory,
        patch.object(news.utils, "task_dir", return_value=directory),
        patch.object(voice, "get_audio_duration", return_value=47.16),
        patch.object(news.subprocess, "run"),
    ):
        _, duration, adjusted = news.limit_narration("fixture", "original.mp3", original, 45)
        path = str(Path(directory) / "limited.srt")
        voice.create_subtitle(adjusted, text, path)
        subtitles = file_to_subtitles(path)
    assert duration == 45
    assert subtitles[-1][0][1] < 45
    assert "10月22日报道" in subtitles[-1][1]
    assert original.offset == original_offsets
    assert adjusted.offset[-1][1] / 10_000_000 < 45


def test_url_only_preparation_keeps_selected_voice_music_and_validated_materials():
    original = VideoParams(
        video_subject="https://thais.com/news-219627/",
        news_source_url="https://thais.com/news-219627/",
        news_duration_seconds=45,
        voice_name="zh-TW-HsiaoChenNeural-Female",
        voice_rate=1.0,
        bgm_volume=0.15,
    )
    article = {
        "title": "旅游警察升级游客服务",
        "text": "旅游警察开通全天报案与求助渠道。",
        "published_date": "2026-10-22",
    }
    progress = []
    with (
        patch.object(news, "extract_article", return_value=article),
        patch.object(news, "download_images", return_value=["source.jpg"]),
        patch.object(news.news_images, "select_news_images", return_value=["source.jpg"]),
        patch.object(
            news, "draft_script", return_value="泰国中文社10月22日报道。"
        ) as draft,
        patch.object(
            news,
            "prepare_cards",
            return_value=[{"provider": "local", "url": "card.png", "duration": 0}],
        ),
    ):
        prepared = news.prepare_video_params(original, progress.append)
    assert prepared.video_materials[0].url == "card.png"
    assert prepared.video_subject == article["title"]
    assert prepared.video_script.endswith("泰国中文社10月22日报道。")
    assert prepared.voice_name == original.voice_name
    assert prepared.bgm_volume == 0.15
    assert prepared.news_duration_seconds == 45
    assert original.video_script == ""
    assert original.video_materials is None
    draft.assert_called_once()
    assert draft.call_args.args == (article, 45, "2026-10-22")
    assert callable(draft.call_args.kwargs["report_progress"])
    assert draft.call_args.kwargs["checkpoint_dir"]
    assert any("正在撰写新闻口播" in phase for phase in progress)
    assert all("一分钟" not in phase for phase in progress)


def test_background_url_request_exposes_progress_and_runs_prepared_video():
    params = VideoParams(
        video_subject="url", news_source_url="https://thais.com/news-219627/"
    )
    prepared = VideoParams(video_subject="new article", video_script="new narration")
    task_id = "news-one-click-success"
    state.state.update_task(task_id, state=const.TASK_STATE_PROCESSING)

    def prepare(request, progress):
        progress("正在提取新闻…")
        assert state.state.get_task(task_id)["news_phase"] == "正在提取新闻…"
        return prepared

    with (
        patch.object(news, "prepare_video_params", side_effect=prepare),
        patch.object(webui_task.tm, "start", return_value={"done": True}) as start,
    ):
        result = webui_task._run_generation(task_id, params, capture_logs=False)
    assert result == {"done": True}
    assert start.call_args.kwargs["params"] is prepared
    assert state.state.get_task(task_id)["news_phase"] == ""


def test_failed_article_import_is_visible_and_never_generates_old_video():
    params = VideoParams(
        video_subject="url", news_source_url="https://thais.com/missing/"
    )
    task_id = "news-one-click-failure"
    with (
        patch.object(
            news,
            "prepare_video_params",
            side_effect=news.NewsImportError("网页暂时无法读取"),
        ),
        patch.object(webui_task.tm, "start") as start,
    ):
        result = webui_task._run_generation(task_id, params, capture_logs=False)
    assert result["state"] == const.TASK_STATE_FAILED
    assert "网页暂时无法读取" in state.state.get_task(task_id)["error"]
    start.assert_not_called()


def test_model_overload_exposes_retry_metadata_in_worker_result_and_state():
    params = VideoParams(video_subject="url", news_source_url="https://thais.com/news-1/")
    task_id = "news-one-click-model-busy"
    before = datetime.now(timezone.utc)
    with (
        patch.object(news, "prepare_video_params", side_effect=news.NewsModelBusyError("模型服务仍繁忙")),
        patch.object(webui_task.tm, "start") as start,
    ):
        result = webui_task._run_generation(task_id, params, capture_logs=False)
    after = datetime.now(timezone.utc)
    current = state.state.get_task(task_id)
    assert result["state"] == current["state"] == const.TASK_STATE_FAILED
    assert "NewsModelBusyError" in result["error"]
    assert result["retryable"] is current["retryable"] is True
    assert result["retry_after_seconds"] == current["retry_after_seconds"] == 600
    assert result["next_retry_at_utc"] == current["next_retry_at_utc"]
    retry_at = datetime.fromisoformat(result["next_retry_at_utc"])
    assert retry_at.utcoffset() == timedelta(0)
    assert before + timedelta(seconds=600) <= retry_at <= after + timedelta(seconds=600)
    start.assert_not_called()


def test_non_retryable_import_failure_clears_old_retry_metadata():
    params = VideoParams(video_subject="url", news_source_url="https://thais.com/news-1/")
    task_id = "news-one-click-permanent-error"
    state.state.update_task(task_id, state=const.TASK_STATE_PROCESSING, retryable=True,
                            retry_after_seconds=600, next_retry_at_utc="2026-10-26T00:00:00+00:00")
    with (
        patch.object(news, "prepare_video_params", side_effect=news.NewsImportError("原文无法支持口播事实")),
        patch.object(webui_task.tm, "start") as start,
    ):
        result = webui_task._run_generation(task_id, params, capture_logs=False)
    current = state.state.get_task(task_id)
    assert result["state"] == current["state"] == const.TASK_STATE_FAILED
    assert result["retryable"] is current["retryable"] is False
    for key in ("retry_after_seconds", "next_retry_at_utc"):
        assert result[key] is current[key] is None
    assert "原文无法支持口播事实" in current["error"]
    start.assert_not_called()


def test_news_generation_has_a_bounded_request_without_stacked_retries():
    with patch.object(
        llm, "_generate_response", return_value="Error: timed out"
    ) as provider:
        script = llm.generate_script(
            "news", request_timeout=90, max_attempts=1, reasoning_effort="low"
        )
    assert script == ""
    assert provider.call_count == 1
    assert provider.call_args.kwargs["request_timeout"] == 90
    assert provider.call_args.kwargs["max_retries"] == 0
    assert provider.call_args.kwargs["reasoning_effort"] == "low"


def test_kimi_short_news_request_sends_low_reasoning_to_provider():
    import json
    import httpx
    from openai import OpenAI

    seen = []

    def respond(request):
        seen.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "id": "test",
                "object": "chat.completion",
                "created": 1,
                "model": "kimi-k3",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "news narration"},
                    }
                ],
            },
        )

    transport = httpx.Client(transport=httpx.MockTransport(respond))

    def create(**kwargs):
        return OpenAI(**kwargs, http_client=transport)

    with patch.object(llm, "OpenAI", side_effect=create):
        result = llm._generate_response(
            "news",
            app_config={"llm_provider": "moonshot", "moonshot_api_key": "test-key"},
            request_timeout=90,
            max_retries=0,
            reasoning_effort="low",
        )
    assert result == "news narration"
    assert seen[0]["reasoning_effort"] == "low"
    assert transport.is_closed
