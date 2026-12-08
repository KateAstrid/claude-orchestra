#!/bin/bash
# Remove a working copy: first remove the `.tools` link (junction) if there is one, then the copy, then check the
# main copy's `.tools` (the project's scripts/check_tools.py, if present).
# If the link is not removed, leave the copy alone: `git worktree remove` with a live link erases the link target.
# Usage: bash worktree_remove.sh <path to the copy>   (main copy: CLAUDE_PROJECT_DIR or LQ_MAIN)
set -euo pipefail
COPY="${1:?path to the working copy required}"
MAIN="${LQ_MAIN:-${CLAUDE_PROJECT_DIR:?set CLAUDE_PROJECT_DIR or LQ_MAIN to the main copy folder}}"
PY="${LQ_PYTHON:-$MAIN/.venv/Scripts/python.exe}"
[ -d "$COPY" ] || { echo "no such copy: $COPY"; exit 1; }
if [ -e "$COPY/.tools" ] || [ -L "$COPY/.tools" ]; then
  # Directory.Delete without recursion on a junction removes only the link, not the target
  WIN_LINK="$(cygpath -w "$COPY/.tools")"
  powershell -NoProfile -Command "[IO.Directory]::Delete('$WIN_LINK')"
fi
if [ -e "$COPY/.tools" ] || [ -L "$COPY/.tools" ]; then
  echo "the .tools link is still in $COPY - leaving the copy alone"
  exit 1
fi
git -C "$MAIN" worktree remove "$COPY"
if [ -f "$MAIN/scripts/check_tools.py" ]; then "$PY" "$MAIN/scripts/check_tools.py" "$MAIN"; fi
