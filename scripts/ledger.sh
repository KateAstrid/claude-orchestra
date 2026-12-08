#!/usr/bin/env bash
# Request ledger CLI (0.10.7): bash scripts/ledger.sh list | close <id> (--task N [--agent NAME] | --answered | --declined "why")
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec bash "$HERE/../hooks/run.sh" request_ledger.py "$@"
