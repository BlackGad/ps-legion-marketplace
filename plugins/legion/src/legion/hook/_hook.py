# The session-start hook gives a Legion launch its first instruction.
# Every session waits for it, so it uses only the standard library and the stdlib-only launch modules.

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Optional, TextIO

from legion.core._launch_record import (
    LAUNCH_ID,
    GuardianLaunch,
    hook_rule,
    is_member,
    read_guardian_launch,
)

if TYPE_CHECKING:
    from legion.services.sessions._session_store import SessionStore

MEMBER = (
    "legion: you are a legion member. Read the current staged brief named by LEGION_TASK to the end and follow its instructions. "
    "A reopened session gets a new task and a new brief. If LEGION_TASK is unset, load the legion-member skill. "
    "Do not load legion-overseer. A summoned unit cannot summon: never start other agents. "
    "Read installed skills and plugin files in place. Keep interactive programs, real agent CLIs, credentials, session history, and other accounts' folders off-limits."
)
FAILURE = "Legion could not read the launch. Tell the owner and do not act as a Guardian."


def main(argv: list[str]) -> int:
    began = time.time()
    if argv[-2:] in (["--format", "turn-start"], ["--format", "turn-end"]):
        # Silent, and a failure never holds back a prompt.
        with suppress(Exception):
            if found := guardian_launch(os.environ):
                from legion.core._launch_writer import mark_turn

                working = argv[-1] == "turn-start"
                mark_turn(*found, session_input(sys.stdin), working=working, began=began if working else None)
        return 0
    as_json = argv[-2:] == ["--format", "context-json"]
    try:
        text = mode_text(os.environ, session_input(sys.stdin))
    except Exception:
        text = FAILURE  # Mode detection must never stop a session from starting.
    if as_json:
        write_line(json.dumps({"additionalContext": text}, separators=(",", ":")) if text else "{}")
    elif text:
        write_line(text)
    return 0


def write_line(text: str) -> None:
    sys.stdout.buffer.write((text + "\n").encode("utf-8", errors="replace"))


def guardian_launch(environment: Mapping[str, str]) -> tuple[Path, GuardianLaunch] | None:
    if is_member(environment) or not (launch_id := environment.get(LAUNCH_ID)):
        return None
    configured_home = environment.get("LEGION_HOME")
    home = Path(configured_home) if configured_home else Path.home()
    launch = read_guardian_launch(home, launch_id)
    return (home, launch) if launch is not None and launch.call_id else None


def mode_text(environment: Mapping[str, str], event: Mapping[str, object] | None = None) -> str:
    if is_member(environment):
        return MEMBER
    if not (found := guardian_launch(environment)):
        return ""
    home, launch = found
    if event:
        from legion.services.sessions._reads import Reads
        from legion.services.sessions._session_store import SessionStore

        sessions = SessionStore(home)
        if not record_thread(sessions, launch, event):
            return ""
        with suppress(OSError, ValueError):
            Reads(sessions, launch).reset()
        if event.get("source") == "compact":
            with suppress(OSError, ValueError):
                if current := read_guardian_launch(home, launch.launch_id):
                    sessions.shorten_conversation_projects(current)
    return (
        f"start overseer, session {launch.call_id}. Call `overseer` with this ID as session. Follow any recovery call in the answer. "
        "If the tool is missing or still fails, tell the owner and do not act as a Guardian."
    )


# Return false for a different chat inheriting the launch.
def record_thread(sessions: SessionStore, launch: GuardianLaunch, event: Mapping[str, object]) -> bool:
    with suppress(OSError, ValueError, RecursionError):
        if not launch.conversation_id or not (rule := hook_rule(launch.tool, "threadEvidence")):
            return True
        field, expected, session_field = rule
        thread = event.get(session_field)
        if event.get(field) not in expected.split("|") or not isinstance(thread, str) or not thread.strip():
            return True
        # Repeated evidence from this window must not undo a conversation change in another window.
        if launch.thread == thread:
            if launch.hook_reported:
                return True
        else:
            if not accepts_thread(launch, event, thread):
                return False
            sessions.save_conversation_thread(launch.session_id, launch.conversation_id, thread)
        from legion.core._launch_writer import current_launch, publish_launch

        now = current_launch(sessions.home, launch)
        if now is None or not accepts_thread(now, event, thread):
            return False
        # A new window stands by. A start in the middle of a turn keeps it working.
        updated = replace(now, thread=thread, hook_reported=True, working=now.working is True)
        if now.thread != thread and event.get("source") == "compact":
            with suppress(OSError, ValueError):
                for project in sessions.conversation_projects(now, []):
                    sessions.add_conversation_project(updated, project)
        publish_launch(sessions.home, updated)
    return True


def accepts_thread(launch: GuardianLaunch, event: Mapping[str, object], thread: object) -> bool:
    # A client started from the Guardian's shell can inherit its launch ID.
    if not launch.thread or not isinstance(thread, str) or not thread.strip():
        return True
    return thread == launch.thread or event.get("source") not in ("startup", None)


def session_input(stdin: Optional[TextIO]) -> dict[str, object]:
    if stdin is not None and not stdin.isatty():
        try:
            event = json.loads(stdin.buffer.read().decode("utf-8-sig"))
            if isinstance(event, dict):
                return event
        except (ValueError, TypeError):
            pass
    return {}
