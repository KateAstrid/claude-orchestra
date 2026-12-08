"""Tests for diagnostic-evidence.py: python tests/test_diagnostic_evidence.py (or pytest).

Each case runs in its own temporary project with an empty orchestra.json (default values); it does not depend on the launch directory.
"""
import json
import os
import subprocess
import sys
import tempfile

HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'hooks', 'impl', 'diagnostic-evidence.py')
SID = 'test-diagnostic-evidence-no-state'   # no state file: no active project, no dispatcher targets on Stop


def project_env():
    proj = tempfile.mkdtemp(prefix="orch-test-evidence-")
    os.makedirs(os.path.join(proj, ".claude"))
    with open(os.path.join(proj, ".claude", "orchestra.json"), "w", encoding="utf-8") as f:
        json.dump({}, f)
    env = {k: v for k, v in os.environ.items() if not k.startswith("ORCHESTRA_")}
    env.update(CLAUDE_PROJECT_DIR=proj, CLAUDE_PLUGIN_DATA=os.path.join(proj, "data"))
    return env


ENV = project_env()

CASES = [
    # (payload fields, expected: 'remind' | 'block' | None)
    ({'hook_event_name': 'UserPromptSubmit', 'prompt': 'почему упала репликация на aff?'}, 'remind'),
    ({'hook_event_name': 'UserPromptSubmit', 'prompt': 'переименуй переменную в drive.py'}, None),
    ({'hook_event_name': 'Stop', 'last_assistant_message': 'Репликация упала из-за новых колонок, это и есть причина.'},
     'block'),
    ({'hook_event_name': 'Stop', 'last_assistant_message':
      'Репликация упала из-за новых колонок (ПОДТВЕРЖДЕНО: лог подписчика 12:03, pg_stat_subscription).'}, None),
    ({'hook_event_name': 'Stop', 'last_assistant_message':
      'Сервер упал из-за переполнения диска (ПОДТВЕРЖДЕНО: df в 06:30, journalctl 06:12).'}, None),
    ({'hook_event_name': 'Stop', 'last_assistant_message':
      'Сервер упал из-за переполнения диска (ВЫВОД).'}, None),
    ({'hook_event_name': 'Stop', 'last_assistant_message':
      'Сервер упал из-за переполнения диска (ПРЕДПОЛОЖЕНИЕ).'}, None),
    ({'hook_event_name': 'Stop', 'last_assistant_message': 'Сервер упал из-за нехватки памяти.'}, 'block'),
    ({'hook_event_name': 'Stop', 'last_assistant_message': 'Похоже, причина в таймауте (ВЫВОД по логу клиента).'}, None),
    ({'hook_event_name': 'Stop', 'stop_hook_active': True,
      'last_assistant_message': 'Упало из-за таймаута, это и есть причина.'}, 'block'),  # no own block in this turn: checked
    ({'hook_event_name': 'Stop', 'last_assistant_message': 'Готово: добавил тест и обновил README.'}, None),
]


def run(fields):
    payload = dict(fields, session_id=SID, cwd=r'C:\Users\user\Documents\GitHub')
    out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                         capture_output=True, env=ENV)
    text = out.stdout.decode('utf-8', 'replace').strip()
    if not text:
        return out.returncode, None
    data = json.loads(text)
    return out.returncode, 'block' if data.get('decision') == 'block' else 'remind'


def main():
    failed = 0
    for fields, expect in CASES:
        code, got = run(fields)
        ok = code == 0 and got == expect
        failed += not ok
        what = fields.get('prompt') or fields.get('last_assistant_message')
        print(('OK  ' if ok else 'FAIL'), f'{str(got):6}', '|', fields['hook_event_name'], '|', what[:60])
    print(f'{len(CASES) - failed}/{len(CASES)} passed')
    return 1 if failed else 0


def test_diagnostic_evidence():
    assert main() == 0


if __name__ == '__main__':
    sys.exit(main())
