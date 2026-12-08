"""Version 0.7.3: settings do not break the hooks; cold_reader.extra_terms; command_evidence.check_text_blocks;
hooks.migration_rule is off by default; doctor shows settings errors."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
IMPL = PLUGIN / "hooks" / "impl"
sys.path.insert(0, str(IMPL))

import config  # noqa: E402
import cold_reader  # noqa: E402
import guard  # noqa: E402


def make_proj(tmp_path: Path, cfg_obj=None, raw_text=None) -> Path:
    proj = tmp_path / "proj"
    (proj / ".claude" / "hooks").mkdir(parents=True, exist_ok=True)
    (proj / "output" / "orchestrator").mkdir(parents=True, exist_ok=True)
    if raw_text is not None:
        (proj / ".claude" / "orchestra.json").write_text(raw_text, encoding="utf-8")
    elif cfg_obj is not None:
        (proj / ".claude" / "orchestra.json").write_text(json.dumps(cfg_obj), encoding="utf-8")
    return proj


def hook_env(proj: Path, extra=None) -> dict:
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(proj), CLAUDE_PLUGIN_DATA=str(proj.parent / "data"))
    for k in list(env):
        if k.startswith("ORCHESTRA_"):
            env.pop(k)
    env.update(extra or {})
    return env


BAD_CONFIGS = {
    "неизвестный ключ": {"zzz_unknown": 1},
    "неизвестная группа": {"zzz": {"a": {"b": True}}},
    "неверный тип": {"queue": {"slots": {"cpu_max_pct": "80"}}},
    "битый JSON": "{не json",
}


def _cfg_for(tmp_path, case):
    value = BAD_CONFIGS[case]
    if isinstance(value, str) and value.startswith("{не"):
        return make_proj(tmp_path, raw_text=value)
    return make_proj(tmp_path, value)


# --- 1. settings: a warning instead of a refusal -------------------------------------------------------------------------
@pytest.mark.parametrize("case", list(BAD_CONFIGS))
def test_bad_config_loads_with_defaults_and_one_warning(tmp_path, capsys, monkeypatch, case):
    monkeypatch.delenv("ORCHESTRA_QUEUE_SLOTS_CPU_MAX_PCT", raising=False)
    proj = _cfg_for(tmp_path, case)
    cfg = config.load(proj)
    assert cfg.get("queue.slots.cpu_max_pct") == 80
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "orchestra.json" in err


def test_warning_does_not_raise_on_cp1251_stderr(tmp_path, monkeypatch):
    # a stream that does not take Cyrillic (ascii): the warning is escaped, the load does not crash
    # (otherwise the guard would let the command through on an exception)
    import io
    proj = make_proj(tmp_path, {"zzz_unknown": 1})
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stderr", io.TextIOWrapper(raw, encoding="ascii", errors="strict", write_through=True))
    cfg = config.load(proj)
    sys.stderr.flush()
    assert cfg.get("queue.slots.cpu_max_pct") == 80
    assert b"zzz_unknown" in raw.getvalue()


def test_wrong_type_keeps_other_keys_from_file(tmp_path, monkeypatch):
    monkeypatch.delenv("ORCHESTRA_QUEUE_SLOTS_CPU_MAX_PCT", raising=False)
    proj = make_proj(tmp_path, {"queue": {"slots": {"cpu_max_pct": "x", "mem_max_pct": 55}}, "zzz": 1})
    cfg = config.load(proj)
    assert cfg.get("queue.slots.cpu_max_pct") == 80
    assert cfg.get("queue.slots.mem_max_pct") == 55


@pytest.mark.parametrize("case", list(BAD_CONFIGS))
def test_check_command_is_loud(tmp_path, case):
    proj = _cfg_for(tmp_path, case)
    done = subprocess.run([sys.executable, str(IMPL / "config.py"), "check"], capture_output=True,
                          env=hook_env(proj), timeout=30)
    assert done.returncode == 1, done.stderr


def test_check_ok_for_good_config(tmp_path):
    proj = make_proj(tmp_path, {"queue": {"slots": {"cpu_max_pct": 75}}})
    done = subprocess.run([sys.executable, str(IMPL / "config.py"), "check"], capture_output=True,
                          env=hook_env(proj), timeout=30)
    assert done.returncode == 0


def test_doctor_reports_config_errors(tmp_path):
    proj = make_proj(tmp_path, {"zzz_unknown": 1})
    env = hook_env(proj, {"CLAUDE_PLUGIN_ROOT": str(PLUGIN)})
    done = subprocess.run([sys.executable, str(IMPL / "doctor.py")], capture_output=True, env=env, timeout=30)
    assert done.returncode == 1
    assert "zzz_unknown" in done.stdout.decode("utf-8", "replace")
    hook = subprocess.run([sys.executable, str(IMPL / "doctor.py"), "--hook"], input=b"{}", capture_output=True,
                          env=env, timeout=30)
    assert hook.returncode == 0
    assert "orchestra.json" in hook.stdout.decode("utf-8", "replace")


# --- 1b. guard lets `git status` through, blocks `git reset --hard` on any bad setting -------------------
@pytest.mark.parametrize("case", list(BAD_CONFIGS))
def test_guard_module_still_blocks_reset_and_passes_status(tmp_path, case):
    proj = _cfg_for(tmp_path, case)
    cfg = config.load(proj)
    assert guard.check("git status", cfg) == (True, "")
    ok, reason = guard.check("git reset --hard HEAD~1", cfg)
    assert not ok and "destructive" in reason


@pytest.mark.parametrize("case", list(BAD_CONFIGS))
def test_guard_end_to_end_with_bad_config(tmp_path, case):
    proj = _cfg_for(tmp_path, case)
    env = hook_env(proj)

    def run(cmd):
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}}).encode("utf-8")
        return subprocess.run([sys.executable, str(IMPL / "guard.py")], input=payload, capture_output=True, env=env,
                              timeout=30)

    assert run("git status").returncode == 0
    blocked = run("git reset --hard HEAD~1")
    assert blocked.returncode == 2
    # the settings warning is above; the last stderr line is the block JSON (ASCII)
    reason = json.loads(blocked.stderr.decode("utf-8", "replace").strip().splitlines()[-1])["reason"]
    assert "destructive" in reason


def test_guard_block_json_is_ascii(tmp_path):
    proj = make_proj(tmp_path)
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "git reset --hard"}}).encode("utf-8")
    done = subprocess.run([sys.executable, str(IMPL / "guard.py")], input=payload, capture_output=True,
                          env=hook_env(proj), timeout=30)
    assert done.returncode == 2
    assert done.stderr.decode("ascii").strip()  # block JSON - ASCII, robust to the console encoding


# --- 2. cold_reader.extra_terms ----------------------------------------------------------------------------------------
TERM = {"pattern": "кнопк\\w* мертвец\\w*", "why": "метафора из переписки"}


def test_extra_term_flags_text(tmp_path, monkeypatch):
    proj = make_proj(tmp_path, {"cold_reader": {"extra_terms": [TERM]}})
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(proj))
    found = cold_reader.scan("В отчёте про кнопки мертвецов ничего нет.", "page")
    assert any(cat == "word from the correspondence" and why == "метафора из переписки" for cat, why, _ in found)


def test_extra_term_absent_means_no_finding(tmp_path, monkeypatch):
    proj = make_proj(tmp_path, {})
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(proj))
    found = cold_reader.scan("В отчёте про кнопки мертвецов ничего нет.", "page")
    assert not any(cat == "word from the correspondence" for cat, _, _ in found)


def test_extra_term_validation(tmp_path):
    proj = make_proj(tmp_path, {"cold_reader": {"extra_terms": [{"pattern": "("}]}})
    with pytest.raises(config.ConfigError, match="regular expression"):
        config.load(proj, strict=True)
    assert config.load(proj).get("cold_reader.extra_terms") == []
    proj2 = make_proj(tmp_path / "b", {"cold_reader": {"extra_terms": ["строка"]}})
    with pytest.raises(config.ConfigError):
        config.load(proj2, strict=True)


# --- 3. migration_rule: off by default -----------------------------------------------------------------------------
# (scenarios with the hook enabled and ASCII output - tests/test_migration_rule_hook.py)
def test_migration_rule_default_is_off():
    assert config.DEFAULTS["hooks.migration_rule"] is False


# --- 4. command_evidence.check_text_blocks -----------------------------------------------------------------------------
TEXT_REPLY = "Итог.\n```text\nsudo systemctl restart nginx\n```\n"


def _stop(proj, reply):
    payload = json.dumps({"hook_event_name": "Stop", "session_id": "s073", "last_assistant_message": reply})
    return subprocess.run([sys.executable, str(IMPL / "command_evidence.py")], input=payload.encode("utf-8"),
                          capture_output=True, env=hook_env(proj), timeout=60)


@pytest.mark.parametrize("flag, blocks", [(True, True), (False, False)])
def test_text_block_command_checked_only_with_flag(tmp_path, flag, blocks):
    proj = make_proj(tmp_path, {"hooks": {"command_evidence": True},
                                "command_evidence": {"check_text_blocks": flag}})
    done = _stop(proj, TEXT_REPLY)
    assert done.returncode == 0
    if blocks:
        assert json.loads(done.stdout.decode("ascii"))["decision"] == "block"
    else:
        assert done.stdout == b""


def test_text_block_without_command_never_blocks(tmp_path):
    proj = make_proj(tmp_path, {"hooks": {"command_evidence": True},
                                "command_evidence": {"check_text_blocks": True}})
    done = _stop(proj, "Итог.\n```text\nпросто текст без команд\n```\n")
    assert done.returncode == 0 and done.stdout == b""


def test_default_config_keys():
    assert config.DEFAULTS["command_evidence.check_text_blocks"] is False
    assert config.DEFAULTS["cold_reader.extra_terms"] == []


# --- template ---------------------------------------------------------------------------------------------------------------
def test_template_is_strictly_valid(tmp_path):
    tpl = PLUGIN / "templates" / "orchestra.json.example"
    proj = make_proj(tmp_path, json.loads(tpl.read_text(encoding="utf-8")))
    cfg = config.load(proj, strict=True)
    assert cfg.get("hooks.migration_rule") is False
    assert cfg.get("command_evidence.check_text_blocks") is False
    assert cfg.get("cold_reader.extra_terms") == []
