# Channel bindings in the owner's settings: add, remove, and a files-only readiness check.

import re
import shutil
from pathlib import Path

from filelock import FileLock

from legion.core import _settings_io, _stop_event
from legion.core._home import (
    channel_folder,
    guardian_profile,
    guardians_lock,
    home_path,
    owner_path_safe,
    resolve_directory,
    same_path,
    settings_path,
)
from legion.core._launch_record import launch_path, read_guardian_launch
from legion.core._settings_models import (
    NAME_PATTERN,
    Agent,
    Channel,
    ChannelDescriptor,
    PersonalisationSettings,
    placement,
)
from legion.core._validate import load_descriptors
from legion.services.accounts._launchers import nonlocal_refusal


class ChannelError(Exception):
    pass


def _descriptor(kind: str) -> ChannelDescriptor:
    matches = [descriptor for descriptor in load_descriptors(ChannelDescriptor, "channel.json") if descriptor.id == kind]
    if not matches:
        raise ChannelError(f"unknown channel kind '{kind}'")
    return matches[0]


def require_agent(settings: PersonalisationSettings, account: str) -> Agent:
    matches = [agent for agent in settings.agents if agent.id == account]
    if not matches:
        raise ChannelError(f"unknown account '{account}'")
    if placement(matches[0]) != "local":
        raise ChannelError(nonlocal_refusal(matches[0]))
    return matches[0]


# Hand-built, reason: check and launch share this user-facing readiness line.
def bot_folder_line(channel_id: str, ready: bool, setup: str) -> str:
    return f"{channel_id:<10} bot folder: {'ready' if ready else f'missing token ({setup})'}"


def add(home: Path, channel_id: str, kind: str, target: str, guardian: str) -> str:
    if not re.fullmatch(NAME_PATTERN, channel_id):
        raise ChannelError(f"id '{channel_id}' must match ^{NAME_PATTERN}$")
    path = settings_path(home)
    if not path.is_file():
        raise _settings_io.SettingsError(_settings_io.missing_settings_message(path))
    with FileLock(guardians_lock(home)), _settings_io.writer(home):
        settings = _settings_io.load(home)
        _descriptor(kind)
        try:
            exists = guardian_profile(home, guardian).is_file()
        except ValueError:
            exists = False
        if not exists:
            raise ChannelError(f"Guardian {guardian} does not exist")
        existing = [channel for channel in settings.channels if channel.id == channel_id]
        if existing:
            if (existing[0].kind, existing[0].target, existing[0].guardian) != (kind, target, guardian):
                raise ChannelError(f"channel {channel_id} exists with other values; remove it first")
            return f"skip: channel {channel_id} (already done)"
        settings.channels.append(Channel.model_construct(id=channel_id, kind=kind, target=target, guardian=guardian))
        _settings_io.save_locked(home, settings)
        return f"added: channel {channel_id}"


def remove(home: Path, channel_id: str) -> str:
    path = settings_path(home)
    if not path.is_file():
        raise _settings_io.SettingsError(_settings_io.missing_settings_message(path))
    with FileLock(guardians_lock(home)), _settings_io.writer(home):
        settings = _settings_io.load_unchecked(home)
        kept = [channel for channel in settings.channels if channel.id != channel_id]
        if len(kept) == len(settings.channels):
            return f"skip: channel remove {channel_id} (already done)"
        awake = dict(_stop_event.awake_guardians(home))
        for channel in settings.channels:
            if channel.id == channel_id and channel.guardian in awake:
                raise ChannelError(f"Guardian {channel.guardian} is awake in {awake[channel.guardian]}; close that session first")
        _settings_io.save_locked(home, settings.model_copy(update={"channels": kept}))
        return f"removed: channel {channel_id}"


def greeted(home: Path, channel_id: str, launch_id: str) -> str:
    with _settings_io.writer(home):
        settings = _settings_io.load(home)
        row = next((channel for channel in settings.channels if channel.id == channel_id), None)
        if row is None:
            raise ChannelError(f"channel {channel_id} does not exist")
        refusal = f"channel {channel_id} must be acknowledged from its owner's live launch"
        registered = _stop_event.guardian_registration(home, launch_id)
        if registered is None or not owner_path_safe(launch_path(home, launch_id), home):
            raise ChannelError(refusal)
        _, tool, guardian, repo = registered
        receipt = read_guardian_launch(home, launch_id)
        if receipt is None or receipt.guardian != guardian or guardian != row.guardian or receipt.lease.tool != tool or not same_path(receipt.repo, resolve_directory(Path(repo))):
            raise ChannelError(refusal)
        if row.greet is not True:
            return f"skip: greeted channel {channel_id} (already done)"
        row.greet = None
        _settings_io.save_locked(home, settings)
        return f"greeted: channel {channel_id}"


# Reads files only and starts no CLI. A bot folder's token file is looked for, never opened.
def check(home: Path, kind: str, accounts: list[str]) -> list[str]:
    settings = _settings_io.load(home)
    descriptor = _descriptor(kind)
    ready = descriptor.ready
    lines: list[str] = []
    if ready is not None and ready.command:
        lines.append(f"{ready.command:<10} {'found' if shutil.which(ready.command) else 'not found'}")
    states = descriptor.state or {}
    state = None
    for account in accounts:
        agent = require_agent(settings, account)
        if state is None:
            state = states.get(agent.tool)
        if agent.tool not in descriptor.launch:
            lines.append(f"{account:<10} not supported ({kind} supports: {', '.join(descriptor.launch)})")
            continue
        folder = ready.plugin_folder.get(agent.tool) if ready is not None else None
        if not folder:
            lines.append(f"{account:<10} {kind} plugin not needed")
            continue
        found = (home_path(agent.config_dir, home) / folder).is_dir()
        lines.append(f"{account:<10} {kind} plugin {'found' if found else 'not found'}")
    if state is not None:
        for row in settings.channels:
            if row.kind == kind:
                token = channel_folder(state.folder, row.id, home) / state.token_file
                lines.append(bot_folder_line(row.id, token.is_file(), state.setup))
    return lines
