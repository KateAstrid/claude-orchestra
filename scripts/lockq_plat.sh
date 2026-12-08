# Platform layer of the queue (sourced by lockq.sh): everything that differs between Windows (Git Bash + PowerShell 7),
# Linux and macOS lives here. The queue logic in lockq.sh calls only the lq_* functions.
#   win   - Git Bash (MSYS): /proc/<pid>/{ppid,winpid}, pwsh (lockload.ps1, lockwatch.ps1), taskkill, cygpath
#   linux - /proc (stat, meminfo), kill; needs only bash, coreutils, awk, sed
#   mac   - ps, sysctl, vm_stat, top, kill; needs only what ships with macOS (bash 3.2, BSD tools)
# Process table lines on Linux and macOS: "<pid> <ppid> <state> <cpu seconds>" (lq_procs).
case "$OSTYPE" in   # a bash variable: no process is started (a fork is slow under Git Bash)
  msys*|cygwin*|mingw*) LQ_OS=win;;
  darwin*) LQ_OS=mac;;
  *) LQ_OS=linux;;
esac

# native (Windows) form of a path for pwsh and python.exe; unchanged elsewhere
lq_npath() { if [ "$LQ_OS" = win ]; then cygpath -w "$1"; else echo "$1"; fi; }
# pid as the machine's tools see it (Windows pid under Git Bash)
lq_winpid() { if [ "$LQ_OS" = win ]; then cat "/proc/$1/winpid" 2>/dev/null || echo 0; else echo "$1"; fi; }
# "<state letter> <ppid>" of a process; fails when it is gone
lq_pstat() {
  local s r
  case $LQ_OS in
    win) [ -d "/proc/$1" ] || return 1; echo "S $(cat "/proc/$1/ppid" 2>/dev/null)";;
    linux) read -r s 2>/dev/null < "/proc/$1/stat" || return 1; s=${s##*) }; set -- $s; echo "$1 $2";;
    *) r=$(ps -o stat=,ppid= -p "$1" 2>/dev/null) || return 1; [ -n "$r" ] || return 1; set -- $r; echo "$1 $2";;
  esac
}
lq_ppid() { local s; s=$(lq_pstat "$1") || return 1; echo "${s#* }"; }
# alive: exists and is not a zombie
lq_alive() { local s; s=$(lq_pstat "$1") || return 1; [ "${s:0:1}" != Z ]; }
lq_mtime() { if stat -c %Y / >/dev/null 2>&1; then stat -c %Y "$1" 2>/dev/null; else stat -f %m "$1" 2>/dev/null; fi; }
lq_clock() { date -d "@$1" +%T 2>/dev/null || date -r "$1" +%T 2>/dev/null; }   # epoch -> HH:MM:SS (GNU and BSD date)
# run a command with a time limit; without timeout/gtimeout (stock macOS) - without the limit
lq_timeout() {
  local s=$1; shift
  if command -v timeout >/dev/null 2>&1; then timeout "$s" "$@"
  elif command -v gtimeout >/dev/null 2>&1; then gtimeout "$s" "$@"
  else "$@"; fi
}

# process table of Linux and macOS: "<pid> <ppid> <state> <cpu seconds>"
lq_procs() {
  if [ "$LQ_OS" = linux ]; then
    local p s; [ -n "${LQ_HZ:-}" ] || LQ_HZ=$(getconf CLK_TCK 2>/dev/null || echo 100)
    for p in /proc/[0-9]*; do read -r s 2>/dev/null < "$p/stat" || continue; s=${s##*) }; echo "${p#/proc/} $s"; done |
      awk -v hz="$LQ_HZ" '{print $1, $3, $2, ($13 + $14) / hz}'
  else
    ps -A -o pid=,ppid=,stat=,time= 2>/dev/null | awk '{t = $4; d = 0
      if (index(t, "-")) { split(t, a, "-"); d = a[1]; t = a[2] }
      n = split(t, b, ":"); s = 0; for (i = 1; i <= n; i++) s = s * 60 + b[i]; print $1, $2, $3, s + d * 86400}'
  fi
}
# descendants of a process (without itself), one pid per line
lq_tree_pids() {
  lq_procs | awk -v r="$1" '{par[$1] = $2} END {q[r] = 1; ch = 1
    while (ch) { ch = 0; for (k in par) if (!(k in q) && (par[k] in q)) { q[k] = 1; ch = 1 } }
    for (k in q) if (k != r) print k}'
}
# Tree of a queue holder: "<alive 0|1> <cpu seconds of the tree> <process count>". $1 root, $2 extra roots (comma list).
lq_tree_info() {
  if [ "$LQ_OS" = win ]; then pwsh -NoProfile -File "$(cygpath -w "$SD/lockwatch.ps1")" -Root "$1" -Extra "${2:-}" 2>/dev/null; return; fi
  lq_procs | awk -v roots="$1${2:+,$2}" '{par[$1] = $2; st[$1] = $3; cpu[$1] = $4} END {
    n = split(roots, r, ","); alive = 0
    if ((r[1] in par) && substr(st[r[1]], 1, 1) != "Z") { alive = 1; q[r[1]] = 1 }
    for (i = 2; i <= n; i++) if (r[i] != "" && (r[i] in par)) q[r[i]] = 1
    ch = 1; while (ch) { ch = 0; for (k in par) if (!(k in q) && (par[k] in q)) { q[k] = 1; ch = 1 } }
    c = 0; s = 0; for (k in q) { c++; s += cpu[k] } printf "%d %.1f %d\n", alive, s, c}'
}
# Kill the trees of the given pids. Windows: taskkill /T /F. Elsewhere: collect the descendants, stop everything
# (a parent cannot spawn new children), then kill. The calling shell is never in the list.
lq_kill_tree() {
  local w all="" r
  if [ "$LQ_OS" = win ]; then for w in "$@"; do taskkill //T //F //PID "$w" >/dev/null 2>&1; done; return 0; fi
  for r in "$@"; do all="$all $r $(lq_tree_pids "$r" | tr '\n' ' ')"; done
  for w in $all; do [ "$w" = "$$" ] || [ "$w" = "$BASHPID" ] || kill -STOP "$w" 2>/dev/null; done
  for w in $all; do [ "$w" = "$$" ] || [ "$w" = "$BASHPID" ] || kill -KILL "$w" 2>/dev/null; done
  return 0
}
# pid of the process listening on a TCP port (a server the command waits for); empty if none
lq_listen_pid() {
  if [ "$LQ_OS" = win ]; then netstat -ano 2>/dev/null | grep ":$1 " | grep LISTEN | awk '{print $5}' | head -1; return; fi
  { command -v ss >/dev/null 2>&1 && ss -ltnp 2>/dev/null | grep ":$1 " | sed -n 's/.*pid=\([0-9]*\).*/\1/p' | head -1; } | grep . ||
    lsof -nP -iTCP:"$1" -sTCP:LISTEN -t 2>/dev/null | head -1
}
# A slot runs at lowered priority: the user's windows are not slowed (children inherit it)
lq_lower_prio() {
  if [ "$LQ_OS" = win ]; then pwsh -NoProfile -Command "try { (Get-Process -Id $(lq_winpid $$)).PriorityClass = 'BelowNormal' } catch {}" >/dev/null 2>&1
  else renice -n 5 -p $$ >/dev/null 2>&1; fi
  return 0
}
# Machine load: "<cpu %> <memory used %> <free GB>", CPU averaged over LQ_LOAD_S (10) s; empty on failure.
lq_load() {
  local sec=${LQ_LOAD_S:-10} u1 n1 s1 i1 w1 q1 z1 t1 u2 n2 s2 i2 w2 q2 z2 t2 dt di cpu top idle tot mem
  case $LQ_OS in
    win) pwsh -NoProfile -File "$(cygpath -w "$SD/lockload.ps1")" 2>/dev/null; return;;
    linux)
      read -r _ u1 n1 s1 i1 w1 q1 z1 t1 _ < /proc/stat || return 1; sleep "$sec"
      read -r _ u2 n2 s2 i2 w2 q2 z2 t2 _ < /proc/stat || return 1
      dt=$(( (u2+n2+s2+i2+w2+q2+z2+t2) - (u1+n1+s1+i1+w1+q1+z1+t1) )); di=$(( (i2+w2) - (i1+w1) ))
      [ "$dt" -gt 0 ] && cpu=$(( 100 * (dt - di) / dt )) || cpu=0
      mem=$(awk '/^MemTotal:/{t=$2} /^MemAvailable:/{a=$2} /^MemFree:/{f=$2} /^Buffers:/{b=$2} /^Cached:/{c=$2}
        END{if (!a) a = f + b + c; if (t > 0) printf "%d %.1f", 100 - 100 * a / t, a / 1048576}' /proc/meminfo 2>/dev/null)
      [ -n "$mem" ] && echo "$cpu $mem";;
    *)
      top=$(top -l 2 -n 0 -s "$sec" 2>/dev/null | awk '/^CPU usage/{l = $0} END{if (match(l, /[0-9.]+% idle/)) printf "%d", 100 - substr(l, RSTART, RLENGTH - 6)}')
      [ -n "$top" ] || top=$(ps -A -o %cpu= 2>/dev/null | awk -v n="$(sysctl -n hw.ncpu 2>/dev/null || echo 1)" '{s += $1} END{c = s / n; printf "%d", (c > 100 ? 100 : c)}')
      tot=$(sysctl -n hw.memsize 2>/dev/null)
      mem=$(vm_stat 2>/dev/null | awk -v t="$tot" 'NR == 1 && match($0, /page size of [0-9]+/) {ps = substr($0, RSTART + 13, RLENGTH - 13)}
        /^Pages free/{f = $3} /^Pages inactive/{i = $3} /^Pages speculative/{s = $3}
        END{if (t > 0 && ps > 0) {a = (f + i + s) * ps; printf "%d %.1f", 100 - 100 * a / t, a / 1073741824}}')
      [ -n "$top" ] && [ -n "$mem" ] && echo "$top $mem";;
  esac
}
