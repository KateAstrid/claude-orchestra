#!/usr/bin/env python
"""clickup.py - reminder to offer logging a completed task in ClickUp (package 2, 0.7.0; off by default).

One module for two hooks (moved from clickup_offer and clickup_milestone):
  clickup_offer      UserPromptSubmit: the owner's confirmation words ("done", "completed", "log it in clickup", and
                     their Russian forms) -> a reminder to offer a record. Stop: a confirmation was given, but the
                     answer says nothing about ClickUp -> block once per prompt.
  clickup_milestone  Stop: the turn had a push, a deploy or a service restart, but the answer says nothing about
                     ClickUp -> block once per prompt.

Settings (orchestra.json): hooks.clickup_offer / hooks.clickup_milestone (off by default);
clickup.list_id, clickup.assignee_id - for the reminder text; clickup.rules_file - where the recipe for the record
is described (empty - no link); clickup.skip_folders - project folders that are not logged in ClickUp.
A regular-expression heuristic, not semantics. Never fails: any error -> exit 0.
Call: python clickup.py offer|milestone (the mode is set in hooks.json through run.sh).
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from config import stop_block_mark, stop_loop_skip  # noqa: E402

TAIL_BYTES = 4 * 1024 * 1024
# Owner's confirmation words: EN and RU (the Russian forms are accepted as well).
DONE = re.compile(
    r"готов[оаы]|выполн(ил|ено|ена|или)|сдела(л|но|на|ли)|закрыл\w*\s+задач|"
    r"задач\w*\s+(выполн|готов|закрыт|сдел)|подтвержда\w+\s+(выполн|готов)|"
    r"можно\s+(закрывать|отмечать|заносить)|заверш(ил|ено|ена|или)|"
    r"отмет\w+\s+в\s+клик|занеси\s+в\s+клик|log.*clickup|"
    r"\b(done|finished|completed)\b|\bcan\s+(be\s+)?(closed?|marked)\b|\bclose\s+the\s+task\b|"
    r"\bmark\s+(it\s+)?(as\s+)?(done|complete[d]?)\b", re.I)
MENTION = re.compile(r"clickup|кликап|клик-?ап|в\s+клик|\bклик\b", re.I)
MILESTONES = [
    (re.compile(r"\bgit(?:\s+-C\s+(?:\"[^\"]*\"|\S+))?\s+push\b(?![^\n]*--dry-run)", re.I), "git push"),
    (re.compile(r"systemctl\s+restart\s+(?!--)\S+", re.I), "service restart after a deploy"),
    (re.compile(r"deploy[-_a-z]*\.sh|install\s+-o\s+\w+\s+-g\s+\w+", re.I), "deploy to a server"),
]


QUOTED = re.compile(r"```.*?```|«[^»]*»|\"[^\"\n]*\"|“[^”]*”|`[^`\n]*`", re.S)


def owner_words(text: str) -> str:
    """The owner's own words: quotes and text he asks to output (for example, "your answer must be: ...") do not count
    as confirmation of completion. A live check in 0.7.0: a quote with the word "completed" in a request triggered a reminder."""
    return QUOTED.sub(" ", text or "")


def settings(cfg):
    return {
        "list_id": str(cfg.get("clickup.list_id")).strip(),
        "assignee": str(cfg.get("clickup.assignee_id")).strip(),
        "rules": str(cfg.get("clickup.rules_file")).strip(),
        "skip": [s.lower() for s in cfg.get("clickup.skip_folders")],
    }


def state_path(session: str, kind: str) -> Path:
    from config import state_dir  # one state-folder rule for all hooks
    root = state_dir()
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", session or "nosession")[:100]
    return root / f"clickup_{kind}_{safe}.json"


def acked(session: str, kind: str, key: str) -> bool:
    """True if the key was already acknowledged (a repeat of the same prompt does not block); otherwise remembers it."""
    path = state_path(session, kind)
    try:
        seen = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        seen = {}
    if seen.get(key):
        return True
    seen[key] = True
    try:
        path.write_text(json.dumps(seen), encoding="utf-8")
    except OSError:
        pass
    return False


def offer_reminder(s: dict) -> str:
    where = f" (list {s['list_id']}, assignee {s['assignee']})" if s["list_id"] else ""
    rules = f" Recipe for the record: {s['rules']}." if s["rules"] else ""
    return ("CLICKUP: the owner may have confirmed that a task is done. If this session really completed a substantive, "
            "discrete task - OFFER to log it in ClickUp" + where + ", status completed. "
            "Only what is finished: unfinished work is not logged. Do not create the record silently - offer first; "
            "for small questions and intermediate steps do not offer." + rules)


def offer_block(s: dict) -> str:
    return ("clickup_offer: the owner's message looks like a confirmation of completion, but the answer has neither an "
            "offer to log the task in ClickUp nor a line saying why not. Offer to log only what is finished, or explain "
            "in one line why you do not offer (an intermediate step, an answer to a question).")


def milestone_block(what: str) -> str:
    return (f"clickup_milestone: this turn completed a milestone ({what}), and there is no offer to log it in ClickUp. "
            "Offer the owner a record only for the completed work (status completed; unfinished work is not logged) - "
            "or explain in one line why no record is needed. Do not create tasks silently.")


def read_tail_lines(path: str) -> list[str]:
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        if size > TAIL_BYTES:
            f.seek(size - TAIL_BYTES)
            data = f.read()
            data = data[data.find(b"\n") + 1:]
        else:
            data = f.read()
    return data.decode("utf-8", errors="replace").splitlines()


def is_prompt(entry: dict) -> bool:
    if entry.get("type") != "user" or entry.get("isSidechain") or entry.get("isMeta"):
        return False
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, str):
        return bool(content.strip())
    if isinstance(content, list):
        kinds = {c.get("type") for c in content if isinstance(c, dict)}
        return "tool_result" not in kinds and bool(kinds & {"text", "image", "document"})
    return False


def last_turn(lines: list[str]):
    """(text of the owner's last prompt, the agent's answers after it, turn key)."""
    last_user, answer, key = "", "", None
    cmds: list[str] = []
    for line in lines:
        try:
            entry = json.loads(line)
        except Exception:
            continue
        if not isinstance(entry, dict):
            continue
        if is_prompt(entry):
            content = (entry.get("message") or {}).get("content")
            txt = content if isinstance(content, str) else "\n".join(
                str(c.get("text", "")) for c in content if isinstance(c, dict) and c.get("type") == "text")
            txt = txt.strip()
            if not txt or re.match(r"^\s*(Stop hook feedback|<)", txt):
                continue
            last_user, answer, key, cmds = txt, "", entry.get("promptId") or entry.get("uuid"), []
        elif entry.get("type") == "assistant" and not entry.get("isSidechain"):
            content = (entry.get("message") or {}).get("content")
            if isinstance(content, list):
                for c in content:
                    if not isinstance(c, dict):
                        continue
                    if c.get("type") == "text" and c.get("text"):
                        answer += "\n" + str(c["text"])
                    if c.get("type") == "tool_use" and c.get("name") in ("Bash", "PowerShell"):
                        command = (c.get("input") or {}).get("command")
                        if command:
                            cmds.append(str(command))
    return last_user, answer, key, cmds


def milestone_of(cmds: list[str], skip: list[str]) -> str | None:
    for cmd in cmds:
        if any(folder and re.search(r"(?<![\w-])" + re.escape(folder) + r"(?![\w-])", cmd, re.I) for folder in skip):
            continue
        for rx, what in MILESTONES:
            if rx.search(cmd):
                return what
    return None


def handle(mode: str, data: dict, cfg) -> dict | None:
    s = settings(cfg)
    event = data.get("hook_event_name")
    session = str(data.get("session_id") or "")
    if event == "UserPromptSubmit" and mode == "offer":
        prompt = owner_words(str(data.get("prompt") or ""))
        if prompt and DONE.search(prompt):
            return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": offer_reminder(s)}}
        return None
    if event != "Stop" or stop_loop_skip("clickup.py", data):
        return None
    msg = data.get("last_assistant_message") or ""
    if MENTION.search(msg):
        return None
    tp = data.get("transcript_path")
    if not tp or not os.path.isfile(tp):
        return None
    last_user, answer, key, cmds = last_turn(read_tail_lines(tp))
    if mode == "offer":
        if not last_user or not DONE.search(owner_words(last_user)) or not answer or MENTION.search(answer):
            return None
        if acked(session, "offer", str(key or hash(last_user))):
            return None
        stop_block_mark("clickup.py", data)
        return {"decision": "block", "reason": offer_block(s)}
    what = milestone_of(cmds, s["skip"])
    if not what:
        return None
    if acked(session, "milestone", str(key or len(cmds))):
        return None
    stop_block_mark("clickup.py", data)
    return {"decision": "block", "reason": milestone_block(what)}


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "offer"
    try:
        import config
        if not config.hook_enabled("clickup_" + mode):
            return 0
        data = json.loads(sys.stdin.buffer.read().decode('utf-8-sig', 'replace') or '{}')
        out = handle(mode, data, config.load())
        if out:
            sys.stdout.write(json.dumps(out, ensure_ascii=True))
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
