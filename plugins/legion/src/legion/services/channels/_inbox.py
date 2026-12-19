import logging
import os
import re
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import (
    UTC,
    datetime,
    timedelta,
)
from pathlib import Path

from filelock import FileLock, Timeout
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    model_validator,
)

from legion.services.accounts._accounts import AccountError, get_tool
from legion.services.accounts._account_command import account_command
from legion.services.accounts._launchers import LauncherError
from legion.services.foundry._az import AzAccessToken, check_token
from legion.services.repository._repository import RepositoryError, read_guardian, requesting_launch_id
from legion.core import _settings_io
from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import (
    check_guardian_id,
    guardian_profile,
    inbox_root,
    resolve_directory,
)
from legion.core._launch_record import read_registered_guardian_launch, read_thread
from legion.core._run import run_command
from legion.core._skill_limits import tool_label
from legion.core._stop_event import awake_launches, guardian_registration

NUDGE_TIMEOUT_SECONDS = 15
# Characters that another cmd.exe pass, such as the one inside a .cmd program (an npm shim), could change in a quoted argument.
CMD_CHANGES = re.compile(r'[%!^"]')


class InboxMessage(BaseModel):
    model_config = ConfigDict(strict=True, serialize_by_alias=True, validate_by_name=True)
    id: str
    sender: str = Field(validation_alias="from", serialization_alias="from")
    text: str
    at: str

    @model_validator(mode="before")
    @classmethod
    def use_filename_for_older_records(cls, data: object, info: ValidationInfo) -> object:
        if isinstance(data, dict) and "id" not in data and info.context is not None:
            return {**data, "id": info.context}
        return data


class InboxBatch(BaseModel):
    messages: list[InboxMessage]
    more: bool


class InboxReceipt(BaseModel):
    id: str
    to: str


def _inbox_path(guardian: str, home: Path) -> Path:
    check_guardian_id(guardian)
    return inbox_root(home) / guardian


def _message_files(folder: Path) -> Iterator[Path]:
    return (item for item in folder.glob("*.json") if not item.name.startswith(".") and item.is_file())


def has_pending(guardian: str, home: Path) -> bool:
    return next(_message_files(_inbox_path(guardian, home) / "new"), None) is not None


def _message_lock(folder: Path) -> FileLock:
    return FileLock(folder / ".messages.lock", timeout=2)


def store(folder: Path, name: str, data: bytes) -> bool:
    new = folder / "new"
    new.mkdir(parents=True, exist_ok=True)
    done = folder / "done"
    with _message_lock(folder):
        if (new / name).exists() or (done / name).exists():
            return False
        done.mkdir(exist_ok=True)
        atomic_write_bytes(new / name, data, keep_mode=False)
    return True


def take[M: BaseModel](
    folder: Path,
    model: type[M],
    max_tokens: int | None,
    *,
    warn: Callable[[str], None] = logging.warning,
) -> tuple[list[M], bool]:
    if not folder.is_dir():
        return [], False
    tokens = 20_000 if max_tokens is None else max_tokens
    budget = 2 * max(1_000, tokens) if tokens else 0
    size = len('{"messages":[],"more":false}')
    messages: list[M] = []
    with _message_lock(folder):
        done = folder / "done"
        done.mkdir(exist_ok=True)
        now = time.time()
        cutoff = now - timedelta(days=7).total_seconds()
        for item in _message_files(done):
            if item.stat().st_mtime < cutoff:
                for file in (folder / "files").glob(f"{item.stem}-*"):
                    file.unlink()
                item.unlink()
        for item in sorted(_message_files(folder / "new")):
            try:
                message = model.model_validate_json(item.read_bytes(), context=item.stem)
            except OSError:
                warn(f"skipped unreadable inbox file {item.name}")
                continue
            except ValueError:
                item.rename(item.with_name(f".invalid-{item.name}"))
                warn(f"skipped unreadable inbox file {item.name}")
                continue
            if budget:
                size += len(message.model_dump_json(by_alias=True)) + bool(messages)
                if messages and size > budget:
                    return messages, True
            os.utime(item, (now, now))
            item.rename(done / item.name)
            messages.append(message)
    return messages, False


def _caller(home: Path, tool: str) -> str:
    launch_id = requesting_launch_id()
    registration = guardian_registration(home, launch_id)
    if registration is not None:
        _, registered_tool, guardian, key = registration
        launch = read_registered_guardian_launch(home, launch_id, guardian, key)
        if launch is not None and launch.tool == registered_tool:
            return launch.guardian
    raise RepositoryError(f"{tool} needs a Guardian launch; open this repository through Legion")


def read_batch(home: Path, max_tokens: int | None, warn: Callable[[str], None]) -> InboxBatch:
    folder = _inbox_path(_caller(home, "inbox"), home)
    try:
        messages, more = take(folder, InboxMessage, max_tokens, warn=warn)
    except Timeout:
        raise RepositoryError("inbox is busy; try again") from None
    return InboxBatch(messages=messages, more=more)


def send_to_guardian(
    home: Path,
    text: str,
    guardian: str | None,
    repo: str | None,
    warn: Callable[[str], None],
    progress: Callable[[str], None] | None,
) -> InboxReceipt:
    if (guardian is None) == (repo is None):
        raise RepositoryError("Input validation error: inbox_write send takes exactly one of guardian or repo")
    sender = _caller(home, "inbox_write")
    if repo is not None:
        folder = resolve_directory(Path(repo))
        if not folder.is_dir():
            raise RepositoryError(f"{repo} is not an existing folder")
        guardian = read_guardian(folder, home)
        if guardian is None:
            raise RepositoryError(f"{repo} has no assigned Guardian")
    else:
        assert guardian is not None
        try:
            exists = guardian_profile(home, guardian).is_file()
        except ValueError:
            exists = False
        if not exists:
            raise RepositoryError(f"unknown Guardian {guardian}")
    if progress is not None:
        progress(f"Sending Guardian message to {guardian}...")
    try:
        identifier = send(guardian, f"Guardian {sender}", text, home, warn=warn)
    except Timeout:
        raise RepositoryError("inbox is busy; try again") from None
    return InboxReceipt(id=identifier, to=guardian)


def send(recipient: str, sender: str, text: str, home: Path, *, warn: Callable[[str], None] = logging.warning) -> str:
    identifier = f"{time.time_ns():020d}-{uuid.uuid4().hex}"
    message = InboxMessage(id=identifier, sender=sender, text=text, at=datetime.now(UTC).isoformat())
    if not store(_inbox_path(recipient, home), f"{identifier}.json", message.model_dump_json().encode("utf-8")):
        raise RepositoryError("inbox message ID already exists; try again")
    nudge(recipient, f"New Guardian message from {' '.join(sender.split())}; read it with the inbox tool.", home, warn)
    return identifier


def nudge(guardian: str, pointer: str, home: Path, warn: Callable[[str], None]) -> None:
    target = next(((key, launch_id) for recipient, key, launch_id in awake_launches(home) if recipient == guardian), None)
    if target is None:
        return
    key, launch_id = target
    launch = read_registered_guardian_launch(home, launch_id, guardian, key)
    if launch is None:
        return
    session = read_thread(home, launch_id)
    if not session:
        return
    try:
        template = get_tool(launch.tool).inbox_queue_args
        if not template or _queue_pointer(launch.account, session, pointer, home, template):
            return
    except (AccountError, OSError, ValueError):
        pass
    warn(f"inbox message saved; {tool_label(launch.tool)} nudge failed.")


def _queue_pointer(account: str, session: str, pointer: str, home: Path, template: list[str]) -> bool:
    values = {"{session}": session, "{pointer}": pointer}
    arguments = [values.get(arg, arg) for arg in template]
    # A .cmd program reads its arguments in a second cmd.exe pass on Windows, so text that pass could change is not sent.
    if os.name == "nt" and any(CMD_CHANGES.search(argument) for argument in arguments):
        return False
    # Preparing the account and queueing share one deadline; a Foundry account never starts an interactive az login here.
    deadline = time.monotonic() + NUDGE_TIMEOUT_SECONDS

    def token() -> AzAccessToken:
        remaining = min(NUDGE_TIMEOUT_SECONDS, deadline - time.monotonic())
        if remaining <= 0:
            raise ValueError("the nudge deadline has passed")
        return check_token(login=False, timeout=remaining)

    try:
        agent = next((item for item in _settings_io.load(home).agents if item.id == account), None)
        if agent is None:
            return False
        command = account_command(agent, home, token_check=token)
        remaining = min(NUDGE_TIMEOUT_SECONDS, deadline - time.monotonic())
        if remaining <= 0:
            return False
        words = command.words(arguments)
        result = run_command(words[0], words[1:], timeout=remaining, env=command.environment())
    except (AccountError, LauncherError, _settings_io.SettingsError, OSError, ValueError):
        return False
    return result.exit_code == 0
