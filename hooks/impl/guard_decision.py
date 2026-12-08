#!/usr/bin/env python3
"""guard_decision.py - shared verdict for guard hooks that leave a command to the owner's decision.

A PreToolUse "ask" opens a confirmation window, except in bypassPermissions mode: there Claude Code runs the command
at once. Observed on session transcripts: in bypass sessions every "ask" of the root guards and of project
validate-bash hooks was followed by the command's own result within seconds and no confirmation record in between;
the docs on bypass mode list no exception for a hook "ask". So the guards were decorations in bypass mode.

verdict(payload, reason): outside bypass mode -> native "ask" (unchanged). In bypass mode -> "deny" with the reason and
the way out: ask the owner in chat, and after an explicit "yes" for this very action repeat the command with the
comment `# owner-approved` (a comment in both bash and PowerShell, so it changes nothing in the command). A command
that carries the marker passes in bypass mode. Used by the root guards and by dispatch.py for project hooks.
"""
import re

MARKER = '# owner-approved'
MARKER_RE = re.compile(r'#\s*owner-approved\b')
COMMAND_TOOLS = ('Bash', 'PowerShell', 'Monitor')

BYPASS_NOTE = (
    ' The bypassPermissions mode shows no confirmation window, so the command is stopped, not put to a question. '
    'Ask the owner in chat, naming this exact action. The owner\'s explicit "yes" in his last message (within '
    '{minutes} minutes) that names the paths lifts the stop: then the same command with the comment '
    '`# owner-approved` appended passes. Without such a message, do not add the marker.'
)
EDIT_NOTE = (
    ' The bypassPermissions mode shows no confirmation window, so the change is stopped, not put to a question. '
    'Ask the owner in chat, naming this exact change.'
)


def bypass(payload):
    return (payload or {}).get('permission_mode') == 'bypassPermissions'


def approved(payload):
    return bool(MARKER_RE.search(str(((payload or {}).get('tool_input') or {}).get('command') or '')))


def marker_allowed(payload, cfg=None):
    """The marker lifts an "ask" decision only when guard.owner_approved_bypass is true AND the owner's recent yes
    in the transcript names every path of the command (owner_approval.py, 0.10.23). No target - the yes alone."""
    try:
        import config
        import owner_approval
        cfg = cfg or config.load()
        if not cfg.get("guard.owner_approved_bypass"):
            return False
        command = str(((payload or {}).get('tool_input') or {}).get('command') or '')
        return owner_approval.approved(payload, cfg, owner_approval.command_paths(command), command=command)
    except Exception:
        return False


def verdict(payload, reason, marker_hint=True):
    """-> hook output dict for a command the owner must decide on, or None when the owner's evidence lets it through.
    The marker lifts only "ask the owner" decisions (see marker_allowed). The hard bans of guard.py are never lifted.
    marker_hint=False - the action is not a command (an Edit): the text gives no marker advice."""
    if bypass(payload):
        if marker_hint and approved(payload) and marker_allowed(payload):
            _consume(payload)
            return None
        note = BYPASS_NOTE.replace('{minutes}', _minutes()) if marker_hint else EDIT_NOTE
        return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny',
                                       'permissionDecisionReason': reason + note}}
    return ask(reason)


def ask(reason):
    """Native "ask": the confirmation window is the owner's answer to this one command."""
    return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'ask',
                                   'permissionDecisionReason': reason}}


def _consume(payload):
    """The owner's yes is spent by the command it lifted (one command per yes, owner_approval.consume)."""
    try:
        import config
        import owner_approval
        owner_approval.consume(payload, config.load())
    except Exception:
        pass


def _minutes():
    try:
        import config
        return str(config.load().get("guard.owner_approval_minutes"))
    except Exception:
        return "30"
