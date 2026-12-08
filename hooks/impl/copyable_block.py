#!/usr/bin/env python
"""copyable_block.py - text the owner will copy is given in a code block (package 2, 0.7.0; off by default).

A message to a colleague or an agent, a letter, a post, a config line, a value to paste - everything that is copied
goes into ```: the code block gives a copy button, while a '>' quote and prose copy badly and lose line breaks.

UserPromptSubmit: a prompt about a message, reply, text, letter -> a reminder.
Stop: in the last answer, outside code blocks, there is either a '>' quote of QUOTE_RUN_MIN lines in a row, or a lead-in
to a text for passing on ("Message for X:", "Written for: ... to the chat") with no code block after it -> block once per prompt.
Only the last answer is checked (intermediate notes are not blocked). Never fails.
Switch: hooks.copyable_block=true.

The trigger words are matched in English and in Russian (the owner's own wording, accepted as well).
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from config import stop_block_mark, stop_loop_skip  # noqa: E402

QUOTE_RUN_MIN = 3
QUOTE_MARK = re.compile(r"^ {0,3}>[ ]?")
FENCE_OPEN = re.compile(r"^ {0,3}(?:(`{3,})[^`]*|(~{3,}).*)$")
FENCE_CLOSE = re.compile(r"^ {0,3}(`{3,}|~{3,})\s*$")
WRITTEN_FOR = re.compile(
    r"^[\s>*_]*(?:written\s+for|написано\s+для|для\s+кого)\s*:[^\n]{0,200}?"
    r"\b(?:сообщени\w*|ответ(?:а|ом)?|письм\w*|пост|в\s+чат|вставк\w*|(?:с|пере)?копир\w*|пересл\w*|перешл\w*|"
    r"message|reply|e-?mail|chat|paste|slack|telegram|letter|post|forward\w*|copy\w*)\b", re.I)
LEAD_IN = re.compile(
    r"^(?=[^\n]{0,160}:[\s*_]*$)(?![^\n]*\b(?:отправлен|доставлен|получен|прочитан|пришл|ушл)\w*)"
    r"(?![^\n]*\b(?:sent|delivered|received|arrived)\b)[\s>*_#-]*(?:"
    r"(?:перешли|перешлите|отправь|отправьте|скопируй|скопируйте|вставь|вставьте)\b"
    r"|(?:сообщение|письмо|текст\s+(?:письма|сообщения|ответа|обращения|для)|ответ\s+(?:для|агенту|коллеге))\b"
    r"|(?:forward|send|copy|paste)\s+(?:this|the\s+(?:following|text|message|reply|email|letter)|it)\b"
    r"|[^\n]*\b(?:текст\w{0,3}|сообщени\w*|письм\w*|ответ(?:а)?)\b[^\n]*"
    r"\b(?:для|вставлять|вставки|переслать|отправки|копирования)\b"
    r"|[^\n]*\b(?:text|message|reply|letter|e-?mail|draft)\b[^\n]*\b(?:for|paste|copy|forward)\b"
    r"|[^\n]*ready\s+to\s+paste)", re.I)
PROMPT_TOPIC = re.compile(
    r"(?<![а-яё])(?:ответ\w{0,3}\s+(?:для|агенту|коллег|ему|ей)|сообщени|письм|текст|подготов|скинь|"
    r"перешл|пересл|(?:с|пере)?копир|вставк|шаблон|объявлени|пост(?![а-яё]))"
    r"|\b(?:message|reply|e-?mail|draft|paste|letter|post|copy|forward|template|announcement|text\s+for)\b", re.I)
REMINDER = ("TEXT TO COPY (hook copyable_block.py): everything the owner will copy (a message, letter, post, config line, "
            "value, command) - give it in a ``` code block: text - ```markdown, commands - a block with the shell language. "
            "Not as a '>' quote and not as prose. Explanations for the owner - outside the block.")
BLOCK_MSG = ("TEXT TO COPY IS NOT IN A BLOCK (hook copyable_block.py): {detail} The owner copies such texts with the copy "
             "button of a code block; from a quote or prose that is inconvenient, and line breaks are lost. Before finishing, "
             "move the text to copy into a ```markdown block (commands - into a block with the shell language); keep the "
             "lead-in and explanations outside the block. If the quote is not a text to copy but an analysis of someone's "
             "words, cut it to 1-2 lines.")


def strip_quotes(line, limit=None):
    depth = 0
    while limit is None or depth < limit:
        m = QUOTE_MARK.match(line)
        if not m:
            break
        depth, line = depth + 1, line[m.end():]
    return depth, line


def scan(text):
    fence = None
    for raw in text.splitlines():
        depth, body = strip_quotes(raw)
        if fence is not None:
            ch, n, fdepth = fence
            if depth < fdepth:
                fence = None
            else:
                m = FENCE_CLOSE.match(strip_quotes(raw, fdepth)[1])
                if m and m.group(1)[0] == ch and len(m.group(1)) >= n:
                    fence = None
                yield raw, depth, True
                continue
        m = FENCE_OPEN.match(body)
        if m:
            marker = m.group(1) or m.group(2)
            fence = (marker[0], len(marker), depth)
            yield raw, depth, True
        else:
            yield raw, depth, False


def problem(text):
    best = run = 0
    pending = False
    for line, depth, fenced in scan(text):
        run = run + 1 if depth and not fenced else 0
        best = max(best, run)
        if fenced:
            pending = False
        elif WRITTEN_FOR.search(line) or LEAD_IN.search(line):
            pending = True
    if best >= QUOTE_RUN_MIN:
        return f"the answer has a '>' quote of {best} lines in a row outside a code block."
    if pending:
        return "the answer has a lead-in to a text for passing on, but no code block follows it."
    return ""


def state_file(session):
    from config import state_dir
    name = re.sub(r"[^A-Za-z0-9_.-]", "_", session)[:100] or "nosession"
    return state_dir() / "copyable_block" / (name + ".json")


def record_block(session, prompt_id):
    """True - the first block for this prompt; False - already blocked; None - the state cannot be written."""
    path = state_file(session)
    try:
        seen = json.loads(path.read_text(encoding="utf-8"))
        seen = seen if isinstance(seen, list) else []
    except Exception:
        seen = []
    if prompt_id in seen:
        return False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps((seen + [prompt_id])[-50:]), encoding="utf-8")
        os.replace(tmp, path)
        return True
    except OSError:
        return None


def main():
    try:
        import config
        if not config.hook_enabled("copyable_block"):
            return 0
        from transcript import is_prompt_boundary, read_tail_lines, iter_entries
        data = json.loads(sys.stdin.buffer.read().decode('utf-8-sig', 'replace') or '{}')
        if not isinstance(data, dict):
            return 0
        event = data.get("hook_event_name")
        if event == "UserPromptSubmit":
            if PROMPT_TOPIC.search(str(data.get("prompt") or "")):
                out = {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": REMINDER}}
                sys.stdout.write(json.dumps(out, ensure_ascii=True))
            return 0
        if event != "Stop":
            return 0
        detail = problem(str(data.get("last_assistant_message") or ""))
        if not detail:
            return 0
        prompt_id = None
        tp = data.get("transcript_path")
        if tp and os.path.isfile(tp):
            for entry in reversed(list(iter_entries(read_tail_lines(tp)))):
                if is_prompt_boundary(entry):
                    prompt_id = entry.get("promptId")
                    break
        recorded = record_block(str(data.get("session_id") or ""), prompt_id) if prompt_id else None
        if recorded is False or (recorded is None and stop_loop_skip("copyable_block.py", data)):
            return 0
        stop_block_mark("copyable_block.py", data)
        sys.stdout.write(json.dumps({"decision": "block", "reason": BLOCK_MSG.format(detail=detail)}, ensure_ascii=True))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
