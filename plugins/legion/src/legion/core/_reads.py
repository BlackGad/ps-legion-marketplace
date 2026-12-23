import json
import time
from pathlib import Path
from uuid import uuid4

from legion.core._atomic_write import AtomicWriteError, FileChangedError, atomic_write_bytes
from legion.core._home import owner_path_safe
from legion.core._launch_record import GuardianLaunch
from legion.core._session_store import SHORT_ID, sessions_folder


class Reads:
    def __init__(self, home: Path, launch: GuardianLaunch) -> None:
        if not SHORT_ID.fullmatch(launch.session_id):
            raise ValueError("Context needs a Legion session; reopen this Guardian through Legion.")
        self.path = sessions_folder(home) / launch.session_id / "reads.json"
        self.home = home
        self.launch = launch.launch_id

    def _load(self) -> dict:
        if not owner_path_safe(self.path, self.home):
            raise ValueError("Session reads file is linked or unreadable.")
        try:
            if self.path.is_file():
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("launch") == self.launch and isinstance(data.get("generation"), str) and isinstance(data.get("texts"), dict):
                    return data
        except (OSError, ValueError, RecursionError):
            pass
        return {"launch": self.launch, "generation": self.launch, "texts": {}}

    def _save(self, data: dict, *, previous: dict | None = None) -> None:
        if not owner_path_safe(self.path, self.home):
            raise ValueError("Session reads file is linked or unreadable.")
        try:
            atomic_write_bytes(
                self.path,
                (json.dumps(data) + "\n").encode(),
                keep_mode=False,
                verify=None if previous is None else lambda: self._load() == previous,
            )
        except AtomicWriteError as error:
            if not isinstance(error.failure, FileChangedError):
                raise
            raise ValueError("The session's context changed during this read. Start again from page 1.") from None

    def reset(self) -> None:
        self._save({"launch": self.launch, "generation": uuid4().hex, "texts": {}})

    @property
    def generation(self) -> str:
        return self._load()["generation"]

    def places(self) -> list[Path]:
        return [Path(key) for key in self._load()["texts"] if key]

    def current(self, key: str, tag: str, hours: int = 0) -> bool:
        item = self._load()["texts"].get(key)
        if not isinstance(item, dict) or item.get("tag") != tag:
            return False
        timestamp = item.get("at")
        now = time.time()
        return isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool) and 0 <= timestamp <= now and (hours == 0 or now - timestamp < hours * 3600)

    def record(self, key: str, tag: str, generation: str) -> None:
        data = self._load()
        if data["generation"] != generation:
            raise ValueError("The session restarted during this read.")
        texts = {**data["texts"], key: {"tag": tag, "at": time.time()}}
        self._save({**data, "texts": texts}, previous=data)
