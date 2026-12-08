"""Stop hook deferral_guard.py: a task deferred without a named reason while few agents work (pytest tests/test_deferral_guard.py)."""
import json
import os
import subprocess
import sys

import pytest

IMPL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'hooks', 'impl')
DEFER = 'Next queue: task 101 (after the current chain), task 102 later.'
DEFER_RU = 'Очередь дальше: 101 и 102, потом.'
WITH_REASON = 'Task 101 is later: it waits for 112 (depends on #112).'
WITH_FILE = 'Task 101 after this: shared file rust/example/src/lib.rs, so it is later.'
PLAIN = 'Task 101 is done and merged into main.'


def run_hook(message, project, sid='defer-session', active=False, transcript=None, agent=False):
    env = {k: v for k, v in os.environ.items() if not k.startswith('ORCHESTRA_')}
    env['CLAUDE_PROJECT_DIR'] = str(project)
    payload = {'hook_event_name': 'Stop', 'session_id': sid, 'stop_hook_active': active,
               'last_assistant_message': message, 'cwd': str(project)}
    if transcript:
        payload['transcript_path'] = str(transcript)
    if agent:
        payload['agent_id'] = 'a1'
    res = subprocess.run([sys.executable, os.path.join(IMPL, 'deferral_guard.py')],
                         input=json.dumps(payload).encode('utf-8'), capture_output=True, env=env, timeout=60)
    out = res.stdout.decode('utf-8', 'replace').strip()
    return json.loads(out).get('decision') if out else None


@pytest.fixture
def project(tmp_path, monkeypatch):
    proj = tmp_path / 'proj'
    (proj / '.claude').mkdir(parents=True)
    (proj / '.claude' / 'orchestra.json').write_text('{}', encoding='utf-8')
    return proj


@pytest.fixture
def orch(project, monkeypatch):
    """Make the session an orchestrator: the state flag under the plugin data folder."""
    data = os.environ['CLAUDE_PLUGIN_DATA']
    folder = os.path.join(data, 'state', 'orchestrator-session')
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, 'defer-session.json'), 'w', encoding='utf-8') as f:
        json.dump({'session_id': 'defer-session'}, f)
    return 'defer-session'


def test_deferral_without_reason_blocks_once(project, orch):
    assert run_hook(DEFER, project) == 'block'
    # the same turn repeated: the hook stays silent
    assert run_hook(DEFER, project, active=True) is None


def test_deferral_with_reason_passes(project, orch):
    assert run_hook(WITH_REASON, project) is None
    assert run_hook(WITH_FILE, project) is None


def test_russian_deferral_blocks(project, orch):
    assert run_hook(DEFER_RU, project) == 'block'


def test_no_deferral_passes(project, orch):
    assert run_hook(PLAIN, project) is None


def test_subagent_passes(project, orch):
    assert run_hook(DEFER, project, agent=True) is None


def test_not_orchestrator_passes(project):
    assert run_hook(DEFER, project, sid='other-session') is None


def test_many_running_agents_pass(project, orch):
    # parallel_min 0: no attempt count is below the threshold, so the check is skipped
    (project / '.claude' / 'orchestra.json').write_text('{"guard": {"parallel_min": 0}}', encoding='utf-8')
    assert run_hook(DEFER, project) is None


def test_switch_off_passes(project, orch):
    (project / '.claude' / 'orchestra.json').write_text('{"guard": {"deferral_check": false}}', encoding='utf-8')
    assert run_hook(DEFER, project) is None


def test_fenced_code_is_skipped(project, orch):
    assert run_hook('```\nnext queue: task 101\n```', project) is None
