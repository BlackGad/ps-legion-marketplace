# The record of the Legion version that finished installing in a home.

from pathlib import Path

from legion.core import _generated
from legion.core._atomic_write import retry_busy
from legion.core._home import owner_path_safe
from legion.services.installation import _uv_tool
from legion.services.lifecycle._errors import LifecycleError


class VersionStamp:
    def __init__(self, home: Path) -> None:
        self._home = home
        self._file = home / ".legion/version"

    def exists(self) -> bool:
        return self._file.exists()

    def records(self, version: str) -> bool:
        stamp = self._safe_file()
        return stamp.is_file() and retry_busy(lambda: stamp.read_text(encoding="utf-8")).strip() == version

    def write(self, version: str) -> None:
        _generated.write_generated(self._safe_file(), version + "\n", executable=False)

    def record_installed(self) -> None:
        uv = _uv_tool.find_uv()
        version = _uv_tool.installed_version(uv) if uv else None
        if version is not None and not self.records(version):
            self.write(version)

    def _safe_file(self) -> Path:
        if not owner_path_safe(self._file, self._home):
            raise LifecycleError(f"version stamp path contains a link: {self._file}")
        return self._file
