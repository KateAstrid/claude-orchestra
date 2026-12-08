#!/usr/bin/env python
"""One-time cleanup of the voice after the move to 0.5.0 (SessionStart).

The voice was removed from the plugin (plugin 0.5.0). If plugin 0.4.x installed the speaker on this machine,
exactly two objects named `orchestra-kit TTS speaker` are removed: the Task Scheduler job and the firewall rule.
Nothing else is touched. The marker `tts-removed-0.5.0` in the plugin data folder - it is not run again.
Windows only; fail-open: any error - silence, exit 0. Console windows are not opened (CREATE_NO_WINDOW).
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

SPEAKER_NAME = "orchestra-kit TTS speaker"  # the name of the job and the rule that plugin 0.4.x installed
MARK_NAME = "tts-removed-0.5.0"
NO_WINDOW = 0x08000000


def data_dir() -> Path:
    return Path(os.environ.get("CLAUDE_PLUGIN_DATA") or Path.home() / ".claude" / "plugins" / "data" / "orchestra-kit")


def _run(args: list[str]) -> int:
    try:
        return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=25,
                              creationflags=NO_WINDOW).returncode
    except Exception:
        return 1


def cleanup(run=_run, data: Path | None = None, is_windows: bool | None = None) -> list[str]:
    """Returns the list of steps done (for tests and the journal line). A repeated call - does nothing."""
    win = (os.name == "nt") if is_windows is None else is_windows
    base = data if data is not None else data_dir()
    mark = base / MARK_NAME
    if not win or mark.exists():
        return []
    done: list[str] = []
    failed = False  # an object is still there (no rights, for example): no marker, the next session tries again
    if run(["schtasks", "/Query", "/TN", SPEAKER_NAME]) == 0:
        if run(["schtasks", "/Delete", "/TN", SPEAKER_NAME, "/F"]) == 0:
            done.append("task removed")
        else:
            failed = True
    if run(["netsh", "advfirewall", "firewall", "show", "rule", f"name={SPEAKER_NAME}"]) == 0:
        if run(["netsh", "advfirewall", "firewall", "delete", "rule", f"name={SPEAKER_NAME}"]) == 0:
            done.append("firewall rule removed")
        else:
            failed = True
    if failed:
        return done
    try:
        base.mkdir(parents=True, exist_ok=True)
        mark.write_text("removed\n", encoding="utf-8")
    except OSError:
        pass
    return done


def main() -> int:
    try:
        sys.stdin.read()  # the SessionStart JSON is not needed
        cleanup()
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
