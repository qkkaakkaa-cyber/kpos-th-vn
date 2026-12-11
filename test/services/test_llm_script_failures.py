from unittest.mock import patch

import pytest

from app.services import llm


def test_script_can_propagate_provider_timeout_without_extra_attempts():
    with patch.object(
        llm, "_generate_response", return_value="Error: Request timed out."
    ) as provider:
        with pytest.raises(ValueError, match="^Request timed out\\.$"):
            llm.generate_script(
                "News", request_timeout=90, max_attempts=1, raise_on_failure=True
            )
    assert provider.call_count == 1
    assert provider.call_args.kwargs["request_timeout"] == 90
    assert provider.call_args.kwargs["max_retries"] == 0


@pytest.mark.parametrize(
    "failure",
    ["Error: Request timed out.", "Error:quota exhausted", "  Error: failed  "],
)
def test_existing_script_call_returns_empty_on_provider_failure(failure):
    with patch.object(llm, "_generate_response", return_value=failure):
        assert llm.generate_script("News", max_attempts=1) == ""


@pytest.mark.parametrize(
    "response,reason",
    [
        (None, "LLM returned an empty response"),
        ("", "LLM returned an empty response"),
        ("[Scene opening]", "LLM returned an empty script after formatting"),
    ],
)
def test_empty_script_has_specific_failure_instead_of_timeout(response, reason):
    with patch.object(llm, "_generate_response", return_value=response):
        with pytest.raises(ValueError) as raised:
            llm.generate_script("News", max_attempts=1, raise_on_failure=True)
    assert str(raised.value) == reason
    assert "timed out" not in str(raised.value)


def test_script_failure_reports_last_attempt_reason():
    with patch.object(
        llm, "_generate_response", side_effect=["Error: Request timed out.", None]
    ) as provider:
        with pytest.raises(ValueError, match="^LLM returned an empty response$"):
            llm.generate_script("News", max_attempts=2, raise_on_failure=True)
    assert provider.call_count == 2


@pytest.mark.parametrize("raises", [False, True])
def test_script_failure_redacts_credentials_in_exception_and_log(raises):
    detail = (
        "Request failed: https://alice:private-pass@example.test/v1"
        "?api_key=query-secret&token=token-secret "
        "incorrect API key sk-test-key-123456789; Bearer bearer-secret-123"
    )
    failure = ValueError(detail) if raises else "Error: " + detail
    provider_options = {"side_effect": failure} if raises else {"return_value": failure}
    with patch.object(llm, "_generate_response", **provider_options), patch.object(
        llm.logger, "error"
    ) as log_error:
        with pytest.raises(ValueError) as raised:
            llm.generate_script("News", max_attempts=1, raise_on_failure=True)
    exception_text = str(raised.value)
    log_text = " ".join(str(call.args[0]) for call in log_error.call_args_list)
    for text in (exception_text, log_text):
        for secret in (
            "alice", "private-pass", "query-secret", "token-secret",
            "sk-test-key-123456789", "bearer-secret-123",
        ):
            assert secret not in text
    assert "Request failed" in exception_text
    assert "example.test/v1" in exception_text
