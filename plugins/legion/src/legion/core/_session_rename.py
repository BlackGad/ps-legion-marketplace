import re
from dataclasses import replace
from os.path import lexists
from pathlib import Path

from filelock import FileLock, Timeout

from legion.core._stop_event import guardian_registration
from legion.core._home import guardians_lock, owner_path_safe
from legion.core._session import Session, validate_title
from legion.core._session_store import (
    list_sessions,
    read_session,
    save_session,
    sessions_folder,
    SESSION_LOCK_SECONDS,
    SHORT_ID,
)


def rename_session(home: Path, prefix: str, title: str, *, list_command: str = "legion session list", launch_id: str | None = None) -> Session | None:
    validate_title(title)
    prefix = prefix.lower()
    hint = f"Run {list_command} to see the short IDs."
    if not re.fullmatch(r"[0-9a-f]{1,4}", prefix):
        raise ValueError(f"Use a short session ID. {hint}")
    root = sessions_folder(home)
    if launch_id is not None or (len(prefix) == 4 and (not owner_path_safe(root, home) or lexists(root / prefix))):
        session_id = prefix
    else:
        matches = [session.id for session in list_sessions(home, lambda _message: None) if session.id.startswith(prefix)]
        if not matches:
            raise ValueError(f"No session matches {prefix}. {hint}")
        if len(matches) > 1:
            raise ValueError(f"{prefix} matches several sessions. {hint}")
        session_id = matches[0]

    # Launch admission updates last_used under this same lock.
    try:
        with FileLock(guardians_lock(home), timeout=SESSION_LOCK_SECONDS):
            by_owner = launch_id is None
            if launch_id is not None:
                registration = guardian_registration(home, launch_id)
                if not SHORT_ID.fullmatch(session_id) or registration is None or registration.session_id != session_id:
                    raise ValueError("The Guardian launch ended. Run `legion` to open a session.")
            session = read_session(home, session_id)
            if not by_owner and session.title_by_owner:
                raise ValueError("The owner set this title. Ask the owner to rename the session.")
            if session.title == title and session.title_by_owner == by_owner:
                return None
            renamed = replace(session, title=title, title_by_owner=by_owner)
            save_session(home, renamed)
            return renamed
    except Timeout:
        raise ValueError("Legion is preparing a launch or updating Guardian settings. Try renaming again in a moment.") from None
