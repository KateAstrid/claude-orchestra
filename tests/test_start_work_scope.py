"""Tests for start_work_scope.py: python .claude/hooks/tests/test_start_work_scope.py"""
import json
import os
import subprocess
import sys

HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'hooks', 'impl', 'start_work_scope.py')

CASES = [
    # (prompt, expect_reminder)
    ('как закончишь подведи итог и давай приступим к работе', True),
    ('давай начнём работу', True),
    ('ну всё, за работу', True),
    ('поехали', True),
    ('начинай с первого пункта', True),
    ("ok, let's start", True),
    ("let's roll", True),
    ("get to work", True),
    ("start working on the tests", True),
    ("show me the whole plan", False),
    ('покажи план целиком', False),
    ('я приступил к тестам вчера', False),
    ('что такое drive.py?', False),
    ('', False),
]


def run(prompt):
    # Raw UTF-8, as Claude Code sends it (Cyrillic is not \u-escaped).
    payload = json.dumps({'hook_event_name': 'UserPromptSubmit', 'prompt': prompt}, ensure_ascii=False).encode('utf-8')
    out = subprocess.run([sys.executable, HOOK], input=payload, capture_output=True)
    return out.returncode, out.stdout.decode('utf-8', errors='replace').strip()


def main():
    failed = 0
    for prompt, expect in CASES:
        code, out = run(prompt)
        got = bool(out) and 'additionalContext' in json.loads(out).get('hookSpecificOutput', {})
        ok = code == 0 and got == expect
        failed += not ok
        print(('OK  ' if ok else 'FAIL'), 'remind' if got else 'quiet ', '|', prompt[:60])
    print(f'{len(CASES) - failed}/{len(CASES)} passed')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
