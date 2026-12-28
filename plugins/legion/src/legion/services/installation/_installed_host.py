import sys
from collections.abc import Callable
from functools import cached_property
from pathlib import Path
from typing import Optional

from legion.core._home import resolve_directory, same_path
from legion.core._plugin import packaged_skills
from legion.core._run import CommandTimeoutError, RunResult, run_command
from legion.core import _service_contract
from legion.host._service_folder import ServiceFolder
from legion.services.installation._handover import ServiceRegistration

START_SERVICE = "Start the Legion service now and at every login"
REMOVE_SERVICE = "Stop the Legion service and remove it from login start"
SERVICE_SECONDS = 45
NO_HOST = 3
HOST_PROBE = f"""\
from importlib.util import find_spec

if (
    find_spec("legion") is None
    or find_spec("legion.host") is None
    or find_spec("ps") is None
    or find_spec("ps.service") is None
    or find_spec("fastapi") is None
    or find_spec("python_multipart") is None
    or find_spec("uvicorn") is None
):
    raise SystemExit({NO_HOST})
"""
DESCRIPTOR_PROBE = """\
from sys import argv
from legion.core._validate import load_descriptors

raise SystemExit(not set(argv[1:]).issubset(tool.id for tool in load_descriptors()))
"""


class InstalledHost:
    def __init__(self, uv: str, home: Path) -> None:
        self.uv = uv
        self.home = home

    @cached_property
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

    def _host_absent(self) -> bool:
        probe = self._run([str(self.python), "-I", "-B", "-c", HOST_PROBE])
        return probe is not None and probe.exit_code == NO_HOST

    def _command(self, verb: str) -> list[str]:
        return [str(self.python), "-I", "-B", "-m", "legion.host", verb, "--home", str(self.home)]

    def check(self) -> Optional[int]:
        if not self.python.is_file():
            return NO_HOST
        result = self._run(self._command(_service_contract.CHECK))
        if result is not None and result.exit_code in (
            _service_contract.COMMAND_FAILED,
            _service_contract.CHECK_CURRENT,
            _service_contract.CHECK_REGISTER,
            _service_contract.CHECK_UNAVAILABLE,
        ):
            return result.exit_code
        return NO_HOST if self._host_absent() else None

    def descriptors_damaged(self) -> bool:
        try:
            python = self.python
        except (OSError, CommandTimeoutError):
            return False
        environment = python.parent.parent
        if same_path(resolve_directory(Path(sys.prefix)), resolve_directory(environment)):
            return False
        if not python.is_file():
            return environment.exists()
        result = self._run([str(python), "-I", "-B", "-c", DESCRIPTOR_PROBE, *packaged_skills()])
        return result is None or result.exit_code != 0

    def change_existing(self, verb: str) -> bool:
        try:
            python = self.python
        except (OSError, CommandTimeoutError):
            return False
        if not python.is_file():
            absent = verb == "stop" or not python.parent.parent.exists()
            return absent and self._service_is_stopped()
        result = self._run(self._command(verb))
        if result is not None and result.exit_code in (0, _service_contract.COMMAND_FAILED):
            return result.exit_code == 0
        incomplete = verb == "stop" and not (python.parent.parent / "uv-receipt.toml").is_file()
        return (incomplete or self._host_absent()) and self._service_is_stopped()

    def _service_is_stopped(self) -> bool:
        folder = ServiceFolder(self.home)
        try:
            folder.check()
            return not folder.held()
        except OSError:
            return False

    def registration(self) -> ServiceRegistration:
        return {
            "command": self._command("register"),
            "unavailable_code": _service_contract.CHECK_UNAVAILABLE,
            "skip": _service_contract.SKIP_LOGIN_START,
            "warning": self.warning,
            "timeout": SERVICE_SECONDS,
        }

    @property
    def warning(self) -> str:
        return f"Legion could not start the service at login, so try `{_service_contract.register_hint(self.home)}` later."

    def register(self, progress: Callable[[str], None]) -> bool:
        progress("Starting the Legion service...")
        try:
            result = self._run(self._command("register"))
        except (OSError, CommandTimeoutError):
            result = None
        if result is not None and result.exit_code == _service_contract.CHECK_UNAVAILABLE:
            progress(_service_contract.SKIP_LOGIN_START)
            return False
        if result is None or result.exit_code:
            progress(self.warning)
            return False
        if result.output.strip():
            progress(result.output.strip())
        return True
