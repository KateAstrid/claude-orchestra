#!/usr/bin/env python
"""Warning: this window runs older orchestra-kit hooks than the newest installed version.

Why: a window keeps the hooks it started with. Version 0.10.0 had a known gap in the ladder guard, and nothing said so.

Hook: PreToolUse[Agent]. Compares the version of the plugin this hook runs from (`.claude-plugin/plugin.json` under
CLAUDE_PLUGIN_ROOT) with the newest folder version in `~/.claude/plugins/cache/<marketplace>/orchestra-kit/`.
If it is older - additionalContext (no allow/deny decision) once per session: run /reload-plugins (no restart needed).
Hooks of versions before this one do not contain this check, so the warning appears only from this version on.

Any error - silence (fail-open).
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLUGIN_ROOT = Path(os.environ.get("CLAUDE_PLUGIN_ROOT") or HERE.parents[1])  # hooks/impl -> plugin root
CACHE = Path.home() / ".claude" / "plugins" / "cache"
VERSION_DIR_RE = re.compile(r"^\d+(\.\d+)*$")


def version_tuple(text: str) -> tuple:
    return tuple(int(x) for x in text.split("."))


def own_version() -> str:
    data = json.loads((PLUGIN_ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8-sig"))
    return str(data["version"])


def installed_version():
    """The version of orchestra-kit recorded in installed_plugins.json: the plugin manager's record of
    the version in use. Folders of old versions stay in the cache for 14 days, so the folder scan gives false warnings
    after a rollback. None - no record (the folder scan is used)."""
    path = CACHE.parent / "installed_plugins.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError:
        return None
    best = None
    for key, entries in (data.get("plugins") or {}).items():
        if not str(key).startswith("orchestra-kit@") or not isinstance(entries, list):
            continue
        for e in entries:
            v = str((e or {}).get("version") or "")
            if VERSION_DIR_RE.match(v) and (best is None or version_tuple(v) > version_tuple(best)):
                best = v
    return best


def newest_installed():
    """The version in use (installed_plugins.json), else the newest version folder of orchestra-kit in the plugin
    cache (any marketplace), or None."""
    rec = installed_version()
    if rec:
        return rec
    best = None
    for d in CACHE.glob("*/orchestra-kit"):
        for v in d.iterdir():
            if v.is_dir() and VERSION_DIR_RE.match(v.name):
                key = version_tuple(v.name)
                if best is None or key > best[0]:
                    best = (key, v.name)
    return best[1] if best else None


def flag_path(session_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_-]", "", session_id) or "none"
    return Path(tempfile.gettempdir()) / f"orchestra-stale-{safe}.flag"


def check(data: dict):
    """additionalContext text or None (silence)."""
    flag = flag_path(str(data.get("session_id") or ""))
    if flag.exists():
        return None
    own = own_version()
    newest = newest_installed()
    if not newest or version_tuple(newest) <= version_tuple(own):
        return None
    flag.touch()
    return (f"orchestra-kit: this window runs the hooks of version {own}, version {newest} is installed. "
            f"Run /reload-plugins (no restart needed) so that the newer hooks (ladder class_start guard and others) apply.")


def main() -> None:
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8-sig", "replace") or "{}")
        text = check(data)
    except Exception:
        return  # fail-open
    if text:
        sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                                            "additionalContext": text}}, ensure_ascii=True))


if __name__ == "__main__":
    main()
