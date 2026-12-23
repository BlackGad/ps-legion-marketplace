# The session-start hook: tells a new session whether it is a legion member or in an orchestrated repo.
# Every session waits for it, so it uses only the standard library and the stdlib-only launch modules.

import json
import os
import sys
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path
from typing import Optional, TextIO

from legion.core._home import (
    REQUIRED_FILES,
    find_repo_root,
    resolve_directory,
    same_path,
)
from legion.core._knowledge_index import hub_block, knowledge_hub
from legion.core._launch_context import READ_CONTEXT, REREAD_CONTEXT, guardian_text
from legion.core._launch_record import (
    LAUNCH_ID,
    is_member,
    read_guardian_launch,
    record_thread,
)
from legion.core._plugin import PackagedToolsError
from legion.core._reads import Reads

MEMBER = (
    "legion: you are a legion member. Read the current staged brief named by LEGION_TASK to the end and follow its instructions. "
    "A reopened session gets a new task and a new brief. If LEGION_TASK is unset, load the legion-member skill. "
    "Do not load legion-overseer. A summoned unit cannot summon: never start other agents. "
    "Read installed skills and plugin files in place. Keep interactive programs, real agent CLIs, credentials, session history, and other accounts' folders off-limits."
)
ORCHESTRATED = "legion: this repo is orchestrated. Say continue to act as the overseer."
ASK_PLAINLY = "Ask the owner in plain messages; never use a blocking question dialog."
NO_GUARDIAN = "No Guardian: this session was not started by legion here."
FAILURE = "legion: mode detection failed; continuing without mode context."


def main(argv: list[str]) -> int:
    as_json = argv[-2:] == ["--format", "context-json"]
    try:
        folder, event = session_input(sys.stdin)
        text = mode_text(folder, os.environ, event)
    except Exception:
        text = FAILURE  # Mode detection must never stop a session from starting.
    if as_json:
        write_line(json.dumps({"additionalContext": text}, separators=(",", ":")) if text else "{}")
    elif text:
        write_line(text)
    return 0


def write_line(text: str) -> None:
    sys.stdout.buffer.write((text + "\n").encode("utf-8", errors="replace"))


def mode_text(folder: Path, environment: Mapping[str, str], event: Mapping[str, object] | None = None) -> str:
    configured_home = environment.get("LEGION_HOME")
    if is_member(environment):
        return MEMBER
    repo = find_repo_root(folder)
    guardian = NO_GUARDIAN
    update = ""
    if launch_id := environment.get(LAUNCH_ID):
        try:
            home = Path(configured_home) if configured_home else Path.home()
            launch = read_guardian_launch(home, launch_id)
            if launch is not None and (launch.session_id or same_path(launch.repo, resolve_directory(repo))):
                if event:
                    record_thread(home, launch, event)
                    if launch.session_id and event.get("source") in ("resume", "clear", "compact", "fork", "new"):
                        with suppress(OSError, ValueError):
                            Reads(home, launch).reset()
                guardian = guardian_text(home, launch)
                instructions = (READ_CONTEXT, REREAD_CONTEXT) if launch.pairing is None else ()
                return "\n".join(filter(None, (ORCHESTRATED, ASK_PLAINLY, guardian, *instructions)))
        except PackagedToolsError as error:
            update = f"\n{error}"
        except Exception:
            pass  # Keep the session-start guidance if the receipt is unavailable.
    if not all((repo / ".legion" / name).is_file() for name in REQUIRED_FILES):
        return ""
    text = f"{ORCHESTRATED}\n{ASK_PLAINLY}\n{guardian}{update}"
    hub = knowledge_hub(configured_home)
    return text if hub is None else f"{text}\n{hub_block(hub).text}"


# Hook runners pass the session as JSON on stdin; its cwd is the session folder, which may differ from ours.
def session_input(stdin: Optional[TextIO]) -> tuple[Path, dict[str, object]]:
    if stdin is not None and not stdin.isatty():
        try:
            event = json.loads(stdin.buffer.read().decode("utf-8-sig"))
            if isinstance(event, dict):
                cwd = event.get("cwd")
                if cwd is None or isinstance(cwd, str):
                    folder = Path(cwd) if cwd else Path.cwd()
                    return (folder if folder.exists() else Path.cwd()), event
        except (ValueError, TypeError):
            pass
    return Path.cwd(), {}
