import json
import os
import stat
import sys
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime
from pathlib import Path
from typing import Literal, Protocol

import httpx
from filelock import FileLock
from filelock import Timeout as LockTimeout
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
)

from legion.core._atomic_write import atomic_write_bytes, retry_busy
from legion.core._home import owner_path_safe, resolve_directory
from legion.core._service_cli import SERVICE_FOLDER


LOOPBACK = "127.0.0.1"
SHUTDOWN_SECONDS = 3


class Health(BaseModel):
    pid: int = Field(gt=0)
    started_at: AwareDatetime
    version: str = Field(pattern=r"^[a-zA-Z0-9.+!_-]+$")


class ServiceState(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    host: Literal["127.0.0.1"] = LOOPBACK
    port: int = Field(ge=1, le=65535)
    health: Health
    key: SecretStr

    @field_validator("key")
    @classmethod
    def check_key(cls, key: SecretStr) -> SecretStr:
        value = key.get_secret_value()
        if len(value) != 64 or any(character not in "0123456789abcdef" for character in value):
            raise ValueError("invalid service key")
        return key

    @property
    def address(self) -> str:
        return f"{self.host}:{self.port}"

    @property
    def authorization(self) -> str:
        return f"Bearer {self.key.get_secret_value()}"


class Result(BaseModel):
    code: int
    message: str


STOPPED = Result(code=0, message="Legion service stopped")
ALREADY_STOPPED = Result(code=0, message="skip: Legion service (already stopped)")


class Clock(Protocol):
    def __call__(self) -> datetime: ...


class KeySource(Protocol):
    def __call__(self) -> str: ...


class Log(Protocol):
    def __call__(self, message: str, /) -> None: ...


class Runner(Protocol):
    def handle_interrupts(self) -> AbstractContextManager[None]: ...

    def serve(self, make_state: Callable[[int], ServiceState], ready: Callable[[ServiceState], None], /) -> None: ...


class HomePaths:
    def __init__(self, home: Path) -> None:
        self.home = resolve_directory(home)
        self.folder = self.home / SERVICE_FOLDER
        self.state = self.folder / "state.json"
        self.lock = self.folder / "service.lock"
        self.log = self.folder / "service.log"

    def check(self) -> None:
        for path in (self.state, self.lock, self.log, self.log.with_suffix(".log.1")):
            if not owner_path_safe(path, self.home):
                raise OSError("service path contains a link")


class StateStore:
    def __init__(self, paths: HomePaths) -> None:
        self.path = paths.state

    def read(self) -> ServiceState:
        return ServiceState.model_validate_json(self.path.read_bytes())

    def publish(self, state: ServiceState) -> None:
        data = state.model_dump(mode="json", exclude={"key"})
        data["key"] = state.key.get_secret_value()
        retry_busy(lambda: atomic_write_bytes(self.path, json.dumps(data).encode("utf-8"), keep_mode=False), lambda error: error)

    def remove(self) -> None:
        retry_busy(lambda: self.path.unlink(missing_ok=True), lambda error: error)


class ServiceLock:
    def __init__(self, paths: HomePaths) -> None:
        self.path = paths.lock

    def acquire(self, *, timeout: float = 0) -> FileLock:
        return FileLock(self.path, timeout=timeout, mode=0o600, fallback_to_soft=False, preserve_lock_file=True)

    def held(self) -> bool:
        if not self.path.exists():
            return False
        try:
            with self.acquire():
                return False
        except LockTimeout:
            return True


class Host:
    def __init__(
        self,
        paths: HomePaths,
        clock: Clock,
        key_source: KeySource,
        log: Log,
        state: StateStore,
        lock: ServiceLock,
        runner: Runner,
    ) -> None:
        self.paths = paths
        self.clock = clock
        self.key_source = key_source
        self.log = log
        self.state = state
        self.lock = lock
        self.runner = runner

    def run(self, *, pid: int, version: str) -> Result:
        try:
            with self.runner.handle_interrupts():
                self.paths.check()
                self.paths.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
                if sys.platform != "win32":
                    folder = self.paths.folder.stat()
                    if folder.st_uid != os.geteuid() or folder.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
                        return Result(code=1, message="Legion service needs a directory owned by you and writable only by you")
                # A status or stop command can briefly hold the lock while probing it.
                with self.lock.acquire(timeout=1):
                    self.state.remove()
                    try:
                        health = Health(pid=pid, started_at=self.clock(), version=version)
                        key = SecretStr(self.key_source())

                        def make_state(port: int) -> ServiceState:
                            return ServiceState(port=port, health=health, key=key)

                        self.runner.serve(make_state, self._ready)
                    finally:
                        self.state.remove()
                    self.log("Legion service stopped")
        except LockTimeout:
            return Result(code=1, message="Legion service is already running")
        except (OSError, ValidationError):
            return Result(code=1, message="Legion service could not run")
        return Result(code=0, message="Legion service stopped")

    def _ready(self, state: ServiceState) -> None:
        self.state.publish(state)
        self.log("Legion service started")

    def status(self, client: httpx.Client) -> Result:
        stopped = Result(code=1, message="Legion service is not running")
        state = self._published_state(stopped)
        if isinstance(state, Result):
            return state
        try:
            response = client.get(f"http://{state.address}/status", headers={"Authorization": state.authorization})
            response.raise_for_status()
            health = Health.model_validate_json(response.content)
        except (OSError, ValueError, httpx.HTTPError):
            return self._unanswered(stopped)
        return Result(code=0, message=f"Legion service is running since {health.started_at.isoformat()} (version {health.version}, PID {health.pid})")

    def stop(self, client: httpx.Client) -> Result:
        state = self._published_state(ALREADY_STOPPED)
        if isinstance(state, Result):
            return state
        try:
            response = client.post(f"http://{state.address}/stop", headers={"Authorization": state.authorization})
            response.raise_for_status()
            if response.status_code != 204:
                return self._unanswered(ALREADY_STOPPED)
            with self.lock.acquire(timeout=SHUTDOWN_SECONDS + 2):
                return STOPPED
        except LockTimeout:
            return Result(code=2, message="Legion service did not stop in time")
        except (OSError, httpx.HTTPError):
            return self._unanswered(ALREADY_STOPPED)

    def _published_state(self, stopped: Result) -> ServiceState | Result:
        try:
            self.paths.check()
            if not self.lock.held():
                return stopped
        except OSError:
            return Result(code=2, message="Legion service state is unavailable")
        try:
            return self.state.read()
        except FileNotFoundError:
            return self._unanswered(stopped, "Legion service is starting. Try again.")
        except (OSError, ValueError):
            return self._unanswered(stopped)

    def _unanswered(self, stopped: Result, message: str = "Legion service is running but does not answer") -> Result:
        try:
            return Result(code=2, message=message) if self.lock.held() else stopped
        except OSError:
            return Result(code=2, message="Legion service state is unavailable")
