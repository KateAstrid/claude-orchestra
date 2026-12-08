"""Tests for secret_in_temp.py: python .claude/hooks/tests/test_secret_in_temp.py"""
import json
import os
import subprocess
import sys

HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'hooks', 'impl', 'secret_in_temp.py')

CASES = [
    # (text, stop_hook_active, expect block)
    ('сохрани этот текст с заполненными значениями в файл `C:\\Users\\user\\AppData\\Local\\Temp\\vendor-creds.txt` и напиши «готово»',
     False, True),
    ('Положи ключ в %TEMP%\\service-token.json, дальше прочитаю сам.', False, True),
    ('Save the password to C:\\Users\\x\\Downloads\\db-secret.txt first.', False, True),
    ('Запиши токен в scratchpad/token.txt.', False, True),
    ('Файла `C:\\Users\\user\\AppData\\Local\\Temp\\vendor-creds.txt` нет.', False, False),
    ('Положи заметку в Bitwarden, файлов на диске не нужно.', False, False),
    ('Сохрани отчёт в C:\\Users\\user\\Downloads\\report.pdf.', False, False),
    ('создай `C:\\Users\\user\\.creds\\aff.txt`', False, False),
    ('сохрани этот текст в файл C:\\Users\\user\\AppData\\Local\\Temp\\vendor-creds.txt', True, False),
    # CreditBridge.exe is a program, not a secret ('cred' inside 'Credit').
    ('Скопируй C:\\Users\\user\\Desktop\\tool\\update_temp\\app.exe с заменой.', False, False),
]


def run(text, active):
    payload = {'hook_event_name': 'Stop', 'last_assistant_message': text, 'stop_hook_active': active}
    out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload).encode('utf-8'), capture_output=True)
    body = out.stdout.decode('utf-8', 'replace').strip()
    return out.returncode, bool(body) and json.loads(body).get('decision') == 'block'


def main():
    failed = 0
    for text, active, expect in CASES:
        code, got = run(text, active)
        ok = code == 0 and got == expect
        failed += not ok
        print(('OK  ' if ok else 'FAIL'), str(got), '|', text[:70])
    print(f'{len(CASES) - failed}/{len(CASES)} passed')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
