import errno
import json
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from uuid import uuid4

if os.name == "nt":
    import msvcrt
else:
    import fcntl

from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import owner_path_safe, run_folder
from legion.core._launch_record import GuardianLaunch
from legion.core._session_store import SHORT_ID, sessions_folder

SESSION_LOCK_SECONDS = 2


class Reads:
    def __init__(self, home: Path, launch: GuardianLaunch) -> None:
        if not SHORT_ID.fullmatch(launch.session_id):
            raise ValueError("Context needs a Legion session; reopen this Guardian through Legion.")
        self.path = sessions_folder(home) / launch.session_id / "open.reads" if launch.open_chat else run_folder(home) / f"{launch.launch_id}.reads"
        self.home = home
        self.launch = launch.launch_id

    def discard(self) -> None:
        for path in (self.path, self.path.with_suffix(".reads-lock")):
            with suppress(OSError):
                path.unlink(missing_ok=True)

    @contextmanager
    def _locked(self) -> Iterator[None]:
        # The start hook also uses this lock and runs with only the standard library.
        lock = self.path.with_suffix(".reads-lock")
        if not owner_path_safe(lock, self.home):
            raise ValueError(f"Repair the session reads lock at {lock}.")
        lock.parent.mkdir(parents=True, exist_ok=True)
        with lock.open("a+b") as stream:
            stream.seek(0)
            deadline = time.monotonic() + SESSION_LOCK_SECONDS
            while True:
                try:
                    if os.name == "nt":
                        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError as error:
                    if error.errno not in (errno.EACCES, errno.EAGAIN):
                        raise
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise ValueError("The session context is busy. Try again shortly.") from None
                    time.sleep(min(0.02, remaining))
            yield

    def _load(self) -> dict:
        if not owner_path_safe(self.path, self.home):
            raise ValueError(f"Repair the session reads file at {self.path}.")
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("generation"), str) and isinstance(data.get("texts"), dict):
                return data
        except (FileNotFoundError, ValueError, RecursionError):
            pass
        except OSError:
            raise ValueError(f"Repair the session reads file at {self.path}.") from None
        return {"generation": self.launch, "texts": {}}

    def _save(self, data: dict) -> None:
        if not owner_path_safe(self.path, self.home):
            raise ValueError(f"Repair the session reads file at {self.path}.")
        atomic_write_bytes(self.path, (json.dumps(data) + "\n").encode(), keep_mode=False)

    def reset(self) -> None:
        with self._locked():
            self._save({"generation": uuid4().hex, "texts": {}})

    @property
    def generation(self) -> str:
        with self._locked():
            return self._load()["generation"]

    def places(self) -> list[Path]:
        # The reads file is replaced atomically. A list of places only needs a snapshot.
        return [Path(key) for key in self._load()["texts"] if key]

    def current(self, key: str, tag: str, hours: int = 0) -> bool:
        return not self.missing({key: tag}, hours)

    def missing(self, expected: dict[str, str], hours: int = 0) -> set[str]:
        with self._locked():
            texts = self._load()["texts"]
        now = time.time()
        missing = set()
        for key, tag in expected.items():
            item = texts.get(key)
            timestamp = item.get("at") if isinstance(item, dict) and item.get("tag") == tag else None
            if not (isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool) and 0 <= timestamp <= now and (hours == 0 or now - timestamp < hours * 3600)):
                missing.add(key)
        return missing

    def record(self, key: str, tag: str, generation: str, *, previous_tag: str | None = None) -> None:
        with self._locked():
            data = self._load()
            if data["generation"] != generation:
                raise ValueError("The session restarted during this read.")
            if previous_tag is not None:
                previous = data["texts"].get(key)
                if isinstance(previous, dict) and previous.get("tag") == previous_tag:
                    previous["tag"] = tag
                    self._save(data)
                return
            data["texts"][key] = {"tag": tag, "at": time.time()}
            self._save(data)
