"""transcript.py - shared session transcript reading for Stop hooks (pack 2).

The transcript is JSONL, written asynchronously; the tail is read up to TAIL_BYTES. A turn boundary is a real owner
prompt (not a system one, not isMeta, not a tool result, not a subagent sidechain).
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

TAIL_BYTES = 4 * 1024 * 1024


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


def is_prompt_boundary(entry: dict) -> bool:
    if entry.get("type") != "user" or entry.get("isSidechain") or entry.get("isMeta"):
        return False
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, str):
        return bool(content.strip())
    if isinstance(content, list):
        kinds = {c.get("type") for c in content if isinstance(c, dict)}
        return "tool_result" not in kinds and bool(kinds & {"text", "image", "document"})
    return False


OWNER_NON_PROMPT = ("<task-notification", "<command-", "<local-command", "Another Claude session sent")


def is_owner_prompt(entry: dict) -> bool:
    """A real prompt typed by the owner: a boundary with origin kind "human", no compact summary, no transcript-only
    notice, and no system wrapper (agent notification, command output, message of another session). An entry without
    an origin is not the owner's."""
    if not is_prompt_boundary(entry) or entry.get("isCompactSummary") or entry.get("isVisibleInTranscriptOnly"):
        return False
    if (entry.get("origin") or {}).get("kind") != "human":
        return False
    text = _entry_text(entry).lstrip()
    return not text.startswith(OWNER_NON_PROMPT)


def _entry_text(entry: dict) -> str:
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(c.get("text") or "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    return ""


def iter_entries(lines: list[str]):
    for line in lines:
        try:
            entry = json.loads(line)
        except Exception:
            continue
        if isinstance(entry, dict):
            yield entry


# ---------- subagent journal and context size (0.7.7) ----------

PROJECTS_DIR = Path(os.environ.get("LADDER_PROJECTS") or Path.home() / ".claude" / "projects")


def find_subagent_transcript(agent_id: str | None) -> Path | None:
    """Subagent journal `agent-<id>.jsonl` in the project folders (`<project>/<session>/subagents/`); None if absent."""
    if not agent_id or not PROJECTS_DIR.is_dir():
        return None
    name = f"agent-{agent_id}.jsonl"
    for pattern in (f"*/*/subagents/{name}", f"*/subagents/{name}"):
        for path in PROJECTS_DIR.glob(pattern):
            return path
    return None


def resolve_agent_name(main_path: str | None, name: str) -> str | None:
    """Agent id of the agent launched with `name` (the Agent call's `name` input) in the main session journal.
    The launch result carries the id (`toolUseResult.agentId`, or `agentId: <id>` in its text). None if not found."""
    if not main_path or not name or not os.path.isfile(main_path):
        return None
    try:
        entries = list(iter_entries(read_tail_lines(main_path)))
    except Exception:
        return None
    ids = set()
    for entry in entries:
        for block in ((entry.get("message") or {}).get("content") or []):
            if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") == "Agent":
                inp = block.get("input") if isinstance(block.get("input"), dict) else {}
                if inp.get("name") == name:
                    ids.add(block.get("id"))
    found = None
    for entry in entries:
        for block in ((entry.get("message") or {}).get("content") or []):
            if not (isinstance(block, dict) and block.get("type") == "tool_result" and block.get("tool_use_id") in ids):
                continue
            result = entry.get("toolUseResult") if isinstance(entry.get("toolUseResult"), dict) else {}
            agent_id = result.get("agentId")
            if not agent_id:
                text = block.get("content")
                text = " ".join(c.get("text", "") for c in text if isinstance(c, dict)) if isinstance(text, list) else str(text or "")
                m = re.search(r"agentId:\s*([A-Za-z0-9_-]+)", text)
                agent_id = m.group(1) if m else None
            if agent_id:
                found = str(agent_id)
    return found


def last_context_tokens(path: Path | None) -> int | None:
    """Context size of the journal's last request: input + cache read + cache write; None if there are no requests."""
    if path is None or not path.is_file():
        return None
    size = path.stat().st_size
    with open(path, "rb") as fh:
        if size > TAIL_BYTES:
            fh.seek(size - TAIL_BYTES)
            data = fh.read()
            data = data[data.find(b"\n") + 1:]
        else:
            data = fh.read()
    last = None
    for entry in iter_entries(data.decode("utf-8", errors="replace").splitlines()):
        if entry.get("type") != "assistant":
            continue
        usage = (entry.get("message") or {}).get("usage")
        if isinstance(usage, dict):
            last = ((usage.get("input_tokens") or 0) + (usage.get("cache_read_input_tokens") or 0)
                    + (usage.get("cache_creation_input_tokens") or 0))
    return last


# ---------- orchestrator session or not (compact gate) ----------

def _flag_path(session_id) -> Path:
    import config
    sid = re.sub(r"[^A-Za-z0-9_.-]", "_", str(session_id or "nosession"))
    return config.state_dir() / "orchestrator-session" / f"{sid}.json"


def mark_orchestrator(session_id) -> None:
    """Remember in the state file that this session is the orchestrator (Skill orchestrator or an Agent with a LADDER
    line). Kept outside the journal, so a Skill call older than the 4 MB tail does not hide the role."""
    path = _flag_path(session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"session_id": str(session_id or "")}, ensure_ascii=False), encoding="utf-8")


def is_marked_orchestrator(session_id) -> bool:
    try:
        return _flag_path(session_id).is_file()
    except Exception:
        return False


def is_orchestrator_session(path: str | None, session_id=None) -> bool:
    """True when the state file of the session says orchestrator, or (for a session that has no state file yet) the
    main session journal shows a Skill call with `orchestrator` in the name or an Agent with a `LADDER:` prompt. The
    journal hit is written to the state file. No transcript, or a read error - False (the mark is not set)."""
    if session_id and is_marked_orchestrator(session_id):
        return True
    if not path or not os.path.isfile(path):
        return False
    for entry in iter_entries(read_tail_lines(path)):
        if entry.get("isSidechain"):
            continue
        content = (entry.get("message") or {}).get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            inp = block.get("input") if isinstance(block.get("input"), dict) else {}
            hit = (block.get("name") == "Skill" and "orchestrator" in str(inp.get("skill") or "").lower()) or (
                block.get("name") == "Agent" and str(inp.get("prompt") or "").lstrip().startswith("LADDER:"))
            if hit:
                if session_id:
                    mark_orchestrator(session_id)
                return True
    return False
