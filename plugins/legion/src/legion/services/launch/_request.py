from dataclasses import dataclass, field
from pathlib import Path

from legion.core import _home
from legion.services.guardians._guardian_choice import GuardianChoice
from legion.services.guardians._overseer_error import OverseerError


@dataclass(frozen=True)
class LaunchRequest:
    folder: Path
    guardian: GuardianChoice | None = None
    account: str | None = None
    tool: str | None = None
    session_id: str | None = None
    arguments: list[str] = field(default_factory=list)


def launch_folder(path: Path) -> Path:
    folder = _home.resolve_directory(path)
    if not folder.is_dir():
        raise OverseerError(f"Choose an existing folder: {path}")
    return folder
