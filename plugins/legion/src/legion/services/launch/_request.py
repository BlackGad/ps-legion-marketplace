from dataclasses import dataclass
from pathlib import Path

from legion.core import _home
from legion.core._launch_record import Pairing
from legion.core._settings_models import Agent
from legion.services.guardians._guardian_choice import GuardianChoice
from legion.services.guardians._overseer_error import OverseerError


@dataclass(frozen=True)
class LaunchRequest:
    folder: Path
    guardian: GuardianChoice | None = None
    account: Agent | str | None = None
    tool: str | None = None
    session_id: str | None = None
    channels: tuple[str, ...] = ()
    no_channel: bool = False
    pairing: Pairing | None = None
    arguments: tuple[str, ...] = ()

    def check_channels(self) -> None:
        if self.pairing is not None and (self.channels or self.no_channel):
            raise OverseerError("--pair cannot be combined with --channel or --no-channel")
        if self.channels and self.no_channel:
            raise OverseerError("choose --channel or --no-channel, not both")


def launch_folder(path: Path) -> Path:
    folder = _home.resolve_directory(path)
    if not folder.is_dir():
        raise OverseerError(f"Choose an existing folder: {path}")
    return folder
