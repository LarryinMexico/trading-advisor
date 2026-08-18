"""Regression tests for the PreToolUse credential guard (.claude/hooks/protect-secrets.sh).

The guard blocks agent tool calls that would print `.env` values into a session
transcript. Its failure mode is silent -- a broken guard still exits 0, so the
agent keeps working and nothing signals that protection has stopped. These cases
cover both directions: the dumps that must stay blocked, and the safe idioms that
must keep working (an over-blocking guard gets disabled, which is the same
outcome as no guard).
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / ".claude" / "hooks" / "protect-secrets.sh"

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
        # Dumping the real .env leaks every provider key and the SMTP password.
        ("cat dotenv", bash_call("cat .env"), BLOCKED),
        # `env` with no arguments dumps the whole environment, credentials included.
        ("bare env", bash_call("env"), BLOCKED),
        # Echoing a credential-shaped variable writes its value to the transcript.
        ("echo api key", bash_call("echo $GROQ_API_KEY"), BLOCKED),
        # .env is the user's to edit; the agent should touch .env.example instead.
        ("write dotenv", write_call(str(ROOT / ".env")), BLOCKED),
        # .env.example holds variable names only -- reading it must stay allowed.
        ("cat dotenv example", bash_call("cat .env.example"), ALLOWED),
        # Listing variable names without values is the sanctioned idiom. It was
        # falsely blocked once, because `head` and `.env` both appeared in the
        # command even though `head` only ever saw grep's output.
        (
            "list names then page",
            bash_call("grep -oE '^[A-Za-z_]+=' .env | head -3"),
            ALLOWED,
        ),
    ],
)
def test_guard_decision(name: str, payload: dict[str, object], expected: int) -> None:
    assert run_guard(payload) == expected, name


def test_guard_script_is_executable() -> None:
    assert HOOK.exists(), f"guard missing at {HOOK}"
    assert HOOK.stat().st_mode & 0o111, "guard must be executable to run as a hook"
