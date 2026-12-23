from collections.abc import Mapping
from hmac import compare_digest
from pathlib import Path

from legion.core._guardian_row import guardian_rows
from legion.core._home import resolve_directory, same_path
from legion.core._launch_record import (
    LAUNCH_ID,
    GuardianLaunch,
    is_member,
    read_guardian_launch,
)
from legion.core._session import CALL_ID_PATTERN
from legion.core._session_rename import rename_session
from legion.core._session_row import session_rows
from legion.core._session_store import read_session
from legion.core._validate import problem_line
from legion.services.repository._repository import RepositoryError, require_registered_guardian

OPEN = "Run `legion` to start or continue a Guardian session."
REFUSAL = f"This chat cannot use that Guardian session. {OPEN}"
REATTACH = "This call ID is not for this launch. Call `overseer({})` to attach to this chat's own session."
MEMBER = "Legion members do not use MCP tools"


def overseer_launch(home: Path, environment: Mapping[str, str], session: str | None) -> GuardianLaunch | None:
    if is_member(environment):
        raise ValueError(MEMBER)
    identifier = environment.get(LAUNCH_ID, "")
    try:
        launch = require_registered_guardian(home, "overseer", launch_id=identifier, match_session=True)
    except RepositoryError:
        receipt = read_guardian_launch(home, identifier)
        if session or (receipt is not None and receipt.call_id):
            raise ValueError(REFUSAL) from None
        return None
    if not launch.call_id:
        if session:
            raise ValueError(REFUSAL)
        return None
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
    sessions = [f"- {row.id} · {row.guardian_name} · {row.title or 'no work yet'}{' · running' if row.running else ''}" for row in session_rows(home, problems.append)[:5]]
    try:
        guardians = [f"- {problem_line(row.problem)}" if row.problem else f"- {row.name} ({row.id}) · {', '.join(row.duties)}" for row in guardian_rows(home)]
    except ValueError as error:
        guardians = [f"- {error}"]
    lines = ["Recent sessions", *(sessions or ["- None"]), "", "Guardians", *(guardians or ["- None"])]
    if problems:
        lines.extend(["", "Problems", *(f"- {problem}" for problem in problems)])
    return "\n".join([*lines, "", OPEN])


def overseer_title(home: Path, launch: GuardianLaunch, title: str) -> str:
    renamed = rename_session(home, launch.session_id, title, launch_id=launch.launch_id)
    return f'Session title set to "{title}".' if renamed else f'Session title is already "{title}".'
