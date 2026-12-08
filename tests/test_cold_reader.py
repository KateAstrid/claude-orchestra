#!/usr/bin/env python3
"""Tests for cold_reader.py (rule 16). Run: python .claude/hooks/tests/test_cold_reader.py"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(os.path.dirname(HERE), 'hooks', 'impl', 'cold_reader.py')
sys.path.insert(0, os.path.join(os.path.dirname(HERE), 'hooks', 'impl'))
import cold_reader as cr  # noqa: E402

TMP = tempfile.mkdtemp(prefix='cold_reader_test_')
cr.STATE_DIR = os.path.join(TMP, 'state')

FAILED = []


def check(name, cond):
    print(('PASS ' if cond else 'FAIL ') + name)
    if not cond:
        FAILED.append(name)


def write(name, text):
    p = os.path.join(TMP, name)
    with open(p, 'w', encoding='utf-8') as f:
        f.write(text)
    return p


def pre(file_path, session='s1', **extra):
    ti = {'file_path': file_path}
    ti.update(extra)
    return cr.handle({'hook_event_name': 'PreToolUse', 'tool_name': 'Artifact', 'tool_input': ti,
                      'session_id': session, 'cwd': TMP})


def denied(out):
    return bool(out) and out.get('hookSpecificOutput', {}).get('permissionDecision') == 'deny'


# 1. the real case: phrases from the chat on a page
leak = write('leak.html', '<title>x</title><p>etcd — это не один судья, а три копии. Отдельного судьи нет.</p>'
                          '<p>Требование владельца — не терять операций. Кода я не видел, сверю позже.</p>')
out = pre(leak)
check('chat leak on a page is denied', denied(out))
reason = out['hookSpecificOutput']['permissionDecisionReason'] if out else ''
check('reason names the nickname', 'судья' in reason)
check('reason names the owner role', 'владел' in reason)
check('reason names the agent voice', 'сверю' in reason or 'не видел' in reason)

# 2. acknowledgement: the same text published again passes
check('same text again is allowed (acknowledged)', pre(leak) is None)
check('same text in another session is denied again', denied(pre(leak, session='s2')))

# 3. clean page passes
clean = write('clean.html', '<title>План</title><style>.a{color:red}</style><p>Какая база главная, записано в etcd. '
                            'Изменение принимается, если согласны две площадки из трёх.</p>'
                            '<script>var ты = 1;</script>')
check('clean page passes (script/style ignored)', pre(clean) is None)

# 4. evidence labels and addressing on a page
labels = write('labels.html', '<p>Задержка 31 мс (ПОДТВЕРЖДЕНО). Если ты согласен, начнём.</p>')
out = pre(labels)
check('caps evidence labels and "ты" on a page are denied', denied(out))

# 5. undefined option label vs defined one
undef = write('undef.html', '<p>Рекомендуем вариант B: он быстрее.</p>')
check('undefined "вариант B" is denied', denied(pre(undef)))
defined = write('defined.html', '<h3>Вариант A — асинхронно</h3><h3>Вариант B — синхронно</h3>'
                                '<p>Рекомендуем вариант B: он надёжнее.</p>')
check('defined "вариант B" passes', pre(defined) is None)

# 6. non-publish actions and asset uploads are skipped
check('read action skipped', pre(leak, session='s3', action='read') is None)
check('asset upload skipped', pre(leak, session='s4', asset=True) is None)

# 7. files map: an extra page is scanned
extra_page = write('extra.html', '<p>Как мы обсуждали в переписке, так и делаем.</p>')
out = cr.handle({'hook_event_name': 'PreToolUse', 'tool_name': 'Artifact', 'session_id': 's5', 'cwd': TMP,
                 'tool_input': {'file_path': clean, 'files': {'more.html': 'extra.html'}}})
check('page in "files" is scanned', denied(out))

# 8. Claude Docs payload
out = cr.handle({'hook_event_name': 'PreToolUse', 'tool_name': 'mcp__claude_ai_Claude_Docs__update',
                 'session_id': 's6', 'cwd': TMP,
                 'tool_input': {'ref': {'object': 'node', 'id': 'n1'},
                                'payload': '## План\nКак я писал в прошлом ответе, владелец решил.'}})
check('Claude Docs text is scanned', denied(out))

# 9. other tools are ignored
out = cr.handle({'hook_event_name': 'PreToolUse', 'tool_name': 'Bash', 'session_id': 's7',
                 'tool_input': {'command': 'echo владелец'}})
check('other tools ignored', out is None)

# 10. Stop: ```markdown message to a colleague - "ты" is fine there, chat leaks are not
msg_ok = 'Вот текст.\n\n```markdown\nТанго, найди, пожалуйста, запрос в логах и напиши, какой адрес ты видишь.\n```\n'
check('Stop: "ты" in a message to a colleague passes',
      cr.handle({'hook_event_name': 'Stop', 'session_id': 's8', 'last_assistant_message': msg_ok}) is None)
msg_bad = '```markdown\nТанго, как мы обсуждали с владельцем, это не баг, а фича.\n```'
out = cr.handle({'hook_event_name': 'Stop', 'session_id': 's9', 'last_assistant_message': msg_bad})
check('Stop: chat leak in a markdown block is blocked', bool(out) and out.get('decision') == 'block')
check('Stop: same blocks again pass',
      cr.handle({'hook_event_name': 'Stop', 'session_id': 's9', 'last_assistant_message': msg_bad}) is None)
first10 = cr.handle({'hook_event_name': 'Stop', 'session_id': 's10', 'last_assistant_message': msg_bad})
check('Stop: first block of the turn', bool(first10) and first10.get('decision') == 'block')
check('Stop: stop_hook_active after own block passes',
      cr.handle({'hook_event_name': 'Stop', 'session_id': 's10', 'stop_hook_active': True,
                 'last_assistant_message': msg_bad}) is None)
check('Stop: prose outside blocks is not scanned',
      cr.handle({'hook_event_name': 'Stop', 'session_id': 's11',
                 'last_assistant_message': 'Ты прав, владелец решил. ```bash\necho hi\n```'}) is None)

# 10b. rebuttal in the "X, а не только Y" order (a heading on the talk page)
reb = write('rebuttal.html', '<h3>Зачем в Германии полная копия базы, а не только голос</h3>')
check('"X, а не только Y" heading is denied', denied(pre(reb, session='s12')))
ok_ne = write('ne_tolko_no_i.html', '<p>Копия нужна не только для скорости, но и для надёжности.</p>')
check('"не только X, но и Y" passes', pre(ok_ne, session='s13') is None)

# 11. UserPromptSubmit reminder
out = cr.handle({'hook_event_name': 'UserPromptSubmit', 'prompt': 'подготовь страницу для выступления'})
check('reminder on a page/talk prompt', bool(out) and 'TEXT FOR OTHERS' in out['hookSpecificOutput']['additionalContext'])
check('no reminder on an unrelated prompt',
      cr.handle({'hook_event_name': 'UserPromptSubmit', 'prompt': 'проверь маршрут до 192.0.2.8'}) is None)

# 12. the script end to end: UTF-8 stdin, never crashes on junk
p = subprocess.run([sys.executable, HOOK], input='not json'.encode('utf-8'), capture_output=True)
check('junk input -> exit 0, no output', p.returncode == 0 and not p.stdout.strip())
payload = {'hook_event_name': 'UserPromptSubmit', 'prompt': 'сделай заметку для коллег'}
p = subprocess.run([sys.executable, HOOK], input=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                   capture_output=True)
check('end-to-end UTF-8 prompt -> reminder JSON', p.returncode == 0 and b'additionalContext' in p.stdout)

print(f'\n{len(FAILED)} failed' if FAILED else '\nall passed')
def test_script_checks():
    assert not FAILED, FAILED
