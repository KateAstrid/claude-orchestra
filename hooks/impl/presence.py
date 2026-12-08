#!/usr/bin/env python
"""Presence hook: the owner's presence mode.

The idea: if the owner says they are going to sleep, the agent takes it into account and does not stop work with
questions; if the owner is nearby and a long process the owner did not ask for is about to start, the agent asks first.

State - `output/orchestrator/presence.json` of the main copy (shared by the working copies):
{"mode": "away"|"here", "since": "YYYY-MM-DD HH:MM"}. No file - "here".

Run modes (first argument):
- `prompt` (UserPromptSubmit): a leave-taking phrase ("going to sleep", "until morning", "I'm away", "mode: no me"
  and their Russian forms) - away; any other user message - here. Agent notifications, tasks and "continue" do not
  change the mode. On a mode change - a hint goes into the context.
- `pretool` (PreToolUse Bash|PowerShell|AskUserQuestion):
  - away: AskUserQuestion is forbidden (deny with a reason: decide yourself, put the deferred item in the morning list);
  - here, main session only (no `agent_id`): a long run - `lockq.sh run ... <minutes>` with a ceiling of
    LONG_MIN minutes or a mass pass (programs from `presence.mass_programs`, commands from `presence.mass_commands`) without
    `--only`/`--include-from` - "ask": a confirmation
    window for the user.
- `stop` (Stop): away and the last reply ends with a question - a one-time block of the stop
  (loop-safe via stop_hook_active).

Any error - silence (fail-open). Run: `.claude/hooks/py.sh presence.py <mode>`."""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

LONG_MIN = 40
import os as _os
import sys as _sys
_sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import load as _load_cfg  # noqa: E402
from config import stop_block_mark, stop_loop_skip  # noqa: E402
HERE = Path(_os.environ.get("CLAUDE_PROJECT_DIR") or _os.getcwd()).resolve()
# Leave-taking phrases, EN and RU (the Russian forms are the user's own words and stay accepted).
AWAY_RE = re.compile(
    r"(я\s+)?(пош[её]л|иду|ухожу|ушёл|ушел)\s+(спать|баиньки|отдыхать)|я\s+спать|спать\s+пош|"
    r"спокойной\s+ночи|до\s+утра|меня\s+не\s+будет|я\s+уш[её]л|я\s+отош[её]л|работай\s+без\s+меня|"
    r"режим:\s*нет\s+меня|"
    r"\b(i'?m|i\s+am|going|gonna|off)\s+(going\s+|off\s+)?(to\s+)?(sleep|bed)\b|\bgood\s*night\b|"
    r"\buntil\s+(the\s+)?morning\b|\bi'?m\s+(stepping\s+)?away\b|\bi'?m\s+(not\s+(here|around)|gone)\b|"
    r"\bi\s+(have\s+)?(left|stepped\s+away)\b|\bwork\s+without\s+me\b|\bmode:\s*no\s+me\b")
BACK_RE = re.compile(r"режим:\s*я\s+тут|mode:\s*i'?m\s+here\b")
# A leave-taking phrase counts only as the opening or the closing words of a short message: "до утра" or "good night"
# inside a work instruction ("оставь прогон до утра, утром посмотрю", "the good night build failed") is not a departure.
LEAVE_MAX = 200
AWAY_END_RE = re.compile("(?:" + AWAY_RE.pattern + r")[\s.!?,;:)]*$")
# "Wave auto-continue" - a hint from the orchestrator's CronCreate timer (such a message must not flip the mode to "here").
AUTO_RE = re.compile(r"<task-notification|<agent-message|Another Claude session sent|<<autonomous|Автопродолжение волны"
                     r"|Wave auto-continue|^\s*(продолжи|продолжай|continue)\s*\.?\s*$", re.I)
# A run (not a mention): the program name at the start of a command or after ; & | && etc., then an argument.
# Search and reading (grep, find, cat, tail...) with these words inside are not a run.
MASS_RE = None  # built from the settings below (build_mass_re)


def build_mass_re(programs, commands):
    """Regular expression of mass runs from the settings: `presence.mass_programs` (program names) and
    `presence.mass_commands` (extra regular expressions). Both empty - None (nothing counts as a mass pass)."""
    parts = []
    names = [re.escape(n) for n in programs if n and n.strip()]
    if names:
        parts.append(r"(?:^|[;&|(]\s*|\bexec\s+|-- )\s*\S*(?:" + "|".join(names) + r")(?:\.exe)?\s+\S")
    for c in commands:
        if not c or not c.strip():
            continue
        try:
            re.compile(c)
        except re.error:
            continue  # a bad pattern from the settings is skipped (fail-open)
        parts.append("(?:" + c + ")")
    return re.compile("|".join(parts)) if parts else None
NARROW_RE = re.compile(r"--only|--include-from|--single|--help|--dry-run|\bstatus\b|\bpending\b")
READONLY_RE = re.compile(r"^\s*(?:grep|rg|find|cat|tail|head|ls|sed\s+-n|wc|echo|git\s+(?:log|show|diff|status))\b")
LOCKQ_RE = re.compile(r"lockq\.sh\s+run\s+\S+\s+(?:q|take)\s+(\d+)")


def main_root() -> Path:
    """Main copy: in a working copy `.git` is a file `gitdir: <main>/.git/worktrees/<name>`."""
    git = HERE / ".git"
    if git.is_file():
        text = git.read_text(encoding="utf-8").strip()
        if text.startswith("gitdir:"):
            return Path(text[7:].strip()).resolve().parents[2]
    return HERE


_CFG = _load_cfg(main_root())
STATE = main_root() / _CFG.get("paths.state_dir") / "presence.json"
MORNING = f"{_CFG.get('paths.state_dir')}/morning.md"
MASS_RE = build_mass_re(_CFG.get("presence.mass_programs"), _CFG.get("presence.mass_commands"))
SMALL_PLAN_SCRIPT = str(_CFG.get("presence.small_plan_script"))
SMALL_PLAN_OPS = int(_CFG.get("presence.small_plan_ops"))


def load() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {"mode": "here", "since": ""}


def save(mode: str) -> dict:
    state = {"mode": mode, "since": time.strftime("%Y-%m-%d %H:%M")}
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    return state


def emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=True))


def leave_taking(text: str) -> bool:
    """A short message (up to LEAVE_MAX characters) that opens or ends with a leave-taking phrase."""
    t = " ".join(text.strip().lower().split())
    if not t or len(t) > LEAVE_MAX:
        return False
    return bool(AWAY_RE.match(t) or AWAY_END_RE.search(t))


def on_prompt(data: dict) -> None:
    prompt = str(data.get("prompt") or "")
    if AUTO_RE.search(prompt):
        return
    before = load()
    low = prompt.lower()
    mode = "away" if leave_taking(low) and not BACK_RE.search(low) else "here"
    if mode == before.get("mode"):
        return
    state = save(mode)
    if mode == "away":
        text = (f"PRESENCE MODE: the user has left (since {state['since']}). Until his next message do not ask "
                "questions and do not stop work: decide yourself by the project rules. "
                f"What needs his 'yes' (deletion, destructive, new scope, money) - do not do it; write it as a "
                f"numbered item in {MORNING} (what was found, why, options) and take other work. "
                "Long runs per the plan are fine, with a checklist that avoids double work.")
    else:
        text = (f"PRESENCE MODE: the user is back (was away since {before.get('since', '?')}). "
                f"First, the deferred questions from {MORNING} (by number) and a short summary of the time away; "
                "remove the answered items from the file. Long unrequested runs now need his confirmation.")
    emit({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}})


def long_command(cmd: str) -> str:
    if READONLY_RE.search(cmd):
        return ""
    m = LOCKQ_RE.search(cmd)
    if m and int(m.group(1)) >= LONG_MIN:
        return f"run through the queue with a ceiling of {m.group(1)} min"
    if MASS_RE is not None and MASS_RE.search(cmd) and not NARROW_RE.search(cmd) and not small_plan(cmd):
        return "mass pass"
    return ""


def small_plan(cmd: str, script: str | None = None, max_ops: int | None = None) -> bool:
    """A run of the script `presence.small_plan_script` on a small plan file (or a rollback of a small journal) is not
    a mass pass: asking for confirmation to move one file is noise. Big plans (more than `presence.small_plan_ops`
    operations) still ask. No script in the settings - always False."""
    script = SMALL_PLAN_SCRIPT if script is None else script
    max_ops = SMALL_PLAN_OPS if max_ops is None else max_ops
    if not script:
        return False
    m = re.search(re.escape(script) + r"\b.*?([^\s\"']+\.jsonl?|\"[^\"]+\.jsonl?\")", cmd)
    if not m:
        return False
    path = Path(m.group(1).strip('"'))
    if not path.is_absolute():
        path = HERE / path
    try:
        text = path.read_text(encoding="utf-8")
        ops = len(json.loads(text)) if path.suffix == ".json" else sum(1 for s in text.splitlines() if s.strip())
    except (OSError, ValueError, TypeError):
        return False
    return ops <= max_ops


def on_pretool(data: dict) -> None:
    tool = data.get("tool_name") or ""
    mode = load().get("mode")
    if tool == "AskUserQuestion":
        if mode == "away":
            emit({"hookSpecificOutput": {
                "hookEventName": "PreToolUse", "permissionDecision": "deny",
                "permissionDecisionReason": (
                    "The user has left (presence mode away): do not ask. Decide yourself by the project rules; "
                    f"if his 'yes' is needed - write an item to {MORNING} and continue with other work.")}})
        return
    if mode == "away" or data.get("agent_id"):
        return
    why = long_command(str((data.get("tool_input") or {}).get("command") or ""))
    if why:
        # guard_decision.verdict: in bypassPermissions a native "ask" does not stop the command, so it becomes a deny
        from guard_decision import verdict  # noqa: E402
        out = verdict(data, (
            f"Long run ({why}). The user is nearby - confirm if it was ordered or is needed. "
            "Checklist: is the mechanics final? is the ready work reused? is the deadline in the journal?"))
        if out:
            emit(out)


def last_text(path: str) -> str:
    text = ""
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.readlines()[-60:]
    except Exception:
        return ""
    for line in lines:
        try:
            rec = json.loads(line)
        except Exception:
            continue
        msg = rec.get("message") or {}
        if rec.get("type") != "assistant" or not isinstance(msg.get("content"), list):
            continue
        parts = [c.get("text", "") for c in msg["content"] if c.get("type") == "text"]
        if any(parts):
            text = "\n".join(parts)
    return text


def on_stop(data: dict) -> None:
    if stop_loop_skip("presence.py", data) or load().get("mode") != "away":
        return
    text = str(data.get("last_assistant_message") or "") or last_text(str(data.get("transcript_path") or ""))
    tail = text.strip()[-400:]
    if "?" not in tail.split("\n\n")[-1]:
        return
    stop_block_mark("presence.py", data)
    emit({"decision": "block", "reason": (
        "The user has left (presence mode away); no answer to the question will come before morning. Do not wait: "
        f"decide yourself by the rules and continue; what needs his 'yes' - an item in {MORNING}, and take other "
        "work. If there really is no work left - end the turn without a question.")})


def main() -> None:
    try:
        data = json.loads(sys.stdin.buffer.read().decode('utf-8-sig', 'replace') or '{}')
        {"prompt": on_prompt, "pretool": on_pretool, "stop": on_stop}[sys.argv[1]](data)
    except Exception:
        pass


if __name__ == "__main__":
    main()
