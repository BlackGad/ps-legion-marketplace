from pathlib import Path

from legion.services.guardians._guardian_store import GuardianStore
from legion.services.sessions._session_store import SessionStore


class Stores:
    def __init__(self, home: Path) -> None:
        self.home = home
        self.sessions = SessionStore(self.home)
        self.guardians = GuardianStore(self.home)
