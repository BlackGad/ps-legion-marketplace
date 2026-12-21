import json
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime
from pathlib import Path
from typing import Literal, Optional, Protocol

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
from legion.core._process import ProcessInfo, process_started_at, same_start_time


LOOPBACK = "127.0.0.1"
SHUTDOWN_SECONDS = 3


class Health(BaseModel):
    pid: int = Field(gt=0)
    process_started_at: AwareDatetime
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
        self.folder = self.home / ".legion" / "service"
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
        *,
        lookup_start: Callable[[int], Optional[datetime]] = process_started_at,
    ) -> None:
        self.paths = paths
        self.clock = clock
        self.key_source = key_source
        self.log = log
        self.state = state
        self.lock = lock
        self.runner = runner
        self.lookup_start = lookup_start

    def run(self, *, process: ProcessInfo, version: str) -> Result:
        try:
            with self.runner.handle_interrupts():
                self.paths.check()
                self.paths.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
                # A status or stop command can briefly hold the lock while probing it.
                with self.lock.acquire(timeout=1):
                    self.state.remove()
                    try:
                        health = Health(pid=process.pid, process_started_at=process.started_at, started_at=self.clock(), version=version)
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
        return self._contact(client, stopping=False)

    def stop(self, client: httpx.Client) -> Result:
        return self._contact(client, stopping=True)

    def _contact(self, client: httpx.Client, *, stopping: bool) -> Result:
        stopped = Result(
            code=0 if stopping else 1,
            message="skip: Legion service (already stopped)" if stopping else "Legion service is not running",
        )
        silent = Result(code=2, message="Legion service is running but does not answer")
        try:
            self.paths.check()
            if not self.lock.held():
                return stopped
            try:
                return self._request(client, stopping=stopping)
            except (OSError, ValueError, httpx.HTTPError):
                return silent if self.lock.held() else stopped
        except OSError:
            return Result(code=2, message="Legion service state is unavailable")

    def _request(self, client: httpx.Client, *, stopping: bool) -> Result:
        state = self.state.read()
        # A new lock holder may not have removed the previous publication yet.
        started = self.lookup_start(state.health.pid)
        if started is None or not same_start_time(started, state.health.process_started_at):
            raise ValueError("service publication is stale")

        url = f"http://{state.address}"
        headers = {"Authorization": state.authorization}
        if stopping:
            response = client.post(f"{url}/stop", headers=headers)
            response.raise_for_status()
            if response.status_code != 204:
                raise ValueError("invalid shutdown reply")
            try:
                with self.lock.acquire(timeout=SHUTDOWN_SECONDS + 2):
                    return Result(code=0, message="Legion service stopped")
            except LockTimeout:
                return Result(code=2, message="Legion service did not stop in time")

        response = client.get(f"{url}/status", headers=headers)
        response.raise_for_status()
        health = Health.model_validate_json(response.content)
        if health != state.health:
            raise ValueError("service publication changed")
        return Result(code=0, message=f"Legion service is running since {health.started_at.isoformat()} (version {health.version}, PID {health.pid})")
