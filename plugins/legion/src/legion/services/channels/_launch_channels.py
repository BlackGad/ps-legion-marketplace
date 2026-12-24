# Account eligibility and overseer sessions.
# Hand-built, reason: Legion's launch/resume policy is application behavior; no library supplies it.

from pathlib import Path

import click

from legion.core import (
    _home,
)
from legion.core._settings_models import (
    Agent,
    Channel,
    ChannelState,
    PersonalisationSettings,
)
from legion.services.channels import (
    _channel,
    _receivers,
    _telegram,
)
from legion.services.guardians._overseer_error import OverseerError


CHANNEL_CHANGED = "channel settings changed since this launch was prepared; run legion again"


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


def admit_channels(
    settings: PersonalisationSettings, agent: Agent, channels: dict[str, str], home: Path, warnings: list[str], *, tool: str, guardian: str, required_channels: list[str]
) -> dict[str, Path]:
    if channels and (agent.tool != tool or agent.provider is not None):
        raise OverseerError(CHANNEL_CHANGED)
    folders: dict[str, Path] = {}
    for kind, channel_id in list(channels.items()):
        if not any(row.id == channel_id and row.kind == kind and row.guardian == guardian for row in settings.channels):
            raise OverseerError(CHANNEL_CHANGED)
        descriptor = _channel.channel_descriptor(kind)
        if agent.tool not in descriptor.tools:
            raise OverseerError(CHANNEL_CHANGED)
        state = descriptor.states.get(agent.tool)
        folder = _home.channel_folder(state.folder, channel_id, home) if state is not None else None
        if state is not None and folder is not None:
            if reason := _receivers.check_receiver(folder, descriptor, home):
                if channel_id in required_channels:
                    raise OverseerError(reason)
                del channels[kind]
                warnings.append(f"channel {channel_id} is busy; starting without it. {reason}")
                continue
            token = token_path(folder, state, home)
            if not token.is_file():
                reason = f"{token} is missing; {state.setup}"
                if channel_id in required_channels:
                    raise OverseerError(reason)
                del channels[kind]
                warnings.append(f"Starting without channel {channel_id}. {reason}")
                continue
            folders[kind] = folder
    return folders


def refresh_telegram_menu(channel: str | None, home: Path) -> None:
    if channel is None:
        return
    click.echo("checking: telegram menu", err=True)
    try:
        click.echo(_telegram.menu(channel, home))
    except (_telegram.TelegramError, _channel.ChannelError, OSError, RuntimeError) as error:
        reason = " ".join(str(error).split())
        click.echo(f"warning: Telegram menu for channel {channel}: {reason}", err=True)
