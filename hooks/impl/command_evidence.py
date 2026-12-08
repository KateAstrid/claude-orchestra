#!/usr/bin/env python
"""command_evidence.py - commands are given to the owner only after a check against two independent sources (pack 2, 0.7.0; off).

Before a command is given (server, router, domain, shell), the current state of the object and the command itself are
checked against two independent sources, and the reply shows it:

    **Cross-check against two sources**
    - State: <source 1>; <source 2>
    - Commands: <source 1>; <source 2>

If there is no second source, the reply says so ("no second source") next to the first one, and the command is called
unverified.

UserPromptSubmit: a prompt about steps, commands, instructions -> reminder.
Stop: the reply of the turn has a command, but no section or an incomplete one -> block (at most twice per prompt; the
second time only if the commands changed). Placeholders like <value> in commands are blocked too: the owner copies the
block as it is.

What counts as a command - by default shell and PowerShell (command_evidence.shell_langs block languages and a built-in
list of tools). Own languages and string patterns (for example, RouterOS) - keys command_evidence.shell_langs and
command_evidence.command_patterns (an example is in the README). Blocks ```text/txt/plaintext are not commands unless
command_evidence.check_text_blocks=true (0.7.3). Switch: hooks.command_evidence=true.
Never crashes: any error -> exit 0.

Contract: the owner writes in Russian, so the section header, the State/Commands lines, the "no second source" phrase
and the placeholder checks keep the Russian wording next to the English ones.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from transcript import is_prompt_boundary, read_tail_lines, iter_entries  # noqa: E402
from config import stop_block_mark, stop_loop_skip  # noqa: E402

MAX_TEXT = 512 * 1024
MAX_BLOCKS_PER_PROMPT = 2
NON_COMMAND_LANGS = {
    "output", "log", "stdout", "console-output", "result", "diff", "patch", "json", "jsonc", "yaml", "yml", "xml",
    "html", "css", "markdown", "md", "ini", "toml", "csv", "mermaid", "js", "javascript", "ts", "typescript", "python",
    "py", "go", "rust", "java", "c", "cpp", "csharp", "cs", "sql", "gdscript", "kotlin", "lua", "dockerfile", "nginx",
    "conf", "text", "txt", "plaintext",
}
# blocks without a command language: skipped by default; command_evidence.check_text_blocks=true - checked as commands
TEXT_LANGS = {"text", "txt", "plaintext"}
PS_VERBS = (
    "Add|Approve|Assert|Backup|Block|Build|Checkpoint|Clear|Close|Compare|Complete|Compress|Confirm|Connect|Convert|"
    "ConvertFrom|ConvertTo|Copy|Debug|Deny|Deploy|Disable|Disconnect|Dismount|Edit|Enable|Enter|Exit|Expand|Export|"
    "Find|ForEach|Format|Get|Grant|Group|Hide|Import|Initialize|Install|Invoke|Join|Limit|Lock|Measure|Merge|Mount|"
    "Move|New|Open|Optimize|Out|Ping|Pop|Protect|Publish|Push|Read|Receive|Redo|Register|Remove|Rename|Repair|"
    "Request|Reset|Resize|Resolve|Restart|Restore|Resume|Revoke|Save|Search|Select|Send|Set|Show|Skip|Sort|Split|"
    "Start|Step|Stop|Submit|Suspend|Switch|Sync|Tee|Test|Trace|Unblock|Undo|Uninstall|Unlock|Unprotect|Unpublish|"
    "Unregister|Update|Use|Wait|Watch|Where|Write")
TOOLS = (
    "sudo|su|ssh|scp|sftp|rsync|curl|wget|systemctl|journalctl|apt|apt-get|yum|dnf|snap|docker|podman|kubectl|helm|"
    "git|gh|npm|npx|pnpm|yarn|pip|pip3|python|python3|node|adb|echo|printf|sed|awk|cat|tee|cd|ln|dd|mount|umount|"
    "reboot|poweroff|shutdown|useradd|usermod|userdel|passwd|nano|vi|vim|export|source|ip|ss|firewall-cmd|certbot|"
    "nginx|rm|mv|cp|chmod|chown|mkdir|touch|kill|pkill|killall|service|ufw|iptables|nft|tar|unzip|zip|crontab|"
    "openssl|ping|nslookup|dig|netsh|ipconfig|reg|sc|net|dism|sfc|certutil|winget|choco|msiexec|taskkill|bcdedit|"
    "schtasks|icacls|takeown|robocopy|xcopy|del|rd|rmdir|mklink|setx|cmd|powershell|pwsh|wsl|winrm|manage-bde")
BASE_COMMAND = (r"^\s*(?:(?i:(?:" + PS_VERBS + r")-[a-z][a-z0-9]+\b)(?!\s*:)|\$[A-Za-z_][A-Za-z0-9_:]*\s*=(?!=)|"
                r"&\s*[\"'$.\w]|\.{1,2}[\\/][\w.\\/-]+|(?i:(?:" + TOOLS + r")(?:\.exe|\.cmd|\.bat)?)(?=\s|$)(?!\s*[=:(]))")
ARROWS = re.compile(r"→|->|=>|←|<-|►")
BARE_TOOL = re.compile(r"^\s*(?i:(?:" + TOOLS + r")(?:\.exe|\.cmd|\.bat)?)(?=\s|$)")
PROMPT_PREFIX = re.compile(r"^\s*(?:PS(?: [A-Za-z]:\\[^>]*)?>|[A-Za-z]:\\[^>]*>|\$(?=\s))\s*")
OUTPUT_LINE = re.compile(r"^\s*(?:Flags:|Columns:|;;;|-{3,}|={3,}|\d+\s+[A-Z]?\s|PASS\b|FAIL\b|"
                         r"[A-Z][A-Za-z ]+\s{2,}[A-Z][A-Za-z ]+$)")
QUOTE_PREFIX = re.compile(r"^\s*(?:>\s?)+")
FENCE = re.compile(r"^\s*(`{3,}|~{3,})\s*([^\s`]*)[^\n]*$")
INLINE_CODE = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")
# Contract: the cue words in the owner's prompts (Russian kept; English added to the run/execute/paste/type cue).
INLINE_CUE = re.compile(
    r"(?<![а-яё])(?:выполни|запусти|введи|вставь|набери|скопируй|пропиши|наберите|выполните|запустите|введите|"
    r"вставьте|скопируйте|пропишите)(?:те)?(?![а-яё])|\b(?:run|execute|paste|type)\b", re.I)
# Contract: the section header in the reply - Russian "Проверка по двум источникам" or English "cross-check against two sources".
HEADER = re.compile(r"провер\w{0,20}\s+по\s+двум\s+(?:независим\w{0,10}\s+)?источник"
                    r"|(?:cross-?check\w*|verif\w*|check\w*)\s+(?:by|against|with|from|using)\s+two\s+(?:independent\s+)?sources?",
                    re.I)
HEADER_NEGATION = re.compile(r"не\s+(?:провод|нужн|дела|выполн|провер)|отсутств"
                             r"|\bnot\s+(?:done|needed|performed|checked|run)\b|\bmissing\b|\babsent\b|\bno\s+cross-?check\b", re.I)
SECTION_WINDOW = 8
STATE_LINE = re.compile(r"^[\s>*_\-•]*(?:состояни\w*|state)\**\s*[:—–-]\s*(.+)$", re.I)
CMD_LINE = re.compile(r"^[\s>*_\-•]*(?:команд\w*|commands?)\**\s*[:—–-]\s*(.+)$", re.I)
NO_SECOND = re.compile(r"втор\w{0,10}\s+(?:независим\w{0,10}\s+)?источник\w{0,5}\s+нет|без\s+второго\s+источника|"
                       r"не\s+проверен\w{0,5}\s+вторым"
                       r"|\bno\s+second\s+(?:independent\s+)?source\b|\bwithout\s+(?:a\s+)?second\s+source\b"
                       r"|\bnot\s+verified\s+by\s+a\s+second\b", re.I)
UNVERIFIED = re.compile(r"непровер\w*|не\s+проверен|\bunverified\b|\bnot\s+verified\b", re.I)
PLACEHOLDER = re.compile(r"<\s*(?:ист|source|src)[^>]*>|ист(?:очник)?\.?\s*\d", re.I)
ONLY_PLACEHOLDER = re.compile(r"^\W*<[^>]*>\W*$")
WORD4 = re.compile(r"[^\W_]{4,}")
CMD_PLACEHOLDER = re.compile(
    r"<[^\s<>=&|/\\$(][^<>\n]{0,58}[^\s<>=]>|<[^\s<>=&|/\\$(]>"
    r"|(?<![A-Za-z0-9_])(?:SET|CHANGE|YOUR|PASTE|REPLACE|INSERT|ENTER|PUT)_[A-Z0-9_]+(?![A-Za-z0-9_])"
    r"|(?<![A-Za-z0-9_])CHANGE_?ME(?![A-Za-z0-9_])")
# Contract: the prompt topics - Russian words kept, English ones added.
PROMPT_TOPIC = re.compile(
    r"(?<![а-яёa-z])(?:команд(?:а|ы|у|е|ой|ами|ах|ам)?(?![а-яё])|инструкц|шаг|дальше|следующ|что\s+делать|погнали|"
    r"давай|выполн|настро[йи]|сделай|сделал|готово|продолж|почин|исправ|запуст|введ|вставил|блок\b|скрипт|"
    r"как\s+(?:открыть|починить|исправить|включить|выключить|добавить|удалить|настроить))"
    r"|^\s*(?:го|ок|да|next|continue)\s*[.!?]*\s*$|\b(?:command|step|script|run|fix|how\s+(?:do|to))\b"
    r"|\b(?:instructions?|configure|install|paste|enable|disable)\b", re.I)
REMINDER = ("COMMAND CHECK (hook command_evidence.py): before giving a command or deciding what to do next, check the state "
            "of the object against TWO INDEPENDENT sources (a live read, the log, the owner's output), and the command itself "
            "(the manufacturer's documentation + a second source). In a reply with commands, a section \"**Cross-check against "
            "two sources**\" with the lines \"- State: <src 1>; <src 2>\" and \"- Commands: <src 1>; <src 2>\" right under the "
            "heading. No second source - say so (\"no second source\") and call the command unverified. Output and file contents "
            "go in a ```output block: it is not treated as a command.")
BLOCK_MSG = ("COMMAND CHECK: the reply of this turn has commands to run, but no complete section \"Cross-check against two "
             "sources\". {detail} Before finishing: (1) read the state of the object live and confirm it with a second "
             "independent source; (2) check the syntax and meaning of each command against the documentation and a second "
             "source; (3) add the heading \"**Cross-check against two sources**\" and right under it the lines \"- State:\" and "
             "\"- Commands:\" with two real sources separated by \";\". If there is no second source - name the first one, write "
             "\"no second source\", and call the command unverified. Output and file contents - in a ```output block.")


def _shell_langs():
    try:
        import config
        return {str(x).lower() for x in config.load().get("command_evidence.shell_langs")}
    except Exception:
        return {"bash", "sh", "shell", "powershell", "pwsh", "ps1", "cmd", "bat"}


def _extra_patterns():
    try:
        import config
        return [re.compile(p, re.I) for p in config.load().get("command_evidence.command_patterns")]
    except Exception:
        return []


COMMAND_LINE = re.compile(BASE_COMMAND)
SHELL_LANGS = set()
EXTRA = []
CHECK_TEXT = False


def _skip_lang(lang):
    if lang in TEXT_LANGS and CHECK_TEXT:
        return False
    return lang in NON_COMMAND_LANGS


def code_blocks(text):
    blocks, lang, body, fence = [], None, [], None
    for raw in text.splitlines():
        line = QUOTE_PREFIX.sub("", raw)
        m = FENCE.match(line)
        if fence is None:
            if m:
                fence, lang, body = m.group(1), (m.group(2) or "").lower(), []
        else:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not m.group(2):
                blocks.append((lang, body))
                fence, lang, body = None, None, []
            else:
                body.append(line)
    if fence is not None and body:
        blocks.append((lang, body))
    return blocks


def prose_lines(text):
    out, fence = [], None
    for raw in text.splitlines():
        line = QUOTE_PREFIX.sub("", raw)
        m = FENCE.match(line)
        if fence is None:
            if m:
                fence = m.group(1)
            else:
                out.append(line)
        elif m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not m.group(2):
            fence = None
    return out


def looks_like_command(line):
    line = PROMPT_PREFIX.sub("", line, count=1)
    if any(rx.search(line) for rx in EXTRA):
        return True
    if not COMMAND_LINE.match(line):
        return False
    return not (BARE_TOOL.match(line) and ARROWS.search(line))


def _block_commands(lang, body):
    if lang in SHELL_LANGS:
        return [ln for ln in body if ln.strip() and not ln.strip().startswith("#") and not OUTPUT_LINE.match(ln)]
    return [ln for ln in body if looks_like_command(ln)]


def command_lines(text):
    out = []
    for lang, body in code_blocks(text):
        if _skip_lang(lang):
            continue
        out += _block_commands(lang, body)
    for line in prose_lines(text):
        if INLINE_CUE.search(INLINE_CODE.sub(" ", line)):
            out += [s for s in INLINE_CODE.findall(line) if looks_like_command(s)]
    return out


def command_snippets(text):
    found = []
    for lang, body in code_blocks(text):
        if not _skip_lang(lang) and _block_commands(lang, body):
            found.append("\n".join(body))
    for line in prose_lines(text):
        if INLINE_CUE.search(INLINE_CODE.sub(" ", line)):
            found += [s for s in INLINE_CODE.findall(line) if looks_like_command(s)]
    return found


def placeholder_problem(text):
    hits = []
    for line in command_lines(text):
        for m in CMD_PLACEHOLDER.finditer(line):
            if m.group(0) not in hits:
                hits.append(m.group(0))
    if not hits:
        return ""
    return ("A placeholder instead of a value is in the command: " + ", ".join(hits[:5]) + ". The owner copies the block as a "
            "whole, and the placeholder goes to the device literally. Give a ready string with the real value; a secret - not "
            "in the chat, but as a line in a file or a field in the interface.")


def source_items(rest):
    items, seen = [], set()
    for p in re.split(r"\s*;\s*", rest.strip()):
        p = p.strip(" .,*_")
        if NO_SECOND.search(p) or PLACEHOLDER.search(p) or ONLY_PLACEHOLDER.match(p) or not WORD4.search(p):
            continue
        if p.casefold() not in seen:
            seen.add(p.casefold())
            items.append(p)
    return items


def line_ok(line_text, rest, full_text):
    n = len(source_items(rest))
    return n >= 2 or (n >= 1 and bool(NO_SECOND.search(line_text)) and bool(UNVERIFIED.search(full_text)))


def evidence_problem(text):
    lines = text.splitlines()
    headers = [i for i, ln in enumerate(lines) if HEADER.search(ln) and not HEADER_NEGATION.search(ln)]
    if not headers:
        return 'The "Cross-check against two sources" header is missing.'
    for h in headers:
        state_ok = cmd_ok = False
        for ln in lines[h + 1:h + 1 + SECTION_WINDOW]:
            m = STATE_LINE.match(ln)
            if m and line_ok(ln, m.group(1), text):
                state_ok = True
            m = CMD_LINE.match(ln)
            if m and line_ok(ln, m.group(1), text):
                cmd_ok = True
        if state_ok and cmd_ok:
            return ""
    return ("The header is there, but right under it there are no \"- State: ...; ...\" and \"- Commands: ...; ...\" lines "
            "with two real sources in each (placeholders like <source 1> do not count).")


def current_turn(lines):
    texts, found_boundary, prompt_id = [], False, None
    for entry in iter_entries(lines):
        if is_prompt_boundary(entry):
            texts, found_boundary, prompt_id = [], True, entry.get("promptId")
            continue
        if entry.get("type") == "assistant" and not entry.get("isSidechain"):
            content = (entry.get("message") or {}).get("content")
            if isinstance(content, list):
                parts = [str(c["text"]) for c in content if isinstance(c, dict) and c.get("type") == "text" and c.get("text")]
                if parts:
                    texts.append("\n".join(parts))
    if not found_boundary and texts:
        texts = texts[-1:]
    return "\n".join(texts), prompt_id


def state_file(session_id):
    from config import state_dir
    name = re.sub(r"[^A-Za-z0-9_.-]", "_", session_id)[:100] or "nosession"
    return state_dir() / "command_evidence" / (name + ".json")


def load_state(session_id):
    try:
        with open(state_file(session_id), encoding="utf-8") as f:
            state = json.load(f)
        return state if isinstance(state, dict) else {}
    except Exception:
        return {}


def save_state(session_id, state):
    path = state_file(session_id)
    if len(state) > 50:
        for k in list(state)[:-50]:
            state.pop(k, None)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(state), encoding="utf-8")
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def signature(snippets):
    return hashlib.sha1("\n\x00".join(sorted(snippets)).encode("utf-8", errors="replace")).hexdigest()


def main():
    global SHELL_LANGS, EXTRA, CHECK_TEXT
    try:
        import config
        if not config.hook_enabled("command_evidence"):
            return 0
        SHELL_LANGS, EXTRA = _shell_langs(), _extra_patterns()
        CHECK_TEXT = bool(config.load().get("command_evidence.check_text_blocks"))
        data = json.loads(sys.stdin.buffer.read().decode('utf-8-sig', 'replace') or '{}')
        if not isinstance(data, dict):
            return 0
        event = data.get("hook_event_name")
        if event == "UserPromptSubmit":
            if PROMPT_TOPIC.search(str(data.get("prompt") or "")):
                sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                                                   "additionalContext": REMINDER}}, ensure_ascii=True))
            return 0
        if event != "Stop":
            return 0
        last = str(data.get("last_assistant_message") or "")
        text, prompt_id = "", None
        tp = data.get("transcript_path")
        try:
            if tp and os.path.isfile(tp):
                text, prompt_id = current_turn(read_tail_lines(tp))
        except Exception:
            text, prompt_id = "", None
        text = "\n".join(t for t in (text, last) if t)[-MAX_TEXT:]
        session_id = str(data.get("session_id") or "")
        active = stop_loop_skip("command_evidence.py", data)
        if not text or (not prompt_id and active):
            return 0
        snippets = command_snippets(text)
        if not snippets:
            return 0
        holes = placeholder_problem(text)
        problem = evidence_problem(text)
        if not problem and not holes:
            return 0
        if prompt_id:
            # at most two blocks per prompt; a repeat only if the commands changed
            state = load_state(session_id)
            rec = state.get(prompt_id) if isinstance(state.get(prompt_id), dict) else {}
            sig = signature(snippets)
            count = rec.get("n") if isinstance(rec.get("n"), int) else 0
            if count >= MAX_BLOCKS_PER_PROMPT or rec.get("sig") == sig:
                return 0
            state.pop(prompt_id, None)
            state[prompt_id] = {"n": count + 1, "sig": sig}
            if not save_state(session_id, state) and active:
                return 0
        reason = BLOCK_MSG.format(detail=problem) if problem else ""
        if holes:
            reason = (reason + " " if reason else "") + "PLACEHOLDERS IN COMMANDS: " + holes
        stop_block_mark("command_evidence.py", data)
        sys.stdout.write(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=True))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
