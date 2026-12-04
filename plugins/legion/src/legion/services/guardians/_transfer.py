from pathlib import Path
from typing import Literal

from filelock import FileLock

from legion.core import _guardian_state, _home, _settings_io
from legion.core._settings_models import Channel, PersonalisationSettings
from legion.services.repository import _repository


class TransferError(Exception):
    pass


def _require_profile(home: Path, guardian: str) -> None:
    if not _home.guardian_profile(home, guardian).is_file():
        raise TransferError(f"Guardian {guardian} does not exist")


def _assignment(repo: Path) -> str | None:
    assignment = _repository.read_assignment(repo)
    if assignment.unreadable:
        raise TransferError(f"{repo / _repository.GUARDIAN_FILE} is not a valid assignment; fix or delete it")
    return assignment.guardian


def _prepared(repo: Path) -> str:
    project = repo / _repository.PROJECT_FILE
    if not _home.owner_path_safe(project, repo):
        raise TransferError(_home.link_refusal(project))
    mode = _repository.repository_mode(repo)
    if mode == "none":
        raise TransferError(f"{repo}: Set up this repository before assigning a Guardian")
    _repository.check_guardian_untracked(repo)
    return mode


def _move_action(guardian: str, source: Path, destination: Path, left: str | None, right: str | None) -> Literal["skip", "create", "finish"]:
    if _home.same_path(source, destination):
        if left == guardian:
            return "skip"
        raise TransferError(f"{source} is not assigned to {guardian}")
    if left is not None and left != guardian:
        raise TransferError(f"{source} belongs to {left}, not {guardian}")
    if right is not None and right != guardian:
        raise TransferError(f"{destination} belongs to {right}; it must be empty")
    if left == guardian:
        return "create" if right is None else "finish"
    if right == guardian:
        return "skip"
    raise TransferError(f"{source} is not assigned to {guardian}")


def _owned(settings: PersonalisationSettings, *guardians: str) -> list[Channel]:
    return [row for row in settings.channels if row.guardian in guardians]


def _arm_move(home: Path, guardian: str, repos: tuple[Path, Path], channels: list[Channel]) -> None:
    with _settings_io.writer(home):
        settings = _settings_io.load(home)
        current = _owned(settings, guardian)
        if current != channels:
            raise TransferError(f"channels for {guardian} changed; run this again")
        _guardian_state.require_no_update(home)
        _guardian_state.require_clear(home, guardians=[guardian], repos=repos, channels=current)
        if any(row.greet is not True for row in current):
            for row in current:
                row.greet = True
            _settings_io.save_locked(home, settings)


def _check_move(home: Path, guardian: str, source: Path, destination: Path, allow_launch: str) -> tuple[str, str, list[Channel]]:
    _guardian_state.require_no_update(home)
    _require_profile(home, guardian)
    left, right = _assignment(source), _assignment(destination)
    _prepared(source)
    mode = _prepared(destination)
    channels = _owned(_settings_io.load(home), guardian)
    _guardian_state.require_clear(home, guardians=[guardian], repos=(source, destination), channels=channels, allow_launch=allow_launch)
    action = _move_action(guardian, source, destination, left, right)
    if action == "create":
        owner = destination / ".legion" if mode == "Private" else destination
        _repository.read_optional(_repository.exclude_path(owner))
    description = f"{guardian} from {source} to {destination}"
    line = f"skip: move {guardian} (already in {destination})" if action == "skip" else f"ready: {description}"
    return action, line, channels


def check_move(home: Path, guardian: str, source: Path, destination: Path, *, allow_launch: str = "") -> list[str]:
    # The caller holds guardians.lock.
    _, line, _ = _check_move(home, guardian, _home.resolve_directory(source), _home.resolve_directory(destination), allow_launch)
    return [line]


def move(home: Path, guardian: str, source: Path, destination: Path, *, check: bool) -> list[str]:
    source, destination = _home.resolve_directory(source), _home.resolve_directory(destination)
    with FileLock(_home.guardians_lock(home)):
        action, line, channels = _check_move(home, guardian, source, destination, "")
        if action == "skip" or check:
            return [line]
        if action == "create":
            _arm_move(home, guardian, (source, destination), channels)
            try:
                _repository.write_guardian(destination, guardian, exclusive=True)
            except FileExistsError:
                occupant = _assignment(destination)
                if occupant == guardian:
                    raise TransferError(f"{destination} was just assigned; run this again to finish") from None
                if occupant is not None:
                    raise TransferError(f"{destination} belongs to {occupant}; it must be empty") from None
                raise TransferError(f"{destination / _repository.GUARDIAN_FILE} changed; run this again") from None
        remaining = _repository.read_assignment(source)
        if remaining.unreadable or remaining.guardian != guardian:
            raise TransferError(f"{source / _repository.GUARDIAN_FILE} changed; run this again")
        _repository.remove_guardian(source)
        return [f"moved: {guardian} from {source} to {destination}"]


def _channel(settings: PersonalisationSettings, channel_id: str) -> Channel | None:
    return next((row for row in settings.channels if row.id == channel_id), None)


def _require_room(channels: list[Channel], kind: str, recipient: str) -> None:
    for row in channels:
        if row.guardian == recipient and row.kind == kind:
            raise TransferError(f"{recipient} already owns {kind} channel '{row.id}'")


def _check_give(home: Path, channel_id: str, giver: str, recipient: str, allow_launch: str) -> tuple[str, Channel]:
    _guardian_state.require_no_update(home)
    _require_profile(home, giver)
    _require_profile(home, recipient)
    settings = _settings_io.load(home)
    row = _channel(settings, channel_id)
    if row is None:
        raise TransferError(f"channel {channel_id} does not exist")
    guardians = (giver, recipient)
    channels = _owned(settings, *guardians)
    _guardian_state.require_clear(home, guardians=guardians, repos=(), channels=channels, allow_launch=allow_launch)
    if row.guardian == recipient:
        return f"skip: give channel {channel_id} (already done)", row
    if row.guardian != giver:
        raise TransferError(f"channel {channel_id} belongs to {row.guardian}, not {giver}")
    _require_room(channels, row.kind, recipient)
    return f"ready: channel {channel_id} from {giver} to {recipient}", row


def check_give(home: Path, channel_id: str, giver: str, recipient: str, *, allow_launch: str = "") -> list[str]:
    # The caller holds guardians.lock.
    line, _ = _check_give(home, channel_id, giver, recipient, allow_launch)
    return [line]


def give(home: Path, channel_id: str, giver: str, recipient: str, *, check: bool) -> list[str]:
    guardians = (giver, recipient)
    with FileLock(_home.guardians_lock(home)):
        line, row = _check_give(home, channel_id, giver, recipient, "")
        if line.startswith("skip:") or check:
            return [line]
        with _settings_io.writer(home):
            settings = _settings_io.load(home)
            current = _channel(settings, channel_id)
            if current is None or current != row:
                raise TransferError(f"channel {channel_id} changed; run this again")
            channels = _owned(settings, *guardians)
            _guardian_state.require_no_update(home)
            _guardian_state.require_clear(home, guardians=guardians, repos=(), channels=channels)
            _require_room(channels, current.kind, recipient)
            current.guardian = recipient
            current.greet = True
            _settings_io.save_locked(home, settings)
        return [f"gave: channel {channel_id} from {giver} to {recipient}"]
