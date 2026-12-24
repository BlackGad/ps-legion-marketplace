import json
import shutil
import time
from contextlib import suppress
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from legion.core._atomic_write import FileChangedError, atomic_write_bytes, retry_busy
from legion.core._home import owner_path_safe, run_folder
from legion.core._launch_record import LAUNCH_ID_PATTERN, GuardianLaunch
from legion.core._session_store import SHORT_ID, sessions_folder


class Reads:
    def __init__(self, home: Path, launch: GuardianLaunch) -> None:
        if not SHORT_ID.fullmatch(launch.session_id):
            raise ValueError("Context needs a Legion session; reopen this Guardian through Legion.")
        self.path = sessions_folder(home) / launch.session_id / "open.reads.d" if launch.open_chat else run_folder(home) / f"{launch.launch_id}.reads.d"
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
            generation = retry_busy(lambda: marker.read_text(encoding="utf-8"), lambda error: error)
            if LAUNCH_ID_PATTERN.fullmatch(generation):
                return generation
        except (FileNotFoundError, UnicodeError):
            pass
        except OSError:
            raise ValueError(f"Repair the session reads file at {marker}.") from None
        return self.launch

    def reset(self) -> None:
        marker = self.path / "generation"
        self._check_path(marker)
        retry_busy(lambda: atomic_write_bytes(marker, uuid4().hex.encode(), keep_mode=False), lambda error: error)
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
            entry = json.loads(retry_busy(path.read_bytes, lambda error: error))
            if isinstance(entry, dict):
                return entry
        except (FileNotFoundError, ValueError, RecursionError):
            pass
        except OSError:
            raise ValueError(f"Repair the session reads file at {path}.") from None
        return {}

    def places(self) -> list[Path]:
        folder = self.path / self.generation
        self._check_path(folder)
        places = []
        with suppress(FileNotFoundError):
            for path in folder.glob("*.json"):
                key = self._read(path).get("key")
                if isinstance(key, str) and key:
                    places.append(Path(key))
        return places

    def current(self, key: str, tag: str, hours: int = 0) -> bool:
        return not self.missing({key: tag}, hours)

    def missing(self, expected: dict[str, str], hours: int = 0) -> set[str]:
        generation = self.generation
        missing = set()
        for key, tag in expected.items():
            item = self._read(self._entry(generation, key))
            now = time.time()
            timestamp = item.get("at") if item.get("key") == key and item.get("tag") == tag else None
            if not (isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool) and 0 <= timestamp <= now and (hours == 0 or now - timestamp < hours * 3600)):
                missing.add(key)
        return missing if self.generation == generation else set(expected)

    def record(self, key: str, tag: str, generation: str, *, previous_tag: str | None = None) -> None:
        if not LAUNCH_ID_PATTERN.fullmatch(generation):
            raise ValueError("Invalid session reads generation.")
        path = self._entry(generation, key)
        self._check_path(path)
        previous = self._read(path) if previous_tag is not None else None
        if previous is not None and (previous.get("key") != key or previous.get("tag") != previous_tag):
            return
        timestamp = previous.get("at") if previous is not None else time.time()
        data = (json.dumps({"key": key, "tag": tag, "at": timestamp}) + "\n").encode()

        def save() -> None:
            atomic_write_bytes(path, data, keep_mode=False, verify=None if previous is None else lambda: self._read(path) == previous)

        try:
            with suppress(FileChangedError):
                retry_busy(save, lambda error: error)
        except FileNotFoundError:
            if self.generation == generation:
                raise
        finally:
            if self.generation != generation:
                self._discard_generation(path.parent)
