"""Tests for code_claim_evidence.py: python .claude/hooks/tests/test_code_claim_evidence.py"""
import json
import os
import subprocess
import sys

HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'hooks', 'impl', 'code_claim_evidence.py')

CASES = [
    # (message, stop_hook_active, expect_block)
    ('### Что уже есть в коде (ПОДТВЕРЖДЕНО — прочитано в server.py)', False, True),
    ('Ручные отправки идут мимо журнала (ПОДТВЕРЖДЕНО — по коду).', False, True),
    ('Строка пишется с fsync (ПОДТВЕРЖДЕНО: docstring _mark_inflight).', False, True),
    ('Флаг передаётся (ПОДТВЕРЖДЕНО — server.py:3536).', False, True),
    ('Дубль не исполняется (ПОДТВЕРЖДЕНО — в коде submit() держит lock).', False, True),
    ('fsync не вызывается ни разу (ПОДТВЕРЖДЕНО — прогон на mock-стенде, 0 вызовов за 4 задачи).', False, False),
    ('Дубль отсекается (ПОДТВЕРЖДЕНО — по коду и прогону: 10 POST, 1 отправка).', False, False),
    ('Строки не изменились (ПОДТВЕРЖДЕНО — git status до и после совпадает).', False, False),
    ('В drive.py нет обращений к журналу (ПОДТВЕРЖДЕНО — grep по drive.py: 0 совпадений).', False, False),
    ('Ручные отправки идут мимо журнала (ВЫВОД — по коду).', False, False),
    ('Клиент был жив (ПОДТВЕРЖДЕНО — лог server_console.log 15:02).', False, False),
    ('Тесты прошли (ПОДТВЕРЖДЕНО).', False, False),
    ('Ручные отправки идут мимо журнала (ПОДТВЕРЖДЕНО — по коду).', True, False),
    ('', False, False),
]


def run(message, active):
    # Raw UTF-8, as Claude Code sends it (JSON.stringify does not escape Cyrillic). A \\uXXXX-escaped payload
    # hid a stdin-decoding bug: on a cp1251 machine json.load(sys.stdin) saw mojibake and never blocked.
    payload = json.dumps({'hook_event_name': 'Stop', 'stop_hook_active': active, 'last_assistant_message': message},
                         ensure_ascii=False).encode('utf-8')
    out = subprocess.run([sys.executable, HOOK], input=payload, capture_output=True)
    return out.returncode, out.stdout.decode('utf-8', errors='replace').strip()


def main():
    failed = 0
    for message, active, expect in CASES:
        code, out = run(message, active)
        blocked = bool(out) and json.loads(out).get('decision') == 'block'
        ok = code == 0 and blocked == expect
        failed += not ok
        print(('OK  ' if ok else 'FAIL'), 'block' if blocked else 'pass ', '|', message[:70])
    print(f'{len(CASES) - failed}/{len(CASES)} passed')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
