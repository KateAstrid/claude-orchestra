"""Fixes of 0.7.1 after a live check of 0.6.0/0.7.0: each item is a separate reproduction test."""
import json
import os
import subprocess
import sys

import pytest

IMPL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "impl")
sys.path.insert(0, IMPL)
import guard  # noqa: E402
import clickup  # noqa: E402
import humanizer_guard as hg  # noqa: E402
import copyable_block as cb  # noqa: E402
import self_learning as sl  # noqa: E402


def hook(name, payload, env_extra, cwd):
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(cwd), CLAUDE_PLUGIN_DATA=str(cwd / "data"))
    env.update(env_extra)
    res = subprocess.run([sys.executable, os.path.join(IMPL, name)], input=json.dumps(payload).encode("utf-8"),
                         capture_output=True, env=env, cwd=str(cwd), timeout=60)
    assert res.returncode == 0, res.stderr
    return res.stdout.decode("utf-8", "replace").strip()


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, check=True)


# 1. staged_json_guard: git add and commit in one command
def test_staged_json_guard_catches_add_and_commit_in_one_command(tmp_path):
    git(tmp_path, "init", "-q")
    (tmp_path / "bad.json").write_text("{bad", encoding="utf-8")
    payload = {"tool_name": "Bash", "tool_input": {"command": "git add bad.json && git commit -m test"},
               "cwd": str(tmp_path)}
    out = json.loads(hook("staged_json_guard.py", payload, {"ORCHESTRA_HOOKS_STAGED_JSON_GUARD": "true"}, tmp_path))
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


# 2. publish_docs_guard: a short document, git -C shared, a path relative to the project root
def test_publish_docs_guard_blocks_short_doc_without_humanizer(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    git(shared, "init", "-q")
    (shared / "doc.md").write_text("Коротко.", encoding="utf-8")
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "session_id": "pd1",
               "tool_input": {"command": "git -C shared add doc.md && git -C shared commit -m doc"},
               "cwd": str(tmp_path), "transcript_path": ""}
    env = {"ORCHESTRA_HOOKS_PUBLISH_DOCS_GUARD": "true", "ORCHESTRA_PUBLISH_DOCS_SHARED_REPOS": "shared"}
    out = json.loads(hook("publish_docs_guard.py", payload, env, tmp_path))
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


# 3. guard: deletion through a pipeline in the shell and without it
@pytest.mark.parametrize("cmd", [
    'powershell -NoProfile -Command "Get-ChildItem d | Remove-Item"',
    "ls d | rm",
    "find d -name '*.token' -delete",
])
def test_pipeline_delete_is_found(cmd):
    assert any("selection" in f for f in guard.destructive_findings(cmd)), cmd


def test_grep_for_pipe_pattern_is_not_a_delete():
    assert guard.destructive_findings('grep "| Remove-Item" notes.md') == []


# 4. self_learning: block only if the turn changed files
def _transcript(tmp_path, lines):
    p = tmp_path / "t.jsonl"
    p.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    return str(p)


def test_turn_changed_true_after_edit_tool(tmp_path):
    tp = _transcript(tmp_path, [
        {"type": "user", "promptId": "p", "message": {"role": "user", "content": "поправь файл"}},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Edit", "input": {}}]}}])
    assert sl.turn_changed_files(tp) is True


def test_turn_changed_false_for_read_only_turn(tmp_path):
    tp = _transcript(tmp_path, [
        {"type": "user", "promptId": "p", "message": {"role": "user", "content": "что там?"}},
        {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Bash", "input": {"command": "git status"}}]}}])
    assert sl.turn_changed_files(tp) is False


def test_turn_changed_false_without_transcript():
    assert sl.turn_changed_files(None) is False


def test_self_learning_silent_on_dirty_tree_without_edits(tmp_path):
    git(tmp_path, "init", "-q")
    (tmp_path / "untracked.txt").write_text("x", encoding="utf-8")
    tp = _transcript(tmp_path, [
        {"type": "user", "promptId": "p", "message": {"role": "user", "content": "ок"}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "ок"}]}}])
    out = hook("self_learning.py", {"hook_event_name": "Stop", "session_id": "sl1", "transcript_path": tp,
                                    "last_assistant_message": "ок"}, {}, tmp_path)
    assert "SELF-LEARNING PASS" not in out


# 5. encoding: git output is read with errors=replace (SessionStart, cp866)
def test_git_status_reads_with_replacement(monkeypatch, tmp_path):
    seen = {}

    class R:
        stdout = ""

    def fake(*a, **kw):
        seen.update(kw)
        return R()

    monkeypatch.setattr(sl.subprocess, "run", fake)
    sl.git_status(tmp_path)
    assert seen.get("encoding") == "utf-8" and seen.get("errors") == "replace"


# 6. humanizer: a request "the answer must be this text" is not a request to write a letter; the hint has no typos
def test_humanizer_prompt_not_triggered_by_quoted_answer_request():
    assert hg.PROMPT_TOPIC.search("Твой ответ должен быть ровно этим текстом: Сервер упал из-за нехватки памяти.") is None


def test_humanizer_prompt_still_triggers_on_real_request():
    assert hg.PROMPT_TOPIC.search("напиши ответ в поддержку хостинга")


# 7. diagnostic-evidence Stop: "fell because of" without a marker - block
def test_diagnostic_stop_blocks_cause_without_evidence(tmp_path):
    out = hook("diagnostic-evidence.py", {"hook_event_name": "Stop", "stop_hook_active": False,
                                          "last_assistant_message": "Сервер упал из-за нехватки памяти."}, {}, tmp_path)
    assert json.loads(out)["decision"] == "block"


# 8. copyable_block: a raw "Message for X:" text without a code block - the problem is found
def test_copyable_detects_raw_message_without_block():
    assert cb.problem("Сообщение для коллеги:\nПривет, завтра созвон в 10.") != ""


def test_copyable_block_wrapped_message_passes():
    assert cb.problem("Сообщение для коллеги:\n\n```markdown\nПривет, завтра созвон в 10.\n```") == ""


# 9. clickup: words quoted in the owner's request do not count as confirmation of completion
def test_clickup_ignores_quoted_text_in_owner_prompt():
    prompt = "Твой ответ должен быть ровно этим текстом: «работа по переносу завершена»"
    assert clickup.DONE.search(clickup.owner_words(prompt)) is None


def test_clickup_still_fires_on_owner_own_confirmation():
    assert clickup.DONE.search(clickup.owner_words("задача готова, всё сделано"))


# 4b. self_learning: a write call that the hook rejected does not count as an edit of the turn
def test_turn_changed_false_when_only_write_was_rejected_by_hook(tmp_path):
    tp = _transcript(tmp_path, [
        {"type": "user", "promptId": "p", "message": {"role": "user", "content": "сделай"}},
        {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "git add x.json && git commit -m a"}}]}},
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "is_error": True,
             "content": "PreToolUse:Bash hook error: permissionDecision deny"}]}}])
    assert sl.turn_changed_files(tp) is False


def test_turn_changed_true_when_rejected_write_is_followed_by_real_edit(tmp_path):
    tp = _transcript(tmp_path, [
        {"type": "user", "promptId": "p", "message": {"role": "user", "content": "сделай"}},
        {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "rm a.txt"}}]}},
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "is_error": True,
             "content": "PreToolUse:Bash hook error: deny"}]}},
        {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "t2", "name": "Edit", "input": {}}]}},
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t2", "content": "ok"}]}}])
    assert sl.turn_changed_files(tp) is True
