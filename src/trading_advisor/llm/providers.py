from __future__ import annotations

import json
import os
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from trading_advisor.settings import ProviderConfig, ProviderDefinition


class ProviderCallError(RuntimeError):
    """Raised when an optional live LLM provider cannot return usable text."""


GROQ_MAX_COMPLETION_TOKENS = 3000


@dataclass(frozen=True)
class SelectedProvider:
    name: str
    definition: ProviderDefinition
    live_api_enabled: bool

    @property
    def can_call_live_api(self) -> bool:
        return self.live_api_enabled and self.definition.max_requests_per_run > 0


def select_default_provider(config: ProviderConfig) -> SelectedProvider:
    return SelectedProvider(
        name=config.default_llm_provider,
        definition=config.providers[config.default_llm_provider],
        live_api_enabled=config.live_api_enabled,
    )


def select_provider(config: ProviderConfig, name: str | None = None) -> SelectedProvider:
    provider_name = name or config.default_llm_provider
    if provider_name not in config.providers:
        raise ValueError(f"provider {provider_name!r} is not configured")
    return SelectedProvider(
        name=provider_name,
        definition=config.providers[provider_name],
        live_api_enabled=config.live_api_enabled,
    )


def request_synthesis_text(
    provider: SelectedProvider,
    *,
    prompt: str,
    model: str | None,
    timeout_seconds: int = 30,
    json_schema: dict[str, object] | None = None,
) -> str:
    if not provider.can_call_live_api:
        raise ProviderCallError("live LLM provider disabled")
    if provider.name == "groq":
        return _request_groq(
            provider,
            prompt=prompt,
            model=model,
            timeout_seconds=timeout_seconds,
            json_schema=json_schema,
        )
    if provider.name == "gemini":
        return _request_gemini(
            provider,
            prompt=prompt,
            model=model,
            timeout_seconds=timeout_seconds,
        )
    if provider.name == "ollama":
        return _request_ollama(
            provider,
            prompt=prompt,
            model=model,
            timeout_seconds=timeout_seconds,
        )
    raise ProviderCallError(f"unsupported LLM provider: {provider.name}")


def _request_groq(
    provider: SelectedProvider,
    *,
    prompt: str,
    model: str | None,
    timeout_seconds: int,
    json_schema: dict[str, object] | None = None,
) -> str:
    api_key = _required_env(provider.definition.api_key_env)
    model_name = _required_model(model)
    base_url = (provider.definition.base_url or "https://api.groq.com/openai/v1").rstrip("/")
    body = {
        "model": model_name,
        "max_completion_tokens": GROQ_MAX_COMPLETION_TOKENS,
        "reasoning_effort": "low",
        "messages": [
            {
                "role": "system",
                "content": (
                    "Return only JSON that matches the requested schema. "
                    "Act as a US equity and cross-asset strategist, fundamental analyst, "
                    "and risk officer. Do not provide execution, sizing, or allocation."
                ),
            },
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.1,
    }
    if json_schema is not None:
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": "investment_synthesis",
                "strict": True,
                "schema": json_schema,
            },
        }
    data = _post_json(
        f"{base_url}/chat/completions",
        body,
        headers={"Authorization": f"Bearer {api_key}"},
        timeout_seconds=timeout_seconds,
    )
    try:
        return str(data["choices"][0]["message"]["content"])
    except (KeyError, IndexError, TypeError) as exc:
        raise ProviderCallError("Groq response did not include message content") from exc


def _request_gemini(
    provider: SelectedProvider,
    *,
    prompt: str,
    model: str | None,
    timeout_seconds: int,
) -> str:
    api_key = _required_env(provider.definition.api_key_env)
    model_name = _required_model(model)
    body = {
        "contents": [
            {
                "parts": [
                    {"text": "Return only JSON that matches the requested schema.\n\n" + prompt}
                ]
            }
        ],
        "generationConfig": {"temperature": 0.1},
    }
    data = _post_json(
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model_name}:generateContent?key={api_key}",
        body,
        headers={},
        timeout_seconds=timeout_seconds,
    )
    try:
        return str(data["candidates"][0]["content"]["parts"][0]["text"])
    except (KeyError, IndexError, TypeError) as exc:
        raise ProviderCallError("Gemini response did not include text content") from exc


def _request_ollama(
    provider: SelectedProvider,
    *,
    prompt: str,
    model: str | None,
    timeout_seconds: int,
) -> str:
    model_name = _required_model(model)
    base_url = os.environ.get(provider.definition.base_url_env or "", "http://localhost:11434")
    body = {
        "model": model_name,
        "prompt": "Return only JSON that matches the requested schema.\n\n" + prompt,
        "stream": False,
        "options": {"temperature": 0.1},
    }
    data = _post_json(
        f"{base_url.rstrip('/')}/api/generate",
        body,
        headers={},
        timeout_seconds=timeout_seconds,
    )
    try:
        return str(data["response"])
    except KeyError as exc:
        raise ProviderCallError("Ollama response did not include response text") from exc


def _post_json(
    url: str,
    body: dict[str, object],
    *,
    headers: dict[str, str],
    timeout_seconds: int,
) -> dict[str, object]:
    request = Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "User-Agent": "trading-advisor/0.1",
            **headers,
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout_seconds) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise ProviderCallError(f"LLM provider request failed: {http_error_message(exc)}") from exc
    except (URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise ProviderCallError(f"LLM provider request failed: {exc}") from exc


def _required_env(name: str | None) -> str:
    if not name:
        raise ProviderCallError("provider API key environment variable is not configured")
    value = os.environ.get(name)
    if not value:
        raise ProviderCallError(f"{name} is not set")
    return value


def http_error_message(error: HTTPError) -> str:
    body_text = error.read().decode("utf-8", errors="replace")
    provider_message = _provider_error_message(body_text)
    if provider_message:
        return f"HTTP Error {error.code}: {provider_message}"
    return f"HTTP Error {error.code}: {body_text or error.reason}"


def _provider_error_message(body_text: str) -> str | None:
    try:
        body = json.loads(body_text)
    except json.JSONDecodeError:
        return None
    if not isinstance(body, dict):
        return None
    error = body.get("error")
    if not isinstance(error, dict):
        return None
    message = error.get("message")
    if not message:
        return None
    diagnostic = _failed_generation_diagnostic(error.get("failed_generation"))
    return f"{message} {diagnostic}" if diagnostic else str(message)


def _failed_generation_diagnostic(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    details = [f"failed_generation_chars={len(value)}"]
    try:
        generated = json.loads(value)
    except json.JSONDecodeError as exc:
        details.extend(
            [
                "failed_generation_json=false",
                f"json_error_position={exc.pos}",
            ]
        )
    else:
        details.append("failed_generation_json=true")
        if isinstance(generated, dict):
            details.append("fields=" + ",".join(sorted(str(field) for field in generated)))
        else:
            details.append(f"json_type={type(generated).__name__}")
    return "(" + "; ".join(details) + ")"


def _required_model(model: str | None) -> str:
    model_name = model or os.environ.get("LLM_MODEL_REPORT") or os.environ.get("LLM_MODEL_SMALL")
    if not model_name:
        raise ProviderCallError("LLM model is not configured")
    return model_name
