import json
from contextlib import suppress

from legion.core import _files
from legion.core._service_directory import ServiceDirectory
from legion.host._service_state import ServiceState


class ServiceFolder(ServiceDirectory):
    def prepare(self) -> bool:
        self.check()
        return self.prepare_folder()

    def read(self) -> ServiceState:
        return ServiceState.model_validate_json(_files.read_bytes(self.state))

    def publish(self, state: ServiceState) -> None:
        data = state.model_dump(mode="json", exclude={"key"})
        data["key"] = state.key.get_secret_value()
        _files.write_bytes(self.state, json.dumps(data).encode("utf-8"), keep_mode=False)

    # Programs only find the service through this file, so a failure never stops the service.
    def publish_address(self, address: str) -> bool:
        try:
            _files.write_bytes(self.address, json.dumps({"address": address}).encode("utf-8"), keep_mode=False)
        except OSError:
            return False
        return True

    def remove(self) -> None:
        _files.delete_file(self.state, missing_ok=True)
        with suppress(OSError):
            _files.delete_file(self.address, missing_ok=True)
