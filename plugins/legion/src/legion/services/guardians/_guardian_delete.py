from legion.core._clear_folder import FolderEntryBusyError, clear_folder
from legion.core._home import owner_path_safe
from legion.services.stores import Stores


def delete_guardian(stores: Stores, guardian: str) -> str:
    folder = stores.guardians.files(guardian, check_folder=True).folder
    if not owner_path_safe(folder, stores.home) or (folder.exists() and not folder.is_dir()):
        raise ValueError(f"Guardian {guardian} needs a regular folder without links.")
    if not folder.is_dir():
        return f"skip: Guardian {guardian} (already done)"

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
    if not owned and not removed:
        return f"skip: Guardian {guardian} (already done)"
    return f"deleted: Guardian {guardian}"
