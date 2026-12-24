from collections.abc import Mapping
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from filelock import FileLock

from legion.core._guardian import Guardian
from legion.core._guardian_row import guardian_rows
from legion.core._guardian_store import create_guardian, list_guardians
from legion.core._home import guardians_lock, resolve_directory
from legion.core._launch_record import GuardianLaunch, resolve_guardian_call
from legion.core._plugin import packaged_skills
from legion.core._session import CALL_ID_PATTERN, activity_text
from legion.core._session_copy import copy_session
from legion.core._session_removed import SessionRemovedError
from legion.core._session_rename import rename_session
from legion.core._session_row import recent_sessions, session_rows
from legion.core._session_store import (
    create_session,
    delete_session,
    edit_session,
    read_session,
    read_thread,
    save_thread,
    session_removed,
    touch_session,
)
from legion.core._validate import problem_line
from legion.services.channels._overseer import new_guardian_id, require_identity

OPEN = "Ask the owner which Guardian or short session ID to start here. Run `legion` to open it from the console."
FIRST = "Ask the owner for a name and one duty. Start the first Guardian with `overseer` using name and duty from their answer."


def overseer_launch(home: Path, environment: Mapping[str, str], session: str | None) -> GuardianLaunch | None:
    launch = resolve_guardian_call(home, environment, session)
    return launch if launch and launch.call_id else None


def start_open_chat(
    home: Path,
    folder: Path,
    tool: str,
    *,
    guardian: str | None = None,
    session: str | None = None,
    name: str | None = None,
    duty: str | None = None,
    thread: str = "",
    account: str = "",
) -> GuardianLaunch:
    # Thread and account come from verified client integration evidence.
    if tool not in ("unknown", "shell") and tool not in packaged_skills():
        raise ValueError("Use a tool name from Legion's installed tools.")
    folder = resolve_directory(folder)
    if not folder.is_dir():
        raise ValueError("Choose an existing folder for this chat.")
    if (name is None) != (duty is None) or sum(value is not None for value in (guardian, session, name)) != 1:
        raise ValueError("Choose one Guardian, one short session ID, or a name and duty for the first Guardian.")

    if name is not None and duty is not None:
        if CALL_ID_PATTERN.search(name) or CALL_ID_PATTERN.search(duty):
            raise ValueError("Keep call IDs out of Guardian names and duties.")
        with FileLock(guardians_lock(home)):
            listing = list_guardians(home)
            if listing.guardians or listing.problems:
                raise ValueError("The first Guardian already exists or needs repair. Call `overseer({})` to see Guardians.")
            guardian = new_guardian_id(home, name)
            create_guardian(home, Guardian(guardian, name, [duty]), f"# {name}\n")

    if session is not None:
        if session_removed(home, session):
            raise SessionRemovedError(session)
        source = read_session(home, session)
        require_identity(home, source.guardian)
        saved_thread = ""
        if thread and source.tool == tool and source.account == account:
            with suppress(ValueError):
                saved_thread = read_thread(home, session)
        if saved_thread and saved_thread == thread:
            record = source if source.open_launch_id else edit_session(home, session, lambda current: replace(current, open_launch_id=current.open_launch_id or uuid4().hex))
            record = record or read_session(home, session)
            touch_session(home, session)
            return GuardianLaunch.from_open_chat(record)
        record = copy_session(home, session, tool, account, folder=folder, open_chat=True)
    else:
        assert guardian is not None
        if CALL_ID_PATTERN.search(guardian):
            raise ValueError("Choose the Guardian ID shown by overseer.")
        require_identity(home, guardian)
        record = create_session(home, guardian, tool, account, folder, open_chat=True)
    if thread:
        try:
            save_thread(home, record.id, thread)
        except (OSError, ValueError):
            with suppress(OSError, ValueError):
                delete_session(home, record.id)
            raise
    return GuardianLaunch.from_open_chat(record)


def overseer_list(home: Path) -> str:
    problems: list[str] = []
    rows = recent_sessions(session_rows(home, problems.append))
    sessions = [f"- {row.id} · {row.guardian_name} · {row.title or 'no work yet'} · {activity_text(row.last_activity)}" for row in rows[:5]]
    try:
        guardians = [f"- {problem_line(row.problem)}" if row.problem else f"- {row.name} ({row.id}) · {', '.join(row.duties)}" for row in guardian_rows(home)]
    except ValueError as error:
        guardians = [f"- {error}"]
    lines = ["Recent sessions", *(sessions or ["- None"]), "", "Guardians", *(guardians or ["- None"])]
    if problems:
        lines.extend(["", "Problems", *(f"- {problem}" for problem in problems)])
    return "\n".join([*lines, "", OPEN if guardians else FIRST])


def overseer_title(home: Path, launch: GuardianLaunch, title: str) -> str:
    renamed = rename_session(home, launch.session_id, title, by_owner=False)
    return f'Session title set to "{title}".' if renamed else f'Session title is already "{title}".'
