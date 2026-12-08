"""Presence hook: mass-run programs and commands come from the settings, the default is empty."""
import json
import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN / "hooks" / "impl"))

import config  # noqa: E402
import presence  # noqa: E402


def test_defaults_empty():
    assert config.DEFAULTS["presence.mass_programs"] == []
    assert config.DEFAULTS["presence.mass_commands"] == []
    assert config.DEFAULTS["presence.small_plan_script"] == ""
    assert presence.build_mass_re([], []) is None


def test_no_settings_no_mass_pass():
    assert presence.MASS_RE is None
    assert presence.long_command("mytool batch --all") == ""


def test_programs_from_settings():
    rx = presence.build_mass_re(["my-tool", "other.app"], [])
    assert rx.search("my-tool run all")
    assert rx.search("cd x && ./my-tool.exe run all")
    assert rx.search("other.app go")
    assert not rx.search("grep my-tool README.md")      # a mention, not a run
    assert not rx.search("my-tool")                      # no argument
    assert not rx.search("otherXapp go")                 # the dot is literal


def test_commands_from_settings_and_bad_pattern():
    rx = presence.build_mass_re([], [r"tidy\.py\s+\S", "(unclosed"])
    assert rx.search("python tidy.py plan.json")
    assert not rx.search("python other.py plan.json")


def test_long_command_with_settings(monkeypatch):
    monkeypatch.setattr(presence, "MASS_RE", presence.build_mass_re(["my-tool"], []))
    assert presence.long_command("my-tool run all") == "mass pass"
    assert presence.long_command("my-tool run --only a") == ""
    assert presence.long_command("my-tool status") == ""


def test_small_plan(tmp_path):
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps([1, 2, 3]), encoding="utf-8")
    assert presence.small_plan(f'tidy.py "{plan}"', "tidy.py", 20)
    assert not presence.small_plan(f'tidy.py "{plan}"', "tidy.py", 2)       # big plan
    assert not presence.small_plan(f'tidy.py "{plan}"', "", 20)              # no script in the settings
    assert not presence.small_plan("tidy.py nofile.json", "tidy.py", 20)     # unreadable file
