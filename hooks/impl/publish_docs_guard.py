#!/usr/bin/env python
"""publish_docs_guard.py - documents that go to a shared repository for colleagues must pass humanizer and carry no correspondence traces.

PreToolUse (Bash | PowerShell): `git commit` (including `git -C <repo> commit`) in a repository from publish_docs.shared_repos
(the name of the top-level folder of the working copy) with changed Markdown files for readers (everything except CLAUDE.md, .claude/,
errors/) -> the added lines are checked:
  1. the humanizer skill was applied since the owner's last real prompt (as in humanizer_guard.py);
  2. cold_reader.scan(..., 'page') finds no correspondence traces.
Any check failed -> deny with a list. Repeating the same commit with the same text passes (the hash is remembered).
Files whose first line is `<!-- generated:` are tables from a generator and are not checked. Never raises: an error -> exit 0.
Switch: hooks.publish_docs_guard=true and a non-empty publish_docs.shared_repos (off by default).
"""
import hashlib
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

AGENT_ONLY = re.compile(r"(^|/)(CLAUDE\.md|\.claude/|errors/)", re.I)
GENERATED_MARKER = "<!-- generated:"
ARG = r"(?:[^\s\"']|\"[^\"]*\"|'[^']*')+"
GIT_COMMIT = re.compile(r"\bgit((?:\s+-[cC]\s+" + ARG + r")*)\s+commit\b(?P<rest>[^\n;&|]*)")
DASH_C = re.compile(r"(?<!\S)-C\s+(" + ARG + r")")
GIT_ADD = re.compile(r"\bgit(?:\s+-[cC]\s+" + ARG + r")*\s+add\b")

DENY_HUMANIZER = ("DOCUMENT FOR COLLEAGUES WITHOUT HUMANIZER: the commit in {repo} adds text to {files}. Before committing "
                  "to the shared repository, each document goes through the humanizer skill (Skill tool, skill \"humanizer\"; "
                  "do not change facts), then repeat the commit. If the changes are not prose (a table, a config), repeat the "
                  "same commit without changes - a repeat is let through.")
DENY_TRACES = ("DOCUMENT FOR COLLEAGUES WITH CORRESPONDENCE TRACES: commit in {repo}, files {files}. Found:\n{items}\n"
               "Rewrite these places for a reader who did not see the correspondence, then repeat the commit. If a fragment is "
               "appropriate (a quote, a term explained right there), repeat the same commit without changes.")


def run_git(repo, *args):
    r = subprocess.run(["git", "-c", "core.quotepath=false", "-C", repo, *args], capture_output=True, timeout=10)
    if r.returncode != 0:
        return None
    return r.stdout.decode("utf-8", errors="replace")


def commit_repo(command, cwd):
    m = GIT_COMMIT.search(command or "")
    if not m:
        return None, False
    base = cwd or os.getcwd()
    for c in DASH_C.finditer(m.group(1) or ""):
        p = c.group(1).replace('"', "").replace("'", "")
        base = p if os.path.isabs(p) or re.match(r"^[A-Za-z]:", p) else os.path.join(base, p)
    rest = m.group("rest") or ""
    return base, bool(re.search(r"(?:^|\s)(?:--all\b|-[a-zA-Z]*a[a-zA-Z]*\b)", rest))


def reader_md(name):
    n = name.replace("\\", "/")
    return n.lower().endswith(".md") and not AGENT_ONLY.search(n)


def generated(repo, name):
    try:
        with open(os.path.join(repo, name), encoding="utf-8", errors="replace") as fh:
            return fh.readline().startswith(GENERATED_MARKER)
    except OSError:
        return False


def added_text(repo, all_flag, adds_files=False):
    names = (run_git(repo, "diff", "--cached", "--name-only", "--diff-filter=ACMR") or "").splitlines()
    diffs = [("--cached",)]
    if all_flag or adds_files:
        names += (run_git(repo, "diff", "--name-only", "--diff-filter=ACMR") or "").splitlines()
        diffs.append(())
    untracked = set()
    if adds_files:
        untracked = {n for n in (run_git(repo, "ls-files", "--others", "--exclude-standard") or "").splitlines()
                     if reader_md(n)}
    files = sorted(f for f in ({n for n in names if reader_md(n)} | untracked) if not generated(repo, f))
    out = {}
    for f in files:
        lines = []
        if f in untracked:
            try:
                with open(os.path.join(repo, f), encoding="utf-8", errors="replace") as fh:
                    lines = fh.read().splitlines()
            except OSError:
                lines = []
        else:
            for d in diffs:
                patch = run_git(repo, "diff", *d, "-U0", "--no-color", "--", f) or ""
                lines += [ln[1:] for ln in patch.splitlines() if ln.startswith("+") and not ln.startswith("+++")]
        if lines:
            out[f] = "\n".join(lines)
    return out


def handle(data, shared):
    import humanizer_guard as hg
    import cold_reader as cr
    if data.get("hook_event_name") != "PreToolUse" or data.get("tool_name") not in ("Bash", "PowerShell"):
        return None
    command = (data.get("tool_input") or {}).get("command") or ""
    base, all_flag = commit_repo(command, data.get("cwd") or "")
    if not base:
        return None
    top = (run_git(base, "rev-parse", "--show-toplevel") or "").strip()
    if not top or os.path.basename(top.rstrip("/\\")) not in shared:
        return None
    texts = added_text(top, all_flag, adds_files=bool(GIT_ADD.search(command)))
    # Any added text of a colleague document is checked (not only prose of 200+ characters: a short document
    # with correspondence traces also goes to colleagues). A piece of code or a table - via acknowledged (a repeat passes).
    if not texts:
        return None
    session = data.get("session_id") or ""
    digest = hashlib.sha256("\n\0\n".join(f"{k}\n{v}" for k, v in sorted(texts.items())).encode("utf-8", "replace")
                            ).hexdigest()
    if hg.acknowledged(session, "commit:" + digest):
        return None
    repo = os.path.basename(top.rstrip("/\\"))
    files = ", ".join(sorted(texts))
    # Skill not confirmed (the transcript is not readable or humanizer was not called) - must not pass silently.
    if hg.humanizer_applied(data.get("transcript_path") or "") is not True:
        reason = DENY_HUMANIZER.format(repo=repo, files=files)
    else:
        findings = []
        for f, t in sorted(texts.items()):
            findings += [(cat, why, f"{f}: {snip}") for cat, why, snip in cr.scan(t, "page")]
        if not findings:
            return None
        reason = DENY_TRACES.format(repo=repo, files=files, items=cr.format_items(findings))
    if not hg.remember(session, "commit:" + digest):
        return None
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


def main():
    try:
        import config
        if not config.hook_enabled("publish_docs_guard"):
            return 0
        shared = [str(x) for x in config.load().get("publish_docs.shared_repos")]
        if not shared:
            return 0
        data = json.loads(sys.stdin.buffer.read().decode('utf-8-sig', 'replace') or '{}')
        out = handle(data, shared)
        if out:
            sys.stdout.write(json.dumps(out, ensure_ascii=True))
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
