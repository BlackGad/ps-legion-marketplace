from pathlib import Path

from legion.core import _settings_io
from legion.core._clear_folder import FolderEntryBusyError, clear_folder
from legion.core._home import check_guardian_id, guardians_folder, owner_path_safe
from legion.core._session_store import delete_session, list_sessions
from legion.services.channels import _channel


def guardian_channel_links(home: Path, guardian: str) -> list[str]:
    check_guardian_id(guardian)
    settings = _settings_io.load_or_empty(home, references=False)
    return [channel.id for channel in settings.channels if channel.guardian == guardian]


def delete_guardian(home: Path, guardian: str) -> str:
    check_guardian_id(guardian)
    folder = guardians_folder(home) / guardian
    if not owner_path_safe(folder, home) or (folder.exists() and not folder.is_dir()):
        raise ValueError(f"Guardian {guardian} needs a regular folder without links.")
    if not folder.is_dir():
        return f"skip: Guardian {guardian} (already done)"
    links = guardian_channel_links(home, guardian)
    for link in links:
        _channel.remove(home, link, guardian=guardian)

    if not owner_path_safe(folder, home):
        raise ValueError(f"{guardian} needs a regular folder without links.")
    try:
        # Keep the profile until the rest is gone so a repeat can find the Guardian.
        removed = clear_folder(folder, last="profile.md")
    except FolderEntryBusyError as error:
        raise ValueError(str(error)) from None
    # Starts check the profile after recording the session. Sweep after closing that window.
    sessions = [session for session in list_sessions(home, lambda _: None) if session.guardian == guardian]
    for session in sessions:
        delete_session(home, session.id)
    if not links and not sessions and not removed:
        return f"skip: Guardian {guardian} (already done)"
    return f"deleted: Guardian {guardian}"
