import plistlib
from pathlib import Path
from xml.parsers.expat import ExpatError

from legion.core._atomic_write import atomic_write_bytes
from legion.host._host import ALREADY_STOPPED, STOPPED, Result
from legion.host._login import (
    ALREADY_REGISTERED,
    ALREADY_UNREGISTERED,
    REGISTERED,
    STOP_BEFORE_REGISTER,
    UNREGISTERED,
    LoginSettings,
    SystemTool,
)


class LaunchdLogin:
    def __init__(self, settings: LoginSettings, user_home: Path, uid: int, tool: SystemTool) -> None:
        self.settings = settings
        self.domain = f"gui/{uid}"
        self.path = user_home / "Library" / "LaunchAgents" / f"{settings.name}.plist"
        self.target = f"{self.domain}/{settings.name}"
        self.tool = tool

    def _call(self, *args: str) -> int:
        return self.tool(["/bin/launchctl", *args]).returncode

    def status(self) -> str:
        if not self.path.is_file():
            return "disabled"
        try:
            program = plistlib.loads(self.path.read_bytes())["ProgramArguments"][0]
            if Path(program).is_file():
                return "enabled"
        except (ValueError, KeyError, IndexError, TypeError, plistlib.InvalidFileException, ExpatError):
            pass
        return "broken"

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

    def register(self, *, running: bool = False) -> Result:
        exists = self.path.is_file()
        if running and not exists:
            return STOP_BEFORE_REGISTER
        definition = self.definition()
        if exists and self.path.read_bytes() == definition and self._call("print", self.target) == 0:
            if running:
                return ALREADY_REGISTERED
            if self._call("kickstart", self.target) == 0:
                return REGISTERED
            return Result(code=2, message="launchd could not start the Legion service")
        if self._call("print", self.domain) != 0:
            return Result(code=2, message="Legion service needs a macOS GUI login session to register")
        if not self._bootout():
            return Result(code=2, message="launchd could not remove the previous Legion login entry")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_bytes(self.path, definition, keep_mode=False)
        if self._call("bootstrap", self.domain, str(self.path)) != 0:
            self.path.unlink()
            return Result(code=2, message="launchd could not register the Legion service")
        return REGISTERED

    def stop(self) -> Result:
        if not self.path.is_file():
            return ALREADY_STOPPED
        if not self._bootout():
            return Result(code=2, message="launchd could not stop the Legion service")
        return STOPPED

    def unregister(self) -> Result:
        if not self.path.is_file():
            return ALREADY_UNREGISTERED
        if not self._bootout():
            return Result(code=2, message="launchd could not remove the Legion service")
        self.path.unlink()
        return UNREGISTERED

    def _bootout(self) -> bool:
        return self._call("bootout", self.target) == 0 or self._call("print", self.target) == 113
