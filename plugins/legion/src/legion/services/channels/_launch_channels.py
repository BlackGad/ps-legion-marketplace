from dataclasses import dataclass
from pathlib import Path

from legion.core import _home
from legion.core._settings_models import (
    Agent,
    Channel,
    ChannelState,
    PersonalisationSettings,
)
from legion.services.channels import _channel, _receivers
from legion.services.guardians._overseer_error import OverseerError

CHANNEL_CHANGED = "channel settings changed since this launch was prepared; run legion again"


@dataclass(frozen=True)
class ChannelAdmission:
    channels: dict[str, str]
    folders: dict[str, Path]
    warnings: list[str]


def owned_channel(settings: PersonalisationSettings, channel_id: str, guardian: str) -> Channel:
    for channel in settings.channels:
        if channel.id == channel_id:
            if channel.guardian != guardian:
                raise OverseerError(f"channel '{channel_id}' belongs to Guardian {channel.guardian}")
            return channel
    raise OverseerError(f"unknown channel '{channel_id}'")


def default_channels(settings: PersonalisationSettings, agent: Agent, guardian: str) -> tuple[str, ...]:
    if agent.provider is not None:
        return ()
    return tuple(channel.id for channel in settings.channels if channel.guardian == guardian and agent.tool in _channel.channel_descriptor(channel.kind).tools)


def token_path(folder: Path, state: ChannelState, home: Path) -> Path:
    token = folder / state.token_file
    if not _home.owner_path_safe(token, home):
        raise OverseerError(_home.link_refusal(token))
    return token


def admit_channels(settings: PersonalisationSettings, agent: Agent, channels: dict[str, str], home: Path, *, tool: str, guardian: str, required_channels: tuple[str, ...]) -> ChannelAdmission:
    if channels and (agent.tool != tool or agent.provider is not None):
        raise OverseerError(CHANNEL_CHANGED)
    folders: dict[str, Path] = {}
    admitted = channels.copy()
    warnings: list[str] = []
    for kind, channel_id in channels.items():
        if not any(row.id == channel_id and row.kind == kind and row.guardian == guardian for row in settings.channels):
            raise OverseerError(CHANNEL_CHANGED)
        descriptor = _channel.channel_descriptor(kind)
        if agent.tool not in descriptor.tools:
            raise OverseerError(CHANNEL_CHANGED)
        state = descriptor.states.get(agent.tool)
        if state is None:
            continue
        folder = _home.channel_folder(state.folder, channel_id, home)
        if reason := _receivers.check_receiver(folder, descriptor, home):
            warning = f"channel {channel_id} is busy; starting without it. {reason}"
        else:
            token = token_path(folder, state, home)
            if token.is_file():
                folders[kind] = folder
                continue
            reason = f"{token} is missing; {state.setup}"
            warning = f"Starting without channel {channel_id}. {reason}"
        if channel_id in required_channels:
            raise OverseerError(reason)
        del admitted[kind]
        warnings.append(warning)
    return ChannelAdmission(admitted, folders, warnings)
