from __future__ import annotations

import argparse
import json
import os
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from trading_advisor.settings import load_env_file

DEFAULT_CANDIDATES = [
    "openai/gpt-oss-120b",
    "llama-3.3-70b-versatile",
    "openai/gpt-oss-20b",
    "llama-3.1-8b-instant",
    "qwen/qwen3-32b",
    "meta-llama/llama-4-scout-17b-16e-instruct",
]


@dataclass(frozen=True)
class HttpResult:
    status: int
    body: dict[str, object]


def main() -> None:
    parser = argparse.ArgumentParser(description="Check which Groq models work for this key.")
    parser.add_argument("--model", action="append", default=[])
    parser.add_argument("--timeout-seconds", type=int, default=20)
    args = parser.parse_args()

    load_env_file(Path(".env"))
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        raise SystemExit("GROQ_API_KEY is not set in .env or environment")

    candidates = args.model or DEFAULT_CANDIDATES
    models_result = get_models(api_key, timeout_seconds=args.timeout_seconds)
    available_ids = sorted(
        str(item.get("id"))
        for item in _list(models_result.body.get("data"))
        if isinstance(item, dict) and item.get("id")
    )

    print(f"Groq /models status: {models_result.status}")
    print("Available candidate models from /models:")
    for model in candidates:
        status = "listed" if model in available_ids else "not-listed"
        print(f"- {model}: {status}")

    print("\nChat completion probe:")
    for model in candidates:
        result = check_chat_completion(api_key, model, timeout_seconds=args.timeout_seconds)
        if result.status == 200:
            print(f"- {model}: ok")
        else:
            print(f"- {model}: failed status={result.status} body={json.dumps(result.body)}")


def get_models(api_key: str, *, timeout_seconds: int) -> HttpResult:
    return request_json(
        "https://api.groq.com/openai/v1/models",
        api_key=api_key,
        timeout_seconds=timeout_seconds,
    )


def check_chat_completion(api_key: str, model: str, *, timeout_seconds: int) -> HttpResult:
    return request_json(
        "https://api.groq.com/openai/v1/chat/completions",
        api_key=api_key,
        timeout_seconds=timeout_seconds,
        body={
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": (
                        "Return exactly this JSON and no other text: "
                        '{"executive_summary":"ok","key_points":["ok"],"risk_notes":["ok"]}'
                    ),
                }
            ],
            "temperature": 0,
            "max_tokens": 80,
        },
    )


def request_json(
    url: str,
    *,
    api_key: str,
    timeout_seconds: int,
    body: dict[str, object] | None = None,
) -> HttpResult:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = Request(
        url,
        data=data,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "trading-advisor/0.1",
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
