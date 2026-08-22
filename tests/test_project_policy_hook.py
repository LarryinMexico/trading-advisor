"""Regression tests for the project-policy PreToolUse guard.

The guard enforces three CLAUDE.md rules that were previously advisory only:
watchlist.yml is user-owned, live-data/LLM flags spend metered credits, and
project Python runs through uv. Like the credential guard, it fails silently --
a broken version exits 0 and nothing signals that enforcement stopped -- so both
directions are covered here. Over-blocking matters as much as under-blocking: a
guard that rejects `uv run pytest` gets switched off, which is the same outcome
as having no guard.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / ".claude" / "hooks" / "project-policy.sh"

BLOCKED = 2
ALLOWED = 0

pytestmark = pytest.mark.skipif(
    shutil.which("jq") is None, reason="guard shells out to jq to parse hook input"
)


def run_guard(payload: dict[str, object]) -> int:
    result = subprocess.run(
        ["bash", str(HOOK)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
    )
    return result.returncode


def bash_call(command: str) -> dict[str, object]:
    return {"tool_name": "Bash", "tool_input": {"command": command}}


def write_call(file_path: str) -> dict[str, object]:
    return {"tool_name": "Write", "tool_input": {"file_path": file_path}}


@pytest.mark.parametrize(
    ("name", "payload", "expected"),
    [
        # --- user-owned config ---
        ("write watchlist", write_call(str(ROOT / "config/watchlist.yml")), BLOCKED),
        ("write symbols", write_call(str(ROOT / "config/symbols.yml")), ALLOWED),
        ("write source file", write_call(str(ROOT / "src/trading_advisor/db.py")), ALLOWED),
        # --- metered spending ---
        ("live data run", bash_call("uv run python scripts/run_daily.py --use-live-data"), BLOCKED),
        ("llm run", bash_call("uv run python scripts/run_weekly.py --use-llm"), BLOCKED),
        ("backfill", bash_call("uv run python scripts/backfill_history.py"), BLOCKED),
        # A commit message or grep that merely names a flag must not be blocked --
        # an earlier commit in this repo legitimately mentions one in its message.
        ("commit naming flag", bash_call('git commit -m "document --use-llm"'), ALLOWED),
        ("grep for flag", bash_call("grep -rn -- --use-live-data docs/"), ALLOWED),
        # --- uv enforcement ---
        ("pip install", bash_call("pip install httpx"), BLOCKED),
        ("bare pytest", bash_call("pytest -q"), BLOCKED),
        ("bare ruff", bash_call("ruff check ."), BLOCKED),
        ("bare python script", bash_call("python scripts/report_status.py out.json"), BLOCKED),
        (
            "bare python module",
            bash_call("python -m trading_advisor.pipelines.daily_report"),
            BLOCKED,
        ),
        ("uv run pytest", bash_call("uv run pytest -q"), ALLOWED),
        ("uv run ruff", bash_call("uv run ruff check ."), ALLOWED),
        (
            "uv run module",
            bash_call("uv run python -m trading_advisor.pipelines.sample_report"),
            ALLOWED,
        ),
        ("uv add", bash_call("uv add httpx"), ALLOWED),
        # A standalone snippet does not touch project dependencies.
        ("python3 -c snippet", bash_call('python3 -c "print(1)"'), ALLOWED),
        # --- unrelated commands stay untouched ---
        ("git status", bash_call("git status --porcelain"), ALLOWED),
        ("ls", bash_call("ls -la"), ALLOWED),
    ],
)
def test_guard_decision(name: str, payload: dict[str, object], expected: int) -> None:
    assert run_guard(payload) == expected, name


def test_guard_script_is_executable() -> None:
    assert HOOK.exists(), f"guard missing at {HOOK}"
    assert HOOK.stat().st_mode & 0o111, "guard must be executable to run as a hook"
