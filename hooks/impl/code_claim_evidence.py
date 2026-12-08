#!/usr/bin/env python3
"""code_claim_evidence.py - a (CONFIRMED) label must not rest on reading code alone.

Stop: the last reply has a label (CONFIRMED ...) justified by reading code ("by the code", "in the code", docstring,
a source file reference) and with no run, test, log or command output -> block once.
Loop-safe via stop_hook_active. Never crashes: any error -> exit 0.
Switch: hooks.code_claim_evidence=false.

Contract: the canon English labels are CONFIRMED / INFERENCE / ASSUMPTION (INFERRED / ASSUMED are synonyms); the
Russian ПОДТВЕРЖДЕНО / ВЫВОД / ПРЕДПОЛОЖЕНИЕ are always accepted; only the CONFIRMED label is checked here; the
code-reading and run-evidence phrases are matched in both languages.
"""
import json
import os
import re
import sys

from config import stop_block_mark, stop_loop_skip

LABEL = re.compile(r'\(\s*(?:CONFIRMED|ПОДТВЕРЖДЕНО)\b([^)]*)\)')
SRC_FILE = r'\.(?:py|ts|js|cs|go|rs|kt|java|ps1|sh|cpp|c|h)\b'
CODE = re.compile(
    r'by\s+the\s+code|in\s+the\s+code|from\s+the\s+code|reading\s+(?:the\s+)?code|read\s+(?:the\s+)?(?:code|source)|'
    r'from\s+the\s+source|by\s+the\s+signature|from\s+the\s+call|read\s+in\s+\S+' + SRC_FILE + r'|'
    r'по\s+коду|в\s+коде|из\s+кода|чтени\w*\s+кода|по\s+чтению|по\s+исходник\w*|docstring|по\s+сигнатур\w*|'
    r'по\s+вызову|прочитан\w*\s+(?:код|тел\w+\s+функц|функци\w*|метод\w*|класс\w*|исходник\w*)|'
    r'прочитан\w*\s+в\s+\S+' + SRC_FILE + r'|' + r'^[\s—:–-]*\[?[\w./\\-]+' + SRC_FILE, re.I)
RUN = re.compile(
    r'\bruns?\b|\bran\b|\btests?\b|\btested\b|\breproduc\w*|\bexecut\w*|\bmeasur\w*|\blogs?\b|\bjournal\b|'
    r'command\s+output|test\s+output|script\s+output|\bbench\w*|\bstand\b|'
    r'прогон|прогн\w+|тест\w*|\bmock\b|мок\w*|стенд\w*|воспроизв\w*|запуск\w*|замер\w*|измерен\w*|'
    r'\bлог\w*|журнал\w*\s+(?:сервер\w*|бот\w*|событи\w*)|вывод\w*\s+(?:команд\w*|тест\w*|test|скрипт\w*|python|curl|git)|'
    r'\bgrep\b|stdout|stderr|traceback|стектрейс\w*|\bgit\s+(?:status|log|diff|show)|\bcurl\b|/health|/status|'
    r'\bpytest\b|py_compile|exit\s*code|код\s+выхода', re.I)

REASON = (
    'A (CONFIRMED) LABEL RESTS ON READING CODE (hook code_claim_evidence.py): a call, an argument and a docstring show '
    'the author\'s intent, not behavior. Example: the flag fsync=True is passed in the call, but the function body ignores it, '
    'and a run showed 0 fsync calls. Either run it (test, bench, log, reproduction) and cite the run, or relabel it '
    '(INFERENCE - from code). What a function does is defined by its body, not by the call site.'
)


def offending_labels(text):
    found = []
    for m in LABEL.finditer(text or ''):
        why = m.group(1)
        if CODE.search(why) and not RUN.search(why):
            found.append(m.group(0))
    return found


def _enabled(name):
    """Switch hooks.<name> in .claude/orchestra.json; a settings failure gives the default (enabled)."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import config
        return config.hook_enabled(name)
    except Exception:
        return True


def main():
    if not _enabled("code_claim_evidence"):
        return 0
    try:
        data = json.loads(sys.stdin.buffer.read().decode('utf-8-sig', 'replace') or '{}')
        if data.get('hook_event_name') not in (None, 'Stop', 'SubagentStop') or stop_loop_skip('code_claim_evidence.py', data):
            return 0
        bad = offending_labels(data.get('last_assistant_message') or '')
        if bad:
            reason = REASON + ' Labels: ' + '; '.join(b[:120] for b in bad[:5])
            stop_block_mark('code_claim_evidence.py', data)
            sys.stdout.write(json.dumps({'decision': 'block', 'reason': reason}, ensure_ascii=True))
    except Exception:
        return 0
    return 0


if __name__ == '__main__':
    sys.exit(main())
