"""Bilingual contracts: strings searched in foreign text are accepted in English and in the legacy Russian form."""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "hooks", "impl"))

import code_claim_evidence as cce  # noqa: E402
import config  # noqa: E402
import context_guard  # noqa: E402
import ladder  # noqa: E402
import secret_in_temp as sit  # noqa: E402
import start_work_scope as swc  # noqa: E402

IMPL = os.path.join(os.path.dirname(__file__), "..", "hooks", "impl")


def test_code_claim_label_english_and_russian():
    assert cce.offending_labels("(CONFIRMED - by the code, handler.py)")
    assert cce.offending_labels("(ПОДТВЕРЖДЕНО - по коду, handler.py)")


def test_code_claim_with_run_evidence_is_not_flagged():
    assert not cce.offending_labels("(CONFIRMED - by the code and a test run)")
    assert not cce.offending_labels("(ПОДТВЕРЖДЕНО - по коду и прогон теста)")


def test_context_guard_waiver_both_languages():
    assert context_guard.WAIVER_RE.search("same agent: one-line fix")
    assert context_guard.WAIVER_RE.search("тот же агент: правка одной строки")
    assert not context_guard.WAIVER_RE.search("same agent:")


def test_secret_in_temp_advice_both_languages():
    assert sit.needs_block("Save the file to Downloads/secret.txt.")
    assert sit.needs_block("Сохрани файл в Загрузки/secret.txt.")


def test_ladder_board_done_marker_both_languages():
    assert ladder.BOARD_DONE_RE.search("| 367 | agent abc | MERGED 1234abcd |")
    assert ladder.BOARD_DONE_RE.search("| 367 | agent abc | dropped |")
    assert ladder.BOARD_DONE_RE.search("| 367 | агент abc | ВЛИТО 1234abcd |")
    assert ladder.BOARD_DONE_RE.search("| 367 | агент abc | снят |")
    assert not ladder.BOARD_DONE_RE.search("| 367 | agent abc | running |")


def test_ladder_hook_word_in_tool_result_both_languages(tmp_path):
    rows = [
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "hook PreToolUse denied this tool"}]}},
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t2", "content": "хук заблокировал вызов"}]}},
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t3", "content": "plain output"}]}},
    ]
    path = tmp_path / "agent-x.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    assert ladder.parse_transcript(path)["hook_blocks"] == 2


def test_start_work_scope_triggers_both_languages():
    assert swc.START.search("давай приступим к работе")
    assert swc.START.search("за работу")
    assert swc.START.search("let's start")
    assert swc.START.search("let's get to work")
    assert swc.START.search("Start working on the fix")
    assert not swc.START.search("я приступил к тестам вчера")
    assert not swc.START.search("show the plan")


def test_evidence_labels_default_both_languages():
    labels = config.DEFAULTS["evidence.labels"]
    for label in ("ПОДТВЕРЖДЕНО", "ВЫВОД", "ПРЕДПОЛОЖЕНИЕ", "CONFIRMED", "INFERENCE", "ASSUMPTION"):
        assert label in labels


def test_env_bool_yes_and_da_both_true():
    assert config._from_env("hooks.clock", "yes", False) is True
    assert config._from_env("hooks.clock", "да", False) is True
    assert config._from_env("hooks.clock", "no", True) is False


# --- hooks of part b5 (fix_revert_check, self_learning, command_evidence, infra_question_docs_first, ...) ---

def _run_stop(hook, message, tmp_path):
    payload = {"hook_event_name": "Stop", "session_id": "bilingual-1", "stop_hook_active": False,
               "last_assistant_message": message}
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(tmp_path), CLAUDE_PLUGIN_DATA=str(tmp_path / "plugin-data"))
    out = subprocess.run([sys.executable, os.path.join(IMPL, hook)], input=json.dumps(payload).encode("utf-8"),
                         capture_output=True, env=env, timeout=60).stdout.decode("utf-8", "replace")
    return json.loads(out) if out.strip() else None


def test_fix_revert_trigger_both_languages():
    import fix_revert_check as frc
    assert frc.TRIGGER.search("Это не помогло, откатить")
    assert frc.TRIGGER.search("it didn't help, still broken")
    assert not frc.TRIGGER.search("thanks, it works")


def test_disk_space_sentence_both_languages():
    import disk_space_evidence as dse
    assert dse.space_sentences("The disk is full on the server.")
    assert dse.space_sentences("Диск заполнен на сервере.")
    assert not dse.space_sentences("Диск замерен df в 06:30: свободно 12 ГБ.")


def test_diagnostic_evidence_labels_both_languages(tmp_path):
    claim = "The crash happened because of the lock."
    assert _run_stop("diagnostic-evidence.py", claim, tmp_path)["decision"] == "block"
    assert _run_stop("diagnostic-evidence.py", "The crash happened because of the lock (ASSUMPTION).", tmp_path) is None
    assert _run_stop("diagnostic-evidence.py", "Упал сервер из-за блокировки (ПРЕДПОЛОЖЕНИЕ).", tmp_path) is None


def test_self_learning_mistake_both_languages():
    import self_learning as sl
    assert sl.MISTAKE.search("My bug: I forgot to check the path.")
    assert sl.MISTAKE.search("Мой баг: забыл проверить путь.")
    assert not sl.MISTAKE.search("The check passed on the first run.")


def test_self_learning_resume_block_both_languages(tmp_path):
    import self_learning as sl

    class Cfg:
        project_dir = tmp_path

        def path(self, key):
            return {"paths.task_registry": tmp_path / "README.md", "paths.tasks_dir": tmp_path / "tasks",
                    "paths.state_dir": tmp_path / "state"}[key]

        def get(self, key):
            return None

    (tmp_path / "tasks" / "t1").mkdir(parents=True)
    (tmp_path / "README.md").write_text("| 1 | [T](t1/README.md) | 2026-12-06 | in progress |\n", encoding="utf-8")
    checklist = tmp_path / "tasks" / "t1" / "CHECKLIST.md"
    checklist.write_text("# T\n\n## Where we stopped\nstep 2\n", encoding="utf-8")
    assert sl.stale_checklist(Cfg(), tmp_path) is None
    checklist.write_text("# T\n\n## Something else\n", encoding="utf-8")
    assert "has no resume block" in sl.stale_checklist(Cfg(), tmp_path)


def test_command_evidence_section_both_languages():
    import command_evidence as ce
    en = ("**Cross-check against two sources**\n- State: a live read of the box; the server log\n"
          "- Commands: the vendor manual; a dry run on the test rig\n")
    ru = ("**Проверка по двум источникам**\n- Состояние: живое чтение; журнал сервера\n"
          "- Команды: документация производителя; прогон на стенде\n")
    assert ce.evidence_problem(en) == ""
    assert ce.evidence_problem(ru) == ""
    assert "header is missing" in ce.evidence_problem("Run this now.")


def test_infra_question_fact_and_docs_search_both_languages():
    import infra_question_docs_first as iq
    assert iq.fact_questions("Which host is the router on 10.0.0.5?")
    assert iq.fact_questions("Какой хост у сервера 10.0.0.5?")
    assert iq.fact_questions("In the docs there is no record. Which host is it on 10.0.0.5?") == []
    assert iq.fact_questions("Install the agent on the server?") == []


def test_humanizer_prompt_topic_both_languages():
    import humanizer_guard as hg
    assert hg.PROMPT_TOPIC.search("напиши сообщение коллеге")
    assert hg.PROMPT_TOPIC.search("write a message to the team")
    assert not hg.PROMPT_TOPIC.search("what time is it")


def test_cold_reader_markers_both_languages():
    import cold_reader as cr
    assert any(c == "role from the correspondence" for c, _, _ in cr.scan("The owner decided to ship it.", "page"))
    assert any(c == "role from the correspondence" for c, _, _ in cr.scan("Как решил владелец, так и сделаем.", "page"))
    assert any(c == "evidence labels" for c, _, _ in cr.scan("Latency 31 ms (CONFIRMED).", "page"))
    assert any(c == "arguing with the unsaid" for c, _, _ in cr.scan("This is not a bug, but a feature.", "page"))
    assert any(c == "reference to an undefined item" for c, _, _ in cr.scan("See Option B for the details.", "page"))


# --- guard, shell writes, presence, clickup, copyable_block, migration_rule

import clickup  # noqa: E402
import copyable_block  # noqa: E402
import migration_rule  # noqa: E402
import presence  # noqa: E402


def test_presence_away_phrases_both_languages():
    assert presence.AWAY_RE.search("i'm going to sleep now")
    assert presence.AWAY_RE.search("good night, work until morning")
    assert presence.AWAY_RE.search("mode: no me")
    assert presence.AWAY_RE.search("я спать")
    assert presence.AWAY_RE.search("режим: нет меня")
    assert presence.BACK_RE.search("mode: i'm here")
    assert presence.BACK_RE.search("режим: я тут")


def test_clickup_done_words_both_languages():
    assert clickup.DONE.search("the task is done, log it in clickup")
    assert clickup.DONE.search("готово, занеси в клик")


def test_copyable_block_lead_in_both_languages():
    assert copyable_block.problem("Message for the team:\nHello there.")
    assert not copyable_block.problem("Message for the team:\n```markdown\nHello there.\n```")
    assert copyable_block.PROMPT_TOPIC.search("write a message to the team")
    assert copyable_block.PROMPT_TOPIC.search("подготовь текст для команды")


def test_migration_rule_both_languages():
    cfgd = {"rule_names": ["touched - ported"], "to_lang": "Rust", "from_lang": "Python"}
    assert migration_rule.is_waiver("porting deferred until the end of the pause", cfgd)
    assert migration_rule.is_waiver("do not port to Rust, we fix Python", cfgd)
    assert migration_rule.is_waiver("\"touched - ported\" does not apply here", cfgd)
    assert not migration_rule.is_waiver("do not lift the rule", cfgd)
    assert not migration_rule.is_waiver("must not do not port to Rust", cfgd)
    assert not migration_rule.is_waiver("keep it in python for the test only", cfgd)
