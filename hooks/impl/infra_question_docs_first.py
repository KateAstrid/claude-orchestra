#!/usr/bin/env python
"""infra_question_docs_first.py - a fact about the environment is asked of the owner only after a docs search (pack 2, 0.7.0).

The owner should not have to answer a question whose answer is already written in the project docs. Stop: the last reply
asks the owner a question about an environment fact (host, network, account, slot, power ...), and the turn (since the
last owner prompt) had no docs search that touched this question -> block once per prompt.

- question: a sentence ending with "?" outside code blocks, quotes, headings and table rows;
- fact: an interrogative word or a state marker together with an infrastructure word or an address/host name;
  confirmations of actions, choices and plans ("install?", "do you want ...") are not facts;
- search = a call to Grep/Glob/Read/Bash/PowerShell/Agent whose text touches the doc markers (infra_question.doc_markers:
  by default docs, CLAUDE.md, README, .claude/errors, memory, Tasks, FINDINGS) and the question keys (address, host name,
  the stem of an infrastructure word). Reading the project's CLAUDE.md is not a search for the answer. A command that
  writes to a document is not a search;
- the message may say where it looked ("nothing in docs and errors about 118.3").

Infrastructure words are extended by the key infra_question.infra_words (a regex). Loop-safe: one block per prompt.
Never crashes. Switch: hooks.infra_question_docs_first=true (off by default).

Contract: the owner and the agent write in Russian, so the question, fact, confirmation, choice and search patterns keep
the Russian forms next to the English ones (English added where it matters; Russian-only morphology stays Russian).
"""
from __future__ import annotations

import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from transcript import is_owner_prompt, read_tail_lines  # noqa: E402  (the shared owner-prompt rule)
from config import stop_block_mark, stop_loop_skip  # noqa: E402

MAX_TEXT = 256 * 1024
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
QUOTE_LINE = re.compile(r"^\s*>")
GUILLEMETS = re.compile(r"«[^»\n]{0,300}»|“[^”\n]{0,300}”|\"[^\"\n]{0,300}\"")
INLINE_CODE = re.compile(r"`([^`\n]*)`")
LABEL = re.compile(r"^(?:вопрос\w*|уточнени\w*|ещё\s+вопрос|еще\s+вопрос|q\d*|question\w*|clarif\w*)(?:\s+к\s+тебе)?\s*:\s*",
                   re.I)
SENT_END = re.compile(r"(?<=[.!?…])\s+")
IP = re.compile(r"(?<![\w.])(?:\d{1,3}\.){1,3}\d{1,3}(?![\w.])")
HOSTNAME = re.compile(r"\b(?:[A-Za-z]+\d{2,}(?:-[A-Za-z0-9]+)*|[A-Za-z]+-[A-Za-z]+\d+)\b")
INFRA_BASE = (
    r"хост\w*|пк|компьютер\w*|комп(?:а|е|у)?|машин\w*|сервер\w*|серверн\w*|ip|айпи|адрес\w*|слот\w*|канал\w*|"
    r"телефон\w*|питани\w*|usb|роутер\w*|маршрутизатор\w*|коммутатор\w*|"
    r"свитч\w*|сет(?:ь|и|ью|ей|ях|евой|евая|евые|евом)|подсет\w*|vlan\w*|vpn|туннел\w*|шлюз\w*|"
    r"учётк\w*|учетк\w*|учётн\w*|учетн\w*|аккаунт\w*|логин\w*|доступ\w*|папк\w*|каталог\w*|диск\w*|домен\w*|порт\w*|"
    r"вм|виртуалк\w*|кластер\w*|бэкап\w*|бекап\w*|"
    r"host|server|subnet|account|login|folder|share|domain|port|router|machine|farm|slot|"
    r"network\w*|device\w*|drive\w*|power|battery|gateway|tunnel\w*|cluster\w*|backup\w*|computer\w*|laptop\w*|pc|"
    r"phone\w*|address\w*|disk\w*|storage|cable\w*|socket\w*|wi-?fi|lan|hostname\w*|virtual\w*|vm|switch|board|plug\w*")
INFRA = re.compile(r"(?<![а-яёa-z])(?:" + INFRA_BASE + r")(?![а-яёa-z])", re.I)
INTERROGATIVE = re.compile(
    r"(?<![а-яё])(?:как(?:ой|ая|ое|ие|ого|ому|ом|ую|им|ими|их)|где|куда|откуда|кто|кому|кем|чей|чья|чьё|чье|чьи|"
    r"сколько|чем|что\s+за|через\s+что|на\s+ч[её]м|к\s+чему|что\s+(?:стоит|подключ\w*|там|сейчас))(?![а-яё])"
    r"|(?<![а-яё])[а-яё]+\s+ли(?![а-яё])|\b(?:which|where|what|whose|who|how\s+many|how\s+much)\b", re.I)
STATE = re.compile(
    r"(?<![а-яё])(?:подключ[её]н\w*|подсоедин[её]н\w*|воткнут\w*|лежит|лежат|стоит|стоят|висит|висят|видит|видят|"
    r"пита(?:ет|ют)ся|запитан\w*|принадлежит|установлен\w*|настроен\w*|находится|находятся|запущен\w*|есть)(?![а-яё])"
    r"|\b(?:(?:is|are)\s+(?:connected|plugged|running|installed|configured|located|powered|set\s+up|on|off)|"
    r"connected|plugged\s+in|installed|configured|located|powered|running|belongs|owned|lives?\s+on|sits?\s+on|points?\s+to)\b",
    re.I)
STATE_OVERRIDE = re.compile(
    r"(?<![а-яё])(?:подключ[её]н\w*|подсоедин[её]н\w*|воткнут\w*|лежит|лежат|висит|висят|видит|видят|"
    r"пита(?:ет|ют)ся|запитан\w*|принадлежит|находится|находятся)(?![а-яё])"
    r"|\b(?:(?:is|are)\s+(?:connected|plugged|powered|located)|connected|plugged\s+in|powered|located|belongs|owned|lives?\s+on)\b",
    re.I)
CONFIRM_START = re.compile(
    r"^\W*(?:можно|давай\w*|разрешаешь|разрешите|согласен|согласна|ок|окей|ok|подтверди\w*|продолж\w*|делаю|делаем|"
    r"делать|ставлю|ставим|ставить|пушить|пушу|коммит\w*|деплои\w*|заносить|занести|перезагруж\w*|перезапуск\w*|"
    r"применя\w*|применить|удаля\w*|удалить|оставля\w*|оставить|начина\w*|начать|отправ\w*|выкатыва\w*|выкатить|"
    r"включа\w*|включить|выключ\w*|нужно\s+ли|надо\s+ли|стоит\s+ли|сделать|переделать|убрать|добавить|записать|"
    r"сохранить"
    r"|(?:can|shall|should)\s+(?:i|we)\b|let'?s\b|go\s+ahead\b|proceed\b|commit\b|push\b|deploy\b|restart\b|reboot\b|"
    r"install\b|apply\b|delete\b|remove\b|do\s+you\s+want\b|want\s+me\s+to\b)(?![а-яё])", re.I)
CHOICE = re.compile(
    r"(?<![а-яё])(?:хочешь|хотите|предпочитаешь|выбираешь|выбираете|выберешь|выберете|решишь|решаешь|да\s+или\s+нет|"
    r"подходит|устраивает|удобно|удобнее|лучше|вариант\w*|ок\s+ли|норм\w*|сделал|сделала|получилось|будет|будут|"
    r"экран\w*)(?![а-яё])|\bclickup\b"
    r"|\b(?:want|prefer|choose|choice|option\w*|variant\w*|would\s+you\s+like|do\s+you\s+want|better|works\s+for\s+you|"
    r"fine\s+with\s+you|screen\w*)\b", re.I)
OWNER_SELF = re.compile(
    r"(?<![а-яё])(?:ты|вы|тебя|тебе|тобой|вас|вам|вами|тво[йяеи]\w*|ваш\w*|[а-яё]+(?:ешь|ёшь|ишь)|"
    r"[а-яё]+(?:ете|ите)(?=\s+ли(?![а-яё])))(?![а-яё])|\b(?:you|your|yours|yourself)\b", re.I)
INFINITIVE = re.compile(r"(?<![а-яё])([а-яё]+(?:ать|ять|еть|ить|уть|ыть|оть|ться|чь|сти|зти))(?![а-яё])", re.I)
NOT_INFINITIVE = {"сеть", "подсеть", "путь", "суть", "память", "пять", "девять", "десять", "опять", "печать", "нить",
                  "треть", "мать", "зять", "кровать", "ртуть", "часть", "есть", "власть", "масть", "весть", "кость",
                  "новости", "части", "сети", "пути", "власти", "области", "скорости", "гости", "кости", "кстати"}
NEED = re.compile(r"(?<![а-яё])нужн(?:о|а|ы|ен)(?![а-яё])", re.I)
WE_VERB = re.compile(
    r"(?<![а-яё])(?:[а-яё]+(?:аем|яем|уем)|берём|берем|ставим|ходим|смотрим|катим|шьём|шьем|пишем|идём|идем|"
    r"едем|ждём|ждем)(?![а-яё])|(?<![а-яё])[а-яё]+(?:ем|ём|им)(?:\s*\?*$|\s+ли(?![а-яё]))", re.I)
# Contract: the agent says it searched the docs / memory and found nothing (Russian phrases kept, English added).
SEARCH_SAID = re.compile(
    r"(?:(?:(?:в|по)\s+(?:[\w.~-]*[\\/])*(?:док(?:ах|ам|и|ов)|документаци\w*|docs|errors|readme|findings|claude\.md)|"
    r"в\s+(?:[\w.~-]*[\\/])*(?:памяти|memory)|"
    r"(?:in|under|per|from)\s+(?:the\s+)?(?:[\w.~-]*[\\/])*(?:documentation|docs|errors|readme|findings|claude\.md|memory)))"
    r"(?:[^?!\n.;:()]|\.(?=\d)){0,80}?"
    r"(?:нет|не\s+наш[её]л|не\s+нашла|не\s+нашлось|не\s+наход|пусто|не\s+записан|не\s+описан|не\s+упомина|ничего"
    r"|\bno\b|\bnot\s+found\b|\bnothing\b|\bmissing\b|\bempty\b|\bnot\s+(?:in|recorded|described|mentioned)\b)", re.I)
SEARCH_TOOLS = {"Grep", "Glob", "Read", "Bash", "PowerShell", "Agent", "Task"}
SEARCH_FIELDS = ("command", "pattern", "path", "file_path", "glob", "prompt")
WRITE_CMD = re.compile(r"\.write(?:_text|_bytes)?\(|\bsed\s+-i|>>?\s*['\"]?[^\s'\"|;&]+\.(?:md|txt|json|csv)\b|"
                       r"\b(?:Set|Add|Out)-(?:Content|File)\b", re.I)
READ_ROUTINE = re.compile(r"CLAUDE\.md\s*$", re.I)
DEFAULT_MARKERS = ["docs", "CLAUDE.md", "README", ".claude/errors", "memory", "Tasks", "FINDINGS"]
BLOCK_MSG = ("OWNER QUESTION ABOUT AN ENVIRONMENT FACT WITHOUT A DOCS SEARCH (hook infra_question_docs_first.py). Caught question: "
             "\"{question}\". This turn had no docs search that touched this question. Such facts are usually already recorded. "
             "Before asking, search yourself (Grep on the question keys{keys}) in the project docs, CLAUDE.md and memory. "
             "Found it - use the answer and do not ask. Not found - ask, and say in the question where you looked.")


def _set_markers(markers):
    global DOC_MARK
    alts = "|".join(re.escape(m.replace("\\", "/")).replace("/", r"[\\/]") for m in markers if m)
    DOC_MARK = re.compile(r"(?:^|[\\/\s\"'`=*])(?:" + alts + r")(?:[\\/\s\"'`*]|$)", re.I) if alts else re.compile(r"(?!)")


DOC_MARK = None


def _prose_lines(text):
    fence = None
    for raw in text.splitlines():
        m = FENCE.match(raw)
        if fence is not None:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not raw.strip()[len(m.group(1)):]:
                fence = None
            continue
        if m:
            fence = m.group(1)
            continue
        s = raw.strip()
        if not s or QUOTE_LINE.match(raw) or s.startswith("#") or s.startswith("|"):
            continue
        yield s


def questions(text):
    out = []
    for line in _prose_lines(text[:MAX_TEXT]):
        line = INLINE_CODE.sub(r"\1", GUILLEMETS.sub(" ", line))
        line = re.sub(r"[*_]{1,3}", "", line).strip()
        if not line.endswith("?"):
            continue
        parts = SENT_END.split(line)
        tail = []
        for part in reversed(parts):
            if not part.rstrip().endswith("?"):
                break
            tail.insert(0, part)
        for q in tail:
            q = LABEL.sub("", re.sub(r"^[\s\-•\d.)]+", "", q).strip()).strip()
            out.append(q)
    return out


def _has_infinitive(q):
    return any(m.group(1).lower() not in NOT_INFINITIVE for m in INFINITIVE.finditer(q))


def is_fact_question(q):
    if len(q) < 8 or len(q) > 400:
        return False
    if CONFIRM_START.search(q) or CHOICE.search(q) or OWNER_SELF.search(q):
        return False
    if not (INFRA.search(q) or IP.search(q) or HOSTNAME.search(q)):
        return False
    if not (INTERROGATIVE.search(q) or STATE.search(q)):
        return False
    if not STATE_OVERRIDE.search(q) and (_has_infinitive(q) or WE_VERB.search(q) or NEED.search(q)):
        return False
    return True


def fact_questions(text):
    if SEARCH_SAID.search(text or ""):
        return []
    return [q for q in questions(text or "") if is_fact_question(q)]


def question_keys(q):
    keys = []
    for ip in (m.group(0) for m in IP.finditer(q)):
        keys.append(ip)
        octets = ip.split(".")
        if len(octets) == 4:
            keys.append(".".join(octets[2:]))
    keys += [m.group(0) for m in HOSTNAME.finditer(q)]
    for m in INFRA.finditer(q):
        w = m.group(0).lower().split()[0]
        keys.append(w[:4] if len(w) >= 5 else w)
    out = []
    for k in keys:
        k = k.lower()
        if k and k not in out:
            out.append(k)
    return out


def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


def doc_search(use):
    if use.get("name") not in SEARCH_TOOLS or not isinstance(use.get("input"), dict):
        return ""
    text = "\n".join(s for k in SEARCH_FIELDS for s in _strings(use["input"].get(k)))
    if not DOC_MARK.search(text) or (use.get("name") in ("Bash", "PowerShell") and WRITE_CMD.search(text)):
        return ""
    return "%s\n%s" % (use.get("name"), text)


def relevant(searches, keys):
    for s in searches:
        if not keys or (s.startswith("Read\n") and not READ_ROUTINE.search(s)):
            return True
        low = s.lower().replace("\\", "")
        for k in keys:
            if len(k) <= 3:
                if re.search(r"(?<![a-zа-яё0-9])" + re.escape(k) + r"(?![a-zа-яё0-9])", low):
                    return True
            elif k in low:
                return True
    return False


def turn_info(lines):
    prompt_id, searches, found = None, [], False
    for line in lines:
        if '"type":"user"' not in line and '"type": "user"' not in line and "tool_use" not in line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        if is_owner_prompt(entry):
            prompt_id, searches, found = entry.get("promptId") or entry.get("uuid"), [], True
            continue
        if entry.get("type") == "assistant" and not entry.get("isSidechain"):
            content = (entry.get("message") or {}).get("content")
            for u in content if isinstance(content, list) else []:
                if isinstance(u, dict) and u.get("type") == "tool_use":
                    s = doc_search(u)
                    if s:
                        searches.append(s)
    return prompt_id, searches, found


def state_file(session_id):
    from config import state_dir
    name = re.sub(r"[^A-Za-z0-9_.-]", "_", session_id)[:100] or "nosession"
    return state_dir() / "infra_question_docs_first" / (name + ".json")


def record_block(session_id, prompt_id):
    path = state_file(session_id)
    try:
        seen = json.loads(path.read_text(encoding="utf-8"))
        seen = seen if isinstance(seen, list) else []
    except Exception:
        seen = []
    if prompt_id in seen:
        return False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps((seen + [prompt_id])[-50:]), encoding="utf-8")
        os.replace(tmp, path)
        return True
    except OSError:
        return None


def main():
    global INFRA
    try:
        import config
        if not config.hook_enabled("infra_question_docs_first"):
            return 0
        cfg = config.load()
        extra = [str(w) for w in cfg.get("infra_question.infra_words") if str(w).strip()]
        if extra:
            INFRA = re.compile(r"(?<![а-яёa-z])(?:" + INFRA_BASE + "|" + "|".join(extra) + r")(?![а-яёa-z])", re.I)
        _set_markers([str(m) for m in cfg.get("infra_question.doc_markers")] or DEFAULT_MARKERS)
        data = json.loads(sys.stdin.buffer.read().decode('utf-8-sig', 'replace') or '{}')
        if not isinstance(data, dict) or data.get("hook_event_name") not in (None, "Stop"):
            return 0
        message = str(data.get("last_assistant_message") or "")
        found_q = fact_questions(message)
        tp = data.get("transcript_path")
        if not found_q or not tp or not os.path.isfile(tp):
            return 0
        prompt_id, searches, found = turn_info(read_tail_lines(tp))
        found_q = [q for q in found_q if not relevant(searches, question_keys(q))]
        if not found_q:
            return 0
        recorded = record_block(str(data.get("session_id") or ""), prompt_id) if (found and prompt_id) else None
        if recorded is False or (recorded is None and stop_loop_skip("infra_question_docs_first.py", data)):
            return 0
        q = found_q[0][:200]
        keys = [m.group(0) for m in IP.finditer(q)] + [m.group(0) for m in HOSTNAME.finditer(q)]
        reason = BLOCK_MSG.format(question=q, keys=(": " + ", ".join(keys[:4])) if keys else "")
        stop_block_mark("infra_question_docs_first.py", data)
        sys.stdout.write(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=True))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
