from __future__ import annotations

import pytest

from trading_advisor.reports.diffing import (
    EvidenceChange,
    ScoreMove,
    StanceChange,
    UpcomingEarnings,
    diff_payloads,
)


def _payload(
    *,
    report_date: str = "2026-07-10",
    tickers: list[dict[str, object]] | None = None,
    per_ticker: list[dict[str, object]] | None = None,
    upcoming_events: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "report_date": report_date,
        "tickers": tickers or [],
    }
    if per_ticker is not None:
        payload["investment_synthesis"] = {"per_ticker": per_ticker}
    if upcoming_events is not None:
        payload["upcoming_events"] = upcoming_events
    return payload


def test_first_report_has_no_previous_payload() -> None:
    change_set = diff_payloads(_payload(), None)

    assert change_set.is_first_report is True
    assert change_set.has_changes is False


def test_no_previous_ticker_data_produces_no_changes() -> None:
    current = _payload(tickers=[{"symbol": "AAPL", "stance": "buy", "score": 40}])
    previous = _payload(tickers=[])

    change_set = diff_payloads(current, previous)

    assert change_set.is_first_report is False
    assert change_set.has_changes is False


@pytest.mark.parametrize(
    ("previous_stance", "current_stance", "expect_change"),
    [
        ("watch", "buy", True),
        ("buy", "buy", False),
        ("sell", "watch", True),
    ],
)
def test_stance_change_detection(
    previous_stance: str,
    current_stance: str,
    expect_change: bool,
) -> None:
    current = _payload(tickers=[{"symbol": "AAPL", "stance": current_stance, "score": 10}])
    previous = _payload(tickers=[{"symbol": "AAPL", "stance": previous_stance, "score": 10}])

    change_set = diff_payloads(current, previous)

    if expect_change:
        assert change_set.stance_changes == [
            StanceChange(
                symbol="AAPL", previous_stance=previous_stance, current_stance=current_stance
            )
        ]
    else:
        assert change_set.stance_changes == []


def test_stance_change_prefers_quant_stance_over_stance() -> None:
    current = _payload(
        tickers=[{"symbol": "AAPL", "stance": "buy", "quant_stance": "watch", "score": 10}]
    )
    previous = _payload(
        tickers=[{"symbol": "AAPL", "stance": "buy", "quant_stance": "buy", "score": 10}]
    )

    change_set = diff_payloads(current, previous)

    assert change_set.stance_changes == [
        StanceChange(symbol="AAPL", previous_stance="buy", current_stance="watch")
    ]


@pytest.mark.parametrize(
    ("previous_score", "current_score", "expect_move"),
    [
        (10.0, 30.0, True),
        (10.0, 24.0, False),
        (10.0, 25.0, True),
        (-40.0, -10.0, True),
    ],
)
def test_score_move_threshold(
    previous_score: float,
    current_score: float,
    expect_move: bool,
) -> None:
    current = _payload(tickers=[{"symbol": "MSFT", "stance": "watch", "score": current_score}])
    previous = _payload(tickers=[{"symbol": "MSFT", "stance": "watch", "score": previous_score}])

    change_set = diff_payloads(current, previous)

    if expect_move:
        assert change_set.score_moves == [
            ScoreMove(
                symbol="MSFT",
                previous_score=previous_score,
                current_score=current_score,
                delta=current_score - previous_score,
            )
        ]
    else:
        assert change_set.score_moves == []


def test_score_moves_are_sorted_by_absolute_delta_descending() -> None:
    current = _payload(
        tickers=[
            {"symbol": "A", "stance": "watch", "score": 20.0},
            {"symbol": "B", "stance": "watch", "score": 50.0},
        ]
    )
    previous = _payload(
        tickers=[
            {"symbol": "A", "stance": "watch", "score": 0.0},
            {"symbol": "B", "stance": "watch", "score": 0.0},
        ]
    )

    change_set = diff_payloads(current, previous)

    assert [move.symbol for move in change_set.score_moves] == ["B", "A"]


def test_missing_or_non_numeric_scores_do_not_crash() -> None:
    current = _payload(tickers=[{"symbol": "AAPL", "stance": "watch", "score": None}])
    previous = _payload(tickers=[{"symbol": "AAPL", "stance": "watch"}])

    change_set = diff_payloads(current, previous)

    assert change_set.score_moves == []


@pytest.mark.parametrize(
    ("previous_status", "current_status", "expect_change"),
    [
        ("insufficient_evidence", "supported", True),
        ("supported", "insufficient_evidence", True),
        ("supported", "supported", False),
    ],
)
def test_evidence_status_change_detection(
    previous_status: str,
    current_status: str,
    expect_change: bool,
) -> None:
    current = _payload(per_ticker=[{"symbol": "AAPL", "status": current_status}])
    previous = _payload(per_ticker=[{"symbol": "AAPL", "status": previous_status}])

    change_set = diff_payloads(current, previous)

    if expect_change:
        assert change_set.evidence_changes == [
            EvidenceChange(
                symbol="AAPL",
                previous_status=previous_status,
                current_status=current_status,
            )
        ]
    else:
        assert change_set.evidence_changes == []


def test_new_earnings_within_lookout_window_is_flagged() -> None:
    current = _payload(
        report_date="2026-07-10",
        upcoming_events=[
            {
                "id": "finnhub-aapl-earnings",
                "date": "2026-07-12",
                "event_type": "earnings",
                "title": "AAPL Q3 earnings",
                "symbols": ["AAPL"],
            }
        ],
    )
    previous = _payload(report_date="2026-07-09", upcoming_events=[])

    change_set = diff_payloads(current, previous)

    assert change_set.new_earnings == [
        UpcomingEarnings(symbol="AAPL", event_date="2026-07-12", title="AAPL Q3 earnings")
    ]


def test_earnings_outside_lookout_window_is_not_flagged() -> None:
    current = _payload(
        report_date="2026-07-10",
        upcoming_events=[
            {
                "id": "finnhub-aapl-earnings",
                "date": "2026-07-20",
                "event_type": "earnings",
                "title": "AAPL Q3 earnings",
                "symbols": ["AAPL"],
            }
        ],
    )
    previous = _payload(report_date="2026-07-09", upcoming_events=[])

    change_set = diff_payloads(current, previous)

    assert change_set.new_earnings == []


def test_earnings_already_seen_in_previous_report_is_not_flagged_again() -> None:
    event = {
        "id": "finnhub-aapl-earnings",
        "date": "2026-07-12",
        "event_type": "earnings",
        "title": "AAPL Q3 earnings",
        "symbols": ["AAPL"],
    }
    current = _payload(report_date="2026-07-10", upcoming_events=[event])
    previous = _payload(report_date="2026-07-09", upcoming_events=[event])

    change_set = diff_payloads(current, previous)

    assert change_set.new_earnings == []


def test_non_earnings_events_are_ignored() -> None:
    current = _payload(
        report_date="2026-07-10",
        upcoming_events=[
            {
                "id": "bls-ppi",
                "date": "2026-07-11",
                "event_type": "macro_release",
                "title": "PPI release",
                "symbols": [],
            }
        ],
    )
    previous = _payload(report_date="2026-07-09", upcoming_events=[])

    change_set = diff_payloads(current, previous)

    assert change_set.new_earnings == []


def test_change_set_has_changes_reflects_any_category() -> None:
    quiet = diff_payloads(
        _payload(tickers=[{"symbol": "AAPL", "stance": "watch", "score": 10.0}]),
        _payload(tickers=[{"symbol": "AAPL", "stance": "watch", "score": 10.0}]),
    )

    assert quiet.is_first_report is False
    assert quiet.has_changes is False
