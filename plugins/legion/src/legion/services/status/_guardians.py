from legion.core._validate import (
    Problem,
    finding,
)
from legion.services.guardians._guardian_store import GUARDIAN_FOLDER_FIX, GuardianStore
from legion.services.status._status_session import StatusSession
from legion.services.stores import Stores

from legion.services.status._models import GuardianStatus


def guardian_profiles(problems: list[Problem], *, guardians: GuardianStore) -> list[str]:
    try:
        listing = guardians.list_guardians()
    except (OSError, ValueError) as error:
        problems.append(finding(" ".join(str(error).split()), GUARDIAN_FOLDER_FIX))
        return []
    problems.extend(listing.problems.values())
    return list(listing.guardians)


def guardian_activity(stores: Stores, guardians: list[str], warnings: list[str]) -> tuple[list[GuardianStatus], int]:
    sessions = stores.sessions.list_sessions(warnings.append) if guardians else []
    activity: dict[str, list[StatusSession]] = {guardian: [] for guardian in guardians}
    visible = [session for session in sessions if session.guardian in activity]
    preview = visible[:5]
    for session in preview:
        activity[session.guardian].append(StatusSession(id=session.id, repository=str(session.latest.folder) if session.latest else "", last_activity=session.last_activity))
    return [GuardianStatus(id=guardian, sessions=rows) for guardian, rows in activity.items()], len(visible) - len(preview)
