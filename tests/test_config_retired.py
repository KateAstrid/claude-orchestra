"""Voice keys were removed in 0.5.0: a stray tts in someone else's orchestra.json is a warning, not an error.
Other unknown keys are still an error."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hooks" / "impl"))

from config import ConfigError, load  # noqa: E402


def _proj(tmp_path, data):
    (tmp_path / ".claude").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".claude" / "orchestra.json").write_text(json.dumps(data), encoding="utf-8")
    return tmp_path


def test_tts_block_is_warning_not_error(tmp_path, capsys):
    proj = _proj(tmp_path, {"tts": {"enabled": True, "engine": "auto"}, "language": "ru"})
    cfg = load(proj)
    err = capsys.readouterr().err
    assert "unknown keys language" in err  # `language` is no longer a config key (0.10.17)
    assert "no longer supported" in err and "tts" in err


def test_tts_dotted_key_is_warning_too(tmp_path, capsys):
    proj = _proj(tmp_path, {"tts.port": 8799})
    load(proj)
    assert "tts.port" in capsys.readouterr().err


def test_other_unknown_key_is_warning_in_hooks(tmp_path, capsys):
    proj = _proj(tmp_path, {"nonsense": {"x": 1}})
    load(proj)  # 0.7.3: the hooks do not fail
    assert "nonsense.x" in capsys.readouterr().err


def test_other_unknown_key_is_error_in_strict_check(tmp_path):
    proj = _proj(tmp_path, {"nonsense": {"x": 1}})
    with pytest.raises(ConfigError):
        load(proj, strict=True)
