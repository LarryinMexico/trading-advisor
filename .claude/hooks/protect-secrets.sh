#!/usr/bin/env bash
# PreToolUse guard: keep live credential values out of the transcript and context.
#
# .env holds GROQ_API_KEY, TWELVE_DATA_API_KEY, FINNHUB_API_KEY, FRED_API_KEY,
# GEMINI_API_KEY and SMTP_APP_PASSWORD. Anything printed into the conversation is
# persisted in the session transcript, so a single `cat .env` leaks all of them.
#
# Exit 2 blocks the tool call; stderr is fed back to Claude as the reason.
set -uo pipefail

payload=$(cat)
tool=$(printf '%s' "$payload" | jq -r '.tool_name // ""')

block() {
  printf '%s\n' "$1" >&2
  exit 2
}

case "$tool" in
  Bash)
    cmd=$(printf '%s' "$payload" | jq -r '.tool_input.command // ""')

    # Whole-file dumps of a real dotenv (.env.example holds names only).
    # Checked per pipeline segment, so `grep '^[A-Z_]*=' .env | head` stays allowed:
    # the dump utility must take .env as its own argument, not merely appear
    # somewhere in the same command line.
    while IFS= read -r seg; do
      printf '%s' "$seg" |
        grep -qE '^[[:space:]]*(sudo[[:space:]]+)?(cat|bat|less|more|head|tail|nl|od|xxd|strings|open|pbcopy)([[:space:]]|$)' || continue
      printf '%s' "$seg" | grep -qE '\.env\b' || continue
      printf '%s' "$seg" | grep -qE '\.env\.(example|sample|template)\b' && continue
      block "Blocked: this dumps .env, which holds live API keys and the SMTP app password — they would land in the session transcript.
Use .env.example for variable names, or list names without values:
  grep -oE '^[A-Za-z_]+=' .env"
    done < <(printf '%s\n' "$cmd" | sed -E 's/[|;&]/\n/g')

    # Bare env / printenv dumps every variable, credentials included.
    if printf '%s' "$cmd" | grep -qE '(^|[|;&(]|[[:space:]])(env|printenv)([[:space:]]*$|[[:space:]]*[|;&])'; then
      block "Blocked: bare 'env'/'printenv' dumps every variable including the API keys.
Check a specific variable's presence without revealing it:
  [ -n \"\${GROQ_API_KEY:-}\" ] && echo set || echo unset"
    fi

    # Echoing a credential-shaped variable.
    if printf '%s' "$cmd" |
       grep -qE '(echo|printf)([^|;&]*)\$\{?[A-Za-z_]*(API_KEY|APIKEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL)'; then
      block "Blocked: this echoes a credential value into the transcript.
Test presence and length instead:
  echo \"\${#GROQ_API_KEY}\""
    fi
    ;;

  Edit|Write|NotebookEdit)
    path=$(printf '%s' "$payload" | jq -r '.tool_input.file_path // ""')
    base=${path##*/}
    case "$base" in
      .env.example | .env.sample | .env.template) ;;
      .env | .env.*)
        block "Blocked: $base holds live credentials and is gitignored — it is yours to edit, not mine.
To add a new variable, edit .env.example (names only) and tell the user which value to fill in."
        ;;
    esac
    ;;
esac

exit 0
