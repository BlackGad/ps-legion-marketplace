from pathlib import Path

from ps.di import DI

from legion.services.guardians._guardian_store import GuardianStore


def register_guardians(container: DI, home: Path) -> None:
    container.register(GuardianStore).factory(GuardianStore, home)
