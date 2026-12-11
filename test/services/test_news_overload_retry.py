from unittest.mock import patch

import pytest

from app.services import llm, news


BUSY_MESSAGE = (
    "Error code: 429 - {'error': {'message': 'The engine is currently overloaded, "
    "please try again later', 'type': 'engine_overloaded_error'}}"
)


@pytest.fixture
def retry_clock(monkeypatch):
    current = [100.0]
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        current[0] += seconds

    monkeypatch.setattr(news.time, "monotonic", lambda: current[0])
    monkeypatch.setattr(news.time, "sleep", sleep)
    return current, sleeps


def _busy(*, retry_after=None):
    return llm.LLMGenerationError(
        BUSY_MESSAGE, status_code=429, error_type="engine_overloaded_error",
        retry_after_seconds=retry_after,
    )


def test_busy_model_recovers_with_backoff_without_stacked_sdk_retries(retry_clock):
    progress = []
    retry_state = news._NarrationRetryState(report_progress=progress.append)
    with patch.object(news.llm, "generate_script", side_effect=[
        _busy(), _busy(), "警方通报最新进展。",
    ]) as generate:
        result = news._request_narration("原文", "要求", retry_state=retry_state)
    assert result == "警方通报最新进展。"
    assert retry_clock[1] == [5, 15]
    assert retry_state.retry_count == 2
    assert generate.call_count == 3
    for call in generate.call_args_list:
        assert call.kwargs["max_attempts"] == 1
        assert call.kwargs["raise_on_failure"] is True
        assert 0 < call.kwargs["request_timeout"] <= 90
    assert any("模型服务繁忙" in phase and "5" in phase for phase in progress)
    assert any("模型服务繁忙" in phase and "15" in phase for phase in progress)
    assert any("撰写新闻口播" in phase for phase in progress)


def test_busy_retry_limit_is_shared_across_drafting_stages(retry_clock):
    state = news._NarrationRetryState()
    with patch.object(news.llm, "generate_script", side_effect=[
        _busy(), "初稿", _busy(), "改稿", _busy(), _busy(),
    ]) as generate:
        assert news._request_narration("原文", "初稿要求", retry_state=state) == "初稿"
        assert news._request_narration("原文", "改稿要求", retry_state=state) == "改稿"
        with pytest.raises(news.NewsImportError, match="繁忙"):
            news._request_narration("原文", "压缩要求", retry_state=state)
    assert retry_clock[1] == [5, 15, 30]
    assert state.retry_count == 3
    assert generate.call_count == 6


def test_busy_request_exhausts_one_bounded_retry_budget(retry_clock):
    with patch.object(news.llm, "generate_script", side_effect=_busy()) as generate:
        with pytest.raises(news.NewsImportError, match="繁忙"):
            news._request_narration("原文", "要求")
    assert retry_clock[1] == [5, 15, 30]
    assert generate.call_count == 4


def test_plain_value_error_overload_is_still_recognized(retry_clock):
    with patch.object(news.llm, "generate_script", side_effect=[
        ValueError(BUSY_MESSAGE), "新闻正文。",
    ]) as generate:
        assert news._request_narration("原文", "要求") == "新闻正文。"
    assert retry_clock[1] == [5]
    assert generate.call_count == 2


@pytest.mark.parametrize(("status", "kind", "message"), [
    (401, "invalid_api_key", "Invalid API key"),
    (403, "permission_denied", "Permission denied"),
    (400, "invalid_request_error", "Unknown model name"),
    (429, "insufficient_quota", "Insufficient quota"),
    (429, "insufficient_balance", "Balance exhausted"),
])
def test_permanent_provider_errors_are_not_retried(retry_clock, status, kind, message):
    failure = llm.LLMGenerationError(message, status_code=status, error_type=kind)
    with patch.object(news.llm, "generate_script", side_effect=failure) as generate:
        with pytest.raises(news.NewsImportError):
            news._request_narration("原文", "要求")
    assert retry_clock[1] == []
    generate.assert_called_once()


def test_quota_string_is_not_treated_as_transient_429(retry_clock):
    failure = ValueError("Error code:429 insufficient_quota: your current quota is exhausted")
    with patch.object(news.llm, "generate_script", side_effect=failure) as generate:
        with pytest.raises(news.NewsImportError):
            news._request_narration("原文", "要求")
    assert retry_clock[1] == []
    generate.assert_called_once()


def test_retry_after_is_respected_instead_of_retrying_early(retry_clock):
    with patch.object(news.llm, "generate_script", side_effect=[
        _busy(retry_after=20), "正文。",
    ]):
        assert news._request_narration("原文", "要求") == "正文。"
    assert retry_clock[1] == [20]


def test_long_retry_after_does_not_block_or_retry_earlier_than_requested(retry_clock):
    with patch.object(news.llm, "generate_script", side_effect=_busy(retry_after=90)) as generate:
        with pytest.raises(news.NewsImportError, match="繁忙"):
            news._request_narration("原文", "要求")
    assert retry_clock[1] == []
    generate.assert_called_once()


def test_retry_after_cannot_exceed_total_wait_budget(retry_clock):
    state = news._NarrationRetryState()
    with patch.object(news.llm, "generate_script", side_effect=[
        _busy(retry_after=40), _busy(retry_after=40), "不应返回",
    ]) as generate:
        with pytest.raises(news.NewsImportError, match="繁忙"):
            news._request_narration("原文", "要求", retry_state=state)
    assert retry_clock[1] == [40]
    assert generate.call_count == 2


def test_expired_generation_budget_does_not_wait_for_overload(retry_clock):
    state = news._NarrationRetryState()
    retry_clock[0][0] += 181
    with patch.object(news.llm, "generate_script", side_effect=_busy()) as generate:
        with pytest.raises(news.NewsImportError):
            news._request_narration("原文", "要求", retry_state=state)
    assert retry_clock[1] == []
    assert generate.call_count <= 1


def test_provider_time_counts_towards_generation_deadline(retry_clock):
    def overloaded(**_kwargs):
        retry_clock[0][0] += 178
        raise _busy()

    with patch.object(news.llm, "generate_script", side_effect=overloaded) as generate:
        with pytest.raises(news.NewsImportError, match="繁忙"):
            news._request_narration("原文", "要求")
    generate.assert_called_once()
    assert retry_clock[1] == []


def test_retry_request_timeout_uses_remaining_generation_budget(retry_clock):
    attempts = []

    def generate(**kwargs):
        attempts.append(kwargs)
        if len(attempts) == 1:
            retry_clock[0][0] += 130
            raise _busy()
        return "正文。"

    with patch.object(news.llm, "generate_script", side_effect=generate):
        assert news._request_narration("原文", "要求") == "正文。"
    assert retry_clock[1] == [5]
    assert attempts[0]["request_timeout"] <= 90
    assert attempts[1]["request_timeout"] <= 45


def test_successful_request_never_waits(retry_clock):
    with patch.object(news.llm, "generate_script", return_value="正文。") as generate:
        assert news._request_narration("原文", "要求") == "正文。"
    assert retry_clock[1] == []
    generate.assert_called_once()


def test_usable_draft_skips_waiting_when_optional_rewrite_is_overloaded(retry_clock):
    text = "警方确认案件仍在调查。" * 16
    article = {"title": "警方通报", "text": text}
    with patch.object(news.llm, "generate_script", side_effect=[text, _busy()]) as generate:
        result = news.draft_script(article, 45, "2026-10-26")
    assert result == text + news.report_footer("2026-10-26")
    assert 178 < len(result) <= 198
    assert generate.call_count == 2
    assert retry_clock[1] == []


def test_explicitly_disabled_retry_does_not_wait(retry_clock):
    with patch.object(news.llm, "generate_script", side_effect=_busy()) as generate:
        with pytest.raises(news.NewsImportError, match="繁忙"):
            news._request_narration("原文", "要求", allow_retry=False)
    generate.assert_called_once()
    assert retry_clock[1] == []


def test_real_draft_passes_shared_retry_budget_to_final_compression(retry_clock):
    long_text = "警方确认案件仍在调查。" * 20
    article = {"title": "警方通报", "text": long_text}
    with patch.object(news.llm, "generate_script", side_effect=[
        _busy(), long_text, _busy(), long_text, _busy(), _busy(),
    ]) as generate:
        with pytest.raises(news.NewsImportError, match="繁忙"):
            news.draft_script(article, 45, "2026-10-26")
    assert generate.call_count == 6
    assert retry_clock[1] == [5, 15, 30]


def test_overload_checkpoint_resumes_rewrite_instead_of_regenerating_initial_draft(tmp_path, retry_clock):
    long_text = "警方确认案件仍在调查。" * 20
    article = {"title": "警方通报", "text": long_text}
    with patch.object(news.llm, "generate_script", side_effect=[long_text] + [_busy()] * 4) as generate:
        with pytest.raises(news.NewsImportError, match="繁忙"):
            news.draft_script(article, 45, "2026-10-26", checkpoint_dir=tmp_path)
    assert generate.call_count == 5
    assert retry_clock[1] == [5, 15, 30]
    with patch.object(news.llm, "generate_script", return_value="警方确认案件仍在调查。") as generate:
        result = news.draft_script(article, 45, "2026-10-26", checkpoint_dir=tmp_path)
    generate.assert_called_once()
    assert long_text in generate.call_args.kwargs["video_subject"]
    assert "需改写的上一稿" in generate.call_args.kwargs["video_subject"]
    assert result == "警方确认案件仍在调查。" + news.report_footer("2026-10-26")


def test_valid_checkpoint_avoids_new_generation_during_provider_overload(tmp_path, retry_clock):
    text = "警方通报案件仍在调查。"
    article = {"title": "警方通报", "text": text}
    with patch.object(news.llm, "generate_script", return_value=text):
        expected = news.draft_script(article, 45, "2026-10-26", checkpoint_dir=tmp_path)
    with patch.object(news.llm, "generate_script", side_effect=_busy()) as generate:
        result = news.draft_script(article, 45, "2026-10-26", checkpoint_dir=tmp_path)
    assert result == expected
    generate.assert_not_called()
    assert retry_clock[1] == []


@pytest.mark.parametrize("change", ["source", "report_date"])
def test_checkpoint_is_not_reused_for_changed_source_or_report_date(tmp_path, retry_clock, change):
    text = "警方通报案件仍在调查。"
    article = {"title": "警方通报", "text": text}
    with patch.object(news.llm, "generate_script", return_value=text):
        news.draft_script(article, 45, "2026-10-26", checkpoint_dir=tmp_path)
    report_date = "2026-10-27" if change == "report_date" else "2026-10-26"
    if change == "source":
        article = {**article, "text": text + "警方继续核对相关证据。"}
    with patch.object(news.llm, "generate_script", return_value=text) as generate:
        result = news.draft_script(article, 45, report_date, checkpoint_dir=tmp_path)
    generate.assert_called_once()
    assert result.endswith(news.report_footer(report_date))
