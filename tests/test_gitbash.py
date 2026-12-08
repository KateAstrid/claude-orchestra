"""Choice of bash for the scripts on Windows (scripts/gitbash.py). The choice is a pure function, checked on every OS."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import gitbash  # noqa: E402

WSL_BASH = r"C:\Windows\System32\bash.exe"
STORE_BASH = r"C:\Users\someone\AppData\Local\Microsoft\WindowsApps\bash.exe"


def test_env_var_wins_when_file_exists(tmp_path: Path):
    bash = tmp_path / "bash.exe"
    bash.write_text("", encoding="utf-8")
    assert gitbash.find_windows_bash(str(bash), WSL_BASH, None) == str(bash)


def test_missing_env_file_falls_through_to_git_bash_next_to_git(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(gitbash, "GIT_BASH_CANDIDATES", ())
    git_bin = tmp_path / "Git" / "bin"
    git_bin.mkdir(parents=True)
    (git_bin / "bash.exe").write_text("", encoding="utf-8")
    git = tmp_path / "Git" / "cmd" / "git.exe"
    got = gitbash.find_windows_bash(str(tmp_path / "absent.exe"), WSL_BASH, str(git))
    assert got == os.path.normpath(str(git_bin / "bash.exe"))


@pytest.mark.parametrize("which_bash", [WSL_BASH, STORE_BASH])
def test_wsl_and_store_bash_on_path_are_skipped(tmp_path: Path, monkeypatch, which_bash: str):
    monkeypatch.setattr(gitbash, "GIT_BASH_CANDIDATES", ())
    candidate = tmp_path / "bash.exe"
    candidate.write_text("", encoding="utf-8")
    monkeypatch.setattr(gitbash, "GIT_BASH_CANDIDATES", (str(candidate),))
    assert gitbash.find_windows_bash("", which_bash, None) == str(candidate)


def test_git_bash_on_path_is_used(monkeypatch):
    monkeypatch.setattr(gitbash, "GIT_BASH_CANDIDATES", ())
    git_bash = r"C:\Program Files\Git\usr\bin\bash.exe"
    assert gitbash.find_windows_bash("", git_bash, None) == git_bash


def test_nothing_found_raises_clear_error(monkeypatch):
    monkeypatch.setattr(gitbash, "GIT_BASH_CANDIDATES", ())
    with pytest.raises(gitbash.BashNotFound, match="Git for Windows"):
        gitbash.find_windows_bash("", WSL_BASH, None)


@pytest.mark.skipif(os.name == "nt", reason="off Windows the plain bash is used")
def test_plain_bash_off_windows():
    assert gitbash.find_bash() == "bash"
