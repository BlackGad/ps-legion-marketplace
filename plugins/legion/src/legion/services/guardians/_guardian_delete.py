from legion.core._clear_folder import FolderEntryBusyError, clear_folder
from legion.core._home import owner_path_safe
from legion.services.artifacts import guardian_packs
from legion.services.artifacts._packs import BUSY, new_packs_since
from legion.services.repository._guard import GuardBusyError, guard
from legion.services.stores import Stores


def delete_guardian(stores: Stores, guardian: str, shown_packs: set[str] | None = None) -> str:
    folder = stores.guardians.files(guardian, check_folder=True).folder
    if not owner_path_safe(folder, stores.home) or (folder.exists() and not folder.is_dir()):
        raise ValueError(f"Guardian {guardian} needs a regular folder without links.")
    if not folder.is_dir():
        return f"skip: Guardian {guardian} (already done)"

    try:
        with guard(stores.home):
            if not owner_path_safe(folder, stores.home):
                raise ValueError(f"{guardian} needs a regular folder without links.")
            if shown_packs is not None and (added := new_packs_since(guardian_packs(stores.home, guardian).ids(), shown_packs)):
                raise ValueError(added)
            owned = [session for session in stores.sessions.list_sessions(lambda _: None) if session.guardian == guardian]
            for session in owned:
                stores.sessions.delete(session.id)
            try:
                # Keep the profile until the rest is gone so a repeat can find the Guardian.
                removed = clear_folder(folder, last="profile.md")
            except FolderEntryBusyError as error:
                raise ValueError(str(error)) from None
    except GuardBusyError:
        raise ValueError(BUSY) from None
    if not owned and not removed:
        return f"skip: Guardian {guardian} (already done)"
    return f"deleted: Guardian {guardian}"
