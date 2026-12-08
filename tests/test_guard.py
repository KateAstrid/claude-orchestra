"""Guard tests (guard.py) on a synthetic project."""
import json
import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN / "hooks" / "impl"))

from config import DEFAULTS as PLUGIN_DEFAULTS, load  # noqa: E402
import guard  # noqa: E402


def cfg(tmp_path: Path, **overrides):
    proj = tmp_path / "proj"
    (proj / ".claude" / "hooks").mkdir(parents=True, exist_ok=True)
    (proj / ".claude" / "hooks" / "delete-allow.txt").write_text(str(proj / "scratch") + "/\n", encoding="utf-8")
    (proj / "output" / "orchestrator").mkdir(parents=True, exist_ok=True)
    settings = {"hooks": {"model_extensions": ["stl", "obj", "3mf"]}}
    settings["hooks"].update(overrides)
    (proj / ".claude" / "orchestra.json").write_text(json.dumps(settings), encoding="utf-8")
    return load(proj), proj


def test_destructive_git_blocked(tmp_path):
    c, _ = cfg(tmp_path)
    for cmd in ["git reset --hard HEAD~1", "git rebase main", "git push --force origin main", "git push -f"]:
        ok, reason = guard.check(cmd, c)
        assert not ok and "destructive" in reason, cmd


def test_plain_push_allowed(tmp_path):
    c, _ = cfg(tmp_path)
    assert guard.check("git push -u origin main", c) == (True, "")


REMOTE_DELETE = ["git push origin --delete feat/x", "git push origin :feat/x", "git push -d origin feat/x"]


def test_remote_branch_delete_blocked_by_default(tmp_path):
    c, _ = cfg(tmp_path)
    for cmd in REMOTE_DELETE:
        ok, reason = guard.check(cmd, c)
        assert not ok and "deleting a branch" in reason, cmd


def test_remote_branch_delete_allowed_by_key_force_still_blocked(tmp_path):
    _, proj = cfg(tmp_path)
    (proj / ".claude" / "orchestra.json").write_text(json.dumps({"guard": {"allow_remote_branch_delete": True}}),
                                                     encoding="utf-8")
    c = load(proj)
    for cmd in REMOTE_DELETE:
        assert guard.check(cmd, c) == (True, ""), cmd
    ok, reason = guard.check("git push --force origin feat/x", c)
    assert not ok and "destructive" in reason


def test_recursive_delete_outside_allow_blocked(tmp_path):
    c, proj = cfg(tmp_path)
    ok, _ = guard.check(f'rm -rf "{proj / "other"}"', c)
    assert not ok


def test_recursive_delete_inside_allow_passes(tmp_path):
    c, proj = cfg(tmp_path)
    assert guard.check(f'rm -rf "{proj / "scratch" / "run1"}"', c)[0]


def test_model_delete_outside_exempt_blocked(tmp_path):
    c, proj = cfg(tmp_path)
    target = proj / "models" / "hero.stl"
    ok, reason = guard.check(f'rm "{target}"', c)
    assert not ok and "model files" in reason


def test_model_delete_inside_output_allowed(tmp_path):
    c, proj = cfg(tmp_path)
    target = proj / "output" / "run" / "hero.stl"
    assert guard.check(f'rm "{target}"', c)[0]


def test_own_test_file_from_registry_allowed(tmp_path):
    c, proj = cfg(tmp_path)
    target = proj / "models" / "synthetic.stl"
    (proj / "output" / "orchestrator" / "own-test-files.txt").write_text(str(target) + "\n", encoding="utf-8")
    assert guard.check(f'rm "{target}"', c)[0]


def test_registry_does_not_allow_recursive(tmp_path):
    c, proj = cfg(tmp_path)
    target = proj / "models" / "synthetic.stl"
    (proj / "output" / "orchestrator" / "own-test-files.txt").write_text(str(target) + "\n", encoding="utf-8")
    assert not guard.check(f'rm -rf "{target}"', c)[0]


def test_no_model_extensions_nothing_protected(tmp_path):
    c, proj = cfg(tmp_path, model_extensions=[])
    target = proj / "models" / "hero.stl"
    assert guard.check(f'rm "{target}"', c)[0]
    assert guard.check(f'mv "{target}" "{target}.bak"', c)[0]


def test_model_extensions_come_from_config(tmp_path):
    c, proj = cfg(tmp_path, model_extensions=["gcode"])
    assert not guard.check(f'rm "{proj / "models" / "part.gcode"}"', c)[0]
    assert guard.check(f'rm "{proj / "models" / "hero.stl"}"', c)[0]  # not in this project's list


def test_own_test_registry_uses_config_extensions(tmp_path):
    c, proj = cfg(tmp_path, model_extensions=["gcode"])
    target = proj / "models" / "own.gcode"
    (proj / "output" / "orchestrator" / "own-test-files.txt").write_text(str(target) + "\n", encoding="utf-8")
    assert guard.check(f'rm "{target}"', c)[0]


def test_plugin_default_has_no_model_extensions():
    assert PLUGIN_DEFAULTS["hooks.model_extensions"] == []


def test_protected_dir_blocks_model_even_if_name_looks_allowed(tmp_path):
    proj = tmp_path / "proj"
    (proj / ".claude").mkdir(parents=True)
    (proj / ".claude" / "orchestra.json").write_text(
        '{"hooks": {"protected_dirs": ["/store/originals"], "model_extensions": ["stl"]}}', encoding="utf-8")
    c = load(proj)
    ok, _ = guard.check('rm "/store/originals/output/hero.stl"', c)
    assert not ok


def test_plain_command_passes(tmp_path):
    c, _ = cfg(tmp_path)
    assert guard.check("ls -la", c) == (True, "")
