"""Per-hook Stop loop guard through the real hook entry points (pytest tests/test_stop_loop_guard.py).

Two Stop hooks in one session: diagnostic-evidence.py blocks the first answer; on the repeat Stop
(stop_hook_active=true) its own block is not checked again, but secret_in_temp.py must still check the
rewritten answer and block it. Before the fix the shared stop_hook_active flag silenced both hooks.
"""
import json
import os
import subprocess
import sys

import pytest

IMPL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'hooks', 'impl')
SID = 'stop-loop-guard-session'
INCIDENT_ONLY = 'Сервер упал из-за нехватки памяти.'
INCIDENT_AND_SECRET = INCIDENT_ONLY + ' Положи ключ в %TEMP%\\service-token.json, дальше прочитаю сам.'


def run_hook(hook, message, active, project):
    env = {k: v for k, v in os.environ.items() if not k.startswith('ORCHESTRA_')}
    env.update(CLAUDE_PROJECT_DIR=str(project))
    payload = {'hook_event_name': 'Stop', 'session_id': SID, 'stop_hook_active': active,
               'last_assistant_message': message, 'cwd': str(project)}
    res = subprocess.run([sys.executable, os.path.join(IMPL, hook)], input=json.dumps(payload).encode('utf-8'),
                         capture_output=True, env=env, timeout=60)
    out = res.stdout.decode('utf-8', 'replace').strip()
    return json.loads(out).get('decision') if out else None


@pytest.fixture
def project(tmp_path):
    proj = tmp_path / 'proj'
    (proj / '.claude').mkdir(parents=True)
    (proj / '.claude' / 'orchestra.json').write_text('{}', encoding='utf-8')
    return proj


def test_repeat_stop_keeps_checking_other_hooks(project):
    # Turn 1: only diagnostic-evidence blocks.
    assert run_hook('diagnostic-evidence.py', INCIDENT_ONLY, False, project) == 'block'
    assert run_hook('secret_in_temp.py', INCIDENT_ONLY, False, project) is None
    # Turn 1 repeat (the model rewrote the answer, now with a secret path): the blocking hook stays silent,
    # the other hook must still check and block.
    assert run_hook('diagnostic-evidence.py', INCIDENT_AND_SECRET, True, project) is None
    assert run_hook('secret_in_temp.py', INCIDENT_AND_SECRET, True, project) == 'block'
    # A hook blocks at most once per turn: the next repeat is accepted by both.
    assert run_hook('diagnostic-evidence.py', INCIDENT_AND_SECRET, True, project) is None
    assert run_hook('secret_in_temp.py', INCIDENT_AND_SECRET, True, project) is None


def test_new_turn_clears_marks(project):
    assert run_hook('diagnostic-evidence.py', INCIDENT_ONLY, False, project) == 'block'
    # A new turn (stop_hook_active=false) starts over: the same hook checks and blocks again.
    assert run_hook('diagnostic-evidence.py', INCIDENT_ONLY, False, project) == 'block'
