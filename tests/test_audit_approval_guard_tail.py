# LOCAL-OK: light plugin tests for the approval guard tail, vm.sh does not sync claude-orchestra
"""Guard false positives, protected settings written by interpreters and git, one-shot owner approval.

Every reported false positive is an allow test; each comes with a block test of the same shape on a real forbidden
command. The owner's approval is evidence from the transcript; it is spent by one command.
"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

IMPL = Path(__file__).resolve().parent.parent / "hooks" / "impl"
sys.path.insert(0, str(IMPL))

import config  # noqa: E402
import guard  # noqa: E402
import guard_decision  # noqa: E402

MODEL = "/data/models/probe_box.stl"
MARK = " # owner-approved"


def project(tmp_path):
    proj = tmp_path / "proj"
    (proj / ".claude").mkdir(parents=True)
    settings = {"hooks": {"model_extensions": ["stl", "obj"]}, "guard": {"owner_approved_bypass": True}}
    (proj / ".claude" / "orchestra.json").write_text(json.dumps(settings), encoding="utf-8")
    (proj / "output" / "orchestrator").mkdir(parents=True)
    return config.load(proj)


def journal(tmp_path, entries):
    """entries: (kind, text, minutes_ago[, uuid]); kind 'user' is the owner's real prompt."""
    now = datetime.now(timezone.utc)
    records = []
    for item in entries:
        kind, text, ago = item[0], item[1], item[2]
        stamp = (now - timedelta(minutes=ago)).isoformat()
        if kind == "user":
            rec = {"type": "user", "timestamp": stamp, "origin": {"kind": "human"}, "message": {"content": text}}
            if len(item) > 3:
                rec["uuid"] = item[3]
        else:
            rec = {"type": "assistant", "timestamp": stamp, "message": {"content": [{"type": "text", "text": text}]}}
        records.append(rec)
    path = tmp_path / "session.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", encoding="utf-8")
    return str(path)


def payload(cmd, transcript=None, mode="bypassPermissions"):
    return {"tool_name": "Bash", "tool_input": {"command": cmd}, "permission_mode": mode,
            "transcript_path": transcript}


# --- Н-8: ordinary commands that were refused (allow) and the same form with a real ban (block) ---------------------

ALLOW_8 = [
    'git commit -am "$(cat <<\'EOF\'\nfix the parser\nEOF\n)"',
    'git push origin "$BRANCH"',
    "git push -u origin $(git branch --show-current)",
    'git commit -m "$(cat <<\'EOF\'\nnote: git rebase --abort was blocked before\n'
    'rm -rf build is not needed any more\nEOF\n)"',
    'gh pr create --title t --body "$(cat <<\'EOF\'\nwhy: git rebase main was needed\nEOF\n)"',
    "cat <<'EOF'\ngit push --force is refused by the guard\nEOF",
    "cat .claude/orchestra.json > /tmp/o.json",
    "grep -n rm .claude/orchestra.json",
    "cp templates/orchestra.json.example /tmp/x.json",
    "git diff .claude/orchestra.json | tee /tmp/d.patch",
    'grep -n "| rm" hooks/run.sh',
    "ssh host uptime; pkill -f myserver",
    "git restore --staged .",
]

BLOCK_8 = [
    'git commit -a --no-verify -m "$(cat <<\'EOF\'\nx\nEOF\n)"',
    'git commit -am "$(cat <<\'EOF\'\nx\nEOF\n)" --no-verify',
    "git commit -a $FLAGS -m x",
    'git push --no-verify origin "$BRANCH"',
    "git push $FLAGS origin main",
    "printf '{}' > .claude/orchestra.json",
    'ssh host "pkill -f myserver"',
    'bash -c "rm -rf build"',
    "git restore . ",
]


@pytest.mark.parametrize("cmd", ALLOW_8)
def test_ordinary_command_is_allowed(tmp_path, cmd):
    assert guard.check(cmd, project(tmp_path), None, None) == (True, ""), cmd


@pytest.mark.parametrize("cmd", BLOCK_8)
def test_real_ban_of_the_same_form_is_blocked(tmp_path, cmd):
    assert guard.check(cmd, project(tmp_path), None, None)[0] is False, cmd


# --- Н-9: model_extensions with variables and masks ----------------------------------------------------------------

ALLOW_9 = [
    'echo hi > "$TMPD/out.txt"',
    'sed -i "s/a/b/" "$S/out.txt"',
    'rm "$TMPDIR/x.log"',
    "chmod +x scripts/*.sh",
    "rm build/*.o",
    'cp a.txt "$OUT/b.txt"',
    "tar czf /tmp/a.tgz src/*.py",
    'curl -sS -o out.json "https://example.com/api?x=1"',
    'cp a.txt "$S/fork/qt/out.txt"',
]

BLOCK_9 = [
    "rm build/*.stl",
    'cp a.txt "$OUT/b.stl"',
    "curl -o model.stl https://example.com/m",
    'echo x > "$S/model.obj"',
    "chmod +x models/*",
    'rm "$DIR/model"',
]


@pytest.mark.parametrize("cmd", ALLOW_9)
def test_temp_folder_write_with_model_extensions_is_allowed(tmp_path, cmd):
    assert guard.check(cmd, project(tmp_path), None, None) == (True, ""), cmd


@pytest.mark.parametrize("cmd", BLOCK_9)
def test_mask_or_variable_that_may_name_a_model_is_blocked(tmp_path, cmd):
    assert guard.check(cmd, project(tmp_path), None, None)[0] is False, cmd


# --- Н-7: protected settings written by an interpreter or by git ---------------------------------------------------

PROTECTED_BLOCK = [
    "python -c \"open('output/orchestrator/own-test-files.txt','a').write('x')\"",
    "python -c \"open('.claude/orchestra.json','w').write('{}')\"",
    "python - <<'EOF'\nfrom pathlib import Path\nPath('output/orchestrator/presence.json').write_text('{}')\nEOF",
    "git checkout HEAD~1 -- .claude/orchestra.json",
]


@pytest.mark.parametrize("cmd", PROTECTED_BLOCK)
def test_interpreter_or_git_write_to_protected_setting_is_blocked(tmp_path, cmd):
    assert guard.check(cmd, project(tmp_path), None, None)[0] is False, cmd


def test_reading_protected_setting_from_python_is_allowed(tmp_path):
    cmd = "python -c \"import json; print(json.load(open('.claude/orchestra.json')))\""
    assert guard.check(cmd, project(tmp_path), None, None) == (True, "")


# --- Б Н-2 п.3-5 and Н-16: the owner's yes ------------------------------------------------------------------------

def test_approval_word_deep_in_a_long_reply_is_no_yes(tmp_path):
    cfg = project(tmp_path)
    reply = "Я долго думал над этим вопросом и разбирал разные варианты, " * 2 + "ок, удали " + MODEL
    tr = journal(tmp_path, [("user", reply, 1)])
    assert guard.check("rm " + MODEL + MARK, cfg, None, payload("rm " + MODEL + MARK, tr))[0] is False


def test_long_reply_approves_only_the_paths_it_names(tmp_path):
    cfg = project(tmp_path)
    reply = "да, удаляй все лишние файлы из этой папки, как мы и обсуждали в прошлый раз, " * 3 + MODEL
    tr = journal(tmp_path, [("assistant", "Удалить " + MODEL + " ?", 2), ("user", reply, 1)])
    cmd = "rm " + MODEL + MARK
    assert guard.check(cmd, cfg, None, payload(cmd, tr)) == (True, "")


def test_long_reply_does_not_approve_a_path_only_the_question_named(tmp_path):
    cfg = project(tmp_path)
    reply = "ок, " + "продолжай работу по плану, это было согласовано заранее и без лишних вопросов, " * 4
    tr = journal(tmp_path, [("assistant", "Удалить " + MODEL + " ?", 2), ("user", reply, 1)])
    cmd = "rm " + MODEL + MARK
    assert guard.check(cmd, cfg, None, payload(cmd, tr))[0] is False


def test_one_yes_lifts_one_command_only(tmp_path):
    cfg = project(tmp_path)
    tr = journal(tmp_path, [("user", "да, удаляй " + MODEL, 1, "reply-1")])
    cmd = "rm " + MODEL + MARK
    assert guard.check(cmd, cfg, None, payload(cmd, tr)) == (True, "")
    assert guard.check(cmd, cfg, None, payload(cmd, tr))[0] is False


def test_yes_lifts_outside_bypass_as_an_ask(tmp_path):
    cfg = project(tmp_path)
    tr = journal(tmp_path, [("user", "да, удаляй " + MODEL, 1)])
    cmd = "rm " + MODEL + MARK
    ok, reason = guard.check(cmd, cfg, None, payload(cmd, tr, mode="default"))
    assert ok is True and reason.startswith(guard.ASK_PREFIX)


def test_owner_explicit_yes_deletes_the_named_path(tmp_path):
    cfg = project(tmp_path)
    tr = journal(tmp_path, [("assistant", "Удалить " + MODEL + " после тестов?", 2), ("user", "да", 1)])
    cmd = "rm " + MODEL + MARK
    assert guard.check(cmd, cfg, None, payload(cmd, tr)) == (True, "")


def test_bare_yes_does_not_lift_an_unnamed_command(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHESTRA_GUARD_OWNER_APPROVED_BYPASS", "true")
    tr = journal(tmp_path, [("assistant", "Продолжаю со следующей задачей?", 2), ("user", "ок", 1)])
    decision = guard_decision.verdict(payload("printenv" + MARK, tr), "reason")
    assert decision["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_command_named_in_the_question_is_lifted(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHESTRA_GUARD_OWNER_APPROVED_BYPASS", "true")
    tr = journal(tmp_path, [("assistant", "Запускаю printenv для проверки. Можно?", 2), ("user", "ок", 1)])
    assert guard_decision.verdict(payload("printenv" + MARK, tr), "reason") is None
