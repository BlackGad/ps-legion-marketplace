import plistlib
from pathlib import Path

from legion.core._atomic_write import atomic_write_bytes
from legion.host._host import Result
from legion.host._login import (
    ALREADY_REGISTERED,
    ALREADY_UNREGISTERED,
    REGISTERED,
    UNREGISTERED,
    LoginSettings,
    SystemTool,
)


class LaunchdLogin:
    def __init__(self, settings: LoginSettings, user_home: Path, uid: int, tool: SystemTool) -> None:
        self.settings = settings
        self.domain = f"gui/{uid}"
        self.path = user_home / "Library" / "LaunchAgents" / f"{settings.name}.plist"
        self.tool = tool

    def _call(self, *args: str) -> int:
        return self.tool(["/bin/launchctl", *args]).returncode

    def enabled(self) -> bool:
        return self.path.is_file()

    def definition(self) -> bytes:
        return plistlib.dumps(
            {
                "Label": self.settings.name,
                "ProgramArguments": [str(self.settings.python), *self.settings.arguments()],
                "RunAtLoad": True,
                "KeepAlive": {"SuccessfulExit": False},
                "ThrottleInterval": 10,
            }
        )

    def register(self) -> Result:
        if self.enabled():
            return ALREADY_REGISTERED
        if self._call("print", self.domain) != 0:
            return Result(code=2, message="Legion service needs a macOS GUI login session to register")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_bytes(self.path, self.definition(), keep_mode=False)
        if self._call("bootstrap", self.domain, str(self.path)) != 0:
            self.path.unlink()
            return Result(code=2, message="launchd could not register the Legion service")
        return REGISTERED

    def unregister(self) -> Result:
        if not self.enabled():
            return ALREADY_UNREGISTERED
        target = f"{self.domain}/{self.settings.name}"
        if self._call("bootout", target) != 0 and self._call("print", target) != 113:
            return Result(code=2, message="launchd could not remove the Legion service")
        self.path.unlink()
        return UNREGISTERED
