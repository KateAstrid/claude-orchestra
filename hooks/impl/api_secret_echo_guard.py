#!/usr/bin/env python3
"""api_secret_echo_guard.py - the response to a request carrying a secret is not printed whole.

PreToolUse (Bash | PowerShell): curl or wget sends a secret from a variable or substitution (header Authorization,
PRIVATE-TOKEN, X-Auth-Token, X-API-Key, Api-Key, Token; -u user:$P; ?token=$T) and
- -v / --trace prints the request headers (any service); or
- the service is a Gitea-style API (Forgejo, Gitea or the `Authorization: token` scheme; more hosts - the key
  api_secret_echo_guard.extra_hosts), and the response body reaches
  the output without -o, redirection or capture; or a pipe into head / tail / cat / tee / less / sed / awk / `jq .`; or
  the message field is printed.
-> permissionDecision "ask" (in bypass - deny, see guard_decision). Not flagged: -o /dev/null, field parsing via
python or jq (except message), masking (redact, sed with a hex pattern), a literal secret in the command text.
Forgejo and Gitea put the received token into the 401 error text, so an error response also counts as a leak.
Never crashes: any error -> exit 0 with no output.
Switch: hooks.api_secret_echo_guard=false.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import guard_decision  # noqa: E402  (bypass mode: ask -> deny, see guard_decision.py)

VAR = r'(?:\$\{?\w+|\$\(|%\w+%|\$env:\w+)'
SECRET_ARG = re.compile(
    r'''(?ix)
    (?:-H|--header)\s*=?\s*["']?\s*
        (?:Authorization|PRIVATE-TOKEN|X-Auth-Token|X-API-Key|Api-Key|Token)\s*:[^"'\n]*?''' + VAR + r'''
  | (?:\s-u|--user)\s*=?\s*["']?[^\s"':]*:''' + VAR + r'''
  | [?&](?:access_)?token=''' + VAR)
HTTP_CLIENT = re.compile(r'(?i)(?:^|[\s;&|(`$])(curl(?:\.exe)?|wget)\b')
SEGMENT_SPLIT = re.compile(r'\n|;|&&|\|\|')
OUTPUT_FILE = re.compile(r'''(?:\s-[a-zA-Z]*o|\s--output|\s-O)\s*=?\s*["']?([^\s"';|)]+)''')
REDIRECT = re.compile(r'''(?<![0-9&>])>\s*["']?([^\s"';|&)]+)''')
VERBOSE = re.compile(r'(?:\s-[a-zA-Z]*v[a-zA-Z]*\b|\s--verbose\b|\s--trace(?:-ascii)?\b)')
RAW_CONSUMER = re.compile(r'^(?:sudo\s+(?:-\w+\s+)*)?(?:head|tail|cat|tee|less|more|sed|awk|xxd|od|strings)\b'
                          r'|^python3?(?:\.exe)?\s+-m\s+json\.tool\b')
PRINT_FILE = r'(?:cat|head|tail|less|more|type|Get-Content|gc|xxd|strings)\b[^\n;|&]*?'
MESSAGE_FIELD = re.compile(r'''(?ix)
    \[\s*\\?["']message\\?["']\s*\]
  | \.get\(\s*\\?["']message\\?["']
  | \bjq\b[^|\n;]*\.message\b''')
ECHO_SERVICE = re.compile(r'(?i)forgejo|gitea|Authorization:\s*token\s')
MASKED = re.compile(r'''(?ix)redact|sed\s+(?:-\w+\s+)*\\?['"]s[/|#]\[0-9a-f''')

REASON = (
    'The command sends a secret from a variable or file (token in a header, -u user:$P, ?token=$T) and prints the whole '
    'response body, the message field or the request headers. Forgejo and Gitea put the received token into the 401 error '
    'text, so an error response can bring the token back into the log. Print only the status code (`-o /dev/null -w '
    '"%{http_code}"`) and the needed fields via python or jq, or mask it (`sed "s/[0-9a-f]\\{8,\\}/<redacted>/g"`). Run it '
    'as is only if the owner agrees.'
)


def jq_whole(consumer):
    """`jq`, `jq .`, `jq -r '.'` print the whole document; `jq .id` does not."""
    tokens = consumer.split()
    if not tokens or tokens[0] != 'jq':
        return False
    filters = [t for t in tokens[1:] if not t.startswith('-')]
    return not filters or filters[0].strip('\'"') == '.'


def split_pipe(call):
    pipe = re.search(r'(?<!\|)\|(?!\|)', call)
    return (call[:pipe.start()], call[pipe.end():], True) if pipe else (call, '', False)


def body_leaks(segment, start, client, later):
    """segment: one simple command holding the HTTP client call at `start`; later: text after the segment."""
    head, tail, pipe = split_pipe(segment[start:])
    target = OUTPUT_FILE.search(head) or REDIRECT.search(head)
    if target:
        name = target.group(1)
        if name in ('-', '/dev/stdout'):
            target = None
        elif name in ('/dev/null', 'NUL', '$null'):
            return False
        else:
            return bool(re.search(PRINT_FILE + re.escape(name), later))
    elif client.lower() == 'wget' and not re.search(r'\s-\w*O', head):
        return False
    if '$(' in segment[:start] or '`' in segment[:start]:
        return False
    if not pipe:
        return True
    consumer = tail.strip()
    return bool(RAW_CONSUMER.match(consumer) or jq_whole(consumer))


def decide(payload):
    tool = payload.get('tool_name') or ''
    command = (payload.get('tool_input') or {}).get('command') or ''
    if tool not in ('Bash', 'PowerShell') or not command or not SECRET_ARG.search(command):
        return None
    if MASKED.search(command):
        return None
    echoing = bool(ECHO_SERVICE.search(command)) or _extra_hosts_match(command)
    leak = echoing and bool(MESSAGE_FIELD.search(command))
    pos = 0
    for segment in SEGMENT_SPLIT.split(command):
        if leak:
            break
        pos = command.find(segment, pos) + len(segment)
        client = HTTP_CLIENT.search(segment)
        if not client or not SECRET_ARG.search(segment):
            continue
        if VERBOSE.search(split_pipe(segment[client.start(1):])[0]):
            leak = True
        elif echoing:
            leak = body_leaks(segment, client.start(1), client.group(1), command[pos:])
    return guard_decision.verdict(payload, REASON) if leak else None


def _extra_hosts_match(command):
    """Own hosts of services that echo the token: api_secret_echo_guard.extra_hosts (list of regexes) in .claude/orchestra.json."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import config
        pats = config.load().get("api_secret_echo_guard.extra_hosts") or []
        return any(re.search(p, command, re.I) for p in pats)
    except Exception:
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
    if not _enabled("api_secret_echo_guard"):
        return 0
    try:
        payload = json.loads(sys.stdin.buffer.read().decode('utf-8-sig', 'replace') or '{}')
        result = decide(payload)
        if result:
            sys.stdout.write(json.dumps(result, ensure_ascii=True))
    except Exception:
        pass
    return 0


if __name__ == '__main__':
    sys.exit(main())
