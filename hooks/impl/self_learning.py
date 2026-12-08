#!/usr/bin/env python
"""Stop hook for self-learning. Three checks; each blocks the stop at most once for the same text:

1) MISTAKE (error_logger): the last reply admits an own mistake ("my bug", "I forgot", "I broke", "I will fix",
   Russian equivalents too) and the error journal folder (paths.errors_dir) has no entries from the last 20 minutes
   -> create an entry from the template.
   Switch: hooks.error_logger=false.
2) DOCS AND HEALTH: the turn changed files in the git tree, or the active task lags behind the work -> a checklist
   (errors, docs, the check command project.health_command, the resume block in the task checklist).
   Switch: hooks.self_learning=false.

Stop contract: stdin JSON {stop_hook_active, last_assistant_message, session_id, ...}; stdout
{"decision":"block","reason":...} or nothing (allow). Loop-safe via stop_hook_active. Any error -> allow.
Project values come from .claude/orchestra.json: paths.tasks_dir, paths.task_registry, paths.errors_dir,
project.health_command, project.changelog_file, paths.state_dir.

Contract: the checks read the owner's and the agent's text, which is in Russian, so the Russian phrases stay next to
the English ones (MISTAKE, the registry status "в работе" / "in progress", the resume heading in both languages).
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from config import stop_block_mark, stop_loop_skip  # noqa: E402

CHECKLIST_GRACE_S = 15 * 60
ERROR_WINDOW_S = 20 * 60
RESUME_HEADER = "## Где остановились"      # contract: heading in task CHECKLIST.md files (Russian)
RESUME_HEADER_EN = "## Where we stopped"    # the same block, English heading
REPORT_GLOB = "*.report.json"

# An admitted own mistake (not a description of someone else's). Russian and English phrases.
MISTAKE = re.compile(
    r"\b(?:мой\s+(?:баг|косяк|прокол|ошибк\w+)|я\s+(?:ошибся|ошибл\w*|забыл|сломал|накосячил|исправлю|перезапущ\w*)|"
    r"\bисправлю\s+(?:сво\w+|эту|эту\s+ошибку)|\bдопустил\s+ошибку\b|\bмоя\s+ошибка\b|"
    r"\bошибка\s+в\s+(?:мо|самом|прошлом)|\bпришлось\s+(?:перезапустить|переделать|исправлять)\b|"
    r"\bзабыл\s+(?:учесть|проверить|задать|указать)\b|\bсломал\b|\bналомал\b|"
    r"\bmy\s+(?:bug|mistake|fault|error|oversight)\b|"
    r"\bI\s+(?:made\s+a\s+mistake|messed\s+up|broke|forgot|got\s+it\s+wrong|was\s+wrong|will\s+fix)\b|"
    r"\bhad\s+to\s+(?:redo|fix|restart)\b|\bforgot\s+to\s+(?:check|add|set|specify)\b)", re.I | re.U)


def allow() -> None:
    sys.exit(0)


def state_root() -> Path:
    from config import state_dir  # one state-folder rule for all hooks
    return state_dir()


def journal_touched(cfg) -> bool:
    folder = cfg.path("paths.errors_dir")
    if not folder.is_dir():
        return False
    now = time.time()
    return any(p.suffix == ".md" and now - p.stat().st_mtime <= ERROR_WINDOW_S for p in folder.iterdir())


def mistake_reason(data: dict, cfg) -> str | None:
    """Block text if a mistake is admitted without a journal entry, and this text was not yet acknowledged."""
    if not cfg.get("hooks.error_logger"):
        return None
    msg = data.get("last_assistant_message") or ""
    if not MISTAKE.search(msg) or journal_touched(cfg):
        return None
    digest = hashlib.sha256(msg.encode("utf-8", "replace")).hexdigest()
    session = re.sub(r"[^A-Za-z0-9_.-]", "_", str(data.get("session_id") or "nosession"))
    state = state_root() / "error_logger" / (session + ".json")
    try:
        seen = json.loads(state.read_text(encoding="utf-8")).get("acked", [])
    except Exception:
        seen = []
    if digest in seen:
        return None
    try:
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(json.dumps({"acked": (seen + [digest])[-200:]}), encoding="utf-8")
    except OSError:
        return None  # the acknowledgement could not be saved - do not block (no risk of a loop)
    errors = cfg.get("paths.errors_dir")
    return ("UNRECORDED MISTAKE (self_learning.py): the reply admits an own mistake, but the error journal "
            f"{errors}/ has no entries for the last 20 minutes. Create an entry from the journal template (what happened, "
            "the cause, how to prevent a repeat) and a line in the index. If the entry already exists - repeat the stop "
            "with the same text.")


EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
# A redirection to a file: `>` or `>>`. `>&N` (descriptor copy such as 2>&1) and `> /dev/null` are not writes to files.
WRITE_REDIRECT = re.compile(r"(?<!&)>>?(?!&)\s*(?!/dev/null\b)\S")
WRITE_SHELL = re.compile(r"\bsed\s+-i|\btee\b|\bcp\b|\bmv\b|\brm\b|\bmkdir\b|\btouch\b|\bgit\s+(?:-C\s+\S+\s+)?"
                         r"(?:commit|add|checkout|apply|am|merge|rebase|restore|mv|rm)\b|Set-Content|Out-File|"
                         r"Add-Content|New-Item|Remove-Item|Copy-Item|Move-Item", re.I)
WRITE_OPEN = re.compile(r"\bopen\(.*['\"]w", re.I)  # python -c "open(...,'w')": checked on the whole text
QUOTED = re.compile(r"\"[^\"\n]*\"|'[^'\n]*'")


def shell_writes(command: str) -> bool:
    """True when a shell command writes a file. A word inside quotes is data (grep "rm" docs/ writes nothing)."""
    bare = QUOTED.sub('""', command)
    return bool(WRITE_REDIRECT.search(bare) or WRITE_SHELL.search(bare) or WRITE_OPEN.search(command))


def turn_writes(transcript: str | None) -> list[tuple[str, dict]]:
    """Write calls of the current turn (since the last owner prompt) that neither a hook nor permissions rejected:
    [(tool name, input)]. No transcript - empty: no block without proof that files were edited."""
    if not transcript or not os.path.isfile(transcript):
        return []
    from transcript import is_prompt_boundary, read_tail_lines, iter_entries
    writes: dict[str, tuple[str, dict]] = {}  # id of a write call -> (name, input), in call order
    rejected: set[str] = set()                 # ids of calls that a hook or permissions rejected (not an edit)
    for entry in iter_entries(read_tail_lines(transcript)):
        if is_prompt_boundary(entry):
            writes, rejected = {}, set()
            continue
        content = (entry.get("message") or {}).get("content")
        for c in content if isinstance(content, list) else []:
            if not isinstance(c, dict):
                continue
            if c.get("type") == "tool_result" and _rejected(c):
                rejected.add(str(c.get("tool_use_id") or ""))
                continue
            if entry.get("type") != "assistant" or entry.get("isSidechain") or c.get("type") != "tool_use":
                continue
            name, inp = c.get("name") or "", c.get("input") or {}
            if name in EDIT_TOOLS or (name in ("Bash", "PowerShell")
                                      and shell_writes(str(inp.get("command") or ""))):
                writes[str(c.get("id") or "")] = (name, inp if isinstance(inp, dict) else {})
    return [w for k, w in writes.items() if k not in rejected]


def turn_changed_files(transcript: str | None) -> bool:
    """Did the current turn have a write call that no hook or permission rejected."""
    return bool(turn_writes(transcript))


SHELL_TOKEN = re.compile(r"\"([^\"]*)\"|'([^']*)'|([^\s\"'|;&<>()]+)")


def _shell_paths(command: str) -> list[str]:
    """Path candidates from a write command: words, including those after `>`; quotes are removed."""
    return [next(g for g in m.groups() if g) for m in SHELL_TOKEN.finditer(command) if any(m.groups())]


def _rel(path: str, root: Path) -> str | None:
    """Path relative to the project root (posix), or None if it is outside the project."""
    if not path:
        return None
    p = Path(path)
    if not p.is_absolute():
        p = root / p
    try:
        return p.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return None


def _watched(rel: str, patterns: list[str]) -> bool:
    for pat in patterns:
        pat = pat.strip().replace("\\", "/").strip("/")
        if pat and (rel == pat or rel.startswith(pat + "/") or fnmatch.fnmatchcase(rel, pat)):
            return True
    return False


def watched_write(cfg, root: Path, writes: list[tuple[str, dict]]) -> bool:
    """The turn wrote a file from self_learning.watch_paths (Edit/Write/MultiEdit/NotebookEdit - the tool's path;
    a shell write - the paths from the command)."""
    patterns = list(cfg.get("self_learning.watch_paths") or [])
    if not patterns:
        return False
    for name, inp in writes:
        if name in ("Bash", "PowerShell"):
            candidates = _shell_paths(str(inp.get("command") or ""))
        else:
            candidates = [str(inp.get("file_path") or inp.get("notebook_path") or inp.get("path") or "")]
        for cand in candidates:
            rel = _rel(cand, root)
            if rel is not None and _watched(rel, patterns):
                return True
    return False


def is_git_repo(root: Path) -> bool:
    try:
        out = subprocess.run(["git", "rev-parse", "--is-inside-work-tree"], capture_output=True, text=True,
                             timeout=8, cwd=root)
    except (OSError, subprocess.SubprocessError):
        return False
    return out.returncode == 0 and out.stdout.strip() == "true"


# Contract: a hook rejection in tool output (Russian wording "отклонён хуком" kept next to the English ones).
REJECTED = re.compile(r"hook error|permissionDecision|\"decision\"\s*:\s*\"block\"|отклон[её]н\w* хуком", re.I)


def _rejected(result: dict) -> bool:
    """A tool_result that a hook (deny/block) or permissions rejected: the result text is not an executed write."""
    body = result.get("content")
    text = body if isinstance(body, str) else " ".join(
        str(x.get("text", "")) for x in body if isinstance(x, dict)) if isinstance(body, list) else ""
    return bool(result.get("is_error")) and bool(REJECTED.search(text)) or bool(REJECTED.search(text) and "hook" in text.lower())


def git_status(root: Path) -> str:
    return subprocess.run(["git", "status", "--porcelain", "-z"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=8, cwd=root).stdout


def stale_checklist(cfg, root: Path) -> str | None:
    registry_path = cfg.path("paths.task_registry")
    if not registry_path.is_file():
        return None
    registry = registry_path.read_text(encoding="utf-8")
    tasks_dir = cfg.path("paths.tasks_dir")
    found: list[str] = []
    # Contract: the registry status "в работе" (Russian) or "in progress" (English).
    for folder in re.findall(r"\(([^)/]+)/README\.md\)[^\n]*\|\s*(?:в работе|in progress)", registry):
        checklist = tasks_dir / folder / "CHECKLIST.md"
        if not checklist.is_file():
            continue
        text = checklist.read_text(encoding="utf-8")
        if RESUME_HEADER not in text and RESUME_HEADER_EN not in text:
            found.append(f"{checklist.relative_to(root).as_posix()} has no resume block "
                         f"(\"{RESUME_HEADER_EN[3:]}\" or \"{RESUME_HEADER[3:]}\")")
            continue
        status = git_status(root)
        work = [root / entry[3:] for entry in status.split("\0") if len(entry) > 3]
        state = cfg.path("paths.state_dir")
        work += [p for p in state.rglob(REPORT_GLOB) if p.is_file()] if state.is_dir() else []
        work = [p for p in work if p.exists() and p.resolve() != checklist.resolve()]
        if not work:
            continue
        newest = max(work, key=lambda p: p.stat().st_mtime)
        if newest.stat().st_mtime > checklist.stat().st_mtime + CHECKLIST_GRACE_S:
            found.append(f"{checklist.relative_to(root).as_posix()} is older than the last work "
                         f"({newest.relative_to(root).as_posix()})")
    if not found:
        return None
    return ("CONTINUE FROM A NEW SESSION: " + "; ".join(found) + ". Update the resume block "
            "(\"Where we stopped\": what is done, what is in progress, what waits for the owner, what is not committed) "
            "and the statuses of the items.")


def build_reason(cfg) -> str:
    health = cfg.get("project.health_command")
    changelog = cfg.get("project.changelog_file")
    errors = cfg.get("paths.errors_dir")
    lines = [
        "SELF-LEARNING PASS - this turn changed files. Before finishing:",
        f"1) MISTAKES: was there a mistake in the session (wrong diff, regression, misunderstood requirement, overwritten "
        f"code, going beyond the scope)? If so - create {errors}/YYYY-MM-DD_<slug>.md and a line in the index of this task.",
        "2) DOCS: did the behavior, CLI, format or a rule change? Then update the docs in this same task"
        + (f" and {changelog}" if changelog else "") + "; grep the repository for the changed concept.",
    ]
    if health:
        lines.append(f"3) HEALTH: run `{health}` and make sure nothing is left broken.")
    lines.append("4) CONTINUITY: is the resume block (\"Where we stopped\") in the active task checklist current? "
                 "Is a commit proposed if the owner accepted the result?")
    lines.append("If everything is already done or the edits are trivial - confirm briefly and finish.")
    return "\n".join(lines)


def main() -> int:
    try:
        from config import load
        data = json.loads(sys.stdin.buffer.read().decode('utf-8-sig', 'replace') or '{}')
    except Exception:
        allow()
    if stop_loop_skip("self_learning.py", data):
        allow()
    try:
        cfg = load()
    except Exception:
        allow()
    parts: list[str] = []
    try:
        mistake = mistake_reason(data, cfg)
        if mistake:
            parts.append(mistake)
    except Exception:
        pass  # fail-open: a failure of the mistake check does not block
    if cfg.get("hooks.self_learning"):
        try:
            root = cfg.project_dir
            stale = stale_checklist(cfg, root)
            # the "changed files" block - only if this turn really changed files; a dirty tree from others or
            # untracked files in a turn without edits does not count (live check 0.6.0, 27 sessions)
            writes = turn_writes(data.get("transcript_path"))
            if not writes:
                out = ""
            elif is_git_repo(root):
                out = git_status(root).strip()
            else:
                # without git the tree is not visible: block by the self_learning.watch_paths list (0.7.2)
                out = "watched" if watched_write(cfg, root, writes) else ""
        except Exception:
            stale, out = None, ""
        if out:
            reason = build_reason(cfg)
            if stale:
                reason += "\n\nNOW: " + stale
            parts.append(reason)
        elif stale:
            parts.append(stale)
    if parts:
        stop_block_mark("self_learning.py", data)
        print(json.dumps({"decision": "block", "reason": "\n\n".join(parts)}, ensure_ascii=True))
    allow()
    return 0


if __name__ == "__main__":
    sys.exit(main())
