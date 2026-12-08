#!/usr/bin/env python3
"""Tests for humanizer_guard.py (rule 16, humanizer). Run: python .claude/hooks/tests/test_humanizer_guard.py"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(os.path.dirname(HERE), 'hooks', 'impl', 'humanizer_guard.py')
sys.path.insert(0, os.path.join(os.path.dirname(HERE), 'hooks', 'impl'))
import humanizer_guard as hg  # noqa: E402

TMP = tempfile.mkdtemp(prefix='humanizer_guard_test_')
hg.STATE_DIR = os.path.join(TMP, 'state')
FAILED = []
COUNT = [0]

PROSE = ('Hi, could you pass this to someone on the network team? Today we had two short network outages on our '
         'VPS. Our server could not open new connections to the database host for about ten minutes, and it came '
         'back by itself. Was there an incident or maintenance on your side at that time? Thanks a lot.')
PROSE_RU = ('Привет! Сегодня с 18:35 до 18:45 приложения на одной машине не могли подключиться к базам на другой. '
            'Похоже на сбой сети у хостинга: обе базы отвалились одновременно и сами вернулись, а из другого города всё это'
            'время всё работало. Написал в поддержку, жду ответа и потом расскажу, что они нашли.')
CONFIG = ('{"servers": [{"host": "10.0.0.1", "port": 5432, "user": "app", "ssl": true}, {"host": "10.0.0.2", '
          '"port": 5433, "user": "app", "ssl": true}], "pool": {"min": 1, "max": 20, "timeout_ms": 15000}, '
          '"retry": [100, 200, 400, 800, 1600], "ids": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]}')


def check(name, cond):
    COUNT[0] += 1
    print(('PASS ' if cond else 'FAIL ') + name)
    if not cond:
        FAILED.append(name)


def transcript(name, entries):
    p = os.path.join(TMP, name + '.jsonl')
    with open(p, 'w', encoding='utf-8') as f:
        for e in entries:
            f.write(json.dumps(e) + '\n')
    return p


def prompt(text):
    return {'type': 'user', 'message': {'role': 'user', 'content': [{'type': 'text', 'text': text}]}}


def tool_result():
    return {'type': 'user', 'message': {'role': 'user', 'content': [{'type': 'tool_result', 'content': 'ok'}]}}


def use(name, inp):
    return {'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'name': name, 'input': inp}]}}


T_NONE = transcript('none', [prompt('отправь запрос в поддержку'), use('Bash', {'command': 'ls'}), tool_result()])
T_SKILL = transcript('skill', [prompt('отправь'), use('Skill', {'skill': 'humanizer'}), tool_result()])
T_PROJ = transcript('proj', [prompt('отправь'), use('Skill', {'skill': 'filament:humanizer'}), tool_result()])
T_READ = transcript('read', [prompt('отправь'),
                             use('Read', {'file_path': 'C:\\Users\\x\\.claude\\skills\\humanizer\\SKILL.md'})])
T_OLD = transcript('old', [prompt('раньше'), use('Skill', {'skill': 'humanizer'}), tool_result(),
                           prompt('новое сообщение')])
T_META = transcript('meta', [prompt('отправь'), use('Skill', {'skill': 'humanizer'}),
                             {'type': 'user', 'isMeta': True, 'message': {'content': 'reminder'}}, tool_result()])


def pre(tool, ti, tp, session='s'):
    return hg.handle({'hook_event_name': 'PreToolUse', 'tool_name': tool, 'tool_input': ti, 'session_id': session,
                      'transcript_path': tp, 'cwd': TMP})


def denied(out):
    return bool(out) and out.get('hookSpecificOutput', {}).get('permissionDecision') == 'deny'


C = 'mcp__claude-in-chrome__computer'
typ = lambda t: {'action': 'type', 'text': t, 'tabId': 1}  # noqa: E731

# --- prose detection
check('prose en', hg.is_prose(PROSE))
check('prose ru', hg.is_prose(PROSE_RU))
check('short text is not prose', not hg.is_prose('Hello there, short note.'))
check('json config is not prose', not hg.is_prose(CONFIG))

# --- browser typing
check('type prose without skill -> deny', denied(pre(C, typ(PROSE), T_NONE, 'a1')))
check('same text again -> passes (escape hatch)', pre(C, typ(PROSE), T_NONE, 'a1') is None)
check('type prose after Skill humanizer -> allow', pre(C, typ(PROSE), T_SKILL, 'a2') is None)
check('project-prefixed skill counts', pre(C, typ(PROSE), T_PROJ, 'a3') is None)
check('Read of humanizer/SKILL.md counts', pre(C, typ(PROSE), T_READ, 'a4') is None)
check('skill before the last prompt does not count', denied(pre(C, typ(PROSE), T_OLD, 'a5')))
check('meta entry does not reset', pre(C, typ(PROSE), T_META, 'a6') is None)
check('short typing -> allow', pre(C, typ('example.com'), T_NONE, 'a7') is None)
check('config typing -> allow', pre(C, typ(CONFIG), T_NONE, 'a8') is None)
check('click action -> allow', pre(C, {'action': 'left_click', 'coordinate': [1, 2]}, T_NONE, 'a9') is None)
check('form_input prose -> deny', denied(pre('mcp__claude-in-chrome__form_input',
                                             {'ref': 'r1', 'value': PROSE_RU}, T_NONE, 'a10')))
batch = {'actions': [{'name': 'computer', 'input': typ(PROSE[:120])},
                     {'name': 'computer', 'input': {'action': 'key', 'text': 'shift+Enter'}},
                     {'name': 'computer', 'input': typ(PROSE[120:])}]}
check('browser_batch split prose -> deny', denied(pre('mcp__claude-in-chrome__browser_batch', batch, T_NONE, 'a11')))
check('unreadable transcript -> fail-open', pre(C, typ(PROSE), os.path.join(TMP, 'missing.jsonl'), 'a12') is None)
check('other tool -> allow', pre('Bash', {'command': 'echo ' + PROSE}, T_NONE, 'a13') is None)

# --- Artifact and Docs
page = os.path.join(TMP, 'page.html')
with open(page, 'w', encoding='utf-8') as f:
    f.write('<!doctype html><title>Report</title><p>' + PROSE + '</p>')
check('artifact page without skill -> deny', denied(pre('Artifact', {'file_path': page}, T_NONE, 'b1')))
check('artifact page after Read of skill -> allow', pre('Artifact', {'file_path': page}, T_READ, 'b2') is None)
check('artifact read action -> allow', pre('Artifact', {'action': 'read', 'url': 'x'}, T_NONE, 'b3') is None)
check('docs create without skill -> deny', denied(pre('mcp__claude_ai_Claude_Docs__batch',
                                                      {'container': {'kind': 'project', 'create': {
                                                          'doc': {'markdown': PROSE_RU}}}}, T_NONE, 'b4')))

# --- Stop
md = 'Текст для чата:\n\n```markdown\n' + PROSE_RU + '\n```\n'


def stop(msg, tp, session, active=False):
    return hg.handle({'hook_event_name': 'Stop', 'last_assistant_message': msg, 'transcript_path': tp,
                      'session_id': session, 'stop_hook_active': active})


out = stop(md, T_NONE, 'c1')
check('stop markdown prose without skill -> block', bool(out) and out.get('decision') == 'block')
check('stop same block again -> pass', stop(md, T_NONE, 'c1') is None)
check('stop with skill -> pass', stop(md, T_SKILL, 'c2') is None)
check('stop stops the first block of the turn', bool(stop(md, T_NONE, 'c3')))  # blocks and leaves its own mark
check('stop_hook_active after own block -> pass', stop(md, T_NONE, 'c3', active=True) is None)  # see test_stop_loop_guard
check('stop without markdown block -> pass', stop('Готово, всё отправил.', T_NONE, 'c4') is None)
check('stop powershell block -> pass', stop('```powershell\n' + PROSE + '\n```', T_NONE, 'c5') is None)

# --- UserPromptSubmit
ups = hg.handle({'hook_event_name': 'UserPromptSubmit', 'prompt': 'нужно отправить запрос в поддержку'})
check('prompt about support -> reminder', bool(ups) and 'humanizer' in ups['hookSpecificOutput']['additionalContext'])
check('unrelated prompt -> nothing', hg.handle({'hook_event_name': 'UserPromptSubmit', 'prompt': 'перезапусти тесты'})
      is None)

# --- end-to-end through stdin: ASCII-only JSON, bad input -> silent exit 0
E2E_SESSION = 'test-e2e-' + os.urandom(6).hex()  # the subprocess writes to the real state dir: unique id + cleanup
inp = json.dumps({'hook_event_name': 'PreToolUse', 'tool_name': C, 'tool_input': typ(PROSE_RU),
                  'session_id': E2E_SESSION, 'transcript_path': T_NONE, 'cwd': TMP})
env = dict(os.environ)
r = subprocess.run([sys.executable, HOOK], input=inp.encode('utf-8'), capture_output=True, timeout=30, env=env)
check('e2e exit 0', r.returncode == 0)
check('e2e output is ascii json deny', r.stdout.isascii() and b'"deny"' in r.stdout)
r2 = subprocess.run([sys.executable, HOOK], input=b'not json', capture_output=True, timeout=30)
check('e2e bad input -> exit 0, no output', r2.returncode == 0 and not r2.stdout)
try:
    os.remove(os.path.join(os.path.dirname(os.path.dirname(HERE)), 'state', 'humanizer_guard', E2E_SESSION + '.json'))
except OSError:
    pass

print(f'{COUNT[0] - len(FAILED)}/{COUNT[0]} passed')
def test_script_checks():
    assert not FAILED, FAILED
