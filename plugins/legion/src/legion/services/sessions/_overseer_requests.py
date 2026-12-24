from collections.abc import Mapping
from hmac import compare_digest
from pathlib import Path

from legion.core._guardian_row import guardian_rows
from legion.core._guardian_store import guardian_folder_empty, guardian_notes
from legion.core._home import owner_path_safe, resolve_directory, same_path
from legion.core._launch_record import (
    LAUNCH_ID,
    GuardianLaunch,
    is_member,
)
from legion.core._session import CALL_ID_PATTERN, activity_text
from legion.core._session_rename import rename_session
from legion.core._session_row import recent_sessions, session_rows
from legion.core._session_store import read_session
from legion.core._validate import problem_line
from legion.services.repository._repository import RepositoryError, calling_guardian

OPEN = "Run `legion` to start or continue a Guardian session."
REFUSAL = f"This chat cannot use that Guardian session. {OPEN}"
REATTACH = "This call ID is not for this launch. Call `overseer({})` to attach to this chat's own session."
MEMBER = "Legion members do not use MCP tools"


def overseer_launch(home: Path, environment: Mapping[str, str], session: str | None) -> GuardianLaunch | None:
    if is_member(environment):
        raise ValueError(MEMBER)
    try:
        launch = calling_guardian(home, launch_id=environment.get(LAUNCH_ID, ""))
    except RepositoryError as error:
        if error.removed_session:
            raise ValueError(str(error)) from None
        if session:
            raise ValueError(REFUSAL) from None
        return None
    if not launch.call_id:
        if session:
            raise ValueError(REFUSAL)
        return None
    folder = guardian_notes(home, launch.guardian).parent
    if owner_path_safe(folder, home) and guardian_folder_empty(folder):
        raise ValueError(f"Guardian {launch.guardian} was deleted.")
    try:
        record = read_session(home, launch.session_id)
    except ValueError:
        raise ValueError(REFUSAL) from None
    if record.guardian != launch.guardian or record.tool != launch.tool or record.account != launch.account or not same_path(resolve_directory(record.folder), launch.repo):
        raise ValueError(REFUSAL)
    if session and (not CALL_ID_PATTERN.fullmatch(session) or not compare_digest(session, launch.call_id)):
        raise ValueError(REATTACH)
    return launch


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
    return "\n".join([*lines, "", OPEN])


def overseer_title(home: Path, launch: GuardianLaunch, title: str) -> str:
    renamed = rename_session(home, launch.session_id, title, by_owner=False)
    return f'Session title set to "{title}".' if renamed else f'Session title is already "{title}".'
