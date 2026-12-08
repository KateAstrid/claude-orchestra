#!/usr/bin/env python3
"""cold_reader.py - text for other people must be readable without our correspondence.

When the model hands over text for another person - a published page (Artifact), a document (Claude Docs) or a
message to a colleague in a ```markdown block - words and turns that make sense only inside the session easily slip
in: a nickname coined in the chat; an address to the interlocutor ("you", "the owner"); the agent's caveats ("I will
check", "from memory"); evidence labels (CONFIRMED / INFERENCE); an objection to what the reader never said ("this is
not X but Y"); a reference to an item without a definition ("option B" without the options). The reader did not take
part in the correspondence and stumbles.

Events (registered in the plugin's hooks/hooks.json):
  PreToolUse        Artifact and Claude Docs create/update/batch -> findings -> deny once with a list;
  Stop              ```markdown blocks in the reply -> findings -> block once;
  UserPromptSubmit  a prompt about a page, a document or a message for others -> reminder.

A deliberate exception (first person in a speech that the author reads, a term defined on the same page) passes on a
second run with the SAME text: the text hash is remembered in CLAUDE_PLUGIN_DATA/state/cold_reader.
Words coined in the project - the key cold_reader.extra_terms in .claude/orchestra.json (0.7.3; the built-in list
cold_reader_terms.json next to this file is updated together with the plugin). Fail-open: any error -> exit 0.
Switch: hooks.cold_reader=false in .claude/orchestra.json.

Contract: the texts checked are written in Russian (the project's language) and in English. Each marker keeps the
Russian pattern and has an English counterpart; the category names and explanations printed in findings are English.
"""
import hashlib
import html
import json
import os
import re
import sys

from config import stop_block_mark, stop_loop_skip

def _state_root():
    """State folder outside the project and outside the plugin folder: CLAUDE_PLUGIN_DATA or a temp folder."""
    from config import state_dir  # one state-folder rule for all hooks
    return str(state_dir())


STATE_DIR = os.path.join(_state_root(), 'cold_reader')
MAX_FINDINGS = 12
SNIPPET = 45

# --- markers -----------------------------------------------------------------------------------------------------
# (category, compiled regex, explanation, scope). Python's re is Unicode-aware, so \b works for Cyrillic.
_I = re.I | re.U
MARKERS = [
    ('address to the interlocutor', re.compile(r'\b(?:ты|тебе|тебя|тобой|твой|твоя|твоё|твое|твои|твоего|твоей|твоих)\b', _I),
     'the reader is not the person the correspondence was with', 'page'),
    ('role from the correspondence', re.compile(r'\bвладел(?:ец|ьца|ьцу|ьцем|ьце)\b|\bthe\s+owner\b|\bowner\'s\b', _I),
     '"owner" is what the conversation partner is called in the correspondence; the word means nothing to the reader', 'all'),
    ('reference to the correspondence', re.compile(
        r'\bкак\s+(?:мы|я)\s+(?:обсуждали|писал\w*|говорил\w*|договорились|решили)\b'
        r'|\bв\s+(?:нашей\s+)?переписке\b|\bв\s+чате\s+выше\b'
        r'|\b(?:в|из)\s+прошл(?:ом|ого)\s+(?:ответ\w*|сообщени\w*|разговор\w*)\b'
        r'|\bранее\s+в\s+(?:этой\s+)?сессии\b|\bиз\s+прошлого\s+разговора\b'
        r'|\bas\s+(?:we|I)\s+(?:discussed|wrote|said|agreed|decided)\b|\bin\s+(?:our\s+)?(?:correspondence|chat)\b'
        r'|\bin\s+the\s+chat\s+above\b|\bearlier\s+in\s+(?:this\s+)?session\b'
        r'|\bfrom\s+the\s+previous\s+(?:conversation|answer|message)\b', _I),
     'the reader did not see the correspondence', 'all'),
    ('agent voice', re.compile(
        r'\bя\s+(?:не\s+видел|не\s+открывал|не\s+проверял|не\s+читал|проверю|сверю|поправлю|сделаю|напишу|запишу)\b'
        r'|\bсверю\b|\bпроверю\b|\bпо\s+памяти\b'
        r'|\bI\s+(?:have\s+not\s+(?:seen|opened|checked|read)|will\s+(?:check|verify|fix))\b|\bI\'?ll\s+(?:check|verify|fix)\b'
        r'|\bfrom\s+memory\b', _I),
     'the agent\'s promises and caveats sound like the words of a speaker', 'all'),
    ('evidence labels', re.compile(r'\b(?:ПОДТВЕРЖДЕНО|ВЫВОД|ПРЕДПОЛОЖЕНИЕ|CONFIRMED|INFERENCE|INFERRED|ASSUMPTION|ASSUMED)\b'),
     'labels from the working correspondence are jargon for the reader; on the page write "verified / per documentation / estimate"', 'page'),
    ('arguing with the unsaid', re.compile(
        r'\b(?:это|он|она|оно|они)\s+не\s+[^.,;:!?\n]{1,40},\s+а\s+'
        r'|,\s+а\s+не\s+(?:только|просто|один|одна|одно|какой-то|какая-то)\b'
        r'|\bне\s+(?:только|просто|один|одна|одно)\s+[^.,;:!?\n]{1,40},\s+а\s+'
        r'|\bзачем\b[^.?!\n]{0,80},\s+а\s+не\b'
        r'|\bотдельн\w+\s+\w+\s+нет\b'
        r'|\b(?:this|it|he|she|they)\s+(?:is\s+|are\s+)?not\s+[^.,;:!?\n]{1,40},\s+but\s+'
        r'|,\s+but\s+not\s+(?:only|just|one)\b'
        r'|\bnot\s+(?:only|just|one)\s+[^.,;:!?\n]{1,40},\s+but\s+'
        r'|\bwhy\b[^.?!\n]{0,80},\s+but\s+not\b'
        r'|\bno\s+separate\s+\w+\b', _I),
     'looks like an objection to something the reader did not say; state it directly, without "not X but Y"', 'all'),
]
# "option B" / "scheme 2" are fine only if the same text defines the label.
LABEL_REF = re.compile(r'\b(вариант\w*|схем\w*|этап\w*|пункт\w*|п\.|(?i:option\w*|variant\w*|scheme\w*|stage\w*|step\w*|item\w*))'
                       r'\s+([A-ZА-Я]|\d{1,2})\b(?![.\d])', re.U)

# Contract: the prompt about a page, a document or a message for others (Russian words kept; English added).
PROMPT_TOPIC = re.compile(
    r'(?<![а-яё])(?:страниц|выступлен|презентац|доклад|для\s+команд|для\s+коллег|опублику|документ|заметк|'
    r'отч[её]т|письм|сообщени|пост(?![а-яё])|для\s+разработчик)'
    r'|\b(?:page|document|presentation|talk|report|note|letter|message|post|publish\w*)\b'
    r'|\bfor\s+(?:the\s+)?(?:team|colleague|developers?)\b', re.I)
# A topic noun alone ("open the document", "the error message in the log") is not a request for a text for others:
# the prompt also needs a writing verb, or an audience phrase (for the team / colleagues / developers).
PROMPT_AUDIENCE = re.compile(r'для\s+команд|для\s+коллег|для\s+разработчик|\bfor\s+(?:the\s+)?(?:team|colleague|developers?)\b',
                             re.I)
PROMPT_WRITE = re.compile(r'(?<![а-яё])(?:напиш|подготов|сделай|составь|оформ|опублику|перепиш|готовь)'
                          r'|\b(?:write|draft|prepare|compose|rewrite|publish\w*)\b', re.I)

REMINDER = (
    'TEXT FOR OTHERS (hook cold_reader.py): a page, a document or a message is written for someone who did NOT see our '
    'correspondence. No nicknames or terms coined in the correspondence, no "the owner / you / I will check / from memory", '
    'no CONFIRMED / INFERENCE labels, no objections to what the reader never said ("this is not X, but Y"). Every notion is '
    'explained on the spot or is common knowledge. Do not carry pieces of replies over to the reader - rewrite them for the reader.'
)

BLOCK_HEAD = (
    'TEXT FOR OTHERS CONTAINS TRACES OF THE CORRESPONDENCE ("curse of knowledge"): {where}.\n'
    'The reader did not see our correspondence. Found:\n{items}\n'
    'Rewrite these places so that every sentence reads on its own. If a fragment is appropriate (for example, the first '
    'person in the text of a speech that the owner reads himself, or a term explained on this same page), repeat the same '
    'action with the same text unchanged - the repeat is skipped.'
)


# --- text helpers -----------------------------------------------------------------------------------------------------
def visible_text(raw, ext):
    """Text a reader sees: for HTML drop <script>/<style>/comments and tags, unescape entities."""
    if ext in ('.html', '.htm', '.svg'):
        raw = re.sub(r'(?is)<(script|style)\b.*?</\1\s*>', ' ', raw)
        raw = re.sub(r'(?s)<!--.*?-->', ' ', raw)
        # block-level tags end a line (so headings and list items start lines); inline tags vanish
        raw = re.sub(r'(?is)</?(?:p|div|h[1-6]|li|ul|ol|tr|td|th|table|thead|tbody|section|header|footer|nav|'
                     r'pre|br|hr|dt|dd|dl|details|summary|figure|figcaption|blockquote|text|tspan|title)\b[^>]*>',
                     '\n', raw)
        raw = re.sub(r'(?s)<[^>]+>', '', raw)
        raw = html.unescape(raw)
    return raw


def defined_labels(text):
    """Labels the text itself defines: 'Вариант A - ...', 'B. ...', '**A.**', 'Step 2:' heading etc."""
    out = set()
    # a line that starts with the label: "B. ...", "**A.** ...", "- 2) ...", "## Вариант B: ...", "Step 2: ..."
    for m in re.finditer(r'^[ \t]*(?:[#*>-]+[ \t]*)?(?:\*\*)?(?:(?:вариант\w*|схем\w*|этап\w*|option\w*|variant\w*|'
                         r'scheme\w*|stage\w*|step\w*|item\w*)[ \t]+)?'
                         r'([A-ZА-Я]|\d{1,2})(?:\*\*)?[ \t]*(?:\.|—|-|:|\))', text, re.M | re.I):
        out.add(m.group(1))
    # anywhere with a dash: "вариант B — синхронно", "Option B - in sync"
    for m in re.finditer(r'\b(?:вариант\w*|схем\w*|этап\w*|option\w*|variant\w*|scheme\w*|stage\w*|step\w*)[ \t]+'
                         r'([A-ZА-Я]|\d{1,2})[ \t]+(?:—|-)[ \t]', text, re.I):
        out.add(m.group(1))
    return out


TERMS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cold_reader_terms.json')


def coined_terms():
    """Words from the correspondence: built-in (cold_reader_terms.json next to the script, overwritten on a plugin
    update) and the project's own - the key cold_reader.extra_terms in .claude/orchestra.json (0.7.3). A failure of
    the file or the settings is skipped."""
    out = []
    try:
        with open(TERMS_FILE, encoding='utf-8') as f:
            items = json.load(f).get('terms', [])
        for it in items:
            try:
                out.append((re.compile(it['pattern'], re.I | re.U), it.get('why') or 'a word from the correspondence'))
            except Exception:
                continue
    except Exception:
        pass
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import config
        for it in config.load().get('cold_reader.extra_terms'):
            out.append((re.compile(it['pattern'], re.I | re.U), it.get('why') or 'a word from the correspondence'))
    except Exception:
        pass
    return out


def scan(text, scope):
    """Findings [(category, explanation, snippet)]. scope 'page' = published page / document, 'message' = a text in
    a ```markdown block for a colleague (there 'you' addresses the colleague and is fine)."""
    findings = []
    for cat, rx, why, where in MARKERS:
        if where == 'page' and scope != 'page':
            continue
        for m in rx.finditer(text):
            findings.append((cat, why, _snip(text, m.start(), m.end())))
    for rx, why in coined_terms():
        for m in rx.finditer(text):
            findings.append(('word from the correspondence', why, _snip(text, m.start(), m.end())))
    defs = defined_labels(text)
    for m in LABEL_REF.finditer(text):
        if m.group(2) not in defs:
            findings.append(('reference to an undefined item',
                             f'"{m.group(1)} {m.group(2)}" is not defined in this text - the reader does not know what it refers to',
                             _snip(text, m.start(), m.end())))
    seen, uniq = set(), []
    for f in findings:
        key = (f[0], f[2])
        if key not in seen:
            seen.add(key)
            uniq.append(f)
    return uniq


def _snip(text, a, b):
    s = text[max(0, a - SNIPPET):min(len(text), b + SNIPPET)]
    return ' '.join(s.split())


def format_items(findings):
    lines = []
    for cat, why, snip in findings[:MAX_FINDINGS]:
        lines.append(f'- [{cat}] "...{snip}..." - {why}')
    if len(findings) > MAX_FINDINGS:
        lines.append(f'- ... and {len(findings) - MAX_FINDINGS} more')
    return '\n'.join(lines)


# --- state (acknowledgement by text hash) ----------------------------------------------------------------------------
def _state_path(session):
    safe = re.sub(r'[^A-Za-z0-9_.-]', '_', session or 'nosession')
    return os.path.join(STATE_DIR, safe + '.json')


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
        acked = data.get('acked', [])
        if digest not in acked:
            acked.append(digest)
        data['acked'] = acked[-200:]
        tmp = p + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f)
        os.replace(tmp, p)
        return True
    except Exception:
        return False


def digest_of(text):
    return hashlib.sha256(text.encode('utf-8', 'replace')).hexdigest()


# --- input extraction ------------------------------------------------------------------------------------------------
def _read_file(path, cwd):
    if not path:
        return None
    p = path if os.path.isabs(path) else os.path.join(cwd or os.getcwd(), path)
    try:
        if os.path.getsize(p) > 8 * 1024 * 1024:
            return None
        with open(p, encoding='utf-8', errors='replace') as f:
            return f.read()
    except Exception:
        return None


def artifact_texts(tool_input, cwd):
    """Texts of pages a publish would put in front of readers. Non-publish actions and asset uploads -> []."""
    action = (tool_input.get('action') or 'publish').lower()
    if action != 'publish' or tool_input.get('asset'):
        return []
    out = []
    root = tool_input.get('root')
    base = os.path.join(cwd or '', root) if root and not os.path.isabs(root) else (root or cwd)
    fp = tool_input.get('file_path')
    if fp:
        ext = os.path.splitext(fp)[1].lower()
        if ext in ('.html', '.htm', '.md', '.markdown', '.txt'):
            raw = _read_file(fp, cwd)
            if raw:
                out.append((fp, visible_text(raw, ext)))
    files = tool_input.get('files')
    items = []
    if isinstance(files, dict):
        for pub, src in files.items():
            if isinstance(src, str):
                items.append((pub, src))
            elif isinstance(src, dict) and src.get('from'):
                items.append((pub, src['from']))
    elif isinstance(files, list):
        for it in files:
            if isinstance(it, dict) and it.get('path'):
                items.append((it['path'], it['path']))
    for pub, src in items:
        ext = os.path.splitext(pub)[1].lower()
        if ext in ('.html', '.htm', '.md', '.markdown'):
            raw = _read_file(src, base)
            if raw:
                out.append((pub, visible_text(raw, ext)))
    return out


def docs_texts(tool_input):
    """All string values of a Claude Docs call (markdown, payloads) joined."""
    parts = []

    def walk(v):
        if isinstance(v, str):
            if len(v) > 3:
                parts.append(v)
        elif isinstance(v, dict):
            for k, x in v.items():
                if k in ('id', 'kind', 'type', 'opId', 'version', 'object'):
                    continue
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk(tool_input)
    text = '\n'.join(parts)
    return [('Claude Docs', visible_text(text, '.html'))] if text.strip() else []


FENCE_MD = re.compile(r'^ {0,3}(`{3,}|~{3,})\s*(markdown|md|text-for|message)?\s*$', re.I)


def markdown_blocks(message):
    """Contents of ```markdown / ```md fenced blocks in a message."""
    blocks, cur, fence, keep = [], [], None, False
    for line in (message or '').splitlines():
        if fence is None:
            m = re.match(r'^ {0,3}(`{3,}|~{3,})\s*([\w-]*)', line)
            if m:
                fence, keep, cur = m.group(1), m.group(2).lower() in ('markdown', 'md'), []
        else:
            if re.match(r'^ {0,3}' + re.escape(fence[0]) + '{' + str(len(fence)) + r',}\s*$', line):
                if keep and cur:
                    blocks.append('\n'.join(cur))
                fence, keep = None, False
            else:
                cur.append(line)
    return blocks


# --- main --------------------------------------------------------------------------------------------------------------
def handle(data):
    event = data.get('hook_event_name') or ''
    session = data.get('session_id') or ''
    cwd = data.get('cwd') or ''
    if event == 'UserPromptSubmit':
        prompt = data.get('prompt') or ''
        if PROMPT_TOPIC.search(prompt) and (PROMPT_AUDIENCE.search(prompt) or PROMPT_WRITE.search(prompt)):
            return {'hookSpecificOutput': {'hookEventName': 'UserPromptSubmit', 'additionalContext': REMINDER}}
        return None
    if event == 'PreToolUse':
        tool = data.get('tool_name') or ''
        ti = data.get('tool_input') or {}
        if tool == 'Artifact':
            texts = artifact_texts(ti, cwd)
        elif tool.startswith('mcp__') and 'Docs' in tool and any(x in tool for x in ('batch', 'update', 'create')):
            texts = docs_texts(ti)
        else:
            return None
        findings, where = [], []
        for name, text in texts:
            f = scan(text, 'page')
            if f:
                findings.extend(f)
                where.append(os.path.basename(name) or name)
        if not findings:
            return None
        digest = digest_of('\n\0\n'.join(t for _, t in texts))
        if acknowledged(session, digest):
            return None
        remember(session, digest)
        reason = BLOCK_HEAD.format(where='publishing ' + ', '.join(where), items=format_items(findings))
        return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny',
                                       'permissionDecisionReason': reason}}
    if event == 'Stop':
        msg = data.get('last_assistant_message') or ''
        blocks = markdown_blocks(msg)
        if not blocks:
            return None
        findings = []
        for b in blocks:
            findings.extend(scan(b, 'message'))
        if not findings:
            return None
        digest = digest_of('\n\0\n'.join(blocks))
        if acknowledged(session, digest) or stop_loop_skip('cold_reader.py', data):
            remember(session, digest)
            return None
        if not remember(session, digest):
            return None  # cannot record the acknowledgement -> do not risk a block loop
        reason = BLOCK_HEAD.format(where='text for colleagues in a ```markdown block', items=format_items(findings))
        stop_block_mark('cold_reader.py', data)
        return {'decision': 'block', 'reason': reason}
    return None


def _enabled(name):
    """Switch hooks.<name> in .claude/orchestra.json; a settings failure - the default value (enabled)."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import config
        return config.hook_enabled(name)
    except Exception:
        return True


def main():
    if not _enabled('cold_reader'):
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
