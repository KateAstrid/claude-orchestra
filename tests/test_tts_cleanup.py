"""Cleanup on the move to 0.5.0 (hooks/impl/tts_cleanup.py): only the job and the firewall rule named
"orchestra-kit TTS speaker" are removed, once (marker), Windows only. Commands are replaced, the system is not touched."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hooks" / "impl"))

import tts_cleanup  # noqa: E402

NAME = "orchestra-kit TTS speaker"


class Rec:
    def __init__(self, rc_map=None):
        self.calls = []
        self.rc_map = rc_map or {}

    def __call__(self, args):
        self.calls.append(args)
        return self.rc_map.get(tuple(args[:3]), 0)


def test_removes_only_named_task_and_rule(tmp_path):
    run = Rec()
    done = tts_cleanup.cleanup(run=run, data=tmp_path, is_windows=True)
    assert ["schtasks", "/Query", "/TN", NAME] in run.calls
    assert ["schtasks", "/Delete", "/TN", NAME, "/F"] in run.calls
    assert ["netsh", "advfirewall", "firewall", "delete", "rule", f"name={NAME}"] in run.calls
    assert done == ["task removed", "firewall rule removed"]
    for args in run.calls:  # nothing else
        assert NAME in " ".join(args)


def test_runs_once_with_marker(tmp_path):
    tts_cleanup.cleanup(run=Rec(), data=tmp_path, is_windows=True)
    run = Rec()
    assert tts_cleanup.cleanup(run=run, data=tmp_path, is_windows=True) == []
    assert run.calls == []


def test_nothing_on_other_systems(tmp_path):
    run = Rec()
    assert tts_cleanup.cleanup(run=run, data=tmp_path, is_windows=False) == []
    assert run.calls == []


def test_absent_task_and_rule_are_not_errors(tmp_path):
    run = Rec({("schtasks", "/Query", "/TN"): 1, ("netsh", "advfirewall", "firewall"): 1})
    done = tts_cleanup.cleanup(run=run, data=tmp_path, is_windows=True)
    assert done == []
    assert (tmp_path / tts_cleanup.MARK_NAME).exists()
