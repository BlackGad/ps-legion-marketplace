from pathlib import Path

from ps.di import DI

from legion.services.sessions._session_store import SessionStore


def register_sessions(container: DI, home: Path) -> None:
    container.register(SessionStore).factory(SessionStore, home)
