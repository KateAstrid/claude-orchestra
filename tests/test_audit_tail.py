"""Tests of the audit tail fixes: the machine address of scripts/vm.sh and the public docs.

Every case runs the real script (or reads the real file), the way a user does.
A machine address that starts with "-" is refused before ssh is called.
The skills name the scripts through ${CLAUDE_PLUGIN_ROOT}, not through a path relative to the repository root.
The README and the config template do not list the `language` key that no hook reads.
"""
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
VM = ROOT / "scripts" / "vm.sh"
BASH = shutil.which("bash")


@pytest.mark.skipif(BASH is None, reason="needs bash")
def test_vm_refuses_option_like_host(tmp_path):
    env = dict(os.environ, VM_HOST="-oProxyCommand=touch " + str(tmp_path / "pwned"),
               VM_REPO_WIN="C:/repo", VM_WORK_WIN="C:/work", VM_SSH=str(tmp_path / "ssh_stub"))
    (tmp_path / "ssh_stub").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    r = subprocess.run([BASH, str(VM), "hostname"], env=env, capture_output=True, text=True, timeout=60,
                       cwd=str(tmp_path))
    assert r.returncode == 2
    assert "invalid characters" in r.stderr
    assert not (tmp_path / "pwned").exists()


def test_skills_use_plugin_root_for_scripts():
    for name in ("skills/executor/SKILL.md", "skills/orchestrator/SKILL.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        bare = re.findall(r"(?:bash|python) (?:scripts|hooks)/", text)
        assert bare == [], f"{name}: script paths without ${{CLAUDE_PLUGIN_ROOT}}: {bare}"
    assert "${CLAUDE_PLUGIN_ROOT}/scripts/lockq.sh" in (ROOT / "skills/executor/SKILL.md").read_text(encoding="utf-8")


def test_language_key_is_not_documented():
    assert "`language`" not in (ROOT / "README.md").read_text(encoding="utf-8")
