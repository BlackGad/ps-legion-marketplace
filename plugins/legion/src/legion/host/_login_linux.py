import json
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


class SystemdLogin:
    def __init__(self, settings: LoginSettings, config: Path, tool: SystemTool) -> None:
        self.settings = settings
        self.tool = tool
        self.path = config / "systemd" / "user" / f"{settings.name}.service"

    def _call(self, *args: str) -> int:
        return self.tool(["systemctl", "--user", *args]).returncode

    def enabled(self) -> bool:
        return self.path.is_file() and self._call("is-enabled", self.path.name) == 0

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

    def register(self) -> Result:
        if self.enabled():
            return ALREADY_REGISTERED
        if not self._session_available():
            return Result(code=2, message="Legion service needs a systemd user session to register")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_bytes(self.path, self.definition().encode("utf-8"), keep_mode=False)
        if self._call("daemon-reload") != 0:
            self.path.unlink()
            return Result(code=2, message="systemd could not reload the Legion service unit")
        if self._call("enable", self.path.name) == 0 and self._call("start", self.path.name) == 0:
            return REGISTERED
        if self._call("disable", "--now", self.path.name) == 0:
            self.path.unlink(missing_ok=True)
            self._call("daemon-reload")
        return Result(code=2, message="systemd could not register the Legion service")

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
