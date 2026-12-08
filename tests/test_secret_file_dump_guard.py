#!/usr/bin/env python3
"""Tests for secret_file_dump_guard.py: feeds synthetic PreToolUse payloads to the hook via stdin.

Run: python .claude/hooks/tests/test_secret_file_dump_guard.py   (exit 0 = all passed)
"""
import json
import os
import subprocess
import sys
import tempfile

HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'hooks', 'impl', 'secret_file_dump_guard.py')


def project_env(config):
    """Temporary project with .claude/orchestra.json from config: the test does not depend on the launch directory settings."""
    proj = tempfile.mkdtemp(prefix="orch-test-")
    os.makedirs(os.path.join(proj, ".claude"))
    with open(os.path.join(proj, ".claude", "orchestra.json"), "w", encoding="utf-8") as f:
        json.dump(config, f)
    env = {k: v for k, v in os.environ.items() if not k.startswith("ORCHESTRA_")}
    env.update(CLAUDE_PROJECT_DIR=proj, CLAUDE_PLUGIN_DATA=os.path.join(proj, "data"))
    return env

# (tool, command, expected decision or None). The first case is the leak the hook was written for.
CASES = [
    ('Bash', "ssh deploy@10.0.0.5 'python3 -c \"import json;d=json.load(open(\\\"/home/deploy/apps/example/backend/data/bot.config.json\\\"));print(json.dumps(d,ensure_ascii=False)[:900])\"'", 'ask'),
    ('Bash', 'cat .env', 'ask'),
    ('Bash', 'ssh host "sudo cat /srv/app/.env.production"', 'ask'),
    ('PowerShell', r"Get-Content C:\Users\user\AppData\Local\Temp\vendor-creds.txt", 'ask'),
    ('Bash', 'head -50 backend/data/notifier.config.json', 'ask'),
    ('Bash', "jq '.' routers.config.json", 'ask'),
    ('Bash', 'cat ~/.ssh/id_ed25519', 'ask'),
    ('Bash', 'cat ~/.ssh/id_ed25519.pub', None),
    ('Bash', "python3 -c \"import json;d=json.load(open('bot.config.json'));print(list(d))\"", None),
    ('Bash', "jq keys bot.config.json", None),
    ('Bash', "grep -E '^(POSTGRES_HOST|APP_URL)=' .env", None),
    ('Bash', "python vendor_subs.py  # for line in open('vendor-creds.txt'): kv[k]=v", None),
    ('Bash', 'sudo -n cat /usr/local/sbin/prod-db-firewall.sh', None),
    ('Bash', 'cat docs/ALERT_SYSTEM.md', None),
    ('Write', 'cat .env', None),
]


# hooks.secret_file_dump_guard is off by default: the test enables it in its own temporary project.
ENV = project_env({'hooks': {'secret_file_dump_guard': True}})


def run(tool, command):
    payload = {'hook_event_name': 'PreToolUse', 'tool_name': tool, 'tool_input': {'command': command}}
    out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload).encode('utf-8'),
                         capture_output=True, timeout=20, env=ENV)
    assert out.returncode == 0, out.stderr
    text = out.stdout.decode('utf-8').strip()
    return json.loads(text)['hookSpecificOutput']['permissionDecision'] if text else None


def main():
    failed = 0
    for tool, command, expected in CASES:
        got = run(tool, command)
        ok = got == expected
        failed += not ok
        print(('ok  ' if ok else 'FAIL'), tool, repr(command[:70]), '->', got, '' if ok else f'(expected {expected})')
    print('failed:', failed)
    return 1 if failed else 0


def test_secret_file_dump_guard():
    assert main() == 0


if __name__ == '__main__':
    sys.exit(main())
