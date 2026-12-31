from pathlib import Path

from filelock import FileLock
from filelock import Timeout as LockTimeout

from legion.core._home import owner_path_safe, resolve_directory
from legion.core._service_contract import SERVICE_FOLDER, SERVICE_STATE_FILE


class ServiceDirectory:
    def __init__(self, home: Path) -> None:
        self.home = resolve_directory(home)
        self.path = self.home / SERVICE_FOLDER
        self.state = self.path / SERVICE_STATE_FILE
        self.address = self.path / "address.json"
        self.lock = self.path / "service.lock"
        self.log = self.path / "service.log"

    def check(self) -> None:
        for path in (self.state, self.address, self.lock, self.log, self.log.with_suffix(".log.1")):
            if not owner_path_safe(path, self.home):
                raise OSError("service path contains a link")

    def acquire(self, *, timeout: float = 0) -> FileLock:
        return FileLock(self.lock, timeout=timeout, mode=0o600, fallback_to_soft=False, preserve_lock_file=True)

    def held(self) -> bool:
        if not self.lock.exists():
            return False
        try:
            with self.acquire():
                return False
        except LockTimeout:
            return True
