from pathlib import Path

from legion.core._apply import Step
from legion.core._settings_models import Agent


def container_prerequisites() -> list[Step]:
    raise NotImplementedError


def apply_prerequisites(steps: list[Step]) -> None:
    raise NotImplementedError


def prepare_container_profile(home: Path, agent: Agent) -> None:
    raise NotImplementedError


def container_signin(home: Path, account_id: str) -> int:
    raise NotImplementedError
