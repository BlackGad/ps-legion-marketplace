import json
import os
import stat
import sys
from pathlib import Path

from filelock import FileLock
from filelock import Timeout as LockTimeout

from legion.core._atomic_write import AtomicWriteError, atomic_write_bytes, retry_busy
from legion.core._home import owner_path_safe, resolve_directory
from legion.core._service_contract import SERVICE_FOLDER
from legion.host._service_state import ServiceState


class ServiceFolder:
    def __init__(self, home: Path) -> None:
        self.home = resolve_directory(home)
        self.path = self.home / SERVICE_FOLDER
        self.state = self.path / "state.json"
        self.address = self.path / "address.json"
        self.lock = self.path / "service.lock"
        self.log = self.path / "service.log"

    def check(self) -> None:
        for path in (self.state, self.address, self.lock, self.log, self.log.with_suffix(".log.1")):
            if not owner_path_safe(path, self.home):
                raise OSError("service path contains a link")

    def prepare(self) -> bool:
        self.check()
        self.path.mkdir(mode=0o700, parents=True, exist_ok=True)
        if sys.platform == "win32":
            return True
        folder = self.path.stat()
        return folder.st_uid == os.geteuid() and not folder.st_mode & (stat.S_IWGRP | stat.S_IWOTH)

    def read(self) -> ServiceState:
        return ServiceState.model_validate_json(self.state.read_bytes())

    def publish(self, state: ServiceState) -> None:
        data = state.model_dump(mode="json", exclude={"key"})
        data["key"] = state.key.get_secret_value()
        retry_busy(lambda: atomic_write_bytes(self.state, json.dumps(data).encode("utf-8"), keep_mode=False))

    def publish_address(self, address: str) -> bool:
        try:
            atomic_write_bytes(self.address, json.dumps({"address": address}).encode("utf-8"), keep_mode=False)
        except AtomicWriteError as error:
            if not _address_busy(error.failure):
                raise
            return False
        return True

    def remove(self) -> None:
        retry_busy(lambda: self.state.unlink(missing_ok=True))
        try:
            self.address.unlink(missing_ok=True)
        except OSError as error:
            if not _address_busy(error):
                raise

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


def _address_busy(error: OSError) -> bool:
    # Windows can reject replacement or removal while another process reads the file.
    return sys.platform == "win32" and getattr(error, "winerror", None) in {5, 32, 33}
