"""core.hooksPath override is blocked by the guard (a way around git hooks); reads stay allowed."""
import json
import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN / "hooks" / "impl"))

from config import load  # noqa: E402
import guard  # noqa: E402

BLOCKED = [
    "git -c core.hooksPath=/dev/null commit -m x",
    "git -c core.hookspath= commit -m x",
    "git -c CORE.HOOKSPATH=nowhere commit -m x",
    'git -c "core.hooksPath=x" commit -m x',
    "git -C repo -c core.hooksPath=x commit",
    "git --config-env=core.hooksPath=MYVAR commit",
    "git config core.hooksPath /tmp/none",
    "git config --local core.hooksPath /tmp/none",
    "git config --global Core.HooksPath x",
    "git config --worktree core.hooksPath x",
    'git config core.hooksPath ""',
    "git config --unset core.hooksPath",
    "git config --local --unset-all core.hookspath",
    "GIT_CONFIG_PARAMETERS=\"'core.hooksPath=/x'\" git commit -m x",
    "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.hooksPath GIT_CONFIG_VALUE_0=/x git commit -m x",
    "export GIT_CONFIG_KEY_0=core.hookspath; git commit -m x",
    "$env:GIT_CONFIG_PARAMETERS = \"'core.hooksPath=x'\"; git commit -m x",
    "git add a && git config core.hooksPath x && git commit -m x",
]
ALLOWED = [
    "git config --get core.hooksPath",
    "git config --get-all core.hookspath",
    "git config core.hooksPath",
    "git config --local core.hooksPath",
    "git config --show-origin --get core.hooksPath",
    "git config --list",
    "git config user.name x",
    "git -c user.name=x commit -m y",
    "git commit -m 'fix(guard): block core.hooksPath override'",
]


def cfg(tmp_path: Path):
    proj = tmp_path / "proj"
    (proj / ".claude").mkdir(parents=True)
    (proj / "output" / "orchestrator").mkdir(parents=True)
    (proj / ".claude" / "orchestra.json").write_text(json.dumps({}), encoding="utf-8")
    return load(proj)


def test_hookspath_override_blocked(tmp_path):
    c = cfg(tmp_path)
    for cmd in BLOCKED:
        ok, reason = guard.check(cmd, c)
        assert not ok and "hooksPath" in reason, cmd


def test_hookspath_read_allowed(tmp_path):
    c = cfg(tmp_path)
    for cmd in ALLOWED:
        assert guard.check(cmd, c) == (True, ""), cmd
