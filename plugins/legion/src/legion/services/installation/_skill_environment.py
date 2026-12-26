import asyncio
import hashlib
import json
import os
import re
import shutil
import signal
import sys
from collections.abc import Callable, Sequence
from contextlib import suppress
from pathlib import Path
from tempfile import mkdtemp
from time import time

import psutil

from legion.core._home import is_reparse, owner_path_safe
from legion.core._run import (
    CREATE_SUSPENDED,
    DRAIN_SECONDS,
    close_job,
    hidden_creation_flags,
    windows_job,
)

BASE_PYTHON = getattr(sys, "_base_executable", sys.executable)
_PYTHON = Path("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
_UV_ARGS = ("--no-config", "--no-python-downloads")
_VENV = ("venv", "--relocatable", "--python", BASE_PYTHON)
_PIP = ("pip", "install", "--python")
_TIMEOUT = 300


def package_uv() -> str | None:
    executable = "uv.exe" if sys.platform == "win32" else "uv"
    if uv := shutil.which(executable):
        return uv
    for directory in (os.environ.get("UV_INSTALL_DIR"), os.environ.get("XDG_BIN_HOME"), str(Path.home() / ".local/bin")):
        if directory and (uv := shutil.which(executable, path=directory)):
            return uv
    return None


class PackageError(Exception):
    pass


class SkillEnvironment:
    def __init__(self, home: Path, uv: Callable[[], str | None] = package_uv) -> None:
        self.home = home
        self.root = home / ".legion" / "packages"
        self.uv = uv

    def folder(self, skill: str, dependencies: Sequence[str]) -> Path:
        inputs = (sys.version, _UV_ARGS, _VENV, _PIP, sorted(dependencies))
        fingerprint = hashlib.sha256(json.dumps(inputs).encode()).hexdigest()[:12]
        return self.root / skill / fingerprint

    def ready(self, folder: Path) -> bool:
        return owner_path_safe(folder, self.home) and (folder / _PYTHON).is_file()

    def installed(self, skill: str, dependencies: Sequence[str]) -> str | None:
        if not dependencies:
            return sys.executable
        folder = self.folder(skill, dependencies)
        return str(folder / _PYTHON) if self.ready(folder) else None

    async def python(self, skill: str, dependencies: Sequence[str]) -> str:
        if not dependencies:
            return sys.executable
        target = self.folder(skill, dependencies)
        try:
            if self.ready(target):
                return str(target / _PYTHON)
            if not owner_path_safe(target, self.home):
                raise PackageError("The package folder passes through a link.")
            uv = self.uv()
            if not uv:
                raise PackageError("uv is missing. Install uv to use packages.")
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = Path(mkdtemp(prefix=f".{os.getpid()}-", dir=target.parent))
            try:
                await self.run(uv, [*_VENV, str(temporary)], "create the Python environment")
                await self.run(uv, [*_PIP, str(temporary / _PYTHON), "--", *sorted(dependencies)], "install the packages")
                if not (temporary / _PYTHON).is_file():
                    raise PackageError("The package environment has no Python.")
                self.publish(temporary, target)
            finally:
                await asyncio.to_thread(shutil.rmtree, temporary, ignore_errors=True)
        except OSError:
            raise PackageError("Could not prepare the package folder or start uv.") from None
        return str(target / _PYTHON)

    def publish(self, temporary: Path, target: Path) -> None:
        try:
            temporary.rename(target)
        except OSError:
            if not self.ready(target):
                raise

    async def run(self, uv: str, arguments: list[str], step: str) -> None:
        windows = sys.platform == "win32"
        child = await asyncio.create_subprocess_exec(
            uv,
            *_UV_ARGS,
            *arguments,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=not windows,
            creationflags=hidden_creation_flags() | (CREATE_SUSPENDED if windows else 0),
        )
        job = None
        finished = False
        try:
            if windows:
                job = windows_job(child.pid, kill_on_close=True)
            _, diagnostic = await asyncio.wait_for(child.communicate(), _TIMEOUT)
            finished = True
            if code := child.returncode:
                detail = diagnostic.lower()
                reason = f"uv exited with code {code}."
                if b"failed to fetch" in detail or b"network connectivity" in detail:
                    reason = "uv could not reach the package source."
                elif b"no solution found" in detail:
                    reason = "uv could not resolve the pinned packages."
                elif b"failed to build" in detail:
                    reason = "uv could not build a package."
                raise PackageError(f"Could not {step}. {reason}")
        except TimeoutError:
            raise PackageError(f"Could not {step}. uv took too long.") from None
        finally:
            if job:
                close_job(job)
            if not finished:
                with suppress(ProcessLookupError):
                    if sys.platform != "win32":
                        os.killpg(child.pid, signal.SIGKILL)
                    elif child.returncode is None:
                        child.kill()
                with suppress(TimeoutError):
                    await asyncio.wait_for(child.communicate(), DRAIN_SECONDS)

    def clean(self, kept: set[Path]) -> None:
        if not owner_path_safe(self.root, self.home):
            return
        for skill in self.root.glob("*"):
            if is_reparse(skill):
                continue
            for folder in skill.glob("*"):
                with suppress(OSError, OverflowError):
                    if folder in kept or is_reparse(folder) or not folder.is_dir():
                        continue
                    temporary = re.fullmatch(r"\.([0-9]+)-[a-z0-9_]+", folder.name)
                    if temporary:
                        if time() - folder.stat().st_mtime < 86400 or psutil.pid_exists(int(temporary[1])):
                            continue
                    elif not re.fullmatch(r"[0-9a-f]{12}", folder.name):
                        continue
                    shutil.rmtree(folder)
