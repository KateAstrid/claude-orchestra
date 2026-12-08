"""Print one GitHub Actions error annotation per failed pytest testcase.

Reads a junit xml written by `pytest --junitxml=...` and prints lines of the form
`::error file=<file>,line=<n>::<test>: <first line of the error>`.
Annotations are readable without a token through the check-run API.
"""

import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def escape(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def find_def_line(file: str, name: str) -> str:
    """Line of `def <name>(` in the test file; 1 when the file or the function is not found."""
    base = name.split("[", 1)[0]
    try:
        lines = Path(file).read_text(encoding="utf-8").splitlines()
    except OSError:
        return "1"
    for number, text in enumerate(lines, start=1):
        if text.lstrip().startswith(f"def {base}("):
            return str(number)
    return "1"


def main(argv: list[str]) -> int:
    path = Path(argv[1] if len(argv) > 1 else "junit-tests.xml")
    if not path.exists():
        print(f"::error::{path} not written; pytest did not finish")
        return 0
    root = ET.parse(path).getroot()
    for case in root.iter("testcase"):
        failed = [child for child in case if child.tag in ("failure", "error")]
        if not failed:
            continue
        node = failed[0]
        module = case.get("classname", "").split(".")
        file = case.get("file") or "/".join(module) + ".py"
        name = case.get("name", "?")
        line = case.get("line") or find_def_line(file, name)
        lines = (node.get("message") or node.text or "").strip().splitlines()
        first = lines[0] if lines else node.tag
        print(f"::error file={file},line={line}::{escape(name)}: {escape(first)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
