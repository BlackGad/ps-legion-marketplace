from dataclasses import dataclass, field
from pathlib import Path

from legion.core import _home
from legion.core._launch_record import Pairing
from legion.services.guardians._guardian_choice import GuardianChoice
from legion.services.guardians._overseer_error import OverseerError


@dataclass(frozen=True)
class LaunchRequest:
    folder: Path
    guardian: GuardianChoice | None = None
    account: str | None = None
    tool: str | None = None
    session_id: str | None = None
    channels: list[str] = field(default_factory=list)
    no_channel: bool = False
    pairing: Pairing | None = None
    arguments: list[str] = field(default_factory=list)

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
