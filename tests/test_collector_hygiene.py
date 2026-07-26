"""Guards against silently-swallowed network failures creeping back into collectors.

Every collector network call must go through trading_advisor.net (which
raises typed, retryable exceptions), and must be caught with specific
exception types -- never a bare `except Exception`, which previously masked
real bugs as "the network is down" (e.g. Finnhub's request_finnhub_json).
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COLLECTORS_DIR = ROOT / "src/trading_advisor/collectors"

_BARE_EXCEPT_EXCEPTION = re.compile(r"except\s+Exception\b")


def test_collectors_never_use_a_bare_except_exception() -> None:
    offenders = [
        path.relative_to(ROOT)
        for path in sorted(COLLECTORS_DIR.glob("*.py"))
        if _BARE_EXCEPT_EXCEPTION.search(path.read_text(encoding="utf-8"))
    ]

    assert not offenders, (
        "Collectors must catch specific exception types, not `except Exception`: "
        f"{[str(path) for path in offenders]}"
    )
