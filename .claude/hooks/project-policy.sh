#!/usr/bin/env bash
# PreToolUse guard for project policy. Companion to protect-secrets.sh, kept
# separate so a change here cannot regress the credential guard.
#
# Three rules, each enforcing something CLAUDE.md currently only asks for:
#   1. config/watchlist.yml is user-owned and must not be rewritten by an agent.
#   2. --use-live-data / --use-llm / backfill are the only paths that spend
#      metered provider credits. Everything else in this project is offline.
#   3. Project Python runs through uv, never a bare interpreter or pip.
#
# Exit 2 blocks the tool call; stderr is fed back as the reason.
set -uo pipefail

payload=$(cat)
tool=$(printf '%s' "$payload" | jq -r '.tool_name // ""')

block() { printf '%s\n' "$1" >&2; exit 2; }

# Split a command into pipeline segments so a match must be the segment's own
# command, not merely a substring somewhere on the line. The trailing newline
# matters: without it `read` drops the final (often only) segment.
segments() { printf '%s\n' "$1" | sed -E 's/[|;&]/\n/g'; }

case "$tool" in
  Edit|Write|NotebookEdit)
    path=$(printf '%s' "$payload" | jq -r '.tool_input.file_path // ""')
    case "$path" in
      */config/watchlist.yml)
        block "Blocked: config/watchlist.yml is user-owned (CLAUDE.md hard boundary).
Tell the user which symbols to add or remove and let them edit it."
        ;;
    esac
    ;;

  Bash)
    cmd=$(printf '%s' "$payload" | jq -r '.tool_input.command // ""')

    while IFS= read -r seg; do
      # 1. Spending gate -- the only commands that consume metered credits.
      #    Scoped to segments that actually invoke something, so a git commit
      #    message or a grep that merely names one of these flags is not blocked.
      if printf '%s' "$seg" | grep -qE '^[[:space:]]*(uv|python3?|\./scripts/|scripts/)([[:space:]]|$|/)' &&
         printf '%s' "$seg" | grep -qE '(--use-live-data|--use-llm|--fetch-live|--refresh-stale-fundamentals|backfill_history\.py)'; then
        block "Blocked: this spends metered provider credits (Twelve Data credits, Gemini's 20 requests/day, Finnhub/FRED budgets).
Every other command in this project is offline by design.
If the user explicitly asked for a live run, say so and ask them to confirm the budget before retrying."
      fi

      # 2. pip is never correct here -- uv owns the environment.
      if printf '%s' "$seg" | grep -qE '^[[:space:]]*(sudo[[:space:]]+)?pip3?([[:space:]]|$)'; then
        block "Blocked: this project uses uv, not pip.
  uv add <pkg>        # add a dependency
  uv sync --all-extras --dev"
      fi

      # 3. Bare project tooling. `uv run pytest` is fine; bare `pytest` is not,
      #    because it resolves against whatever interpreter happens to be on PATH.
      if printf '%s' "$seg" | grep -qE '^[[:space:]]*(pytest|ruff)([[:space:]]|$)'; then
        t=$(printf '%s' "$seg" | awk '{print $1}')
        block "Blocked: run project tooling through uv so it uses the locked environment.
  uv run $t ..."
      fi

      # 4. Bare interpreter running a project file or module. `python3 -c '...'`
      #    is a standalone snippet and stays allowed.
      if printf '%s' "$seg" | grep -qE '^[[:space:]]*python3?([[:space:]]|$)' &&
         printf '%s' "$seg" | grep -qE '(\.py([[:space:]]|$)|[[:space:]]-m[[:space:]])'; then
        block "Blocked: run project Python through uv so it uses the locked environment.
  uv run python ...   or   uv run python -m trading_advisor..."
      fi
    done < <(segments "$cmd")
    ;;
esac

exit 0
