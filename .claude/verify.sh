#!/usr/bin/env bash
# Run by ~/.claude/hooks/verify-on-stop.sh before a turn ends, and by /ship before a PR.
# Keep it under ~60s; the Stop hook times out at 180s. Live-API checks
# (check_live_sources.py, check_llm_models.py, --use-live-data runs) never belong here.
#
# Some pipeline tests call load_env_file(".env"), which the Bash sandbox denies, so under
# /ship this fails with "Operation not permitted: .env". That is the sandbox, not the code.
set -euo pipefail
# The repo this script lives in, not the caller's working directory.
cd "$(dirname "$0")/.."
uv run ruff check .
uv run ruff format --check .
uv run pytest -q -x
