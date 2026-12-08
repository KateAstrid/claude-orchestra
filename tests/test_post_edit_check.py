"""Tests for post_edit_check.py: python .claude/hooks/tests/test_post_edit_check.py"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'hooks', 'impl', 'post_edit_check.py')

FILES = [
    # (relative name, content, expect_block)
    ('good.py', 'x = 1\n', False),
    ('bad.py', 'def f(:\n    pass\n', True),
    ('empty.py', '', True),
    ('pkg/__init__.py', '', False),
    ('good.json', '{"a": [1, 2]}', False),
    ('bad.json', '{"a": [1, 2],}', True),
    ('tsconfig.json', '{ // comment\n "compilerOptions": {} }', False),
    ('.vscode/settings.json', '{ // comment\n }', False),
    ('good.sh', 'echo ok\n', False),
    ('bad.sh', 'if then fi (\n', True),
    ('good.ps1', 'Get-Date | Out-Null\n', False),
    ('bad.ps1', 'function f { if ($a -eq 1 { }\n', True),
    ('notes.md', '# anything (', False),
]


def run(path, tool='Edit'):
    payload = {'hook_event_name': 'PostToolUse', 'tool_name': tool, 'tool_input': {'file_path': path}}
    out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload).encode('utf-8'), capture_output=True,
                         timeout=90)
    text = out.stdout.decode('utf-8', 'replace').strip()
    return out.returncode, bool(text and json.loads(text).get('decision') == 'block')


def main():
    tmp = tempfile.mkdtemp(prefix='post_edit_check_')
    failed = 0
    try:
        for name, content, expect in FILES:
            path = os.path.join(tmp, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8', newline='\n') as f:
                f.write(content)
            code, blocked = run(path)
            ok = code == 0 and blocked == expect
            failed += not ok
            print('OK  ' if ok else 'FAIL', 'block' if blocked else 'pass ', name)
        code, blocked = run(os.path.join(tmp, 'bad.py'), tool='Read')
        ok = code == 0 and not blocked
        failed += not ok
        print('OK  ' if ok else 'FAIL', 'pass ' if not blocked else 'block', 'Read tool is ignored')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    total = len(FILES) + 1
    print(f'{total - failed}/{total} passed')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
