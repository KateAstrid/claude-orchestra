#!/usr/bin/env python
"""staged_json_guard.py - a commit must not carry invalid JSON (pack 2, 0.7.0; off by default).

Why: a partial stage (`git apply --cached --unidiff-zero`) without context lines inserted a hook entry into
settings.json in the wrong place: the array lost a comma, and the broken file went into a push. `git apply --check`
only confirmed that the patch applies.

PreToolUse (Bash | PowerShell): the command contains `git commit` -> every staged *.json (added, copied, modified,
renamed) is read from the index (`git show :<path>`) and parsed; an error -> deny with the file and the reason.
The repository is the folder from `cd <dir>` or `git -C <dir>`, otherwise the cwd. Any error -> allow (exit 0).
Switch: hooks.staged_json_guard=true.
"""
import json
import os
import re
import subprocess
import sys

COMMIT = re.compile(r"\bgit\b(?:\s+-C\s+(?:\"[^\"]+\"|'[^']+'|\S+))?\s+commit\b")
GIT_C = re.compile(r"\bgit\s+-C\s+(\"[^\"]+\"|'[^']+'|\S+)")
CD_SIMPLE = re.compile(r"\bcd\s+(?:-d\s+)?(\"[^\"]+\"|'[^']+'|[^\s;&|]+)")


def to_windows(path):
    path = path.strip().strip("\"'")
    m = re.match(r"^/([a-zA-Z])/(.*)$", path)
    if m:
        path = f"{m.group(1).upper()}:/{m.group(2)}"
    return path


def repo_dir(command, cwd):
    m = GIT_C.search(command)
    if m:
        return to_windows(m.group(1))
    m = CD_SIMPLE.search(command)
    if m:
        d = to_windows(m.group(1))
        if os.path.isdir(d):
            return d
    return cwd or os.getcwd()


def invalid_staged_json(repo):
    names = subprocess.run(["git", "-C", repo, "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"],
                           capture_output=True)
    if names.returncode != 0:
        return []
    bad = []
    for name in names.stdout.decode("utf-8", "replace").split("\0"):
        if not name.lower().endswith(".json"):
            continue
        blob = subprocess.run(["git", "-C", repo, "show", f":{name}"], capture_output=True)
        if blob.returncode != 0:
            continue
        try:
            json.loads(blob.stdout.decode("utf-8-sig"))
        except ValueError as e:
            bad.append(f"{name}: {e}")
    return bad


GIT_ADD = re.compile(r"\bgit\b(?:\s+-C\s+(?:\"[^\"]+\"|'[^']+'|\S+))?\s+add\b")


def invalid_worktree_json(repo):
    """Modified and new *.json in the working copy that this same command will add to the index (git add in it)."""
    names = subprocess.run(["git", "-C", repo, "ls-files", "-m", "-o", "--exclude-standard", "-z"], capture_output=True)
    if names.returncode != 0:
        return []
    bad = []
    for name in names.stdout.decode("utf-8", "replace").split("\0"):
        if not name.lower().endswith(".json"):
            continue
        path = os.path.join(repo, name)
        try:
            with open(path, "rb") as fh:
                json.loads(fh.read().decode("utf-8-sig"))
        except OSError:
            continue
        except ValueError as e:
            bad.append(f"{name} (working copy): {e}")
    return bad


def main():
    try:
        import config
        if not config.hook_enabled("staged_json_guard"):
            return 0
        data = json.loads(sys.stdin.buffer.read().decode('utf-8-sig', 'replace') or '{}')
        if data.get("tool_name") not in ("Bash", "PowerShell"):
            return 0
        command = (data.get("tool_input") or {}).get("command") or ""
        if not COMMIT.search(command):
            return 0
        repo = repo_dir(command, data.get("cwd") or "")
        bad = invalid_staged_json(repo)
        if GIT_ADD.search(command):
            # `git add X && git commit` in one command: at PreToolUse X is not in the index yet - read the working copy
            bad += invalid_worktree_json(repo)
        if not bad:
            return 0
        reason = ("The index holds invalid JSON - such a commit breaks the config for everyone who gets it: " + "; ".join(bad) +
                  ". Rebuild the index content (HEAD version plus your own lines), check `git show :<path>`, and only "
                  "then commit.")
        out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                      "permissionDecisionReason": reason}}
        sys.stdout.write(json.dumps(out, ensure_ascii=True))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
