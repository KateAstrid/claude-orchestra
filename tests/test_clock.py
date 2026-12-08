"""Tests for hooks/impl/clock.py (python -m pytest -q tests/test_clock.py)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta, timezone

HOOK = os.path.join(os.path.dirname(__file__), "..", "hooks", "impl", "clock.py")
sys.path.insert(0, os.path.dirname(HOOK))
import clock  # noqa: E402


def run(payload: dict, project: str) -> str:
    env = dict(os.environ, CLAUDE_PROJECT_DIR=project, CLAUDE_PLUGIN_DATA=os.path.join(project, "data"))
    res = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True,
                         text=True, encoding="utf-8", env=env, timeout=30)
    assert res.returncode == 0, res.stderr
    return res.stdout


class ClockTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def test_prompt_always_gets_the_time(self):
        for _ in range(2):
            out = json.loads(run({"hook_event_name": "UserPromptSubmit", "session_id": "s1"}, self.dir))
            ctx = out["hookSpecificOutput"]["additionalContext"]
            self.assertIn("[clock]", ctx)
            self.assertIn("UTC", ctx)

    def test_tool_use_is_throttled(self):
        first = run({"hook_event_name": "PostToolUse", "session_id": "s2"}, self.dir)
        second = run({"hook_event_name": "PostToolUse", "session_id": "s2"}, self.dir)
        self.assertTrue(first)
        self.assertEqual(second, "")

    def test_subagent_and_other_events_are_silent(self):
        self.assertEqual(run({"hook_event_name": "PostToolUse", "session_id": "s3", "agent_id": "a"}, self.dir), "")
        self.assertEqual(run({"hook_event_name": "Stop", "session_id": "s3"}, self.dir), "")

    def test_bad_input_never_fails(self):
        env = dict(os.environ, CLAUDE_PROJECT_DIR=self.dir, CLAUDE_PLUGIN_DATA=self.dir)
        res = subprocess.run([sys.executable, HOOK], input="not json", capture_output=True, text=True, env=env)
        self.assertEqual(res.returncode, 0)


class OffsetTest(unittest.TestCase):
    def test_parse_offset(self):
        self.assertIsNone(clock.parse_offset(""))
        self.assertIsNone(clock.parse_offset("junk"))
        self.assertEqual(clock.parse_offset("+4").utcoffset(None), timedelta(hours=4))
        self.assertEqual(clock.parse_offset("-5:30").utcoffset(None), timedelta(hours=-5, minutes=-30))

    def test_line_with_city_and_offset(self):
        from datetime import datetime
        now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
        text = clock.line(now, clock.parse_offset("+1"), "Berlin")
        self.assertIn("Berlin 13:00 (UTC+01:00)", text)
        self.assertIn("UTC 12:00", text)

    def test_line_local_without_city(self):
        from datetime import datetime
        text = clock.line(datetime(2026, 1, 1, tzinfo=timezone.utc), None, "")
        self.assertIn("local", text)


if __name__ == "__main__":
    unittest.main()
