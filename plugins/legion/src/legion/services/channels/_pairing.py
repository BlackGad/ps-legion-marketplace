import re
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

import click
from filelock import FileLock, Timeout

from legion.core import _home
from legion.core._launch_record import Pairing
from legion.core._settings_models import (
    NAME_PATTERN,
    Agent,
    ChannelDescriptor,
    ChannelState,
    PersonalisationSettings,
)
from legion.core._skill_limits import tool_label
from legion.services.accounts._accounts import require_agent
from legion.services.accounts._overseer_eligibility import can_lead, require_overseer
from legion.services.channels import _channel, _receivers
from legion.services.channels._launch_channels import token_path
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.guardians._overseer_error import OverseerError


@dataclass(frozen=True)
class PairingAdmission:
    token: Path
    ready: bool


def _pairing_state(descriptor: ChannelDescriptor) -> ChannelState:
    state = descriptor.states.get(descriptor.pairing_tool or "")
    if state is None:
        raise OverseerError(f"{descriptor.id} does not support pairing")
    return state


def check_pairing_rows(settings: PersonalisationSettings, pairing: Pairing, guardian: str | None) -> None:
    if any(row.id == pairing.channel for row in settings.channels):
        raise OverseerError(f"channel {pairing.channel} already exists")
    for row in settings.channels:
        if guardian is not None and row.kind == pairing.kind and row.guardian == guardian:
            raise OverseerError(f"{guardian} already owns {pairing.kind} channel {row.id}")


def _check_pairing_agent(agent: Agent, required: str) -> None:
    if agent.tool != required:
        raise OverseerError(f"pairing requires a {tool_label(required)} account")
    if agent.provider is not None:
        raise OverseerError(f"pairing requires a {tool_label(required)} subscription account")
    require_overseer(agent.tool)


def _pairing_token(folder: Path, state: ChannelState, home: Path) -> Path:
    token = token_path(folder, state, home)
    lock = folder / "pairing.lock"
    if not _home.owner_path_safe(lock, home):
        raise OverseerError(_home.link_refusal(lock))
    for parent in (folder.parent, folder):
        if parent.exists() and not parent.is_dir():
            raise OverseerError(f"{parent} must be a directory")
    if token.exists() and not token.is_file():
        raise OverseerError(f"{token} must be a file")
    return token


def admit_pairing(settings: PersonalisationSettings, agent: Agent, home: Path, guardian: str, pairing: Pairing) -> PairingAdmission:
    check_pairing_rows(settings, pairing, guardian)
    descriptor = _channel.channel_descriptor(pairing.kind)
    state = _pairing_state(descriptor)
    _check_pairing_agent(agent, descriptor.pairing_tool or "")
    folder = _home.channel_folder(state.folder, pairing.channel, home)
    token = _pairing_token(folder, state, home)
    if not token.is_file():
        return PairingAdmission(token, ready=False)
    if reason := _receivers.check_receiver(token.parent, descriptor, home):
        raise _channel.ChannelError(reason)
    return PairingAdmission(token, ready=True)


def register_pairing(pairing: Pairing, folder: Path, registration: ExitStack) -> None:
    try:
        registration.enter_context(FileLock(folder / "pairing.lock", timeout=0))
    except Timeout:
        raise OverseerError(f"channel {pairing.channel} is being paired in another session") from None


def create_pairing_folder(kind: str, token: Path, pairing_command: str) -> None:
    folder = token.parent
    folder.parent.mkdir(parents=True, exist_ok=True)
    try:
        folder.mkdir()
    except FileExistsError:
        if not folder.is_dir():
            raise
    pairing = _channel.channel_descriptor(kind).pairing
    if pairing is None:
        click.echo(f"Save the credential privately in {token}, then run {pairing_command}.")
        return
    for step in pairing.steps:
        click.echo(step.format(token_path=token, command=pairing_command))


def check_pairing(settings: PersonalisationSettings, pairing: Pairing, home: Path, guardian: str | None = None, *, new: bool = False) -> None:
    pair = pairing.channel
    if not re.fullmatch(NAME_PATTERN, pair):
        raise OverseerError(f"id '{pair}' must match ^{NAME_PATTERN}$")
    state = _pairing_state(_channel.channel_descriptor(pairing.kind))
    check_pairing_rows(settings, pairing, guardian)
    folder = _home.channel_folder(state.folder, pair, home)
    _pairing_token(folder, state, home)
    if new and folder.exists():
        raise OverseerError(f"channel {pair} already exists; enter an unused channel id")


def pairing_agents(settings: PersonalisationSettings, required: str | None) -> list[Agent]:
    return [agent for agent in settings.agents if agent.tool == required and agent.provider is None and can_lead(settings, agent)]


def check_pairing_account(settings: PersonalisationSettings, kind: str, account: str | None, tool: str | None) -> None:
    required = _channel.channel_descriptor(kind).pairing_tool or ""
    if tool is not None and tool != required:
        raise OverseerError(f"pairing requires a {tool_label(required)} account")
    require_overseer(required)
    if account is not None:
        _check_pairing_agent(require_agent(settings, account, required), required)
    elif not pairing_agents(settings, required):
        raise OverseerError(f"pairing requires a {tool_label(required)} subscription account")


def pairing_channels(settings: PersonalisationSettings, kind: str, guardians: GuardianStore) -> dict[str, str | None]:
    home = guardians.home
    state = _pairing_state(_channel.channel_descriptor(kind))
    channels: dict[str, str | None] = {row.id: guardians.guardian_name(row.guardian) for row in settings.channels if row.kind == kind}
    bound = {row.id for row in settings.channels}
    folder = _home.channel_folder(state.folder, "", home)
    if _home.owner_path_safe(folder, home) and folder.is_dir():
        for entry in folder.iterdir():
            if entry.name not in bound and re.fullmatch(NAME_PATTERN, entry.name) and not _home.is_reparse(entry) and entry.is_dir():
                channels[entry.name] = None
    return channels


def pairing_options(settings: PersonalisationSettings, guardian: str, account: str | None, tool: str | None) -> dict[str, str]:
    owned = {row.kind for row in settings.channels if row.guardian == guardian}
    return {
        descriptor.id: descriptor.pairing.label
        for descriptor in _channel.descriptors()
        if descriptor.pairing is not None
        and descriptor.id not in owned
        and tool in (None, descriptor.pairing_tool)
        and any(account is None or agent.id == account for agent in pairing_agents(settings, descriptor.pairing_tool))
    }
