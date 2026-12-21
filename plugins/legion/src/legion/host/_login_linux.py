import json
from pathlib import Path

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


class SystemdLogin:
    def __init__(self, settings: LoginSettings, config: Path, tool: SystemTool) -> None:
        self.settings = settings
        self.tool = tool
        self.path = config / "systemd" / "user" / f"{settings.name}.service"

    def _call(self, *args: str) -> int:
        return self.tool(["systemctl", "--user", *args]).returncode

    def _enabled(self) -> bool:
        return self.path.is_file() and self._call("is-enabled", self.path.name) == 0

    def status(self) -> str:
        if not self._session_available():
            return "unavailable"
        if not self._enabled():
            return "disabled"
        for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("ExecStart=:"):
                try:
                    program, _ = json.JSONDecoder().raw_decode(line.removeprefix("ExecStart=:"))
                    if isinstance(program, str) and Path(program.replace("%%", "%")).is_file():
                        return "enabled"
                except ValueError:
                    pass
                break
        return "broken"

    def _session_available(self) -> bool:
        try:
            return self._call("show", "--property=Version") == 0
        except OSError:
            return False

    def definition(self) -> str:
        # Escape unit specifiers and disable systemd's environment expansion for ExecStart.
        command = " ".join(json.dumps(arg.replace("%", "%%"), ensure_ascii=False) for arg in [str(self.settings.python), *self.settings.arguments()])
        return (
            "[Unit]\n"
            "Description=Legion service\n"
            "StartLimitIntervalSec=60\n"
            "StartLimitBurst=5\n"
            "\n[Service]\n"
            "Type=exec\n"
            f"ExecStart=:{command}\n"
            "Restart=on-failure\n"
            "RestartSec=2\n"
            "\n[Install]\n"
            "WantedBy=default.target\n"
        )

    def register(self, *, running: bool = False) -> Result:
        if not self._session_available():
            return Result(code=2, message="Legion service needs a systemd user session to register")
        enabled = self._enabled()
        if running and not enabled:
            return STOP_BEFORE_REGISTER
        definition = self.definition().encode("utf-8")
        matches = self.path.is_file() and self.path.read_bytes() == definition
        if enabled and matches and running:
            return ALREADY_REGISTERED
        if not matches:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_bytes(self.path, definition, keep_mode=False)
            if self._call("daemon-reload") != 0:
                self.path.unlink()
                return Result(code=2, message="systemd could not reload the Legion service unit")
        if (enabled or self._call("enable", self.path.name) == 0) and self._start(restart=enabled):
            return REGISTERED
        if not (enabled and matches):
            try:
                self._call("disable", "--now", self.path.name)
            finally:
                self.path.unlink(missing_ok=True)
                self._call("daemon-reload")
        return Result(code=2, message="systemd could not register the Legion service")

    def _start(self, *, restart: bool) -> bool:
        if self._call("is-failed", self.path.name) == 0 and self._call("reset-failed", self.path.name) != 0:
            return False
        return self._call("restart" if restart else "start", self.path.name) == 0

    def stop(self) -> Result:
        if not self.path.is_file():
            return ALREADY_STOPPED
        if self._call("stop", self.path.name) != 0:
            return Result(code=2, message="systemd could not stop the Legion service")
        return STOPPED

    def unregister(self) -> Result:
        if not self.path.is_file():
            return ALREADY_UNREGISTERED
        if not self._session_available():
            return Result(code=2, message="Legion service needs a systemd user session to unregister")
        if self._call("disable", "--now", self.path.name) != 0:
            return Result(code=2, message="systemd could not stop and disable the Legion service")
        self.path.unlink()
        if self._call("daemon-reload") != 0:
            return Result(code=2, message="Legion login entry was removed but systemd could not reload")
        return UNREGISTERED
