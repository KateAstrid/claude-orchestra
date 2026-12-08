#!/usr/bin/env python
"""fix_revert_check.py - "the fix did not help" -> account for and revert the failed edits first (pack 2, 0.7.0; off).

Port of fix-revert-check.ps1 to Python. UserPromptSubmit: the owner's prompt says the fix did not work (trigger phrases
in Russian and English, see TRIGGER, e.g. "didn't help", "still broken", "revert") -> a reminder is added to the context:
list all changes of the session, decide for each one (revert / ask / keep and refine), state explicitly whether this is
a rollback to the original state or an add-on, and only then take the next action.
Does not block. Never crashes. Switch: hooks.fix_revert_check=true.
"""
import json
import re
import sys

# Contract: the owner writes in Russian, so the Russian trigger phrases stay next to the English ones.
TRIGGER = re.compile(
    r"не\s+помогло|не\s+сработало|не\s+помогает|не\s+работает|всё\s+равно|всё\s+равно\s+не|по-прежнему|"
    r"не\s+изменилось|откатить|вернуть\s+как\s+было|didn.t\s+help|not\s+working|still\s+broken|revert", re.I)
REMINDER = ("FIX-REVERT (hook fix_revert_check.py): the owner says the fix did not help. BEFORE any new edit: "
            "1) list ALL changes of this session (files, commands, settings on devices); 2) decide for each one: "
            "useless - revert; neutral - ask the owner; partly useful - keep and refine; "
            "3) state explicitly whether this is a rollback to the original state or an add-on, and only then take the "
            "new action. Do not stack new edits on failed ones without cleanup.")


def main():
    try:
        import config
        if not config.hook_enabled("fix_revert_check"):
            return 0
        data = json.loads(sys.stdin.buffer.read().decode('utf-8-sig', 'replace') or '{}')
        if data.get("hook_event_name") != "UserPromptSubmit":
            return 0
        prompt = str(data.get("prompt") or "")
        if prompt and TRIGGER.search(prompt):
            out = {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": REMINDER}}
            sys.stdout.write(json.dumps(out, ensure_ascii=True))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
