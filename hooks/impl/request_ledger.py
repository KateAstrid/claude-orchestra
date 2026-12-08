"""Request ledger (0.10.7): every request of the owner in an orchestrator session is recorded and must be closed.

The orchestrator used to drop requests silently (a started task left half-done, a promised launch never made,
a named model replaced). The ledger is a machine record: a request is a line in `ledger.file` (JSONL, append-only),
and the turn cannot end while an old request stays open.

Hook modes (hooks.json; the orchestrator-session check is the same as in after_compact.py):
  prompt  - UserPromptSubmit: a request-like owner message is appended with status "open".
  stop    - Stop: open rows older than `ledger.grace_min` minutes - one block per turn (stop_hook_active loop guard).
  start   - SessionStart (startup, compact): the open rows go into the context.
CLI modes (scripts/ledger.sh):
  close <id> (--task N [--agent NAME] | --answered | --declined "why")
  list

Closing is a new line with the same id and status "closed" (the file is never rewritten). Fail-open: any error - silence.
Config: ledger.enabled, ledger.file, ledger.grace_min.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from config import stop_block_mark, stop_loop_skip  # noqa: E402

TEXT_LIMIT = 200
MAX_LISTED = 10

# A message is a request when it asks a question or contains a verb of a request (ru + en). False positives are allowed.
REQUEST = re.compile(
    r"\?|\b(сдела|проверь|провер|запусти|запуст|добавь|исправ|покажи|покаж|напиши|перенес|убери|удали|объясни"
    r"|посмотри|найди|почини|обнови|закро|включи|выключи|сверь|расскажи|давай|нужно|надо|хочу|запиш|реши|поменя"
    r"|измени|создай|установи|настро|продолж|заверш|возьми|верни|отмени|перезапусти|вычисти|пришли|переделай"
    r"|please|make|run|fix|check|add|remove|update|show|write|create|test|deploy|merge|push|build|start|launch"
    r"|explain|find|review|implement|install|restart|stop|close|delete|rename|change|tell|send|finish|continue)",
    re.I | re.U)
NOISE_PREFIXES = ("<task-notification", "<system-reminder", "<command-", "<local-command")


def allow() -> None:
    sys.exit(0)


def is_request(text: str) -> bool:
    """A request: not a notification, not a system insert, not only quoted model text, and a verb or a question."""
    s = (text or "").strip()
    if not s or s.startswith(NOISE_PREFIXES) or "<system-reminder" in s or "<task-notification" in s:
        return False
    lines = [ln for ln in s.splitlines() if ln.strip()]
    if lines and all(ln.lstrip().startswith(">") for ln in lines):
        return False  # only a quote of the model's answer
    return bool(REQUEST.search(s))


def row_id(session: str, text: str, ts: float) -> str:
    return hashlib.sha256(f"{ts:.6f}|{session}|{text}".encode("utf-8", "replace")).hexdigest()[:10]


def read_rows(path: Path) -> dict[str, dict]:
    """The latest state of every request: id -> row (open or closed). Broken lines are skipped."""
    rows: dict[str, dict] = {}
    if not path.is_file():
        return rows
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except Exception:
            continue
        if isinstance(row, dict) and row.get("id"):
            rows[str(row["id"])] = row  # the file is append-only: the last line of an id is its state
    return rows


def open_rows(path: Path) -> list[dict]:
    return sorted((r for r in read_rows(path).values() if r.get("status") == "open"), key=lambda r: r.get("ts", 0))


def append(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def is_orchestrator(data: dict) -> bool:
    import transcript
    return transcript.is_orchestrator_session(data.get("transcript_path"), data.get("session_id"))


def load_cfg():
    from config import load
    return load()


def ledger_file(cfg) -> Path:
    return cfg.path("ledger.file")


def script_path() -> str:
    """The closing command for the model: plugin scripts/ledger.sh with forward slashes (works in Git Bash)."""
    return (HERE.parent.parent / "scripts" / "ledger.sh").as_posix()


def close_hint() -> str:
    return (f'bash "{script_path()}" close <id> --task <N> [--agent <name>] | --answered | --declined "<why>"')


def describe(row: dict, now: float) -> str:
    age = int((now - float(row.get("ts", now))) / 60)
    return f'{row.get("id")} ({age} min): {row.get("text", "")}'


# ---------- hook modes ----------

def on_prompt(data: dict) -> None:
    cfg = load_cfg()
    if not cfg.get("ledger.enabled") or not is_orchestrator(data):
        return
    text = str(data.get("prompt") or "")
    if not is_request(text):
        return
    now = time.time()
    session = str(data.get("session_id") or "nosession")
    flat = " ".join(text.split())
    append(ledger_file(cfg), {"id": row_id(session, text, now), "ts": round(now, 3),
                              "session_id": session, "text": flat[:TEXT_LIMIT], "status": "open"})


def on_stop(data: dict) -> None:
    if stop_loop_skip("request_ledger.py", data):
        return  # one block per turn: the model already got the reason in this turn
    cfg = load_cfg()
    if not cfg.get("ledger.enabled") or not is_orchestrator(data):
        return
    now = time.time()
    grace = float(cfg.get("ledger.grace_min")) * 60
    old = [r for r in open_rows(ledger_file(cfg)) if now - float(r.get("ts", now)) > grace]
    if not old:
        return
    lines = "\n".join("- " + describe(r, now) for r in old[:MAX_LISTED])
    more = f"\n(and {len(old) - MAX_LISTED} more)" if len(old) > MAX_LISTED else ""
    reason = ("OPEN REQUESTS (request_ledger.py): the owner's requests below are not closed. For each one: do it "
              "(then close with the task number and the agent), or give the answer (close --answered), or refuse with "
              "the reason (close --declined \"why\"). Do not end the turn with them open.\n"
              f"{lines}{more}\nClose command: {close_hint()}")
    stop_block_mark("request_ledger.py", data)
    print(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=True))


def on_start(data: dict) -> None:
    if data.get("source", "startup") not in ("startup", "compact"):
        return
    cfg = load_cfg()
    if not cfg.get("ledger.enabled") or not is_orchestrator(data):
        return
    now = time.time()
    rows = open_rows(ledger_file(cfg))
    if not rows:
        return
    text = ("OPEN REQUESTS of the owner (request_ledger.py): close each one before the next step - do it, or close "
            "with the task number, or answer, or refuse with the reason.\n"
            + "\n".join("- " + describe(r, now) for r in rows[:MAX_LISTED])
            + f"\nClose command: {close_hint()}")
    # ASCII-escaped: on Windows a pipe to the host may use a non-UTF-8 code page, and Cyrillic would fail to print
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}},
                     ensure_ascii=True))


# ---------- CLI ----------

def cli_close(argv: list[str]) -> int:
    if not argv:
        print("usage: ledger.sh close <id> (--task N [--agent NAME] | --answered | --declined \"why\")", file=sys.stderr)
        return 2
    rid, rest = argv[0], argv[1:]
    cfg = load_cfg()
    path = ledger_file(cfg)
    row = read_rows(path).get(rid)
    if row is None:
        print(f"no request with id {rid} in {path}", file=sys.stderr)
        return 1
    close = {"id": rid, "ts": round(time.time(), 3), "status": "closed", "text": row.get("text", "")}
    ok = False
    if len(rest) >= 2 and rest[0] == "--task" and rest[1].strip():
        tail = rest[2:]
        ok = not tail or (len(tail) == 2 and tail[0] == "--agent" and tail[1].strip())
        if ok:
            close["resolution"] = f"task {rest[1].strip()}"
            if tail:
                close["agent"] = tail[1].strip()
    elif rest == ["--answered"]:
        close["resolution"], ok = "answered", True
    elif len(rest) == 2 and rest[0] == "--declined" and rest[1].strip():
        close["resolution"], ok = "declined: " + rest[1].strip(), True
    if not ok:
        print("close needs one of: --task N [--agent NAME] | --answered | --declined \"why\"", file=sys.stderr)
        return 2
    append(path, close)
    print(f"closed {rid}: {close['resolution']}")
    return 0


def cli_list() -> int:
    cfg = load_cfg()
    rows = open_rows(ledger_file(cfg))
    now = time.time()
    if not rows:
        print("no open requests")
    for r in rows:
        print(describe(r, now))
    return 0


def main(argv: list[str]) -> int:
    try:  # Cyrillic in the CLI output: a Windows pipe may use a non-UTF-8 code page
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    mode = argv[0] if argv else ""
    if mode == "close":
        return cli_close(argv[1:])
    if mode == "list":
        return cli_list()
    data: dict = {}
    if mode in ("prompt", "stop", "start"):
        try:
            data = json.loads(sys.stdin.buffer.read().decode("utf-8-sig", "replace") or "{}")
        except Exception:
            allow()
        {"prompt": on_prompt, "stop": on_stop, "start": on_start}[mode](data)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except SystemExit:
        raise
    except Exception:
        sys.exit(0)  # fail-open
