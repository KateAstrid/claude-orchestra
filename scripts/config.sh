#!/usr/bin/env bash
# Read a project parameter from .claude/orchestra.json through the plugin's shared parser (hooks/impl/config.py).
# Usage: config.sh get <key>     (configuration error - message on stderr and exit 2)
#        config.sh check
# Interpreter: ORCHESTRA_PYTHON (owner's setting) -> py -> python3 -> python (as in hooks/run.sh; the project .venv is not used).
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY=""
if [[ -n "${ORCHESTRA_PYTHON:-}" ]]; then PY="$ORCHESTRA_PYTHON"; fi
# A candidate counts only if it really runs (a Microsoft Store stub named python3 is on PATH and exits 49).
if [[ -z "$PY" ]]; then for cand in py python3 python; do "$cand" -c 'import sys' >/dev/null 2>&1 && { PY="$cand"; break; }; done; fi
[[ -z "$PY" ]] && { echo "config.sh: no Python found" >&2; exit 2; }
exec "$PY" "$HERE/../hooks/impl/config.py" "$@"
