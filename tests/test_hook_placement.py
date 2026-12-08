"""Tests of the hook_placement hook: where a hook belongs - the plugin or the project."""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
HOOK = PLUGIN / "hooks" / "impl" / "hook_placement.py"
sys.path.insert(0, str(HOOK.parent))
import config  # noqa: E402

_spec = importlib.util.spec_from_file_location("hook_placement", HOOK)
hp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hp)

MARKERS = ["W:\\Work", "re:port\\s*4321", "examplepkg"]


def make_proj(tmp, hp_cfg, name="proj"):
    proj = tmp / name
    (proj / ".claude" / "hooks").mkdir(parents=True, exist_ok=True)
    (proj / ".claude" / "orchestra.json").write_text(json.dumps({"hook_placement": hp_cfg}), encoding="utf-8")
    return proj


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Factory: a project with the hook_placement setting and CLAUDE_PROJECT_DIR pointing at it."""
    def make(hp_cfg, name="proj"):
        proj = make_proj(tmp_path, hp_cfg, name)
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(proj))
        return proj
    return make


def write(proj, tool_input, tool="Write"):
    return hp.decide({"tool_name": tool, "tool_input": tool_input, "cwd": str(proj)})


def reason(out):
    return out["hookSpecificOutput"]["permissionDecisionReason"]


def test_deny_general_new_hook_in_project(env):
    proj = env({"project_markers": MARKERS})
    out = write(proj, {"file_path": str(proj / ".claude/hooks/new_general.py"),
                       "content": "import json\nprint(json.dumps({}))\n"})
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert reason(out) == hp.REASON_GENERAL
    assert "hooks/impl/" in reason(out) and ".claude/orchestra.json" in reason(out)


def test_allow_new_hook_with_placement_comment(env):
    proj = env({"project_markers": MARKERS})
    text = "# placement: project - the hook keeps the project page path\nprint('x')\n"
    assert write(proj, {"file_path": str(proj / ".claude/hooks/local.py"), "content": text}) is None


def test_allow_new_hook_with_project_marker_literal_and_regex(env):
    proj = env({"project_markers": MARKERS})
    lit = "PATH = r'W:\\Work\\WEB'\n"
    rx = "PORT = 4321  # page port  4321 note\n"
    assert write(proj, {"file_path": str(proj / ".claude/hooks/a.py"), "content": lit}) is None
    assert write(proj, {"file_path": str(proj / ".claude/hooks/b.py"), "content": rx}) is None


def test_edit_of_hook_with_plugin_copy_gets_note(env, tmp_path):
    plugin_copy = tmp_path / "plug"
    (plugin_copy / "hooks" / "impl").mkdir(parents=True)
    (plugin_copy / "hooks" / "impl" / "migration_rule.py").write_text("x", encoding="utf-8")
    proj = env({"project_markers": MARKERS, "plugin_repo": str(plugin_copy)})
    target = proj / ".claude/hooks/migration-rule.py"  # hyphen instead of underscore - the same pair
    target.write_text("old\n", encoding="utf-8")
    out = hp.decide({"tool_name": "Edit", "cwd": str(proj),
                     "tool_input": {"file_path": str(target), "old_string": "old", "new_string": "new"}})
    spec = out["hookSpecificOutput"]
    assert spec["additionalContext"] == hp.COPY_NOTE
    # silence with a hint: no allow/deny decision (the edit is neither allowed nor blocked by the hook)
    assert "permissionDecision" not in spec
    assert set(out) == {"hookSpecificOutput"} and set(spec) == {"hookEventName", "additionalContext"}


def test_edit_of_hook_without_plugin_copy_is_silent(env, tmp_path):
    proj = env({"project_markers": MARKERS, "plugin_repo": str(tmp_path / "empty")})
    target = proj / ".claude/hooks/local_only.py"
    target.write_text("old\n", encoding="utf-8")
    out = hp.decide({"tool_name": "Edit", "cwd": str(proj),
                     "tool_input": {"file_path": str(target), "old_string": "old", "new_string": "new"}})
    assert out is None


def test_settings_new_general_command_denied(env):
    proj = env({"project_markers": MARKERS})
    general = proj / ".claude/hooks/general_guard.py"
    general.write_text("print('no markers')\n", encoding="utf-8")
    settings = proj / ".claude/settings.json"
    settings.write_text(json.dumps({"hooks": {}}), encoding="utf-8")
    new = {"hooks": {"PreToolUse": [{"hooks": [{"type": "command",
                                                "command": "python .claude/hooks/general_guard.py"}]}]}}
    out = hp.decide({"tool_name": "Write", "cwd": str(proj),
                     "tool_input": {"file_path": str(settings), "content": json.dumps(new)}})
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_settings_existing_command_not_rechecked(env):
    proj = env({"project_markers": MARKERS})
    general = proj / ".claude/hooks/general_guard.py"
    general.write_text("print('no markers')\n", encoding="utf-8")
    cmd = "python .claude/hooks/general_guard.py"
    settings = proj / ".claude/settings.json"
    old = {"hooks": {"PreToolUse": [{"hooks": [{"type": "command", "command": cmd}]}]}}
    settings.write_text(json.dumps(old), encoding="utf-8")
    out = hp.decide({"tool_name": "Edit", "cwd": str(proj),
                     "tool_input": {"file_path": str(settings), "old_string": '"hooks": {}',
                                    "new_string": '"hooks": {}, "env": {}'}})
    assert out is None


def test_plugin_leak_denied(env, tmp_path):
    plugin = tmp_path / "plugin"
    proj = env({"project_markers": MARKERS, "forbidden_in_plugin": ["4321"], "plugin_repo": str(plugin)})
    target = plugin / "hooks" / "impl" / "new_thing.py"
    out = hp.decide({"tool_name": "Write", "cwd": str(proj),
                     "tool_input": {"file_path": str(target), "content": "PORT = 4321\n"}})
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert reason(out) == hp.REASON_LEAK.format(marker="4321")


def test_plugin_leak_in_edit_new_string_only(env, tmp_path):
    plugin = tmp_path / "plugin"
    proj = env({"forbidden_in_plugin": ["4321"], "project_markers": MARKERS, "plugin_repo": str(plugin)})
    target = plugin / "README.md"
    out = hp.decide({"tool_name": "Edit", "cwd": str(proj),
                     "tool_input": {"file_path": str(target), "old_string": "4321", "new_string": "port"}})
    assert out is None  # the marker was in the old text, not in the new one


def test_plugin_outside_scope_is_silent(env, tmp_path):
    plugin = tmp_path / "plugin"
    proj = env({"forbidden_in_plugin": ["4321"], "project_markers": MARKERS, "plugin_repo": str(plugin)})
    out = hp.decide({"tool_name": "Write", "cwd": str(proj),
                     "tool_input": {"file_path": str(plugin / "templates" / "x.json"), "content": "4321"}})
    assert out is None


def test_empty_config_is_silent(env):
    proj = env({})
    out = write(proj, {"file_path": str(proj / ".claude/hooks/any.py"), "content": "print(1)\n"})
    assert out is None


def test_disabled_is_silent(env):
    proj = env({"enabled": False, "project_markers": MARKERS})
    assert write(proj, {"file_path": str(proj / ".claude/hooks/any.py"), "content": "print(1)\n"}) is None


def test_other_tool_and_other_paths_silent(env):
    proj = env({"project_markers": MARKERS})
    assert hp.decide({"tool_name": "Bash", "tool_input": {"command": "ls"}}) is None
    assert write(proj, {"file_path": str(proj / "examplepkg/mesh.py"), "content": "x"}) is None


def test_main_fail_open_on_garbage_stdin():
    r = subprocess.run([sys.executable, str(HOOK)], input=b"not json", capture_output=True, timeout=10)
    assert r.returncode == 0 and r.stdout == b""


def test_hook_registered_in_plugin():
    hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    entries = [e for e in hooks["hooks"]["PreToolUse"] if e.get("matcher") == "Write|Edit|MultiEdit"]
    cmds = [h for e in entries for h in e["hooks"] if "hook_placement.py" in h["command"]]
    assert cmds and cmds[0]["timeout"] == 10


def test_default_keys():
    assert config.DEFAULTS["hook_placement.enabled"] is True
    assert config.DEFAULTS["hook_placement.project_markers"] == []
    assert config.DEFAULTS["hook_placement.forbidden_in_plugin"] == []
    assert config.DEFAULTS["hook_placement.plugin_repo"] == ""


def test_plugin_default_leak_of_project_paths_denied(env, tmp_path):
    """A project path in the plugin's config.py default (0.7.8, a remark from a second session) - deny with the project list."""
    plugin = tmp_path / "plugin"
    proj = env({"forbidden_in_plugin": ["W:/Work", "D:/Work"], "project_markers": MARKERS,
                "plugin_repo": str(plugin)})
    target = plugin / "hooks" / "impl" / "config.py"
    out = hp.decide({"tool_name": "Edit", "cwd": str(proj),
                     "tool_input": {"file_path": str(target), "old_string": "x",
                                    "new_string": '"hooks.own_test_forbidden": ["W:/Work"],'}})
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
