#!/bin/bash
# Live scenario of the queue on the machine it runs on (Windows Git Bash, Linux, macOS): real load measurement, real
# processes, a throw-away state folder. Used by CI on all three systems; run it by hand after changing lockq.sh.
#   bash scripts/queue_selftest.sh [path to lockq.sh]
# Checks: the load measured by the platform layer is a sane number; three parallel `run ... q` get three slots at once
# and release them; the exit code of the command is kept; the watcher frees a holder whose process died (kill -9) and
# kills the tree of a holder past its ceiling. Exit code 0 - all passed.
HERE=$(cd "$(dirname "$0")" && pwd)
LQ=${1:-$HERE/lockq.sh}
ROOT=$(mktemp -d "${TMPDIR:-/tmp}/queue_selftest.XXXXXX") || exit 2
export LQ_DIR="$ROOT/state" LQ_LOAD_S=2 LQ_COOL_S=0 LQ_POLL_S=1 LQ_WATCH_S=1 LQ_NO_LIMITWAKE=1 LQ_NO_MEMGUARD=1
export LQ_CPU_ADMIT=101 LQ_RAM_ADMIT=101   # the load is measured for real; the admission does not depend on a busy CI machine
export CLAUDE_PROJECT_DIR=$ROOT
mkdir -p "$LQ_DIR"
fails=0
ok() { echo "  ok: $*"; }
bad() { echo "  FAIL: $*"; fails=$((fails + 1)); }
q() { bash "$LQ" "$@"; }
waitfor() { local t=$1 i=0; shift; until "$@"; do i=$((i + 1)); [ "$i" -ge "$t" ] && return 1; sleep 1; done; }
three_slots() { [ "$(ls "$LQ_DIR/run.slots" 2>/dev/null | wc -l)" -ge 3 ]; }
has_slot() { [ -f "$LQ_DIR/run.slots/$1" ]; }
no_slot() { [ ! -f "$LQ_DIR/run.slots/$1" ]; }
dead() { ! kill -0 "$1" 2>/dev/null; }
echo "== queue selftest on $(uname -s)"

echo "== 1. three parallel slots, load measurement, status"
# the commands hold their slots until the gate file appears (Windows measures the load slowly: a slot per ~15 s)
for n in P1 P2 P3; do q run $n q 1 "selftest $n" -- sh -c "while [ ! -f '$ROOT/gate' ]; do sleep 1; done" >/dev/null & done
if waitfor 150 three_slots; then ok "three slots held at the same time"; else bad "three slots not reached: $(ls "$LQ_DIR/run.slots" | tr '\n' ' ')"; fi
st=$(q status); echo "$st" | sed 's/^/    | /'
echo "$st" | grep -q "slots (3/" && ok "status shows 3 slots" || bad "status does not show 3 slots"
touch "$ROOT/gate"
read -r _ cpu ram _ < "$LQ_DIR/load" 2>/dev/null
case "$cpu$ram" in ''|*[!0-9]*) bad "load is not numeric: \"$cpu\" \"$ram\"";; *) [ "$cpu" -le 100 ] && [ "$ram" -le 100 ] && [ "$ram" -gt 0 ] && ok "load measured: CPU $cpu%, memory $ram%" || bad "load out of range: $cpu $ram";; esac
wait
[ -z "$(ls "$LQ_DIR/run.slots")" ] && [ ! -s "$LQ_DIR/run.queue" ] && ok "slots and queue empty after the runs" || bad "left over: slots $(ls "$LQ_DIR/run.slots") queue $(cat "$LQ_DIR/run.queue")"

echo "== 2. exit code of the command"
q run E q 1 "exit code" -- sh -c 'exit 7' >/dev/null; rc=$?
[ "$rc" = 7 ] && ok "exit code 7 kept" || bad "exit code $rc, expected 7"
[ ! -f "$LQ_DIR/run.slots/E" ] && ok "slot released after a failed command" || bad "slot E left"

echo "== 3. the watcher frees a holder whose process died"
q run K q 1 "dead holder" -- sh -c "echo \$\$ > '$ROOT/k.pid'; exec sleep 100" >/dev/null 2>&1 & kp=$!
waitfor 90 has_slot K && waitfor 30 test -s "$ROOT/k.pid" || bad "K did not take a slot"
holder=$(cat "$LQ_DIR/run.meta/K.cpid" 2>/dev/null); sp=$(cat "$ROOT/k.pid" 2>/dev/null)   # the shell's own pids (kill takes these)
kill -9 "$holder" "$sp" 2>/dev/null; wait "$kp" 2>/dev/null
bash "$LQ" watchd >/dev/null 2>&1 & wd=$!
waitfor 90 no_slot K && ok "the watcher freed K" || bad "K still holds the slot"
grep -q "WATCHDOG K" "$LQ_DIR/alerts.log" 2>/dev/null && ok "WATCHDOG line in alerts.log" || bad "no WATCHDOG line for K"
st=$(q status); echo "$st" | grep -q "watcher: alive" && ok "status: the watcher is alive" || bad "status does not show the watcher"

echo "== 4. the watcher kills the tree of a holder past its ceiling"
rm -f "$ROOT/c.pid"
q run C q 1 "ceiling" -- sh -c "sleep 100 & echo \$! > '$ROOT/c.pid'; wait" >/dev/null 2>&1 & cp=$!
waitfor 90 has_slot C && waitfor 30 test -s "$ROOT/c.pid" || bad "C did not start"
read -r wpid start max legacy c0 t0 < "$LQ_DIR/run.meta/C"; holder=$(cat "$LQ_DIR/run.meta/C.cpid" 2>/dev/null)
echo "$wpid $(( $(date +%s) - 4000 )) $max $legacy $c0 $t0" > "$LQ_DIR/run.meta/C.new" && mv -f "$LQ_DIR/run.meta/C.new" "$LQ_DIR/run.meta/C"
child=$(cat "$ROOT/c.pid")
waitfor 90 no_slot C && ok "the slot was freed past the ceiling" || bad "C still holds the slot"
waitfor 10 dead "$holder" && ok "the holder process was killed" || bad "holder $holder alive"
waitfor 10 dead "$child" && ok "the child of the tree was killed" || bad "child $child alive"
wait "$cp" 2>/dev/null

kill "$wd" 2>/dev/null; wait "$wd" 2>/dev/null
echo "state: $ROOT"
[ "$fails" = 0 ] && { echo "QUEUE SELFTEST PASSED"; exit 0; } || { echo "QUEUE SELFTEST FAILED: $fails"; exit 1; }
