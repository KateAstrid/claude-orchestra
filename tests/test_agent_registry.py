# LOCAL-OK: light plugin tests, vm.sh does not sync claude-orchestra
"""agent_registry.py: the agent deletes only the model files it created; the owner's yes works with quoted paths.

Covered: a file created by Write (type create) and a file from a server answer are recorded and a plain rm of them
passes; an overwrite, a source file that was never recorded, and a shell write to the registry do not; an added line
in the registry is refused for the model, a removed line is not a question; the record is pruned when the file is
gone; the owner's short "yes, delete" names a path that is quoted or written with the other slash.
"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

IMPL = Path(__file__).resolve().parent.parent / "hooks" / "impl"
sys.path.insert(0, str(IMPL))

import agent_registry  # noqa: E402
import class_start_guard  # noqa: E402
import config  # noqa: E402
import guard  # noqa: E402

MARK = " # owner-approved"


def project(tmp_path):
    proj = tmp_path / "proj"
    (proj / ".claude").mkdir(parents=True)
    settings = {"hooks": {"model_extensions": ["stl"]}, "guard": {"owner_approved_bypass": True}}
    (proj / ".claude" / "orchestra.json").write_text(json.dumps(settings), encoding="utf-8")
    (proj / "output" / "orchestrator").mkdir(parents=True)
    return config.load(proj), proj


def model(tmp_path, name="probe_box.stl"):
    folder = tmp_path / "models" / "upload"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(b"solid probe\nendsolid probe\n")
    return path


def fwd(path):
    return str(path).replace("\\", "/")


def session(tmp_path, entries):
    """entries: (kind, text, minutes_ago); a `user` entry is the owner's real prompt."""
    now = datetime.now(timezone.utc)
    lines = []
    for kind, text, ago in entries:
        stamp = (now - timedelta(minutes=ago)).isoformat()
        if kind == "user":
            rec = {"type": "user", "timestamp": stamp, "origin": {"kind": "human"}, "message": {"content": text}}
        else:
            rec = {"type": kind, "timestamp": stamp, "message": {"content": [{"type": "text", "text": text}]}}
        lines.append(json.dumps(rec, ensure_ascii=False))
    path = tmp_path / "session.jsonl"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


def post_write(path, kind="create"):
    return {"tool_name": "Write", "tool_input": {"file_path": str(path)}, "tool_response": {"type": kind}}


def post_bash(cmd, stdout):
    return {"tool_name": "Bash", "tool_input": {"command": cmd}, "tool_response": {"stdout": stdout}}


def bash_pre(cmd, transcript=None):
    data = {"tool_name": "Bash", "tool_input": {"command": cmd}, "permission_mode": "bypassPermissions"}
    if transcript:
        data["transcript_path"] = transcript
    return data


def shell_allowed(cfg, cmd, transcript=None):
    return guard.check(cmd, cfg, None, bash_pre(cmd, transcript))[0]


# --- Write and the server answer are recorded; a plain rm of them needs no question ----------------------------

def test_file_created_by_write_is_recorded_and_plain_rm_passes(tmp_path):
    cfg, _ = project(tmp_path)
    path = model(tmp_path)
    assert agent_registry.handle(post_write(path), cfg) == [str(path)]
    assert shell_allowed(cfg, f'rm -f "{fwd(path)}"') is True


def test_overwrite_of_an_existing_file_is_not_recorded(tmp_path):
    cfg, _ = project(tmp_path)
    path = model(tmp_path, "source.stl")
    assert agent_registry.handle(post_write(path, kind="update"), cfg) == []
    assert shell_allowed(cfg, f'rm -f "{fwd(path)}"') is False


def test_server_answer_with_saved_path_is_recorded(tmp_path):
    cfg, _ = project(tmp_path)
    path = model(tmp_path, "job_result.stl")
    answer = json.dumps({"job id": "96be6f4a98da", "saved": str(path)})
    cmd = "curl -s -X POST http://127.0.0.1:8790/api/jobs -F file=@x.stl"
    assert agent_registry.handle(post_bash(cmd, answer), cfg) == [str(path)]
    assert shell_allowed(cfg, f'rm -f "{fwd(path)}"') is True


def test_server_path_with_windows_backslashes_is_decoded(tmp_path):
    cfg, _ = project(tmp_path)
    path = model(tmp_path, "win_style.stl")
    answer = json.dumps({"path": str(path)})  # json.dumps doubles the backslashes, as the real answer does
    assert agent_registry.server_paths(answer) == [str(path)]


def test_answer_without_api_call_is_not_recorded(tmp_path):
    cfg, _ = project(tmp_path)
    path = model(tmp_path, "echoed.stl")
    answer = json.dumps({"saved": str(path)})
    assert agent_registry.handle(post_bash(f"echo {path}", answer), cfg) == []


def test_extension_outside_model_list_is_not_recorded(tmp_path):
    cfg, _ = project(tmp_path)
    path = tmp_path / "notes.txt"
    path.write_text("x", encoding="utf-8")
    assert agent_registry.handle(post_write(path), cfg) == []


# --- what the registry does not cover stays read-only --------------------------------------------------------------

def test_source_file_never_recorded_is_refused(tmp_path):
    cfg, _ = project(tmp_path)
    source = model(tmp_path, "incoming_source.stl")  # a file of the owner: nothing recorded it
    assert shell_allowed(cfg, f'rm -f "{fwd(source)}"') is False


def test_source_file_refused_even_with_marker_when_owner_named_other_path(tmp_path):
    cfg, _ = project(tmp_path)
    source = model(tmp_path, "incoming_source.stl")
    tr = session(tmp_path, [("assistant", "Delete D:/models/probe.stl?", 2),
                            ("user", "yes, delete D:/models/probe.stl", 1)])
    assert shell_allowed(cfg, f'rm -f "{fwd(source)}"{MARK}', tr) is False


def test_registry_file_cannot_be_written_from_shell(tmp_path):
    cfg, proj = project(tmp_path)
    registry = proj / "output" / "orchestrator" / "agent-created.jsonl"
    cmd = f'echo "{{}}" >> "{fwd(registry)}"'
    assert shell_allowed(cfg, cmd) is False


def test_registry_is_a_protected_name_for_the_guard():
    assert guard.PROTECTED_FILE.search("output/orchestrator/agent-created.jsonl")
    assert class_start_guard.is_protected("D:/proj/output/orchestrator/agent-created.jsonl")


# --- editing the registry: an added line is refused, a removed one is allowed --------------------------------------

def _edit_payload(path, old, new):
    return {"tool_name": "Edit", "tool_input": {"file_path": str(path), "old_string": old, "new_string": new},
            "permission_mode": "default"}


def test_added_line_in_registry_is_not_allowed_for_the_model(tmp_path):
    _, proj = project(tmp_path)
    registry = proj / "output" / "orchestrator" / "agent-created.jsonl"
    registry.write_text('{"path": "D:/models/a.stl"}\n', encoding="utf-8")
    data = _edit_payload(registry, '{"path": "D:/models/a.stl"}\n', '{"path": "D:/models/a.stl"}\n{"path": "D:/x.stl"}\n')
    assert class_start_guard.registry_edit_approved(data) is False


def test_removed_line_from_registry_is_allowed_without_a_question(tmp_path):
    _, proj = project(tmp_path)
    registry = proj / "output" / "orchestrator" / "agent-created.jsonl"
    registry.write_text('{"path": "D:/models/a.stl"}\n{"path": "D:/models/b.stl"}\n', encoding="utf-8")
    data = _edit_payload(registry, '{"path": "D:/models/a.stl"}\n', "")
    assert class_start_guard.registry_edit_approved(data) is True


def test_pruning_drops_entries_whose_file_is_gone(tmp_path):
    cfg, _ = project(tmp_path)
    path = model(tmp_path, "gone_soon.stl")
    agent_registry.handle(post_write(path), cfg)
    path.unlink()
    agent_registry.handle(post_bash("rm -f x", ""), cfg)
    assert agent_registry.read_paths(cfg) == []


# --- the owner's yes: quoted paths, the other slash, the case of the drive ----------------------------------------

P = r"D:\models\Archive\2026\probe_box.stl"


@pytest.mark.parametrize("reply", [
    f"да удали {P}",
    f"> Удалить {P}?\n\nда удали",
    f"«{P}»\n\nда удали",
    f"> Файл не удалён: {P}\n\nда удали",
    f"да удали {P.replace(chr(92), '/')}",
    f"да удали {P.replace('G:', 'g:')}",
])
def test_yes_with_the_path_named_or_quoted_lifts_the_marker_once(tmp_path, reply):
    cfg, _ = project(tmp_path)
    tr = session(tmp_path, [("assistant", f"Удалить {P}?", 2), ("user", reply, 1)])
    assert shell_allowed(cfg, f"rm -f '{P}'{MARK}", tr) is True


def test_yes_naming_another_path_does_not_lift_the_marker(tmp_path):
    cfg, _ = project(tmp_path)
    tr = session(tmp_path, [("user", "да удали D:/models/probe.stl", 1)])
    assert shell_allowed(cfg, f"rm -f 'G:/models/other.stl'{MARK}", tr) is False
