import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from secrets import compare_digest
from typing import Literal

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
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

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


type Door = Callable[[int, Callable[[], None]], Starlette]
type Serve = Callable[[Door, Callable[[int], None]], None]


def _door(state: ServiceState, stop: Callable[[], None]) -> Starlette:
    address = state.address
    authorization = state.authorization.encode("ascii")

    async def guard(request: Request, next_request: RequestResponseEndpoint) -> Response:
        supplied = request.headers.getlist("authorization")
        if "origin" in request.headers or request.headers.getlist("host") != [address] or len(supplied) != 1 or not compare_digest(supplied[0].encode("latin-1"), authorization):
            return Response(status_code=403)
        return await next_request(request)

    async def status(_request: Request) -> Response:
        return JSONResponse(state.health.model_dump(mode="json"))

    async def shutdown(_request: Request) -> Response:
        stop()
        return Response(status_code=204)

    return Starlette(
        routes=[Route("/status", status), Route("/stop", shutdown, methods=["POST"])],
        middleware=[Middleware(BaseHTTPMiddleware, dispatch=guard)],
    )


class Host:
    def __init__(self, home: Path, *, lookup_start: Callable[[int], datetime | None] = process_started_at) -> None:
        self.home = resolve_directory(home)
        self.folder = self.home / ".legion" / "service"
        self.state = self.folder / "state.json"
        self.lock_path = self.folder / "service.lock"
        self.log_path = self.folder / "service.log"
        self.lookup_start = lookup_start

    def run(
        self,
        *,
        process: ProcessInfo,
        version: str,
        clock: Callable[[], datetime],
        key_source: Callable[[], str],
        log: Callable[[str], None],
        serve: Serve,
    ) -> Result:
        try:
            self._check_paths()
            self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            with self._lock():
                self._remove_state()
                try:
                    health = Health(pid=process.pid, process_started_at=process.started_at, started_at=clock(), version=version)
                    key = SecretStr(key_source())

                    def make_state(port: int) -> ServiceState:
                        return ServiceState(port=port, health=health, key=key)

                    def door(port: int, stop: Callable[[], None]) -> Starlette:
                        return _door(make_state(port), stop)

                    def ready(port: int) -> None:
                        state = make_state(port)
                        data = state.model_dump(mode="json", exclude={"key"})
                        data["key"] = key.get_secret_value()
                        retry_busy(lambda: atomic_write_bytes(self.state, json.dumps(data).encode("utf-8"), keep_mode=False), lambda error: error)
                        log("Legion service started")

                    serve(door, ready)
                finally:
                    self._remove_state()
                log("Legion service stopped")
        except LockTimeout:
            return Result(code=1, message="Legion service is already running")
        except (OSError, ValidationError):
            return Result(code=1, message="Legion service could not run")
        return Result(code=0, message="Legion service stopped")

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
            self._check_paths()
            if not self._running():
                return stopped
            try:
                return self._request(client, stopping=stopping)
            except (OSError, ValueError, httpx.HTTPError):
                return silent if self._running() else stopped
        except OSError:
            return Result(code=2, message="Legion service state is unavailable")

    def _request(self, client: httpx.Client, *, stopping: bool) -> Result:
        state = ServiceState.model_validate_json(self.state.read_bytes())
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
                with self._lock(timeout=SHUTDOWN_SECONDS + 2):
                    return Result(code=0, message="Legion service stopped")
            except LockTimeout:
                return Result(code=2, message="Legion service did not stop in time")

        response = client.get(f"{url}/status", headers=headers)
        response.raise_for_status()
        health = Health.model_validate_json(response.content)
        if health != state.health:
            raise ValueError("service publication changed")
        return Result(code=0, message=f"Legion service is running since {health.started_at.isoformat()} (version {health.version}, PID {health.pid})")

    def _lock(self, *, timeout: float = 0) -> FileLock:
        return FileLock(self.lock_path, timeout=timeout, mode=0o600, fallback_to_soft=False, preserve_lock_file=True)

    def _running(self) -> bool:
        if not self.lock_path.exists():
            return False
        try:
            with self._lock():
                return False
        except LockTimeout:
            return True

    def _check_paths(self) -> None:
        for path in (self.state, self.lock_path, self.log_path, self.log_path.with_suffix(".log.1")):
            if not owner_path_safe(path, self.home):
                raise OSError("service path contains a link")

    def _remove_state(self) -> None:
        retry_busy(lambda: self.state.unlink(missing_ok=True), lambda error: error)
