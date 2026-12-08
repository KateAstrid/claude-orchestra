# LOCAL-OK: лёгкие тесты плагина, vm.sh не синхронизирует claude-orchestra
"""scripts/limitwake.py: off by default, and it reads and wakes only the sessions of its own project."""
import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN / "scripts"))
sys.path.insert(0, str(PLUGIN / "hooks" / "impl"))

import config  # noqa: E402
import limitwake  # noqa: E402


def test_limitwake_is_off_by_default(tmp_path):
    assert config.load(tmp_path).get("limitwake.enabled") is False


def test_main_does_nothing_while_disabled(monkeypatch):
    monkeypatch.setattr(limitwake, "ENABLED", False)
    monkeypatch.setattr(limitwake, "stuck_sessions", lambda now: (_ for _ in ()).throw(AssertionError("read")))
    assert limitwake.main() == 0


def test_only_this_projects_session_logs_are_read(tmp_path, monkeypatch):
    own = tmp_path / limitwake.PROJECT_FOLDER
    other = tmp_path / "d--Other-project"
    for folder in (own, other):
        folder.mkdir()
        (folder / "a1.jsonl").write_text("{}\n", encoding="utf-8")
    seen = []
    monkeypatch.setattr(limitwake, "PROJECTS", tmp_path)
    monkeypatch.setattr(limitwake, "session_names", lambda: {"a1": "Session one", "b2": "x"})
    monkeypatch.setattr(limitwake, "recent", lambda path, now: True)

    def hit(path):
        seen.append(path)
        return None

    monkeypatch.setattr(limitwake, "limit_hit", hit)
    assert limitwake.stuck_sessions(0.0) == []
    assert seen == [own / "a1.jsonl"]


def test_project_folder_matches_claude_code_naming():
    assert limitwake.PROJECT_FOLDER == limitwake.re.sub(r"[^A-Za-z0-9]", "-", str(limitwake._CFG.project_dir)).lower()
    assert limitwake.re.sub(r"[^A-Za-z0-9]", "-", r"C:\Users\me\my-project").lower() == "c--users-me-my-project"
