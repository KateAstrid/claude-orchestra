"""Tests for the pack 2 hooks (0.7.0): command_evidence, infra_question_docs_first, commit_checklist, staged_json_guard,
fix_revert_check. The hooks are off by default; the tests enable them with the environment variable ORCHESTRA_HOOKS_<NAME>=true."""
import json
import os
import shutil
import subprocess
import sys

import pytest

IMPL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "impl")
sys.path.insert(0, IMPL)
import command_evidence as ce  # noqa: E402
import infra_question_docs_first as iq  # noqa: E402


def run(hook, payload, enable, project):
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(project), CLAUDE_PLUGIN_DATA=str(project / "data"))
    if enable:
        env["ORCHESTRA_HOOKS_" + enable.upper()] = "true"
    res = subprocess.run([sys.executable, os.path.join(IMPL, hook)], input=json.dumps(payload).encode("utf-8"),
                         capture_output=True, env=env, timeout=60)
    assert res.returncode == 0, res.stderr
    return res.stdout.decode("utf-8", "replace").strip()


# --- command_evidence
def test_command_block_without_evidence_section_is_flagged():
    text = "Выполни:\n```bash\nsystemctl restart nginx\n```\n"
    assert ce.command_snippets(text)
    assert ce.evidence_problem(text) != ""


def test_command_with_two_sources_passes():
    text = ("**Проверка по двум источникам**\n"
            "- Состояние: systemctl status nginx (вывод сейчас); журнал /var/log/nginx/error.log\n"
            "- Команды: документация nginx; проверка конфигурации nginx -t\n\n"
            "```bash\nnginx -t\n```\n")
    assert ce.evidence_problem(text) == ""


def test_output_block_is_not_a_command():
    assert ce.command_snippets("Результат:\n```output\nsystemctl restart nginx\n```\n") == []


def test_placeholder_in_command_is_found():
    text = "```bash\nset-secret --key <ключ из строки 2>\n```\n"
    assert ce.placeholder_problem(text) != ""


def test_extra_command_pattern_from_config(monkeypatch):
    monkeypatch.setattr(ce, "EXTRA", [__import__("re").compile(r"^/ip\s+firewall")])
    assert ce.looks_like_command("/ip firewall filter add chain=input")


# --- infra_question_docs_first
def test_fact_question_about_host_is_flagged():
    assert iq.is_fact_question("К какому ПК подключён USB этого слота 192.0.2.3?")


def test_confirmation_is_not_a_fact_question():
    assert not iq.is_fact_question("Коммитить?")
    assert not iq.is_fact_question("Перезагружать ли сервер?")


def test_docs_search_mentioning_key_is_relevant():
    searches = ["Grep\nгрепни 192.0.2.3 в docs"]
    assert iq.relevant(searches, iq.question_keys("К какому ПК подключён USB слота 192.0.2.3?"))


def test_claude_md_read_is_not_a_search():
    assert not iq.relevant(["Read\n/x/CLAUDE.md"], iq.question_keys("Где стоит сервер 192.0.2.200?"))


# --- hooks as processes (opt-in)
def test_commit_checklist_off_by_default(tmp_path):
    payload = {"tool_name": "Bash", "tool_input": {"command": "git commit -m x"}}
    assert run("commit_checklist.py", payload, None, tmp_path) == ""


def test_commit_checklist_on_for_commit(tmp_path):
    payload = {"tool_name": "Bash", "tool_input": {"command": "git commit -m x"}}
    out = json.loads(run("commit_checklist.py", payload, "commit_checklist", tmp_path))
    assert "PRE-COMMIT CHECKLIST" in out["hookSpecificOutput"]["additionalContext"]


def test_fix_revert_on_trigger(tmp_path):
    payload = {"hook_event_name": "UserPromptSubmit", "prompt": "опять не помогло"}
    out = json.loads(run("fix_revert_check.py", payload, "fix_revert_check", tmp_path))
    assert "FIX-REVERT" in out["hookSpecificOutput"]["additionalContext"]


def test_fix_revert_silent_without_trigger(tmp_path):
    payload = {"hook_event_name": "UserPromptSubmit", "prompt": "сделай таблицу"}
    assert run("fix_revert_check.py", payload, "fix_revert_check", tmp_path) == ""


@pytest.mark.skipif(shutil.which("git") is None, reason="git is required")
def test_staged_json_guard_denies_broken_json(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "settings.json").write_text('{"a": [1 2]}', encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "settings.json"], check=True)
    payload = {"tool_name": "Bash", "tool_input": {"command": f'git -C "{repo}" commit -m x'}, "cwd": str(tmp_path)}
    out = json.loads(run("staged_json_guard.py", payload, "staged_json_guard", tmp_path))
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
