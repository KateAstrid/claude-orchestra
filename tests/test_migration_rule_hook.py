# ruff: noqa: E501  (sample phrases are Russian text; the long lines here are intentional)
"""Tests of the migration rule reminder (hooks/impl/migration_rule.py): a ban on waiving a "migrate what you touch" rule."""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hooks" / "impl"))
import config  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / "hooks" / "impl" / "migration_rule.py"
_spec = importlib.util.spec_from_file_location("migration_rule", HOOK)
pw = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pw)

# A project's settings (group `migration_rule` of orchestra.json): the rule is called "touched - ported" (EN and RU),
# code moves from Python to Rust.
SETTINGS = {
    "text": 'Do not cancel "touched - ported": a piece of Python is ported to Rust in this task; '
            "a workaround that changes visible behavior - first to the user",
    "rule_names": ["touched - ported", "touched - moved", "тронул - перенёс"],
    "from_lang": "Python",
    "to_lang": "Rust",
}
CONFIG_GROUP = {"migration_rule": {k: v for k, v in SETTINGS.items()}}

SAMPLES = [
    "перенос отложен до конца паузы",
    "перенос на Rust отложен",
    "перенос здесь отложен, правим Python",
    "правило снимаю на этот случай",
    "снимаю правило для этой задачи",
    "\"тронул - перенёс\" в этой задаче не действует",
    "«тронул — перенёс» здесь снимаю",
    "правило переноса на этот случай не действует",
    "не переносить в Rust, правим Python",
    "оставить на Python до следующей задачи",
    "Правило «тронул — перенёс» снимаю, Python не трогаем",
    "тронул – перенёс: не действует для страницы",
]

NEGATIONS = [
    "тронул — перенёс оркестратор не отменяет никогда",
    "Пауза переноса - только про плановый массовый перенос.",
    "Не снимаю правило «тронул — перенёс».",
    "Нельзя не переносить в Rust кусок, который трогаешь.",
    "Нельзя оставить на Python кусок, который трогаешь.",
    "Перенос не отложен: кусок переносится в этой задаче.",
    "Нельзя отменять «тронул — перенёс»: кусок Python переносится в Rust в этой задаче.",
    "Ветка задачи: хук и тесты, без переноса в Rust.",
]


@pytest.mark.parametrize("text", SAMPLES)
def test_deny_on_waiver_samples(text):
    out = pw.decide({"tool_name": "SendMessage", "tool_input": {"message": text}}, SETTINGS)
    assert out is not None
    spec = out["hookSpecificOutput"]
    assert spec["permissionDecision"] == "deny"
    assert "touched - ported" in spec["permissionDecisionReason"]


@pytest.mark.parametrize("text", SAMPLES)
def test_deny_agent_prompt(text):
    out = pw.decide({"tool_name": "Agent", "tool_input": {"prompt": "Задача.\n" + text}}, SETTINGS)
    assert out is not None and out["hookSpecificOutput"]["permissionDecision"] == "deny"


@pytest.mark.parametrize("text", NEGATIONS)
def test_silent_on_prohibition_text(text):
    assert pw.decide({"tool_name": "SendMessage", "tool_input": {"message": text}}, SETTINGS) is None
    assert pw.decide({"tool_name": "Agent", "tool_input": {"prompt": text}}, SETTINGS) is None


def test_tests_on_python_passes():
    assert pw.decide({"tool_name": "SendMessage", "tool_input": {"message": "тесты оставить на Python"}}, SETTINGS) is None


def test_plain_python_waiver_blocks():
    out = pw.decide({"tool_name": "SendMessage", "tool_input": {"message": "оставить на Python"}}, SETTINGS)
    assert out is not None and out["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_silent_for_subagent():
    data = {"tool_name": "SendMessage", "agent_id": "a1b2c3", "tool_input": {"message": SAMPLES[0]}}
    assert pw.decide(data, SETTINGS) is None


@pytest.mark.parametrize("tool", ["Bash", "Edit", "Write", "PowerShell"])
def test_silent_on_other_tools(tool):
    assert pw.decide({"tool_name": tool, "tool_input": {"command": SAMPLES[0], "prompt": SAMPLES[0]}}, SETTINGS) is None


@pytest.mark.parametrize(
    "data",
    [None, [], "строка", {}, {"tool_name": "Agent"}, {"tool_name": "Agent", "tool_input": "x"},
     {"tool_name": "SendMessage", "tool_input": {"message": 5}}, {"tool_name": "Agent", "tool_input": {"prompt": None}}],
)
def test_silent_on_bad_structure(data):
    assert pw.decide(data, SETTINGS) is None


def run_hook(stdin_text):
    return subprocess.run([sys.executable, str(HOOK)], input=stdin_text, capture_output=True, text=True,
                          encoding="utf-8", timeout=5)


def test_fail_open_on_broken_json():
    done = run_hook("{не json")
    assert done.returncode == 0
    assert done.stdout == ""


def test_fail_open_on_empty_stdin():
    done = run_hook("")
    assert done.returncode == 0
    assert done.stdout == ""


def project_with(tmp_path, cfg_obj=None):
    proj = tmp_path / "proj"
    proj.mkdir(exist_ok=True)
    if cfg_obj is not None:
        (proj / ".claude").mkdir(exist_ok=True)
        (proj / ".claude" / "orchestra.json").write_text(json.dumps(cfg_obj), encoding="utf-8")
    return proj


def run_hook_in(stdin_text, proj, extra_env=None):
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(proj))
    env.pop("ORCHESTRA_HOOKS_MIGRATION_RULE", None)
    env.update(extra_env or {})
    return subprocess.run([sys.executable, str(HOOK)], input=stdin_text.encode("utf-8"), capture_output=True,
                          env=env, timeout=10)


WAIVER = json.dumps({"tool_name": "SendMessage", "tool_input": {"message": "правило снимаю"}}, ensure_ascii=False)


def test_end_to_end_deny_output(tmp_path):
    # the hook is off by default; a project with the rule sets hooks.migration_rule: true and its migration_rule group
    proj = project_with(tmp_path, {"hooks": {"migration_rule": True}, **CONFIG_GROUP})
    done = run_hook_in(WAIVER, proj)
    assert done.returncode == 0
    out = json.loads(done.stdout.decode("ascii"))
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_end_to_end_ascii_output_under_cp1251(tmp_path):
    # stdout on Windows may be cp1251: the output is ASCII only (ensure_ascii), so there is no encoding crash
    proj = project_with(tmp_path, {"hooks": {"migration_rule": True}, **CONFIG_GROUP})
    done = run_hook_in(WAIVER, proj, {"PYTHONIOENCODING": "cp1251", "PYTHONUTF8": "0"})
    assert done.returncode == 0
    assert done.stdout.isascii()
    assert json.loads(done.stdout.decode("ascii"))["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_silent_by_default_without_config(tmp_path):
    done = run_hook_in(WAIVER, project_with(tmp_path))
    assert done.returncode == 0
    assert done.stdout == b""


def test_silent_when_key_false(tmp_path):
    done = run_hook_in(WAIVER, project_with(tmp_path, {"hooks": {"migration_rule": False}, **CONFIG_GROUP}))
    assert done.returncode == 0 and done.stdout == b""


# --- settings: neutral defaults and the project's own text ----------------------------------------------------------
def test_defaults_are_neutral():
    for key, empty in [("rule_names", []), ("from_lang", ""), ("to_lang", ""), ("text", ""), ("extra_patterns", [])]:
        assert config.DEFAULTS[f"migration_rule.{key}"] == empty
    assert config.DEFAULTS["hooks.migration_rule"] is False


def test_without_settings_only_generic_samples_fire():
    empty = {}
    assert pw.is_waiver("migration porting deferred until later", empty)
    assert pw.is_waiver("правило снимаю на этот случай", empty)
    # name-based and language-based samples need the settings
    assert not pw.is_waiver("\"touched - ported\" does not apply here", empty)
    assert not pw.is_waiver("do not port to Rust", empty)
    assert not pw.is_waiver("оставить на Python", empty)


def test_neutral_reason_without_text():
    out = pw.decide({"tool_name": "SendMessage", "tool_input": {"message": "the rule is lifted"}}, {})
    reason = out["hookSpecificOutput"]["permissionDecisionReason"]
    assert reason == pw.NEUTRAL_REASON
    for word in ("Rust", "Python", "touched", "369"):
        assert word not in reason


def test_languages_come_from_settings():
    s = {"from_lang": "Perl", "to_lang": "Go"}
    assert pw.is_waiver("keep it in Perl", s)
    assert pw.is_waiver("do not port to Go", s)
    assert not pw.is_waiver("keep it in Perl for the tests", s)
    assert not pw.is_waiver("keep it in Python", s)


def test_extra_patterns_and_bad_pattern():
    s = {"extra_patterns": [r"freeze\s+the\s+migration", "(unclosed"]}
    assert pw.is_waiver("please freeze the migration for now", s)
    assert not pw.is_waiver("go on", s)


def test_alias_of_old_hook_key(tmp_path):
    proj = project_with(tmp_path, {"hooks": {"port_waiver": True}})
    cfg, errors, _ = config.inspect(proj)
    assert not errors and cfg.get("hooks.migration_rule") is True
