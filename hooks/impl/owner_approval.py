#!/usr/bin/env python3
"""owner_approval.py - evidence that the owner approved an action in chat.

The `# owner-approved` marker is written by the model, so on its own it proves nothing. It lifts a ban only when the
session transcript shows all of the following:
  a) the owner's last prompt is a real human prompt (origin kind "human", not a summary, a notification, a command
     or a message of another session), at most `guard.owner_approval_minutes` old, with an approval word from
     `guard.owner_approval_words` (whole word, any letter case) and without a negation (no, not, don't, ...);
  b) every path the action names is the same path as a token of one of two texts: the owner's prompt, or the
     assistant message just before it when that message asks about deleting or overwriting the path (a line with a
     deletion verb and a question mark). The questions file is not a source: the model writes it.
Paths compare exactly after normalization (slashes, drive letter, case on Windows, trailing slash). Parent folders,
`.`, `..`, `~`, masks, variables, drive roots and shell globs are never approved.
Any missing piece - no approval. Errors - no approval (fail-closed for the evidence; the callers keep their bans).

Used by guard.py (model files, recursive deletion, the own-test registry), guard_decision.py (ask decisions) and
class_start_guard.py (Edit of the own-test registry). The marker is never needed for an Edit: only the evidence counts.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import transcript  # noqa: E402  (owner prompts, transcript tail)

# A path-like word of a command: with a slash or backslash, or a file name with an extension.
PATH_WORD = re.compile(r"[^\s\"'`;|&<>()=]*[/\\][^\s\"'`;|&<>()=]+|[^\s\"'`;|&<>()=/\\]+\.[A-Za-z0-9]{1,5}(?![\w/\\])")
IGNORED_PATHS = ("/dev/", "nul", "&1", "&2")
NEGATION = re.compile(r"(?<!\w)(?:не|нет|no|not|never|нельзя)(?!\w)|don'?t|don’t", re.I)
DELETE_VERB = re.compile(r"удал|стер|перезап|delete|remov|overwrit|erase|wipe", re.I)
# a path inside a text: the characters around it end a token (start, space, quote, bracket, punctuation)
LEFT_EDGE = r"(?:^|(?<=[\s\"'`(\[{<>=,;:«„“]))"
RIGHT_EDGE = r"/?(?=$|[\s\"'`)\]}<>,;:?!»”“]|\.(?:\s|$))"
FORBIDDEN_CHARS = set("*?$`[]{}")


def _text(entry: dict) -> str:
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(c.get("text") or "") for c in content
                         if isinstance(c, dict) and c.get("type") == "text")
    return ""


def _epoch(ts) -> float | None:
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def _words(cfg) -> list[str]:
    return [str(w).strip() for w in (cfg.get("guard.owner_approval_words") or []) if str(w).strip()]


def _normalize(text: str) -> str:
    """Comparable form of a path or of a text: slashes, drive letter `C:` for `/c/`, case on Windows."""
    t = str(text).strip().strip("\"'`").replace("\\", "/")
    t = re.sub(r"(?<![\w:])/([A-Za-z])/", r"\1:/", t)
    t = re.sub(r"(?<![\w])([A-Za-z]):(?=/)", lambda m: m.group(1).lower() + ":", t)  # drive letter, anywhere in a text
    if os.name == "nt":
        t = t.lower()
    return t


def _approved_path(path: str) -> str | None:
    """Normalized path when it may be approved at all; None for parent folders, `.`, `~`, masks, variables and roots."""
    p = _normalize(path)
    if not p or any(ch in FORBIDDEN_CHARS for ch in p) or p.startswith("~"):
        return None
    if re.fullmatch(r"[A-Za-z]:/?|/", p):
        return None
    if any(seg in (".", "..") for seg in p.split("/")):
        return None
    return p.rstrip("/") or None


def _named(path: str, texts: list[str]) -> bool:
    """True when the normalized path is a whole token of one of the texts (no longer path continues it)."""
    p = _approved_path(path)
    if p is None:
        return False
    pattern = re.compile(LEFT_EDGE + re.escape(p) + RIGHT_EDGE, re.M)
    return any(pattern.search(_normalize(t)) for t in texts if t)


QUOTED = re.compile(r"«[^»]*»|\"[^\"]*\"|`[^`]*`")
QUOTE_LINE = re.compile(r"^[ \t]*>.*$", re.M)


def _bare(text: str) -> str:
    """The owner's own words: quoted parts (`> ` lines, «...», "...", `...`) left out. The approval word and the
    negation are read from these words only: a quoted assistant sentence like «файл не удалён» is not the owner's
    no, and a quote in front of `да удали` does not push the approval word out of the head of the reply."""
    return QUOTED.sub(" ", QUOTE_LINE.sub(" ", text))


def _negated(text: str) -> bool:
    return NEGATION.search(text) is not None


def _question_lines(text: str) -> str:
    """Lines of the assistant message that ask about deleting or overwriting something (a question mark on the line)."""
    return "\n".join(line for line in text.splitlines() if "?" in line and DELETE_VERB.search(line))


APPROVAL_HEAD = 60  # the approval word starts its line; the head checked is the line's first characters
PATH_ABOVE = 3  # the paths of the approval may stand in the approval line or in this many non-empty lines above it


FORBID = re.compile(r"(?<!\w)(?:не трогай|не удаляй|не стирай|оставь|сохрани|keep|don'?t delete|do not delete"
                    r"|don'?t touch|do not touch)(?!\w)", re.I)


def _forbids_path(line: str) -> bool:
    """A line with a prohibition of deletion or touch (the list in FORBID) and a path in it. Such a line is never a
    source of approval above the yes line; a plain negation ("не нужен") does not count."""
    return FORBID.search(line) is not None and PATH_WORD.search(line) is not None


def _approval_window(owner: str, words: list[str]) -> str | None:
    """Text for the path check: the approval line and up to PATH_ABOVE non-empty lines directly above it. The approval
    word stands in the first APPROVAL_HEAD characters of a line, and that line has no negation (quoted parts left
    out). A pasted block above the approval line may hold paths and any words. None - no such line."""
    lines = owner.splitlines()
    for i, line in enumerate(lines):
        bare = _bare(line)
        if not bare.strip():
            continue
        head = bare.strip()[:APPROVAL_HEAD]
        if not any(re.match(re.escape(w) + r"(?!\w)", head, re.I) for w in words):
            continue  # the approval word starts the line (a yes inside a later clause is no yes)
        if _negated(bare):
            continue
        if PATH_WORD.search(line):
            return line  # the approval line names its own paths: only they are approved, not the lines above
        above = [ln for ln in lines[:i] if ln.strip() and not _forbids_path(ln)][-PATH_ABOVE:]
        return "\n".join(above + [line])
    return None
SHORT_REPLY = 200  # a longer reply approves only the paths it names itself (not the assistant's question)


def _key(entry: dict) -> str:
    """Identity of the owner's reply, to spend its approval once."""
    return str(entry.get("uuid") or hashlib.sha1((str(entry.get("timestamp")) + _text(entry)).encode("utf-8"))
               .hexdigest())


def _used_path() -> Path:
    import config
    return config.state_dir() / "owner-approval-used.json"


def _used_keys() -> list[str]:
    try:
        return [str(k) for k in json.loads(_used_path().read_text(encoding="utf-8"))]
    except Exception:
        return []


def evidence(payload: dict | None, cfg, now: float | None = None) -> dict | None:
    """{'owner', 'assistant', 'assistant_full', 'short', 'key'} when the owner's recent approval is in the transcript;
    None when it is not (no transcript, no recent owner prompt, no approval word at its start, a negation)."""
    try:
        path = str((payload or {}).get("transcript_path") or "")
        if not path or not os.path.isfile(path):
            return None
        entries = list(transcript.iter_entries(transcript.read_tail_lines(path)))
        idx = None
        for i in range(len(entries) - 1, -1, -1):
            if transcript.is_owner_prompt(entries[i]):
                idx = i
                break
        if idx is None:
            return None
        owner = _text(entries[idx])
        ts = _epoch(entries[idx].get("timestamp"))
        now = time.time() if now is None else now
        if ts is None or now - ts > float(cfg.get("guard.owner_approval_minutes")) * 60 or now - ts < -60:
            return None
        window = _approval_window(owner, _words(cfg))
        if window is None:
            return None
        full = ""
        for e in reversed(entries[:idx]):
            if e.get("type") == "assistant" and not e.get("isSidechain") and _text(e).strip():
                full = _text(e)
                break
        return {"owner": owner, "window": window, "assistant": _question_lines(full),
                "assistant_full": full if "?" in full else "",
                "short": len(owner.strip()) <= SHORT_REPLY, "key": _key(entries[idx])}
    except Exception:
        return None


def approved(payload: dict | None, cfg, paths: list[str], now: float | None = None,
             command: str | None = None) -> bool:
    """True when the owner's recent approval exists, is not spent yet, and names every path (see the module doc).
    A reply longer than SHORT_REPLY names paths only by itself. No paths: the command text itself must be in the
    assistant's question just before the yes (a yes to another question approves nothing)."""
    ev = evidence(payload, cfg, now)
    if ev is None or ev["key"] in _used_keys():
        return False
    if not paths:
        return _command_asked(command, ev)
    texts = [ev["window"], ev["assistant"]] if ev["short"] else [ev["window"]]
    return all(_named(str(p), texts) for p in paths)


def _command_asked(command: str | None, ev: dict) -> bool:
    """The command text is in the owner's own reply (he typed it) or in the assistant question before his yes."""
    core = re.sub(r"\s+", " ", re.sub(r"#\s*owner-approved\b", "", command or "", flags=re.I)).strip().lower()
    if len(core) < 4:
        return False
    owner = re.sub(r"\s+", " ", ev["owner"]).lower()
    asked = re.sub(r"\s+", " ", ev["assistant_full"]).lower()
    return core in owner or (bool(asked) and core in asked)


def consume(payload: dict | None, cfg, now: float | None = None) -> None:
    """Spend the owner's current approval: the command it lifted is the only one (a second command needs a new yes)."""
    ev = evidence(payload, cfg, now)
    if ev is None:
        return
    keys = _used_keys()
    if ev["key"] in keys:
        return
    path = _used_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps((keys + [ev["key"]])[-200:]), encoding="utf-8")


def command_paths(cmd: str) -> list[str]:
    """Path-like words of a command (flags, /dev/null and redirections left out) - for decisions without a target."""
    out: list[str] = []
    for w in PATH_WORD.findall(cmd or ""):
        w = w.strip("\"'`")
        if not w or w.startswith("-") or w.startswith("#") or any(w.lower().startswith(x) for x in IGNORED_PATHS):
            continue
        if w not in out:
            out.append(w)
    return out
