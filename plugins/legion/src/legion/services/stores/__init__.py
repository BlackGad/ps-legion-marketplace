from pathlib import Path

from ps.di import DI

from legion.services.guardians._register import register_guardians
from legion.services.sessions._register import register_sessions


def build_store_container(home: Path) -> DI:
    container = DI()
    register_sessions(container, home)
    register_guardians(container, home)
    return container
