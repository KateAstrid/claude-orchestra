#!/usr/bin/env python
"""CI check of the public tree. Run from the repository root.

Cyrillic in tracked files is allowed only in the files listed in scripts/public_cyrillic_allow.txt
(one glob per line, `#` comments). Private strings are not listed here: a public tree must not contain them in any
form; the owner's word list lives outside the repository (hooks/impl/public_push.py).

Exit code 1 and one line per finding on stdout.
"""
from __future__ import annotations

import fnmatch
import re
import subprocess
import sys
from pathlib import Path

CYRILLIC = re.compile("[" + chr(0x0400) + "-" + chr(0x04FF) + "]")
ALLOW_FILE = Path("scripts") / "public_cyrillic_allow.txt"
SELF = "scripts/public_tree_check.py"


def tracked() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], capture_output=True, check=True).stdout
    return [p for p in out.decode("utf-8", "replace").split("\0") if p]


def allowed_globs() -> list[str]:
    lines = ALLOW_FILE.read_text(encoding="utf-8").splitlines()
    return [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")]


def main() -> int:
    globs = allowed_globs()
    findings: list[str] = []
    for path in tracked():
        if path == SELF:
            continue
        data = Path(path).read_bytes()
        if b"\0" in data[:4096]:
            continue
        text = data.decode("utf-8", "replace")
        for n, line in enumerate(text.splitlines(), 1):
            if CYRILLIC.search(line) and not any(fnmatch.fnmatch(path, g) for g in globs):
                findings.append(f"{path}:{n}: Cyrillic outside {ALLOW_FILE.as_posix()}")
    for f in findings:
        print(f)
    print(f"public tree check: {len(findings)} finding(s)")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
