"""Wake-up after an account usage limit (see docs/run-queue.md).

Called by the permanent queue watcher (`lockq.sh watchd`) once a minute. Reads the tails of Claude Code session logs
(`~/.claude/projects/*/*.jsonl` and background agent logs `*/<session>/subagents/agent-*.jsonl`, modified within
12 h): a session whose last assistant record (user/attachment records after it do not count) is a 429 error
"You've hit your ... limit - resets <time>" is stopped on the limit. Writes `<state_dir>/limits.json`. When the reset
time has passed (+2 min), it starts a short `claude -p` session with only ListAgents and SendMessage tools, which
writes "continue" only to the stopped sessions (name from the registry `~/.claude/sessions/<pid>.json`; closed ones
are not woken). On failure (the limit is not lifted yet) it retries in 10 min. Session files are only read. The wake-up
runs from a temporary folder: without the project's hooks and rules.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

PROJECTS = Path.home() / ".claude" / "projects"
# registry of open sessions: <pid>.json (do not read .key files)
SESSIONS = Path.home() / ".claude" / "sessions"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hooks" / "impl"))
from config import load as _load_cfg  # noqa: E402  (state folder: .claude/orchestra.json)
_CFG = _load_cfg()
# off by default (limitwake.enabled): the watcher still runs, this script does nothing until the owner turns it on
ENABLED = bool(_CFG.get("limitwake.enabled"))
# Claude Code names the session-log folder after the project path: every non-alphanumeric character becomes "-"
# (C:\Users\me\proj -> c--Users-me-proj). Only this project's sessions are read and woken.
PROJECT_FOLDER = re.sub(r"[^A-Za-z0-9]", "-", str(_CFG.project_dir)).lower()
STATE = _CFG.path("paths.state_dir") / "limits.json"
LOG = STATE.parent / "run.log"
ALERTS = STATE.parent / "alerts.log"
LIMIT_RE = re.compile(r"hit your ([\w-]+) limit · resets ([^(\"]+?)\s*\(")
RECENT_S = 12 * 3600
WAKE_DELAY_S = 120
RETRY_S = 600

WAKE_PROMPT = (
    "You are a wake-up call after an account usage limit. Send through SendMessage ONLY to the sessions whose names are in this JSON list: {names}."
    "To each, exactly this text: \"Wake-up: the account usage limit was reset at {reset}. You stopped "
    "on the limit - continue from where you broke off. If you are waiting for an answer or already "
    "working - do nothing and do not reply\". Write to no other session. Do nothing else; "
    "at the end list in one line whom you sent it to."
)
WAKE_PROMPT_AGENTS = (
    "You are a wake-up call after an account usage limit. Send through SendMessage ONLY to the sessions whose names are in this JSON list: {names}."
    "To each, exactly this text: \"Wake-up: the account usage limit was reset at {reset}. Continue and wake "
    "your background agents stopped by the limit (SendMessage to each).\" Write to no other "
    "session. Do nothing else; at the end list in one line whom you sent it to."
)


NAME_RE = re.compile(r"[\w .-]{1,80}")


def usable_name(name) -> bool:
    """A session name goes into the wake-up prompt, so only plain names pass: letters, digits, space, dot, dash, underscore
    A name with quotes, semicolons or line breaks is an instruction in disguise and is skipped."""
    return isinstance(name, str) and NAME_RE.fullmatch(name) is not None


def session_names() -> dict[str, str]:
    """sessionId -> name for SendMessage, from the registry of open Claude Code sessions. Names failing usable_name()
    are skipped."""
    names = {}
    for path in SESSIONS.glob("*.json"):
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if rec.get("sessionId") and usable_name(rec.get("name")):
            names[rec["sessionId"]] = rec["name"]
    return names


def tail_lines(path: Path, nbytes: int = 65536) -> list[str]:
    with path.open("rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - nbytes))
        return f.read().decode("utf-8", "replace").splitlines()[-40:]


def parse_reset(text: str, at: datetime) -> datetime | None:
    """"4:40pm", "3am", "Nov 17, 10pm" - local reset time not earlier than the moment of the error."""
    text = text.strip()
    m = re.fullmatch(r"(?:([A-Z][a-z]{2}) (\d{1,2}), )?(\d{1,2})(?::(\d{2}))?(am|pm)", text)
    if not m:
        return None
    mon, day, hh, mm, ap = m.groups()
    hour = int(hh) % 12 + (12 if ap == "pm" else 0)
    minute = int(mm or 0)
    if mon:
        try:  # "Feb 30" or a wrong month name in the text: no reset time, not a crash
            month = datetime.strptime(mon, "%b").month
            when = at.replace(month=month, day=int(day), hour=hour, minute=minute,
                              second=0, microsecond=0)
        except ValueError:
            return None
        if when < at - timedelta(days=180):
            when = when.replace(year=when.year + 1)
        return when
    when = at.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return when if when > at else when + timedelta(days=1)


def limit_hit(path: Path) -> tuple[dict, re.Match] | None:
    """Is the last assistant record of the log a 429 limit error? user, attachment, queue-operation records and
    notifications after it do not cancel the stop."""
    try:
        lines = tail_lines(path)
    except OSError:
        return None
    for line in reversed(lines):
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if rec.get("type") != "assistant":
            continue
        if not rec.get("isApiErrorMessage") or rec.get("apiErrorStatus") != 429:
            return None
        content = (rec.get("message") or {}).get("content") or []
        text = " ".join(c.get("text", "") for c in content if isinstance(c, dict))
        m = LIMIT_RE.search(text)
        return (rec, m) if m else None
    return None


def recent(path: Path, now: float) -> bool:
    try:
        return now - path.stat().st_mtime <= RECENT_S
    except OSError:
        return False


def stuck_sessions(now: float) -> list[dict]:
    out = []
    names = session_names()
    for path in PROJECTS.glob("*/*.jsonl"):
        sid = path.stem
        if path.parent.name.lower() != PROJECT_FOLDER:  # another project's session: not read, not woken
            continue
        if sid not in names:  # the session is closed - nobody to wake
            continue
        hit = limit_hit(path) if recent(path, now) else None
        agents = False
        if not hit:
            # the session's background agents: wake the session itself, it will raise its agents
            for ap in (path.parent / sid / "subagents").glob("agent-*.jsonl"):
                if recent(ap, now) and (hit := limit_hit(ap)):
                    agents = True
                    break
        if not hit:
            continue
        last, m = hit
        try:  # a record without a readable timestamp is skipped, it must not stop the wake-up for the others
            at = datetime.fromisoformat(str(last["timestamp"]).replace("Z", "+00:00")).astimezone()
        except (KeyError, TypeError, ValueError):
            continue
        reset = parse_reset(m.group(2), at)
        out.append({"session": sid, "name": names[sid], "project": path.parent.name,
                    "kind": m.group(1), "at": at.isoformat(timespec="seconds"),
                    "reset_text": m.group(2).strip(), "agents": agents,
                    "reset": reset.timestamp() if reset else None})
    return out


def log(msg: str, alert: bool = False) -> None:
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n"
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line.rstrip("\n") + "  | limitwake\n")
    if alert:
        with ALERTS.open("a", encoding="utf-8") as f:
            f.write(line)


def wake(reset_label: str, names: list[str], prompt: str = WAKE_PROMPT) -> tuple[bool, str]:
    with tempfile.TemporaryDirectory() as cwd:
        try:
            r = subprocess.run(
                ["claude", "-p", prompt.format(reset=reset_label, names=json.dumps(names, ensure_ascii=True)),
                 "--tools", "ListAgents,SendMessage",
                 "--permission-mode", "bypassPermissions", "--model", "sonnet"],
                cwd=cwd, capture_output=True, text=True, encoding="utf-8", timeout=300,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired) as e:
            return False, f"wake-up did not start: {e}"
    out = (r.stdout or "").strip().splitlines()
    tail = out[-1] if out else (r.stderr or "").strip()[:200]
    ok = r.returncode == 0 and "hit your" not in (r.stdout or "")
    return ok, tail


def main() -> int:
    if not ENABLED:  # limitwake.enabled is false (default): nothing is read or written
        return 0
    now = time.time()
    try:  # a damaged state file (cut off by a crash) starts a fresh state instead of killing the wake-up
        state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    except (OSError, ValueError):
        log("state file unreadable, starting a fresh state", alert=True)
        state = {}
    stuck = stuck_sessions(now)
    resets = [s["reset"] for s in stuck if s["reset"]]
    if stuck and not state.get("stuck"):
        log(f"limit: {len(stuck)} session(s) stopped, reset {stuck[0]['reset_text']}", alert=True)
    state["stuck"] = stuck
    state["checked"] = datetime.now().isoformat(timespec="seconds")
    if resets:
        reset_at = max(resets)
        state["reset_at"] = reset_at
        due = now >= reset_at + WAKE_DELAY_S
        retry_ok = now - state.get("last_try", 0) >= RETRY_S
        if due and state.get("woken_for") != reset_at and retry_ok:
            state["last_try"] = now
            label = datetime.fromtimestamp(reset_at).strftime("%H:%M")
            names = sorted({s["name"] for s in stuck if not s["agents"]})
            ag_names = sorted({s["name"] for s in stuck if s["agents"]} - set(names))
            ok, tail = True, ""
            if names:
                ok, tail = wake(label, names)
            if ok and ag_names:
                ok, tail = wake(label, ag_names, WAKE_PROMPT_AGENTS)
            names += ag_names
            if ok:
                state["woken_for"] = reset_at
                log(f"wake-up: \"continue\" sent to {', '.join(names)} (reset {label}): {tail}",
                    alert=True)
            else:
                log(f"wake-up: failed, retry in 10 min: {tail}", alert=True)
    # write to a temporary file and replace: a crash in the middle leaves the old state, not half a file
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(STATE)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # the watcher sends this to /dev/null: the cause must reach the log
        try:
            log(f"error: {e!r}", alert=True)
        except OSError:
            pass
        sys.exit(1)
