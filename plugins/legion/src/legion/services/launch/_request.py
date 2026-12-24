# Account eligibility and overseer sessions.
# Hand-built, reason: Legion's launch/resume policy is application behavior; no library supplies it.

import uuid
from dataclasses import dataclass, field
from pathlib import Path


from legion.core import (
    _home,
)
from legion.services.guardians._guardian import Guardian
from legion.services.guardians._overseer_error import OverseerError


@dataclass
class Launch:
    account: str
    arguments: list[str]
    guardian: str
    tool: str = ""
    profile: str | None = None
    identity: Guardian | None = None
    session_id: str = ""
    conversation_id: str = ""
    thread: str = ""
    new_conversation: bool = False
    channels: dict[str, str] = field(default_factory=dict)
    required_channels: list[str] = field(default_factory=list)
    pairing: tuple[str, str] | None = None
    launch_id: str = field(default_factory=lambda: uuid.uuid4().hex)


def check_launch_options(*, channels: tuple[str, ...], no_channel: bool, pair: str | None, kind: str | None) -> None:
    if pair is not None and (channels or no_channel):
        raise OverseerError("--pair cannot be combined with --channel or --no-channel")
    if pair is None and kind is not None:
        raise OverseerError("--kind requires --pair")
    if channels and no_channel:
        raise OverseerError("choose --channel or --no-channel, not both")


def launch_folder(path: Path) -> Path:
    folder = _home.resolve_directory(path)
    if not folder.is_dir():
        raise OverseerError(f"Choose an existing folder: {path}")
    return folder
