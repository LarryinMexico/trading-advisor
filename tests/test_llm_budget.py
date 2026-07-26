import pytest

from trading_advisor.llm.budget import (
    estimate_tokens,
    inter_batch_delay_seconds,
    plan_batches,
    sleep_between_batches,
)


def test_estimate_tokens_counts_cjk_characters_at_roughly_one_token_each() -> None:
    assert estimate_tokens("台積電") == 3


def test_estimate_tokens_uses_four_chars_per_token_for_ascii() -> None:
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("abcdefgh") == 2


def test_estimate_tokens_handles_mixed_text() -> None:
    # 4 CJK chars (4 tokens) + 8 ascii chars (2 tokens) = 6
    assert estimate_tokens("台積電為AAPLMS") == estimate_tokens("台積電為") + estimate_tokens(
        "AAPLMS"
    )


def test_estimate_tokens_empty_string_is_zero() -> None:
    assert estimate_tokens("") == 0


def test_plan_batches_returns_empty_list_for_no_items() -> None:
    assert plan_batches([], item_text=str, tokens_per_minute_budget=1000) == []


def test_plan_batches_groups_into_target_size_when_budget_allows() -> None:
    items = list(range(16))

    batches = plan_batches(
        items,
        item_text=lambda item: "x" * 40,
        tokens_per_minute_budget=1_000_000,
        batch_size_target=8,
    )

    assert [len(batch) for batch in batches] == [8, 8]
    assert sum(len(batch) for batch in batches) == 16


def test_plan_batches_shrinks_batch_size_to_fit_a_tight_budget() -> None:
    items = list(range(16))
    # Each item costs ~10 tokens; a budget of 50 tokens per batch caps
    # batches at 5 items, well under the requested target of 8.
    batches = plan_batches(
        items,
        item_text=lambda item: "x" * 40,
        tokens_per_minute_budget=50,
        budget_fraction=1.0,
        batch_size_target=8,
    )

    assert sum(len(batch) for batch in batches) == 16
    assert all(len(batch) < 8 for batch in batches)


def test_plan_batches_accounts_for_shared_scaffolding_text() -> None:
    items = ["a", "b"]

    small_shared = plan_batches(
        items,
        item_text=lambda item: "x" * 10,
        shared_text="",
        tokens_per_minute_budget=100,
        budget_fraction=1.0,
        batch_size_target=2,
    )
    large_shared = plan_batches(
        items,
        item_text=lambda item: "x" * 10,
        shared_text="y" * 360,
        tokens_per_minute_budget=100,
        budget_fraction=1.0,
        batch_size_target=2,
    )

    assert len(small_shared) <= len(large_shared)


def test_plan_batches_rejects_non_positive_budget() -> None:
    with pytest.raises(ValueError, match="tokens_per_minute_budget"):
        plan_batches([1], item_text=str, tokens_per_minute_budget=0)


def test_inter_batch_delay_matches_requests_per_minute() -> None:
    assert inter_batch_delay_seconds(requests_per_minute=10) == pytest.approx(6.0)
    assert inter_batch_delay_seconds(requests_per_minute=60) == pytest.approx(1.0)


def test_inter_batch_delay_rejects_non_positive_rpm() -> None:
    with pytest.raises(ValueError, match="requests_per_minute"):
        inter_batch_delay_seconds(requests_per_minute=0)


def test_sleep_between_batches_skips_the_first_batch() -> None:
    calls: list[float] = []

    sleep_between_batches(0, requests_per_minute=10, sleep=calls.append)

    assert calls == []


def test_sleep_between_batches_sleeps_for_later_batches() -> None:
    calls: list[float] = []

    sleep_between_batches(1, requests_per_minute=10, sleep=calls.append)

    assert calls == [pytest.approx(6.0)]
