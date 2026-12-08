#!/usr/bin/env python3
"""Tests for api_secret_echo_guard.py: feeds synthetic PreToolUse payloads to the hook via stdin.

Run: python .claude/hooks/tests/test_api_secret_echo_guard.py   (exit 0 = all passed)
"""
import json
import os
import subprocess
import sys
import tempfile

HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'hooks', 'impl', 'api_secret_echo_guard.py')

LEAK_2026_10_26 = (
    "ssh -o BatchMode=yes forgejo 'T=$(sudo -n cat /root/api_token); echo \"len=${#T}\"; curl -sk -o /tmp/r.json "
    "-w \"%{http_code}\\n\" -H \"Authorization: token $T\" https://127.0.0.1/api/v1/user; head -c 300 /tmp/r.json; "
    "echo; rm -f /tmp/r.json'")
SAFE_TEAMS = (
    "ssh -o BatchMode=yes forgejo 'T=$(sudo -n sed -n \"s/^TOKEN=//p\" /root/api_token); curl -sk -o /tmp/u.json "
    "-w \"user %{http_code}\\n\" -H \"Authorization: token $T\" https://127.0.0.1/api/v1/user; python3 -c \"import json; "
    "u=json.load(open(\\\"/tmp/u.json\\\")); print(\\\"token user:\\\", u.get(\\\"login\\\"))\" 2>/dev/null; "
    "rm -f /tmp/u.json'")
SAFE_PUT = (
    "ssh -o BatchMode=yes forgejo 'T=$(sudo -n sed -n \"s/^TOKEN=//p\" /root/api_token); curl -sk -o /dev/null "
    "-w \"PUT team-writers %{http_code}\\n\" -X PUT -H \"Authorization: token $T\" "
    "https://127.0.0.1/api/v1/teams/12/members/alice'")
SAFE_HEREDOC = """ssh -o BatchMode=yes forgejo 'bash -s' <<'EOF'
NEW=$(sudo -n -u git /usr/local/bin/forgejo admin user generate-access-token --username ci --raw 2>/dev/null)
code=$(curl -sk -o /tmp/u.json -w '%{http_code}' -H "Authorization: token $NEW" $API/user)
login=$(python3 -c "import json; print(json.load(open('/tmp/u.json')).get('login'))" 2>/dev/null || true)
rm -f /tmp/u.json
echo "new token GET /user: $code $login"
EOF"""
CLICKUP = ('$h = @{ Authorization = [Environment]::GetEnvironmentVariable("CLICKUP_TOKEN","User") }; '
           'Invoke-RestMethod -Uri "https://api.clickup.com/api/v2/task/abc" -Headers $h')


def project_env(config):
    """Temporary project with .claude/orchestra.json from config: the test does not depend on the launch directory settings."""
    proj = tempfile.mkdtemp(prefix="orch-test-")
    os.makedirs(os.path.join(proj, ".claude"))
    with open(os.path.join(proj, ".claude", "orchestra.json"), "w", encoding="utf-8") as f:
        json.dump(config, f)
    env = {k: v for k, v in os.environ.items() if not k.startswith("ORCHESTRA_")}
    env.update(CLAUDE_PROJECT_DIR=proj, CLAUDE_PLUGIN_DATA=os.path.join(proj, "data"))
    return env

# (tool, command, expected decision or None). The first case is the leak behind the hook.
CASES = [
    ('Bash', LEAK_2026_10_26, 'ask'),
    ('Bash', 'T=$(sudo cat /root/api_token); curl -sk -H "Authorization: token $T" https://127.0.0.1/api/v1/user', 'ask'),
    ('Bash', 'curl -s -H "Authorization: token $T" https://forgejo.example.com/api/v1/user | jq .', 'ask'),
    ('Bash', 'curl -s -H "Authorization: token $T" https://forgejo.example.com/api/v1/user | jq', 'ask'),
    ('Bash', 'curl -s -H "Authorization: token $T" $API/user | jq -r .message', 'ask'),
    ('Bash', 'curl -sv -o /dev/null -H "Authorization: Bearer ${TOKEN}" https://api.example.com/', 'ask'),
    ('Bash', 'curl -s -H "X-Auth-Token: $(cat tok.txt)" http://forgejo.example.com/api/v1/user > /tmp/s.json; '
             'cat /tmp/s.json', 'ask'),
    ('Bash', 'curl -s -u "admin:$PASS" https://gitea.example.com/api/v1/user | python3 -m json.tool', 'ask'),
    ('Bash', 'curl -s "https://forgejo.example.com/api/v1/user?token=$T"', 'ask'),
    ('Bash', 'wget -qO- --header "Authorization: token $T" https://10.0.0.22/api/v1/user', 'ask'),
    ('Bash', "ssh forgejo 'curl -sk -H \"Authorization: token $T\" https://127.0.0.1/api/v1/user | python3 -c "
             "\"import sys,json; print(json.load(sys.stdin)[\\\"message\\\"])\"'", 'ask'),
    # services that do not return the token they got: bot bridges, Coolify, GitHub, GitLab
    ('Bash', "ssh ci@10.0.0.41 'TOK=$(python3 get_tok.py); curl -s -m 10 -H \"X-Auth-Token: $TOK\" "
             "http://10.0.0.43:8765/health | python3 -m json.tool'", None),
    ('Bash', 'curl -sS -m 30 -H "Authorization: Bearer $(tr -d \'\\r\\n\\t \' < "$F")" $API/applications | head -c 600',
     None),
    ('Bash', 'curl -s -H "PRIVATE-TOKEN: $GL_TOKEN" https://gitlab.example.com/api/v4/user | head -c 300', None),
    ('Bash', SAFE_TEAMS, None),
    ('Bash', SAFE_PUT, None),
    ('Bash', SAFE_HEREDOC, None),
    ('Bash', 'curl -sk -H "Authorization: token $T" $API/orgs/ExampleOrg/teams | python3 -c "import sys,json; '
             '[print(t[\'id\'], t[\'name\']) for t in json.load(sys.stdin)]"', None),
    ('Bash', 'curl -s -H "Authorization: token $T" $API/user | jq -r .login', None),
    ('Bash', 'curl -s -H "Authorization: token $T" $API/user | sed "s/[0-9a-f]\\{8,\\}/<redacted>/g"', None),
    ('Bash', 'wget --header "Authorization: token $T" https://example.internal/file.tar.gz', None),
    ('Bash', 'curl -s https://example.com/ | head', None),
    ('Bash', 'curl -s -H "Authorization: token abc123literal" https://example.com/', None),
    ('Bash', 'sudo -n -u postgres psql -d forgejo -c "SELECT 1"', None),
    ('PowerShell', CLICKUP, None),
    ('Write', LEAK_2026_10_26, None),
]


def run(tool, command, mode=None, env=None):
    payload = {'hook_event_name': 'PreToolUse', 'tool_name': tool, 'tool_input': {'command': command}}
    if mode:
        payload['permission_mode'] = mode
    out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload).encode('utf-8'),
                         capture_output=True, timeout=20, env=env)
    assert out.returncode == 0, out.stderr
    text = out.stdout.decode('utf-8').strip()
    return json.loads(text)['hookSpecificOutput']['permissionDecision'] if text else None


# The `# owner-approved` marker lifts the "ask" decision only when guard.owner_approved_bypass=true AND the owner's
# recent yes in the transcript names the command's paths (owner_approval.py, 0.10.23). This payload has no transcript,
# so the marker alone stays a deny (see tests/test_owner_approval.py for the lifted case).
ENV_BYPASS_ON = project_env({'guard': {'owner_approved_bypass': True}})
ENV_BYPASS_OFF = project_env({'guard': {'owner_approved_bypass': False}})


def checks():
    return [(t, c, e, None, ENV_BYPASS_ON) for t, c, e in CASES] + [
        ('Bash', LEAK_2026_10_26, 'deny', 'bypassPermissions', ENV_BYPASS_ON),
        ('Bash', LEAK_2026_10_26 + ' # owner-approved', 'deny', 'bypassPermissions', ENV_BYPASS_ON),
        ('Bash', LEAK_2026_10_26 + ' # owner-approved', 'deny', 'bypassPermissions', ENV_BYPASS_OFF),
    ]


def main():
    failed = total = 0
    for tool, command, expected, mode, env in checks():
        got = run(tool, command, mode, env)
        ok = got == expected
        total += 1
        failed += not ok
        print(('PASS' if ok else 'FAIL'), tool, mode or '', repr(command[:70]), '->', got,
              '' if ok else f'(expected {expected})')
    print(f'{total - failed}/{total} passed')
    return 1 if failed else 0


def test_api_secret_echo_guard():
    assert main() == 0


if __name__ == '__main__':
    sys.exit(main())
