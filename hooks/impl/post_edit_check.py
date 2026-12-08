#!/usr/bin/env python3
"""post_edit_check.py - syntax check of a file that was just edited.

PostToolUse (Edit | Write | MultiEdit): .py (compiled in memory, nothing is written), .json (strict parse; JSONC files
such as tsconfig*.json are skipped), .ps1/.psm1 (PowerShell parse), .sh (bash -n). An empty .py is an error
(a truncated write). An error -> {"decision": "block", "reason": ...}: Claude sees it right after the edit.
Large files (> 2 MB) and other types - silently. A configurable project check command (project.check_command, for example
`npm run typecheck` or a check of your own set) runs after the edit, if set; its exit code != 0 is also a block.
Never fails. Switch: hooks.post_edit_check=false.
"""
import json
import os
import re
import shutil
import subprocess
import sys

MAX_BYTES = 2 * 1024 * 1024
JSONC = re.compile(r"(?:^|[\\/])(?:tsconfig[\w.-]*|jsconfig[\w.-]*|\.eslintrc[\w.-]*|devcontainer|"
                   r"\.vscode[\\/][^\\/]+|[\w.-]+\.jsonc)\.?json$|[\\/]\.vscode[\\/]", re.I)
PS_PARSE = ("$e = $null; [void][System.Management.Automation.Language.Parser]::ParseFile($env:POST_EDIT_FILE, "
            "[ref]$null, [ref]$e); $e | Select-Object -First 3 | ForEach-Object { "
            "\"line $($_.Extent.StartLineNumber): $($_.Message)\" }")


def git_bash():
    for cand in (os.environ.get("CLAUDE_CODE_GIT_BASH_PATH"), r"C:\Program Files\Git\bin\bash.exe"):
        if cand and os.path.isfile(cand):
            return cand
    return shutil.which("bash")


def check(path):
    """-> error text, or None when the file is fine or cannot be checked."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in (".py", ".json", ".ps1", ".psm1", ".sh") or not os.path.isfile(path):
        return None
    size = os.path.getsize(path)
    if size > MAX_BYTES:
        return None
    if ext == ".py":
        with open(path, "rb") as f:
            src = f.read()
        if not src.strip() and os.path.basename(path) != "__init__.py":
            return "the file is empty (0 bytes or only spaces) - looks like a truncated write"
        try:
            compile(src, path, "exec", dont_inherit=True)
        except SyntaxError as e:
            return f"SyntaxError, line {e.lineno}: {e.msg}"
        return None
    if ext == ".json":
        if JSONC.search(path):
            return None
        try:
            with open(path, encoding="utf-8-sig") as f:
                json.load(f)
        except ValueError as e:
            return f"invalid JSON: {e}"
        return None
    if ext in (".ps1", ".psm1"):
        shell = shutil.which("pwsh") or shutil.which("powershell")
        if not shell:
            return None
        r = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", PS_PARSE], capture_output=True,
                           timeout=40, env=dict(os.environ, POST_EDIT_FILE=path))
        out = r.stdout.decode("utf-8", "replace").strip()
        return f"PowerShell parse errors: {out}" if out else None
    bash = git_bash()
    if not bash:
        return None
    r = subprocess.run([bash, "-n", path], capture_output=True, timeout=20)
    err = r.stderr.decode("utf-8", "replace").strip()
    return f"bash -n: {err[:400]}" if r.returncode != 0 else None


def run_project_check(path):
    """project.check_command from orchestra.json: empty - do not run; code != 0 - the error text (the tail of the output)."""
    # Only the owner's own file (~/.claude/orchestra.json) may set a command that runs code: a cloned repository
    # must not run its own command through its .claude/orchestra.json.
    try:
        from pathlib import Path
        owner = json.loads((Path.home() / ".claude" / "orchestra.json").read_text(encoding="utf-8-sig"))
        block = owner.get("project") if isinstance(owner, dict) else None
        raw = block.get("check_command") if isinstance(block, dict) else owner.get("project.check_command")
        cmd = str(raw or "").strip()
    except Exception:
        return None
    if not cmd:
        return None
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, timeout=110,
                           cwd=os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd(),
                           env=dict(os.environ, POST_EDIT_FILE=path))
    except subprocess.TimeoutExpired:
        return f"the project check command did not finish within 110 s: {cmd}"
    if r.returncode == 0:
        return None
    tail = (r.stdout + r.stderr).decode("utf-8", "replace").strip()[-600:]
    return f"the project check command `{cmd}` returned code {r.returncode}: {tail}"


def _enabled(name):
    """The switch hooks.<name> in .claude/orchestra.json; a settings failure - the default value (enabled)."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import config
        return config.hook_enabled(name)
    except Exception:
        return True


def main():
    if not _enabled("post_edit_check"):
        return 0
    data = json.loads(sys.stdin.buffer.read().decode('utf-8-sig', 'replace') or '{}')
    if data.get("hook_event_name") != "PostToolUse" or data.get("tool_name") not in ("Edit", "Write", "MultiEdit"):
        return 0
    path = (data.get("tool_input") or {}).get("file_path") or ""
    err = check(path) if path else None
    if not err:
        err = run_project_check(path)
    if err:
        reason = (f"POST-EDIT CHECK (post_edit_check.py): {path} - {err}. Fix it before the next step: a file or check "
                  f"with an error silently stops working.")
        sys.stdout.write(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)
