# Channel bindings in the owner's settings: add, remove, and a files-only readiness check.

import re
import shutil
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

import psutil
from filelock import FileLock

from legion.core import _settings_io, _stop_event
from legion.core._home import (
    channel_folder,
    guardian_profile,
    guardians_lock,
    home_path,
    link_refusal,
    message_folder,
    owner_path_safe,
    settings_path,
)
from legion.core._launch_record import GuardianLaunch, session_activity_labels, session_launches
from legion.core._output import list_lines
from legion.core._settings_models import (
    NAME_PATTERN,
    Agent,
    Channel,
    ChannelDescriptor,
    PersonalisationSettings,
    resolve_worker,
)
from legion.core._validate import load_descriptors
from legion.services.accounts._launchers import nonlocal_refusal
from legion.services.channels._inbox import folder_has_pending
from legion.services.repository._repository import RepositoryError, calling_guardian


class ChannelError(Exception):
    pass


def descriptors() -> list[ChannelDescriptor]:
    return load_descriptors(ChannelDescriptor, "channel.json")


def _descriptor(kind: str) -> ChannelDescriptor:
    for descriptor in descriptors():
        if descriptor.id == kind:
            return descriptor
    raise ChannelError(f"unknown channel kind '{kind}'")


def require_agent(settings: PersonalisationSettings, account: str) -> Agent:
    matches = [agent for agent in settings.agents if agent.id == account]
    if not matches:
        raise ChannelError(f"unknown account '{account}'")
    worker = resolve_worker(settings, matches[0].worker)
    if worker.kind != "local":
        raise ChannelError(nonlocal_refusal(matches[0], worker.alias))
    return matches[0]


def add(
    home: Path,
    channel_id: str,
    kind: str,
    target: str,
    guardian: str,
    *,
    wait: bool = True,
    verify: Callable[[], bool] | None = None,
) -> str:
    if not re.fullmatch(NAME_PATTERN, channel_id):
        raise ChannelError(f"id '{channel_id}' must match ^{NAME_PATTERN}$")
    path = settings_path(home)
    if not path.is_file():
        raise _settings_io.SettingsError(_settings_io.missing_settings_message(path))
    with FileLock(guardians_lock(home), timeout=-1 if wait else 0), _settings_io.writer(home, wait=wait):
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
        _settings_io.save_locked(home, settings, verify=verify)
        return f"added: channel {channel_id}"


def remove(home: Path, channel_id: str, *, approve: Callable[[list[str]], bool] | None = None) -> str:
    path = settings_path(home)
    if not path.is_file():
        raise _settings_io.SettingsError(_settings_io.missing_settings_message(path))
    binding = next((row for row in _settings_io.load_unchecked(home).channels if row.id == channel_id), None)
    if binding is None:
        return f"skip: channel remove {channel_id} (already done)"
    sessions = [row for row in session_launches(home) if row.channel == channel_id and row.guardian == binding.guardian]
    labels = session_activity_labels(home, sessions)
    if labels and approve is not None and not approve(labels):
        return f"skip: channel remove {channel_id} (cancelled)"
    with FileLock(guardians_lock(home)), _settings_io.writer(home):
        settings = _settings_io.load_unchecked(home)
        kept = [channel for channel in settings.channels if channel.id != channel_id]
        if len(kept) == len(settings.channels):
            return f"skip: channel remove {channel_id} (already done)"
        binding = next(channel for channel in settings.channels if channel.id == channel_id)
        result = f"removed: channel {channel_id}"
        if labels:
            result += f" from {', '.join(labels)}."
            # Removing a stale binding also works when its channel skill is missing or damaged.
            with suppress(ChannelError, OSError, ValueError):
                tools = _descriptor(binding.kind).tools
                if any((ref := tools.get(row.tool)) and ref.receiver_pid_file and not ref.listener for row in sessions):
                    result += " The tool's receiver can keep reading until the tool closes."
        _settings_io.save_locked(home, settings.model_copy(update={"channels": kept}))
        if folder_has_pending(message_folder(home, binding.guardian, channel_id)):
            result = result.rstrip(".") + f". Unread messages stay saved; add the channel again for {binding.guardian} to read them."
        return result


# Settings are read on every call, so a removed or changed binding stops the next operation.
def owned_channel(home: Path, tool: str) -> tuple[GuardianLaunch, Channel]:
    try:
        launch = calling_guardian(home)
    except RepositoryError:
        raise ChannelError(f"{tool} needs a Guardian launch; open this repository through Legion") from None
    if not launch.channel:
        raise ChannelError("this launch has no channel; relaunch with --channel <id>")
    if binding := launch_binding(_settings_io.load(home), launch):
        return launch, binding
    raise ChannelError(f"this launch does not own channel {launch.channel}")


def launch_binding(settings: PersonalisationSettings | None, launch: GuardianLaunch) -> Channel | None:
    if settings is not None:
        return next((row for row in settings.channels if row.id == launch.channel and row.kind == launch.channel_kind and row.guardian == launch.guardian), None)
    return None


def receiver_identity(pid: int) -> tuple[int, float | None] | None:
    if pid <= 0:
        return None
    try:
        process = psutil.Process(pid)
        if _stop_event.still_running(process):
            return pid, process.create_time()
    except psutil.AccessDenied:
        # The process can hold the receiver even if its creation time is unavailable.
        return pid, None
    except (psutil.NoSuchProcess, OverflowError):
        pass
    return None


def read_receiver(pid_file: Path, home: Path, *, strict: bool = False) -> tuple[int, float | None] | None:
    if not owner_path_safe(pid_file, home):
        if strict:
            raise ChannelError(link_refusal(pid_file))
        return None
    try:
        pid = int(pid_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as error:
        if strict and not isinstance(error, FileNotFoundError):
            raise ChannelError(f"cannot read {pid_file}") from None
        return None
    except ValueError:
        return None
    return receiver_identity(pid)


# Reads files only and starts no CLI. A bot folder's token file is looked for, never opened.
def check(home: Path, kind: str, accounts: list[str]) -> list[str]:
    settings = _settings_io.load(home)
    descriptor = _descriptor(kind)
    rows: list[tuple[str, str]] = []
    checked: set[str] = set()
    states = descriptor.states
    state = None
    for account in accounts:
        agent = require_agent(settings, account)
        if state is None:
            state = states.get(agent.tool)
        ref = descriptor.tools.get(agent.tool)
        if ref is None:
            rows.append((account, f"not supported ({kind} supports: {', '.join(descriptor.tools)})"))
            continue
        if ref.command and ref.command not in checked:
            checked.add(ref.command)
            rows.append((ref.command, "found" if shutil.which(ref.command) else "not found"))
        folder = ref.plugin_folder
        if not folder:
            rows.append((account, f"{kind} plugin not needed"))
            continue
        found = (home_path(agent.config_dir, home) / folder).is_dir()
        rows.append((account, f"{kind} plugin {'found' if found else 'not found'}"))
    if state is not None:
        for row in settings.channels:
            if row.kind == kind:
                token = channel_folder(state.folder, row.id, home) / state.token_file
                detail = "ready" if token.is_file() else f"missing token ({state.setup})"
                rows.append((row.id, f"bot folder: {detail}"))
    return list_lines(None, rows)
