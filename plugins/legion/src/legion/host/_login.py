import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from legion.core._home import repo_key
from legion.host._host import Result


@dataclass(frozen=True)
class LoginSettings:
    home: Path
    python: Path

    @property
    def name(self) -> str:
        digest = repo_key(self.home).rsplit("-", 1)[-1]
        return f"org.legion.host.{digest}"

    def arguments(self) -> list[str]:
        return ["-m", "legion.host", "run", "--home", os.fspath(self.home)]


class Login(Protocol):
    def status(self) -> str: ...

    def stop(self) -> Result: ...

    def register(self, *, running: bool = False) -> Result: ...

    def unregister(self) -> Result: ...


class SystemTool(Protocol):
    def __call__(self, args: list[str], *, input_text: str = "") -> subprocess.CompletedProcess[str]: ...


def run_tool(args: list[str], *, input_text: str = "") -> subprocess.CompletedProcess[str]:
    # The adapters use exit codes. Discard native output, which can contain private data.
    try:
        return subprocess.run(args, input=input_text, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, encoding="utf-8", timeout=30, check=False)
    except subprocess.TimeoutExpired as error:
        raise OSError("The login manager did not answer") from error


REGISTERED = Result(code=0, message="Legion service registered to start at login")
UNREGISTERED = Result(code=0, message="Legion service removed from login start")
ALREADY_REGISTERED = Result(code=0, message="skip: Legion service login entry (already registered)")
ALREADY_UNREGISTERED = Result(code=0, message="skip: Legion service login entry (already removed)")
STOP_BEFORE_REGISTER = Result(code=2, message="Stop the running Legion service before registering login start")
