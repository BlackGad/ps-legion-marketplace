from __future__ import annotations

import json
import shutil
import time
from collections.abc import Iterator
from contextlib import suppress
from hashlib import sha256
from os.path import lexists
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from legion.core._atomic_write import AtomicWriteError, FileChangedError
from legion.core._atomic_write import atomic_write_bytes, retry_busy
from legion.core._home import owner_path_safe, run_folder
from legion.core._launch_record import LAUNCH_ID_PATTERN, SHORT_ID, GuardianLaunch

if TYPE_CHECKING:
    from legion.services.sessions._session_store import SessionStore


class Reads:
    def __init__(self, sessions: SessionStore, launch: GuardianLaunch) -> None:
        home = sessions.home
        if not SHORT_ID.fullmatch(launch.session_id):
            raise ValueError("Context needs a Legion session; reopen this Guardian through Legion.")
        self.path = sessions.open_reads_path(launch.session_id, launch.conversation_id) if launch.open_chat else run_folder(home) / f"{launch.launch_id}.reads.d"
        self.home = home
        self.launch = launch.launch_id

    def discard(self) -> None:
        if owner_path_safe(self.path, self.home):
            shutil.rmtree(self.path, ignore_errors=True)

    def _check_path(self, path: Path) -> None:
        if not owner_path_safe(path, self.home):
            raise ValueError(f"Repair the session reads path at {path}.")

    @property
    def generation(self) -> str:
        marker = self.path / "generation"
        self._check_path(marker)
        try:
            generation = retry_busy(lambda: marker.read_text(encoding="utf-8"))
            if LAUNCH_ID_PATTERN.fullmatch(generation):
                return generation
        except FileNotFoundError:
            return self.launch
        except (OSError, UnicodeError):
            pass
        # A damaged marker cannot make receipts from the original launch current again.
        return ""

    def reset(self) -> None:
        marker = self.path / "generation"
        self._check_path(marker)
        atomic_write_bytes(marker, uuid4().hex.encode(), keep_mode=False)
        # A generation is published before its first entry can be written.
        folders = list(self.path.iterdir())
        current = self.generation
        for folder in folders:
            if folder.name != current and LAUNCH_ID_PATTERN.fullmatch(folder.name):
                self._discard_generation(folder)

    def _discard_generation(self, folder: Path) -> None:
        if owner_path_safe(folder, self.home):
            shutil.rmtree(folder, ignore_errors=True)

    def _entry(self, generation: str, key: str) -> Path:
        name = sha256(key.encode()).hexdigest()
        return self.path / generation / f"{name}.json"

    def _read(self, path: Path) -> dict:
        self._check_path(path)
        try:
            entry = json.loads(retry_busy(path.read_bytes))
            if isinstance(entry, dict):
                return entry
        except (OSError, ValueError, RecursionError):
            pass
        return {}

    def _entries(self) -> Iterator[Path]:
        generation = self.generation
        if not generation:
            return
        folder = self.path / generation
        self._check_path(folder)
        with suppress(FileNotFoundError):
            yield from folder.glob("*.json")

    def places(self) -> list[Path]:
        return [Path(key) for path in self._entries() if isinstance(key := self._read(path).get("key"), str) and key]

    # `damaged` collects the damage and keeps the rest. Without it a damaged entry counts as not read.
    def repositories(self, damaged: list[str] | None = None) -> frozenset[Path]:
        found = set()
        marker = self.path / "generation"
        if damaged is not None and not self.generation:
            damaged.append(f"Repair the session reads file at {marker}.")
        for path in self._entries():
            try:
                repository = self._read(path).get("repository", "")
            except ValueError:
                if damaged is None:
                    raise
                repository = ""
            if isinstance(repository, str) and Path(repository).is_absolute():
                found.add(Path(repository))
            elif damaged is not None and repository is not None and lexists(path):
                damaged.append(f"Repair the session reads file at {path}.")
        return frozenset(found)

    def current(self, key: str, tag: str, hours: int = 0) -> bool:
        return not self.missing({key: tag}, hours)

    def missing(self, expected: dict[str, str], hours: int = 0) -> set[str]:
        generation = self.generation
        if not generation:
            return set(expected)
        missing = set()
        for key, tag in expected.items():
            item = self._read(self._entry(generation, key))
            now = time.time()
            timestamp = item.get("at") if item.get("key") == key and item.get("tag") == tag else None
            if not (isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool) and 0 <= timestamp <= now and (hours == 0 or now - timestamp < hours * 3600)):
                missing.add(key)
        return missing

    def record(self, key: str, tag: str, generation: str, *, repository: Path | None = None, previous_tag: str | None = None) -> None:
        if not generation:
            if previous_tag is not None:
                return
            marker = self.path / "generation"
            self._check_path(marker)
            generation = uuid4().hex
            try:
                atomic_write_bytes(marker, generation.encode(), keep_mode=False, verify=lambda: not self.generation)
            except FileChangedError:
                return
        path = self._entry(generation, key)
        self._check_path(path)
        previous = self._read(path) if previous_tag is not None else None
        if previous is not None and (previous.get("key") != key or previous.get("tag") != previous_tag):
            return
        timestamp = previous.get("at") if previous is not None else time.time()
        data = (json.dumps({"key": key, "tag": tag, "at": timestamp, "repository": str(repository) if repository is not None else None}) + "\n").encode()

        try:
            atomic_write_bytes(path, data, keep_mode=False, verify=None if previous is None else lambda: self._read(path) == previous)
        except FileChangedError:
            pass
        except AtomicWriteError as error:
            if not isinstance(error.failure, FileNotFoundError):
                raise
