"""Skipping git hooks (--no-verify, commit -n) is blocked; mentions in text, dry-run flags and `--` stay allowed."""
import json
import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN / "hooks" / "impl"))

from config import load  # noqa: E402
import guard  # noqa: E402

BLOCKED = [
    "git commit --no-verify -m x",
    "git commit -m x --no-verify",
    "git commit -m 'a b' --no-verify",
    "git push --no-verify origin main",
    "git merge --no-verify topic",
    "git am --no-verify p.patch",
    "git cherry-pick --no-verify abc",
    "git revert --no-verify abc",
    "git commit -n -m x",
    "git commit -nm x",
    "git commit -anm x",
    "git commit -m x -n",
    "git commit --no-post-rewrite -m x",
    "git add a && git commit --no-verify -m x",
    "git add a; git commit -n -m x",
    "git -C repo commit --no-verify -m x",
    "git -c user.name=x commit -n -m y",
    "git -C repo -c a=b commit -am x -n",
    'cd r && git commit -m "msg" --no-verify',
    "git commit -m x --no-verify <<EOF\nbody\nEOF",
    "cat <<EOF | git commit -n -F -\nbody\nEOF",
]
ALLOWED = [
    "git commit -m 'do not use --no-verify here'",
    'git commit -m "docs: ban --no-verify and -n"',
    "echo 'git commit --no-verify'",
    "grep -rn -- --no-verify docs",
    "grep --no-verify file",
    "git clean -n",
    "git add -n .",
    "git push -n origin main",
    "git push --dry-run origin main",
    "git merge -n topic",
    "git commit -m x -- --no-verify",
    "git commit -m x",
    "git commit -am x",
    "git commit -uno -m x",
    "git commit -mn",
    "git commit -F msg.txt",
    "git log --no-verify-foo",
    "git commit -m \"$(cat <<'EOF'\nmsg mentions --no-verify and commit -n\nEOF\n)\"",
    "git commit -F - <<'EOF'\nmention --no-verify\nEOF",
]


def cfg(tmp_path: Path):
    proj = tmp_path / "proj"
    (proj / ".claude").mkdir(parents=True)
    (proj / "output" / "orchestrator").mkdir(parents=True)
    (proj / ".claude" / "orchestra.json").write_text(json.dumps({}), encoding="utf-8")
    return load(proj)


def test_hook_skip_blocked(tmp_path):
    c = cfg(tmp_path)
    for cmd in BLOCKED:
        ok, reason = guard.check(cmd, c)
        assert not ok and "skipping git hooks" in reason, cmd


def test_hook_skip_mentions_allowed(tmp_path):
    c = cfg(tmp_path)
    for cmd in ALLOWED:
        assert guard.check(cmd, c) == (True, ""), cmd
