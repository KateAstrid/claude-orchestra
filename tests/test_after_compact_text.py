"""after_compact.py: the text for the user has no private project path (the ladder rules are named neutrally)."""
import importlib.util
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
AFTER = PLUGIN / "hooks" / "impl" / "after_compact.py"


class _Cfg:
    def get(self, key, default=None):
        return default


def _module():
    spec = importlib.util.spec_from_file_location("after_compact_under_test", AFTER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_ladder_text_has_no_private_project_path():
    text = _module().ladder_block(_Cfg())
    assert "docs/rules" not in text
    assert "model-ladder.md" not in text


def test_hook_source_has_no_private_project_path():
    assert "docs/rules/model-ladder.md" not in AFTER.read_text(encoding="utf-8")
