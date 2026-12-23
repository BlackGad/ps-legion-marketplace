from pathlib import Path

from pydantic import BaseModel

from legion.core._guardian_store import GUARDIAN_FOLDER_FIX, list_guardians
from legion.core._home import guardians_folder, owner_path_safe
from legion.core._session_row import running_session_ids
from legion.core._validate import Problem


class GuardianRow(BaseModel):
    id: str
    name: str | None
    duties: list[str]
    running_sessions: list[str]
    problem: Problem | None


def guardian_rows(home: Path) -> list[GuardianRow]:
    try:
        if not owner_path_safe(guardians_folder(home), home):
            raise OSError
        listing = list_guardians(home)
    except OSError:
        raise ValueError(f"Guardians folder is unreadable. {GUARDIAN_FOLDER_FIX}.") from None
    running = running_session_ids(home)
    rows = []
    for identifier in sorted(listing.guardians.keys() | listing.problems.keys()):
        guardian = listing.guardians.get(identifier)
        rows.append(
            GuardianRow(
                id=identifier,
                name=guardian.name if guardian is not None else None,
                duties=guardian.duties if guardian is not None else [],
                running_sessions=sorted(running.get(identifier, set())),
                problem=listing.problems.get(identifier),
            )
        )
    return rows
