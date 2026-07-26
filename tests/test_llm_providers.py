from io import BytesIO
from urllib.error import HTTPError

import pytest

from trading_advisor.llm.providers import (
    ProviderCallError,
    SelectedProvider,
    _extract_gemini_text,
    _request_gemini,
    _request_groq,
    gemini_response_schema,
    http_error_message,
    request_synthesis_text,
)
from trading_advisor.settings import ProviderDefinition


def test_http_error_message_includes_provider_error_body() -> None:
    error = HTTPError(
        url="https://api.groq.com/openai/v1/chat/completions",
        code=403,
        msg="Forbidden",
        hdrs={},
        fp=BytesIO(b'{"error":{"message":"error code: 1010"}}'),
    )

    assert http_error_message(error) == "HTTP Error 403: error code: 1010"


def test_http_error_message_safely_describes_failed_generation() -> None:
    error = HTTPError(
        url="https://api.groq.com/openai/v1/chat/completions",
        code=400,
        msg="Bad Request",
        hdrs={},
        fp=BytesIO(
            b'{"error":{"message":"Failed to validate JSON.",'
            b'"failed_generation":"{\\"market_view\\":{},\\"focus_tickers\\":[]}"}}'
        ),
    )

    message = http_error_message(error)

    assert "failed_generation_chars=" in message
    assert "failed_generation_json=true" in message
    assert "fields=focus_tickers,market_view" in message
    assert "market_view" not in message.split("fields=", 1)[0]


def test_groq_request_uses_strict_json_schema(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_post(url, body, *, headers, timeout_seconds):
        captured.update(body)
        return {"choices": [{"message": {"content": "{}"}}]}

    monkeypatch.setenv("GROQ_API_KEY", "secret")
    monkeypatch.setattr("trading_advisor.llm.providers._post_json", fake_post)
    provider = SelectedProvider(
        name="groq",
        definition=ProviderDefinition(
            name="groq",
            api_key_env="GROQ_API_KEY",
            base_url="https://api.groq.com/openai/v1",
            max_requests_per_run=1,
        ),
        live_api_enabled=True,
    )
    schema = {"type": "object", "properties": {}, "required": [], "additionalProperties": False}

    _request_groq(
        provider,
        prompt="分析",
        model="openai/gpt-oss-120b",
        timeout_seconds=30,
        json_schema=schema,
    )

    assert captured["response_format"] == {
        "type": "json_schema",
        "json_schema": {
            "name": "investment_synthesis",
            "strict": True,
            "schema": schema,
        },
    }
    assert captured.get("service_tier") != "on_demand"
    assert captured["max_completion_tokens"] == 3000
    assert captured["reasoning_effort"] == "low"


def _gemini_provider(max_requests_per_run: int = 1) -> SelectedProvider:
    return SelectedProvider(
        name="gemini",
        definition=ProviderDefinition(
            name="gemini",
            api_key_env="GEMINI_API_KEY",
            max_requests_per_run=max_requests_per_run,
        ),
        live_api_enabled=True,
    )


def test_gemini_request_sends_api_key_in_header_not_url(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_post(url, body, *, headers, timeout_seconds):
        captured["url"] = url
        captured["headers"] = headers
        captured["body"] = body
        return {"candidates": [{"content": {"parts": [{"text": "{}"}]}}]}

    monkeypatch.setenv("GEMINI_API_KEY", "top-secret")
    monkeypatch.setattr("trading_advisor.llm.providers._post_json", fake_post)

    _request_gemini(_gemini_provider(), prompt="分析", model="gemini-2.5-flash", timeout_seconds=30)

    assert "top-secret" not in str(captured["url"])
    assert captured["headers"]["x-goog-api-key"] == "top-secret"


def test_gemini_request_sets_temperature_and_max_output_tokens(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_post(url, body, *, headers, timeout_seconds):
        captured.update(body)
        return {"candidates": [{"content": {"parts": [{"text": "{}"}]}}]}

    monkeypatch.setenv("GEMINI_API_KEY", "secret")
    monkeypatch.setattr("trading_advisor.llm.providers._post_json", fake_post)

    _request_gemini(_gemini_provider(), prompt="分析", model="gemini-2.5-flash", timeout_seconds=30)

    config = captured["generationConfig"]
    assert config["temperature"] == 0.1
    assert config["maxOutputTokens"] == 16384
    assert "responseMimeType" not in config


def test_gemini_request_attaches_converted_response_schema_when_provided(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_post(url, body, *, headers, timeout_seconds):
        captured.update(body)
        return {"candidates": [{"content": {"parts": [{"text": "{}"}]}}]}

    monkeypatch.setenv("GEMINI_API_KEY", "secret")
    monkeypatch.setattr("trading_advisor.llm.providers._post_json", fake_post)
    schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {"symbol": {"type": "string"}},
        "required": ["symbol"],
    }

    _request_gemini(
        _gemini_provider(),
        prompt="分析",
        model="gemini-2.5-flash",
        timeout_seconds=30,
        json_schema=schema,
    )

    config = captured["generationConfig"]
    assert config["responseMimeType"] == "application/json"
    assert config["responseSchema"] == {
        "type": "object",
        "properties": {"symbol": {"type": "string"}},
        "required": ["symbol"],
    }


def test_request_synthesis_text_forwards_json_schema_to_gemini(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_post(url, body, *, headers, timeout_seconds):
        captured.update(body)
        return {"candidates": [{"content": {"parts": [{"text": "{}"}]}}]}

    monkeypatch.setenv("GEMINI_API_KEY", "secret")
    monkeypatch.setattr("trading_advisor.llm.providers._post_json", fake_post)
    schema = {"type": "object", "properties": {}, "required": []}

    request_synthesis_text(
        _gemini_provider(),
        prompt="分析",
        model="gemini-2.5-flash",
        json_schema=schema,
    )

    assert "responseSchema" in captured["generationConfig"]


def test_gemini_response_schema_strips_additional_properties_recursively() -> None:
    schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"name": {"type": "string"}},
                },
            }
        },
    }

    converted = gemini_response_schema(schema)

    assert "additionalProperties" not in converted
    assert "additionalProperties" not in converted["properties"]["items"]["items"]
    assert converted["properties"]["items"]["items"]["properties"]["name"] == {"type": "string"}


def test_gemini_response_schema_resolves_refs_against_defs() -> None:
    schema = {
        "type": "object",
        "$defs": {"source_id": {"type": "string", "maxLength": 160}},
        "properties": {
            "source_ids": {
                "type": "array",
                "items": {"$ref": "#/$defs/source_id"},
            }
        },
    }

    converted = gemini_response_schema(schema)

    assert converted["properties"]["source_ids"]["items"] == {
        "type": "string",
        "maxLength": 160,
    }
    assert "$ref" not in converted["properties"]["source_ids"]
    assert "$defs" not in converted


def test_gemini_response_schema_drops_unsupported_keywords() -> None:
    schema = {"type": "string", "$ref": "#/$defs/Foo", "const": "bar"}

    converted = gemini_response_schema(schema)

    assert converted == {"type": "string"}


def test_extract_gemini_text_raises_on_blocked_prompt() -> None:
    with pytest.raises(ProviderCallError, match="blocked"):
        _extract_gemini_text({"promptFeedback": {"blockReason": "SAFETY"}})


def test_extract_gemini_text_raises_on_empty_candidates() -> None:
    with pytest.raises(ProviderCallError, match="candidates"):
        _extract_gemini_text({"candidates": []})


def test_extract_gemini_text_raises_on_max_tokens_finish_reason() -> None:
    with pytest.raises(ProviderCallError, match="MAX_TOKENS"):
        _extract_gemini_text(
            {"candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": []}}]}
        )


def test_extract_gemini_text_raises_on_safety_finish_reason() -> None:
    with pytest.raises(ProviderCallError, match="SAFETY"):
        _extract_gemini_text({"candidates": [{"finishReason": "SAFETY", "content": {"parts": []}}]})


def test_extract_gemini_text_returns_text_on_success() -> None:
    text = _extract_gemini_text(
        {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "hello"}]}}]}
    )

    assert text == "hello"


def test_gemini_fallback_chain_falls_back_to_groq_when_gemini_fails(monkeypatch) -> None:
    # Simulates investment_synthesis.py's fallback: try gemini, catch
    # ProviderCallError, retry with groq.
    calls: list[str] = []

    def fake_post(url, body, *, headers, timeout_seconds):
        if "generativelanguage" in url:
            calls.append("gemini")
            raise ProviderCallError("Gemini blocked the prompt: SAFETY")
        calls.append("groq")
        return {"choices": [{"message": {"content": "{}"}}]}

    monkeypatch.setenv("GEMINI_API_KEY", "secret")
    monkeypatch.setenv("GROQ_API_KEY", "secret")
    monkeypatch.setattr("trading_advisor.llm.providers._post_json", fake_post)

    groq_provider = SelectedProvider(
        name="groq",
        definition=ProviderDefinition(
            name="groq",
            api_key_env="GROQ_API_KEY",
            base_url="https://api.groq.com/openai/v1",
            max_requests_per_run=1,
        ),
        live_api_enabled=True,
    )

    try:
        request_synthesis_text(_gemini_provider(), prompt="分析", model="gemini-2.5-flash")
    except ProviderCallError:
        result = request_synthesis_text(groq_provider, prompt="分析", model="openai/gpt-oss-120b")
        assert result == "{}"

    assert calls == ["gemini", "groq"]
