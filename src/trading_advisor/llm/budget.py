"""Request/token budgeting for LLM providers with real rate limits.

Groq's free tier only ever gets one tight request per run, so the rest of
this codebase never needed to think about batching. Gemini's free tier has
a much larger context window but real per-minute request and token caps, so
feeding it all 16 watchlist tickers' full evidence in one call can blow the
TPM budget. This module estimates token usage and splits tickers into
batches that fit, plus the inter-batch spacing needed to stay under RPM.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass


def estimate_tokens(text: str) -> int:
    """Rough token count: CJK characters cost ~1 token each, everything else

    is estimated at ~4 characters per token (the usual ASCII rule of thumb).
    This is intentionally conservative (over-estimates) since it drives a
    safety budget, not a billing calculation.
    """
    cjk_count = sum(1 for character in text if _is_cjk(character))
    other_count = len(text) - cjk_count
    return cjk_count + (other_count + 3) // 4


def _is_cjk(character: str) -> bool:
    code_point = ord(character)
    return (
        0x4E00 <= code_point <= 0x9FFF  # CJK Unified Ideographs
        or 0x3400 <= code_point <= 0x4DBF  # CJK Extension A
        or 0x3040 <= code_point <= 0x30FF  # Hiragana + Katakana
        or 0xAC00 <= code_point <= 0xD7A3  # Hangul syllables
        or 0xFF00 <= code_point <= 0xFFEF  # Fullwidth forms
    )


@dataclass(frozen=True)
class Batch:
    items: list[str]
    estimated_tokens: int


def plan_batches[T](
    items: Sequence[T],
    *,
    item_text: Callable[[T], str],
    shared_text: str = "",
    tokens_per_minute_budget: int,
    batch_size_target: int = 8,
    budget_fraction: float = 0.6,
) -> list[list[T]]:
    """Split `items` (ticker payload fragments) into batches that each stay

    under `budget_fraction` of `tokens_per_minute_budget`, starting from
    `batch_size_target` items per batch and shrinking if the estimate still
    doesn't fit. `shared_text` (the constant prompt scaffolding sent with
    every batch) is counted against every batch's estimate.
    """
    if not items:
        return []
    if tokens_per_minute_budget <= 0:
        raise ValueError("tokens_per_minute_budget must be positive")
    max_tokens_per_batch = max(1, int(tokens_per_minute_budget * budget_fraction))
    shared_tokens = estimate_tokens(shared_text)

    batches: list[list[T]] = []
    remaining = list(items)
    while remaining:
        size = min(batch_size_target, len(remaining))
        while size > 1:
            candidate = remaining[:size]
            candidate_tokens = shared_tokens + sum(
                estimate_tokens(item_text(item)) for item in candidate
            )
            if candidate_tokens <= max_tokens_per_batch:
                break
            size -= 1
        batches.append(remaining[:size])
        remaining = remaining[size:]
    return batches


def inter_batch_delay_seconds(*, requests_per_minute: int) -> float:
    """Minimum spacing between consecutive batch requests to stay under RPM."""
    if requests_per_minute <= 0:
        raise ValueError("requests_per_minute must be positive")
    return 60.0 / requests_per_minute


def sleep_between_batches(
    batch_count: int,
    *,
    requests_per_minute: int,
    sleep: Callable[[float], object] = time.sleep,
) -> None:
    """Call before each batch after the first to respect RPM."""
    if batch_count <= 0:
        return
    sleep(inter_batch_delay_seconds(requests_per_minute=requests_per_minute))
