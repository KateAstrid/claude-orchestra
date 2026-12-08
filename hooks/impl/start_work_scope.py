#!/usr/bin/env python3
"""start_work_scope.py - "let's start" after a discussion does not allow editing files.

UserPromptSubmit: the prompt contains a start phrase (RU "приступим / начнём (работу) / за работу / поехали / начинай",
EN "let's start / begin / go / roll", "start working", "get to work") -> a reminder: if the edit plan (files, what and
why changes, risk) is not approved, show it and wait for a "yes" before the first edit.
Does not block. Never fails. Switch: hooks.start_work_scope=false.
Contract: the trigger phrases are accepted in Russian and English.
"""
import json
import os
import re
import sys

START = re.compile(
    r'приступ(?:им|аем|ай|айте|ать)\b|начн(?:ём|ем|и|ите)\b|начинай\w*|начинаем|за\s+работу|поехали|погнали|'
    r"\blet'?s\s+(?:start|begin|go|roll)\b|\bget\s+to\s+work\b|\bstart\s+working\b", re.I)

REMINDER = (
    'START OF WORK (start_work_scope.py hook): "let\'s start / let\'s begin" after analysis or discussion does not permit '
    'editing code and configs. If the edit plan (files, what and why changes, risk) has not been approved by the user yet - '
    'show it and wait for an explicit "yes"; this phrase alone does not allow edits. If the plan is already approved - act '
    'on it, within its scope.'
)



def _enabled(name):
    """Switch hooks.<name> in .claude/orchestra.json; a settings failure - the default value (enabled)."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import config
        return config.hook_enabled(name)
    except Exception:
        return True


def main():
    if not _enabled("start_work_scope"):
        return 0
    try:
        data = json.loads(sys.stdin.buffer.read().decode('utf-8-sig', 'replace') or '{}')
        if data.get('hook_event_name') not in (None, 'UserPromptSubmit'):
            return 0
        if START.search(str(data.get('prompt') or '')):
            out = {'hookSpecificOutput': {'hookEventName': 'UserPromptSubmit', 'additionalContext': REMINDER}}
            sys.stdout.write(json.dumps(out, ensure_ascii=True))
    except Exception:
        return 0
    return 0


if __name__ == '__main__':
    sys.exit(main())
