#!/usr/bin/env python
"""clock.py - a [clock] line with the current time: time is taken as a fact, not guessed.

UserPromptSubmit -> a line on every prompt.
PostToolUse      -> a line at most every clock.interval_minutes minutes within one turn: a long turn made only of
                    tool calls gets no new prompts, and the time goes stale.

Settings (orchestra.json): clock.utc_offset - offset from UTC, e.g. "+4" or "-5:30"; empty - system local time.
clock.city - city label in the line, empty - no label. clock.interval_minutes - PostToolUse interval.
Switch: hooks.clock=false.

Never blocks; any error -> exit 0 with no output. State - CLAUDE_PLUGIN_DATA/state/<session>.clock.json.
"""
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

DEFAULT_INTERVAL_MIN = 15


def settings():
    """(timezone offset or None for local, city label, interval in seconds); None if the hook is disabled."""
    try:
        import config
        if not config.hook_enabled("clock"):
            return None
        cfg = config.load()
        offset = parse_offset(str(cfg.get("clock.utc_offset")))
        city = str(cfg.get("clock.city")).strip()
        interval = int(cfg.get("clock.interval_minutes")) * 60
        return offset, city, interval
    except Exception:
        return None, "", DEFAULT_INTERVAL_MIN * 60


def parse_offset(raw):
    """'+4' -> UTC+4, '-5:30' -> UTC-5:30, '' -> None (system local time). A malformed value gives None."""
    raw = (raw or "").strip()
    if not raw:
        return None
    m = re.fullmatch(r"([+-]?)(\d{1,2})(?::(\d{2}))?", raw)
    if not m:
        return None
    sign = -1 if m.group(1) == "-" else 1
    minutes = int(m.group(2)) * 60 + int(m.group(3) or 0)
    return timezone(sign * timedelta(minutes=minutes))


def line(now, offset, city):
    local = now.astimezone(offset) if offset else now.astimezone()
    utc = now.astimezone(timezone.utc)
    where = city or "local"
    shift = local.strftime("%z")
    shift = f"{shift[:3]}:{shift[3:]}" if shift else ""
    return (f"[clock] {where} {local:%H:%M} (UTC{shift}), UTC {utc:%H:%M}, date {local:%Y-%m-%d}. "
            "Take times and windows (quotas, schedules, \"not before 03:00\") from here or from a command, do not guess.")


def state_path(session):
    from config import state_dir  # one state-folder rule for all hooks
    root = str(state_dir())
    safe = "".join(c for c in session if c.isalnum() or c in "-_") or "unknown"
    return os.path.join(root, f"{safe}.clock.json")


def should_emit(event, session, now_ts, interval):
    if event == "UserPromptSubmit":
        return True
    try:
        with open(state_path(session), encoding="utf-8") as f:
            last = float(json.load(f).get("last", 0))
    except (OSError, ValueError):
        last = 0.0
    return now_ts - last >= interval


def remember(session, now_ts):
    path = state_path(session)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"last": now_ts}, f)
    os.replace(tmp, path)


def main():
    data = json.loads(sys.stdin.buffer.read().decode('utf-8-sig', 'replace') or '{}')
    event = data.get("hook_event_name", "")
    if event not in ("UserPromptSubmit", "PostToolUse") or data.get("agent_id"):
        return
    offset, city, interval = settings() or (None, "", None)
    if interval is None:
        return
    session = str(data.get("session_id", ""))
    now_ts = time.time()
    if not should_emit(event, session, now_ts, interval):
        return
    remember(session, now_ts)
    now = datetime.fromtimestamp(now_ts, timezone.utc)
    out = {"hookSpecificOutput": {"hookEventName": event, "additionalContext": line(now, offset, city)}}
    # ensure_ascii: a Windows console in a legacy code page mangles non-ASCII text in raw form.
    sys.stdout.write(json.dumps(out, ensure_ascii=True))


if __name__ == "__main__":
    try:
        main()
    except Exception:  # the clock must never break a turn
        pass
    sys.exit(0)
