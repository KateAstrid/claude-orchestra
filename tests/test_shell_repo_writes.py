"""guard.shell_repo_writes (0.7.4): a write from shell into tracked git files - deny, off by default."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

IMPL = Path(__file__).resolve().parents[1] / "hooks" / "impl"
sys.path.insert(0, str(IMPL))

import config  # noqa: E402
import guard  # noqa: E402
import shell_repo_writes as srw  # noqa: E402


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    """A one-off git repository with a tracked file, an untracked file and an output/ folder."""
    proj = tmp_path / "proj"
    proj.mkdir()
    git(proj, "init", "-q")
    git(proj, "config", "user.email", "t@example.invalid")
    git(proj, "config", "user.name", "t")
    (proj / "tracked.md").write_text("a\n", encoding="utf-8")
    (proj / "notes.txt").write_text("b\n", encoding="utf-8")
    git(proj, "add", "tracked.md", "notes.txt")
    git(proj, "commit", "-q", "-m", "init")
    (proj / "new.md").write_text("new\n", encoding="utf-8")
    (proj / "output").mkdir()
    (proj / "output" / "run.log").write_text("x", encoding="utf-8")
    (proj / ".claude").mkdir()
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(tmp_path / "data"))
    return proj


def cfg_for(proj: Path, enabled: bool):
    (proj / ".claude").mkdir(exist_ok=True)
    (proj / ".claude" / "orchestra.json").write_text(
        json.dumps({"guard": {"shell_repo_writes": enabled}}), encoding="utf-8")
    return config.load(proj)


def verdict(proj: Path, cmd: str, enabled: bool = True):
    ok, reason = guard.check(cmd, cfg_for(proj, enabled), str(proj))
    return ok, reason


BLOCKED = [
    "sed -i 's/a/b/' tracked.md",
    "sed -i.bak 's/a/b/' tracked.md",
    "perl -pi -e 's/a/b/' tracked.md",
    "echo hi > tracked.md",
    "echo hi >> tracked.md",
    "echo hi >| tracked.md",
    "echo hi | tee tracked.md",
    "echo hi | tee -a notes.txt",
    "cat <<'EOF' > tracked.md\ntext\nEOF",
    "python -c \"open('tracked.md','w').write('x')\"",
    "python3 - <<'EOF'\nfrom pathlib import Path\nPath('tracked.md').write_text('x')\nEOF",
    "Set-Content -Path tracked.md -Value x",
    "Set-Content -Encoding utf8 tracked.md -Value x",
    "Set-Content tracked.md 'x'",
    "Add-Content -Path notes.txt -Value x",
    "Out-File tracked.md",
    "echo hi > ./tracked.md",
]

ALLOWED = [
    "sed -n 1p tracked.md",
    "cat tracked.md",
    "grep -n a tracked.md 2>&1",
    "git diff > /dev/null",
    "git show HEAD:tracked.md > /dev/null 2>&1",
    "cat tracked.md 2>&1 | head -3",
    "echo hi > new.md",
    "echo hi > output/run.log",
    "echo hi | tee output/run.log",
    "sed -i 's/a/b/' new.md",
    "python -c \"print(open('tracked.md').read())\"",
    "Get-Content tracked.md | Select-String a",
    "Set-Content -Path new.md -Value x",
    "echo done",
]


@pytest.mark.parametrize("cmd", BLOCKED)
def test_write_to_tracked_is_denied_when_enabled(repo, cmd):
    ok, reason = verdict(repo, cmd)
    assert not ok, cmd
    assert "Edit/Write" in reason and "tracked" in reason


@pytest.mark.parametrize("cmd", ALLOWED)
def test_reads_and_untracked_writes_pass_when_enabled(repo, cmd):
    ok, reason = verdict(repo, cmd)
    assert ok, (cmd, reason)


def test_disabled_by_default_lets_write_through(repo):
    assert verdict(repo, "sed -i 's/a/b/' tracked.md", enabled=False)[0]
    assert config.DEFAULTS["guard.shell_repo_writes"] is False


def test_defaults_exempt_output_and_tmp():
    assert config.DEFAULTS["guard.shell_repo_writes_exempt"] == ["output", "{tmp}"]


def test_tmp_and_dev_null_exempt(repo, tmp_path):
    target = tmp_path / "scratch.txt"
    tracked_in_tmp = str(target).replace("\\", "/")
    assert verdict(repo, f"echo hi > '{tracked_in_tmp}'")[0]
    assert verdict(repo, "echo hi > /dev/null")[0]
    assert verdict(repo, "echo hi > NUL")[0]


def test_tracked_file_in_exempt_dir_passes(repo):
    subprocess.run(["git", "-C", str(repo), "add", "-f", "output/run.log"], check=True, capture_output=True)
    assert verdict(repo, "echo hi > output/run.log")[0]


def test_file_outside_git_passes(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(tmp_path / "data"))
    proj = tmp_path / "plain"
    proj.mkdir()
    (proj / "x.md").write_text("a", encoding="utf-8")
    assert verdict(proj, "sed -i 's/a/b/' x.md")[0]


def test_reason_names_file_and_how(repo):
    ok, reason = verdict(repo, "echo hi > tracked.md")
    assert not ok
    assert "tracked.md" in reason and "redirect" in reason
    assert "Edit/Write" in reason and "guard.shell_repo_writes_exempt" in reason


def test_powershell_path_extraction():
    tokens = srw.tokenize("Set-Content -Encoding utf8 f.md -Value x")
    assert [w for w, _ in srw.command_targets(tokens)] == ["f.md"]
    tokens = srw.tokenize("Out-File -FilePath 'a b.md' -Append")
    assert [w for w, _ in srw.command_targets(tokens)] == ["a b.md"]


def test_heredoc_body_written_as_data_is_not_python_write(repo):
    # a heredoc body that is only saved to a file is not executed: nothing is written to tracked.md
    cmd = "cat > helper.py <<'EOF'\nopen('tracked.md', 'w').write('x')\nEOF"
    assert verdict(repo, cmd)[0]


def test_python_read_then_write_reports_the_written_path():
    found = srw.python_targets("python -c \"Path('a.md').read_text(); Path('b.md').write_text('x')\"", "")
    assert [w for w, _ in found] == ["b.md"]


# --- 0.7.5: cd with a variable, VAR=literal expansion, template exemptions

def cfg_exempt(proj: Path, exempt: list[str]):
    (proj / ".claude").mkdir(exist_ok=True)
    (proj / ".claude" / "orchestra.json").write_text(
        json.dumps({"guard": {"shell_repo_writes": True, "shell_repo_writes_exempt": exempt}}), encoding="utf-8")
    return config.load(proj)


@pytest.fixture()
def scratch(tmp_path):
    """A temporary clone outside the repository (like the executor agent's): it is not a git repository."""
    clone = tmp_path / "scratchpad" / "clone"
    (clone / "server").mkdir(parents=True)
    (clone / "app_core.py").write_text("x\n", encoding="utf-8")
    return tmp_path / "scratchpad"


def test_cd_with_variable_to_scratch_clone_passes(repo, scratch):
    # sample 1 from a report of the working session: the relative target goes into the clone, not the session's repository.
    # The session's repository has a tracked server/broken.mjs - before 0.7.5 this gave a false deny.
    (repo / "server").mkdir()
    (repo / "server" / "broken.mjs").write_text("ok\n", encoding="utf-8")
    git(repo, "add", "server/broken.mjs")
    git(repo, "commit", "-q", "-m", "server")
    s = scratch.as_posix() + "/clone"
    cmd = f"S=\"{s}\"; cd \"$S\" && echo 'syntax error here(' > server/broken.mjs"
    assert verdict(repo, cmd)[0]


def test_cd_with_variable_and_git_show_to_scratch_passes(repo, scratch):
    # sample 2: SP is expanded, the target app_core.py is in the mut folder of the clone
    sp = scratch.as_posix()
    cmd = f"SP=\"{sp}\"; cd \"$SP/mut\" && git show HEAD:app_core.py > app_core.py"
    assert verdict(repo, cmd)[0]


def test_cd_with_variable_keeps_absolute_repo_write_blocked(repo, scratch):
    # control: after a cd with a variable, an absolute target in the repository is still blocked
    s = scratch.as_posix() + "/clone"
    target = (repo / "tracked.md").as_posix()
    ok, reason = verdict(repo, f"S=\"{s}\"; cd \"$S\" && sed -i 's/a/b/' {target}")
    assert not ok and "tracked.md" in reason


def test_unknown_cd_skips_relative_targets_until_literal_cd(repo):
    # the variable is not set by this command: the folder is unknown, the relative target is not checked
    assert verdict(repo, "cd \"$NOPE\" && echo hi > tracked.md")[0]
    # the next cd with a literal path into the repository makes the relative targets checked again
    ok, _ = verdict(repo, f"cd \"$NOPE\" && cd '{repo.as_posix()}' && echo hi > tracked.md")
    assert not ok


def test_cd_with_percent_makes_folder_unknown(repo):
    assert verdict(repo, "cd %SCRATCH% && echo hi > tracked.md")[0]


def test_variable_expansion_in_redirect_target(repo, scratch):
    # a variable set earlier in the command is expanded in the redirect target too
    tracked = repo.as_posix() + "/tracked.md"
    ok, _ = verdict(repo, f"T=\"{tracked}\"; echo hi > \"$T\"")
    assert not ok


def test_powershell_variable_assignment_and_set_location(repo, scratch):
    s = scratch.as_posix() + "/clone"
    ok, _ = verdict(repo, f"$S = \"{s}\"; Set-Location $S; Set-Content -Path server/x.mjs -Value x")
    assert ok


def test_glob_exempt_pattern_covers_folder_contents(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(tmp_path / "data"))
    proj = tmp_path / "proj"
    (proj / ".claude" / "errors").mkdir(parents=True)
    git(proj, "init", "-q")
    git(proj, "config", "user.email", "t@example.invalid")
    git(proj, "config", "user.name", "t")
    (proj / ".claude" / "errors" / "README.md").write_text("a\n", encoding="utf-8")
    (proj / "notes.md").write_text("b\n", encoding="utf-8")
    git(proj, "add", ".")
    git(proj, "commit", "-q", "-m", "init")
    cfg = cfg_exempt(proj, ["*/.claude/errors", "**/.claude/errors/**"])
    ok, _ = guard.check("sed -i 's/a/b/' .claude/errors/README.md", cfg, str(proj))
    assert ok
    ok, reason = guard.check("sed -i 's/b/c/' notes.md", cfg, str(proj))
    assert not ok and "notes.md" in reason


def test_prefix_exempt_still_works(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(tmp_path / "data"))
    proj = tmp_path / "proj"
    (proj / "output").mkdir(parents=True)
    git(proj, "init", "-q")
    git(proj, "config", "user.email", "t@example.invalid")
    git(proj, "config", "user.name", "t")
    (proj / "output" / "run.log").write_text("a\n", encoding="utf-8")
    git(proj, "add", "-f", ".")
    git(proj, "commit", "-q", "-m", "init")
    cfg = cfg_exempt(proj, ["output"])
    assert guard.check("echo hi > output/run.log", cfg, str(proj))[0]
