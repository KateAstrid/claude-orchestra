"""Tests for the pack 2 hooks (0.7.0): copyable_block, disk_space_evidence, clickup, skill_advisor, transcript."""
import json
import os
import sys

import pytest

IMPL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "impl")
sys.path.insert(0, IMPL)
import copyable_block as cb  # noqa: E402
import disk_space_evidence as ds  # noqa: E402
import clickup  # noqa: E402
import skill_advisor  # noqa: E402
import transcript  # noqa: E402


def test_copyable_quote_run_is_flagged():
    text = "Вот ответ:\n> строка 1\n> строка 2\n> строка 3\n"
    assert "quote" in cb.problem(text)


def test_copyable_lead_in_without_block_is_flagged():
    assert cb.problem("Сообщение для коллеги:\nПривет, посмотри, пожалуйста.") != ""


def test_copyable_lead_in_with_block_passes():
    text = "Сообщение для коллеги:\n\n```markdown\nПривет, посмотри.\n```\n"
    assert cb.problem(text) == ""


def test_disk_claim_without_measurement_is_a_sentence():
    assert ds.space_sentences("На диске C: свободно 5 ГБ, место заканчивается.")
    assert ds.space_sentences("Замер 16:32: на C: свободно 18 ГБ.") == []


def test_disk_turn_measurement_detected():
    lines = [json.dumps({"type": "user", "message": {"content": "проверь диск"}}),
             json.dumps({"type": "assistant", "message": {"content": [
                 {"type": "tool_use", "name": "Bash", "input": {"command": "Get-Volume C"}}]}})]
    assert ds.turn_measured(lines) is True


def test_clickup_milestone_detects_push_and_skips_listed_folder():
    assert clickup.milestone_of(["git push origin main"], []) == "git push"
    assert clickup.milestone_of(["git -C private push"], ["private"]) is None
    assert clickup.milestone_of(["git status"], []) is None


def test_clickup_done_words():
    assert clickup.DONE.search("готово, всё сделано")
    assert not clickup.DONE.search("какая погода завтра")


def test_skill_advisor_prompt_rule_fires():
    rules = {"xlsx": {"skill": "/anthropic-skills:xlsx", "why": "таблицы", "prompt": ["xlsx"]}}
    found = skill_advisor.candidates("UserPromptSubmit", {"prompt": "почини xlsx файл"}, rules, {})
    assert [rid for rid, _, _ in found] == ["xlsx"]


def test_skill_advisor_code_edits_threshold():
    rules = {"simplify": {"skill": "/simplify", "why": "почистить", "code_edits": 2}}
    st = {"edits": 1}
    data = {"tool_name": "Edit", "tool_input": {"file_path": "a.py"}}
    assert skill_advisor.candidates("PostToolUse", data, rules, st) != []  # second code edit reaches the threshold


def test_transcript_prompt_boundary():
    assert transcript.is_prompt_boundary({"type": "user", "message": {"content": "привет"}})
    assert not transcript.is_prompt_boundary({"type": "user", "isMeta": True, "message": {"content": "x"}})
    assert not transcript.is_prompt_boundary({"type": "assistant", "message": {"content": "x"}})


@pytest.mark.parametrize("mod", ["copyable_block", "disk_space_evidence", "clickup_offer", "clickup_milestone",
                                 "skill_advisor", "publish_docs_guard"])
def test_opt_in_hooks_default_off(mod):
    import config
    assert config.DEFAULTS[f"hooks.{mod}"] is False
