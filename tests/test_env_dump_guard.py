"""Tests for env_dump_guard.py: python .claude/hooks/tests/test_env_dump_guard.py"""
import json
import os
import subprocess
import sys

HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'hooks', 'impl', 'env_dump_guard.py')

CASES = [
    # (tool, command, expect_ask)
    ('PowerShell', """ssh h 'sudo docker inspect c --format "{{range .Config.Env}}{{println .}}{{end}}" | grep -iE "^[A-Z_]*(BOT|RABBIT)[A-Z_]*=" | sed -E "s/(PASS)=.*/\\1=***/"'""", True),
    ('Bash', "sudo docker inspect c --format '{{range .Config.Env}}{{println .}}{{end}}'", True),
    ('Bash', "sudo docker inspect c --format '{{range .Config.Env}}{{println .}}{{end}}' | grep -E '^(POSTGRES_HOST|POSTGRES_DB|APP_URL)='", False),
    ('Bash', "docker inspect coolify-sentinel --format '{{range .Config.Env}}{{println .}}{{end}}' | grep -E '^PUSH_ENDPOINT='", False),
    ('Bash', "ssh h 'docker exec app env'", True),
    ('Bash', "cat /srv/app/.env", True),
    ('Bash', "grep -c TODO app/main.py", False),
    ('PowerShell', "Get-ChildItem env:", False),
    ('Bash', "printenv | grep -E '^.*HOST='", True),
]


def run(tool, command):
    payload = json.dumps({'hook_event_name': 'PreToolUse', 'tool_name': tool, 'tool_input': {'command': command}})
    out = subprocess.run([sys.executable, HOOK], input=payload, capture_output=True, text=True, encoding='utf-8')
    return out.returncode, out.stdout.strip()


def main():
    failed = 0
    for tool, command, expect in CASES:
        code, out = run(tool, command)
        asked = bool(out) and json.loads(out)['hookSpecificOutput']['permissionDecision'] == 'ask'
        ok = code == 0 and asked == expect
        failed += not ok
        print(('OK  ' if ok else 'FAIL'), 'ask ' if asked else 'pass', '|', command[:80])
    print(f'{len(CASES) - failed}/{len(CASES)} passed')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
