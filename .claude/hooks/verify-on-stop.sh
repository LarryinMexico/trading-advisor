#!/usr/bin/env bash
# Stop hook: refuse to end a turn while lint or tests are red.
#
# This is a strong nudge, not a hard gate -- Claude Code overrides a Stop hook
# after eight consecutive blocks. The `stop_hook_active` check below is the
# important part: without it, a hook that blocks on a failure it cannot fix
# builds a turn that can never end.
#
# Cheap to run here because the suite is offline and fixture-driven.
set -uo pipefail

payload=$(cat)

# Already inside a continuation this hook caused -- let the turn end.
if [ "$(printf '%s' "$payload" | jq -r '.stop_hook_active // false')" = "true" ]; then
  exit 0
fi

cd "$(printf '%s' "$payload" | jq -r '.cwd // "."')" 2>/dev/null || exit 0

# Only gate when there is something to gate on.
git diff --quiet && git diff --cached --quiet && [ -z "$(git ls-files --others --exclude-standard)" ] && exit 0

if ! lint=$(uv run ruff check . 2>&1); then
  printf 'Lint is red -- fix before finishing:\n%s\n' "$(printf '%s' "$lint" | tail -20)" >&2
  exit 2
fi

if ! tests=$(uv run pytest -q 2>&1); then
  printf 'Tests are red -- fix before finishing:\n%s\n' "$(printf '%s' "$tests" | tail -25)" >&2
  exit 2
fi

exit 0
