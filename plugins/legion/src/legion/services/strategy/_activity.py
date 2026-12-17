# The strategy activity store, held under the repository guard.

import hashlib
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal, TYPE_CHECKING

from pydantic import BaseModel, Field, ValidationError

from legion.core._atomic_write import atomic_write_bytes, retry_busy
from legion.core._home import is_reparse, resolve_directory
from legion.core._launch_record import read_guardian_launch
from legion.core._run import is_member
from legion.services.repository import _lease
from legion.services.repository._repository import (
    RepositoryError,
    code_root,
    git,
    repository_mode,
)
from legion.services.strategy._read import StrategyError

if TYPE_CHECKING:
    from legion.services.strategy._write import Change, Snapshot

LOG_SIZE = 1000
LOCK_SECONDS = 5
LOST = "Legion's tag record is missing or unreadable; run legion repair"
NO_EVIDENCE = "no usable tag evidence; restore head.json or an intact activity.json, or remove damaged activity.json and activity.json.bad"
BUSY = "activity log busy; try again"
TRAILER = "Legion-Tag"
TRAILER_LINE = rf"{TRAILER}: [0-9a-z]{{10}}"
TRAILER_FORMAT = f"--format=%(trailers:key={TRAILER},valueonly)"
DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"
Tag = Annotated[str, Field(pattern=r"^[0-9a-z]{10}$")]


def issue_tag(last: str) -> str:
    return _encode_tag(max(time.time_ns() // 1000, int(last or "0", 36) + 1))


def _encode_tag(number: int) -> str:
    digits = ""
    while number:
        number, digit = divmod(number, 36)
        digits = DIGITS[digit] + digits
    return digits.zfill(10)


def tag_time(tag: str) -> datetime:
    return (datetime(1970, 1, 1, tzinfo=UTC) + timedelta(microseconds=int(tag, 36))).astimezone()


class Entry(BaseModel):
    tag: Tag
    by: str
    what: str
    files: list[str]


class Pending(Entry):
    commit: str

    def message(self) -> str:
        by = f" {self.by}" if self.by else ""
        return f"an earlier write was interrupted: {self.tag}{by} {self.what}\nfiles: {', '.join(self.files)}\nrepair these files from the state Git history, then run legion repair"


class Head(BaseModel):
    last: Literal[""] | Tag
    pending: Pending | None


class FileRow(BaseModel):
    tag: Tag
    hash: Annotated[str, Field(pattern=r"^b2:[0-9a-f]{32}$")]


class Activity(BaseModel):
    files: dict[str, FileRow]
    entries: list[Entry]

    def newest(self) -> str:
        return self.entries[-1].tag if self.entries else ""

    def append(self, entry: Entry, hashes: dict[str, str]) -> None:
        for name in entry.files:
            if name in hashes:
                self.files[name] = FileRow(tag=entry.tag, hash=hashes[name])
            else:
                self.files.pop(name, None)
        self.entries = [*self.entries[-(LOG_SIZE - 1) :], entry]


def bytes_digest(data: bytes) -> str:
    return f"b2:{hashlib.blake2b(data, digest_size=16).hexdigest()}"


def file_digest(state: Path, path: Path) -> str | None:
    try:
        return bytes_digest(path.read_bytes())
    except FileNotFoundError:
        return None
    except OSError:
        raise StrategyError(f"could not read {path.relative_to(state).as_posix()}") from None


def _hashes(state: Path) -> dict[str, str]:
    def unreadable(error: OSError) -> None:
        name = Path(error.filename or state).relative_to(state).as_posix()
        raise StrategyError(f"could not read {name}")

    hashes: dict[str, str] = {}
    for root, dirs, names in os.walk(state, followlinks=False, onerror=unreadable):
        folder = Path(root)
        dirs[:] = [name for name in dirs if name != ".git" and not is_reparse(folder / name)]
        for name in names:
            path = folder / name
            if name == ".git" or is_reparse(path):
                continue
            if (digest := file_digest(state, path)) is not None:
                hashes[path.relative_to(state).as_posix()] = digest
    return hashes


def _no_links(*paths: Path) -> None:
    if any(is_reparse(path) for path in paths):
        raise StrategyError("links are not followed")


def _head_path(guard: Path) -> Path:
    path = guard.parent / "legion/head.json"
    _no_links(path.parent, path)
    return path


def _read_head(path: Path) -> Head | None:
    try:
        return Head.model_validate_json(retry_busy(path.read_bytes, _busy_error))
    except FileNotFoundError:
        return None


def _busy_error(error: OSError) -> OSError | StrategyError:
    if isinstance(error, FileNotFoundError):
        return error
    if isinstance(error, PermissionError):
        return StrategyError(BUSY)
    return StrategyError(f"could not access the activity store: {error}")


def _save(path: Path, value: BaseModel) -> None:
    retry_busy(lambda: atomic_write_bytes(path, value.model_dump_json().encode()), _busy_error)


def clear_dismissed_pending(guard: Path) -> None:
    path = _head_path(guard)
    try:
        head = _read_head(path)
    except (OSError, ValidationError):
        return  # Preserve the lost head and its date for repair.
    if head is not None and head.pending:
        _save(path, Head(last=head.last, pending=None))


def _trailer_tags(state: Path, *, latest: bool = False) -> Iterator[str]:
    limit = ["-1", f"--grep=^{TRAILER_LINE}$", "--extended-regexp"] if latest else []
    output = git(state, "log", *limit, TRAILER_FORMAT, "--", ".", failure="could not read strategy tags from Git")
    return (line for line in output.split() if len(line) == 10 and all(digit in DIGITS for digit in line))


def _dirty_path(state: Path) -> str:
    status = git(state, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--", ".", failure="could not check the state checkout")
    return status[3:].partition("\0")[0]


@dataclass
class StrategySession:
    state: Path
    home: Path
    head_path: Path
    log_path: Path
    head: Head
    activity: Activity | None
    interrupted: str = ""
    corrupt_log: bool = False

    def save_head(self, last: str, pending: Pending | None = None) -> None:
        head = Head(last=last, pending=pending)
        _save(self.head_path, head)
        self.head = head

    def recovery_floor(self) -> str:
        trailer = max(_trailer_tags(self.state), default="")
        if self.activity is None:
            return trailer
        row_tag = max((row.tag for row in self.activity.files.values()), default="")
        return max(trailer, self.activity.newest(), row_tag)

    def next_tag(self) -> str:
        trailer = max(_trailer_tags(self.state, latest=True), default="")
        logged = self.activity.newest() if self.activity is not None else ""
        return issue_tag(max(self.head.last, trailer, logged))

    def begin_write(self, what: str, change: "Change", snapshot: "Snapshot") -> tuple[str, dict[str, str]]:
        assert self.activity is not None
        hashes = {path.relative_to(self.state).as_posix(): bytes_digest(data) for path, data in (change.companions | change.writes).items()}
        removed = snapshot.files.removed
        for path in sorted(snapshot.files.rewritten | removed):
            name = path.as_posix()
            digest = snapshot.hashes[self.state / path]
            row = self.activity.files.get(name)
            if digest != (row.hash if row else None):
                raise StrategyError(f"{name} changed between scan and write; try again")
            if change.move and path in removed and digest is not None:
                source, destination = change.move
                absolute = self.state / path
                if absolute.is_relative_to(source):
                    moved = (destination / absolute.relative_to(source)).relative_to(self.state).as_posix()
                    hashes.setdefault(moved, digest)
        files = sorted(hashes.keys() | {path.as_posix() for path in removed})
        tag = self.next_tag()
        commit = git(self.state, "rev-parse", "HEAD", failure="could not read the state commit").strip()
        launch = read_guardian_launch(self.home, _lease.requesting_launch_id())
        by = launch.guardian if launch else ""
        self.save_head(tag, Pending(tag=tag, by=by, what=what, files=files, commit=commit))
        return tag, hashes

    def record_write(self, hashes: dict[str, str]) -> None:
        assert self.head.pending is not None
        self.append(Entry.model_validate(self.head.pending.model_dump()), hashes)
        self.save_head(self.head.last)

    def append(self, entry: Entry, hashes: dict[str, str]) -> None:
        if self.activity is None:
            self.activity = Activity(files={}, entries=[])
        self.activity.append(entry, hashes)
        _save(self.log_path, self.activity)

    def scan(self) -> None:
        hashes = _hashes(self.state)
        rows = self.activity.files if self.activity is not None else {}
        missing = self.activity is None
        changed = sorted(name for name in hashes.keys() | rows.keys() if name not in rows or hashes.get(name) != rows[name].hash)
        if not (missing or changed):
            return
        tag = self.next_tag()
        if self.corrupt_log:
            bad = self.log_path.with_suffix(".json.bad")
            # Windows rename requires an absent destination.
            retry_busy(lambda: bad.unlink(missing_ok=True), _busy_error)
            retry_busy(lambda: self.log_path.rename(bad), _busy_error)
            self.corrupt_log = False
        self.save_head(tag, self.head.pending)
        self.append(Entry(tag=tag, by="", what="log started" if missing else "changed outside Legion", files=changed), hashes)


def _load_session(state: Path, home: Path, guard: Path, temp: Path, *, repair: bool) -> StrategySession:
    head_path, log_path = _head_path(guard), temp / "activity.json"
    _no_links(log_path)
    try:
        head = _read_head(head_path)
        unreadable = False
    except ValidationError:
        head, unreadable = None, True
    activity, corrupt = None, False
    try:
        activity = Activity.model_validate_json(retry_busy(log_path.read_bytes, _busy_error))
    except FileNotFoundError:
        pass
    except ValidationError:
        corrupt = True
    current = StrategySession(state, home, head_path, log_path, head or Head(last="", pending=None), activity, corrupt_log=corrupt)
    if unreadable:
        current.interrupted = LOST
    elif current.head.pending is not None:
        current.interrupted = current.head.pending.message()
    elif head is None:
        last = current.recovery_floor()
        damaged_log = corrupt or os.path.lexists(log_path.with_suffix(".json.bad"))
        if _dirty_path(state) or (not last and damaged_log) or (repair and last):
            current.interrupted = LOST
        elif not repair:
            current.save_head(last)
    return current


@contextmanager
def session(
    repo: Path,
    home: Path,
    *,
    operation: Literal["write", "repair"] | None = None,
    conversation: _lease.Conversation = None,
) -> Iterator[StrategySession]:
    if is_member(os.environ):
        action = "repair" if operation == "repair" else "write strategy items"
        raise StrategyError(f"Legion members cannot {action}")
    try:
        repo = code_root(resolve_directory(repo))
    except (OSError, RepositoryError, RuntimeError):
        raise StrategyError("this repository is not orchestrated") from None
    try:
        if _lease.linked_worktree(repo):
            message = "repair runs only in the main checkout" if operation == "repair" else "roadmap writes run only in the main checkout"
            raise StrategyError(message)
        with _lease.guard(repo, timeout=LOCK_SECONDS) as guard:
            legion = repo / ".legion"
            state, temp = legion / "state", legion / "temp"
            _no_links(legion, state, temp)
            if repository_mode(repo) == "none":
                raise StrategyError("this repository is not orchestrated")
            if operation:
                _lease.check_writer(repo, conversation)
            current = _load_session(state, home, guard, temp, repair=operation == "repair")
            if operation != "repair" and not current.interrupted:
                current.scan()
            if operation == "write" and current.interrupted:
                raise StrategyError(current.interrupted)
            yield current
    except _lease.GuardBusyError:
        raise StrategyError("strategy is busy; try again") from None
    except (OSError, RepositoryError, _lease.LeaseError) as error:
        raise StrategyError(str(error)) from None


def repair(repo: Path, home: Path) -> str:
    with session(repo, home, operation="repair") as current:
        if current.interrupted == LOST:
            if dirty := _dirty_path(current.state):
                raise StrategyError(f"commit or restore {dirty} first")
            try:
                date = current.head_path.stat().st_mtime_ns // 1000 + 1_000_000
            except FileNotFoundError:
                date = 0
            last = current.recovery_floor()
            if date > 0:
                last = max(last, _encode_tag(date))
            if not last:
                raise StrategyError(NO_EVIDENCE)
            current.save_head(last)
            current.scan()
            return "repaired: rebuilt the tag record"

        pending = current.head.pending
        if pending is None:
            return "skip: repair (already done)"
        if current.activity is not None and current.activity.entries and current.activity.entries[-1].tag == pending.tag:
            current.save_head(current.head.last)
            return f"repaired: write {pending.tag} was already complete"
        restart_log = current.activity is None
        if restart_log:
            current.scan()
            count = len(current.activity.files) if current.activity is not None else 0
        else:
            tag = current.next_tag()
            current.save_head(tag, pending)
            current.append(Entry(tag=tag, by="", what="repaired by hand", files=pending.files), _hashes(current.state))
            count = len(pending.files)
        current.save_head(current.head.last)
        if not restart_log:
            current.scan()
        return f"repaired: {count} files retagged"
