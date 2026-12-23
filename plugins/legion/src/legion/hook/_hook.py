# The session-start hook gives a Legion launch its first instruction.
# Every session waits for it, so it uses only the standard library and the stdlib-only launch modules.

import json
import os
import sys
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path
from typing import Optional, TextIO

from legion.core._launch_record import (
    LAUNCH_ID,
    is_member,
    read_guardian_launch,
    record_thread,
)
from legion.core._plugin import channel_pairing_tool
from legion.core._reads import Reads

MEMBER = (
    "legion: you are a legion member. Read the current staged brief named by LEGION_TASK to the end and follow its instructions. "
    "A reopened session gets a new task and a new brief. If LEGION_TASK is unset, load the legion-member skill. "
    "Do not load legion-overseer. A summoned unit cannot summon: never start other agents. "
    "Read installed skills and plugin files in place. Keep interactive programs, real agent CLIs, credentials, session history, and other accounts' folders off-limits."
)
FAILURE = "Legion could not read the launch. Tell the owner and do not act as a Guardian."


def main(argv: list[str]) -> int:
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


def mode_text(environment: Mapping[str, str], event: Mapping[str, object] | None = None) -> str:
    if is_member(environment):
        return MEMBER
    if not (launch_id := environment.get(LAUNCH_ID)):
        return ""
    configured_home = environment.get("LEGION_HOME")
    home = Path(configured_home) if configured_home else Path.home()
    launch = read_guardian_launch(home, launch_id)
    if launch is None:
        return ""
    if launch.pairing:
        kind, name = launch.pairing
        return f"Pairing channel {name}. Use legion-{kind} to finish pairing." if launch.tool == channel_pairing_tool(kind) else ""
    if not launch.call_id:
        return ""
    if event:
        if not record_thread(home, launch, event):
            return ""
        if event.get("source") in ("resume", "clear", "compact", "fork", "new"):
            with suppress(OSError, ValueError):
                Reads(home, launch).reset()
    return (
        f"start overseer, session {launch.call_id}. Call `overseer` with this ID as session. Follow any recovery call in the answer. "
        "If the tool is missing or still fails, tell the owner and do not act as a Guardian."
    )


def session_input(stdin: Optional[TextIO]) -> dict[str, object]:
    if stdin is not None and not stdin.isatty():
        try:
            event = json.loads(stdin.buffer.read().decode("utf-8-sig"))
            if isinstance(event, dict):
                return event
        except (ValueError, TypeError):
            pass
    return {}
