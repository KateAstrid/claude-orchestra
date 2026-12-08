#!/usr/bin/env python3
"""secret_in_temp.py - a reply must not advise putting a secret into a temporary or throwaway folder.

Stop: a sentence of the last reply tells to save a file with a secret-like name (cred, secret, token, passw, .env) into
Temp, scratchpad, Downloads or Desktop -> block once. "cred" does not match inside "Credit". Loop-safe via
stop_hook_active. Never crashes: any error -> exit 0.
Switch: hooks.secret_in_temp=false.

Contract: advice verbs and localized folder names (Загрузки, Рабочий стол) are matched in both English and Russian.
"""
import json
import os
import re
import sys

from config import stop_block_mark, stop_loop_skip

PLACE_FILE = re.compile(r'(?:Temp|tmp|scratchpad|Downloads|Desktop|Загрузки|Рабочий стол)%?[\\/][^\s`"\'|)]*'
                        r'(?:cred(?!it)|secret|token|passw|\.env)[^\s`"\'|)]*', re.I)
ADVICE = re.compile(r'сохрани|положи|запиши|создай|заведи|помести|скопируй|\b(?:save|put|store|drop|create|write)\b', re.I)

REASON = (
    'The reply suggests putting a secret into a temporary or throwaway folder. Such folders get cleaned and a file with '
    'passwords can vanish. Keep the secret in a password manager (a note, read into memory at launch time) or in the '
    "user's home folder with restricted access. Rewrite the reply."
)


def needs_block(text):
    for sentence in re.split(r'(?<=[.!?\n])\s+', text or ''):
        if PLACE_FILE.search(sentence) and ADVICE.search(sentence):
            return True
    return False


def _enabled(name):
    """Switch hooks.<name> in .claude/orchestra.json; a settings failure gives the default (enabled)."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import config
        return config.hook_enabled(name)
    except Exception:
        return True


def main():
    if not _enabled("secret_in_temp"):
        return 0
    try:
        # Raw UTF-8 bytes: json.loads(sys.stdin.buffer.read().decode('utf-8-sig', 'replace') or '{}') decodes with cp1251 here and the Cyrillic patterns never match.
        data = json.loads(sys.stdin.buffer.read().decode('utf-8-sig', 'replace') or '{}')
        if data.get('hook_event_name') not in (None, 'Stop', 'SubagentStop') or stop_loop_skip('secret_in_temp.py', data):
            return 0
        if needs_block(data.get('last_assistant_message') or ''):
            stop_block_mark('secret_in_temp.py', data)
            print(json.dumps({'decision': 'block', 'reason': REASON}, ensure_ascii=True))  # cp1251 stdout on Windows
    except Exception:
        return 0
    return 0


if __name__ == '__main__':
    sys.exit(main())
