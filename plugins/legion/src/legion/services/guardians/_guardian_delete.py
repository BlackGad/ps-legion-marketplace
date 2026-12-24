from pathlib import Path

from legion.core import _settings_io
from legion.core._clear_folder import FolderEntryBusyError, clear_folder
from legion.core._home import check_guardian_id, owner_path_safe
from legion.services.channels import _channel
from legion.services.stores import Stores


def guardian_channel_links(home: Path, guardian: str) -> list[str]:
    check_guardian_id(guardian)
    settings = _settings_io.load_or_empty(home, references=False)
    return [channel.id for channel in settings.channels if channel.guardian == guardian]


def delete_guardian(stores: Stores, guardian: str) -> str:
    folder = stores.guardians.files(guardian, check_folder=True).folder
    if not owner_path_safe(folder, stores.home) or (folder.exists() and not folder.is_dir()):
        raise ValueError(f"Guardian {guardian} needs a regular folder without links.")
    if not folder.is_dir():
        return f"skip: Guardian {guardian} (already done)"
    links = guardian_channel_links(stores.home, guardian)
    for link in links:
        _channel.remove(stores.sessions, link, guardian=guardian)

    owned = [session for session in stores.sessions.list_sessions(lambda _: None) if session.guardian == guardian]
    for session in owned:
        stores.sessions.delete(session.id)

    if not owner_path_safe(folder, stores.home):
        raise ValueError(f"{guardian} needs a regular folder without links.")
    try:
        # Keep the profile until the rest is gone so a repeat can find the Guardian.
        removed = clear_folder(folder, last="profile.md")
    except FolderEntryBusyError as error:
        raise ValueError(str(error)) from None
    if not links and not owned and not removed:
        return f"skip: Guardian {guardian} (already done)"
    return f"deleted: Guardian {guardian}"
