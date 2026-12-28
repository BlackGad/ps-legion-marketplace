import json
import os
import stat
import sys
from contextlib import suppress

from legion.core._atomic_write import AtomicWriteError, atomic_write_bytes, retry_busy
from legion.core._service_directory import ServiceDirectory
from legion.host._service_state import ServiceState


class ServiceFolder(ServiceDirectory):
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

    # Programs only find the service through this file, so a failure never stops the service.
    def publish_address(self, address: str) -> bool:
        try:
            atomic_write_bytes(self.address, json.dumps({"address": address}).encode("utf-8"), keep_mode=False)
        except AtomicWriteError:
            return False
        return True

    def remove(self) -> None:
        retry_busy(lambda: self.state.unlink(missing_ok=True))
        with suppress(OSError):
            self.address.unlink(missing_ok=True)
