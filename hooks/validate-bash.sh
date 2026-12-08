#!/usr/bin/env bash
# PreToolUse (Bash|PowerShell): shared command guard, logic in hooks/impl/guard.py. Fail-open without Python.
exec bash "$(dirname "${BASH_SOURCE[0]}")/run.sh" guard.py
