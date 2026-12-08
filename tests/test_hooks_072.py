"""Tests for 0.7.2: stdin encoding, confidence labels in diagnostic-evidence, self_learning without git (watch_paths).

Each case runs in its own temporary project (CLAUDE_PROJECT_DIR); launch-directory settings do not take part.
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
IMPL = os.path.join(os.path.dirname(HERE), 'hooks', 'impl')
SELF_LEARNING = os.path.join(IMPL, 'self_learning.py')
EVIDENCE = os.path.join(IMPL, 'diagnostic-evidence.py')


def make_project(config=None):
    proj = tempfile.mkdtemp(prefix="orch-test-072-")
    os.makedirs(os.path.join(proj, ".claude"))
    with open(os.path.join(proj, ".claude", "orchestra.json"), "w", encoding="utf-8") as f:
        json.dump(config or {}, f, ensure_ascii=False)
    return proj


def make_env(proj, legacy_stdin=False):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ORCHESTRA_", "PYTHON"))}
    env.update(CLAUDE_PROJECT_DIR=proj, CLAUDE_PLUGIN_DATA=os.path.join(proj, "data"))
    if legacy_stdin:
        # Windows behavior: stdin is text in ANSI encoding (cp1251), without UTF-8 mode
        env["PYTHONIOENCODING"] = "cp1251"
    return env


def run_hook(script, payload, env, cwd):
    data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    out = subprocess.run([sys.executable, script], input=data, capture_output=True, env=env, cwd=cwd, timeout=60)
    assert out.returncode == 0, out.stderr
    text = out.stdout.decode('utf-8', 'replace').strip()
    return json.loads(text) if text else None


# 1. stdin encoding: Russian text from JSON is read as UTF-8 regardless of stdin settings
def test_self_learning_reads_utf8_stdin_under_cp1251():
    proj = make_project()
    payload = {'hook_event_name': 'Stop', 'session_id': 'enc-1', 'stop_hook_active': False,
               'last_assistant_message': 'Мой баг: забыл проверить путь, исправлю сейчас.'}
    got = run_hook(SELF_LEARNING, payload, make_env(proj, legacy_stdin=True), proj)
    assert got and got['decision'] == 'block' and 'UNRECORDED MISTAKE' in got['reason']


def test_diagnostic_evidence_reads_utf8_stdin_under_cp1251():
    proj = make_project()
    payload = {'hook_event_name': 'Stop', 'session_id': 'enc-2',
               'last_assistant_message': 'Сервер упал из-за нехватки памяти.'}
    got = run_hook(EVIDENCE, payload, make_env(proj, legacy_stdin=True), proj)
    assert got and got['decision'] == 'block'


# 2. Confidence labels
def _evidence(message, config=None):
    proj = make_project(config)
    got = run_hook(EVIDENCE, {'hook_event_name': 'Stop', 'session_id': 'ev', 'last_assistant_message': message},
                   make_env(proj), proj)
    return got and got.get('decision')


def test_label_podtverzhdeno_passes():
    assert _evidence('Сервер упал из-за переполнения диска (ПОДТВЕРЖДЕНО: df в 06:30, journalctl 06:12).') is None


def test_label_vyvod_passes():
    assert _evidence('Сервер упал из-за переполнения диска (ВЫВОД).') is None


def test_label_predpolozhenie_passes():
    assert _evidence('Сервер упал из-за переполнения диска (ПРЕДПОЛОЖЕНИЕ).') is None


def test_unlabelled_cause_blocks():
    assert _evidence('Сервер упал из-за нехватки памяти.') == 'block'


def test_labels_list_is_configurable():
    cfg = {'evidence': {'labels': ['ПРОВЕРЕНО']}}
    assert _evidence('Сервер упал из-за нехватки памяти (ПРОВЕРЕНО: top 03:10).', cfg) is None
    # the canon labels (English and Russian) are accepted on top of the configured list; any other word is not a label
    assert _evidence('Сервер упал из-за нехватки памяти (ВЫВОД).', cfg) is None
    assert _evidence('Сервер упал из-за нехватки памяти (ДОГАДКА).', cfg) == 'block'


# 3. self_learning without git: watch_paths
def _transcript(proj, calls, rejected_ids=()):
    """Turn transcript: the owner's prompt, then write calls (name, input). rejected_ids - the calls the hook rejected."""
    lines = [{'type': 'user', 'promptId': 'p', 'message': {'role': 'user', 'content': 'поправь'}}]
    for i, (name, inp) in enumerate(calls):
        cid = f'call{i}'
        lines.append({'type': 'assistant', 'message': {'content': [
            {'type': 'tool_use', 'id': cid, 'name': name, 'input': inp}]}})
        if cid in rejected_ids:
            lines.append({'type': 'user', 'message': {'content': [
                {'type': 'tool_result', 'tool_use_id': cid, 'is_error': True,
                 'content': 'hook error: permissionDecision deny'}]}})
    path = os.path.join(proj, 'transcript.jsonl')
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(json.dumps(x, ensure_ascii=False) for x in lines) + '\n')
    return path


def _stop(proj, calls, config=None, rejected_ids=()):
    if config is not None:
        with open(os.path.join(proj, '.claude', 'orchestra.json'), 'w', encoding='utf-8') as f:
            json.dump(config, f, ensure_ascii=False)
    tp = _transcript(proj, calls, rejected_ids)
    got = run_hook(SELF_LEARNING, {'hook_event_name': 'Stop', 'session_id': 'sl-watch',
                                   'transcript_path': tp, 'last_assistant_message': 'Готово.'},
                   make_env(proj), proj)
    return bool(got and got.get('decision') == 'block')


def _watch(proj, pattern='docs/*.md'):
    return {'self_learning': {'watch_paths': [pattern]}}


def test_nogit_write_inside_watch_blocks(tmp_path):
    proj = make_project()
    assert _stop(proj, [('Edit', {'file_path': os.path.join(proj, 'docs', 'a.md')})], _watch(proj)) is True


def test_nogit_write_outside_watch_does_not_block(tmp_path):
    proj = make_project()
    assert _stop(proj, [('Edit', {'file_path': os.path.join(proj, 'src', 'a.py')})], _watch(proj)) is False


def test_nogit_without_watch_paths_does_not_block(tmp_path):
    proj = make_project()
    assert _stop(proj, [('Edit', {'file_path': os.path.join(proj, 'docs', 'a.md')})]) is False


def test_nogit_shell_write_inside_watch_blocks(tmp_path):
    proj = make_project()
    assert _stop(proj, [('Bash', {'command': 'echo "x" > docs/notes.md'})], _watch(proj)) is True


def test_nogit_rejected_write_does_not_block(tmp_path):
    proj = make_project()
    assert _stop(proj, [('Edit', {'file_path': os.path.join(proj, 'docs', 'a.md')})], _watch(proj),
                 rejected_ids=('call0',)) is False
