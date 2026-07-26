"""Shared HTTP retry utility used by every network collector.

Every external provider in this project is one HTTP call away from a
transient failure (rate limiting, a dropped connection, a 5xx blip). Without
retries a single flaky request used to take down the whole collection step
for that provider. This module gives every collector a single, well-tested
retry path with full-jitter exponential backoff instead of each collector
re-inventing (or, previously, omitting) its own.
"""

from __future__ import annotations

import json
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

DEFAULT_RETRYABLE_HTTP_STATUS = frozenset({429, 500, 502, 503, 504})


@dataclass(frozen=True)
class RetryPolicy:
    """Backoff configuration for `call_with_retry`.

    Delays use full jitter: `uniform(0, min(max_delay, base_delay * 2**attempt))`.
    This avoids retry storms from many callers backing off in lockstep.
    """

    max_attempts: int = 3
    base_delay: float = 1.0
    max_delay: float = 30.0
    retryable_status_codes: frozenset[int] = field(default=DEFAULT_RETRYABLE_HTTP_STATUS)


DEFAULT_RETRY_POLICY = RetryPolicy()


class RetryExhaustedError(OSError):
    """Raised only if retries are exhausted without ever raising the underlying error.

    In practice `call_with_retry` re-raises the last underlying exception on the
    final attempt, so this is a defensive fallback and should not normally surface.
    Subclasses OSError so it is caught by the same `except (OSError, ...)` guards
    collectors already use around network calls.
    """


def _is_retryable(exc: Exception, *, policy: RetryPolicy) -> bool:
    if isinstance(exc, HTTPError):
        return exc.code in policy.retryable_status_codes
    if isinstance(exc, TimeoutError):
        return True
    if isinstance(exc, URLError):
        return True
    return False


def _retry_after_seconds(exc: Exception) -> float | None:
    if not isinstance(exc, HTTPError) or exc.headers is None:
        return None
    value = exc.headers.get("Retry-After")
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None


def _delay_for_attempt(attempt: int, *, policy: RetryPolicy, retry_after: float | None) -> float:
    if retry_after is not None:
        return min(retry_after, policy.max_delay)
    ceiling = min(policy.max_delay, policy.base_delay * (2**attempt))
    return random.uniform(0, ceiling)


def call_with_retry[T](
    fn: Callable[[], T],
    *,
    policy: RetryPolicy = DEFAULT_RETRY_POLICY,
    retryable: Callable[[Exception], bool] | None = None,
    sleep: Callable[[float], object] = time.sleep,
) -> T:
    """Call `fn`, retrying on transient network failures.

    `fn` takes no arguments; callers wrap the actual request in a closure.
    Non-retryable exceptions (4xx other than 429, parse errors, etc.) propagate
    immediately on the first attempt.
    """
    is_retryable = retryable or (lambda exc: _is_retryable(exc, policy=policy))
    last_exc: Exception | None = None
    for attempt in range(max(1, policy.max_attempts)):
        try:
            return fn()
        except Exception as exc:
            last_exc = exc
            is_last_attempt = attempt == policy.max_attempts - 1
            if is_last_attempt or not is_retryable(exc):
                raise
            delay = _delay_for_attempt(
                attempt, policy=policy, retry_after=_retry_after_seconds(exc)
            )
            sleep(delay)
    if last_exc is not None:
        raise RetryExhaustedError("retry attempts exhausted") from last_exc
    raise RetryExhaustedError("retry attempts exhausted")


def http_get_bytes(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
    policy: RetryPolicy = DEFAULT_RETRY_POLICY,
    sleep: Callable[[float], object] = time.sleep,
) -> bytes:
    """GET `url` with retry, returning the raw response body."""

    def _do() -> bytes:
        request = Request(url, headers=headers or {})
        with urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed http(s) URLs
            return response.read()

    return call_with_retry(_do, policy=policy, sleep=sleep)


def http_get_text(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
    encoding: str = "utf-8",
    policy: RetryPolicy = DEFAULT_RETRY_POLICY,
    sleep: Callable[[float], object] = time.sleep,
) -> str:
    """GET `url` with retry, decoding the response body as text."""
    return http_get_bytes(url, headers=headers, timeout=timeout, policy=policy, sleep=sleep).decode(
        encoding
    )


def http_get_json(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
    policy: RetryPolicy = DEFAULT_RETRY_POLICY,
    sleep: Callable[[float], object] = time.sleep,
) -> object:
    """GET `url` with retry, parsing the response body as JSON."""
    text = http_get_text(url, headers=headers, timeout=timeout, policy=policy, sleep=sleep)
    return json.loads(text)
