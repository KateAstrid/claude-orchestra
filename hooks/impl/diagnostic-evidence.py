#!/usr/bin/env python
"""Hook diagnostic-evidence - evidence protocol: an observed fact is not a conclusion;
a causal claim needs an independent cross-check.
Domain-neutral (any debugging / incident investigation).

Events (branching by hook_event_name):
  UserPromptSubmit: a prompt with debugging / incident signs -> inject a reminder
                    about the protocol as additionalContext (so the cross-check
                    is looked for WHILE working).
  Stop            : the final reply (from last_assistant_message - it is ALWAYS
                    current in Claude Code) states a cause/event in a diagnostic
                    context WITHOUT evidence markers -> blocks the stop once with
                    a checklist. Loop-safe via stop_hook_active.

NB: reads `last_assistant_message` (NOT transcript_path - the transcript file in
Claude Code is written asynchronously and lags behind the current turn). A
heuristic regex net, not semantics: catches only typical claim patterns.
Never raises: any error -> allow (exit 0) - fail-open.

Contract: the checks are bilingual. The trigger and claim patterns keep the Russian
phrases the owner writes in, and the English ones; the confidence labels are
accepted in both languages (see DEFAULT_LABELS and EN_LABELS).

Run: via .claude/hooks/py.sh (the project .venv interpreter).
No placeholders - the hook works as is."""
import os, sys, json, re
from config import stop_block_mark, stop_loop_skip

def allow():
    sys.exit(0)

def _enabled():
    """Switch hooks.diagnostic_evidence in .claude/orchestra.json; a settings failure - enabled."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import config
        return config.hook_enabled("diagnostic_evidence")
    except Exception:
        return True

if not _enabled():
    allow()

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

try:
    data = json.loads(sys.stdin.buffer.read().decode('utf-8-sig', 'replace') or '{}')
except Exception:
    allow()

event = data.get("hook_event_name", "")

# Diagnostic / debugging / incident context (domain-neutral).
INCIDENT = re.compile(
    r"почему|why\b|не\s*работает|сломал|упал[аио]?|падает|краш|crash|\bбаг\b|\bbug\b"
    r"|инцидент|регресс|regress|debug|отлад|расследов|разобрат|root\s*cause|первопричин"
    r"|офлайн|offline|timeout|тайм-?аут|завис|\bhang\b|отвал|обрыв|перестал|не\s*грузит"
    r"|exception|traceback|стектрейс|воспроизвод|\brepro\b|диагно"
    r"|отвалил|оторвал|не\s*держ|провис", re.I)
# A cause/event stated as a fact.
ASSERT = re.compile(
    r"подтвержда\w*|(?<![а-яё])из-за\b|(?<![а-яё])потому\s+что\b|точно\s+(был|про|сработ|из-за)|именно\s+(из-за|поэтому|сработ|про)"
    r"|произош(ёл|ел|ло|ла)|случил\w*|это\s+из-за|вызвано|причина\s+(в|—|:)|виноват"
    r"|because\s+of|caused\s+by|root\s*cause\s+(is|—|:)|дело\s+в\s+том|проблема\s+в\s+том"
    r"|сработал\w*|переключил\w*|это\s+(и\s+)?есть\s+причин", re.I)
# Confidence markers: if present, the claim is already marked (Russian and English wording).
EVIDENCE = re.compile(
    r"наблюдено|выведено|не\s+подтвержд\w+|таблица\s+доказательств|уровень\s+уверенности"
    r"|предположени|гипотез|по\s+логу|строка\s+лога|таймстамп|стектрейс\s+показыва"
    r"|воспроизв[её]л"
    r"|\bobserved\b|\binferred\b|\bnot\s+confirmed\b|\bevidence\s+table\b|\bconfidence\s+level\b|\bassumption\b"
    r"|\bhypothes\w*|\bfrom\s+the\s+log\b|\blog\s+line\b|\btimestamp\b|\bstack\s*trace\s+shows\b|\breproduced\b", re.I)
# Confidence label in brackets, e.g. (CONFIRMED: ...) or (ВЫВОД); the list - evidence.labels in orchestra.json.
# The label itself is evidence markup: the word "confirm" inside such brackets does not count as a claim.
DEFAULT_LABELS = ["ПОДТВЕРЖДЕНО", "ВЫВОД", "ПРЕДПОЛОЖЕНИЕ", "CONFIRMED", "INFERENCE", "INFERRED", "ASSUMPTION", "ASSUMED"]
# The canon labels (CONFIRMED / INFERENCE / ASSUMPTION, synonyms INFERRED / ASSUMED) and the Russian ones are always
# accepted, on top of the configured list.
EN_LABELS = DEFAULT_LABELS


def _label_marker(labels):
    alts = "|".join(re.escape(x) for x in labels if x)
    return re.compile(r"\(\s*(?:" + alts + r")", re.I) if alts else None


def _labels():
    """evidence.labels from orchestra.json plus the English labels; a settings failure - the defaults."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import config
        labels = list(config.load().get("evidence.labels"))
    except Exception:
        return DEFAULT_LABELS
    return labels + [x for x in EN_LABELS if x not in labels]

REMINDER = (
    "EVIDENCE PROTOCOL: 1) Observed fact != conclusion. State a cause/event "
    "(\"X broke Y\", \"fell because of Z\", \"W happened\") as a fact only with direct "
    "evidence: a log line / command output / stack trace / reproduction (with a timestamp). "
    "A conclusion from an instantaneous state - mark it \"inferred, not confirmed\". "
    "2) Causality = at least 2 independent classes of sources (log / state counters / "
    "correlation in time / direct measurement-reproduction / external confirmation). "
    "Found one guess - immediately look for confirmation from a DIFFERENT class. 3) Not sure - "
    "say so; passing a guess off as a fact is not allowed.")

BLOCK_REASON = (
    "EVIDENCE PASS - the final reply states a cause/event (happened / because of / triggered "
    "/ confirm) in a diagnostic context, but without evidence markers. Before finishing, check:\n"
    "1) For EACH stated event/cause, is there direct evidence (log line / command output / "
    "stack trace / reproduction with a timestamp)? No - rephrase it as \"inferred, not confirmed\".\n"
    "2) Is the causal claim confirmed by at least TWO independent classes of sources? One source "
    "is a hypothesis - mark it.\n"
    "3) Mark the level: observed / inferred / assumption. A claim without evidence does not go "
    "into the conclusion as a fact.\n"
    "If there is no data for a second source - say so explicitly, that is acceptable; only "
    "passing a guess off as a fact is not.")

if event == "UserPromptSubmit":
    prompt = data.get("prompt", "") or ""
    if INCIDENT.search(prompt):
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit", "additionalContext": REMINDER}}))
    allow()

if event in ("Stop", "SubagentStop"):
    # A subagent's final answer is checked the same way as the main reply (SubagentStop, with agent_id).
    # Loop guard: already blocked in this turn - do not block again.
    if stop_loop_skip("diagnostic-evidence.py", data):
        allow()
    msg = data.get("last_assistant_message", "") or ""
    if not msg:
        allow()
    marker = _label_marker(_labels())
    labelled = bool(marker and marker.search(msg))
    if INCIDENT.search(msg) and ASSERT.search(msg) and not EVIDENCE.search(msg) and not labelled:
        stop_block_mark("diagnostic-evidence.py", data)
        print(json.dumps({"decision": "block", "reason": BLOCK_REASON}))
    sys.exit(0)

allow()
