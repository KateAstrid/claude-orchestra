#!/usr/bin/env bash
# Owner's review of a push to a public repository.
#   bash public_review.sh show <repo-dir> <a>..<b>             full patch of the range + SHOW-HASH
#   bash public_review.sh approve <repo-dir> <a>..<b> <hash>   approve after show with the same hash
# Run from the main session only: the hook refuses `approve` from a subagent.
# Logic: hooks/impl/public_push.py. Without a working Python the command exits with an error message.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec bash "$HERE/../hooks/run.sh" public_push.py "$@"
