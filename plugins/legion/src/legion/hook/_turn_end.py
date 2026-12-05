# The turn-end hook: blocks the overseer's turn once while a run has no wait or is not collected.
# Anything unclear allows the turn to end.

import json
from collections.abc import Mapping
from pathlib import Path

from legion.core._home import find_repo_root, resolve_directory
from legion.core._run import is_member
from legion.services.dispatch import attention, attention_reason
from legion.services.repository import _lease

TURN_END_EVENTS = {"Stop", "agentStop"}


def turn_end(text: str, home: Path, environment: Mapping[str, str]) -> str:
    try:
        answer = _decide(text, home, environment)
    except Exception:
        answer = {}
    return json.dumps(answer, separators=(",", ":"))


def _decide(text: str, home: Path, environment: Mapping[str, str]) -> dict[str, str]:
    event = json.loads(text)
    if not isinstance(event, dict) or is_member(environment):
        return {}
    # A missing or non-boolean guard allows, so only an explicit first stop can block.
    if event.get("stop_hook_active") is not False or event.get("agent_id"):
        return {}
    if event.get("hook_event_name", "Stop") not in TURN_END_EVENTS:
        return {}
    cwd = event.get("cwd")
    repo = find_repo_root(resolve_directory(Path(cwd if isinstance(cwd, str) and cwd else Path.cwd())))
    session = event.get("session_id")
    if _lease.state(repo, codex_thread=session if isinstance(session, str) else "").state != "yours":
        return {}
    reason = attention_reason(attention(home, repo))
    return {"decision": "block", "reason": reason} if reason else {}
