#!/usr/bin/env python
"""Guard of `ladder.class_start` in the project's `.claude/orchestra.json`.

Why: the ladder hook (ladder.py, hook-pre) checks a launch against the class start, but nothing checked the edit of the
start itself. A start was raised for two new classes with no attempt at all.

Hook: PreToolUse for Write, Edit, MultiEdit. Only the edit of `.claude/orchestra.json` is checked. The old and the new
`ladder.class_start` are compared (for Edit and MultiEdit the old_string -> new_string replacement is applied to the
current file text):

1. A new class with a start above 1 - deny.
2. A start raised for an existing class - deny unless the live journal `ladder/attempts.jsonl` has at least
   ESCALATED_MIN closed attempts of this class with outcome `escalated` from a step below the new start.
3. Lowering a start, an equal start, a removed class - allow.

There is no override (no LADDER-OVERRIDE line, no local file). Only the user, by a manual edit outside Claude, can raise
a start without the attempts. Shell writes to the file are blocked by guard.shell_repo_writes (a tracked git file).

Any error - silence (fail-open).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

ESCALATED_MIN = 3
CONFIG_PARTS = (".claude", "orchestra.json")
WRITE_TOOLS = ("Write", "Edit", "MultiEdit")
PROTECTED_NAMES = ("orchestra.json", "delete-allow.txt", "own-test-files.txt", "presence.json", "public_review.jsonl",
                   "agent-created.jsonl")


def is_config(path) -> bool:
    """The project's orchestra.json, any letter case."""
    parts = Path(str(path).replace("\\", "/")).parts
    return len(parts) >= 2 and tuple(p.lower() for p in parts[-2:]) == CONFIG_PARTS


def is_protected(path) -> bool:
    """Files the model may not write itself: the settings, the allow-list of deletion, the registry
    of own test files, the presence state. Any Write/Edit of them is `ask` (deny in bypassPermissions)."""
    if not path:
        return False
    name = Path(str(path).replace("\\", "/")).name.lower()
    return name in PROTECTED_NAMES


def parse_cfg(text: str):
    """Parsed orchestra.json: a dict, {} for an empty text, None for a broken JSON or a non-object."""
    if not text.strip():
        return {}
    try:
        cfg = json.loads(text)
    except ValueError:
        return None
    return cfg if isinstance(cfg, dict) else None


def starts_of(cfg: dict) -> dict:
    """ladder.class_start of a parsed orchestra.json: class -> starting step. Both spellings count - the nested
    `ladder.class_start` and the flat root key `"ladder.class_start"` (config.py reads both); the higher start wins."""
    out: dict = {}
    nested = cfg.get("ladder")
    raws = [nested.get("class_start") if isinstance(nested, dict) else None, cfg.get("ladder.class_start")]
    for raw in raws:
        if not isinstance(raw, dict):
            continue
        for k, v in raw.items():
            if isinstance(v, bool) or not isinstance(v, int):
                raise ValueError(f"class start of '{k}' must be an integer step, got {v!r}")
            out[str(k)] = max(out.get(str(k), 0), v)
    return out


def _apply(text: str, old: str, new: str, replace_all: bool):
    if not old or old not in text:
        return None
    return text.replace(old, new) if replace_all else text.replace(old, new, 1)


def new_text_of(tool: str, tin: dict, old_text: str):
    """The file text after the tool call; None - the replacement cannot be applied (fail-open)."""
    if tool == "Write":
        return tin.get("content")
    edits = tin.get("edits") if tool == "MultiEdit" else [tin]
    text = old_text
    for e in edits or []:
        text = _apply(text, str(e.get("old_string") or ""), str(e.get("new_string") or ""),
                      bool(e.get("replace_all")))
        if text is None:
            return None
    return text


def escalated_below(cls: str, step: int) -> int:
    """Number of distinct closed attempts of the class with outcome escalated from a step below `step`."""
    import ladder  # the live journal of the project (LIVE_DIR is read at call time)
    ids = set()
    for r in ladder.read_jsonl(ladder.LIVE_DIR / "attempts.jsonl"):
        if r.get("class") == cls and r.get("outcome") == "escalated" and int(r.get("step") or 0) < step:
            ids.add(str(r.get("attempt")))
    return len(ids)


def check(data: dict):
    """Deny reason (str) or None (allow / not this file / any reason to stay silent)."""
    tool = data.get("tool_name")
    tin = data.get("tool_input") or {}
    path = tin.get("file_path")
    if tool not in WRITE_TOOLS or not path or not is_config(path):
        return None
    p = Path(path)
    old_text = p.read_text(encoding="utf-8-sig") if p.is_file() else ""
    new_text = new_text_of(tool, tin, old_text)
    if new_text is None:
        return None
    new_cfg = parse_cfg(new_text)
    if new_cfg is None:
        # a broken file makes the loader fall back to the defaults: the class starts would vanish silently
        return ("ladder.class_start: the new orchestra.json is not a valid JSON object; the settings are not written. "
                "Fix the JSON.")
    # a broken old file counts as no starts: every class then looks new (a start above 1 is denied)
    try:
        old = starts_of(parse_cfg(old_text) or {})
    except ValueError:
        old = {}
    try:
        new = starts_of(new_cfg)
    except ValueError as exc:
        return (f"ladder.class_start: {exc}; the settings are not written. Use whole numbers (steps 1-15). "
                "The class starts are changed by the user by hand.")
    tail = ("The start of a class is raised only by the user, by a manual edit outside Claude; "
            "lowering a start is always allowed.")
    for cls, start in sorted(new.items()):
        if cls not in old:
            if start > 1:
                return (f"ladder.class_start: new class '{cls}' with start {start}: a new class starts at step 1. "
                        f"Set {start} -> 1, or let the user make the edit by hand. {tail}")
            continue
        if start > old[cls]:
            n = escalated_below(cls, start)
            if n < ESCALATED_MIN:
                return (f"ladder.class_start: class '{cls}' raised from {old[cls]} to {start}, but the live journal "
                        f"(output/orchestrator/ladder/attempts.jsonl) has {n} escalated attempt(s) of this class below "
                        f"step {start}; {ESCALATED_MIN} are needed. {tail}")
    return None


def deny_json(reason: str) -> str:
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                              "permissionDecisionReason": reason}}, ensure_ascii=True)


def registry_edit_approved(data: dict) -> bool:
    """The registry of own test files (own-test-files.txt) may get new lines when the owner's recent yes in the
    transcript names every new path (owner_approval.py, 0.10.23). Only added lines count; a removal is allowed."""
    try:
        import config
        import owner_approval
        tool = data.get("tool_name")
        tin = data.get("tool_input") or {}
        path = tin.get("file_path")
        name = Path(str(path).replace("\\", "/")).name.lower() if path else ""
        if tool not in WRITE_TOOLS or not path or name not in ("own-test-files.txt", "agent-created.jsonl"):
            return False
        p = Path(path)
        old_text = p.read_text(encoding="utf-8-sig") if p.is_file() else ""
        new_text = new_text_of(tool, tin, old_text)
        if new_text is None:
            return False
        old_lines = {ln.strip() for ln in old_text.splitlines()}
        added = [ln.strip() for ln in new_text.splitlines()
                 if ln.strip() and not ln.strip().startswith("#") and ln.strip() not in old_lines]
        if not added:
            return True  # a removal of lines is allowed without a question (agent_registry.py prunes the same way)
        if name == "agent-created.jsonl":
            return False  # only the hook adds lines to the registry of created files
        return owner_approval.approved(data, config.load(), added)
    except Exception:
        return False


def decide(data: dict):
    """Hook output (dict) or None. A protected file is `ask` - in bypassPermissions a deny; the rest is check()."""
    tin = data.get("tool_input") or {}
    if data.get("tool_name") in WRITE_TOOLS and is_protected(tin.get("file_path")):
        if registry_edit_approved(data):
            return None
        from guard_decision import verdict  # same folder; the owner decides, the model does not write these itself
        why = check(data) or ("The file is a protected setting of orchestra-kit (class starts, the deletion allow-list, "
                              "the own-test registry, the presence state): the owner edits it by hand.")
        return verdict(data, why + " Name the exact change in chat and ask the owner.", marker_hint=False)
    reason = check(data)
    return json.loads(deny_json(reason)) if reason else None


def main() -> None:
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8-sig", "replace") or "{}")
        out = decide(data)
    except Exception:
        return  # fail-open
    if out:
        sys.stdout.write(json.dumps(out, ensure_ascii=True))


if __name__ == "__main__":
    main()
