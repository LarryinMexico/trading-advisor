from __future__ import annotations

import re


class GuardrailViolation(ValueError):
    """Raised when report text crosses the research-only project boundary."""


PROHIBITED_PATTERNS = [
    re.compile(r"\b(place|submit|send)\s+(a\s+)?(market|limit|stop)?\s*order\b", re.I),
    re.compile(r"\b(buy|sell)\s+\d+(\.\d+)?\s+(shares|contracts|lots)\b", re.I),
    re.compile(r"\ballocate\s+\d+(\.\d+)?%", re.I),
    re.compile(r"\bportfolio allocation\b", re.I),
    re.compile(r"\brebalance automatically\b", re.I),
    re.compile(r"\bbroker\s+api\b", re.I),
    re.compile(r"\bOPENAI_API_KEY\b", re.I),
    re.compile(r"\bOPENAI_PROJECT_ID\b", re.I),
]


def assert_no_prohibited_content(text: str) -> None:
    for pattern in PROHIBITED_PATTERNS:
        if pattern.search(text):
            raise GuardrailViolation(f"prohibited project-boundary content: {pattern.pattern}")
