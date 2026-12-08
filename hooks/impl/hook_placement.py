#!/usr/bin/env python
"""Where a hook belongs: the plugin or the project.

Reason: shared hooks lived in two copies (the project and the plugin), and new ones went to either place at random.
This hook keeps track of the placement.

Hook: PreToolUse for Write, Edit, MultiEdit. Project markers - the key `hook_placement.project_markers` (strings or
regular expressions with the prefix `re:`). An empty list - the hook stays silent. Rules:

1. Project (`<project>/.claude/hooks/`): a new hook file with no project marker and no mark - deny, suggest the plugin.
   The mark - a line `# placement: project - <reason>` in the hook's text.
2. Project: an edit of an existing file in `.claude/hooks/` that has a same-named file (up to `-`/`_`) in the plugin's
   `hooks/impl/` (`hook_placement.plugin_repo`) - silence with a hint "the same edit is needed in the plugin"
   (`additionalContext` without an allow/deny decision: the edit is neither allowed nor blocked by the hook).
3. Project: an edit of `.claude/settings.json` that adds a hook command from `.claude/hooks/` - the same check as for a
   new file (if the file does not exist yet - the check happens when it is created).
4. Plugin (its repository or `hook_placement.plugin_repo`): a new or edited text in `hooks/impl/*.py`, `skills/` or
   `README.md` with a marker from `hook_placement.forbidden_in_plugin` - deny: a project marker does not go into the plugin.

Any error - silence (fail-open). The texts are in English.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

PLUGIN_REPO = Path(__file__).resolve().parents[2]
WRITE_TOOLS = ("Write", "Edit", "MultiEdit")
PLACEMENT_RE = re.compile(r"^\s*#\s*placement:\s*project\s*-\s*\S", re.M)
HOOK_REF_RE = re.compile(r"\.claude[/\\]hooks[/\\]([\w.\-]+)")
REASON_GENERAL = ("the hook is shared: make it in the claude-orchestra plugin (hooks/impl/); "
                  "in the project - only a setting in .claude/orchestra.json")
REASON_LEAK = "project marker {marker} in the plugin: move it to a setting"
COPY_NOTE = "this hook has a copy in the plugin: the same edit is needed there too, or switch the project to the plugin"


def stem_key(name: str) -> str:
    """Name without the extension, lower case, `-` as `_`: a comparison "up to -/_"."""
    return Path(name).stem.lower().replace("-", "_")


def _find(text: str, items: list[str]) -> str | None:
    """The first marker from the list found in the text (a string, case-insensitive; `re:` - a regular expression)."""
    for raw in items:
        if not isinstance(raw, str) or not raw:
            continue
        if raw.startswith("re:"):
            try:
                if re.search(raw[3:], text):
                    return raw
            except re.error:
                continue
        elif raw.casefold() in text.casefold():
            return raw
    return None


def _rel(child: Path, parent: Path) -> str | None:
    """Path relative to the folder (with `/`), or None if child is outside parent. Case-insensitive on Windows."""
    c = os.path.normcase(os.path.normpath(str(child))).replace("\\", "/")
    p = os.path.normcase(os.path.normpath(str(parent))).replace("\\", "/").rstrip("/")
    if c == p:
        return ""
    if c.startswith(p + "/"):
        return c[len(p) + 1:]
    return None


def _abs(fp: str, cwd: str) -> Path:
    p = Path(fp)
    if not p.is_absolute() and cwd:
        p = Path(cwd) / p
    return Path(os.path.normpath(str(p)))


def _new_text(tool: str, ti: dict) -> str:
    """The text the edit puts into the file (for Write - the whole file; for Edit and MultiEdit - the new pieces)."""
    if tool == "Write":
        return ti.get("content") if isinstance(ti.get("content"), str) else ""
    if tool == "Edit":
        return ti.get("new_string") if isinstance(ti.get("new_string"), str) else ""
    edits = ti.get("edits") if isinstance(ti.get("edits"), list) else []
    return "\n".join(e.get("new_string", "") for e in edits if isinstance(e, dict) and isinstance(e.get("new_string"), str))


def _plugin_scope(rel: str) -> bool:
    return (rel.startswith("hooks/impl/") and rel.endswith(".py")) or rel.startswith("skills/") or rel == "README.md"


def _plugin_has_copy(plugin_repo: str, stem: str) -> bool:
    impl = Path(plugin_repo) / "hooks" / "impl"
    if not impl.is_dir():
        return False
    return any(stem_key(p.name) == stem and p.suffix == ".py" for p in impl.iterdir() if p.is_file())


def _apply(tool: str, ti: dict, cur: str) -> str | None:
    """The text of settings.json after the edit; None if the edit does not apply."""
    if tool == "Write":
        return ti.get("content") if isinstance(ti.get("content"), str) else None
    edits = [ti] if tool == "Edit" else (ti.get("edits") if isinstance(ti.get("edits"), list) else [])
    text = cur
    for e in edits:
        if not isinstance(e, dict):
            return None
        old, new = e.get("old_string"), e.get("new_string")
        if not isinstance(old, str) or not old or not isinstance(new, str) or old not in text:
            return None
        text = text.replace(old, new) if e.get("replace_all") else text.replace(old, new, 1)
    return text


def _commands(obj: Any) -> set[str]:
    out: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "command" and isinstance(v, str):
                out.add(v)
            else:
                out |= _commands(v)
    elif isinstance(obj, list):
        for v in obj:
            out |= _commands(v)
    return out


def _deny(reason: str) -> dict:
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


def _note(note: str) -> dict:
    """A hint without a decision: neither allow nor deny - the edit goes through the usual rules."""
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": note}}


def _check_settings(tool: str, ti: dict, project: Path, markers: list[str]) -> dict | None:
    settings = project / ".claude" / "settings.json"
    cur = settings.read_text(encoding="utf-8", errors="replace") if settings.is_file() else ""
    new = _apply(tool, ti, cur)
    if new is None:
        return None
    old_cmds = _commands(json.loads(cur)) if cur.strip() else set()
    for cmd in sorted(_commands(json.loads(new)) - old_cmds):
        m = HOOK_REF_RE.search(cmd)
        if not m:
            continue
        f = project / ".claude" / "hooks" / m.group(1)
        if not f.is_file():
            continue  # the file will appear later - it is checked when created
        text = f.read_text(encoding="utf-8", errors="replace")
        if PLACEMENT_RE.search(text) or _find(text, markers):
            continue
        return _deny(REASON_GENERAL)
    return None


def decide(data: dict, cfg: Any = None) -> dict | None:
    """The decision JSON (deny or a hint without a decision), or None - stay silent."""
    if not isinstance(data, dict) or data.get("tool_name") not in WRITE_TOOLS:
        return None
    ti = data.get("tool_input")
    if not isinstance(ti, dict) or not isinstance(ti.get("file_path"), str) or not ti["file_path"]:
        return None
    tool = data["tool_name"]
    if cfg is None:
        import config
        cfg = config.load()
    if not cfg.get("hook_placement.enabled"):
        return None
    markers = [m for m in cfg.get("hook_placement.project_markers") if isinstance(m, str)]
    forbidden = [m for m in cfg.get("hook_placement.forbidden_in_plugin") if isinstance(m, str)]
    plugin_repo = cfg.get("hook_placement.plugin_repo")
    project = Path(cfg.project_dir)
    target = _abs(ti["file_path"], data.get("cwd") or str(project))

    # 4. plugin: project markers in its text
    for root in [PLUGIN_REPO] + ([Path(plugin_repo)] if plugin_repo else []):
        rel = _rel(target, root)
        if rel is None:
            continue
        if _plugin_scope(rel) and forbidden:
            hit = _find(_new_text(tool, ti), forbidden)
            if hit:
                return _deny(REASON_LEAK.format(marker=hit))
        return None

    # 1-3. project
    if not markers:
        return None
    rel = _rel(target, project)
    if rel is None:
        return None
    parts = rel.split("/")
    if rel == ".claude/settings.json":
        return _check_settings(tool, ti, project, markers)
    if len(parts) != 3 or parts[0] != ".claude" or parts[1] != "hooks":
        return None
    if target.is_file():
        stem = stem_key(parts[2])
        if plugin_repo and _plugin_has_copy(plugin_repo, stem):
            return _note(COPY_NOTE)
        return None
    text = _new_text(tool, ti)
    if PLACEMENT_RE.search(text) or _find(text, markers):
        return None
    return _deny(REASON_GENERAL)


def main() -> int:
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        data = json.loads(sys.stdin.buffer.read().decode("utf-8-sig", "replace") or "{}")
        out = decide(data)
    except Exception:
        return 0  # fail-open
    if out is not None:
        sys.stdout.write(json.dumps(out, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)
