#!/usr/bin/env python3
"""humanizer_guard.py - text for people goes out only after the humanizer skill.

The humanizer skill (shipped by the orchestra-kit plugin: removes the marks of AI-written text) must be applied in
this turn before text for others is published: a page (Artifact), a document (Claude Docs), text typed on a website
through the browser, a message to a colleague in a ```markdown block.

"Applied" = since the last real user prompt in the transcript there is a Skill call with "humanizer" in its name, or a
read of .../humanizer/SKILL.md.

Events (registered in the plugin's hooks/hooks.json):
  PreToolUse        publishing or typing text with prose of 200+ characters -> deny once, until the skill is applied;
  Stop              ```markdown blocks with prose -> block once;
  UserPromptSubmit  a prompt about text for others -> reminder.

Not prose (config, command, JSON): repeating the same action with the same text passes (the hash is remembered in
CLAUDE_PLUGIN_DATA/state/humanizer_guard). Fail-open: any error -> exit 0 without output. JSON - ensure_ascii=True.
Switch: hooks.humanizer_guard=false in .claude/orchestra.json.

Contract: the owner's prompts are in Russian, so the request patterns (PROMPT_TOPIC) keep the Russian verbs and nouns
next to the English ones.
"""
import hashlib
import json
import os
import re
import sys

from config import stop_block_mark, stop_loop_skip

HERE = os.path.dirname(os.path.abspath(__file__))
def _state_root():
    """State folder outside the project and outside the plugin folder: CLAUDE_PLUGIN_DATA or a temp folder."""
    from config import state_dir  # one state-folder rule for all hooks
    return str(state_dir())


STATE_DIR = os.path.join(_state_root(), 'humanizer_guard')
MIN_CHARS = 200
MIN_WORDS = 25
MIN_LETTER_RATIO = 0.6

try:
    sys.path.insert(0, HERE)
    import cold_reader as _cr  # shared text extraction (Artifact pages, Docs payloads, ```markdown blocks)
except Exception:  # pragma: no cover - fail-open if the neighbour is missing
    _cr = None

# A request to write text for others: an intent verb plus a recipient or a kind of text nearby. A bare "text" or
# "answer" (an answer that must be exactly the given text) is not a request to write a letter.
# Contract: the Russian verbs and nouns are kept; the English ones are added.
PROMPT_TOPIC = re.compile(
    r'(?<![а-яё])(?:напиши|составь|подготовь|отправ\w*|опублику\w*)(?![а-яё])[^.!?\n]{0,60}?'
    r'(?:поддержк|обращени|тикет|письм|сообщени|ответ|пост(?![а-яё])|страниц|документ|отч[её]т|заметк|текст|'
    r'коллег|команд)'
    r'|(?<![а-яё])(?:поддержк|тикет|для\s+команд|для\s+коллег)'
    r'|\b(?:write|draft|prepare|send|publish|compose)\b[^.!?\n]{0,60}?\b(?:support|ticket|letter|email|message|reply|'
    r'post|page|document|report|note|text|colleague|team)\b'
    r'|\bsupport\s+ticket\b|\bfor\s+(?:the\s+)?(?:team|colleague)\b', re.I)

REMINDER = (
    'HUMANIZER (hook humanizer_guard.py): any text for people - a support request, a message to a colleague, '
    'a letter, a post, a page, a document - before sending it, run it through the humanizer skill (Skill tool, skill '
    '"humanizer"): remove triplets, bureaucratic phrasing, AI words, long dashes, sycophantic tone; do not add facts.'
)

DENY = (
    'TEXT FOR PEOPLE WITHOUT HUMANIZER ({where}). First call the Skill tool with skill "humanizer", rewrite the text '
    'by it (do not change or add facts), then repeat the action with the new text. If this is not prose '
    '(config, command, JSON, code), repeat the same action with the same text - the repeat is skipped. '
)


# --- prose detection ---------------------------------------------------------------------------------------------------
def is_prose(text):
    t = (text or '').strip()
    if len(t) < MIN_CHARS:
        return False
    words = re.findall(r'[^\W\d_]{2,}', t, re.U)
    if len(words) < MIN_WORDS:
        return False
    visible = re.sub(r'\s', '', t)
    letters = sum(1 for ch in visible if ch.isalpha())
    return bool(visible) and letters / len(visible) >= MIN_LETTER_RATIO


# --- transcript --------------------------------------------------------------------------------------------------------
def _is_real_prompt(entry):
    if entry.get('type') != 'user' or entry.get('isMeta'):
        return False
    c = (entry.get('message') or {}).get('content')
    if isinstance(c, str):
        return bool(c.strip())
    if isinstance(c, list):
        kinds = {x.get('type') for x in c if isinstance(x, dict)}
        return 'text' in kinds and 'tool_result' not in kinds
    return False


def _humanizer_use(entry):
    if entry.get('type') != 'assistant':
        return False
    for c in (entry.get('message') or {}).get('content') or []:
        if not isinstance(c, dict) or c.get('type') != 'tool_use':
            continue
        name, ti = c.get('name') or '', c.get('input') or {}
        if name == 'Skill' and 'humanizer' in str(ti.get('skill', '')).lower():
            return True
        if name == 'Read':
            p = str(ti.get('file_path', '')).replace('\\', '/').lower()
            if p.endswith('humanizer/skill.md'):
                return True
    return False


def humanizer_applied(transcript_path):
    """True / False; None when the transcript cannot be read (the caller fails open)."""
    try:
        applied = False
        with open(transcript_path, encoding='utf-8', errors='replace') as f:
            for line in f:
                try:
                    e = json.loads(line)
                except Exception:
                    continue
                if _is_real_prompt(e):
                    applied = False
                elif _humanizer_use(e):
                    applied = True
        return applied
    except Exception:
        return None


# --- state -------------------------------------------------------------------------------------------------------------
def _state_path(session):
    return os.path.join(STATE_DIR, re.sub(r'[^A-Za-z0-9_.-]', '_', session or 'nosession') + '.json')


def acknowledged(session, digest):
    try:
        with open(_state_path(session), encoding='utf-8') as f:
            return digest in json.load(f).get('acked', [])
    except Exception:
        return False


def remember(session, digest):
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        p = _state_path(session)
        try:
            with open(p, encoding='utf-8') as f:
                data = json.load(f)
        except Exception:
            data = {}
        acked = [d for d in data.get('acked', []) if d != digest] + [digest]
        data['acked'] = acked[-200:]
        tmp = p + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f)
        os.replace(tmp, p)
        return True
    except Exception:
        return False


def digest_of(texts):
    return hashlib.sha256('\n\0\n'.join(texts).encode('utf-8', 'replace')).hexdigest()


# --- text extraction ---------------------------------------------------------------------------------------------------
def browser_texts(tool, ti):
    out = []

    def one(name, inp):
        inp = inp or {}
        if name.endswith('computer') and inp.get('action') == 'type' and isinstance(inp.get('text'), str):
            out.append(inp['text'])
        elif name.endswith('form_input') and isinstance(inp.get('value'), str):
            out.append(inp['value'])

    if tool.endswith('browser_batch'):
        for it in ti.get('actions') or []:
            if isinstance(it, dict):
                one(str(it.get('name') or ''), it.get('input'))
    else:
        one(tool, ti)
    joined = '\n'.join(out)
    return [joined] if out else []


def tool_texts(tool, ti, cwd):
    """(where, [texts]) for a PreToolUse call that hands text to people; (None, []) otherwise."""
    if tool == 'Artifact' and _cr:
        return 'publishing a page', [t for _, t in _cr.artifact_texts(ti, cwd)]
    if tool.startswith('mcp__') and 'Docs' in tool and any(x in tool for x in ('batch', 'update', 'create')) and _cr:
        return 'a Claude Docs document', [t for _, t in _cr.docs_texts(ti)]
    if tool.startswith('mcp__claude-in-chrome__') and tool.rsplit('__', 1)[-1] in ('computer', 'form_input',
                                                                                   'browser_batch'):
        return 'typing text on a website through the browser', browser_texts(tool, ti)
    return None, []


# --- main --------------------------------------------------------------------------------------------------------------
def handle(data):
    event = data.get('hook_event_name') or ''
    session = data.get('session_id') or ''
    if event == 'UserPromptSubmit':
        if PROMPT_TOPIC.search(data.get('prompt') or ''):
            return {'hookSpecificOutput': {'hookEventName': 'UserPromptSubmit', 'additionalContext': REMINDER}}
        return None
    if event == 'PreToolUse':
        where, texts = tool_texts(data.get('tool_name') or '', data.get('tool_input') or {}, data.get('cwd') or '')
        texts = [t for t in texts if is_prose(t)]
        if not texts:
            return None
        if humanizer_applied(data.get('transcript_path') or '') is not False:
            return None
        digest = digest_of(texts)
        if acknowledged(session, digest):
            return None
        if not remember(session, digest):
            return None
        return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny',
                                       'permissionDecisionReason': DENY.format(where=where)}}
    if event == 'Stop':
        if not _cr:
            return None
        blocks = [b for b in _cr.markdown_blocks(data.get('last_assistant_message') or '') if is_prose(b)]
        if not blocks:
            return None
        digest = digest_of(blocks)
        if stop_loop_skip('humanizer_guard.py', data) or acknowledged(session, digest):
            remember(session, digest)
            return None
        if humanizer_applied(data.get('transcript_path') or '') is not False:
            return None
        if not remember(session, digest):
            return None
        stop_block_mark('humanizer_guard.py', data)
        return {'decision': 'block', 'reason': DENY.format(where='text for colleagues in a ```markdown block')}
    return None


def _enabled(name):
    """Switch hooks.<name> in .claude/orchestra.json; a settings failure - the default value (enabled)."""
    try:
        sys.path.insert(0, HERE)
        import config
        return config.hook_enabled(name)
    except Exception:
        return True


def main():
    if not _enabled('humanizer_guard'):
        sys.exit(0)
    try:
        data = json.loads(sys.stdin.buffer.read().decode('utf-8-sig', 'replace') or '{}')
        out = handle(data)
        if out:
            sys.stdout.write(json.dumps(out, ensure_ascii=True))
    except Exception:
        pass
    sys.exit(0)


if __name__ == '__main__':
    main()
