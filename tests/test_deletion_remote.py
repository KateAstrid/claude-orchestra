"""Deletion on remote machines (0.4.4): a line `remote: <user[,user2]>@<host>[:port] <prefix>`.
Exactly one command is allowed inside ssh: rm -rf (Linux), rmdir /s /q or Remove-Item -Recurse -Force (Windows,
including through powershell -Command). The path starts with the prefix, a `*` mask works as it does locally; no variables,
stars, `..` or chains. The legacy form (`remote: user@host port prefix`) is kept."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hooks" / "impl"))

import deletion  # noqa: E402

WIN_LINES = [
    "remote: bot,corp\\admin02@10.0.0.75 C:/work/bench*",
    "remote: bot,corp\\admin02@10.0.0.75 W:/work/bench*",
]
BOT = "bot@10.0.0.75"
ADM = "corp\\admin02@10.0.0.75"


def ok(cmd, lines=WIN_LINES):
    return deletion.recursive_allowed(cmd, lines)


def test_windows_cmd_and_powershell_inside_mask_pass():
    assert ok(f'ssh {BOT} "rmdir /s /q C:/work/bench1"')
    assert ok(f'ssh {BOT} "Remove-Item -Recurse -Force C:\\work\\bench1"')
    assert ok(f"ssh {ADM} 'powershell -Command \"Remove-Item -Recurse -Force W:/work/bench2\"'")
    assert ok(f'ssh {ADM} "rmdir /s /q W:/work/bench-run/sub"')  # inside a folder whose name starts with bench


def test_refuses_whole_work_users_and_other_hosts():
    assert not ok(f'ssh {BOT} "rmdir /s /q C:/work"')
    assert not ok(f'ssh {BOT} "rmdir /s /q C:/Users"')
    assert not ok(f'ssh {BOT} "Remove-Item -Recurse -Force C:/work/other"')
    assert not ok(f'ssh other@10.0.0.75 "rmdir /s /q C:/work/bench1"')
    assert not ok(f'ssh bot@10.0.0.99 "rmdir /s /q C:/work/bench1"')


def test_refuses_chains_variables_stars_and_dotdot():
    assert not ok(f'ssh {BOT} "rmdir /s /q C:/work/bench1 && del x"')
    assert not ok(f'ssh {BOT} "rmdir /s /q C:/work/bench1; del x"')
    assert not ok(f'ssh {BOT} "rmdir /s /q C:/work/bench*"')
    assert not ok(f'ssh {BOT} "rmdir /s /q %TEMP%"')
    assert not ok(f'ssh {BOT} "rmdir /s /q C:/work/bench1/../../Users"')


def test_linux_host_new_form_and_legacy_kept():
    lines = ["remote: ci@10.0.0.5 /tmp/t*", "remote: ci@10.0.0.10 2222 /tmp/cl"]
    assert ok("ssh ci@10.0.0.5 'rm -rf /tmp/t1'", lines)
    assert not ok("ssh ci@10.0.0.5 'rm -rf /tmp'", lines)
    assert ok("ssh -p 2222 ci@10.0.0.10 'rm -rf /tmp/cl346 /tmp/cl346-target'", lines)
    assert not ok("ssh -p 2222 ci@10.0.0.10 'rm -rf /tmp/cl*'", lines)
