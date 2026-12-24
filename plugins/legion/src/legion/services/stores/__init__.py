from pathlib import Path

from legion.core._home import resolve_directory
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.sessions._session_store import SessionStore


class Stores:
    def __init__(self, home: Path) -> None:
        self.home = resolve_directory(home)
        self.sessions = SessionStore(self.home)
        self.guardians = GuardianStore(self.home)
