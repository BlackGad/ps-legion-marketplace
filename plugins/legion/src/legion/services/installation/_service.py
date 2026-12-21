import sys
from collections.abc import Callable
from pathlib import Path
from typing import Optional

from legion.core._home import resolve_directory
from legion.core._run import CommandTimeoutError, RunResult, run_command
from legion.core._service_cli import LOGIN_ENABLED
from legion.services.installation._handover import ServiceRegistration

START_SERVICE = "Start the Legion service now and at every login"
REMOVE_SERVICE = "Stop the Legion service and remove it from login start"
REGISTER_WARNING = "Legion could not start the service at login, so try `legion service register` later."
SERVICE_SECONDS = 45
NO_HOST = 3
HOST_PROBE = f"""\
from importlib.util import find_spec

if not (find_spec("legion.host") and find_spec("ps") and find_spec("ps.service")):
    raise SystemExit({NO_HOST})
"""


class InstallationService:
    def __init__(self, uv: str, home: Path) -> None:
        self.uv = uv
        self.home = home

    def python(self) -> Path:
        directory = run_command(self.uv, ["tool", "dir"])
        if directory.exit_code or not directory.output.strip():
            raise OSError("Could not find uv's tool directory")
        tool = resolve_directory(Path(directory.output.strip())) / "legion"
        return tool / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")

    def _run(self, command: list[str]) -> Optional[RunResult]:
        try:
            return run_command(command[0], command[1:], timeout=SERVICE_SECONDS)
        except (OSError, CommandTimeoutError):
            return None

    def _probe(self, python: Path) -> Optional[RunResult]:
        return self._run([str(python), "-I", "-B", "-c", HOST_PROBE])

    def missing_extra(self) -> bool:
        python = self.python()
        if not python.is_file():
            return False
        probe = self._probe(python)
        return probe is not None and probe.exit_code == NO_HOST

    def _command(self, python: Path, verb: str) -> list[str]:
        return [str(python), "-I", "-B", "-m", "legion.host", verb, "--home", str(self.home)]

    def registration_needed(self) -> bool:
        python = self.python()
        if not python.is_file():
            return False
        status = self._run(self._command(python, "status"))
        return status is None or status.exit_code != 0 or LOGIN_ENABLED not in status.output.splitlines()

    def _change_existing(self, verb: str) -> bool:
        try:
            python = self.python()
        except (OSError, CommandTimeoutError):
            return False
        if not python.is_file():
            return not python.parent.parent.exists()
        probe = self._probe(python)
        if probe is None:
            return False
        if probe.exit_code == NO_HOST:
            return True
        if probe.exit_code:
            return False
        result = self._run(self._command(python, verb))
        return result is not None and result.exit_code == 0

    def stop(self) -> bool:
        return self._change_existing("stop")

    def unregister(self) -> bool:
        return self._change_existing("unregister")

    def registration(self) -> ServiceRegistration:
        return {"command": self._command(self.python(), "register"), "warning": REGISTER_WARNING, "timeout": SERVICE_SECONDS}

    def register(self, progress: Callable[[str], None]) -> None:
        progress("Starting the Legion service...")
        try:
            command = self.registration()["command"]
        except (OSError, CommandTimeoutError):
            command = []
        result = self._run(command) if command else None
        if result is None or result.exit_code:
            progress(REGISTER_WARNING)
        elif result.output.strip():
            progress(result.output.strip())
