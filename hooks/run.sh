#!/usr/bin/env bash
# Run a plugin python hook or script.
# Interpreter: ORCHESTRA_PYTHON (set by the owner, e.g. in the user settings `env`) -> py -> python3 -> python.
# The project's .venv is NOT used by default: a repository must not pick the interpreter that runs on every event.
# A candidate counts only if it really runs Python (a Microsoft Store stub python3 exits 49 and prints nothing).
# No interpreter found:
#   - guard hooks (GUARD_HOOKS) answer with a PreToolUse deny and the reason, so the refusal is visible;
#   - the other hooks exit 0 quietly (fail-open).
# Usage: bash run.sh <name.py> [args]        - file is looked up in hooks/impl/
#        bash run.sh scripts/<name.py> [...] - path relative to the plugin root (contains "/")
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GUARD_HOOKS="guard.py deletion.py env_dump_guard.py secret_file_dump_guard.py api_secret_echo_guard.py"

# Prints the version number (major*100+minor) of a working Python, or nothing.
py_version() {
  local v
  v=$("$1" -c 'import sys; print(sys.version_info[0] * 100 + sys.version_info[1])' 2>/dev/null) || return 1
  [[ "$v" =~ ^[0-9]+$ ]] || return 1
  printf '%s' "$v"
}

PY=""
if [[ -n "${ORCHESTRA_PYTHON:-}" ]] && py_version "$ORCHESTRA_PYTHON" >/dev/null; then
  PY="$ORCHESTRA_PYTHON"
else
  FALLBACK=""
  for cand in py python3 python; do
    command -v "$cand" >/dev/null 2>&1 || continue
    v=$(py_version "$cand") || continue
    if [[ "$v" -ge 310 ]]; then PY="$cand"; break; fi
    [[ -z "$FALLBACK" ]] && FALLBACK="$cand"   # Python 3.9 works only for part of the hooks
  done
  [[ -z "$PY" ]] && PY="$FALLBACK"
fi

if [[ -z "$1" ]]; then exit 0; fi
NAME="${1##*/}"
if [[ -z "$PY" && "$NAME" == "public_push.py" ]]; then
  # Fail-closed: without Python a push command cannot be checked against public_push.repos.
  if [[ "$(cat)" == *push* ]]; then
    printf '%s\n' '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"orchestra-kit: no working Python interpreter; a push cannot be checked against public_push.repos (fail-closed). Install Python 3.10+ or set ORCHESTRA_PYTHON."}}'
  fi
  exit 0
fi
if [[ -z "$PY" ]]; then
  case " $GUARD_HOOKS " in
    *" $NAME "*)
      printf '%s\n' '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"orchestra-kit: no working Python interpreter found (only the Microsoft Store stub or nothing). The guard cannot check this command. Install Python 3.10+ or set ORCHESTRA_PYTHON to its path."}}'
      ;;
  esac
  exit 0
fi
if [[ "$1" == */* ]]; then FILE="$HERE/../$1"; else FILE="$HERE/impl/$1"; fi
exec "$PY" "$FILE" "${@:2}"
