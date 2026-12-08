"""Guard: unbounded streams (/dev/zero, /dev/urandom, /dev/random, yes) are denied without a limiter (0.10.2)."""
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN / "hooks" / "impl"))

import guard  # noqa: E402


@pytest.mark.parametrize("cmd", [
    "tail -f /dev/zero | my-server --port 8080",
    "tail -f /dev/zero",
    "cat /dev/zero",
    "cat /dev/urandom > out.bin",
    "tac /dev/random",
    "yes | x",
    "yes",
    "cat /dev/zero | tr -d '\\0' | x",
    "tail -f /dev/zero | head -c 16 >/dev/null; tail -f /dev/random | x",
    "(tail -f /dev/zero | my-server.exe --port 8080)",
    'cat "/dev/zero" | x',
    "C:/Program Files/Git/usr/bin/tail.exe -f /dev/zero | x",
])
def test_unbounded_stream_is_denied(cmd):
    assert guard.endless_stream(cmd), cmd


@pytest.mark.parametrize("cmd", [
    "head -c 16 /dev/urandom",
    "head -c 16 /dev/zero | x",
    "dd if=/dev/zero of=x.bin bs=1M count=4",
    "tail -f /dev/zero | head -c 16 > x.bin",
    "yes | head -n 3",
    "sleep 86400 | x",
    "cat <<'EOF'\ntail -f /dev/zero\nEOF",
    "echo 'tail -f /dev/zero'",
    "echo '{\"c\": \"tail -f /dev/zero | x\"}' | python -c pass",
    "git log --oneline | head -5",
    "Get-Content -Wait app.log",
])
def test_bounded_or_text_is_allowed(cmd):
    assert not guard.endless_stream(cmd), cmd


def test_check_returns_reason_with_replacement():
    import config
    cfg = config.load(PLUGIN)
    ok, reason = guard.check("tail -f /dev/zero | x", cfg)
    assert not ok
    assert "head -c N" in reason and "sleep 86400" in reason
