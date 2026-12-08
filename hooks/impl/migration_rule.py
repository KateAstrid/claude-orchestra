#!/usr/bin/env python
"""Migration rule reminder: bans waiving a "migrate what you touch" rule in a task given to an executor.

Some projects keep a rule such as "a piece of old code that a task touches is migrated to the new stack in the same
task" (the old stack may only be left for a planned mass migration). A common failure: the orchestrator cancels the
rule inside a task text ("migration deferred", "rule lifted") and picks a workaround that changes visible behavior.

Hook: PreToolUse for the Agent tool (field `prompt`) and the SendMessage tool (field `message`). It fires only in the
orchestrator's session: a subagent's hook data has `agent_id` - then it stays silent. If the text contains a waiver
of the rule - deny with an explanation. Any error - silence (fail-open).

Off by default: the rule is project-specific. A project enables it with `"hooks": {"migration_rule": true}` in
.claude/orchestra.json and describes its rule in the `migration_rule` group:
  text            reason shown on deny (empty - a neutral built-in text)
  rule_names      how the rule is named in chat, e.g. ["touched - migrated"]; "<name> does not apply" is a waiver
  from_lang       the stack code is migrated from, e.g. "Python": "keep it on <from_lang>" is a waiver
                  (not in a sentence about tests)
  to_lang         the stack code is migrated to, e.g. "Rust": "do not port to <to_lang>" is a waiver
  extra_patterns  extra regular expressions of waiver phrases
The generic samples (migration deferred / paused, rule lifted / removed) work whenever the hook is on. Russian forms of
the samples are intentionally accepted next to the English ones.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

NEUTRAL_REASON = ("Do not waive the migration rule: the code a task touches is migrated in that same task; "
                  "a workaround that changes visible behavior goes to the user first")

# The text is normalized: lower case, "ё" -> "е", any dash -> "-". Negations before a sample (not / cannot) exclude
# texts that forbid the waiver.
GENERIC_PATTERNS = [
    re.compile(r"(?<!не )перенос(?!\s*не\b)[^.\n]{0,80}?\bотложен"),          # "migration deferred" (RU)
    re.compile(r"(?<!не )\bснимаю\s+правил"),                                  # "I lift the rule" (RU)
    re.compile(r"(?<!не )\bправило\s+снимаю\b"),                               # "the rule - I lift" (RU)
    re.compile(r"правило\s+переноса[^.\n]{0,60}?\bне\s+действует"),           # the migration rule does not apply (RU)
    re.compile(r"(?<!not )(?<!n't )(?<!n’t )\bporting\b[^.\n]{0,80}?\b(deferred|postponed|on hold|paused)\b"),
    re.compile(r"(?<!not )(?<!n't )(?<!n’t )\b(lift|remove|drop|waive|cancel|cancell)\w*\s+(the\s+|this\s+)?rule\b"),
    re.compile(r"\brule\s+(is\s+)?(lifted|removed|waived|cancelled|canceled)\b"),
    re.compile(r"\bporting\s+rule[^.\n]{0,60}?\bdoes\s+not\s+apply"),
]

DASHES = re.compile(r"[‐-―−‒–—]")
# A dash between words of a rule name may carry quotes around it: «touched — ported», "touched - ported".
DASH_RE = r"[\"«»'* ]*-[\"«»'* ]*"


def normalize(text: str) -> str:
    return DASHES.sub("-", text.lower().replace("ё", "е"))


def _name_re(name: str) -> str:
    """Regular expression of a rule name: words separated by spaces, dashes with optional quotes around."""
    parts = [p.strip() for p in normalize(name).split("-")]
    words = [r"\s+".join(re.escape(w) for w in p.split()) for p in parts if p]
    return DASH_RE.join(words)


def build_patterns(rule_names, from_lang: str = "", to_lang: str = "", extra=()):
    """Compiled samples from the settings -> (patterns, from_lang_pattern or None)."""
    patterns = list(GENERIC_PATTERNS)
    for name in rule_names or []:
        if not str(name).strip():
            continue
        n = _name_re(str(name))
        if not n:
            continue
        patterns.append(re.compile(n + r"[^.\n]{0,80}?\b(?:не\s+действует|does\s+not\s+apply)"))
        patterns.append(re.compile(n + r"[^.\n]{0,40}?\bснимаю"))
    to_l = normalize(str(to_lang or "")).strip()
    if to_l:
        t = re.escape(to_l)
        patterns.append(re.compile(r"(?<!нельзя )(?<!не )не\s+переносить\s+в\s+" + t))
        patterns.append(re.compile(r"(?<!must not )(?<!never )\bdo\s+not\s+port\s+to\s+" + t + r"\b"))
    for raw in extra or []:
        try:
            patterns.append(re.compile(str(raw)))
        except re.error:
            continue  # a bad pattern from the settings is skipped (fail-open)
    from_l = normalize(str(from_lang or "")).strip()
    py = None
    if from_l:
        f = re.escape(from_l)
        py = re.compile(r"(?<!нельзя )(?<!не )оставить\s+на\s+" + f + r"|"
                        r"(?<!cannot )(?<!not )\b(leave|keep)\s+(it\s+|this\s+|them\s+)?(on|in)\s+" + f + r"\b")
    return patterns, py


def is_waiver(text: str, settings: dict | None = None) -> bool:
    """True if the text waives the rule (a sample is found and no negation covers it).
    `settings`: keys rule_names, from_lang, to_lang, extra_patterns (default - the project's `migration_rule` group)."""
    s = settings if settings is not None else project_settings()
    patterns, py = build_patterns(s.get("rule_names"), s.get("from_lang", ""), s.get("to_lang", ""),
                                  s.get("extra_patterns"))
    norm = normalize(text)
    if any(p.search(norm) for p in patterns):
        return True
    if py is not None:
        # keeping the old stack for tests is fine: a sentence with "test" / "тест" (RU) does not fire
        for sentence in re.split(r"[.!?\n]", norm):
            if py.search(sentence) and "тест" not in sentence and "test" not in sentence:
                return True
    return False


def project_settings() -> dict:
    """The `migration_rule` group of .claude/orchestra.json; a settings failure - empty (generic samples only)."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import config
        cfg = config.load()
        return {"text": cfg.get("migration_rule.text"), "rule_names": cfg.get("migration_rule.rule_names"),
                "from_lang": cfg.get("migration_rule.from_lang"), "to_lang": cfg.get("migration_rule.to_lang"),
                "extra_patterns": cfg.get("migration_rule.extra_patterns")}
    except Exception:
        return {}


def decide(data: dict, settings: dict | None = None) -> dict | None:
    """Returns the deny decision JSON, or None (stay silent)."""
    if not isinstance(data, dict):
        return None
    if data.get("agent_id"):
        return None
    tool = data.get("tool_name")
    tool_input = data.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    if tool == "Agent":
        text = tool_input.get("prompt")
    elif tool == "SendMessage":
        text = tool_input.get("message")
    else:
        return None
    if not isinstance(text, str) or not text:
        return None
    s = settings if settings is not None else project_settings()
    if not is_waiver(text, s):
        return None
    reason = str(s.get("text") or "").strip() or NEUTRAL_REASON
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


def _enabled() -> bool:
    """hooks.migration_rule from .claude/orchestra.json; a settings failure - disabled."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import config
        return config.hook_enabled("migration_rule")
    except Exception:
        return False


def main() -> int:
    try:
        if not _enabled():
            return 0
        data = json.loads(sys.stdin.buffer.read().decode('utf-8-sig', 'replace') or '{}')
        out = decide(data)
    except Exception:
        return 0  # fail-open
    if out is not None:
        sys.stdout.write(json.dumps(out, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)
