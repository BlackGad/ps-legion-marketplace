from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from legion.core._home import owner_path_safe
from legion.core._validate import Problem
from legion.services.guardians._guardian_store import GUARDIAN_FOLDER_FIX, GuardianStore
from legion.services.sessions._session_store import SessionStore


class GuardianRow(BaseModel):
    id: str
    name: str | None
    duties: list[str]
    last_activity: datetime | None
    problem: Problem | None


def guardian_rows(home: Path, *, guardian_store: GuardianStore, session_store: SessionStore) -> list[GuardianRow]:
    try:
        if not owner_path_safe(guardian_store.guardians_folder(), home):
            raise OSError
        listing = guardian_store.list_guardians()
    except OSError:
        raise ValueError(f"Guardians folder is unreadable. {GUARDIAN_FOLDER_FIX}.") from None
    activity: dict[str, datetime] = {}
    for session in session_store.list_sessions(lambda _message: None):
        activity.setdefault(session.guardian, session.last_activity)
    rows = []
    for identifier in sorted(listing.guardians.keys() | listing.problems.keys()):
        guardian = listing.guardians.get(identifier)
        rows.append(
            GuardianRow(
                id=identifier,
                name=guardian.name if guardian is not None else None,
                duties=guardian.duties if guardian is not None else [],
                last_activity=activity.get(identifier),
                problem=listing.problems.get(identifier),
            )
        )
    return rows
