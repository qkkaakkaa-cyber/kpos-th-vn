from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from openai import OpenAI
import pytest

from app.services import llm


SETTINGS = {
    "llm_provider": "openai", "openai_api_key": "test-key",
    "openai_model_name": "test-model", "openai_base_url": "https://example.test/v1",
}


def _error_transport(error_type="engine_overloaded_error", headers=None, message="The engine is currently overloaded"):
    return httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(
        429, headers=headers, json={"error": {"message": message, "type": error_type}},
    )))


def _client_factory(transport):
    def create(**kwargs):
        return OpenAI(**kwargs, http_client=transport)
    return create


def test_real_sdk_429_preserves_retry_metadata_without_transport_objects():
    transport = _error_transport(headers={"Retry-After": "7.5"})
    with patch.object(llm, "OpenAI", side_effect=_client_factory(transport)):
        with pytest.raises(llm.LLMGenerationError) as raised:
            llm._generate_response("News", app_config=SETTINGS, max_retries=0, raise_on_error=True)
    error = raised.value
    assert isinstance(error, ValueError)
    assert error.status_code == 429
    assert error.error_type == "engine_overloaded_error"
    assert error.retry_after_seconds == 7.5
    assert "currently overloaded" in str(error)
    assert error.__suppress_context__ is True
    assert not hasattr(error, "response") and not hasattr(error, "body")
    assert transport.is_closed


def test_default_generate_response_keeps_existing_error_string():
    transport = _error_transport(headers={"Retry-After": "3"})
    with patch.object(llm, "OpenAI", side_effect=_client_factory(transport)):
        result = llm._generate_response("News", app_config=SETTINGS, max_retries=0)
    assert result.startswith("Error: Error code: 429")
    assert "engine_overloaded_error" in result
    assert transport.is_closed


@pytest.mark.parametrize(("headers", "expected"), [
    ({"Retry-After": "0"}, 0),
    ({"Retry-After": "12.25"}, 12.25),
    ({"retry-after-ms": "1500"}, 1.5),
    ({"Retry-After-Ms": "2500", "retry-after": "9"}, 2.5),
    ({"retry-after-ms": "invalid", "retry-after": "9"}, 9),
    ({"Retry-After": "-2"}, None),
    ({"Retry-After": "nan"}, None),
    ({"Retry-After": "inf"}, None),
    ({"Retry-After": "nonsense"}, None),
    ({"retry-after-ms": "-1"}, None),
    ({}, None),
    (None, None),
])
def test_retry_after_headers_handle_seconds_milliseconds_and_invalid_values(headers, expected):
    assert llm._retry_after_seconds(headers) == expected


def test_retry_after_http_date_uses_utc():
    now = datetime(2026, 10, 26, 8, 0, tzinfo=timezone.utc)
    with patch.object(llm, "datetime") as clock:
        clock.now.return_value = now
        result = llm._retry_after_seconds({"Retry-After": format_datetime(now + timedelta(seconds=25), usegmt=True)})
    assert result == 25


def test_retry_after_past_http_date_is_immediate():
    now = datetime(2026, 10, 26, 8, 0, tzinfo=timezone.utc)
    with patch.object(llm, "datetime") as clock:
        clock.now.return_value = now
        result = llm._retry_after_seconds({"Retry-After": format_datetime(now - timedelta(seconds=25), usegmt=True)})
    assert result == 0


def test_quota_failure_is_distinct_from_engine_overload():
    transport = _error_transport(error_type="insufficient_quota", message="Quota exhausted")
    with patch.object(llm, "OpenAI", side_effect=_client_factory(transport)):
        with pytest.raises(llm.LLMGenerationError) as raised:
            llm._generate_response("News", app_config=SETTINGS, max_retries=0, raise_on_error=True)
    assert raised.value.status_code == 429
    assert raised.value.error_type == "insufficient_quota"
    assert raised.value.retry_after_seconds is None


def test_typed_error_does_not_expose_credentials():
    detail = ("Failed https://alice:private-pass@example.test/v1?api_key=query-secret "
              "sk-test-key-123456789 Bearer bearer-secret-123")
    original = ValueError(detail)
    original.status_code = 429
    original.body = {"error": {"type": "engine_overloaded_error", "api_key": "never-copy-this"}}
    original.response = SimpleNamespace(headers={"Retry-After": "2"})
    safe = llm._generation_error(original)
    rendered = str(safe) + repr(vars(safe))
    for secret in ("alice", "private-pass", "query-secret", "sk-test-key-123456789", "bearer-secret-123", "never-copy-this"):
        assert secret not in rendered
    assert safe.error_type == "engine_overloaded_error"


def test_generate_script_opts_into_metadata_and_rethrows_last_typed_failure():
    first = llm.LLMGenerationError("busy", status_code=429, error_type="engine_overloaded_error", retry_after_seconds=4)
    last = llm.LLMGenerationError("quota", status_code=429, error_type="insufficient_quota")
    with patch.object(llm, "_generate_response", side_effect=[first, last]) as provider:
        with pytest.raises(llm.LLMGenerationError) as raised:
            llm.generate_script("News", max_attempts=2, request_timeout=30, raise_on_failure=True)
    assert raised.value is last
    assert provider.call_count == 2
    for call in provider.call_args_list:
        assert call.kwargs["raise_on_error"] is True
        assert call.kwargs["max_retries"] == 0


def test_last_empty_response_does_not_rethrow_old_retry_metadata():
    busy = llm.LLMGenerationError("busy", status_code=429, error_type="engine_overloaded_error", retry_after_seconds=4)
    with patch.object(llm, "_generate_response", side_effect=[busy, None]):
        with pytest.raises(llm.LLMGenerationError) as raised:
            llm.generate_script("News", max_attempts=2, raise_on_failure=True)
    assert "empty response" in str(raised.value)
    assert raised.value.status_code is None and raised.value.retry_after_seconds is None


def test_ordinary_error_string_remains_supported_by_opt_in_script_call():
    with patch.object(llm, "_generate_response", return_value="Error: Request timed out."):
        with pytest.raises(llm.LLMGenerationError, match="^Request timed out\\.$") as raised:
            llm.generate_script("News", max_attempts=1, raise_on_failure=True)
    assert raised.value.status_code is None


def test_default_script_call_keeps_empty_string_and_does_not_opt_in():
    with patch.object(llm, "_generate_response", return_value="Error: busy") as provider:
        assert llm.generate_script("News", max_attempts=1) == ""
    assert "raise_on_error" not in provider.call_args.kwargs
