import re
from dataclasses import replace
from os.path import lexists
from pathlib import Path

from legion.core._home import owner_path_safe
from legion.services.sessions._session import Session, validate_title
from legion.services.sessions._session_store import (
    edit_session,
    list_sessions,
    sessions_folder,
)


def rename_session(home: Path, prefix: str, title: str, *, list_command: str = "legion session list", by_owner: bool = True) -> Session | None:
    validate_title(title)
    prefix = prefix.lower()
    hint = f"Run {list_command} to see the short IDs."
    if not re.fullmatch(r"[0-9a-f]{1,4}", prefix):
        raise ValueError(f"Use a short session ID. {hint}")
    root = sessions_folder(home)
    if not by_owner or (len(prefix) == 4 and (not owner_path_safe(root, home) or lexists(root / prefix))):
        session_id = prefix
    else:
        matches = [session.id for session in list_sessions(home, lambda _message: None) if session.id.startswith(prefix)]
        if not matches:
            raise ValueError(f"No session matches {prefix}. {hint}")
        if len(matches) > 1:
            raise ValueError(f"{prefix} matches several sessions. {hint}")
        session_id = matches[0]

    def rename(session: Session) -> Session:
        if not by_owner and session.title_by_owner:
            raise ValueError("The owner set this title. Ask the owner to rename the session.")
        return replace(session, title=title, title_by_owner=by_owner)

    return edit_session(home, session_id, rename)
