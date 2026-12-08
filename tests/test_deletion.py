"""Guard deletions (0.4.3: rules of delete_allowed.py and own_test_files.py).

Rules: a `remote:` line - exactly an ssh command `rm -rf <prefix><digits>` on the remote machine; a `*` mask - one folder name;
a line without a `/` at the end - exactly that folder, with `/` - strictly inside; the registry of own test files -
a plain deletion of an exact path, without folders, masks, `..`, moving or writing; forbidden roots are not accepted by the registry.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hooks" / "impl"))

from config import load  # noqa: E402
import deletion  # noqa: E402
import guard  # noqa: E402

EXTS = ["stl", "obj", "3mf"]  # the project lists its own protected extensions (the plugin default is empty)


def test_remote_legacy_rm_only_exact_shape():
    lines = ["remote: ci@10.0.0.10 2222 /tmp/cl"]
    ok = "ssh -p 2222 ci@10.0.0.10 'rm -rf /tmp/cl346 /tmp/cl346-target'"
    assert deletion.recursive_allowed(ok, lines)
    bad = [
        "ssh -p 2222 ci@10.0.0.10 'rm -rf /tmp/cl*'",
        "ssh -p 2222 ci@10.0.0.10 'rm -rf /tmp/cl346; ls'",
        "ssh -p 2222 ci@10.0.0.10 'rm -rf /tmp/clx'",
        "ssh -p 2222 ci@10.0.0.10 'rm -rf $HOME'",
        "ssh -p 2223 ci@10.0.0.10 'rm -rf /tmp/cl346'",
        "ssh -p 2222 ci@10.0.0.10 'rm -rf /etc'",
    ]
    for cmd in bad:
        assert not deletion.recursive_allowed(cmd, lines), cmd


def test_glob_root_matches_one_folder_name_only():
    lines = ["C:/path/to/my-project*/output/"]
    base = "C:/path/to/"
    assert deletion.recursive_allowed(f'rm -rf "{base}my-project-cl402b/output/orchestrator/x"', lines)
    assert not deletion.recursive_allowed(f'rm -rf "{base}other/output/x"', lines)
    assert not deletion.recursive_allowed(f'rm -rf "{base}my-project-cl402b/src/x"', lines)
    assert not deletion.recursive_allowed(f'rm -rf "{base}my-project-cl402b/a/output/x"', lines)


def test_root_without_slash_is_exact_folder_only():
    lines = ["C:/x/scratch"]
    assert deletion.recursive_allowed('rm -rf "C:/x/scratch"', lines)
    assert not deletion.recursive_allowed('rm -rf "C:/x/scratch/run1"', lines)


def test_own_test_registry_clean_delete_only():
    target = "C:/path/to/my-project/output/t/hero_test.stl"
    reg = [target, "D:/Originals/WEB/a.stl"]
    forbidden = ["D:/Originals", "E:/Originals"]
    assert deletion.own_test_allowed(f'rm "{target}"', target, reg, forbidden, EXTS)
    assert deletion.own_test_allowed(f'Remove-Item -LiteralPath "{target}"', target, reg, forbidden, EXTS)
    assert not deletion.own_test_allowed(f'rm -r "{target}"', target, reg, forbidden, EXTS)
    assert not deletion.own_test_allowed(f'Remove-Item -Recurse "{target}"', target, reg, forbidden, EXTS)
    assert not deletion.own_test_allowed(f'mv "{target}" "{target}.bak"', target, reg, forbidden, EXTS)
    assert not deletion.own_test_allowed(f'cp "{target}" x.stl', target, reg, forbidden, EXTS)
    assert not deletion.own_test_allowed(f'rm "{target}" > log.txt', target, reg, forbidden, EXTS)
    folder = "C:/path/to/my-project/output/t/"
    assert not deletion.own_test_allowed(f'rm "{folder}"', folder, reg, forbidden, EXTS)
    dots = "C:/x/../y/hero.stl"
    assert not deletion.own_test_allowed(f'rm "{dots}"', dots, [dots], forbidden, EXTS)
    user = "D:/Originals/WEB/a.stl"
    assert not deletion.own_test_allowed(f'rm "{user}"', user, reg, forbidden, EXTS)  # forbidden root
    assert not deletion.own_test_allowed(f'rm "{target}"', "C:/other/hero.stl", reg, forbidden, EXTS)  # not from the registry


def test_guard_uses_registry_from_config(tmp_path):
    proj = tmp_path / "proj"
    (proj / ".claude" / "hooks").mkdir(parents=True)
    (proj / ".claude" / "hooks" / "delete-allow.txt").write_text(str(proj / "scratch") + "/\n", encoding="utf-8")
    (proj / "output" / "orchestrator").mkdir(parents=True)
    target = proj / "models" / "own_test.stl"
    (proj / "output" / "orchestrator" / "own-test-files.txt").write_text(str(target) + "\n", encoding="utf-8")
    (proj / ".claude" / "orchestra.json").write_text('{"hooks": {"model_extensions": ["stl"]}}', encoding="utf-8")
    cfg = load(proj)
    assert guard.check(f'rm "{target}"', cfg)[0]
    assert not guard.check(f'rm -r "{target}"', cfg)[0]


def test_posix_absolute_paths_in_recursive_delete():
    # Linux/macOS: absolute POSIX paths are recognized (they were not: any recursive delete there was refused)
    lines = ["/home/u/proj/scratch/"]
    assert deletion.recursive_allowed('rm -rf "/home/u/proj/scratch/run1"', lines)
    assert deletion.recursive_allowed("rm -rf /home/u/proj/scratch/run1", lines)
    assert not deletion.recursive_allowed("rm -rf /home/u/proj/other/run1", lines)
    assert not deletion.recursive_allowed("rm -rf /home/u/proj/scratch/../other", lines)
    assert not deletion.recursive_allowed("rm -rf /", lines)
    assert not deletion.recursive_allowed("rm -rf ./home/u/proj/scratch/run1", lines)


def test_cmd_flags_are_not_paths():
    lines = ["C:/proj/scratch/"]
    assert deletion.recursive_allowed("rmdir /s /q C:\\proj\\scratch\\run1", lines)
    assert deletion.recursive_allowed("cmd /c rd /s /q C:/proj/scratch/run1", lines)


def test_posix_own_test_file_registry():
    reg = ["/home/u/proj/models/own.stl"]
    assert deletion.own_test_allowed('rm "/home/u/proj/models/own.stl"', "/home/u/proj/models/own.stl", reg, [], EXTS)
    assert not deletion.own_test_allowed('rm "/home/u/proj/models/x.stl"', "/home/u/proj/models/x.stl", reg, [], EXTS)


def test_empty_extensions_nothing_is_a_model_file():
    target = "C:/proj/models/own.stl"
    assert not deletion.own_test_allowed(f'rm "{target}"', target, [target], [])
    assert not deletion.own_test_allowed(f'rm "{target}"', target, [target], [], [])
    assert deletion.own_test_allowed(f'rm "{target}"', target, [target], [], ["stl"])
    assert deletion.own_test_allowed(f'rm "{target}"', target, [target], [], [".STL"])  # dot and case do not matter


def test_extensions_come_only_from_the_list():
    target = "C:/proj/models/part.gcode"
    assert not deletion.own_test_allowed(f'rm "{target}"', target, [target], [], EXTS)
    assert deletion.own_test_allowed(f'rm "{target}"', target, [target], [], ["gcode"])
    assert not hasattr(deletion, "MODEL_EXT")
