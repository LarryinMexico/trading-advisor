from io import BytesIO
from urllib.error import HTTPError

from trading_advisor.llm.providers import (
    SelectedProvider,
    _request_groq,
    http_error_message,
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
    assert captured["max_completion_tokens"] == 2100
    assert captured["reasoning_effort"] == "low"
