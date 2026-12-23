from collections.abc import Mapping
from hmac import compare_digest
from pathlib import Path

from legion.core._guardian_store import list_guardians
from legion.core._home import repo_key, resolve_directory, same_path
from legion.core._launch_record import (
    LAUNCH_ID,
    GuardianLaunch,
    is_member,
    read_guardian_launch,
)
from legion.core._session import CALL_ID_PATTERN
from legion.core._session_rename import rename_session
from legion.core._session_store import list_sessions, read_session
from legion.core._stop_event import guardian_registration

OPEN = "Run `legion` to start or continue a Guardian session."
REFUSAL = f"This chat cannot use that Guardian session. {OPEN}"
MEMBER = "Legion members do not use MCP tools"


def overseer_launch(home: Path, environment: Mapping[str, str], session: str | None) -> GuardianLaunch | None:
    if is_member(environment):
        raise ValueError(MEMBER)
    launch = read_guardian_launch(home, environment.get(LAUNCH_ID, ""))
    if launch is None or not launch.call_id:
        if session is not None:
            raise ValueError(REFUSAL)
        return None
    if session is not None and (not CALL_ID_PATTERN.fullmatch(session) or not compare_digest(session, launch.call_id)):
        raise ValueError(REFUSAL)
    registration = guardian_registration(home, launch.launch_id)
    if (
        registration is None
        or registration.session_id != launch.session_id
        or registration.guardian != launch.guardian
        or registration.tool != launch.tool
        or registration.repository != repo_key(launch.repo)
    ):
        raise ValueError(REFUSAL)
    try:
        record = read_session(home, launch.session_id)
    except ValueError:
        raise ValueError(REFUSAL) from None
    if record.guardian != launch.guardian or record.tool != launch.tool or record.account != launch.account or not same_path(resolve_directory(record.folder), launch.repo):
        raise ValueError(REFUSAL)
    return launch


def overseer_list(home: Path) -> str:
    guardians = list_guardians(home).guardians
    sessions = list_sessions(home, lambda _message: None)[:5]
    lines = ["Recent sessions", *(f"- {row.id} · {row.guardian} · {row.title or 'no work yet'}" for row in sessions)]
    if not sessions:
        lines.append("- None")
    lines.extend(["", "Guardians", *(f"- {item.name} ({item.id}) · {', '.join(item.duties)}" for item in guardians.values() if item is not None)])
    if lines[-1] == "Guardians":
        lines.append("- None")
    lines.extend(["", OPEN])
    return CALL_ID_PATTERN.sub("[call ID removed]", "\n".join(lines))


def overseer_title(home: Path, launch: GuardianLaunch, title: str) -> str:
    renamed = rename_session(home, launch.session_id, title, launch_id=launch.launch_id)
    return f'Session title set to "{title}".' if renamed else f'Session title is already "{title}".'
