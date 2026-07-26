from __future__ import annotations

import argparse
import json
import os
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from trading_advisor.settings import load_env_file

GROQ_DEFAULT_CANDIDATES = [
    "openai/gpt-oss-120b",
    "llama-3.3-70b-versatile",
    "openai/gpt-oss-20b",
    "llama-3.1-8b-instant",
    "qwen/qwen3-32b",
    "meta-llama/llama-4-scout-17b-16e-instruct",
]
GEMINI_DEFAULT_CANDIDATES = [
    "gemini-3.5-flash",
    "gemini-3.1-flash-lite",
    # Older names kept as candidates since Google has been known to retire a
    # model for new API keys while existing keys keep working -- this script
    # is exactly how you find out which of these still work for your key.
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
]
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
_PROBE_PROMPT = (
    "Return exactly this JSON and no other text: "
    '{"executive_summary":"ok","key_points":["ok"],"risk_notes":["ok"]}'
)


@dataclass(frozen=True)
class HttpResult:
    status: int
    body: dict[str, object]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Check which Groq/Gemini models work for the configured API key(s)."
    )
    parser.add_argument("--provider", choices=["groq", "gemini"], action="append", default=[])
    parser.add_argument("--model", action="append", default=[])
    parser.add_argument("--timeout-seconds", type=int, default=20)
    args = parser.parse_args()

    load_env_file(Path(".env"))
    providers = args.provider or ["groq", "gemini"]
    ran_any = False
    for provider in providers:
        api_key = os.environ.get("GROQ_API_KEY" if provider == "groq" else "GEMINI_API_KEY")
        if not api_key:
            if args.provider:
                raise SystemExit(f"{provider.upper()}_API_KEY is not set in .env or environment")
            print(f"Skipping {provider}: API key not set.\n")
            continue
        ran_any = True
        candidates = args.model or (
            GROQ_DEFAULT_CANDIDATES if provider == "groq" else GEMINI_DEFAULT_CANDIDATES
        )
        print(f"=== {provider} ===")
        if provider == "groq":
            _check_groq(api_key, candidates, timeout_seconds=args.timeout_seconds)
        else:
            _check_gemini(api_key, candidates, timeout_seconds=args.timeout_seconds)
        print()
    if not ran_any:
        raise SystemExit("No provider API key is set (GROQ_API_KEY / GEMINI_API_KEY).")


def _check_groq(api_key: str, candidates: list[str], *, timeout_seconds: int) -> None:
    models_result = request_json(
        "https://api.groq.com/openai/v1/models",
        headers={"Authorization": f"Bearer {api_key}"},
        timeout_seconds=timeout_seconds,
    )
    available_ids = sorted(
        str(item.get("id"))
        for item in _list(models_result.body.get("data"))
        if isinstance(item, dict) and item.get("id")
    )
    print(f"/models status: {models_result.status}")
    print("Available candidate models from /models:")
    for model in candidates:
        status = "listed" if model in available_ids else "not-listed"
        print(f"- {model}: {status}")

    print("\nChat completion probe:")
    for model in candidates:
        result = request_json(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout_seconds=timeout_seconds,
            body={
                "model": model,
                "messages": [{"role": "user", "content": _PROBE_PROMPT}],
                "temperature": 0,
                "max_tokens": 80,
            },
        )
        if result.status == 200:
            print(f"- {model}: ok")
        else:
            print(f"- {model}: failed status={result.status} body={json.dumps(result.body)}")


def _check_gemini(api_key: str, candidates: list[str], *, timeout_seconds: int) -> None:
    models_result = request_json(
        GEMINI_BASE_URL,
        headers={"x-goog-api-key": api_key},
        timeout_seconds=timeout_seconds,
    )
    available_names = {
        str(item.get("name", "")).removeprefix("models/")
        for item in _list(models_result.body.get("models"))
        if isinstance(item, dict)
    }
    print(f"/models status: {models_result.status}")
    print("Available candidate models from /models:")
    for model in candidates:
        status = "listed" if model in available_names else "not-listed"
        print(f"- {model}: {status}")

    print("\ngenerateContent probe:")
    for model in candidates:
        result = request_json(
            f"{GEMINI_BASE_URL}/{model}:generateContent",
            headers={"x-goog-api-key": api_key},
            timeout_seconds=timeout_seconds,
            body={
                "contents": [{"parts": [{"text": _PROBE_PROMPT}]}],
                "generationConfig": {"temperature": 0, "maxOutputTokens": 80},
            },
        )
        if result.status == 200:
            print(f"- {model}: ok")
        else:
            print(f"- {model}: failed status={result.status} body={json.dumps(result.body)}")


def request_json(
    url: str,
    *,
    headers: dict[str, str],
    timeout_seconds: int,
    body: dict[str, object] | None = None,
) -> HttpResult:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "trading-advisor/0.1",
            **headers,
        },
        method="POST" if body is not None else "GET",
    )
    try:
        with urlopen(request, timeout=timeout_seconds) as response:
            return HttpResult(
                status=response.status,
                body=json.loads(response.read().decode("utf-8")),
            )
    except HTTPError as exc:
        return HttpResult(status=exc.code, body=_error_body(exc))
    except (URLError, TimeoutError, json.JSONDecodeError) as exc:
        return HttpResult(status=0, body={"error": {"message": str(exc)}})


def _error_body(exc: HTTPError) -> dict[str, object]:
    text = exc.read().decode("utf-8", errors="replace")
    try:
        body = json.loads(text)
    except json.JSONDecodeError:
        body = {"error": {"message": text}}
    return body if isinstance(body, dict) else {"error": {"message": text}}


def _list(value: object) -> list[object]:
    return value if isinstance(value, list) else []


if __name__ == "__main__":
    main()
