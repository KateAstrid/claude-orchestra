#!/usr/bin/env python3
"""env_dump_guard.py - environment variables are read only by an exact key list.

Variable values are often secrets. PreToolUse (Bash | PowerShell): the command prints the environment (docker inspect
.Config.Env, printenv, env inside docker exec, /proc/*/environ, cat of an .env file) and the output is not narrowed
to exact key names. Exact names - grep by literal keys, e.g. grep -E '^(POSTGRES_HOST|APP_URL)='. Wildcard patterns
([A-Z_]*, .*, \\w) or no filter are unsafe. Never crashes: any error -> exit 0 with no output.
In bypassPermissions mode "ask" does not stop the command, so guard_decision.verdict applies: deny until the command
carries `# owner-approved` (the marker is added only after an explicit "yes" from the owner in chat).
Switch: hooks.env_dump_guard=false.
"""
import os
import json
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import guard_decision  # noqa: E402  (bypass mode: ask -> deny, see guard_decision.py)

DUMP = re.compile(
    r'\.Config\.Env\b|\bprintenv\b|/proc/[^\s/]+/environ|'
    r'docker\s+exec\b[^|;\n]*?\s(?:env|export)\b(?!\s*=)|'
    r'\b(?:cat|type|Get-Content|gc)\s+[^\s|;]*\.env\b',
    re.IGNORECASE,
)
# grep / Select-String with a pattern anchored at the start of the line and made of literal key names only.
EXACT_KEYS = re.compile(
    r"(?:grep\s+(?:-[a-zA-Z]+\s+)*|Select-String\s+(?:-Pattern\s+)?)"
    r"(['\"])\^\(?[A-Za-z0-9_]+(?:\|[A-Za-z0-9_]+)*\)?=\1"
)
WILDCARD_KEYS = re.compile(r"\^\(?\[[A-Za-z_-]+\]\*|\^\.\*|\\w")

REASON = (
    'The command prints environment variables without an exact key list. Variable values are often secrets. Print '
    "only by exact names of address keys, e.g. grep -E '^(POSTGRES_HOST|APP_URL)=', and for connection strings - "
    'only Host and Port. Run as is only if the owner agrees.'
)


def decide(payload):
    if (payload.get('tool_name') or '') not in ('Bash', 'PowerShell'):
        return None
    command = (payload.get('tool_input') or {}).get('command') or ''
    if not DUMP.search(command):
        return None
    if EXACT_KEYS.search(command) and not WILDCARD_KEYS.search(command):
        return None
    return guard_decision.verdict(payload, REASON)


def _enabled(name):
    """Switch hooks.<name> in .claude/orchestra.json; a settings failure gives the default (enabled)."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import config
        return config.hook_enabled(name)
    except Exception:
        return True


def main():
    if not _enabled("env_dump_guard"):
        return 0
    try:
        out = decide(json.loads(sys.stdin.buffer.read().decode('utf-8-sig', 'replace') or '{}'))
        if out:
            print(json.dumps(out, ensure_ascii=True))
    except Exception:
        return 0
    return 0


if __name__ == '__main__':
    sys.exit(main())
