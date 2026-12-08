#!/usr/bin/env python3
"""secret_file_dump_guard.py - a file with secrets is not printed whole.

Keys first, then values by an exact list of non-secret keys. PreToolUse (Bash | PowerShell): the command names a
file with a secret-like name (.env*, *config*.json/yaml/ini, *creds*, *credentials*, *secret*, *token*, private keys) AND
prints its content (cat/head/tail/type/Get-Content, json.dumps, print(open(..)), print(json.load(..))) without
narrowing by keys (keys(), list(d), jq keys, grep -E with an exact list) -> permissionDecision "ask" (in bypass - deny,
see guard_decision). Reading a file inside a script that does not print it is not a dump. Never crashes.
Switch: hooks.secret_file_dump_guard=false.
"""
import os
import json
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import guard_decision  # noqa: E402  (bypass mode: ask -> deny, see guard_decision.py)

SECRET_FILE = re.compile(
    r'''(?ix)
    (?:^|[\s'"/\\=(])
    (?:
        \.env(?:\.[\w-]+)?                                   # .env, .env.local
      | [\w.-]*(?:config|creds?|credentials|secrets?|tokens?|notifier|settings\.local|passwords?)[\w.-]*
            \.(?:json|ya?ml|ini|conf|txt|env|toml)           # config and credential files, e.g. app.config.json, creds.txt
      | id_(?:rsa|ed25519|ecdsa)(?!\.pub)\b                   # private ssh keys
    )
    (?=$|[\s'"`;|)&,\]\\])
    ''')
PUB_KEY = re.compile(r'\.pub\b', re.I)
DUMP = re.compile(
    r'''(?ix)
    \b(?:cat|head|tail|less|more|bat|type|gc|Get-Content|Select-String)\b
  | json\.dumps\s*\(
  | print\s*\(\s*(?:open|json\.load|yaml\.safe_load|d\b|data\b|cfg\b|conf\b)
  | \bjq\s+(?:-\w+\s+)*['"]?\.['"]?(?:\s|$)               # jq '.' = whole document
    ''')
KEY_ONLY = re.compile(
    r'''(?ix)
    \.keys\s*\(\s*\) | \blist\s*\(\s*\w+\s*\) | \bjq\b[^|;]*\bkeys\b | grep\s+(?:-\w+\s+)*-E\s+['"]\^\(
  | \bsorted\s*\(\s*\w+\s*\)
    ''')

REASON = (
    'The command prints a file that usually holds secrets (.env, *config*.json, creds, token, key). Keys first '
    '(`python -c "print(list(d))"`, `jq keys`), values only by an exact list of non-secret keys; never print token, '
    'secret, password or key values. Run as is only if the owner agrees.'
)


def decide(payload):
    tool = payload.get('tool_name') or ''
    command = (payload.get('tool_input') or {}).get('command') or ''
    if tool not in ('Bash', 'PowerShell') or not command:
        return None
    files = [m.group(0) for m in SECRET_FILE.finditer(command)]
    files = [f for f in files if not PUB_KEY.search(f)]
    if not files or not DUMP.search(command) or KEY_ONLY.search(command):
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
    if not _enabled("secret_file_dump_guard"):
        return 0
    try:
        payload = json.loads(sys.stdin.buffer.read().decode('utf-8-sig', 'replace') or '{}')
        result = decide(payload)
        if result:
            sys.stdout.write(json.dumps(result, ensure_ascii=True))
    except Exception:
        pass
    return 0


if __name__ == '__main__':
    sys.exit(main())
