#!/usr/bin/env python
"""disk_space_evidence.py - free and used disk space is stated only from a measurement made in this turn.

Stop: a sentence of the last reply talks about disk space (free / full / "space" next to a disk, drive letter, partition,
datastore or a size in GB), and the current turn (after the last owner prompt) has no call that measures space (df, du,
Get-PSDrive, Get-Volume, Win32_LogicalDisk, fsutil volume, lsblk ...) -> block once.
Numbers with the measurement time and references to the measurement pass. Loop-safe via stop_hook_active. Never crashes.
Switch: hooks.disk_space_evidence=false (off by default).

Contract: the replies are checked in Russian and English (SPACE / DISK / INTENT / CITED patterns list both).
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from config import stop_block_mark, stop_loop_skip  # noqa: E402

SPACE = re.compile(r"свободн\w*|заполн(?:ен\w*|ил\w*|ял\w*|ит\w*)|забит\w*|\bмест[оа]\b|\bfree\s+space\b|"
                   r"\bdisk\s+(?:is\s+)?full\b|\bout\s+of\s+(?:disk\s+)?space\b", re.I)
DISK = re.compile(r"\bдиск\w*|\b[C-Z]:(?![\\/]\w)|datastore|\bdisk\b|\bvolume\b|"
                  r"свободн\w*\s+\d+(?:[.,]\d+)?\s*(?:ГБ|ТБ|GB|TB)\b", re.I)
MEMORY = re.compile(r"памят\w*|\bRAM\b|\bmemory\b|ОЗУ|свободн\w*\s+[\w-]*(?:диск|отсек|слот)\w*", re.I)
INTENT = re.compile(r"\?\s*\**\s*$|провер\w*|посмотр\w*|смотрим|спрош\w*|спрос\w*|узна\w*|замерю|считать", re.I)
CITED = re.compile(r"\b\d{1,2}:\d{2}\b|\b\d{1,2}\.\d{1,2}(?:\.\d{2,4})?\b|\b20\d\d-\d\d-\d\d\b|замер\w*|\bdf\b|"
                   r"Get-PSDrive|Get-Volume", re.I)
MEASURE = re.compile(r"\bdf\b|\bdu\s+-|Get-PSDrive|Get-Volume|Win32_LogicalDisk|Get-Disk\b|fsutil\s+volume|\blsblk\b|"
                     r"\bncdu\b|statvfs|disk_usage|DriveInfo", re.I)

REASON = ("DISK SPACE: the reply talks about disk space, but this turn has no measurement (df, Get-PSDrive, Get-Volume ...). "
          "Numbers come from a live read: measure and give them with the measurement time, or drop the claim about space.")


def space_sentences(text):
    found = []
    for sentence in re.split(r"(?<=[.!?\n])\s+", text or ""):
        if SPACE.search(sentence) and DISK.search(sentence) and not MEMORY.search(sentence) \
                and not CITED.search(sentence) and not INTENT.search(sentence):
            found.append(sentence.strip())
    return found


def turn_measured(lines):
    from transcript import is_prompt_boundary, iter_entries
    measured = False
    for entry in iter_entries(lines):
        if is_prompt_boundary(entry):
            measured = False
            continue
        if entry.get("type") != "assistant" or entry.get("isSidechain"):
            continue
        content = (entry.get("message") or {}).get("content")
        if not isinstance(content, list):
            continue
        for c in content:
            if isinstance(c, dict) and c.get("type") == "tool_use" and \
                    MEASURE.search(json.dumps(c.get("input") or {}, ensure_ascii=False)):
                measured = True
    return measured


def main():
    try:
        import config
        if not config.hook_enabled("disk_space_evidence"):
            return 0
        from transcript import read_tail_lines
        data = json.loads(sys.stdin.buffer.read().decode('utf-8-sig', 'replace') or '{}')
        if data.get("hook_event_name") not in (None, "Stop", "SubagentStop") or stop_loop_skip("disk_space_evidence.py", data):
            return 0
        hits = space_sentences(data.get("last_assistant_message") or "")
        if not hits:
            return 0
        tp = data.get("transcript_path")
        if not (tp and os.path.isfile(tp)):
            return 0
        if turn_measured(read_tail_lines(tp)):
            return 0
        reason = REASON + " Phrases: " + " | ".join(h[:140] for h in hits[:3])
        stop_block_mark("disk_space_evidence.py", data)
        sys.stdout.write(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=True))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
