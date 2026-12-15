import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from legion.core import _home
from legion.core._atomic_write import atomic_write_bytes
from legion.core._plugin import UPDATE_PLUGIN, PackagedToolsError
from legion.core._settings_models import ToolDescriptor
from legion.core._skill_limits import load_skill
from legion.services.dispatch._security import SecurityError

Describe = Callable[[Path, bytes | None, ToolDescriptor], tuple[bytes | None, list[str], list[str]]]


@dataclass(frozen=True)
class Profile:
    path: Path
    tool: ToolDescriptor
    label: str
    description: str
    describe: Describe

    def _read(self) -> bytes | None:
        if not _home.owner_path_safe(self.path.parent, Path(self.path.anchor)):
            raise SecurityError(f"Replace the linked path to {self.label} with a regular folder")
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            return None
        if _home.is_reparse_stat(info):
            raise SecurityError(f"Replace the linked {self.label} with a regular file")
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise SecurityError(f"Use a regular, unshared file for {self.label}")
        return self.path.read_bytes()

    def changes(self, mode: Literal["preview", "check", "apply"]) -> tuple[list[str], list[str]]:
        try:
            contents = self._read()
            replacement, actions, notices = self.describe(self.path, contents, self.tool)
            if mode == "apply" and replacement is not None and replacement != contents:
                atomic_write_bytes(self.path, replacement, verify=lambda: self._read() == contents)
        except (SecurityError, OSError, ValueError) as error:
            if mode != "preview":
                if isinstance(error, SecurityError):
                    raise
                message = str(error) if isinstance(error, ValueError) else f"Use a readable, writable {self.label}"
                raise SecurityError(message) from None
            # Show the possible edits and report the read error when applying the plan.
            _, actions, notices = self.describe(self.path, None, self.tool)
        return actions, notices


def account_profile(folder: Path, tool: ToolDescriptor, *, worker: bool = False) -> Profile | None:
    recipe: tuple[Literal["local", "worker"], str, str, str, Describe] | None = load_skill(tool.id, "plan.py", "PROFILE").PROFILE
    if recipe is None:
        return None
    scope, name, label, description, describe = recipe
    if scope != ("worker" if worker else "local"):
        return None
    if not name or Path(name).name != name or name in {".", "..", *tool.login_files.values()} or not callable(describe):
        raise PackagedToolsError(UPDATE_PLUGIN)
    return Profile(folder / name, tool, label, description, describe)
