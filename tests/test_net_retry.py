from urllib.error import HTTPError, URLError

import pytest

from trading_advisor.net.retry import RetryExhaustedError, RetryPolicy, call_with_retry


def _http_error(code: int, *, headers: dict[str, str] | None = None) -> HTTPError:
    return HTTPError("https://example.com", code, "error", headers or {}, None)


def test_succeeds_without_retry_when_first_call_works() -> None:
    calls = {"count": 0}

    def fn() -> str:
        calls["count"] += 1
        return "ok"

    result = call_with_retry(fn, sleep=lambda _seconds: None)

    assert result == "ok"
    assert calls["count"] == 1


def test_retries_on_retryable_http_status_then_succeeds() -> None:
    attempts = {"count": 0}

    def fn() -> str:
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise _http_error(503)
        return "ok"

    sleeps: list[float] = []
    result = call_with_retry(
        fn,
        policy=RetryPolicy(max_attempts=3),
        sleep=sleeps.append,
    )

    assert result == "ok"
    assert attempts["count"] == 3
    assert len(sleeps) == 2
    assert all(0 <= delay <= 30.0 for delay in sleeps)


def test_does_not_retry_non_retryable_http_status() -> None:
    attempts = {"count": 0}

    def fn() -> str:
        attempts["count"] += 1
        raise _http_error(404)

    with pytest.raises(HTTPError) as exc_info:
        call_with_retry(fn, sleep=lambda _seconds: None)

    assert exc_info.value.code == 404
    assert attempts["count"] == 1


def test_raises_last_exception_after_exhausting_attempts() -> None:
    attempts = {"count": 0}

    def fn() -> str:
        attempts["count"] += 1
        raise _http_error(500)

    with pytest.raises(HTTPError):
        call_with_retry(fn, policy=RetryPolicy(max_attempts=3), sleep=lambda _seconds: None)

    assert attempts["count"] == 3


def test_retries_on_connection_error_and_timeout() -> None:
    attempts = {"count": 0}

    def fn() -> str:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise URLError("connection refused")
        if attempts["count"] == 2:
            raise TimeoutError("timed out")
        return "ok"

    result = call_with_retry(fn, policy=RetryPolicy(max_attempts=3), sleep=lambda _seconds: None)

    assert result == "ok"
    assert attempts["count"] == 3


def test_honors_retry_after_header() -> None:
    attempts = {"count": 0}
    captured_delays: list[float] = []

    def fn() -> str:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise _http_error(429, headers={"Retry-After": "5"})
        return "ok"

    call_with_retry(
        fn,
        policy=RetryPolicy(max_attempts=2),
        sleep=captured_delays.append,
    )

    assert captured_delays == [5.0]


def test_retry_after_is_capped_at_max_delay() -> None:
    attempts = {"count": 0}
    captured_delays: list[float] = []

    def fn() -> str:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise _http_error(429, headers={"Retry-After": "9999"})
        return "ok"

    call_with_retry(
        fn,
        policy=RetryPolicy(max_attempts=2, max_delay=30.0),
        sleep=captured_delays.append,
    )

    assert captured_delays == [30.0]


def test_jitter_delay_never_exceeds_configured_ceiling() -> None:
    attempts = {"count": 0}
    captured_delays: list[float] = []

    def fn() -> str:
        attempts["count"] += 1
        if attempts["count"] < 5:
            raise _http_error(500)
        return "ok"

    call_with_retry(
        fn,
        policy=RetryPolicy(max_attempts=5, base_delay=1.0, max_delay=10.0),
        sleep=captured_delays.append,
    )

    # ceilings for attempts 0..3 are min(10, 1*2**n): 1, 2, 4, 8
    ceilings = [1.0, 2.0, 4.0, 8.0]
    assert len(captured_delays) == 4
    for delay, ceiling in zip(captured_delays, ceilings, strict=True):
        assert 0.0 <= delay <= ceiling


def test_retry_exhausted_error_is_an_oserror_subclass() -> None:
    assert issubclass(RetryExhaustedError, OSError)
