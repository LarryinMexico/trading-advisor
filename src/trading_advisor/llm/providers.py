from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from trading_advisor.net import RetryExhaustedError, RetryPolicy, call_with_retry
from trading_advisor.settings import ProviderConfig, ProviderDefinition


class ProviderCallError(RuntimeError):
    """Raised when an optional live LLM provider cannot return usable text."""


GROQ_MAX_COMPLETION_TOKENS = 3000
GEMINI_MAX_OUTPUT_TOKENS = 16384
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
_GEMINI_BLOCKING_FINISH_REASONS = frozenset(
    {"MAX_TOKENS", "SAFETY", "RECITATION", "PROHIBITED_CONTENT", "BLOCKLIST", "OTHER"}
)
_GEMINI_SUPPORTED_SCHEMA_KEYS = frozenset(
    {
        "type",
        "format",
        "description",
        "nullable",
        "enum",
        "maxItems",
        "minItems",
        "maxLength",
        "minLength",
        "properties",
        "required",
        "items",
    }
)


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
            json_schema=json_schema,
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
    json_schema: dict[str, object] | None = None,
) -> str:
    api_key = _required_env(provider.definition.api_key_env)
    model_name = _required_model(model)
    generation_config: dict[str, object] = {
        "temperature": 0.1,
        "maxOutputTokens": GEMINI_MAX_OUTPUT_TOKENS,
    }
    if json_schema is not None:
        generation_config["responseMimeType"] = "application/json"
        generation_config["responseSchema"] = gemini_response_schema(json_schema)
    body = {
        "contents": [
            {
                "parts": [
                    {"text": "Return only JSON that matches the requested schema.\n\n" + prompt}
                ]
            }
        ],
        "generationConfig": generation_config,
    }
    data = _post_json(
        f"{GEMINI_BASE_URL}/{model_name}:generateContent",
        body,
        # The API key rides in a header, not the URL, so it never leaks into
        # request logs or (if this URL is ever used as a cache key elsewhere)
        # a cache key.
        headers={"x-goog-api-key": api_key},
        timeout_seconds=timeout_seconds,
    )
    return _extract_gemini_text(data)


def _extract_gemini_text(data: dict[str, object]) -> str:
    prompt_feedback = data.get("promptFeedback")
    if isinstance(prompt_feedback, dict) and prompt_feedback.get("blockReason"):
        raise ProviderCallError(f"Gemini blocked the prompt: {prompt_feedback['blockReason']}")
    candidates = data.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise ProviderCallError("Gemini response did not include any candidates")
    candidate = candidates[0]
    if not isinstance(candidate, dict):
        raise ProviderCallError("Gemini response candidate was malformed")
    finish_reason = str(candidate.get("finishReason", ""))
    if finish_reason in _GEMINI_BLOCKING_FINISH_REASONS:
        raise ProviderCallError(f"Gemini generation stopped early: {finish_reason}")
    try:
        return str(candidate["content"]["parts"][0]["text"])
    except (KeyError, IndexError, TypeError) as exc:
        raise ProviderCallError("Gemini response did not include text content") from exc


def gemini_response_schema(
    schema: object,
    *,
    defs: dict[str, object] | None = None,
) -> object:
    """Convert a strict JSON Schema (built for Groq's `json_schema` mode)

    into Gemini's OpenAPI-3.0-subset `responseSchema`: resolves and inlines
    `$ref`/`$defs` (Gemini's schema subset doesn't support them at all) and
    drops `additionalProperties` and any other keyword Gemini doesn't
    recognize, recursing into `properties`/`items`. If Gemini still rejects
    the converted schema as too complex, callers should retry without
    `json_schema` (schema-in-prompt only) and rely on the existing Python
    validation layer -- this function does not attempt that fallback itself.
    """
    if isinstance(schema, dict) and isinstance(schema.get("$defs"), dict):
        defs = schema["$defs"]
    if not isinstance(schema, dict):
        return schema
    ref = schema.get("$ref")
    if isinstance(ref, str) and defs is not None:
        resolved = defs.get(ref.rsplit("/", 1)[-1])
        if resolved is not None:
            return gemini_response_schema(resolved, defs=defs)
    converted: dict[str, object] = {}
    for key, value in schema.items():
        if key not in _GEMINI_SUPPORTED_SCHEMA_KEYS:
            continue
        if key == "properties" and isinstance(value, dict):
            converted[key] = {
                name: gemini_response_schema(sub, defs=defs) for name, sub in value.items()
            }
        elif key == "items":
            converted[key] = gemini_response_schema(value, defs=defs)
        else:
            converted[key] = value
    return converted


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
    request_headers = {
        "Content-Type": "application/json",
        "User-Agent": "trading-advisor/0.1",
        **headers,
    }
    data = json.dumps(body).encode("utf-8")

    def _do() -> dict[str, object]:
        request = Request(url, data=data, headers=request_headers, method="POST")
        with urlopen(request, timeout=timeout_seconds) as response:  # noqa: S310
            return json.loads(response.read().decode("utf-8"))

    try:
        return call_with_retry(_do, policy=RetryPolicy(), sleep=time.sleep)
    except HTTPError as exc:
        raise ProviderCallError(f"LLM provider request failed: {http_error_message(exc)}") from exc
    except (URLError, TimeoutError, json.JSONDecodeError, RetryExhaustedError) as exc:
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
