#!/usr/bin/env python3
"""agent_registry.py - the registry of model files the agent itself created (agent-created.jsonl, 0.10.31).

Why: a plain `rm` of an own test model used to need a line in own-test-files.txt, which the owner edits by hand, or
a fresh yes in chat with the path named. Now the hook records what the agent created, and the guard allows a plain
deletion of exactly those paths without a question. Everything not in the registry stays read-only from shell.

Writers: this hook only. The model cannot add a line: guard.py refuses shell writes to the file and class_start_guard.py
asks on Write/Edit of it (a removal of lines is allowed, an added line is not).

Hook: PostToolUse for Write (a new file) and for Bash / PowerShell (the upload answer of the local server and the
pruning of entries whose file is gone).
- Write: the tool result must be `type: "create"` (an overwrite is not recorded), the path has a model extension
  (hooks.model_extensions) and the file exists now.
- Bash / PowerShell: a curl to an `/api/` address with a JSON answer that has `saved` or `path` (absolute, with a model
  extension, existing file) - recorded. Every Bash / PowerShell result also prunes the entries whose file is gone.
- Each entry: {"path": "<as the tool wrote it>", "by": "Write" | "server", "at": "<ISO time>"}.

Fail-open: any error - silence. Nothing is raised to the hook runner.
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

REGISTRY_NAME = "agent-created.jsonl"
API_CALL = re.compile(r"\bcurl\b.*/api/", re.I | re.S)
JSON_FIELD = re.compile(r'"(saved|path)"\s*:\s*"((?:[^"\\]|\\.)+)"')


def registry_file(cfg) -> Path:
    return cfg.path("paths.state_dir") / REGISTRY_NAME


def _model_ext(cfg) -> re.Pattern | None:
    exts = [e.strip().lstrip(".") for e in cfg.get("hooks.model_extensions") if e and e.strip().lstrip(".")]
    if not exts:
        return None
    return re.compile(r"\.(?:" + "|".join(re.escape(e) for e in exts) + r")$", re.I)


def read_entries(cfg) -> list[dict]:
    out: list[dict] = []
    try:
        for line in registry_file(cfg).read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            if isinstance(rec, dict) and isinstance(rec.get("path"), str):
                out.append(rec)
    except Exception:
        pass
    return out


def read_paths(cfg) -> list[str]:
    """Paths of the registry, as lines for deletion.own_test_allowed (plain strings)."""
    return [str(rec["path"]) for rec in read_entries(cfg)]


def _write(cfg, entries: list[dict]) -> None:
    path = registry_file(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries)
    path.write_text(body, encoding="utf-8")


def record(cfg, path: str, by: str) -> bool:
    """Adds an existing model file created by the agent. True when a line was added."""
    ext = _model_ext(cfg)
    if ext is None or not path or not ext.search(path) or not os.path.isfile(path):
        return False
    entries = read_entries(cfg)
    if any(_same(e["path"], path) for e in entries):
        return False
    entries.append({"path": path, "by": by, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    _write(cfg, entries)
    return True


def prune(cfg) -> int:
    """Drops the entries whose file is gone (deleted by the agent's own rm). Returns the number dropped."""
    entries = read_entries(cfg)
    alive = [e for e in entries if os.path.exists(e["path"])]
    if len(alive) != len(entries):
        _write(cfg, alive)
    return len(entries) - len(alive)


def _same(a: str, b: str) -> bool:
    def key(p: str) -> str:
        return str(p).replace("\\", "/").rstrip("/").lower()
    return key(a) == key(b)


def server_paths(stdout: str) -> list[str]:
    """Values of `saved` / `path` in the JSON answer of the local server (escapes decoded)."""
    out: list[str] = []
    for _key, raw in JSON_FIELD.findall(stdout or ""):
        try:
            value = json.loads('"' + raw + '"')
        except Exception:
            continue
        if os.path.isabs(value) or re.match(r"^[A-Za-z]:[\\/]", value):
            out.append(value)
    return out


def _output_text(resp) -> str:
    if isinstance(resp, str):
        return resp
    if isinstance(resp, dict):
        return "\n".join(str(resp.get(k) or "") for k in ("stdout", "output", "text"))
    return ""


def handle(data: dict, cfg) -> list[str]:
    """Records/prunes for one PostToolUse payload; returns the paths recorded (for tests)."""
    tool = data.get("tool_name")
    tin = data.get("tool_input") or {}
    resp = data.get("tool_response")
    added: list[str] = []
    if tool == "Write":
        kind = resp.get("type") if isinstance(resp, dict) else None
        path = str(tin.get("file_path") or "")
        if kind == "create" and record(cfg, path, "Write"):
            added.append(path)
    elif tool in ("Bash", "PowerShell"):
        cmd = str(tin.get("command") or "")
        if API_CALL.search(cmd):
            for path in server_paths(_output_text(resp)):
                if record(cfg, path, "server"):
                    added.append(path)
        prune(cfg)
    return added


def main() -> None:
    try:
        import config
        data = json.loads(sys.stdin.buffer.read().decode("utf-8-sig", "replace") or "{}")
        handle(data, config.load())
    except Exception:
        return  # fail-open


if __name__ == "__main__":
    main()
